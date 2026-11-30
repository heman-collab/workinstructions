from copy import deepcopy
import pytest
from cad_feature_adapter import adapt_part
from stock_state_planner import plan_stock_state


def shaft():
    return adapt_part(dict(id='shaft',geometry=dict(valid=True,faces=[{'id':'f'}],
        external_forms=[dict(id='c',kind='external_cylinder',status='recognized',face_ids=['f'],
                             diameter_mm=16,axial_extent_mm=532)])),source_reference='shaft.step')


def scenario(**kw):
    s=dict(scenario_id='s1',status='declared',form='bar',make_buy='make',material='Steel',
           cross_section='round',basis='Stock register',evidence=[dict(source='engineering',reference='register:1')],
           diameter={'value':20,'unit':'mm'},length={'value':550,'unit':'mm'})
    s.update(kw);return s


def plan(s=None,part=None):
    return plan_stock_state(part or shaft(),[s or scenario()])['scenarios'][0]


def test_oversize_bar_requires_change_without_selecting_a_process():
    result=plan_stock_state(shaft(),[scenario()]); p=result['scenarios'][0]
    assert p['feature_states'][0]['state']=='transformation_required'
    assert p['feature_states'][0]['required_change']=='reduce_nominal_cylinder_envelope'
    assert p['manufacturing_feasibility']=='not_assessed'
    assert result['manufacturing_processes']==[] and result['selected_scenario_id'] is None


def test_purchased_finished_requires_explicit_conformity():
    s=scenario(form='purchased_finished',make_buy='buy',diameter=None,length=None)
    assert plan(s)['feature_states'][0]['state']=='unknown'
    s['target_conformity_reference']='supplier drawing rev A conforms to target'
    assert plan(s)['feature_states'][0]['state']=='already_present'


def test_missing_stock_stays_unknown_and_suggestions_are_only_proposals():
    r=plan_stock_state(shaft())
    assert r['status']=='stock_undeclared' and r['scenarios']==[]
    assert all(x['status']=='proposed' for x in r['form_suggestions'])
    assert r['selected_scenario_id'] is None


def test_proposed_bar_comparison_remains_conditional():
    r=plan(scenario(status='proposed'))
    assert r['status']=='unresolved'
    assert r['feature_states'][0]['conditional_on_stock_confirmation'] is True


def test_nominal_equal_does_not_assert_finished():
    r=plan(scenario(diameter={'value':16,'unit':'mm'},length={'value':532,'unit':'mm'}))
    assert r['feature_states'][0]['state']=='unknown'


@pytest.mark.parametrize('field,value',[('diameter',15),('length',531)])
def test_undersize_round_bar(field,value):
    r=plan(scenario(**{field:{'value':value,'unit':'mm'}}))
    assert r['status']=='incompatible_nominal_size'


def test_stock_unit_conversion():
    p=plan(scenario(diameter={'value':2,'unit':'cm'},length={'value':.55,'unit':'m'}))
    assert p['normalized_stock_dimensions_mm']=={'diameter':20,'length':550}


def test_channel_present_in_tube_but_hole_absent():
    p=adapt_part(dict(id='rail',geometry=dict(valid=True,faces=[{'id':'f'}],surface_features=[
        dict(id='channel',kind='rectangular_channel',status='recognized',face_ids=['f'],width_mm=30)],
        hole_features=[dict(id='hole',classification='through',face_ids=['f'],diameters_mm=[8],depth_mm=3)])),source_reference='rail.step')
    s=scenario(form='tube',diameter=None,length=None,feature_states=[
        dict(feature_id='channel',state='present_to_target',reference='tube-section-drawing'),
        dict(feature_id='hole',state='absent',reference='unperforated-stock-drawing')])
    r=plan(s,p)
    states={x['feature_id']:x['state'] for x in r['feature_states']}
    assert states=={'hole':'transformation_required','channel':'already_present'}
    s['feature_states']=[]
    assert all(x['state']=='unknown' for x in plan(s,p)['feature_states'])


def test_unknown_feature_not_resolved_by_finished_declaration():
    p=shaft(); p['features'][0]['status']='unresolved'
    r=plan(scenario(form='purchased_finished',make_buy='buy',target_conformity_reference='drawing'),p)
    assert r['feature_states'][0]['state']=='unknown'


def test_missing_target_dimension_not_resolved_by_stock_declaration():
    p=shaft(); obs=p['requirements_input']['observations'][0]
    obs.update(value=None,status='unresolved',basis='missing')
    r=plan(scenario(feature_states=[dict(feature_id='c',state='present_to_target',reference='drawing')]),p)
    assert r['feature_states'][0]['state']=='unknown'


def test_compound_part_does_not_compare_whole_stock_to_one_feature():
    p=shaft(); f=deepcopy(p['features'][0]);f['id']='c2';p['features'].append(f)
    p['requirements_input']['feature_ids'].append('c2')
    r=plan(part=p)
    assert all(x['state']=='unknown' for x in r['feature_states'])


def test_input_not_mutated_and_alternatives_not_selected():
    p=shaft(); s=[scenario(),scenario(scenario_id='s2',status='proposed')]; before=deepcopy((p,s))
    r=plan_stock_state(p,s)
    assert len(r['scenarios'])==2 and r['selected_scenario_id'] is None
    assert (p,s)==before


@pytest.mark.parametrize('size',[{'value':True,'unit':'mm'},{'value':0,'unit':'mm'},
    {'value':-1,'unit':'mm'},{'value':float('nan'),'unit':'mm'},{'value':20,'unit':'kg'},
    {'value':'20','unit':'mm'},{'value':20,'unit':'nonsense'}])
def test_bad_size_rejected(size):
    with pytest.raises(ValueError):plan(scenario(diameter=size))


@pytest.mark.parametrize('updates',[
    {'evidence':[]},{'basis':' '},{'cross_section':'rectangular'},
    {'form':'purchased_finished','make_buy':'make'}, {'target_conformity_reference':'drawing'},
    {'feature_states':[{'feature_id':'missing','state':'absent','reference':'r'}]},
    {'feature_states':[{'feature_id':'c','state':'absent','reference':'r'}]*2}])
def test_invalid_declarations(updates):
    with pytest.raises(ValueError):plan(scenario(**updates))


def test_contradictory_finished_declaration():
    with pytest.raises(ValueError):plan(scenario(form='purchased_finished',make_buy='buy',target_conformity_reference='r',
        feature_states=[dict(feature_id='c',state='absent',reference='r')]))


def test_duplicate_scenario_id():
    with pytest.raises(ValueError):plan_stock_state(shaft(),[scenario(),scenario()])


def test_foreign_requirements_rejected():
    p=shaft();p['definition_id']='other'
    with pytest.raises(ValueError):plan_stock_state(p)


def test_missing_material_make_buy_remain_questions():
    r=plan(scenario(material=None,make_buy='unknown'))
    assert r['status']=='unresolved' and len(r['questions'])==2
