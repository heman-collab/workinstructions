"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

from copy import deepcopy

from decimal import Decimal

import hashlib

import json

from pathlib import Path

import re

from .process_reference_matching import fit_index, rank, normalize

from .process_workflow import recommend_processes

from .scope_coverage import component_scope


VERSION = 'stonair-reconstruction-1'

KNOWLEDGE_PATH = Path(__file__).with_name('manufacturing_reference.json')


EXTRA_ALIASES = {
    'AL_6061': ['aluminum', 'aluminium', 'aluminum 6061', 'aluminium 6061', '6061', 't6061'],
    'AL_CASE': ['aluminum cell casing sheet'], 'AL_FOIL': ['aluminum foil', 'aluminium foil'],
    'CU': ['copper'], 'CU_FOIL': ['copper foil'], 'NI': ['nickel'], 'ZN': ['zinc'],
    'STEEL': ['steel', 'carbon steel', 'alloy steel'], 'SS304': ['stainless steel', '304 stainless', 'ss304'],
    'ALUMINA': ['alumina', 'aluminium oxide'], 'SI': ['silicon', 'semiconductor silicon'],
    'PDMS': ['silicone', 'silicone rubber'], 'SILICA': ['silica'],
    'GLASS': ['glass fibre', 'glass fiber', 'fiberglass'], 'EPOXY': ['epoxy'],
    'LFP': ['lfp', 'lifepo4', 'lithium iron phosphate'], 'PP': ['polypropylene'],
    'PE': ['polyethylene'], 'PET': ['polyethylene terephthalate'], 'PA66': ['nylon 66', 'polyamide 66'],
    'PBT': ['polybutylene terephthalate'], 'EPDM': ['epdm rubber'], 'BRASS': ['brass'],
    'AG': ['silver'], 'AU': ['gold'], 'SN': ['tin'], 'WATER': ['deionized water'],
    'EG': ['ethylene glycol'], 'SOLDER': ['sac solder', 'tin silver copper solder'],
}

def load_knowledge(path=KNOWLEDGE_PATH):
    k = json.loads(Path(path).read_text(encoding='utf-8'))
    equipment = {e['id'] for e in k['equipment']}
    if len(equipment) != len(k['equipment']):
        raise ValueError('Duplicate equipment evidence key')
    for r in [*k['templates'], *k['integration'].values()]:
        if not r['steps']:
            raise ValueError('Empty reference route')
        for s in r['steps']:
            if set(s['equipment_ids']) - equipment:
                raise ValueError('Unknown equipment evidence key')
    for key in k['integration']:
        seen = set()
        while key != 'END':
            if key in seen or key not in k['integration']:
                raise ValueError('Broken / cyclic reference integration path')
            seen.add(key)
            key = k['integration'][key]['next']
    for t in k['templates']:
        if t['integration_start'] not in k['integration']:
            raise ValueError('Unknown integration entry')
    return k

def material_keys(row, knowledge):
    """Resolve explicit names, never use BOM process hints or an opaque new ID."""
    text = normalize(row['fields'].get('material', ''))
    hits = []
    for key, material in knowledge['materials'].items():
        aliases = [material['name'], *EXTRA_ALIASES.get(key, [])]
        # Short symbols such as SI / SN are accepted only as a whole stated label.
        if text == normalize(key):
            hits.append((len(text), key))
        for alias in aliases:
            alias = normalize(alias)
            if alias and re.search(r'\b' + re.escape(alias) + r'\b', text):
                hits.append((len(alias), key))
    # Keep the longest matching name: aluminum oxide must not become aluminum.
    resolved = {key for length, key in hits if length == max((n for n, _ in hits), default=0)}
    declared = str(row['fields'].get('material_id', '')).upper()
    if declared in knowledge['materials']:
        if text and not resolved:
            return set(), 'material_id_name_conflict'
        if resolved and declared not in resolved:
            # Specific catalog descriptions disambiguate foil / sheet / bulk forms.
            if normalize(knowledge['materials'][declared]['name']) != text:
                return set(), 'material_id_name_conflict'
        return {declared}, None
    return resolved, None if resolved else 'material_not_in_reference_vocabulary'

