"""Unsupported test choices verify conservation and provenance, not real yields."""
import json
from pathlib import Path
from copy import deepcopy
import pytest
from engineering_calculation_engine import CalculationEngine, solve
from engineering_models import REGISTRY
from engineering_evidence import MachineEvidence
from manufacturing_systems_engineer import ManufacturingSystemsEngineer
from universal_operation_agent import UniversalOperationAgent

ROOT=Path(__file__).resolve().parents[1]
POLICY={'allow_hypothetical':True,'allow_hypothetical_equipment':True}
CHOICES=dict(material_retention=.8,acceptance_yield_mass=.9,scrap_share=.5,
    remnant_share=.3,addition_mass=0.,accumulation_mass=0.,reference_duration=10.,
    operating_input_power=2.,load_factor=.5)
class Model:
    identity={'model':'synthetic-test-only'}
    calls=0
    def structured(self,*args):
        self.calls+=1
        return dict(recipe='fractional_mass',values=deepcopy(CHOICES),
            rationale='Unsupported synthetic sensitivity case.',conditions=['Single feed and no added mass.'],unresolved=['Tooling unknown.'])

def fixture():return json.loads((ROOT/'examples/copper_busbar_flowline.json').read_text())
def engine(folder,model):return CalculationEngine(folder,model=model,evidence=MachineEvidence(folder/'sources',allow_network=False),max_reselections=0,max_generation_attempts=0)

def test_full_feedback_hypothesis_and_cache(tmp_path):
    d=fixture();d['contextual_scenario_policy']=POLICY
    m=Model();e=engine(tmp_path/'engine',m)
    result=ManufacturingSystemsEngineer(tmp_path/'run',operator=UniversalOperationAgent(tmp_path/'operator',engine=e)).run(d)
    s=result['scenarios'][0]
    assert m.calls==4
    assert all(r['status']=='hypothetical_scenario_ready' for r in s['contextual_scenarios'].values()),s['contextual_scenarios']
    assert all(r['material_execution_status']=='simulated' for r in s['operations'].values()),s['unresolved']
    assert s['final_output'][0]['delivered']['value']==pytest.approx(.18)
    assert s['raw_material_demand'][0]['quantity']['value']==pytest.approx(.18/(.8*.9)**4)
    assert all(r['port_material_balance']['status']=='passed' for r in s['operations'].values())
    assert s['aggregates']['batch']['energy']['status']=='calculated_subtotal'
    # Persistent cache, across engine instances; model is not called again.
    fresh=engine(tmp_path/'engine',m)
    op=d['planner_input']['process_engineering']['operations'][0];spec=d['operation_contracts'][0]
    _,report=fresh.contextual_scenario(op,spec,[],POLICY)
    assert report['cache_hit'] and m.calls==4
    assert report['machine']['hypothetical']

def test_preserves_known_values_and_rejects_unrepresentable_dimensions(tmp_path):
    d=fixture();op=d['planner_input']['process_engineering']['operations'][0];spec=d['operation_contracts'][0]
    spec['request']['operation_context']['parameters']['material_retention']={'value':.95,'unit':'1'}
    out,report=engine(tmp_path,Model()).contextual_scenario(op,spec,[],POLICY)
    assert report['status']=='hypothetical_scenario_ready',report
    assert 'material_retention' not in out['request']['operation_context']['scenarios'][0]['assumptions']
    assert out['request']['operation_context']['parameters']['material_retention']['value']==.95
    op['requirements']['dimensions']={'curvature':{'value':1,'unit':'m'}}
    _,report=engine(tmp_path,Model()).contextual_scenario(op,spec,[],POLICY)
    assert report['status']=='unresolved'

def test_rejects_inconsistent_waste_and_nonzero_additions(tmp_path):
    model=REGISTRY['single_feed_material_scenario']
    values={k:{'value':v,'unit':model.inputs[k].unit} for k,v in dict(input_mass=1,material_retention=.8,acceptance_yield_mass=.9,scrap_share=.8,remnant_share=.3,addition_mass=0,accumulation_mass=0).items()}
    with pytest.raises(ValueError,match='shares'):solve(model,values)
    values['scrap_share']['value']=.5;values['addition_mass']['value']=.1
    with pytest.raises(ValueError,match='zero additions'):solve(model,values)

def test_plate_geometry_rejects_unvalidated_intervals():
    model=REGISTRY['plate_stock_retention']
    values={k:{'value':v,'unit':model.inputs[k].unit} for k,v in dict(reference_mass=1,density=1000,width=.1,thickness=.01,hole_diameter=0,hole_count=0,length_allowance=1,width_allowance=0,thickness_allowance=0).items()}
    values['width']={'range':[.1,.2],'unit':'m'}
    with pytest.raises(ValueError,match='scalar'):solve(model,values)

