import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from copy import deepcopy
import json
import math
import pytest
from engineering_calculation_engine import CalculationEngine
from engineering_evidence import adapt
from engineering_models import REGISTRY
from provisional_engineering_models import RestrictedModel,ModelGenerationFallback,parse_expression

def proposal():
    return {'name':'pressure_volume_work','description':'Constant differential fluid pressure work',
        'inputs':[{'symbol':'p','parameter':'pressure_difference','unit':'Pa','meaning':'Differential fluid pressure','scope':'operation','nonnegative':True},
                  {'symbol':'v','parameter':'displaced_volume','unit':'m**3','meaning':'Displaced fluid volume','scope':'operation','nonnegative':True}],
        'equations':[{'output':'useful_work','unit':'J','expression':'p * v','basis':'Constant pressure boundary work W = delta p times displaced volume','nonnegative':True}],
        'conditions':[{'id':'constant_pressure','statement':'Differential pressure is constant during displacement','rationale':'Integral of pressure over volume reduces to a product'}],
        'limitations':['Excludes pump efficiency and fluid leakage; provisional physics requires review'],
        'sanity_cases':[{'inputs':{'p':100.0,'v':2.0},'expected':{'useful_work':200.0}}]}

def operation():
    return {'operation_id':'hydraulic','part_id':'part-1','name':'Hydraulic fluid displacement',
        'equipment_families':[{'name':'Hydraulic actuator','required_capability':'Displace fluid at stated pressure','rationale':'Pressure performs boundary work','assumptions':['Constant differential pressure']}],
        'requirements':{'material':'Hydraulic fluid'},'parameters':{
            'pressure_difference':{'value':100,'unit':'kPa'},'displaced_volume':{'value':10,'unit':'liter'}},
        'calculation_requests':[{'id':'missing','model':'hydraulic_boundary_work','bindings':{}}],
        'desired_outputs':{'useful_work':{'unit':'J','meaning':'Useful hydraulic boundary work'}},'conditions':{}}

class Qwen:
    identity={'provider':'fixture','model':'qwen3:4b'}
    timeout=300
    def __init__(self,responses=None):self.responses=responses or [proposal()];self.calls=[]
    def structured(self,payload,schema,prompt):
        index=len(self.calls);self.calls.append(deepcopy(payload))
        result=self.responses[min(index,len(self.responses)-1)]
        if isinstance(result,Exception):raise result
        return deepcopy(result)

def test_restricted_units_and_current_input_execution():
    model=RestrictedModel(proposal(),operation()['desired_outputs'])
    assert model.solve(operation()['parameters'])['useful_work']['value']==pytest.approx(1000)

@pytest.mark.parametrize('expr',[
    '__import__("os").system("whoami")','p.__class__','p[0]','[p for x in v]','lambda: p',
    'eval(p)','open(p)','p if p else v','p ** v','p ** 99','p * 0.85','p * 9999999',
    '(x := p)','sum(p,v)','sqrt(p, v)','sqrt(x=p)','"text"','True','p//v','p%v'])
def test_rejects_non_arithmetic_and_hidden_defaults(expr):
    with pytest.raises(ValueError):parse_expression(expr,{'p','v'})

def test_bounds_depth_and_size():
    with pytest.raises(ValueError):parse_expression('p+'*100+'p',{'p'})
    with pytest.raises(ValueError):parse_expression('sqrt('*20+'p'+')'*20,{'p'})
    with pytest.raises(ValueError):parse_expression('p'*600,{'p'})

def test_dimension_mismatch_and_inconsistent_sanity_case():
    p=proposal();p['equations'][0]['expression']='p+v'
    with pytest.raises(ValueError,match='compatible'):RestrictedModel(p,operation()['desired_outputs'])
    p=proposal();p['equations'][0]['unit']='kg'
    with pytest.raises(ValueError,match='dimension'):RestrictedModel(p,operation()['desired_outputs'])
    p=proposal();p['sanity_cases'][0]['expected']['useful_work']=9.0
    with pytest.raises(ValueError,match='Sanity'):RestrictedModel(p,operation()['desired_outputs'])