def prepare_process_discovery(result):
    """Emit duties for the next agent. Never qualify machines from a fixed brochure list."""
    requests=[]
    source={row['component_id']:row for row in result['source_rows']}
    def prepare(step, component, route, rank, source_ids, constraints, kind):
        process=step.get('operation') or step.get('process_id','').replace('_',' ')
        route_reference={'component_id':component,'route_id':route,'route_rank':rank,
                         'sequence':step.get('sequence'),'kind':kind,'condition':step.get('condition','')}
        request_id=hashlib.sha256(json.dumps(route_reference,sort_keys=True).encode()).hexdigest()[:24]
        materials=sorted({source[i]['fields'].get('material','') for i in source_ids if i in source})
        requests.append({'request_id':request_id,'process':process,'material':'; '.join(materials),
                         'industry':result['product_context'],'constraints':{**constraints,'material':'; '.join(materials)},
                         'source_ids':source_ids,'route_reference':route_reference,
                         'shared_process_key':step.get('shared_process_key')})
        if 'cad_definition_id' in step:
            # Preserve feature ownership instead of inventing a flat machine
            # envelope. Existing discovery consumers can inspect this payload;
            # feature-aware qualification remains a separate downstream task.
            requests[-1].update(cad_definition_id=step['cad_definition_id'],feature_id=step['feature_id'],
                feature_constraints=deepcopy(step['feature_constraints']),
                feature_source_reference=step['source_reference'],source_face_ids=deepcopy(step['source_face_ids']),
                feature_qualification_status='not_assessed')
        step['discovery_request_id']=request_id
        step['machine_selection_status']='awaiting_process_discovery'
        step['selected_machine_ids']=[]
        if 'machines' in step:step['machines']=[]
        if 'candidates' in step:step['candidates']=[]
        if 'equipment_ids' in step:step['equipment_ids']=[]
    for component in result['components']:
        for rank,route in enumerate(component['reference_candidates'],1):
            for step in route['steps']:
                prepare(step,component['component_id'],route['reference_id'],rank,step['source_ids'],component['machine_constraints'],'reference')
        for rank,route in enumerate(component['capability_candidates'],1):
            for index,step in enumerate(route['steps'],1):
                step.setdefault('sequence',index)
                prepare(step,component['component_id'],route['id'],rank,component['source_ids'],component['machine_constraints'],'capability')
    used={key for c in result['components'] for r in c['reference_candidates'] for key in r['integration_template_path']}
    result['integration_templates']={k:v for k,v in result['integration_templates'].items() if k in used}
    for key,node in result['integration_templates'].items():
        for step in node['steps']:prepare(step,key,'integration:'+key,0,[],{},'integration')
    result['process_machine_requests']=requests
    result['equipment_evidence']=[]
    result['machine_route_assignments']=[]
    result['machine_selection_policy']={'version':'process-first-public-oem-1','brochure_required':True,
        'fixed_catalog_eligibility':False,'trigger':'After process reconstruction',
        'requirement':'Discover OEM products for each duty, then retrieve a directly linked matching public PDF',
        'sales_caveat':'Unknown model sales remain unknown; publication does not prove local stock'}
    result['summary'].update(machine_discovery_requests=len(requests),machine_route_links=0)
    return result

