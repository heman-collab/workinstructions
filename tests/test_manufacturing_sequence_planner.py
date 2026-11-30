from copy import deepcopy
import pytest
from manufacturing_sequence_planner import plan_manufacturing_sequences


def method(fid,operations):
    return dict(feature_id=fid,operations=operations,rule_id='rule-'+fid,status='proposed',
                source_reference='CAD.step',source_face_ids=[fid+'-face'],constraints={},
                limitations=['tool access requires review'],unresolved_preconditions=[],failed_preconditions=[],missing_constraints=[])


def plan(methods=None):
    methods=methods if methods is not None else [method('datum',['mill']),method('hole',['drill','mill'])]
    route=dict(id='r1',status='proposed',feature_methods=methods,covered_feature_ids=[m['feature_id'] for m in methods],
               stock_covered_feature_ids=[],unresolved_preconditions=[])
    return dict(schema_version='stonair-feature-capability-plan-1',definition_id='p',rules_version='test-rules',
        stock_questions=[],scenarios=[dict(scenario_id='s1',status='proposed_alternatives',stock={'scenario':{'status':'declared'}},
        routes=[route],candidate_combination_count=1,alternatives_truncated=False)])


def ref(fid,index=1): return dict(feature_id=fid,operation_index=index)


def dep(before,after,kind='datum'):
    return dict(before=before,after=after,kind=kind,reason='Verified engineering prerequisite',reference='drawing:1')


def declaration(**kw):
    d=dict(scenario_id='s1',route_id='r1',dependency_review_reference='review:1',
        dependencies=[dep(ref('datum'),ref('hole'))],
        setups=[dict(setup_id='setup1',operations=[ref('datum'),ref('hole'),ref('hole',2)],
                     datum_reference='datum:A',workholding_reference='fixture:1',orientation_reference='orientation:1')])
    d.update(kw);return d


def result(p=None,d=None):
    return plan_manufacturing_sequences(p or plan(),declarations=[] if d is None else [d])['scenarios'][0]['routes'][0]


def test_datum_and_local_method_order_with_setup_and_evidence():
    r=result(d=declaration())
    assert r['status']=='proposed_order'
    assert [n['operation'] for n in r['ordered_operations']]==['mill','drill','mill']
    assert len(r['setup_groups'])==1
    assert r['ordered_operations'][1]['source_face_ids']==['hole-face']
    assert {e['evidence'][0]['kind'] for e in r['prerequisite_graph']['edges']}=={'local_method_order','datum'}
    assert r['manufacturing_feasibility']=='not_assessed'


def test_no_declarations_does_not_claim_complete_order():
    r=result()
    assert r['status']=='conditional'
    assert any(q['kind']=='dependency_review_missing' for q in r['unresolved_requirements'])
    assert sum(q['kind']=='setup_unassigned' for q in r['unresolved_requirements'])==3


def test_rough_finish_final_inspection_roles():
    p=plan([method('surface',['mill','mill','inspect'])])
    d=declaration(dependencies=[],setups=[],roles=[dict(operation=ref('surface',n),role=role,reference='process sheet')
        for n,role in [(1,'roughing'),(2,'finishing'),(3,'inspection')]])
    r=result(p,d)
    kinds={x['kind'] for e in r['prerequisite_graph']['edges'] for x in e['evidence']}
    assert {'rough_before_finish','inspection_after_work'}<=kinds
    assert [n['operation'] for n in r['ordered_operations']]==['mill','mill','inspect']


def test_in_process_inspection_not_forced_to_end_without_declared_final_role():
    p=plan([method('surface',['mill','inspect','mill'])])
    r=result(p)
    assert [n['operation'] for n in r['ordered_operations']]==['mill','inspect','mill']


def test_workholding_removal_waits_for_dependent_work():
    p=plan([method('remove_tab',['mill']),method('bore',['drill'])])
    d=declaration(setups=[],dependencies=[dep(ref('bore'),ref('remove_tab'),'preserve_workholding')])
    r=result(p,d)
    assert [n['feature_id'] for n in r['ordered_operations']]==['bore','remove_tab']
    assert r['prerequisite_graph']['edges'][0]['evidence'][0]['reference']=='drawing:1'


def test_cycle_blocks_whole_alternative_without_partial_executable_order():
    d=declaration(dependencies=[dep(ref('datum'),ref('hole')),dep(ref('hole',2),ref('datum'))])
    r=result(d=d)
    assert r['status']=='blocked' and r['ordered_operations']==[] and r['setup_groups']==[]
    assert any(q['kind']=='dependency_cycle' for q in r['unresolved_requirements'])
    assert len(r['prerequisite_graph']['nodes'])==3


def test_self_dependency_is_blocked():
    r=result(d=declaration(dependencies=[dep(ref('datum'),ref('datum'))]))
    assert r['status']=='blocked'


