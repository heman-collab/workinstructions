"""Read route JSON without selecting routes, machines or inventing missing requirements.

Run: python route_reader.py INPUT.json --output OUTPUT.json
Accepts {operations: [...]} or the existing Stage 2 {components: [...]} document.
"""
from __future__ import annotations
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parent / 'backend'))
from app.core.measurements import normalize_measurement

VERSION = 'giga-route-reader-1'
REQUIREMENTS = ('material', 'material_condition', 'geometry', 'dimensions', 'tolerances', 'quantity', 'production_target')
# Exact, conservative aliases. No stemming or fuzzy matching of distinct processes.
ALIASES = {'thread roll': 'thread rolling', 'roll threading': 'thread rolling',
           'thread cut': 'thread cutting', 'cut threading': 'thread cutting',
           'thread turn': 'thread cutting', 'thread turning': 'thread cutting',
           'laser cut': 'laser cutting', 'laser cutting': 'laser cutting',
           'deburr': 'deburring', 'inspect': 'inspection'}

def normalize_process(value):
    if value is None or value == '':
        return {'original': value, 'canonical': None, 'status': 'unknown'}
    if not isinstance(value, str):
        raise ValueError('process_name must be a string or null')
    key = re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', value).replace('_', ' ').replace('-', ' ')).strip().casefold()
    return {'original': value, 'canonical': ALIASES.get(key, key),
            'status': 'alias_normalized' if key in ALIASES else 'lexically_normalized_unclassified'}


INSPECTION_HEAD = re.compile(r'(?:final |visual |dimensional )?inspect(?:ion)?\b')
OTHER_ACTION = re.compile(r'(?:\band\b|\bthen\b|[&+;])\s*(?:then\s+)?(?:deburr|cut|weld|bend|grind|drill|machin|polish|clean|wash|pack|assembl|paint|'
                          r'coat|plate|form|press|mill|turn|heat|treat|anneal|harden|temper|lubric|oil|grease|rinse|dry|seal|tap|ream|hone|mark|label)\w*'
                          r'|,\s*(?:deburr|cut|weld|bend|grind|drill|machine|polish|clean|wash|pack|assemble|paint|coat|plate|form|press|mill|turn|'
                          r'heat|anneal|harden|temper|lubricate|oil|grease|rinse|dry|seal|tap|ream|hone|mark|label)\b')


def inspection_only(canonical):
    return canonical == 'inspection' or bool(canonical and INSPECTION_HEAD.match(canonical) and not OTHER_ACTION.search(canonical))


def exclude_inspection_operations(document):
    """Exclude only atomic inspection scope; do not invent acceptance or yield.

    Reconnect known dependencies around omitted nodes within each route. Unknown
    predecessors stay unknown. Compound operations must first be decomposed.
    """
    normalized=normalize_route(document)
    if normalized['dependency_issues']:raise ValueError('Resolve route dependencies before inspection exclusion')
    rows=normalized['operations'];omitted={(o.get('route_id'),o['operation_id']):o for o in rows
        if inspection_only(o['process']['canonical'])}
    def predecessors(route,ids):
        if ids is None:return None
        resolved=[]
        for ident in ids:
            item=omitted.get((route,ident))
            values=predecessors(route,item['dependencies']) if item else [ident]
            if values is None:return None
            resolved.extend(values)
        return list(dict.fromkeys(resolved))
    output=deepcopy(document);output.pop('schema_version',None)
    output['operations']=[]
    for op in rows:
        if (op.get('route_id'),op['operation_id']) in omitted:continue
        raw=deepcopy(op['original']);raw['dependencies']=predecessors(op.get('route_id'),op['dependencies'])
        output['operations'].append(raw)
    output['scope_exclusions']=[{'operation':deepcopy(o['original']),
        'reason':'Inspection scope excluded by caller; no acceptance measurement performed'} for o in omitted.values()]
    output['acceptance_verification']='not_established_by_scope_exclusion'
    return output

def requirement(value, path, issues):
    """Recursively preserve arbitrary properties; only explicit scalar observations convert."""
    if value is None or value == '' or value == {} or value == []:
        issues.append({'path': path, 'reason': 'absent', 'status': 'unknown'})
        return None
    if isinstance(value, list):
        return [requirement(v, f'{path}[{i}]', issues) for i, v in enumerate(value)]
    if isinstance(value, dict):
        if 'value' in value or 'unit' in value:
            original = deepcopy(value)
            if value.get('value') is None or not value.get('unit'):
                issues.append({'path': path, 'reason': 'missing_value_or_unit', 'status': 'unknown'})
                return {'status': 'unknown', 'original': original, 'normalized': None}
            # Preserve metadata outside the unit engine's deliberately strict observation schema.
            observation = {k: v for k, v in value.items() if k in
                           ('value','unit','quantity_kind','role','subject_id','source','basis')}
            try:
                result = normalize_measurement(observation)
                return {'status': 'normalized', 'original': original, 'normalized': result}
            except (ValueError, TypeError, ArithmeticError) as exc:
                issues.append({'path': path, 'reason': str(exc), 'status': 'unresolved_measurement',
                               'resolver': 'backend/app/core/measurements.py'})
                return {'status': 'unresolved', 'original': original, 'normalized': None}
        return {k: requirement(v, f'{path}.{k}', issues) for k, v in value.items()}
    if any(f'requirements.{k}' in path for k in ('dimensions','tolerances','quantity','production_target')):
        issues.append({'path': path, 'reason': 'measurement_not_structured; supply value and unit', 'status': 'unknown'})
    return deepcopy(value)