def test_unknown_forward_duplicate_missing_outputs():
    p=proposal();p['equations'][0]['expression']='future * v'
    with pytest.raises(ValueError,match='symbol'):RestrictedModel(p,operation()['desired_outputs'])
    p=proposal();p['inputs'][1]['symbol']='p'
    with pytest.raises(ValueError,match='Duplicate'):RestrictedModel(p,operation()['desired_outputs'])
    with pytest.raises(ValueError,match='desired'):RestrictedModel(proposal(),{'energy':{'unit':'kWh'}})

def square_model():
    return {'name':'square','description':'Square length test',
        'inputs':[{'symbol':'x','parameter':'x','unit':'m','meaning':'Signed coordinate','scope':'operation','nonnegative':False}],
        'equations':[{'output':'area','unit':'m**2','expression':'x ** 2','basis':'Algebraic square','nonnegative':True}],
        'conditions':[{'id':'test','statement':'Algebraic test only','rationale':'Exercise interval arithmetic'}],
        'limitations':['Fixture not a process model'],'sanity_cases':[{'inputs':{'x':2.0},'expected':{'area':4.0}}]}

def test_nonmonotone_interval_includes_interior_zero():
    model=RestrictedModel(square_model(),{'area':{'unit':'m**2'}})
    result=model.solve({'x':{'range':[-2,3],'unit':'m'}})
    assert result['area']['range']==[0,9]

def test_division_zero_and_negative_root_are_rejected():
    p=square_model();p['equations'][0].update(unit='1/m',expression='1/x');p['sanity_cases'][0]['expected']['area']=.5
    model=RestrictedModel(p,{'area':{'unit':'1/m'}})
    with pytest.raises(ValueError,match='zero'):model.solve({'x':{'range':[-1,1],'unit':'m'}})
    p=square_model();p['inputs'][0]['unit']='m**2';p['equations'][0].update(unit='m',expression='sqrt(x)')
    p['sanity_cases'][0]={'inputs':{'x':4.0},'expected':{'area':2.0}}
    model=RestrictedModel(p,{'area':{'unit':'m'}})
    with pytest.raises(ValueError,match='negative'):model.solve({'x':{'value':-1,'unit':'m**2'}})

def test_retry_feedback_and_persisted_reuse(tmp_path):
    wrong=proposal();wrong['equations'][0]['unit']='kg'
    qwen=Qwen([wrong,proposal()]);op=adapt({'operations':[operation()]})[0]
    fallback=ModelGenerationFallback(tmp_path,qwen)
    model,report=fallback.obtain(op,op['parameters'])
    assert model and report['status']=='generated_provisional' and len(qwen.calls)==2
    assert 'dimension' in str(qwen.calls[1]['validation_errors'])
    assert qwen.calls[0]['operation']['equipment_families'][0]['required_capability']
    assert qwen.calls[0]['known_inputs']['pressure_difference']['value']==100000
    assert qwen.calls[0]['known_inputs']['displaced_volume']['value']==pytest.approx(.01)
    op['parameters']['pressure_difference']['value']=200
    reused,again=ModelGenerationFallback(tmp_path).obtain(op,op['parameters'])
    assert again['status']=='reused_provisional'
    assert reused.solve(op['parameters'])['useful_work']['value']==pytest.approx(2000)
    assert 'pressure_volume_work' not in REGISTRY

