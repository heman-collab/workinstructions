from copy import deepcopy
import json
import sys

import pytest
import run_workflow as workflow
from domain_packs.mechanical.reconstruction import reconstruct
from test_optional_cad_reconstruction import fixture
from test_cad_scope_coverage import component


def complete_inputs(tmp_path):
    bom, inputs = fixture(tmp_path)
    c = reconstruct(bom,cad_inputs=inputs,prepare_discovery=False)['components'][0]
    method=c['cad_planning'][0]['capabilities']['scenarios'][0]['routes'][0]['feature_methods'][0]
    inputs['P1'][0]['checks']=[dict(scenario_id='s1',feature_id='c',rule_id=method['rule_id'],
        condition=q,status='passed',reference='synthetic review') for q in method['unresolved_preconditions']]
    inputs['P1'][0]['sequence_declarations']=[dict(scenario_id='s1',route_id='s1:candidate:1',
        dependency_review_reference='synthetic review',setups=[dict(setup_id='lathe',
        operations=[dict(feature_id='c',operation_index=1)],datum_reference='A',workholding_reference='fixture',orientation_reference='axis')])]
    return bom, inputs


def test_selection_revalidates_and_skips_first_incomplete_alternative():
    c=component(); c['component_id']='P'; c['capability_candidates'].insert(0,deepcopy(c['capability_candidates'][0]))
    c['capability_candidates'][0]['steps'].pop()
    before=deepcopy(c)
    chosen,basis=workflow.select_routes([c])
    assert chosen=={'P':'P:capability_candidates:1'}
    assert basis['P']=='first_covered_cad_candidate_pending_review'
    assert c==before


@pytest.mark.parametrize('requested',['P:capability_candidates:0','P:reference_candidates:0','nonexistent'])
def test_explicit_selection_cannot_bypass_coverage(requested):
    c=component(); c['component_id']='P'; c['capability_candidates'][0]['steps'].pop()
    c['cad_scope_status']='covered'; c['scope_coverage']={'cad_scope_status':'covered'}
    with pytest.raises(ValueError,match='cannot be selected'):workflow.select_routes([c],{'P':requested})


def test_explicit_complete_selection_works():
    c=component(); c['component_id']='P'
    chosen,basis=workflow.select_routes([c],{'P':'P:capability_candidates:0'})
    assert chosen['P']=='P:capability_candidates:0'
    assert basis['P']=='caller_selected_cad_coverage_validated'


def test_multiple_definitions_not_silently_reduced_to_one():
    c=component(); c['component_id']='P'; p=deepcopy(c['cad_planning'][0]);p['definition_id']='other';c['cad_planning'].append(p)
    chosen,basis=workflow.select_routes([c])
    assert chosen=={} and basis['P']=='cad_multiple_definitions_require_separate_route_assignment'


def test_mixed_bom_component_stays_on_legacy_path():
    c=component();c['component_id']='P';c['capability_candidates'][0]['steps'].pop()
    legacy={'component_id':'B','reference_candidates':[{}]}
    chosen,basis=workflow.select_routes([c,legacy])
    assert chosen=={'B':'B:reference_candidates:0'}
    assert basis['B']=='first_reference_candidate_pending_review'


def test_end_to_end_optional_cad_preserves_features_and_blocks_unresolved(tmp_path):
    _,inputs=fixture(tmp_path)
    out=tmp_path/'out'
    summary=workflow.run(tmp_path/'bom.json',out,cad_inputs=inputs,flowline=True)
    assert summary['cad_route_selection']['selection_basis']['P1']=='cad_coverage_incomplete'
    doc=json.loads((out/'05_flowline_input.json').read_text())
    assert 'P1' not in doc['planner_input']['selected_routes']
    assert not any(o['part_id']=='P1' for o in doc['planner_input']['process_engineering']['operations'])
    assert (out/'02_cad_route_selection.json').exists()
    assert (out/'07_flowline_report.txt').exists()


def test_complete_cad_reaches_calculations_without_model_rewriting(tmp_path):
    bom,inputs=complete_inputs(tmp_path); bom['rows']=bom['rows'][:1]
    result=reconstruct(bom,cad_inputs=inputs)
    # Display text is not the validated process identity.
    result['components'][0]['capability_candidates'][0]['steps'][0]['process']='wrong display label'
    class Forbidden:
        identity={'provider':'fixture','model':'forbidden'}
        def structured(self,*a,**k):raise AssertionError('CAD sequence must not be decomposed')
    saved={}
    workflow.run_flowline(result,tmp_path,lambda n,d:saved.update({n:deepcopy(d)}),process_model=Forbidden())
    doc=saved['05_flowline_input.json']; ops=doc['planner_input']['process_engineering']['operations']
    assert len(ops)==1 and ops[0]['process_name']=='turn'
    assert ops[0]['requirements']['dimensions']['diameter_mm']['value']==16
    assert ops[0]['requirements']['dimensions']['axial_extent_mm']['value']==532
    assert ops[0]['source_step']['feature_id']=='c'
    assert ops[0]['route_scope']['cad_scope_status']=='covered'
    assert doc['process_decomposition']['cad_operations_preserved']==1


