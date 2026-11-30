import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from copy import deepcopy
import math
import pytest
from engineering_models import REGISTRY
from engineering_calculation_engine import CalculationEngine, solve, resolve_value
from engineering_evidence import MachineEvidence, adapt, identity, compatibility

def obs(value,unit,**kw):return dict(value=value,unit=unit,**kw)
def req(model,id=None,bindings=None):
    return dict(id=id or model,model=model,bindings=bindings or {},rationale='Test physics contract',condition_assumptions={})
def operation(parameters=None,requests=None,machine=None):
    requests=requests or []
    return dict(operation_id='o1',part_id='p1',route_id='r1',name='Manufacture item',requirements={},
        equipment_families=[dict(name='General equipment',required_capability='Manufacture item',rationale='Fixture context')],
        parameters=parameters or {},calculation_requests=requests,
        conditions={c:True for r in requests if r['model'] in REGISTRY for c in REGISTRY[r['model']].conditions},selected_machine=machine)
def run(tmp,op,**kw):return CalculationEngine(tmp,**kw).run({'operations':[op]})['operations'][0]
def outcome(result,index=0):return result['scenarios'][0]['results'][index]

# Numerical reference cases cover every registered physical model.
CASES=[
 ('plate_stock_retention',{'reference_mass':1,'density':1000,'width':.1,'thickness':.01,'hole_diameter':0,'hole_count':0,'length_allowance':1,'width_allowance':0,'thickness_allowance':0},'material_retention',.5),
 ('single_feed_material_scenario',{'input_mass':1,'material_retention':.8,'acceptance_yield_mass':.9,'scrap_share':.5,'remnant_share':.3,'addition_mass':0,'accumulation_mass':0},'accepted_mass',.72),
 ('reference_mass_time',{'mass':2,'reference_mass':.5,'reference_duration':10},'duration',40),
 ('mass_from_count',{'count':2,'mass_per_item':3},'mass',6),
 ('mass_forward',{'input_mass':10,'yield_fraction':.8},'output_mass',8),
 ('mass_upstream',{'output_mass':8,'yield_fraction':.8},'input_mass',10),
 ('mass_closure',{'input_mass':10,'output_mass':8,'loss_mass':1,'accumulation_mass':1},'closure_residual',0),
 ('rectangular_volume',{'length':2,'width':3,'thickness':4},'volume',24),
 ('cylinder_volume',{'length':2,'diameter':2},'volume',2*math.pi),
 ('mass_from_volume',{'volume':2,'density':3},'mass',6),
 ('volume_from_mass',{'mass':6,'density':3},'volume',2),
 ('batch_mass',{'mass':21,'batch_mass_capacity':10,'fill_fraction':.8},'batches',3),
 ('batch_volume',{'volume':21,'batch_volume_capacity':10,'fill_fraction':.8},'batches',3),
 ('batch_time',{'batches':3,'cycle_time':60,'setup_time':10},'duration',190),
 ('mass_throughput_time',{'mass':100,'mass_rate':2},'duration',50),
 ('count_throughput_time',{'count':100,'count_rate':2},'duration',50),
 ('feed_time',{'travel_length':10,'feed_speed':2},'duration',5),
 ('pieces_processing_time',{'piece_duration':6,'accepted_mass':.9,'mass_per_piece':.1,'acceptance_yield_mass':.9},'duration',60),
 # 2*(0.3+0.1) + 2*pi*0.01 = 0.8 + 0.0628319 m of cut path
 ('plate_cut_path',{'part_length':.3,'width':.1,'hole_diameter':.01,'hole_count':2},'cut_path_length',0.8628318530717959),
 # 1.2 m / 0.02 m/s + 3 pierces * 0.5 s = 60 + 1.5 s
 ('path_process_time',{'path_length':1.2,'feed_speed':.02,'pierce_count':3,'pierce_time':.5},'duration',61.5),
 ('force_work',{'force':10,'travel_length':2},'useful_work',20),
 ('rotation_work',{'torque':10,'angle':2},'useful_work',20),
 ('temperature_rise',{'initial_temperature':273.15,'final_temperature':373.15},'temperature_difference',100),
 ('sensible_heat',{'mass':2,'specific_heat':1000,'temperature_difference':20},'useful_heat',40000),
 ('latent_heat',{'phase_change_mass':2,'latent_heat':1000},'useful_heat',2000),
 ('conduction',{'thermal_conductivity':2,'area':3,'temperature_difference':10,'wall_thickness':.5,'duration':4},'heat_transfer',480),
 ('work_input_energy',{'useful_work':3600000,'efficiency':.5},'input_energy',2),
 ('heat_input_energy',{'useful_heat':3600000,'efficiency':.5},'input_energy',2),
 ('operating_power_energy',{'operating_input_power':2,'duration':7200},'input_energy',4),
 ('rated_power_scenario',{'rated_input_power':2,'load_factor':.5,'duration':7200},'input_energy',2),
 ('specific_energy',{'mass':2,'specific_energy':3},'input_energy',6),
 ('operation_material_ledger',{'input_mass':1,'addition_mass':0,'accepted_mass':.72,'rejected_mass':.08,'scrap_mass':.10,'remnant_mass':.06,'loss_mass':.04,'accumulation_mass':0},'material_retention',.8),
 ('operation_forward_material',{'input_mass':1,'addition_mass':0,'scrap_mass':.10,'remnant_mass':.06,'loss_mass':.04,'accumulation_mass':0,'acceptance_yield_mass':.9},'accepted_mass',.72),
 ('operation_backward_mass_demand',{'accepted_mass':.72,'material_retention':.8,'acceptance_yield_mass':.9},'required_material_mass',1),
 ('acceptance_count_balance',{'processed_count':10,'accepted_count':9},'acceptance_yield_count',.9),
]
@pytest.mark.parametrize('name,values,output,expected',CASES)
def test_reference_equations(name,values,output,expected):
    model=REGISTRY[name]
    params={k:obs(v,model.inputs[k].unit) for k,v in values.items()}
    result,_=solve(model,params)
    assert result[output]['value']==pytest.approx(expected)