def test_cache_tampering_and_context_change(tmp_path):
    op=adapt({'operations':[operation()]})[0]
    _,report=ModelGenerationFallback(tmp_path,Qwen()).obtain(op,op['parameters'])
    path=Path(report['model_file']);stored=json.loads(path.read_text());stored['proposal']['equations'][0]['expression']='p/v';path.write_text(json.dumps(stored))
    m,r=ModelGenerationFallback(tmp_path).obtain(op,op['parameters'])
    assert m is None and r['attempts'][0]['kind']=='cache_rejected'
    op['context']['equipment_families'][0]['name']='Different equipment'
    assert ModelGenerationFallback(tmp_path).obtain(op,op['parameters'])[0] is None

def test_retry_budget_missing_desired_and_offline(tmp_path):
    q=Qwen([RuntimeError('model unavailable')]);op=adapt({'operations':[operation()]})[0]
    m,r=ModelGenerationFallback(tmp_path,q,max_attempts=2).obtain(op,op['parameters'])
    assert m is None and len(q.calls)==2 and r['status']=='partial'
    op.pop('desired_outputs')
    assert 'desired_outputs' in str(ModelGenerationFallback(tmp_path,q).obtain(op,op['parameters'])[1]['missing'])
    assert len(q.calls)==2

def test_integration_provisional_never_validated_complete(tmp_path):
    q=Qwen();engine=CalculationEngine(tmp_path/'run',generation_model=q,provisional_store=tmp_path/'cache')
    result=engine.run({'operations':[operation()]})
    r=result['operations'][0]
    assert r['status']=='provisional_for_requested_outputs'
    assert r['scenarios'][0]['results'][0]['status']=='provisional_estimate'
    assert r['scenarios'][0]['results'][0]['outputs']['useful_work']['value']==pytest.approx(1000)
    assert result['summary']['complete_for_requested_models']==0

def test_no_fallback_for_missing_registered_inputs(tmp_path):
    op=operation();op['calculation_requests']=[{'id':'heat','model':'sensible_heat'}]
    q=Qwen();result=CalculationEngine(tmp_path, generation_model=q,provisional_store=tmp_path/'cache').run({'operations':[op]})
    assert not q.calls and result['operations'][0]['model_generation']['status']=='not_needed'

def test_missing_input_and_false_condition_remain_partial(tmp_path):
    op=operation();op['parameters'].pop('displaced_volume')
    engine=CalculationEngine(tmp_path,generation_model=Qwen(),provisional_store=tmp_path/'cache')
    r=engine.run({'operations':[op]})['operations'][0]
    assert r['status']=='partial' and 'displaced_volume' in str(r['scenarios'][0]['results'][0]['missing'])
    op=operation();op['conditions']['constant_pressure']=False
    r=engine.run({'operations':[op]})['operations'][0]
    assert r['status']=='partial' and 'Contradicted' in str(r['scenarios'][0]['results'][0]['missing'])

def test_machine_attribution_and_apparent_power():
    p=proposal();p['inputs'][0]['scope']='machine';m=RestrictedModel(p,operation()['desired_outputs'])
    with pytest.raises(ValueError,match='attribution'):m.solve(operation()['parameters'])
    p['inputs'][0]['unit']='kVA'
    with pytest.raises(ValueError,match='Apparent'):RestrictedModel(p,operation()['desired_outputs'])

def test_nonfinite_and_reversed_runtime_intervals():
    m=RestrictedModel(proposal(),operation()['desired_outputs']);params=operation()['parameters']
    params['pressure_difference']['value']=math.inf
    with pytest.raises(ValueError):m.solve(params)
    params['pressure_difference']={'range':[10,5],'unit':'Pa'}
    with pytest.raises(ValueError):m.solve(params)

def test_reciprocal_units_but_not_scale_expressions():
    from app.core.measurements import normalize_measurement
    assert normalize_measurement({'value':2,'unit':'1/m'},'m**-1')['value']==2
    for unit in ('2/m','0.1/m','11/m'):
        with pytest.raises(ValueError):normalize_measurement({'value':1,'unit':unit})