def reconstruct(parsed, *, product_name='Mechanical product', product_context='generic', limit=3, prepare_discovery=True, cad_inputs=None):
    if product_context not in {'generic', 'battery'}:
        raise ValueError('product_context must be generic or battery')
    if not 1 <= limit <= 5:
        raise ValueError('limit must be between 1 and 5')
    ids = [r['component_id'] for r in parsed['rows']]
    if not ids:
        raise ValueError('No BOM material/component rows found')
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate source IDs')
    knowledge = load_knowledge()
    index = fit_index([{'id': t['id'], 'text': t['description']} for t in knowledge['templates']])
    baseline = recommend_processes(parsed, product_name=product_name, cad_inputs=cad_inputs)
    sources = {r['component_id']: r for r in parsed['rows']}
    components = []
    mapped = []
    for record in baseline['components']:
        source_ids = [c['id'] for c in record['constituents']] or ([record['component_id']] if record['component_id'] in sources else [])
        if not source_ids:
            continue  # Virtual parents remain in the original hierarchy below.
        mapped.extend(source_ids)
        source_rows = [sources[i] for i in source_ids]
        description = str(source_rows[0]['fields'].get('description', ''))
        resolved = {r['component_id']: material_keys(r, knowledge) for r in source_rows}
        material_set = set().union(*(keys for keys, _ in resolved.values()))
        lexical = {x['id']: x['similarity'] for x in rank(index, description, len(knowledge['templates']))}
        candidates = []
        fatal = bool(record['requirement_error'] or record['dimension_error'] or any(g in record['gaps'] for g in ['duplicate_component_id', 'parent_cycle', 'conflicting_engineering_requirements', 'missing_material_and_description']))
        raw_states = {str(v).lower() for r in source_rows for k, v in r.get('raw_fields', {}).items() if normalize(k) == 'blank state'}
        if not fatal and 'finished_part' not in raw_states:
            for template in knowledge['templates']:
                reference_materials = set(template['material_keys'])
                overlap = material_set & reference_materials
                # Never force an unknown description or incompatible material into a route.
                if not overlap or lexical[template['id']] < 0.32:
                    continue
                coverage = len(overlap) / len(reference_materials | material_set)
                score = .75 * lexical[template['id']] + .25 * coverage
                if score < .45:
                    continue
                missing = sorted(reference_materials - material_set)
                unmatched = [ident for ident, (keys, _) in resolved.items() if not keys & reference_materials]
                warnings = ['Authored reference scenario, not a verified factory route or calibrated probability.',
                            'Part geometry, grade, recipe, tooling, cycle time and full machine suitability require review.']
                if missing:
                    warnings.append('Reference constituents absent from this BOM: ' + ', '.join(missing))
                if unmatched:
                    warnings.append('No reference processing assigned to source IDs: ' + ', '.join(unmatched))
                steps = []
                for s in template['steps']:
                    affected = [ident for ident, (keys, _) in resolved.items() if keys & set(s['material_keys'])]
                    if not affected:
                        continue
                    machines, rejected = [], []
                    steps.append({'sequence': s['sequence'], 'operation': s['operation'], 'source_ids': affected,
                                  'shared_process_key': s['shared_process_key'], 'machines': machines,
                                  'rejected_machines': rejected, 'condition': s['condition'], 'energy_kwh': None})
                integration = []
                if product_context == 'battery':
                    key = template['integration_start']
                    while key != 'END':
                        integration.append(key)
                        key = knowledge['integration'][key]['next']
                else:
                    warnings.append('Battery integration omitted: generic product context. Preserve supplied parent hierarchy.')
                candidates.append({'reference_id': template['id'], 'reference_description': template['description'],
                                   'similarity': round(score, 6), 'similarity_kind': 'uncalibrated_text_and_material_overlap',
                                   'description_similarity': round(lexical[template['id']], 6),
                                   'material_overlap': sorted(overlap), 'missing_reference_materials': missing,
                                   'unmatched_source_ids': unmatched, 'status': 'review_required',
                                   'starting_boundary': template['boundary'], 'steps': steps,
                                   'integration_template_path': integration, 'warnings': warnings})
        candidates.sort(key=lambda c: (-c['similarity'], c['reference_id']))
        selected = candidates[:limit]
        is_cad = 'cad_planning' in record
        reference_suggestions = selected if is_cad else []
        if is_cad:
            # A reference's lexical/material score cannot establish coverage of
            # measured CAD features. Keep suggestions available without making
            # them selectable substitutes for the structured candidate path.
            selected = []
        status = 'invalid_input' if fatal else 'supplied_finished_part' if 'finished_part' in raw_states else 'candidates_for_review' if selected or record['routes'] else 'unresolved'
        if is_cad:
            status = 'invalid_input' if fatal else 'candidates_for_review' if record['routes'] else 'unresolved'
        components.append({'component_id': record['component_id'], 'parent_id': record['parent_id'],
                           'description': description, 'source_ids': source_ids, 'retained_mass_kg': record['retained_mass_kg'],
                           'quantity_as_stated': record['quantity_as_stated'], 'status': status,
                           'material_resolution': {i: {'keys': sorted(k), 'gap': g} for i, (k, g) in resolved.items()},
                           'source_specifications': [{k: v for k, v in r.get('raw_fields', {}).items() if normalize(k) in {'proposed grade or spec', 'specification', 'grade', 'blank state'}} for r in source_rows],
                           'reference_candidates': selected, 'capability_candidates': record['routes'], 'selected_candidate': None,
                           'interpretation': record['interpretation'], 'machine_constraints': record['machine_constraints'],
                           'missing_requirements': record['missing_requirements'], 'unsupported_features': record['unsupported_features'],
                           'gaps': record['gaps'], 'dimension_error': record['dimension_error'], 'requirement_error': record['requirement_error'],
                           'source_references': record['source_references']})
        if is_cad:
            components[-1].update(cad_planning=deepcopy(record['cad_planning']),
                geometry_variants_require_review=record['geometry_variants_require_review'],
                reference_suggestions=deepcopy(reference_suggestions),
                reference_applicability='held_pending_feature_stock_and_material_validation',
                cad_scope_status='not_assessed')
            for suggestion in components[-1]['reference_suggestions']:
                suggestion['status']='not_eligible_for_cad_route_selection'
                suggestion.setdefault('warnings',[]).append('Text/material similarity does not validate CAD feature coverage or stock compatibility.')
    if sorted(mapped) != sorted(ids):
        raise ValueError('Source mapping lost or duplicated a material ID')
    for component in components:
        component['scope_coverage'] = component_scope(component)
        if 'cad_planning' in component:
            component['cad_scope_status'] = component['scope_coverage']['cad_scope_status']
    # For hierarchical BOMs parent masses can overlap children. Never call this a product total.
    known = [Decimal(r['stated_mass_kg']) for r in parsed['rows'] if r['stated_mass_kg'] is not None]
    reference_ids = {ident for c in components for candidate in c['reference_candidates'] for s in candidate['steps'] for ident in s['source_ids']}
    result = {'version': VERSION, 'knowledge_version': knowledge['version'],
            'knowledge_sha256': hashlib.sha256(KNOWLEDGE_PATH.read_bytes()).hexdigest(),
            'product_name': product_name, 'product_context': product_context,
            'source_file': parsed['source_file'], 'source_sha256': parsed['source_sha256'], 'source_rows': parsed['rows'],
            'components': components, 'hierarchy': [{'component_id': r['component_id'], 'parent_id': r['parent_id'], 'children': r['assembly_requires']} for r in baseline['components']],
            'integration_templates': knowledge['integration'] if product_context == 'battery' else {},
            'equipment_evidence': [],
            'summary': {'source_rows': len(ids), 'component_groups': len(components),
                        'groups_with_reference_candidates': sum(bool(c['reference_candidates']) for c in components),
                        'source_ids_with_reference_steps': len(reference_ids),
                        'groups_with_capability_candidates': sum(bool(c['capability_candidates']) for c in components),
                        'unresolved_groups': sum(c['status'] == 'unresolved' for c in components),
                        'invalid_groups': sum(c['status'] == 'invalid_input' for c in components),
                        'groups_with_uncovered_declared_scope': sum(bool(c['scope_coverage']['uncovered_requirements']) or
                            c['scope_coverage']['status'] in {'no_route','no_route_covers_declared_scope'} for c in components),
                        'source_row_mass_sum_kg': str(sum(known, Decimal(0))), 'missing_source_masses': len(ids)-len(known),
                        'source_mapping_complete': True},
            'limitations': ['No automatic route selection, trained model weights, factory validation or energy calculation; brochure-backed machine choices are provisional.',
                            'Source row mass sum can include parent/child allocations; it is not automatically product mass.',
                            'Reference alternatives are mutually exclusive and must never be summed.',
                            'Shared process keys identify potentially shared work; batch membership and counts require confirmation.',
                            'Battery integration templates are proposed context, not inferred quantities or validated assembly placement.',
                            'BOM activity/process text is ignored. Reference scope is finite; unknowns remain unresolved.']}
    from app.services.assembly_context import apply_assembly_context
    result = apply_assembly_context(result)
    # References carry historical equipment hints; none are Stage 2 selections.
    result['integration_templates'] = deepcopy(result['integration_templates'])
    for node in result['integration_templates'].values():
        for step in node['steps']:step.pop('equipment_ids',None)
    result['stage']='manufacturing_process_reconstruction'
    result['machine_discovery_executed']=False
    if prepare_discovery:
        result = prepare_process_discovery(result)
    return result