def test_every_model_has_reference_case():assert set(REGISTRY)=={r[0] for r in CASES}

def test_units_and_temperature_difference():
    r,_=solve(REGISTRY['rectangular_volume'],{'length':obs(1000,'mm'),'width':obs(100,'cm'),'thickness':obs(1,'m')})
    assert r['volume']['value']==1
    r,_=solve(REGISTRY['temperature_rise'],{'initial_temperature':obs(20,'degC'),'final_temperature':obs(212,'degF')})
    assert r['temperature_difference']['value']==pytest.approx(80)
    with pytest.raises(ValueError):resolve_value(obs(20,'degC'),REGISTRY['sensible_heat'].inputs['temperature_difference'])
    with pytest.raises(ValueError):resolve_value(obs(2,'kg'),REGISTRY['mass_from_count'].inputs['count'])
    with pytest.raises(ValueError):resolve_value(obs(2,'kVA'),REGISTRY['operating_power_energy'].inputs['operating_input_power'])

@pytest.mark.parametrize('bad',[0,-1,1.1,float('nan'),float('inf'),True])
def test_invalid_efficiency(bad):
    with pytest.raises(ValueError):resolve_value(obs(bad,'1'),REGISTRY['heat_input_energy'].inputs['efficiency'])

def test_intervals_and_upstream_mass():
    r,_=solve(REGISTRY['mass_upstream'],{'output_mass':obs(8,'kg'),'yield_fraction':{'range':[.8,1],'unit':'1'}})
    assert r['input_mass']['range']==[8,10]
    with pytest.raises(ValueError):resolve_value({'range':[1,.8],'unit':'1'},REGISTRY['mass_upstream'].inputs['yield_fraction'])

def test_chain_with_scenario_and_lineage(tmp_path):
    op=operation({'output_mass':obs(8,'kg'),'specific_energy':obs(2,'kWh/kg')},
        [req('mass_upstream','up'),req('specific_energy','energy',{'mass':'@up.input_mass'})])
    op['scenarios']=[{'id':'yield-scenario','assumptions':{'yield_fraction':{'range':[.8,1],'unit':'1',
        'rationale':'Sensitivity to scrap','basis':'Explicit user scenario, not an industry default','applicability_conditions':['Single product with discarded scrap']}}}]
    r=run(tmp_path,op)
    assert outcome(r,1)['outputs']['input_energy']['range']==[16,20]
    assert outcome(r,1)['status']=='conditional_estimate'
    assert outcome(r,1)['lineage']==['up.input_mass']
    assert r['scenarios'][0]['energy_total'] is None

