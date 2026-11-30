"""Step 4 adapters: preserve Step 2 context and exact Step 3 machine evidence."""
from copy import deepcopy
import hashlib
import json
import re
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent/'backend'))
from app.core.measurements import normalize_measurement
from app.services.specification_attribution import attribute_specifications
from app.services.brochure_pipeline import fetch_brochure_text

def identity(machine):
    return {k:machine.get(k) for k in ('manufacturer','model','configuration')}

def identity_key(machine):
    # Identity spelling/case must not consume two slots in the five-candidate pool.
    return tuple(' '.join(v.casefold().split()) if isinstance(v,str) else
                 json.dumps(v,sort_keys=True) for v in identity(machine).values())

COMPANY_WORDS={'co','company','ltd','limited','inc','corp','corporation','gmbh','ag','llc','plc','group','machinery',
               'machine','machines','tool','tools','industries','industry','industrial','technology','technologies',
               'equipment','manufacturing','mfg','international','intl','sa','srl','spa','bv'}

def same_machine(a,b):
    """Same model code and configuration, and one maker name contains the other's distinctive words.

    Seen live: 'HAISHU CKG130A' and 'HAISHU Machinery CKG130A' took two of the five slots.
    """
    code=lambda m:re.sub(r'[^a-z0-9]','',str(m.get('model') or '').casefold())
    maker=lambda m:set(re.findall(r'[a-z0-9]+',str(m.get('manufacturer') or '').casefold()))-COMPANY_WORDS
    setup=lambda m:' '.join(str(m.get('configuration') or '').casefold().split())
    if not code(a) or code(a)!=code(b) or setup(a)!=setup(b):return False
    x,y=maker(a),maker(b)
    return bool(x and y) and (x<=y or y<=x)

def machine_entity_check(machine):
    """Reject explicit workpieces; unknown classification remains unresolved.

    This guard does not certify arbitrary web entities. In particular a screw
    *machine* is equipment, whereas a model described only as a screw is not.
    Source quotations are used, not the AI's rationale or requested family.
    """
    declared=machine.get('entity_type')
    if declared in {'finished_product','workpiece','consumable','software','service'}:
        return dict(requirement='machine_entity',status='contradicted',reason='Candidate is a '+declared+', not manufacturing equipment')
    model=str(machine.get('model') or '')
    quotes=[str(machine.get(k) or '') for k in ('model_quote','manufacturer_quote','capability_quote')]
    for source in machine.get('evidence',[]):
        if isinstance(source,dict):
            quotes.extend(str(source.get(k) or '') for k in ('model_quote','manufacturer_quote','capability_quote'))
    # A small conservative lexical rejection, not an exhaustive product taxonomy.
    product=re.search(r'\b(?:screws?|bolts?|nuts?|fasteners?|washers?)\s*$',model,re.I)
    equipment=re.search(r'\b(?:machine|machinery|equipment|lathe|turning center|press|roller)\b',model+' '+' '.join(quotes),re.I)
    if product and not equipment:
        return dict(requirement='machine_entity',status='contradicted',reason='Model identifies a finished fastener; no model-specific equipment evidence')
    tooling=re.search(r'\b(?:dies?|inserts?|punch(?:es)?|blades?|tooling|tool ?holders?|spare parts?|accessories|attachments?)'
                      r'(?:\s+(?:sets?|assembl(?:y|ies)|kits?))?\s*$',model,re.I)
    if tooling and not re.search(r'\b(?:machines?|machinery|press(?:es)?|lathes?)\b',model,re.I):
        return dict(requirement='machine_entity',status='contradicted',reason='Model identifies tooling or an accessory, not the machine that uses it')
    # Manufacturer sites also publish calculators, configurators, apps and
    # documents named after the process; these are web content, not equipment.
    if re.search(r'\b(?:calculators?|configurators?|software|apps?|guides?|brochures?|catalog(?:ue)?s?|manuals?|datasheets?|webinars?|videos?)\s*$',model,re.I):
        return dict(requirement='machine_entity',status='contradicted',reason='Model names web content or a document, not manufacturing equipment')
    return dict(requirement='machine_entity',status='unresolved',reason='Equipment identity requires applicable source review; lexical screening is not certification')