def stage2_operations(document):
    """Lossless source envelope plus explicitly attributed projection into operation records."""
    for ci, component in enumerate(document['components']):
        interp = component.get('interpretation') or {}
        for collection in ('reference_candidates', 'capability_candidates'):
            for ri, route in enumerate(component.get(collection, [])):
                route_id = f"{component['component_id']}:{collection}:{ri}"
                for si, step in enumerate(route.get('steps', [])):
                    part_req = {k: deepcopy(component.get(k)) for k in REQUIREMENTS}
                    part_req['material'] = part_req['material'] or interp.get('effective_material')
                    if isinstance(part_req['material'],str):
                        part_req['material']=part_req['material'].strip(' ;')
                    specs=list(dict.fromkeys(str(v).strip() for record in component.get('source_specifications',[])
                        for k,v in record.items() if re.sub(r'[_\s]+',' ',k.lower()) in
                        {'proposed grade or spec','specification','grade'} and str(v).strip()))
                    if len(specs)==1:
                        part_req['material_specification']=specs[0]
                        part_req['material_specification_source']=deepcopy(component.get('source_specifications'))
                        temper=re.fullmatch(r'\d{4}\s*-\s*(T\d+|H\d+|O)',specs[0],re.I)
                        if temper and not part_req['material_condition']:
                            part_req['material_condition']=temper[1].upper()
                    elif specs:
                        part_req['material_specification_conflicts']=specs
                    part_req['quantity'] = component.get('quantity_as_stated')
                    # Source retained mass is not a part count, blank mass or throughput target.
                    if component.get('retained_mass_kg') is not None:
                        part_req['retained_mass'] = {'value': component['retained_mass_kg'], 'unit':'kg',
                                                     'quantity_kind':'mass','basis':'component retained mass as stated'}
                    constraints = component.get('machine_constraints') or {}
                    dimensions = {k[:-3]: {'value':v, 'unit':'mm', 'quantity_kind':'length',
                                  'source':{'field':'machine_constraints.'+k}}
                                  for k,v in constraints.items() if k.endswith('_mm')}
                    if part_req['dimensions'] is None and dimensions:
                        part_req['dimensions'] = dimensions
                    if part_req['dimensions'] is None:
                        description=str(component.get('description') or '')
                        vectors=[]
                        for clause in re.split(r'[;\n]',description):
                            match=re.fullmatch(r'\s*(?:(L\s*[x×]\s*W\s*[x×]\s*T)\s*[:=]?\s*)?(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|inch)\s*',clause,re.I)
                            if match:vectors.append(match)
                        if len(vectors)==1 and (vectors[0][1] or re.search(r'\bplate\b',description,re.I)):
                            vector=vectors[0]
                            if all(float(vector[i])>0 for i in (2,3,4)):
                                basis='explicit L x W x T' if vector[1] else 'plate dimension order L x W x T; engineering review required'
                                part_req['dimensions']={axis:{'value':float(vector[i]),'unit':vector[5].lower(),
                                    'quantity_kind':'length','basis':basis,'source':{'field':'component.description','quote':vector[0].strip()}}
                                    for axis,i in [('length',2),('width',3),('thickness',4)]}
                    # Do not promote inferred features/stock state to declared geometry or condition.
                    part_req['source_interpretation'] = deepcopy(interp)
                    part_req['source_constraints'] = deepcopy(component.get('machine_constraints'))
                    if 'cad_planning' in component:
                        # Preserve this operation's CAD dimensions, never a prose
                        # envelope or dimensions belonging to another feature.
                        part_req['dimensions'] = {k: {'value': v['value'], 'unit': v['unit'],
                            'quantity_kind': v['quantity_kind'], 'source': {'feature_id': step.get('feature_id'),
                            'cad_definition_id': step.get('cad_definition_id')}}
                            for k, v in step.get('feature_constraints', {}).items()
                            if v.get('status')=='resolved' and v.get('quantity_kind')=='length'} or None
                    yield dict(operation_id=step.get('step_id') or f'{route_id}:step:{si+1}',
                               operation_id_basis='source' if step.get('step_id') else 'generated_source_position',
                               route_id=route_id, part_id=component['component_id'], part_name=component.get('description'),
                               process_name=(step.get('process_id') if 'cad_planning' in component else
                                             step.get('process') or step.get('operation') or step.get('process_id')),
                               dependencies=deepcopy(step.get('requires')), sequence=step.get('sequence'),
                               intended_transformation=step.get('goal'), requirements=part_req,
                               source_pointer=f'/components/{ci}/{collection}/{ri}/steps/{si}',
                               route_selection='alternative_not_selected', source_step=deepcopy(step),
                               route_scope=deepcopy(route.get('scope_coverage')), route_step_index=si,
                               source_references=deepcopy(component.get('source_references', [])))