def test_no_assumption_overwrites_provided(tmp_path):
    op=operation({'output_mass':obs(8,'kg'),'yield_fraction':obs(.8,'1')},[req('mass_upstream')])
    op['scenarios']=[{'id':'other','assumptions':{'yield_fraction':obs(1,'1')}}]
    assert outcome(run(tmp_path,op))['outputs']['input_mass']['value']==10

def test_missing_basis_and_unknown_model_return_partial(tmp_path):
    op=operation({'output_mass':obs(8,'kg')},[req('mass_upstream'),req('invented_model')])
    op['scenarios']=[{'id':'bad','assumptions':{'yield_fraction':obs(.9,'1')}}]
    r=run(tmp_path,op)
    assert r['status']=='partial'
    assert 'basis' in str(outcome(r)['missing'])
    assert not outcome(r,1)['outputs']

def test_false_conditions_and_closure_failure(tmp_path):
    op=operation({'input_mass':obs(10,'kg'),'output_mass':obs(8,'kg'),'loss_mass':obs(1,'kg'),'accumulation_mass':obs(0,'kg')},[req('mass_closure')])
    assert outcome(run(tmp_path,op))['status']=='validation_failed'
    op['conditions']['same_control_volume_and_period']=False
    assert outcome(run(tmp_path,op))['status']=='partial'

def machine(model='ABC-10',configuration=None,text=None):
    return {'manufacturer':'Example Works','model':model,'configuration':configuration,'technical_sources':[
        {'text':text or f'{model} rated electrical input: 4 kW.','configuration':configuration,'source':{'url':'https://example.com/fixture','sha256':'fixture'}}]}

def test_existing_spec_extractor_and_config_isolation(tmp_path):
    e=MachineEvidence(tmp_path)
    m=machine();params,gaps,_=e.parameters(m)
    assert params['rated_input_power']['value']==4
    assert params['rated_input_power']['machine']==identity(m)
    assert gaps
    mismatch=machine(configuration='high-speed');mismatch['technical_sources'][0]['configuration']='base'
    assert not e.parameters(mismatch)[0]
    wrong=machine(text='XYZ-99 rated electrical input: 9 kW.')
    assert not e.parameters(wrong)[0]

def test_hash_verified_structured_table_cache_no_model_or_network(tmp_path):
    import json,hashlib
    from app.services.government_table_mapping import html_structure
    text=b'Example Works machine specifications ABC-10 XYZ-20'
    layout=json.dumps(html_structure('<h2>Machine specifications</h2><table><tr><th>Model</th><th>Electrical input power (kW)</th></tr><tr><td>ABC-10</td><td>4</td></tr><tr><td>XYZ-20</td><td>9</td></tr></table>')).encode()
    (tmp_path/'table.txt').write_bytes(text);(tmp_path/'layout.json').write_bytes(layout)
    m=machine();m.pop('technical_sources');m['_source_evidence_directory']=str(tmp_path)
    m['evidence']=[dict(url='https://example.com/table',retrieval=dict(text_file='table.txt',text_sha256=hashlib.sha256(text).hexdigest(),layout_file='layout.json',layout_sha256=hashlib.sha256(layout).hexdigest()))]
    params,gaps,_=MachineEvidence(tmp_path,allow_network=False).parameters(m)
    assert params['rated_input_power']['value']==4,(params,gaps)
    (tmp_path/'layout.json').write_bytes(layout+b'changed')
    params,gaps,_=MachineEvidence(tmp_path,allow_network=False).parameters(m)
    assert not params and 'hash mismatch' in str(gaps)

def test_conflicting_sources_withheld(tmp_path):
    m=machine();m['technical_sources']+=machine(text='ABC-10 rated electrical input: 9 kW.')['technical_sources']
    params,gaps,_=MachineEvidence(tmp_path).parameters(m)
    assert 'rated_input_power' not in params and 'conflicting' in str(gaps)

def test_power_attribution_not_mechanical_power(tmp_path):
    m=machine(text='ABC-10 mechanical output: 4 kW.')
    assert 'rated_input_power' not in MachineEvidence(tmp_path).parameters(m)[0]