def observation(value):
    if not isinstance(value,dict): return None
    if value.get('status')=='normalized' and isinstance(value.get('normalized'),dict):
        value=value['normalized']
    if 'value' not in value or not value.get('unit'): return None
    return {k:deepcopy(value[k]) for k in ('value','unit','quantity_kind','basis','source') if k in value}

def adapt(document, machines=None):
    """No inferred quantity basis, automatic alternative selection or cross-part joins."""
    rows=document.get('operations')
    if not isinstance(rows,list): raise ValueError('Expected Step 2/shared-format operations')
    seen=set(); discovery={}
    for row in (machines or {}).get('operations',[]):
        key=(row.get('route_id'),row.get('operation_id'))
        if key in discovery: raise ValueError('Duplicate discovery operation key')
        discovery[key]=row
    output=[]
    for raw in rows:
        op=deepcopy(raw); key=(op.get('route_id'),op.get('operation_id'))
        if not isinstance(key[1],str) or not key[1] or key in seen: raise ValueError('Operation IDs must be present and unique within route')
        seen.add(key)
        op['name']=op.get('name') or op.get('process_name') or op.get('operation')
        op.setdefault('requirements',{});op.setdefault('product_state',{})
        op.setdefault('parameters',{});op.setdefault('equipment_families',[])
        op.setdefault('calculation_requests',[]);op.setdefault('conditions',{})
        op.setdefault('scenarios',[]);op.setdefault('candidate_machines',[])
        if not isinstance(op['parameters'],dict): raise ValueError('parameters must be a name → observation mapping')
        # Retained BOM mass is NOT processed mass. A model binding must choose it.
        req=op['requirements']
        if isinstance(req,dict):
            for field in ('retained_mass','quantity'):
                value=observation(req.get(field))
                if value:
                    name='retained_mass' if field=='retained_mass' else 'declared_quantity'
                    op['parameters'].setdefault(name,{**value,'origin':'provided','source_pointer':'/requirements/'+field})
        # Explicit state namespaces keep upstream/current masses from overwriting
        # each other. Model bindings select the intended state and quantity basis.
        for state_name,state in op['product_state'].items():
            if not isinstance(state,dict):continue
            for name,value in (state.get('parameters') or {}).items():
                if isinstance(value,dict):
                    op['parameters'].setdefault(state_name+'.'+name,{**deepcopy(value),'origin':'provided',
                        'source_pointer':'/product_state/'+state_name+'/parameters/'+name})
        discovered=discovery.get(key)
        if discovered:
            if discovered.get('part_id')!=op.get('part_id'): raise ValueError('Machine discovery part ID does not match operation')
            for family in discovered.get('family_results',[]):
                for candidate in family.get('candidates',[]):
                    op['candidate_machines'].append({**deepcopy(candidate),'equipment_family':deepcopy(family['equipment_family']),
                        '_source_evidence_directory':(machines or {}).get('source_evidence_directory')})
        op['context']={k:deepcopy(op.get(k)) for k in ('name','part_id','part_name','route_id','requirements','product_state','equipment_families','rationale','assumptions','suitability_assumptions','dependencies')}
        output.append(op)
    return output

# Map physical specification ROLES, not machines or product families.
def parameter_name(spec):
    role=spec['role']; unit=spec['measurement']['unit']; qualifiers=set(spec.get('qualifiers',[]))
    if role=='electrical_input':
        return 'operating_input_power' if 'average' in qualifiers and not qualifiers.intersection({'maximum','max','peak','rated'}) else 'rated_input_power'
    # nameplate ratings are only used as rated power (with a load factor)
    if role in RATED_POWER_BASIS:return 'rated_input_power'
    if role=='production_rate':
        for name,target in [('mass_rate','kg/s'),('count_rate','piece/s')]:
            try: normalize_measurement({'value':1,'unit':unit},target);return name
            except ValueError: pass
    if role=='batch_capacity':
        for name,target in [('batch_mass_capacity','kg'),('batch_volume_capacity','m**3')]:
            try: normalize_measurement({'value':1,'unit':unit},target);return name
            except ValueError: pass
    if role.startswith('workpiece_') and not qualifiers.intersection({'maximum','max'}):
        return None  # A nominal workpiece dimension is not a machine envelope.
    return {'cycle_time':'cycle_time','feed_speed':'feed_speed','workpiece_length':'max_length',
            'workpiece_width':'max_width','workpiece_height':'max_height','workpiece_thickness':'max_thickness',
            'workpiece_diameter':'max_diameter','workpiece_mass':'max_mass'}.get(role)