def test_provisional_machine_scope_cannot_override_configuration(tmp_path):
    p=proposal();p['inputs'][0]['scope']='machine'
    m=RestrictedModel(p,operation()['desired_outputs']);params=operation()['parameters']
    params['pressure_difference']['machine']={'manufacturer':'Fixture','model':'M1','configuration':'old'}
    with pytest.raises(ValueError):m.solve(params,{'manufacturer':'Fixture','model':'M1','configuration':'new'})

def test_unknown_generation_does_not_run_when_planner_failed(tmp_path):
    q=Qwen([RuntimeError('planner unavailable')]);op=operation();op['calculation_requests']=[]
    r=CalculationEngine(tmp_path,model=q,provisional_store=tmp_path/'cache').run({'operations':[op]})['operations'][0]
    assert r['model_generation']['status']=='not_attempted' and len(q.calls)==1

def test_provisional_scenario_requires_basis_and_preserves_known_values(tmp_path):
    op=operation();op['parameters'].pop('displaced_volume')
    op['scenarios']=[{'id':'scenario','assumptions':{'displaced_volume':{'value':10,'unit':'liter'}}}]
    engine=CalculationEngine(tmp_path,generation_model=Qwen(),provisional_store=tmp_path/'cache')
    r=engine.run({'operations':[op]})['operations'][0]
    assert r['status']=='partial'
    op['scenarios'][0]['assumptions']['displaced_volume'].update(basis='User what-if scenario',rationale='Sensitivity to displaced volume',applicability_conditions=['Constant pressure displacement'])
    r=engine.run({'operations':[op]})['operations'][0]
    assert r['status']=='provisional_for_requested_outputs'
    assert r['scenarios'][0]['results'][0]['assumptions'][0]['origin']=='assumption'

def test_generation_zero_budget_and_timeout_forwarding(tmp_path):
    class TimeoutQwen(Qwen):
        def structured(self,*args):
            assert 0<self.timeout<=3
            return super().structured(*args)
    op=adapt({'operations':[operation()]})[0]
    q=TimeoutQwen()
    assert ModelGenerationFallback(tmp_path/'zero',q,max_attempts=0).obtain(op,op['parameters'])[0] is None
    assert not q.calls
    assert ModelGenerationFallback(tmp_path/'one',q,max_seconds=3).obtain(op,op['parameters'])[0]


def test_provisional_model_cannot_certify_itself_against_validated_physics(tmp_path):
    def work_proposal(expression):
        return {'name':'carriage_work','description':'Work to move the carriage',
                'inputs':[{'symbol':'f','parameter':'force','unit':'N','meaning':'Force along motion','scope':'operation','nonnegative':True},
                          {'symbol':'d','parameter':'travel_length','unit':'m','meaning':'Distance','scope':'operation','nonnegative':True}],
                'equations':[{'output':'useful_work','unit':'J','expression':expression,'basis':'Work','nonnegative':True}],
                'conditions':[{'id':'constant_force','statement':'Force constant','rationale':'Simple work'}],'limitations':['Test'],
                'sanity_cases':[{'inputs':{'f':10.0,'d':2.0},'expected':{'useful_work':40.0 if '2' in expression else 20.0}}]}
    op={'context':{'name':'Push carriage'},'conditions':{},'desired_outputs':{'useful_work':{'unit':'J','meaning':'Work to move the carriage'}}}
    params={'force':{'value':100,'unit':'N'},'travel_length':{'value':3,'unit':'m'}}
    model,report=ModelGenerationFallback(tmp_path/'a',Qwen([work_proposal('2 * f * d')]),max_attempts=1).obtain(op,params)
    assert model is None and 'contradicts a registered model' in report['attempts'][0]['reason']
    model,report=ModelGenerationFallback(tmp_path/'b',Qwen([work_proposal('f * d')]),max_attempts=1).obtain(op,params)
    assert model is not None and report['validation']['independent_check']['status']=='consistent_with_registered_model'