def test_reselection_rebinds_exact_model_and_records_reason(tmp_path):
    old=machine('OLD-10',text='OLD-10 mechanical output: 2 kW.')
    new=machine('NEW-20')
    class Search:
        calls=0
        def family(self,op,family):
            self.calls+=1
            if self.calls==1:assert 'rated_input_power' in family['required_capability']
            return {'candidates':[new],'attempts':[{'query':'fixture search'}]}
    search=Search()
    op=operation({'duration':obs(1,'hour'),'load_factor':obs(.5,'1')},[req('rated_power_scenario')],old)
    r=run(tmp_path,op,discovery=search)
    assert search.calls==2  # Continue toward five, even after finding sufficient data.
    assert r['machine_selection']['candidate_shortfall']==3
    assert r['machine_selection']['replacement']
    assert r['machine_selection']['selected']['model']=='NEW-20'
    assert outcome(r)['outputs']['input_energy']['value']==2
    assert outcome(r)['parameters']['rated_input_power']['machine']['model']=='NEW-20'
    assert outcome(r)['status']=='conditional_estimate'

def test_old_configuration_parameter_does_not_follow_replacement(tmp_path):
    old=machine('OLD-10');old['applicability']='unsuitable'
    new=machine('NEW-20')
    op=operation({'duration':obs(1,'hour'),'load_factor':obs(1,'1'),
        'rated_input_power':obs(100,'kW',machine=identity(old))},[req('rated_power_scenario')],old)
    op['candidate_machines']=[new]
    r=run(tmp_path,op)
    assert outcome(r)['outputs']['input_energy']['value']==4
    assert r['machine_selection']['trials'][0]['status']=='rejected_incompatible'

def test_compatibility_rejects_undersized_machine():
    op={'requirements':{'dimensions':{'width':obs(200,'mm')},'material':'Steel'}}
    c=compatibility(op,machine(),{'max_width':obs(100,'mm',evidence={'quote':'Maximum width 100 mm'})})
    assert next(v for v in c if v['requirement']=='width')['status']=='contradicted'
    assert any(x['requirement']=='material' and x['status']=='unresolved' for x in c)

def test_bounded_reselection_and_no_search_for_material_gaps(tmp_path):
    class Search:
        calls=0
        def family(self,*args):self.calls+=1;return {'candidates':[]}
    search=Search();op=operation({'duration':obs(1,'h')},[req('rated_power_scenario')])
    assert run(tmp_path,op,discovery=search)['status']=='partial';assert search.calls==1  # Identical bounded search is cached.
    search.calls=0
    run(tmp_path,operation({'output_mass':obs(8,'kg')},[req('mass_upstream')]),discovery=search)
    assert search.calls==0

def test_adapter_preserves_unknowns_and_no_retained_mass_relabel():
    op=operation();op['requirements']={'retained_mass':obs(10,'kg'),'quantity':None}
    original=deepcopy(op);r=adapt({'operations':[op]})[0]
    assert r['parameters']['retained_mass']['value']==10 and 'mass' not in r['parameters']
    assert op==original
    with pytest.raises(ValueError):adapt({'operations':[op,op]})
    with pytest.raises(ValueError):adapt({'operations':[op]},{'operations':[{'operation_id':'o1','route_id':'r1','part_id':'wrong'}]})

def test_product_state_namespaces_and_cache_hash(tmp_path):
    import hashlib
    op=operation();op['product_state']={'current':{'parameters':{'mass':obs(10,'kg')}},'upstream':{'parameters':{'mass':obs(12,'kg')}}}
    row=adapt({'operations':[op]})[0]
    assert row['parameters']['current.mass']['value']==10
    assert row['parameters']['upstream.mass']['value']==12
    text=b'ABC-10 rated electrical input: 4 kW.'
    (tmp_path/'source.txt').write_bytes(text)
    m=machine();m.pop('technical_sources');m['_source_evidence_directory']=str(tmp_path)
    m['evidence']=[{'url':'https://example.com/fixture','retrieval':{'text_file':'source.txt','text_sha256':hashlib.sha256(text).hexdigest()}}]
    assert MachineEvidence(tmp_path).parameters(m)[0]['rated_input_power']['value']==4
    (tmp_path/'source.txt').write_bytes(text+b'changed')
    assert not MachineEvidence(tmp_path).parameters(m)[0]

def test_ai_context_and_math_separation(tmp_path):
    class Planner:
        def structured(self,payload,schema,instructions):
            assert payload['context']['equipment_families'][0]['rationale']=='Fixture context'
            return {'requests':[{'id':'up','model':'mass_upstream','bindings':{},'rationale':'Upstream material scenario',
                'condition_assumptions':{'yield_includes_all_mass_exits':'Assume only product exits in this ideal scenario'}}],
                'assumptions':[{'basis_id':'lossless_yield','rationale':'Ideal zero-scrap scenario','applicability_conditions':['Only product mass exits']}],
                'unresolved':[]}
    r=run(tmp_path,operation({'output_mass':obs(8,'kg')}),model=Planner())
    assert outcome(r)['outputs']['input_mass']['value']==8
    assert outcome(r)['status']=='conditional_estimate'