# real specs, but not what the machine draws - reported, not used
UNUSED_POWER_ROLES={'optical_output':'laser/optical output, not electrical input',
    'mechanical_output':'shaft or motor output, not electrical input',
    'thermal_output':'heat output, not electrical input','electrical_output':'electrical output, not input',
    'heating_power_unspecified':'heating power with unstated input/output meaning',
    'input_power_unspecified':'input power with unstated electrical meaning',
    'output_power_unspecified':'output power, not electrical input','apparent_input':'apparent power (kVA), needs power factor'}

# nameplate ratings we can use as rated input, and what each one covers
RATED_POWER_BASIS={
    'installed_power':'Whole-machine installed/nameplate electrical rating; rated-power scenario with a load factor, not measured or average demand.',
    'main_drive_rating':'Main-drive (spindle/main motor) nameplate rating, a shaft-output rating: electrical input is higher by motor and drive '
                        'losses, and other drives and auxiliaries are excluded, so energy from it is a lower-bound scenario.'}
RATED_POWER_PREFERENCE=('electrical_input','installed_power','main_drive_rating')

# Laser source efficiency stated by the source, e.g. 'electro-optical conversion efficiency: 35%'.
EFFICIENCY_LABEL=re.compile(r'(?:electro[-\s]?optical|wall[-\s]?plug|photo[-\s]?electric(?:al)?|electrical[-\s]to[-\s]optical)\s+(?:conversion\s+)?efficiency',re.I)
STATED_PERCENT=re.compile(r'(?P<q>[≥≤><]=?|up\s+to|min\.?|max\.?|approx\.?|~)?\s*(?P<v>\d{1,2}(?:\.\d+)?)\s*%',re.I)
LASER_SOURCE_BASIS=('Laser source electrical input = stated laser output / stated efficiency. Covers the laser source only: '
                    'chiller, motion drives and extraction are not included, so it is a lower bound for the whole machine.')

def stated_efficiency(text,pages,model):
    """Efficiency values the source states for this model: (fraction, qualifier, quote)."""
    from app.services.specification_attribution import model_is_mentioned, model_identity_terms, _identity_pattern, _MODEL_TOKEN
    found=[]
    def percent(cell):
        m=STATED_PERCENT.search(cell)
        return (float(m['v'])/100,' '.join((m['q'] or '').split())) if m else None
    for line in (text or '').splitlines():
        label=EFFICIENCY_LABEL.search(line)
        if not label or not model_is_mentioned(line,model):continue
        rest=line
        for name in model_identity_terms(model):rest=_identity_pattern(name).sub('',rest)
        if _MODEL_TOKEN.search(rest):continue  # another model on the same line
        value=percent(line[label.end():])
        if value:found.append((*value,line.strip()[:300]))
    for page in pages or []:
        for table in page.get('tables',[]):
            rows=[[str(c or '').strip() for c in r] for r in table.get('rows',[]) if r]
            cols=[i for i,c in enumerate(rows[0]) if model_is_mentioned(c,model)] if len(rows)>1 else []
            if len(cols)!=1:continue
            for row in rows[1:]:
                if row and EFFICIENCY_LABEL.search(row[0]) and len(row)>cols[0]:
                    value=percent(row[cols[0]])
                    if value:found.append((*value,' | '.join(row)[:300]))
    return found

ATTRIBUTION_TEXT_LIMIT=250000

