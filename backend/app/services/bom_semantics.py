"""Connect restored Test 4 knowledge and general model interpretation to BOM rows."""
from copy import deepcopy
from collections import Counter
import hashlib
import json
from app.services.description_model import validate_interpretation
from domain_packs.ev_battery.universal_battery import classify_battery, identify_materials


def enrich_descriptions(parsed, model=None):
    cache={}; failed=False; calls=0; hits=0
    for row in parsed['rows']:
        fields=row['fields']
        texts={k:str(fields[k]) for k in ('description','material','specification','chemistry','parent_description') if fields.get(k)}
        knowledge={'chemistry':classify_battery(list(texts.values())),
            'material':identify_materials([{'component_id':row['component_id'],
                'declared_material_label':str(fields.get('material','')),
                'evidence_reference':row['evidence_reference']}])['component_results'][0],
            'role':'Restored alias/reference support; neither universal inference nor proof of composition'}
        # Alias agreement is not a calibrated probability; preserve this distinction.
        knowledge['material']['material_match_confidence']=None
        quantity={'stated_mass_kg':row['stated_mass_kg'],
            'normalized':deepcopy(row['measurements']['normalized']),
            'mass_derivation':deepcopy(row['measurements'].get('mass_derivation')),
            'gaps':list(row['gaps'])}
        # Model sees numbers/units/roles, not unrelated rows or manufactured allocations.
        compact={k:{x:v for x,v in obs.items() if x in {'value','unit','quantity_kind','role','basis'}}
                 for k,obs in quantity['normalized'].items()}
        for role, obs in quantity['normalized'].items():
            compact[role]['original_basis']=obs.get('original',{}).get('basis')
        basis_notes={k:str(v) for k,v in row.get('raw_fields',{}).items()
                     if any(word in k.lower() for word in ('basis','fraction','recipe','assumption')) and v is not None}
        payload={'text_fields':texts,'quantity':{'stated_mass_kg':quantity['stated_mass_kg'],'normalized':compact},
                 'basis_notes':basis_notes,'parent_id':row.get('parent_id',''),'gaps':row['gaps']}
        payload['reference_hints']={
            'note':'Finite alias matches, not established product composition. Claims must still quote text_fields.',
            'chemistry_status':knowledge['chemistry']['status'],
            'chemistry_candidate':knowledge['chemistry'].get('classification'),
            'material_status':knowledge['material']['status'],
            'material_candidates':[{'name':c['canonical_name'],'source':c['source']}
                                   for c in knowledge['material']['candidate_materials']]}
        key=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
        if model is None:
            semantic={'status':'model_not_configured','reason':'No model in ollama_config.json or STONAIR_DESCRIPTION_MODEL (or it is set to none); references alone are not AI interpretation'}
        elif key in cache:
            hits+=1;semantic=deepcopy(cache[key])
        elif failed:
            semantic={'status':'model_unavailable','reason':'Further calls skipped after provider failure in this run'}
        elif len(json.dumps(payload))>20000:
            semantic={'status':'input_too_large','reason':'Original row retained; model budget exceeded'}
        else:
            try:
                calls+=1
                semantic=validate_interpretation(model.interpret(payload),texts)
                semantic['model']=deepcopy(model.identity)
            except (ValueError, TypeError, KeyError) as exc:
                semantic={'status':'model_output_rejected','reason':type(exc).__name__+': '+str(exc)[:300],'review_required':True}
            except Exception as exc:
                failed=True
                semantic={'status':'model_unavailable','reason':type(exc).__name__}
            cache[key]=deepcopy(semantic)
        row['description_understanding']={'version':'bom-semantics-1','source_reference':row['evidence_reference'],
            'knowledge_support':knowledge,'quantity_context':quantity,'semantic_interpretation':semantic,
            'quantity_allocation':'Not inferred from chemistry name or model narrative'}
    parsed['description_understanding_summary']={'rows':len(parsed['rows']),'model_calls':calls,'cache_hits':hits,
        'model':deepcopy(getattr(model,'identity',None)),
        'statuses':dict(Counter(r['description_understanding']['semantic_interpretation']['status'] for r in parsed['rows']))}
    return parsed
