"""Battery-application-independent knowledge adapter and evidence matching.

The historical ev_battery namespace is retained for compatibility; no vehicle,
manufacturer, model, Test 1 ID or pack size is an eligibility condition.
"""
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import unicodedata

from app.core.knowledge import Evidence, KnowledgeEntity
from .chemistry_classifier import classify_chemistry
from .chemistry_knowledge import CHEMISTRY_ENTITIES, EVBatteryChemistryKnowledgeRepository
from .material_knowledge import MATERIAL_ENTITIES

CATALOG_PATH=Path(__file__).with_name('battery_knowledge.json')


def normalized(value):
    return re.sub(r'[^a-z0-9]+',' ',unicodedata.normalize('NFKC',str(value)).casefold()).strip()


@lru_cache(maxsize=1)
def knowledge():
    raw=CATALOG_PATH.read_bytes();data=json.loads(raw)
    identifiers=[r['id'] for r in data['chemistries']]
    if len(identifiers)!=len(set(identifiers)): raise ValueError('Duplicate chemistry identities')
    material_ids=[r['id'] for r in data.get('materials',[])]
    if len(material_ids)!=len(set(material_ids)): raise ValueError('Duplicate material identities')
    for record in data['chemistries']+data['descriptors']+data.get('materials',[]):
        if not record['aliases'] or any(not isinstance(a,str) or not normalized(a) for a in record['aliases']) or record['source'] not in data['sources']:
            raise ValueError('Every battery record requires aliases and source provenance')
    data['sha256']=hashlib.sha256(raw).hexdigest()
    return data


@lru_cache(maxsize=1)
def chemistry_repository():
    records=list(CHEMISTRY_ENTITIES)
    for record in knowledge()['chemistries']:
        evidence_id='battery-knowledge:'+record['id']
        records.append(KnowledgeEntity(entity_type='material',entity_id='battery.chemistry.'+record['id'],
            domain_id='ev_battery',version=knowledge()['version'],source=knowledge()['sources'][record['source']],
            evidence=(Evidence(evidence_id,'manufacturer_or_government_reference',knowledge()['sources'][record['source']],
                               'Source supports the named technology; does not prove any uploaded product composition.'),),
            confidence=.6,approval_status='pending_scientific_methodology_validation',effective_date='2026-09-29',
            attributes={'knowledge_kind':'battery_chemistry_family','canonical_name':record['name'],
                'resolution':record['resolution'],'aliases':tuple({'value':v,'evidence_id':evidence_id} for v in record['aliases'])}))
    return EVBatteryChemistryKnowledgeRepository(records)


def classify_battery(evidence):
    texts=[evidence] if isinstance(evidence,str) else list(evidence)
    # Unicode subscript and typographic dash normalization; no inferred formulas.
    texts=[unicodedata.normalize('NFKC',t).replace('–','-').replace('−','-') for t in texts]
    if any(re.search(r'\b(?:not|without|possibly|maybe|unknown|or|alternative|optional)\b',t,re.I)
           and (classify_chemistry(t,repository=chemistry_repository())['supporting_evidence']
                or any(normalized(a) in normalized(t) for d in knowledge()['descriptors'] for a in d['aliases'])) for t in texts):
        result=classify_chemistry([],repository=chemistry_repository())
        result.update(descriptors=[],resolution='conditional_statement_unresolved',coverage_version=knowledge()['version'])
        result['unresolved_signals']=['conditional_or_negative_statement_requires_review']
        return result
    result=classify_chemistry(texts,repository=chemistry_repository())
    descriptors=[]
    for definition in knowledge()['descriptors']:
        for i,text in enumerate(texts):
            for alias in definition['aliases']:
                if re.search(r'\b'+re.escape(normalized(alias))+r'\b',normalized(text)):
                    descriptors.append({'axis':definition['axis'],'value':definition['value'],
                        'input_index':i,'matched_alias':alias,'reference':knowledge()['sources'][definition['source']]});break
    result['descriptors']=descriptors
    result['resolution']='unresolved'
    if result['classification']:
        entity=chemistry_repository().get(entity_type='material',entity_id=result['classification']['entity_id'])
        result['resolution']=entity.attributes.get('resolution','cathode_family_only')
    elif descriptors: result['resolution']='descriptor_only_exact_chemistry_unresolved'
    result['coverage_version']=knowledge()['version']
    return result