def focus_on_model(text,pages,model,window=40):
    """Cut a very large document down to the parts that mention the model.

    Returns (text, pages, note). text is None if the model isn't mentioned at all.
    """
    from app.services.specification_attribution import model_is_mentioned
    size=len(text)+sum(len(str(p.get('text',''))) for p in pages or [])
    if size<=ATTRIBUTION_TEXT_LIMIT and len(pages or [])<=80:return text,pages,None
    def narrow(value):
        lines=str(value).splitlines()
        hits=[i for i,l in enumerate(lines) if model_is_mentioned(l,model)]
        keep=sorted({j for i in hits for j in range(max(0,i-window),min(len(lines),i+window+1))})
        return '\n'.join(lines[j] for j in keep)
    text=narrow(text)
    if pages is not None:
        pages=[dict(p,text=narrow(p.get('text',''))) for p in pages
               if model_is_mentioned(str(p.get('text','')),model) or any(model_is_mentioned(str(c),model) for t in p.get('tables',[]) for r in t.get('rows',[]) for c in r)][:80]
    size=len(text)+sum(len(str(p.get('text',''))) for p in pages or [])
    if not text and not pages:return None,None,'Large document does not mention the model; not attributed'
    if size>ATTRIBUTION_TEXT_LIMIT:return None,None,'Large document still exceeds the attribution budget after narrowing to the model'
    return text,pages,'Large document narrowed to the sections around this model before attribution'

