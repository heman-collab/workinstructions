import json
from copy import deepcopy
import pytest
from app.services.bom_parser import parse_bom
from cad_feature_adapter import adapt_part
from domain_packs.mechanical.reconstruction import reconstruct


def fixture(tmp_path,description='Stationary shaft diameter99 L900'):
    path=tmp_path/'bom.json'
    path.write_text(json.dumps([dict(id='P1',description=description,material='Steel',quantity=2,grade='AISI 1045'),
                                dict(id='P2',description='flat plate',material='Aluminium',quantity=1)]))
    bom=parse_bom(path)
    adapted=adapt_part(dict(id='cad1',geometry=dict(valid=True,faces=[{'id':'f'}],external_forms=[dict(
        id='c',kind='external_cylinder',status='recognized',form='complete_external_cylinder',face_ids=['f'],
        diameter_mm=16,axial_extent_mm=532,axis_direction=[1,0,0])])),source_reference='shaft.step')
    stock=dict(scenario_id='s1',status='declared',form='bar',make_buy='make',material='Steel',cross_section='round',
        diameter={'value':20,'unit':'mm'},length={'value':550,'unit':'mm'},basis='test stock',
        evidence=[dict(source='engineering',reference='stock sheet')])
    return bom,{'P1':[dict(adapted_part=adapted,link_reference='explicit map',stock_scenarios=[stock])]}


@pytest.mark.parametrize('discovery',[False,True])
def test_bom_only_none_empty_and_omitted_identical(tmp_path,discovery):
    bom,_=fixture(tmp_path)
    a=reconstruct(bom,prepare_discovery=discovery)
    assert a==reconstruct(bom,prepare_discovery=discovery,cad_inputs=None)
    assert a==reconstruct(bom,prepare_discovery=discovery,cad_inputs={})
    assert all('cad_planning' not in c for c in a['components'])


def test_cad_and_bom_paths_coexist_without_input_mutation(tmp_path):
    bom,cad=fixture(tmp_path);before=deepcopy((bom,cad))
    old=reconstruct(bom,prepare_discovery=False)
    r=reconstruct(bom,prepare_discovery=False,cad_inputs=cad)
    a,b=r['components']
    assert b==old['components'][1]
    assert a['reference_candidates']==[] and a['selected_candidate'] is None
    assert a['cad_planning'][0]['validated_constraints']['part_constraints']['material_grade']['value']=='AISI 1045'
    step=a['capability_candidates'][0]['steps'][0]
    assert step['feature_constraints']['diameter_mm']['value']==16
    assert step['feature_constraints']['axial_extent_mm']['value']==532
    assert a['scope_coverage']['cad_scope_status']=='incomplete'
    assert r['summary']['source_mapping_complete'] is True
    assert 'process_machine_requests' not in r and r['machine_discovery_executed'] is False
    assert (bom,cad)==before


def test_discovery_preparation_preserves_feature_constraints_without_running_search(tmp_path):
    bom,cad=fixture(tmp_path)
    r=reconstruct(bom,cad_inputs=cad)
    requests=[q for q in r['process_machine_requests'] if q.get('cad_definition_id')=='cad1']
    assert len(requests)==1
    q=requests[0]
    assert q['feature_id']=='c' and q['feature_constraints']['diameter_mm']['value']==16
    assert q['source_face_ids']==['f'] and q['feature_qualification_status']=='not_assessed'
    assert r['machine_discovery_executed'] is False
    assert q['constraints']=={'material':'Steel'} # No flattened hole/shaft envelope.


def test_no_stock_cannot_fall_back_to_lexical_reference(tmp_path):
    bom,cad=fixture(tmp_path,description='M3 flat washer')
    del cad['P1'][0]['stock_scenarios']
    a=reconstruct(bom,cad_inputs=cad,prepare_discovery=False)['components'][0]
    assert a['reference_candidates']==[] and a['capability_candidates']==[]
    assert a['status']=='unresolved'
    assert a['reference_applicability']=='held_pending_feature_stock_and_material_validation'
    assert all(s['status']=='not_eligible_for_cad_route_selection' for s in a['reference_suggestions'])


def test_missing_stock_not_overridden_by_finished_part_prose(tmp_path):
    bom,cad=fixture(tmp_path);bom['rows'][0]['raw_fields']['blank state']='finished_part'
    del cad['P1'][0]['stock_scenarios']
    a=reconstruct(bom,cad_inputs=cad,prepare_discovery=False)['components'][0]
    assert a['status']=='unresolved' and a['capability_candidates']==[]


def test_stock_covered_route_preserved_without_discovery_operations(tmp_path):
    bom,cad=fixture(tmp_path)
    cad['P1'][0]['stock_scenarios'][0].update(form='purchased_finished',make_buy='buy',target_conformity_reference='supplier statement')
    r=reconstruct(bom,cad_inputs=cad)
    a=r['components'][0]
    assert a['capability_candidates'][0]['steps']==[]
    assert not any(q.get('cad_definition_id')=='cad1' for q in r['process_machine_requests'])


@pytest.mark.parametrize('case',['unknown','duplicate','link'])
def test_invalid_cad_link_rejected(tmp_path,case):
    bom,cad=fixture(tmp_path)
    if case=='unknown':cad['absent']=cad.pop('P1')
    if case=='duplicate':cad['P1'].append(deepcopy(cad['P1'][0]))
    if case=='link':cad['P1'][0]['link_reference']=''
    with pytest.raises(ValueError):reconstruct(bom,cad_inputs=cad)


def test_multiple_definitions_preserve_identity_in_requests(tmp_path):
    bom,cad=fixture(tmp_path);other=deepcopy(cad['P1'][0]);p=other['adapted_part']
    p['definition_id']='cad2';p['requirements_input']['part_id']='cad2'
    for f in p['features']:f['owner_definition_id']='cad2'
    cad['P1'].append(other)
    r=reconstruct(bom,cad_inputs=cad)
    requests=[q for q in r['process_machine_requests'] if 'cad_definition_id' in q]
    assert {q['cad_definition_id'] for q in requests}=={'cad1','cad2'}
    assert len({q['request_id'] for q in requests})==2
    assert r['components'][0]['geometry_variants_require_review'] is True
