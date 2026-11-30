import json
from copy import deepcopy
import pytest
from app.services.bom_parser import parse_bom
from cad_feature_adapter import adapt_part
from domain_packs.mechanical import process_workflow as workflow


def fixture(tmp_path):
    path=tmp_path/'bom.json'
    path.write_text(json.dumps([dict(id='P1',description='Stationary shaft diameter99 L900',material='Steel',quantity=2,grade='AISI 1045'),
                                dict(id='P2',description='flat plate',material='Aluminium',quantity=1)]))
    bom=parse_bom(path)
    adapted=adapt_part(dict(id='cad1',geometry=dict(valid=True,faces=[{'id':'f'}],external_forms=[dict(
        id='c',kind='external_cylinder',status='recognized',form='complete_external_cylinder',face_ids=['f'],
        diameter_mm=16,axial_extent_mm=532,axis_direction=[1,0,0])])),source_reference='shaft.step')
    stock=dict(scenario_id='s1',status='declared',form='bar',make_buy='make',material='Steel',cross_section='round',
        diameter={'value':20,'unit':'mm'},length={'value':550,'unit':'mm'},basis='test stock',
        evidence=[dict(source='engineering',reference='stock sheet')])
    inputs={'P1':[dict(adapted_part=adapted,link_reference='explicit CAD/BOM map',stock_scenarios=[stock])]}
    return bom,inputs


def test_omitted_none_and_empty_inputs_same_bom_result(tmp_path):
    bom,_=fixture(tmp_path)
    baseline=workflow.recommend_processes(bom)
    assert workflow.recommend_processes(bom,cad_inputs=None)==baseline
    assert workflow.recommend_processes(bom,cad_inputs={})==baseline
    assert all('cad_planning' not in r for r in baseline['components'])


def test_mixed_path_preserves_unmatched_bom_and_cad_measurements(tmp_path):
    bom,inputs=fixture(tmp_path);before=deepcopy((bom,inputs))
    baseline=workflow.recommend_processes(bom)
    result=workflow.recommend_processes(bom,cad_inputs=inputs)
    cad,other=result['components']
    assert other==baseline['components'][1]
    assert cad['interpretation'] is None and cad['part_names_used'] is False
    step=cad['routes'][0]['steps'][0]
    assert step['feature_constraints']['diameter_mm']['value']==16
    assert step['feature_constraints']['axial_extent_mm']['value']==532
    assert cad['cad_planning'][0]['validated_constraints']['part_constraints']['material_grade']['value']=='AISI 1045'
    assert cad['routes'][0]['sequence_status']=='conditional'
    assert step['candidates']==[] and step['energy_kwh'] is None
    assert (bom,inputs)==before


def test_cad_path_does_not_call_description_inference(tmp_path,monkeypatch):
    bom,inputs=fixture(tmp_path);bom['rows']=bom['rows'][:1]
    def forbidden(*a,**k):raise AssertionError('Description interpretation must not replace CAD data')
    monkeypatch.setattr(workflow,'infer_routes',forbidden)
    assert workflow.recommend_processes(bom,cad_inputs=inputs)['components'][0]['routes']


def test_material_conflict_does_not_get_overwritten(tmp_path):
    bom,inputs=fixture(tmp_path)
    result=workflow.recommend_processes(bom,cad_inputs=inputs,component_constraints={'P1':{'material':'Aluminium'}})
    row=result['components'][0]
    assert row['routes']==[]
    assert row['cad_planning'][0]['validated_constraints']['part_constraints']['material']['status']=='conflict'


def test_missing_stock_no_description_fallback(tmp_path):
    bom,inputs=fixture(tmp_path);del inputs['P1'][0]['stock_scenarios']
    row=workflow.recommend_processes(bom,cad_inputs=inputs)['components'][0]
    assert row['routes']==[] and row['status']=='unresolved'
    assert row['missing_requirements']


def test_sequence_declarations_reach_planner(tmp_path):
    bom,inputs=fixture(tmp_path)
    inputs['P1'][0]['sequence_declarations']=[dict(scenario_id='s1',route_id='s1:candidate:1',
        dependency_review_reference='review',setups=[dict(setup_id='lathe',operations=[dict(feature_id='c',operation_index=1)],
            datum_reference='datum',workholding_reference='fixture',orientation_reference='orientation')])]
    row=workflow.recommend_processes(bom,cad_inputs=inputs)['components'][0]
    assert row['routes'][0]['steps'][0]['setup_id']=='lathe'
    assert row['routes'][0]['sequence']['unresolved_requirements'] # upstream checks remain


@pytest.mark.parametrize('case',['unknown','empty','link','entry','duplicate','foreign_owner'])
def test_invalid_handoff_rejected(tmp_path,case):
    bom,inputs=fixture(tmp_path)
    if case=='unknown':inputs['missing']=inputs.pop('P1')
    if case=='empty':inputs['P1']=[]
    if case=='link':inputs['P1'][0]['link_reference']=''
    if case=='entry':inputs['P1'][0]['unsupported']=True
    if case=='duplicate':inputs['P1'].append(deepcopy(inputs['P1'][0]))
    if case=='foreign_owner':inputs['P1'][0]['adapted_part']['requirements_input']['part_id']='other'
    with pytest.raises(ValueError):workflow.recommend_processes(bom,cad_inputs=inputs)


def test_finished_part_has_no_creation_steps(tmp_path):
    bom,inputs=fixture(tmp_path)
    inputs['P1'][0]['stock_scenarios'][0].update(form='purchased_finished',make_buy='buy',target_conformity_reference='supplier declaration')
    row=workflow.recommend_processes(bom,cad_inputs=inputs)['components'][0]
    assert row['routes'][0]['steps']==[]
    assert row['routes'][0]['sequence_status']=='no_creation_operations'


def test_assembly_not_treated_as_single_part(tmp_path):
    bom,inputs=fixture(tmp_path);bom['rows'][1]['parent_id']='P1'
    row=workflow.recommend_processes(bom,cad_inputs=inputs)['components'][0]
    assert row['routes']==[] and 'joint definitions and assembly requirements' in row['missing_requirements']


def test_multiple_definitions_stay_distinct(tmp_path):
    bom,inputs=fixture(tmp_path);other=deepcopy(inputs['P1'][0]);p=other['adapted_part']
    p['definition_id']='cad2';p['requirements_input']['part_id']='cad2'
    for f in p['features']:f['owner_definition_id']='cad2'
    inputs['P1'].append(other)
    row=workflow.recommend_processes(bom,cad_inputs=inputs)['components'][0]
    assert row['geometry_variants_require_review'] is True
    assert {r['cad_definition_id'] for r in row['routes']}=={'cad1','cad2'}
    assert len({r['id'] for r in row['routes']})==2