class MachineEvidence:
    def __init__(self, folder, allow_network=False):
        self.folder=Path(folder); self.folder.mkdir(parents=True,exist_ok=True)
        self.allow_network=allow_network;self.cache={}
    def parameters(self,machine):
        key=json.dumps(machine,sort_keys=True)
        if key in self.cache:return deepcopy(self.cache[key])
        values={}; gaps=[]; sources=[]; mid=identity(machine); optical=[]; efficiencies=[]
        if not mid['manufacturer'] or not mid['model']:
            return {},['Missing manufacturer/model identity'],[]
        documents=deepcopy(machine.get('technical_sources',[]))
        # Step 3 receipts already contain retrievable artifacts. Reuse them offline
        # only after verifying their recorded hashes and basename-only paths.
        directory=machine.get('_source_evidence_directory')
        if directory:
            for ev in machine.get('evidence',[])[:2]:
                receipt=ev.get('retrieval') or {};name=receipt.get('text_file','')
                try:
                    if not name or Path(name).name!=name:continue
                    path=Path(directory)/name
                    if path.stat().st_size>3*1024*1024:continue
                    raw=path.read_bytes()
                    if hashlib.sha256(raw).hexdigest()!=receipt.get('text_sha256'):raise ValueError('Cached text hash mismatch')
                    pages=None;pdf_name=receipt.get('raw_file','')
                    layout_name=receipt.get('layout_file','')
                    if layout_name and Path(layout_name).name==layout_name:
                        layout_path=Path(directory)/layout_name
                        if layout_path.stat().st_size<=3*1024*1024:
                            layout=layout_path.read_bytes()
                            if hashlib.sha256(layout).hexdigest()!=receipt.get('layout_sha256'):raise ValueError('Cached layout hash mismatch')
                            pages=json.loads(layout).get('pages')
                    if pdf_name and Path(pdf_name).name==pdf_name and pdf_name.endswith('.pdf'):
                        pdf_path=Path(directory)/pdf_name
                        if pdf_path.stat().st_size<=3*1024*1024:
                            pdf=pdf_path.read_bytes()
                            if hashlib.sha256(pdf).hexdigest()!=ev.get('document_sha256'):raise ValueError('Cached document hash mismatch')
                            from app.services.document_intelligence import extract_brochure_structure
                            pages=extract_brochure_structure(pdf,max_pages=8,model_hints=[mid['model']]).get('pages')
                    documents.append({'text':raw.decode('utf-8'),'pages':pages,'configuration':None,
                        'source':{'url':ev.get('url'),'sha256':ev.get('document_sha256'),'retrieval':receipt,'cache_hash_verified':True}})
                except (OSError,ValueError) as exc:gaps.append('Cached source unavailable: '+str(exc))
        if self.allow_network:
            # product page first, then its linked brochures (power is usually in the PDF)
            linked=[u for e in machine.get('evidence',[])[:2] for u in (e.get('linked_documents') or [])]
            urls=[e['url'] for e in machine.get('evidence',[])[:2] if e.get('url')]+list(dict.fromkeys(linked))[:2]
            for url in urls:
                if any(d.get('pages') and d.get('source',{}).get('url')==url for d in documents):continue
                page=fetch_brochure_text(url,timeout=15,max_bytes=8*1024*1024,max_pages=20,
                    evidence_dir=self.folder,include_structure=True,structure_models=[mid['model']])
                if page.get('error'):gaps.append(page['error']);continue
                documents.append({'text':page.get('text',''),'pages':(page.get('structure') or {}).get('pages'),
                    'source':{'url':page.get('final_url',url),'sha256':page.get('sha256'),'retrieval':page.get('evidence'),
                              'document_role':'linked_technical_document' if url in linked else 'product_page'},
                    'configuration':None})
        for doc in documents[:6]:
            src=doc.get('source') or {}
            if not (src.get('url') or src.get('file')):
                gaps.append('Technical source has no URL/file provenance');continue
            if doc.get('configuration')!=mid['configuration']:
                gaps.append('Source configuration differs from selected configuration');continue
            text,pages,note=focus_on_model(doc.get('text',''),doc.get('pages'),mid['model'])
            if note:gaps.append(note)
            if text is None:continue
            attributed=attribute_specifications(selected_model=mid['model'],text=text,pages=pages,source=src)
            # Keep textual evidence even when no numeric specification parses.
            # Compatibility still applies its own strict model/material checks.
            attributed['textual_evidence']={'lines':text.splitlines(),'source':src,'model':mid['model']}
            efficiencies.extend((*e,src) for e in stated_efficiency(text,pages,mid['model']))
            sources.append(attributed)
            gaps.extend(str(v.get('reason')) for v in attributed.get('unresolved',[])[:15])
            gaps.extend('Conflicting or condition-dependent '+str(v.get('role')) for v in attributed.get('conflicts',[]))
            if mid['configuration'] is None:
                gaps.append('Model-as-published only; exact installed configuration is unresolved')
            for spec in attributed['specifications']:
                if spec['attribution_status']!='explicit_model_evidence':continue
                name=parameter_name(spec)
                if not name:
                    if spec['role'] in UNUSED_POWER_ROLES:
                        m=spec['measurement']['original']
                        if spec['role']=='optical_output':optical.append({'value':m['value'],'unit':m['unit'],'quote':spec['quote'],'source':src})
                        gaps.append(f"{spec['role']} {m['value']} {m['unit']} found ({UNUSED_POWER_ROLES[spec['role']]}); not used as electrical input: {spec['quote'][:120]}")
                    continue
                m=spec['measurement']
                # Limits cannot be silently reinterpreted as typical production rates.
                qualifiers=set(spec.get('qualifiers',[]))
                if name in {'mass_rate','count_rate','cycle_time','feed_speed'} and qualifiers.intersection({'maximum','max','minimum','peak'}):
                    gaps.append(name+': bound is not an operating setpoint');continue
                obs={'value':m['value'],'unit':m['unit'],'origin':'sourced','machine':mid,'role':spec['role'],
                    'basis':spec['condition_text'],'evidence':{**src,'quote':spec['quote'],'location':spec['location'],
                    'attribution_method':spec['attribution_method']},'applicability_conditions':['Source model/configuration and operation conditions apply.']}
                if spec['role'] in RATED_POWER_BASIS:
                    obs['rating_basis']=RATED_POWER_BASIS[spec['role']]
                    obs['applicability_conditions'].append(RATED_POWER_BASIS[spec['role']])
                values.setdefault(name,[]).append(obs)
        # prefer electrical input, then whole-machine rating, then main drive
        if values.get('rated_input_power'):
            best=min(RATED_POWER_PREFERENCE.index(o['role']) for o in values['rated_input_power'] if o['role'] in RATED_POWER_PREFERENCE)
            values['rated_input_power']=[o for o in values['rated_input_power'] if o['role']==RATED_POWER_PREFERENCE[best]]
            if RATED_POWER_PREFERENCE[best]=='main_drive_rating':gaps.append('rated_input_power: '+RATED_POWER_BASIS['main_drive_rating'])
        # Laser pages often give only laser output. Use it only with an efficiency the
        # source states for this model, and say exactly how the number was made.
        if optical and 'rated_input_power' not in values and 'operating_input_power' not in values:
            outputs={round(normalize_measurement({'value':o['value'],'unit':o['unit']},'kW')['value'],6) for o in optical}
            stated={(e[0],e[1]) for e in efficiencies}
            if not efficiencies:
                gaps.append('laser output found but no stated efficiency for this model; electrical input not derived')
            elif len(outputs)!=1 or len({e[0] for e in stated})!=1:
                gaps.append('laser output or stated efficiency has conflicting values; electrical input not derived')
            elif 0<efficiencies[0][0]<=1:
                out=optical[0];eff,qualifier,eff_quote,eff_src=efficiencies[0]
                kw=next(iter(outputs))/eff
                at_least=qualifier.casefold().startswith(('≥','>','min'))
                amount={'range':[round(next(iter(outputs)),4),round(kw,4)]} if at_least else {'value':round(kw,4)}
                values['rated_input_power']=[{**amount,'unit':'kW','origin':'derived_from_sources','machine':mid,
                    'role':'laser_source_input','rating_basis':LASER_SOURCE_BASIS,
                    'basis':f"{out['value']} {out['unit']} laser output / {eff:.0%} stated efficiency",
                    'derivation':{'formula':'electrical input = laser output / efficiency',
                        'laser_output':{'value':out['value'],'unit':out['unit'],'quote':out['quote'],'source':out['source']},
                        'efficiency':{'value':eff,'qualifier':qualifier or None,'quote':eff_quote,'source':eff_src}},
                    'evidence':{**out['source'],'quote':out['quote'],'efficiency_quote':eff_quote},
                    'applicability_conditions':['Source model/configuration and operation conditions apply.',LASER_SOURCE_BASIS]}]
                gaps.append('rated_input_power: '+LASER_SOURCE_BASIS)
                if qualifier:gaps.append(f"rated_input_power: efficiency is stated as '{qualifier} {eff:.0%}', so the derived input is a bound, not a typical value")
        # Conflicting sources are withheld, not averaged or chosen by document order.
        resolved={}
        for name,observations in values.items():
            unique={('range',tuple(o['range']),o['unit']) if 'range' in o else
                    (normalize_measurement({'value':o['value'],'unit':o['unit']})['si_base']['value'],
                     normalize_measurement({'value':o['value'],'unit':o['unit']})['si_base']['unit']) for o in observations}
            if len(unique)!=1:gaps.append(name+': conflicting sourced values');continue
            resolved[name]={**observations[0],'all_evidence':[o['evidence'] for o in observations]}
        result=(resolved,gaps,sources);self.cache[key]=deepcopy(result);return result

