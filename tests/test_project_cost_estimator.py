from copy import deepcopy
from decimal import Decimal
import json
import pytest
from project_cost_estimator import estimate_project


def value(v):return dict(value=v,reference='test quote',basis='quoted')


def document():
    return dict(components=[dict(component_id='P',quantity_as_stated=3,reference_candidates=[],
        capability_candidates=[dict(steps=[dict(step_id='turn1',process='turn',requires=[])])])])


def request():
    op=dict(operation_id='turn1',batch_size=2,machine_rate_per_hour=value(10),
        machine_hours_per_piece=value(2),setup_hours_per_batch=value(.5),
        labor_rate_per_hour=value(5),labor_hours_per_piece=value(1),setup_labor_hours_per_batch=value(.25),
        energy_rate_per_kwh=value(.2),energy_kwh_per_piece=value(2),setup_energy_kwh_per_batch=value(1),
        tooling_cost_per_batch=value(4),consumables_cost_per_piece=value(1),subcontract_cost_per_piece=value(0))
    return dict(currency='USD',parts={'P':dict(total_material_kg=value(6),material_rate_per_kg=value(2),operations=[op])},
        project_fixed_cost=value(5),overhead_percent=value(10),contingency_percent=value(5))


def test_complete_cost_batch_setup_and_project_markup():
    d,r=document(),request();before=deepcopy((d,r));out=estimate_project(d,r)
    # material12 + machine60 + setup10 + labor17.5 + energy1.6 + tooling8 + consumables3
    assert out['known_direct_subtotal']=='112.10'
    assert out['project_fixed_cost']=='5.00' and out['overhead_cost']=='11.71'
    assert out['total_project_cost']=='135.25'
    assert out['parts'][0]['direct_cost_per_piece']=='37.37'
    assert out['status']=='estimated' and not out['missing_inputs']
    assert (d,r)==before


def test_missing_rate_is_not_zero_or_full_total():
    r=request();del r['parts']['P']['material_rate_per_kg']
    out=estimate_project(document(),r)
    assert out['status']=='partial' and out['total_project_cost'] is None
    assert out['parts'][0]['lines'][0]['cost'] is None
    assert 'P:material_rate_per_kg' in out['missing_inputs']


def test_zero_cost_explicitly_supported():
    r=request();r['project_fixed_cost']=value(0);r['overhead_percent']=value(0);r['contingency_percent']=value(0)
    assert estimate_project(document(),r)['total_project_cost']=='112.10'


def test_missing_operation_budget_blocks_complete_total():
    r=request();r['parts']['P']['operations']=[]
    out=estimate_project(document(),r)
    assert out['known_direct_subtotal']=='12.00' and out['total_project_cost'] is None


@pytest.mark.parametrize('category',['labor','energy','tooling'])
def test_inclusive_rate_prevents_double_charging(category):
    r=request();op=r['parts']['P']['operations'][0];op['machine_rate_includes']=[category]
    with pytest.raises(ValueError,match='charged separately'):estimate_project(document(),r)
    for key in list(op):
        if key.startswith(category+'_') or key.startswith('setup_'+category+'_'):op[key]=None
    out=estimate_project(document(),r)
    assert out['status']=='estimated'
    assert next(l for l in out['parts'][0]['lines'] if l['category']==category)['cost']=='0.00'


@pytest.mark.parametrize('bad',[-1,True,'NaN','Infinity'])
def test_bad_prices_rejected(bad):
    r=request();r['parts']['P']['material_rate_per_kg']=value(bad)
    with pytest.raises(ValueError):estimate_project(document(),r)


@pytest.mark.parametrize('case',['part','operation','duplicate','route','currency'])
def test_invalid_identity_rejected(case):
    r=request();routes=None
    if case=='part':r['parts']['X']=r['parts'].pop('P')
    if case=='operation':r['parts']['P']['operations'][0]['operation_id']='other'
    if case=='duplicate':r['parts']['P']['operations']*=2
    if case=='route':routes={'P':'nonexistent'}
    if case=='currency':r['currency']='usd'
    with pytest.raises(ValueError):estimate_project(document(),r,routes=routes)


def test_no_route_cannot_report_material_as_whole_project():
    d=document();d['components'][0]['capability_candidates']=[]
    r=request();r['parts']['P']['operations']=[]
    out=estimate_project(d,r)
    assert out['total_project_cost'] is None and 'P:selected_route' in out['missing_inputs']


def test_cad_stock_total_mass_not_multiplied_twice_and_quantity_must_match():
    from test_cad_scope_coverage import component
    c=component();c.update(component_id='P',quantity_as_stated=3)
    c['cad_planning'][0]['stock_sizing']=dict(status='proposed',request={'quantity':3},mass={'total_material_kg':6},scenario={'scenario_id':'s1'})
    r=request();r['parts']['P']['total_material_kg']=None;r['parts']['P']['operations']=[]
    out=estimate_project({'components':[c]},r)
    assert out['parts'][0]['lines'][0]['cost']=='12.00'
    assert 'P:CAD_stock_mass' in out['assumed_inputs']
    r['parts']['P']['quantity']=4
    out=estimate_project({'components':[c]},r)
    assert out['parts'][0]['lines'][0]['cost'] is None


def test_alternative_stock_mass_cannot_price_selected_route():
    from test_cad_scope_coverage import component
    c=component();c.update(component_id='P',quantity_as_stated=3)
    c['cad_planning'][0]['stock_sizing']=dict(status='proposed',request={'quantity':3},mass={'total_material_kg':6},scenario={'scenario_id':'different-stock'})
    r=request();r['parts']['P']['total_material_kg']=None;r['parts']['P']['operations']=[]
    out=estimate_project({'components':[c]},r)
    assert out['parts'][0]['lines'][0]['cost'] is None


def test_empty_project_cannot_produce_complete_zero_estimate():
    with pytest.raises(ValueError,match='nonempty'):
        estimate_project({'components':[]},dict(currency='USD',parts={}))


def test_workflow_cost_opt_in_and_default_unchanged(tmp_path):
    from run_workflow import run
    bom=tmp_path/'bom.json';bom.write_text(json.dumps([dict(id='P',description='plate',material='Steel',quantity=3)]))
    before=run(bom,tmp_path/'before')
    assert 'project_cost' not in before and not (tmp_path/'before/08_project_cost_estimate.json').exists()
    r=request();r['parts']['P']['operations']=[]
    after=run(bom,tmp_path/'after',cost_inputs=r)
    assert after['project_cost']['status']=='partial'
    assert (tmp_path/'after/08_project_cost_estimate.json').exists()
    assert after['stages'][:-1]==before['stages']
