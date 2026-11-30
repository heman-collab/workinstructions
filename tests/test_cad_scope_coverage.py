from copy import deepcopy
import subprocess
import types
from pathlib import Path

import pytest
from domain_packs.mechanical.scope_coverage import component_scope
from domain_packs.mechanical.reconstruction import reconstruct
from manufacturing_sequence_planner import plan_manufacturing_sequences
from test_manufacturing_sequence_planner import plan, declaration
from test_manufacturing_sequence_planner import dep, ref
from test_optional_cad_reconstruction import fixture


def component():
    p = plan()
    s = p['scenarios'][0]
    s['stock']['feature_states'] = [dict(feature_id=f, state='transformation_required') for f in ('datum','hole')]
    sequences = plan_manufacturing_sequences(p, declarations=[declaration()])
    seq = sequences['scenarios'][0]['routes'][0]
    steps = []
    for n in seq['ordered_operations']:
        steps.append(dict(step_id=n['id'], feature_id=n['feature_id'], cad_definition_id='p',
            process=n['operation'], process_id=n['operation'], rule_id=n['rule_id'], setup_id=n['setup_id'],
            feature_constraints=n['constraints'], source_reference=n['source_reference'], source_face_ids=n['source_face_ids'],
            requires=[e['before'] for e in seq['prerequisite_graph']['edges'] if e['after']==n['id']]))
    return dict(description='Test piece', capability_candidates=[dict(id='export1',cad_definition_id='p',
        stock_scenario_id='s1', sequence=deepcopy(seq), steps=steps)], cad_planning=[dict(definition_id='p',
        validated_constraints=dict(feature_constraints={'datum':{},'hole':{}},issues=[],empty_feature_ids=[]),
        capabilities=p, sequences=sequences)])


def codes(c):
    component_scope(c)
    return {i['kind'] for i in c['capability_candidates'][0]['scope_coverage']['cad']['issues']}


def test_complete_declared_operations_and_dependencies():
    c=component(); r=component_scope(c)
    assert r['cad_scope_status']=='covered' and r['status']=='a_route_covers_declared_scope'
    assert c['capability_candidates'][0]['scope_coverage']['cad']['manufacturing_feasibility']=='not_assessed'


@pytest.mark.parametrize('mutation, expected', [
    ('remove','operation_count_mismatch'), ('reverse','operation_handoff_mismatch'),
    ('requires','dependency_handoff_mismatch'), ('foreign_requires','dependency_handoff_mismatch'),
    ('feature','operation_handoff_mismatch'), ('dimension','operation_handoff_mismatch'),
    ('duplicate','invalid_step_identity'), ('graph','sequence_evidence_mismatch'),
    ('unknown_definition','invalid_cad_route_evidence'), ('unknown_scenario','invalid_cad_route_evidence'),
])
def test_damaged_route_does_not_pass(mutation,expected):
    c=component(); r=c['capability_candidates'][0]; steps=r['steps']
    if mutation=='remove':steps.pop()
    if mutation=='reverse':steps.reverse()
    if mutation=='requires':steps[1]['requires']=[]
    if mutation=='foreign_requires':steps[1]['requires']=['foreign']
    if mutation=='feature':steps[1]['feature_id']='datum'
    if mutation=='dimension':steps[1]['feature_constraints']={'diameter':999}
    if mutation=='duplicate':steps[1]['step_id']=steps[0]['step_id']
    if mutation=='graph':r['sequence']['prerequisite_graph']['edges']=[]
    if mutation=='unknown_definition':r['cad_definition_id']='foreign'
    if mutation=='unknown_scenario':r['stock_scenario_id']='foreign'
    assert expected in codes(c)
    assert component_scope(c)['cad_scope_status']=='incomplete'


def test_missing_feature_not_hidden_by_complete_method_graph():
    c=component(); c['cad_planning'][0]['validated_constraints']['feature_constraints']['extra_hole']={}
    assert {'target_feature_set_mismatch','feature_without_method_or_stock'} <= codes(c)


def test_partial_alternatives_are_not_unioned():
    c=component(); r=c['capability_candidates'][0]; c['capability_candidates'].append(deepcopy(r))
    r['steps']=r['steps'][:1]; c['capability_candidates'][1]['steps']=c['capability_candidates'][1]['steps'][1:]
    assert component_scope(c)['status']=='no_route_covers_declared_scope'


def test_each_definition_requires_a_complete_alternative():
    c=component(); p=deepcopy(c['cad_planning'][0]); p['definition_id']='other'; c['cad_planning'].append(p)
    r=component_scope(c)
    assert [d['status'] for d in r['cad']['definitions']]==['covered','incomplete']


def test_geometry_pass_does_not_hide_bom_material_state():
    c=component(); c['description']='Test piece T6'
    r=component_scope(c)
    assert r['status']=='no_route_covers_declared_scope'
    assert c['capability_candidates'][0]['scope_coverage']['cad_scope_status']=='covered'
    assert r['uncovered_requirements']


def test_pending_setup_and_checks_do_not_pass(tmp_path):
    bom,inputs=fixture(tmp_path)
    c=reconstruct(bom,cad_inputs=inputs,prepare_discovery=False)['components'][0]
    assert c['cad_scope_status']=='incomplete'
    assert 'unresolved_sequence_requirement' in codes(c)