def test_reverse_local_method_dependency_cannot_override_rule_order():
    r=result(d=declaration(dependencies=[dep(ref('hole',2),ref('hole'))]))
    assert r['status']=='blocked'


def test_setup_revisits_not_coalesced_across_operations():
    p=plan([method('f',['mill','drill','mill'])])
    setups=[dict(setup_id='A',operations=[ref('f'),ref('f',3)]),dict(setup_id='B',operations=[ref('f',2)])]
    r=result(p,declaration(dependencies=[],setups=setups))
    assert [g['setup_id'] for g in r['setup_groups']]==['A','B','A']
    assert r['status']=='conditional'


def test_upstream_missing_checks_remain_conditional_despite_setup_review():
    p=plan();r=p['scenarios'][0]['routes'][0];r['status']='conditional'
    r['feature_methods'][0]['unresolved_preconditions']=['qualified_material_grade']
    out=result(p,declaration())
    assert out['status']=='conditional'
    assert any(q['kind']=='upstream_precondition' for q in out['unresolved_requirements'])


def test_finished_stock_no_fabricated_inspection_or_operations():
    p=plan([]);r=p['scenarios'][0]['routes'][0]
    r.update(covered_feature_ids=['f'],stock_covered_feature_ids=['f'])
    out=result(p)
    assert out['status']=='no_creation_operations' and out['ordered_operations']==[]


def test_alternatives_kept_independent_cycle_does_not_block_other_route():
    p=plan();sc=p['scenarios'][0];sc['routes'].append(dict(deepcopy(sc['routes'][0]),id='r2'))
    sc.update(candidate_combination_count=4,alternatives_truncated=True)
    d=declaration(dependencies=[dep(ref('datum'),ref('datum'))])
    out=plan_manufacturing_sequences(p,declarations=[d])
    assert [r['status'] for r in out['scenarios'][0]['routes']]==['blocked','conditional']
    assert out['selected_route_id'] is None
    assert out['scenarios'][0]['alternatives_truncated'] is True


def test_no_routes_preserves_questions():
    p=plan();p['scenarios'][0].update(routes=[],missing_requirements=['stock_form'],candidate_combination_count=0)
    out=plan_manufacturing_sequences(p)
    assert out['scenarios'][0]['missing_requirements']==['stock_form']
    assert out['scenarios'][0]['routes']==[]


def test_repeatable_and_nonmutating():
    p=plan();d=declaration();before=deepcopy((p,d))
    assert result(p,d)==result(p,d)
    assert (p,d)==before


@pytest.mark.parametrize('endpoint',[ref('absent'),ref('hole',3),ref('hole',0),ref('hole',True)])
def test_invalid_endpoint_rejected(endpoint):
    with pytest.raises(ValueError):result(d=declaration(dependencies=[dep(endpoint,ref('datum'))]))


def test_duplicate_setup_assignment_rejected():
    d=declaration();d['setups'].append(dict(setup_id='other',operations=[ref('datum')]))
    with pytest.raises(ValueError):result(d=d)


@pytest.mark.parametrize('field',['datum_reference','workholding_reference','orientation_reference'])
def test_missing_setup_reference_reported(field):
    d=declaration();del d['setups'][0][field]
    r=result(d=d)
    assert any(q.get('field')==field for q in r['unresolved_requirements'])


def test_rejected_method_not_allowed():
    p=plan();p['scenarios'][0]['routes'][0]['feature_methods'][0]['failed_preconditions']=['tool_access']
    with pytest.raises(ValueError):result(p)


def test_empty_target_scope_does_not_claim_no_work_needed():
    with pytest.raises(ValueError):result(plan([]))


def test_conditional_method_without_details_stays_conditional():
    p=plan();p['scenarios'][0]['routes'][0]['feature_methods'][0]['status']='conditional'
    assert result(p,declaration())['status']=='conditional'


def test_wrong_coverage_not_silently_ignored():
    p=plan();p['scenarios'][0]['routes'][0]['covered_feature_ids'].append('missing')
    with pytest.raises(ValueError):result(p)


def test_inspection_role_does_not_relabel_milling():
    with pytest.raises(ValueError):result(d=declaration(roles=[dict(operation=ref('datum'),role='inspection',reference='r')]))


@pytest.mark.parametrize('mutation',['schema','unknown_route','duplicate_declaration','duplicate_route'])
def test_invalid_document_identity(mutation):
    p=plan();d=declaration();ds=[d]
    if mutation=='schema':p['schema_version']='other'
    if mutation=='unknown_route':d['route_id']='other'
    if mutation=='duplicate_declaration':ds.append(d)
    if mutation=='duplicate_route':p['scenarios'][0]['routes'].append(deepcopy(p['scenarios'][0]['routes'][0]))
    with pytest.raises(ValueError):plan_manufacturing_sequences(p,declarations=ds)