MATERIAL_ALIASES={'aluminium':('aluminium','aluminum'),'aluminum':('aluminium','aluminum')}
MATERIAL_FILLER={'alloy','alloys','grade','material','materials','test','assumption','provided','stock','condition','product','requirement',
                 'specification','specifications','column','stated','assumed','unknown','note','basis','source'}

def material_terms(requirements):
    """Material words to look for on a page, e.g. 'aluminium', '6061'."""
    text=' '.join(str(requirements.get(k) or '') for k in ('material','material_specification'))
    terms=[]
    # keep grade codes whole (C11000, 6061)
    for word in re.findall(r'[A-Za-z]{4,}|\b[A-Za-z]?\d{4,5}\b',text):
        word=word.casefold()
        if word in MATERIAL_FILLER:continue
        for alias in MATERIAL_ALIASES.get(word,(word,)):
            if alias not in terms:terms.append(alias)
    return terms

def material_named(quote,materials):
    groups={MATERIAL_ALIASES.get(t,(t,)) for t in materials if not re.search(r'\d',t)}
    return bool(groups) and all(any(re.search(r'\b'+re.escape(a),quote,re.I) for a in g) for g in groups)

ACTION_FILLER={'machine','machines','equipment','system','systems','unit','units','line','lines','with','from','into','that','this',
               'external','internal','required','capability','operation','process','processing','general','purpose'}

def word_stem(word):
    word=word.casefold()
    for ending in ('ings','ing','ers','er','es','ed','s'):
        if word.endswith(ending) and len(word)-len(ending)>=3:
            word=word[:-len(ending)];break
    return word[:-1] if len(word)>3 and word[-1]==word[-2] else word

def action_stems(operation):
    words=' '.join(str(f.get(k) or '') for f in operation.get('equipment_families',[]) for k in ('name','required_capability'))
    return {word_stem(w) for w in re.findall(r'[A-Za-z]{4,}',words) if w.casefold() not in ACTION_FILLER}