@lru_cache(maxsize=1)
def material_catalog():
    records=[]
    for entity in MATERIAL_ENTITIES:
        records.append({'entity_id':entity.entity_id,'canonical_name':entity.attributes['canonical_name'],
            'aliases':[entity.attributes['canonical_name'],*knowledge()['material_aliases'].get(entity.entity_id,[])],
            'applies_to_chemistry_family':list(entity.attributes.get('applies_to_chemistry_family',())),
            'approval_status':entity.approval_status,'source':entity.source,
            'provenance':[{'reference':e.reference,'evidence_id':e.evidence_id} for e in entity.evidence],
            'knowledge_tier':'source_backed_identity_pending_review'})
    for entry in knowledge().get('materials',[]):
        records.append({'entity_id':'battery.material.'+entry['id'],'canonical_name':entry['name'],
            'aliases':[entry['name'],*entry['aliases']],'applies_to_chemistry_family':[],
            'approval_status':'pending_scientific_methodology_validation',
            'source':knowledge()['sources'][entry['source']],
            'provenance':[{'reference':knowledge()['sources'][entry['source']]}],
            'knowledge_tier':'source_backed_identity_pending_review'})
    # Reuse the existing authored vocabulary, retaining its original weaker tier.
    # It is useful for matching declarations, not evidence of physical composition.
    path=Path(__file__).parent.parent/'mechanical'/'manufacturing_reference.json'
    raw=path.read_bytes();reference=json.loads(raw)
    aliases={normalized(a) for r in records for a in r['aliases']}
    for key,entry in reference['materials'].items():
        if normalized(entry['name']) in aliases: continue
        records.append({'entity_id':'battery.material.reference.'+key.lower(),'canonical_name':entry['name'],
            'aliases':[entry['name']], 'applies_to_chemistry_family':[],
            'approval_status':'unverified_engineering_reference','source':str(path),
            'provenance':[{'reference':str(path),'document_sha256':hashlib.sha256(raw).hexdigest()}],
            'knowledge_tier':'engineering_reference_not_scientific_identity'})
    return tuple(records)


def identify_materials(components):
    results=[]
    for component in components:
        label=str(component.get('declared_material_label') or '')
        text=normalized(label);hits=[]
        for record in material_catalog():
            for alias in record['aliases']:
                token=normalized(alias)
                if len(token)<4 and text!=token: continue
                for match in re.finditer(r'\b'+re.escape(token)+r'\b',text):
                    hits.append((match.start(),match.end(),record,alias))
        # Only discard a shorter hit if it occupies the same span as a longer name.
        # Distinct mentions (e.g. graphite plus copper) remain distinct constituents.
        maximal=[h for h in hits if not any(g[0]<=h[0] and g[1]>=h[1] and g[1]-g[0]>h[1]-h[0] for g in hits)]
        candidates={h[2]['entity_id']:{**deepcopy(h[2]),'matched_alias':h[3]} for h in maximal}
        uncertain=bool(re.search(r'\b(?:not|without|possibly|unknown|maybe|or|alternative)\b',text))
        candidates=list(candidates.values())
        exact=len(candidates)==1 and text==normalized(candidates[0]['matched_alias'])
        selected=candidates[0] if len(candidates)==1 and not uncertain else None
        status='identified' if selected and exact and selected['knowledge_tier'].startswith('source_backed') else 'candidate' if selected else 'ambiguous' if candidates else 'unresolved'
        results.append({'component_id':str(component['component_id']),'status':status,
            'input_evidence':deepcopy(component),'selected_material':selected,'candidate_materials':candidates,
            'material_match_confidence':1.0 if status=='identified' else None,
            'confidence_method':'explicit_alias_identity' if status=='identified' else 'unverified_declaration_match',
            'unresolved_signals':([] if status=='identified' else ['grade_formulation_and_purity_not_verified'])+([] if candidates else ['material_not_in_current_knowledge']),
            'conflicting_signals':['multiple_material_mentions_or_conditional_declaration'] if candidates and not selected else [],
            'unmatched_qualifiers':re.sub(r'\b'+re.escape(normalized(selected['matched_alias']))+r'\b','',text).strip() if selected else text})
    return {'component_results':results,'catalog_version':knowledge()['version'],
            'catalog_sha256':knowledge()['sha256'],'canonical_material_count':len(material_catalog())}