def test_small_repair_bounded_and_preserves_existing_choices(tmp_path):
    class Missing(Model):
        def structured(self,payload,schema,prompt):
            self.calls+=1
            if 'missing_units' in payload:
                assert set(schema['required'])=={'reference_duration'}
                return {'reference_duration':10.}
            proposal=Model.structured(self,payload,schema,prompt)
            proposal['values'].pop('reference_duration')
            return proposal
    d=fixture();m=Missing();e=engine(tmp_path,m)
    _,r=e.contextual_scenario(d['planner_input']['process_engineering']['operations'][0],d['operation_contracts'][0],[],POLICY)
    assert r['status']=='hypothetical_scenario_ready',r
    assert e.contextual_calls==2 and r['proposal']['values']['material_retention']==.8

def test_known_machine_envelope_rejects_hypothetical_stock(tmp_path):
    class Geometry(Model):
        def structured(self,*args):
            p=super().structured(*args);p['recipe']='plate_geometry';p['values'].pop('material_retention')
            p['values'].update(density=1000.,width=100.,thickness=10.,hole_diameter=0.,hole_count=0.,length_allowance=0.,width_allowance=0.,thickness_allowance=0.,feed_speed=1.)
            return p
    class Evidence:
        def parameters(self,machine):return {'max_width':dict(value=50.,unit='mm',evidence={'source':'synthetic limit'})},[],[]
    d=fixture();e=engine(tmp_path,Geometry());e.evidence=Evidence()
    # Plate geometry needs a flat-stock mechanism; a through-feed plate finisher here.
    op=d['planner_input']['process_engineering']['operations'][0]
    op['name']='Deburr plate edges';op['equipment_families']=[{'name':'Deburring machine'}]
    _,r=e.contextual_scenario(op,d['operation_contracts'][0],
        [dict(manufacturer='Synthetic limit fixture',model='EX-1',configuration=None)],POLICY)
    assert r['status']=='unresolved' and 'envelope' in r['reason']

def test_valid_geometry_with_attributed_measurements_and_review_flags(tmp_path):
    class Geometry(Model):
        def structured(self,*args):
            p=super().structured(*args);p['recipe']='plate_geometry';p['values'].pop('material_retention')
            p['values'].update(density=1000.,width=100.,thickness=10.,hole_diameter=0.,hole_count=0.,length_allowance=0.,width_allowance=0.,thickness_allowance=1.,feed_speed=1.)
            return p
    d=fixture();e=engine(tmp_path,Geometry())
    op=d['planner_input']['process_engineering']['operations'][0];spec=d['operation_contracts'][0]
    op['name']='Deburr plate edges';op['equipment_families']=[{'name':'Deburring machine'}]
    _,r=e.contextual_scenario(op,spec,[],POLICY)
    assert r['status']=='hypothetical_scenario_ready',r
    assert any(c['requirement']=='stock_thickness_reduction' for c in r['machine_checks'])
    _,cached=e.contextual_scenario(op,spec,[],POLICY)
    assert cached['cache_hit']
    e.model=Model()
    policy=dict(POLICY,allowed_recipes=['fractional_mass'],upstream_scenario_context=[dict(geometry={'material_retention':{'value':.8,'unit':'1'}})])
    _,r=e.contextual_scenario(op,spec,[],policy)
    assert r['status']=='hypothetical_scenario_ready',r
    assert any(c['requirement']=='independent_operation_retention_basis' for c in r['machine_checks'])

def test_applicable_sourced_throughput_and_power_outrank_scenario(tmp_path):
    class Evidence:
        def parameters(self,machine):return {'mass_rate':dict(value=.1,unit='kg/s'),'operating_input_power':dict(value=7.,unit='kW')},[],[]
    d=fixture();e=engine(tmp_path,Model());e.evidence=Evidence()
    out,r=e.contextual_scenario(d['planner_input']['process_engineering']['operations'][0],d['operation_contracts'][0],
        [dict(manufacturer='Synthetic throughput fixture',model='EX-1',configuration=None)],POLICY)
    assert r['status']=='hypothetical_scenario_ready',r
    op=out['request']['operation_context']
    assert next(x for x in op['calculation_requests'] if x['id']=='time')['model']=='mass_throughput_time'
    assert 'operating_input_power' not in op['scenarios'][0]['assumptions']



# --- Findings 9 and 10: geometry-derived workload and physical consistency -------

PLATE=dict(density=2700.,width=100.,thickness=4.,hole_diameter=8.,hole_count=4.,length_allowance=10.,width_allowance=10.,thickness_allowance=0.)


class Laser(Model):
    """Plate scenario for laser cutting; answers repairs from `replies` in order."""
    def __init__(self,replies=(),**changes):self.changes=changes;self.replies=list(replies);self.asked=[]
    def structured(self,payload,schema,prompt):
        if 'problems' in payload:
            self.asked.append((payload,schema,prompt));return {k:self.replies.pop(0) for k in schema['required']}
        p=Model.structured(self,payload,schema,prompt);p['recipe']='plate_geometry'
        p['values'].pop('material_retention');p['values'].pop('reference_duration')
        p['values'].update(PLATE,feed_speed=3000.,pierce_time=.5,**self.changes)
        return p


