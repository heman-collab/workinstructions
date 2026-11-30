from copy import deepcopy
import pytest
from cad_feature_adapter import adapt_part
from domain_packs.mechanical import capability_planner as planner


def fixture():
    part=adapt_part(dict(id='shaft',geometry=dict(valid=True,faces=[{'id':'f'}],external_forms=[
        dict(id='c',kind='external_cylinder',status='recognized',form='complete_external_cylinder',
             face_ids=['f'],diameter_mm=16,axial_extent_mm=532,axis_direction=[1,0,0])])),source_reference='shaft.step')
    stock=dict(scenario_id='bar',status='declared',form='bar',make_buy='make',material='Steel',
        cross_section='round',diameter={'value':20,'unit':'mm'},length={'value':550,'unit':'mm'},
        basis='Engineering stock declaration',evidence=[dict(source='engineering',reference='stock:1')])
    return part,stock


def run(part=None,stock=None,**kw):
    p,s=fixture()
    return planner.plan_feature_capabilities(part or p,stock_scenarios=[stock or s],material_class='metal',material_reference='BOM:steel',**kw)


def checks():
    r=next(r for r in planner.FEATURE_POLICY['rules'] if r['id']=='external-cylinder-turn')
    return [dict(scenario_id='bar',feature_id='c',rule_id=r['id'],condition=x,status='passed',reference='review:'+x)
            for x in ['qualified_material_grade']+r['preconditions']]


def test_unknown_checks_remain_conditional_with_feature_evidence():
    r=run()['scenarios'][0]['routes'][0]
    assert r['status']=='conditional' and r['unresolved_preconditions']
    method=r['feature_methods'][0]
    assert method['operations']==['turn'] and method['feature_id']=='c'
    assert method['constraints']['diameter_mm']['value']==16
    assert method['source_face_ids']==['f'] and method['source_reference']=='shaft.step'
    assert r['sequencing_status']=='not_assessed'


def test_passed_checks_still_not_manufacturing_approval():
    r=run(checks=checks())['scenarios'][0]['routes'][0]
    assert r['status']=='proposed' and not r['unresolved_preconditions']
    assert r['manufacturing_feasibility']=='not_assessed'


def test_failed_check_rejects_method_not_conditional_route():
    c=checks();c[0]['status']='failed'
    r=run(checks=c)['scenarios'][0]
    assert not r['routes']
    assert r['feature_results'][0]['rejected_methods'][0]['failed_preconditions']==['qualified_material_grade']


def test_finished_stock_avoids_creation_operation():
    p,s=fixture();s.update(form='purchased_finished',make_buy='buy',target_conformity_reference='supplier drawing')
    r=run(p,s)['scenarios'][0]['routes'][0]
    assert r['feature_methods']==[] and r['stock_covered_feature_ids']==['c']


@pytest.mark.parametrize('change',[{'status':'proposed'},{'material':None},{'make_buy':'unknown'}])
def test_missing_stock_basis_blocks_composed_route(change):
    p,s=fixture();s.update(change)
    r=run(p,s)['scenarios'][0]
    assert not r['routes'] and r['missing_requirements']


@pytest.mark.parametrize('material,reference',[(None,'BOM'),('unknown','BOM'),('mixed','BOM'),('metal',None)])
def test_missing_material_basis_no_routes(material,reference):
    p,s=fixture()
    r=planner.plan_feature_capabilities(p,stock_scenarios=[s],material_class=material,material_reference=reference)
    assert not r['scenarios'][0]['routes']


def test_unknown_stock_no_scenarios_or_routes():
    p,_=fixture();r=planner.plan_feature_capabilities(p)
    assert r['scenarios']==[] and r['stock_questions']


def test_missing_and_conflicting_dimensions_block_route():
    for mode in ['missing','conflict']:
        p,s=fixture();obs=p['requirements_input']['observations']
        if mode=='missing':
            obs[:]=[o for o in obs if o['property']!='diameter_mm']
        else:
            other=deepcopy(obs[0]);other.update(observation_id='other',value=18);obs.append(other)
        assert not run(p,s)['scenarios'][0]['routes']


def test_small_stock_cannot_produce_route():
    p,s=fixture();s['diameter']['value']=10
    assert not run(p,s)['scenarios'][0]['routes']


def test_invalid_axis_cannot_be_overridden_by_passed_check():
    p,s=fixture();p['features'][0]['source_record']['axis_direction']=[0,0,0]
    r=run(p,s,checks=checks())['scenarios'][0]['routes'][0]
    assert r['status']=='conditional'
    assert {'feature_id':'c','condition':'target_axis_established'} in r['unresolved_preconditions']


def test_alternatives_and_limit_are_reported(monkeypatch):
    policy=deepcopy(planner.FEATURE_POLICY)
    alternative=deepcopy(policy['rules'][0]);alternative['id']='test-second-qualified-method'
    policy['rules'].append(alternative);monkeypatch.setattr(planner,'FEATURE_POLICY',policy)
    r=run(max_routes=1)['scenarios'][0]
    assert r['candidate_combination_count']==2 and r['alternatives_truncated'] is True
    assert len(r['routes'])==1


@pytest.mark.parametrize('n',[0,-1,True,1.5])
def test_invalid_limit(n):
    with pytest.raises(ValueError):run(max_routes=n)


@pytest.mark.parametrize('change',[{'feature_id':'missing'},{'rule_id':'missing'},
    {'condition':'confirmed_stock_scenario'},{'reference':''},{'status':True},{'scenario_id':'other'}])
def test_bad_assertions_rejected(change):
    c=checks()[0];c.update(change)
    with pytest.raises(ValueError):run(checks=[c])


def test_duplicate_checks_not_last_wins():
    c=checks()[0]
    with pytest.raises(ValueError):run(checks=[c,c])


def test_inputs_unchanged():
    p,s=fixture();c=checks();before=deepcopy((p,s,c))
    run(p,s,checks=c)
    assert (p,s,c)==before


def test_unsupported_goal_is_explicit_not_omitted():
    p,s=fixture();p['features'][0]['kind']='rectangular_channel'
    s['feature_states']=[dict(feature_id='c',state='absent',reference='solid stock')]
    r=run(p,s)['scenarios'][0]
    assert not r['routes']
    assert r['feature_results'][0]['status']=='unsupported_or_unresolved'


def test_multiple_features_keep_methods_separate_and_no_cross_feature_order():
    p,s=fixture();f=deepcopy(p['features'][0]);f['id']='second';p['features'].append(f)
    p['requirements_input']['feature_ids'].append('second')
    for o in list(p['requirements_input']['observations']):
        p['requirements_input']['observations'].append(dict(o,observation_id='second/'+o['observation_id'],owner_id='second'))
    s['feature_states']=[dict(feature_id=fid,state='absent',reference='stock drawing') for fid in ['c','second']]
    r=run(p,s)['scenarios'][0]['routes'][0]
    assert {m['feature_id'] for m in r['feature_methods']}=={'c','second'}
    assert r['sequencing_status']=='not_assessed'