def test_mixed_run_decomposes_only_bom_operations(tmp_path,monkeypatch):
    import process_engineering_agent
    bom,inputs=complete_inputs(tmp_path)
    result=reconstruct(bom,cad_inputs=inputs);saved={};seen=[]
    def engineer(document,model):
        seen.extend(document['operations'])
        return dict(status='candidate_plan',operations=document['operations'],model='fixture')
    monkeypatch.setattr(process_engineering_agent,'engineer_route',engineer)
    class Model:
        identity={'provider':'fixture','model':'fixture'}
        def structured(self,*a,**k):raise AssertionError('Unexpected model call')
    workflow.run_flowline(result,tmp_path,lambda n,d:saved.update({n:deepcopy(d)}),process_model=Model())
    assert seen and {o['part_id'] for o in seen}=={'P2'}
    ops=saved['05_flowline_input.json']['planner_input']['process_engineering']['operations']
    assert any(o['part_id']=='P1' and o['source_step']['feature_id']=='c' for o in ops)


def test_stock_covered_route_does_not_invent_calculation_operation(tmp_path):
    bom,inputs=fixture(tmp_path);bom['rows']=bom['rows'][:1]
    inputs['P1'][0]['stock_scenarios'][0].update(form='purchased_finished',make_buy='buy',target_conformity_reference='supplier')
    result=reconstruct(bom,cad_inputs=inputs);saved={}
    workflow.run_flowline(result,tmp_path,lambda n,d:saved.update({n:deepcopy(d)}))
    doc=saved['05_flowline_input.json']
    assert doc['cad_stock_covered_routes']=={'P1':'P1:capability_candidates:0'}
    assert doc['planner_input']['process_engineering']['operations']==[]
    assert saved['06_flowline_result.json']['product_status']!='complete_product'


def test_cad_dependencies_survive_flowline_material_serialization(tmp_path):
    c=component();c['component_id']='P';saved={}
    workflow.run_flowline({'components':[c]},tmp_path,lambda n,d:saved.update({n:deepcopy(d)}))
    ops=saved['05_flowline_input.json']['planner_input']['process_engineering']['operations']
    assert [o['operation_id'] for o in ops]==['op-0001','op-0002','op-0003']
    assert [o['source_dependencies'] for o in ops]==[[],['op-0001'],['op-0002']]


def test_discovery_keeps_distinct_feature_constraints(tmp_path,monkeypatch):
    # Identical discovery duty must not deduplicate two different CAD diameters.
    _,inputs=fixture(tmp_path)
    original=workflow.reconstruct
    def with_second_request(*a,**k):
        result=original(*a,**k)
        first=next(r for r in result['process_machine_requests'] if 'cad_definition_id' in r)
        second=deepcopy(first);second['request_id']='second';second['feature_id']='other-feature'
        second['feature_constraints']['diameter_mm']['value']=30
        result['process_machine_requests'].append(second)
        return result
    monkeypatch.setattr(workflow,'reconstruct',with_second_request)
    calls=[]
    def discover(request):
        calls.append(deepcopy(request));return dict(status='fixture',machines=[],attempts=[])
    out=tmp_path/'out'
    workflow.run(tmp_path/'bom.json',out,cad_inputs=inputs,live=True,discovery=discover)
    cad_calls=[r for r in calls if 'cad_definition_id' in r]
    assert {r['feature_constraints']['diameter_mm']['value'] for r in cad_calls}=={16,30}
    rows=json.loads((out/'03_machine_discovery.json').read_text())
    assert len([r for r in rows if 'cad_evidence' in r])==2


def test_invalid_explicit_cad_selection_stops_before_discovery(tmp_path):
    _,inputs=fixture(tmp_path)
    def forbidden(*a,**k):raise AssertionError('Must reject before discovery')
    with pytest.raises(ValueError,match='cannot be selected'):
        workflow.run(tmp_path/'bom.json',tmp_path/'out',cad_inputs=inputs,live=True,discovery=forbidden,
                     routes={'P1':'P1:capability_candidates:0'})


def test_cli_passes_optional_json(tmp_path,monkeypatch):
    _,inputs=fixture(tmp_path);path=tmp_path/'cad.json';path.write_text(json.dumps(inputs),encoding='utf-8-sig')
    called={}
    monkeypatch.setattr(workflow,'run',lambda *a,**kw:called.update(kw) or {})
    monkeypatch.setattr(sys,'argv',['run_workflow.py','--bom',str(tmp_path/'bom.json'),'--cad-inputs',str(path)])
    workflow.main();assert called['cad_inputs']==inputs


def test_bom_only_omitted_none_empty_identical(tmp_path,monkeypatch):
    import engineering_calculation_engine
    from datetime import datetime, timezone
    class FixedDateTime(datetime):
        @classmethod
        def now(cls,tz=None):return datetime(2026,11,21,tzinfo=timezone.utc)
    monkeypatch.setattr(engineering_calculation_engine,'datetime',FixedDateTime)
    fixture(tmp_path)
    summaries=[]
    for i,kwargs in enumerate(({},dict(cad_inputs=None),dict(cad_inputs={}))):
        out=tmp_path/'same-output';summaries.append(workflow.run(tmp_path/'bom.json',out,flowline=True,**kwargs))
        assert not (out/'02_cad_route_selection.json').exists()
    assert summaries[0]==summaries[1]==summaries[2]


@pytest.mark.parametrize('bad',[[],['x'],'x'])
def test_invalid_cad_input_type_fails_early(tmp_path,bad):
    with pytest.raises(ValueError,match='cad_inputs must map'):
        workflow.run('missing.xlsx',tmp_path/'out',cad_inputs=bad)