def laser_case(tmp_path,model):
    d=fixture();op=d['planner_input']['process_engineering']['operations'][0];spec=d['operation_contracts'][0]
    op['name']='Laser cut plate outline';op['equipment_families']=[{'name':'Fibre laser cutting equipment'}]
    return engine(tmp_path,model).contextual_scenario(op,spec,[],POLICY)


def chain(width_mm,holes):
    """Duration from the registered geometry -> cut path -> time chain for one plate."""
    q=lambda v,u:{'value':v,'unit':u}
    geo,_=solve(REGISTRY['plate_stock_retention'],dict(reference_mass=q(1.65,'kg'),density=q(2700,'kg/m**3'),width=q(width_mm,'mm'),
        thickness=q(4,'mm'),hole_diameter=q(8,'mm'),hole_count=q(holes,'1'),length_allowance=q(10,'mm'),width_allowance=q(10,'mm'),thickness_allowance=q(0,'mm')))
    path,_=solve(REGISTRY['plate_cut_path'],dict(part_length=geo['part_length'],width=q(width_mm,'mm'),hole_diameter=q(8,'mm'),hole_count=q(holes,'1')))
    t,_=solve(REGISTRY['path_process_time'],dict(path_length=path['cut_path_length'],feed_speed=q(3000,'mm/min'),
        pierce_count=path['pierce_count'],pierce_time=q(.5,'s')))
    return t['duration']['value']


def test_f9_same_mass_different_geometry_gives_different_runtime():
    # Same 1.65 kg finished plate; a narrower plate is longer and has more outline to cut.
    assert chain(100,4)>chain(200,4)
    assert chain(100,8)>chain(100,4)  # more holes: more cut path and pierces


def test_f9_profile_cutting_time_follows_cut_path_not_reference_duration(tmp_path):
    out,r=laser_case(tmp_path,Laser())
    assert r['status']=='hypothetical_scenario_ready',r
    requests={x['id']:x for x in out['request']['operation_context']['calculation_requests']}
    assert requests['workload']['model']=='plate_cut_path' and requests['piece_time']['model']=='path_process_time' and requests['time']['model']=='pieces_processing_time'
    assert 'reference_duration' not in out['request']['operation_context']['scenarios'][0]['assumptions']


def test_f10_physically_inconsistent_choices_are_violations():
    from engineering_calculation_engine import scenario_violations
    values={'acceptance_yield_mass':{'value':.9,'unit':'1'},'width':{'value':100,'unit':'mm'},
            'hole_diameter':{'value':80,'unit':'mm'},'hole_count':{'value':3,'unit':'1'}}
    found=scenario_violations('plate_geometry',values,{'rationale':'Assume 95% acceptance for a new setup.','conditions':[]},
                              'profile_cutting',{'part_length':{'value':.2,'unit':'m'}})
    messages=' | '.join(m for m,_ in found)
    assert 'states 95% acceptance' in messages and 'Holes remove more than half' in messages
    # Seen live: 0.9999999999999999 acceptance and a deburring scenario at 0 kW.
    found=scenario_violations('fractional_mass',{'acceptance_yield_mass':{'value':0.9999999999999999,'unit':'1'},
        'operating_input_power':{'value':0.,'unit':'kW'}},{'rationale':'','conditions':[]},'through_feed',None)
    messages=' | '.join(m for m,_ in found)
    assert '100% acceptance' in messages and 'Zero operating_input_power' in messages


def test_f10_repair_cannot_return_the_rejected_value(tmp_path):
    # Seen live: the model answered the repair with acceptance 1.0 again, twice.
    model=Laser([1.,1.],acceptance_yield_mass=1.)
    _,r=laser_case(tmp_path,model)
    assert 'acceptance_yield_mass greater than 0 and at most 0.9998' in model.asked[0][2]
    assert len(model.asked)==2 and model.asked[1][0]['rejected_replies']==['acceptance_yield_mass=1.0']
    assert r['status']=='unresolved' and '100% acceptance' in r['reason'] and 'after 2 repair attempt(s)' in r['reason']


def test_f10_values_chosen_only_to_clear_a_limit_are_flagged(tmp_path):
    # Seen live: repairs answered 0.9998 acceptance and 0.001 kW.
    model=Laser([0.9998,0.001],acceptance_yield_mass=1.,operating_input_power=0.)
    out,r=laser_case(tmp_path,model)
    assert r['status']=='hypothetical_scenario_ready',r
    flagged=r['consistency']['limit_driven_values']
    assert flagged['acceptance_yield_mass']['at_upper_limit'] and flagged['operating_input_power']['value']==0.001
    assumptions=out['request']['operation_context']['scenarios'][0]['assumptions']
    assert 'NOT a plausible estimate' in assumptions['operating_input_power']['basis']