def normalize_route(document):
    if not isinstance(document, dict):
        raise ValueError('Route document must be an object')
    if 'operations' in document:
        raw_ops = document['operations']
        if not isinstance(raw_ops, list): raise ValueError('operations must be a list')
    elif isinstance(document.get('components'), list):
        raw_ops = list(stage2_operations(document))
    else: raise ValueError('Expected operations or Stage 2 components')
    operations=[]; seen=set(); errors=[]
    for index, raw in enumerate(raw_ops):
        if not isinstance(raw, dict): raise ValueError(f'Operation {index} must be an object')
        ident=raw.get('operation_id')
        if not isinstance(ident,str) or not ident.strip(): raise ValueError(f'Operation {index} requires operation_id')
        route=raw.get('route_id')
        if route is not None and not isinstance(route,str):raise ValueError('route_id must be a string or null')
        key=(route,ident)
        if key in seen: raise ValueError(f'Duplicate operation ID within route: {key}')
        seen.add(key)
        dependencies=raw.get('dependencies')
        if dependencies is not None and (not isinstance(dependencies,list) or any(not isinstance(d,str) for d in dependencies)):
            raise ValueError(f'{ident}: dependencies must be a list of IDs or null')
        gaps=[]
        req=raw.get('requirements') or {}
        if not isinstance(req,dict):raise ValueError('requirements must be an object')
        normalized={k:requirement(req.get(k),f'requirements.{k}',gaps) for k in REQUIREMENTS}
        normalized.update({k:requirement(v,f'requirements.{k}',gaps) for k,v in req.items() if k not in REQUIREMENTS})
        op=deepcopy(raw)
        op.update(process=normalize_process(raw.get('process_name')),requirements=normalized,
                  dependencies=deepcopy(dependencies),unresolved=gaps,original=deepcopy(raw))
        for field in ('part_id','part_name','intended_transformation','dependencies'):
            op.setdefault(field,None)
            if op[field] is None or op[field]=='':gaps.append({'path':field,'reason':'absent','status':'unknown'})
        if op['process']['canonical'] is None:gaps.append({'path':'process_name','reason':'absent','status':'unknown'})
        operations.append(op)
    lookup={(o.get('route_id'),o['operation_id']):o for o in operations}
    graph={}
    for key,op in lookup.items():
        graph[key]=[]
        for dep in op['dependencies'] or []:
            target=(key[0],dep)
            if target not in lookup:errors.append({'operation_id':key[1],'route_id':key[0],'dependency':dep,'reason':'unresolved_dependency'})
            else:graph[key].append(target)
    # Iterative topological check avoids recursion limits on large manufacturing routes.
    indegree={k:len(set(v)) for k,v in graph.items()}; consumers={k:[] for k in graph}
    for k,deps in graph.items():
        for d in set(deps):consumers[d].append(k)
    ready=[k for k,n in indegree.items() if n==0]; visited=0
    while ready:
        k=ready.pop();visited+=1
        for n in consumers[k]:
            indegree[n]-=1
            if indegree[n]==0:ready.append(n)
    if visited!=len(graph):errors.append({'reason':'dependency_cycle','affected_operations':[{'route_id':k[0],'operation_id':k[1]} for k,n in indegree.items() if n]})
    return {'schema_version':VERSION,'operations':operations,'dependency_issues':errors,
            'source_document':deepcopy(document),'summary':{'operations':len(operations),
            'unresolved_fields':sum(len(o['unresolved']) for o in operations),'dependency_issues':len(errors)},
            'limitations':['No route selection or machine discovery.',
             'Unknown process vocabulary is retained; synonyms are conservative, not exhaustive.',
             'Sequence order alone does not establish dependencies.',
             'Unstructured measurements remain unresolved; no dimensions or units are invented.']}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path);parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    if args.input.resolve()==args.output.resolve():parser.error('Input and output must differ')
    content=args.input.read_bytes();result=normalize_route(json.loads(content))
    result['source']={'path':str(args.input.resolve()),'sha256':hashlib.sha256(content).hexdigest()}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps(result['summary']))
if __name__=='__main__':main()