def test_complete_manufactured_shaft_integration(tmp_path):
    bom,inputs=fixture(tmp_path)
    first=reconstruct(bom,cad_inputs=inputs,prepare_discovery=False)['components'][0]
    method=first['cad_planning'][0]['capabilities']['scenarios'][0]['routes'][0]['feature_methods'][0]
    inputs['P1'][0]['checks']=[dict(scenario_id='s1',feature_id='c',rule_id=method['rule_id'],
        condition=q,status='passed',reference='synthetic engineering review') for q in method['unresolved_preconditions']]
    inputs['P1'][0]['sequence_declarations']=[dict(scenario_id='s1',route_id='s1:candidate:1',
        dependency_review_reference='synthetic review',setups=[dict(setup_id='lathe',
        operations=[dict(feature_id='c',operation_index=1)],datum_reference='A',workholding_reference='fixture',orientation_reference='axis')])]
    c=reconstruct(bom,cad_inputs=inputs)['components'][0]
    assert c['cad_scope_status']=='covered', c['scope_coverage']
    assert c['selected_candidate'] is None


def test_stock_conformity_needs_no_creation_operations(tmp_path):
    bom,inputs=fixture(tmp_path)
    inputs['P1'][0]['stock_scenarios'][0].update(form='purchased_finished',make_buy='buy',target_conformity_reference='supplier statement')
    c=reconstruct(bom,cad_inputs=inputs)['components'][0]
    assert c['cad_scope_status']=='covered'
    assert c['capability_candidates'][0]['steps']==[]
    c['cad_planning'][0]['capabilities']['scenarios'][0]['stock']['feature_states'][0]['reference']=None
    assert 'stock_feature_evidence_missing' in codes(c)


def test_unknown_stock_is_incomplete(tmp_path):
    bom,inputs=fixture(tmp_path); del inputs['P1'][0]['stock_scenarios']
    c=reconstruct(bom,cad_inputs=inputs)['components'][0]
    assert c['cad_scope_status']=='incomplete'
    assert c['scope_coverage']['cad']['definitions'][0]['issues'][0]['kind']=='no_candidate_route'


def test_empty_or_conflicting_target_is_incomplete():
    c=component(); v=c['cad_planning'][0]['validated_constraints']
    v['empty_feature_ids']=['hole']; v['issues']=[dict(owner_id='p',property='material',status='conflict')]
    assert {'unresolved_feature','unresolved_constraint'} <= codes(c)


def test_cycle_is_reported_even_when_no_route_is_exported():
    c=component(); p=c['cad_planning'][0]
    d=declaration(dependencies=[dep(ref('datum'),ref('hole')),dep(ref('hole',2),ref('datum'))])
    p['sequences']=plan_manufacturing_sequences(p['capabilities'],declarations=[d])
    c['capability_candidates']=[]
    r=component_scope(c)
    diagnostic=r['cad']['definitions'][0]['issues'][0]['scenarios'][0]['routes'][0]
    assert diagnostic['status']=='blocked'
    assert any(x['kind']=='dependency_cycle' for x in diagnostic['unresolved_requirements'])
    assert r['cad_scope_status']=='incomplete'


def test_missing_upstream_feature_method_cannot_shrink_target_scope():
    c=component(); p=c['cad_planning'][0]; r=p['capabilities']['scenarios'][0]['routes'][0]
    r['covered_feature_ids']=['datum']; r['feature_methods']=r['feature_methods'][:1]
    p['sequences']=plan_manufacturing_sequences(p['capabilities'])
    exported=c['capability_candidates'][0]; exported['sequence']=deepcopy(p['sequences']['scenarios'][0]['routes'][0])
    exported['steps']=exported['steps'][:1]
    assert 'target_feature_set_mismatch' in codes(c)


def test_stock_result_cannot_replace_missing_source_declaration(tmp_path):
    bom,inputs=fixture(tmp_path)
    inputs['P1'][0]['stock_scenarios'][0].update(form='purchased_finished',make_buy='buy',target_conformity_reference='supplier statement')
    c=reconstruct(bom,cad_inputs=inputs)['components'][0]
    c['cad_planning'][0]['capabilities']['scenarios'][0]['stock']['scenario']['target_conformity_reference']=None
    assert 'stock_feature_evidence_missing' in codes(c)


def test_bom_only_scope_matches_original_git_source():
    root=Path(__file__).resolve().parents[1]
    source=subprocess.check_output(['git','show','HEAD:backend/domain_packs/mechanical/scope_coverage.py'],cwd=root,text=True)
    original=types.ModuleType('original_scope');exec(compile(source,'original_scope','exec'),original.__dict__)
    for description in ['plain part','machined cooling plate T6','hex head with holes','no coating; plate only']:
        for operations in [[],['laser cut','deburr'],['drill','mill','solution treatment']]:
            c=dict(description=description,capability_candidates=[dict(steps=[dict(process=x) for x in operations])])
            old=deepcopy(c)
            assert component_scope(c)==original.component_scope(old)
            assert c==old