def evidence_lines(machine,parameters):
    """Quotes we already have for this model (discovery + sourced specs)."""
    lines=[]
    for ev in machine.get('evidence',[]):
        if isinstance(ev,dict):lines.extend(str(ev.get(k) or '') for k in ('model_quote','capability_quote'))
    for value in parameters.values():
        if isinstance(value,dict) and value.get('origin')=='sourced':lines.append(str((value.get('evidence') or {}).get('quote') or ''))
    return [l for l in lines if l]

SUITABILITY_ORDER={'supported':0,'conditional':1,'insufficient_evidence':2,'incompatible':3}

# Only metal vs non-metal. Steel vs aluminium is not decided here.
MATERIAL_CLASSES={'metal':r'\b(?:metals?|metallic|steels?|stainless|alumin(?:i)?um|copper|brass|bronze|titanium|iron|sheet metal)\b',
                  'non_metal':r'\b(?:plastics?|polymers?|rubber|wood(?:en)?|glass|composites?|foam|textiles?)\b'}

def material_class(text):
    found={name for name,pattern in MATERIAL_CLASSES.items() if re.search(pattern,text,re.I)}
    return found.pop() if len(found)==1 else None

def suitability(checks):
    """Overall verdict for a machine from its checks.

    incompatible - something is contradicted
    supported - everything is supported
    conditional - some support or mentions, nothing against
    insufficient_evidence - nothing found
    """
    groups={s:[c.get('requirement') for c in checks if c.get('status')==s and c.get('requirement')!='machine_entity']
            for s in ('supported','indicated','unresolved','contradicted')}
    if any(c.get('status')=='contradicted' for c in checks):status='incompatible'
    elif groups['supported'] and not groups['indicated'] and not groups['unresolved']:status='supported'
    elif groups['supported'] or groups['indicated']:status='conditional'
    else:status='insufficient_evidence'
    return {'status':status,**groups,
            'basis':'Exact configuration assessments support; model-scoped source mentions only indicate; absence of contradiction is not compatibility.'}