def test_ai_failure_and_invented_model_remain_partial(tmp_path):
    class Broken:
        def structured(self,*a):raise RuntimeError('offline')
    assert run(tmp_path,operation(),model=Broken())['status']=='partial'
    assert not outcome(run(tmp_path,operation(requests=[req('__import__("os")')])) )['outputs']

def test_forward_reference_does_not_invent_results(tmp_path):
    op=operation({'efficiency':obs(.5,'1')},[req('heat_input_energy',bindings={'useful_heat':'@future.useful_heat'})])
    assert outcome(run(tmp_path,op))['status']=='partial'

def test_alias_cannot_bypass_machine_attribution(tmp_path):
    op=operation({'anonymous_power':obs(8,'kW'),'duration':obs(1,'hour')},
        [req('operating_power_energy',bindings={'operating_input_power':'anonymous_power'})])
    result=run(tmp_path,op)
    assert result['status']=='partial'
    assert 'not bound to the selected' in str(result['unresolved'])

def test_nominal_dimensions_not_promoted_to_machine_limits(tmp_path):
    m=machine(text='ABC-10 workpiece width: 100 mm.')
    assert 'max_width' not in MachineEvidence(tmp_path).parameters(m)[0]


PLATE={'material':'Aluminum alloy','material_specification':'6061-T6 (provided: Test BOM!I2)'}


def heat_op(**extra):
    op=operation({'mass':obs(2,'kg'),'temperature_difference':obs(10,'K'),**extra},[req('sensible_heat')])
    op['requirements']=dict(PLATE)
    return op


def test_operation_states_its_problem_before_formulas(tmp_path):
    statement=run(tmp_path,heat_op())['problem_statement']
    assert set(statement)>={'transformation','mechanism','workload_relationship','known_facts','assumed','constraints','boundary','unknowns'}
    assert statement['known_facts']['mass']['origin']=='provided' and isinstance(statement['unknowns'],list)


def test_energy_from_an_assumed_reference_duration_names_the_missing_relationship():
    from engineering_calculation_engine import energy_trace
    rec=lambda i,m,**p:{'id':i,'model':m,'equation':m,'parameters':p}
    by_id={'time':rec('time','reference_mass_time',mass={'origin':'provided'},reference_duration={'origin':'assumption'}),
           'energy':rec('energy','operating_power_energy',duration={'value':1,'unit':'s','origin':'calculated','calculation':'time'},
                        operating_input_power={'origin':'assumption'})}
    trace=energy_trace(by_id['energy'],by_id,'Deburr')
    assert trace['status']=='missing_relationship' and 'no workload-to-time relationship' in trace['missing_relationship']


def test_material_properties_are_not_transferred_between_grades():
    from app.services.material_properties import resolve
    assert resolve('specific_heat',PLATE)['value']['value']==896
    assert resolve('density',{'material':'Aluminium alloy'})['status']=='not_available'
    assert resolve('density',{'material':'Aluminium alloy','material_specification':'7075-T6'})['status']=='not_available'


def test_engine_uses_the_sourced_grade_property_unless_one_is_supplied(tmp_path):
    heat=outcome(run(tmp_path,heat_op()))
    assert heat['parameters']['specific_heat']['origin']=='sourced' and heat['outputs']['useful_heat']['value']==pytest.approx(2*896*10)
    assert outcome(run(tmp_path/'s',heat_op(specific_heat=obs(900,'J/kg/K'))))['parameters']['specific_heat']['value']==900


def work_energy_op(**parameters):
    from test_provisional_engineering_models import operation as hydraulic
    op=hydraulic()
    op['calculation_requests']=[{'id':'energy','model':'work_input_energy','bindings':{}}]
    op['parameters']={'efficiency':{'value':.8,'unit':'1'},**parameters}
    op['conditions']={'efficiency_matches_energy_boundary':True,'constant_force_parallel_to_motion':True}
    op['intended_transformation']='Move the carriage over its travel'
    op['requirements']=dict(op['requirements'],retained_mass={'value':1,'unit':'kg'})
    return op


def run_with(tmp_path,op,generator=None):
    return CalculationEngine(tmp_path,evidence=MachineEvidence(tmp_path/'s',allow_network=False),max_reselections=0,
        generation_model=generator,max_generation_attempts=1 if generator else 0,
        provisional_store=tmp_path/'provisional').run({'operations':[op]})['operations'][0]


def test_registered_submodel_closes_a_missing_relationship_first(tmp_path):
    result=run_with(tmp_path,work_energy_op(force=obs(500,'N'),travel_length=obs(2,'m')))
    gap=result['plan_relationships']['gaps'][0]
    assert gap['input']=='useful_work' and gap['resolution']=={'kind':'registered_submodel','model':'force_work','request':'sub_useful_work'}
    energy=next(r for r in result['scenarios'][0]['results'] if r['id']=='energy')
    assert energy['outputs']['input_energy']['value']==pytest.approx(500*2/.8/3.6e6)
    assert energy['trace']['status']=='traceable'


def test_provisional_submodel_only_for_a_workload_quantity(tmp_path):
    from test_provisional_engineering_models import Qwen
    generator=Qwen()
    result=run_with(tmp_path,work_energy_op(pressure_difference=obs(100,'kPa'),displaced_volume=obs(10,'liter')),generator)
    assert len(generator.calls)==1 and set(generator.calls[0]['desired_outputs'])=={'useful_work'}
    energy=next(r for r in result['scenarios'][0]['results'] if r['id']=='energy')
    assert energy['status']=='conditional_estimate' and energy['provisional_inputs']==['useful_work']
    assert energy['trace']['status']=='provisional_relationship'


def test_requests_are_classified_and_coupled_inputs_share_corners():
    from engineering_calculation_engine import sufficiency
    assert sufficiency({'missing':['No registered validated model for requested calculation']})=='missing_model'
    assert sufficiency({'missing':['Missing parameter: force (binding force)']})=='underdetermined'
    assert sufficiency({'missing':[],'parameters':{'force':{'range':[1,2],'unit':'N'}}})=='interval_bounded'
    model=REGISTRY['mass_throughput_time']
    independent={'mass':{'range':[1,2],'unit':'kg'},'mass_rate':{'range':[1,2],'unit':'kg/s'}}
    assert solve(model,independent)[0]['duration']['range']==[0.5,2]
    result,validation=solve(model,{k:dict(v,coupling='batch-configuration') for k,v in independent.items()})
    assert result['duration']['value']==1 and validation['coupled_inputs']==[['mass','mass_rate']]


def test_scenarios_give_an_envelope_and_rank_what_to_measure_first(tmp_path):
    op=work_energy_op(force=obs(500,'N'),travel_length=obs(2,'m'))
    op['parameters'].pop('efficiency')
    case=lambda name,value:{'id':name,'assumptions':{'efficiency':{'value':value,'unit':'1','rationale':'Test','basis':'Synthetic','applicability_conditions':['Test']}}}
    op['scenarios']=[case('efficient',.9),case('inefficient',.6)]
    result=run_with(tmp_path,op)
    envelope=result['uncertainty']['envelope']
    assert envelope['low']==pytest.approx(1000/.9/3.6e6) and envelope['high']==pytest.approx(1000/.6/3.6e6)
    sens=result['scenarios'][0]['sensitivity']
    assert sens['inputs'][0]['parameter']=='efficiency' and sens['reduce_uncertainty_first']['parameter']=='efficiency'


def test_wrong_but_dimensionally_consistent_models_fail_physics_checks():
    from physics_validation import check_model, check_references, validation_report
    report=validation_report()
    assert not [k for k,v in report.items() if v['status']=='failed']
    assert sum(v['status']=='independently_checked' for v in report.values())>=29
    wrong={'operating_power_energy':lambda x:{'input_energy':x['operating_input_power']*x['duration']/1800},
           'sensible_heat':lambda x:{'useful_heat':x['mass']*x['specific_heat']*(x['temperature_difference']+1)},
           'work_input_energy':lambda x:{'input_energy':x['useful_work']*x['efficiency']/3.6e6},
           'cylinder_volume':lambda x:{'volume':math.pi*x['diameter']*x['length']/4},
           'path_process_time':lambda x:{'duration':x['path_length']/x['feed_speed']}}
    for model_id,calculate in wrong.items():
        assert check_model(model_id,calculate)['status']=='failed' or any(not r['passed'] for r in check_references(model_id,calculate)),model_id