def compatibility(operation,machine,parameters,technical_evidence=None):
    """Check known numerical envelope; unknown material/tooling remains explicit."""
    checks=[machine_entity_check(machine)];req=operation.get('requirements') or {}
    materials=material_terms(req)
    scoped_limits=[limit for document in technical_evidence or [] for limit in document.get('material_limits',[])
                   if limit.get('model')==machine.get('model') and material_named(limit.get('material',''),materials)]
    dims=req.get('dimensions') or {}
    if isinstance(dims,dict):
        for field in ('length','width','height','diameter','thickness'):
            val=observation(dims.get(field));limit=parameters.get('max_'+field)
            if not val:continue
            if not limit and field=='thickness' and scoped_limits:
                try:
                    required=normalize_measurement(val,'mm')['value']
                    capacities=[normalize_measurement({'value':v['value'],'unit':v['unit']},'mm')['value'] for v in scoped_limits]
                    checks.append({'requirement':field,'status':'indicated' if required<=min(capacities) else 'unresolved',
                        'required':required,'unit':'mm','configuration_limits':scoped_limits,
                        'reason':'Within all published power variants; installed configuration and source conditions still require verification' if required<=min(capacities) else 'Capacity depends on power variant; select and verify installed configuration'})
                except ValueError as exc:checks.append({'requirement':field,'status':'unresolved','reason':str(exc)})
                continue
            if not limit:checks.append({'requirement':field,'status':'unresolved','reason':'No model-specific dimensional envelope'});continue
            # thickness limits depend on material (a steel limit says nothing about aluminium)
            quote=str((limit.get('evidence') or {}).get('quote') or '')
            if field=='thickness' and not material_named(quote,materials):
                checks.append({'requirement':field,'status':'unresolved','limit_quote':quote,
                               'reason':'Thickness capacity is material dependent; the sourced limit does not state the requested material'})
                continue
            try:
                a=normalize_measurement(val,'m')['value'];b=normalize_measurement({'value':limit['value'],'unit':limit['unit']},'m')['value']
                checks.append({'requirement':field,'status':'contradicted' if a>b else 'supported','required':a,'limit':b,'unit':'m','evidence':limit['evidence']})
            except ValueError as exc:checks.append({'requirement':field,'status':'unresolved','reason':str(exc)})
    if machine.get('applicability')=='unsuitable':checks.append({'requirement':'operation','status':'contradicted','reason':'Step 3 marked machine unsuitable'})
    # Exact requirement-bound assessments can be supplied by existing discovery
    # or engineering review. Free text and model-level claims do not certify fit.
    requirements={k:v for k,v in req.items() if k in ('material','material_condition','tolerances','production_target') and v is not None}
    requirements['capability']=[f.get('required_capability') or f.get('name') for f in operation.get('equipment_families',[])]
    requirements['tooling']=operation.get('tool_configuration') or operation.get('product_state',{}).get('tool_configuration')
    requirements['configuration']=machine.get('configuration')
    for field,required in requirements.items():
        records=[]
        for assessment in machine.get('compatibility_evidence',[]):
            if not isinstance(assessment,dict):continue
            evidence=assessment.get('evidence') or {}
            if (assessment.get('requirement')==field and assessment.get('required')==required and required is not None
                and assessment.get('machine')==identity(machine)
                and assessment.get('status') in {'supported','contradicted'}
                and (evidence.get('url') or evidence.get('source_pointer') or evidence.get('file'))
                and assessment.get('rationale') and assessment.get('applicability_conditions')):
                records.append(assessment)
        if records:
            # Contradictions veto selection even if another source supports it.
            checks.append({'requirement':field,'required':deepcopy(required),
                'status':'contradicted' if any(r['status']=='contradicted' for r in records) else 'supported',
                'evidence':deepcopy(records),'reason':'Exact configuration and current requirement matched; conditions retained'})
            continue
        check={'requirement':field,'status':'unresolved','required':deepcopy(required),
               'reason':'No applicable exact-configuration assessment; requires material, capability and tooling validation'}
        if field=='material' and materials and machine.get('model'):
            # same rule as the brochure check
            from app.services.machine_suitability import text_compatibility
            found=[text_compatibility(machine['model'],t,evidence_lines(machine,parameters),{}) for t in materials]
            for document in technical_evidence or []:
                textual=document.get('textual_evidence') or {}
                if textual.get('model') != machine['model']:continue
                for term in materials:
                    found.append(text_compatibility(machine['model'],term,textual.get('lines',[]),textual.get('source',{})))
            evidence=[e for f in found for e in f['evidence']][:8]
            if any(f['status']=='contradicted' for f in found):check.update(status='contradicted',evidence=evidence,reason='Model-scoped source states the material is not suitable')
            elif any(f['status']=='supported' for f in found):check.update(status='supported',evidence=evidence,reason='Model-scoped compatible-materials statement; operating conditions still require review')
            elif evidence or scoped_limits:check.update(status='indicated',evidence=evidence or scoped_limits,reason='Model-scoped source mentions the requested material; suitability not confirmed')
            else:
                # e.g. 'plastic deburring machine' offered for a metal part
                wanted=material_class(' '.join(materials))
                other=[ev.get('capability_quote') for ev in machine.get('evidence',[]) if isinstance(ev,dict) and ev.get('capability_quote')
                       and wanted and material_class(ev['capability_quote']) not in (None,wanted)]
                only=[q for q in other if re.search(r'\b(?:only|exclusively|solely|dedicated\s+to)\b',q,re.I)]
                if only:check.update(status='contradicted',evidence=[{'quote':q} for q in only[:4]],
                    reason='Source limits this model to a different material class ('+material_class(only[0]).replace('_','-')+') than the requested material')
                elif other:check.update(evidence=[{'quote':q} for q in other[:4]],
                    reason='Source describes this model for a different material class; that is not evidence it cannot process the requested material')
        if field=='capability':
            action=action_stems(operation)
            quotes=[{'quote':ev.get('capability_quote'),'url':ev.get('url')} for ev in machine.get('evidence',[])
                    if isinstance(ev,dict) and ev.get('capability_quote')
                    and action & {word_stem(w) for w in re.findall(r'[A-Za-z]{3,}',ev['capability_quote'])}]
            if quotes:check.update(status='indicated',evidence=quotes[:4],
                reason='Source quote states the requested action; configuration-specific capability unverified')
        checks.append(check)
    return checks
