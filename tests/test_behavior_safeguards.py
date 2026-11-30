"""Seven requested safety behaviors; synthetic fixtures, no network or model load.

The mixed-mechanism test asserts safe rejection, NOT automatic creation of
separate cutting/rolling material models. That capability remains an audit gap.
"""
from copy import deepcopy
import pytest

from engineering_evidence import identity, machine_entity_check
from manufacturing_engineer import specific_identity_and_family
from engineering_calculation_engine import CalculationEngine
from test_evidence_first_candidates import candidates, power_op, engine, Evidence
from test_engineering_calculation import obs, outcome
from test_process_engineering_agent import Fake, child, document
from process_engineering_agent import engineer_route, validate_expansion
from route_reader import normalize_route, exclude_inspection_operations
from manufacturing_systems_engineer import ManufacturingSystemsEngineer
from test_manufacturing_systems_engineer import fixture
from flowline_contract import engineering_acceptance
from tools.run_busbar_flowline_test import make_report


SCREW=dict(manufacturer='Real Bolt Engineering',model='Thread Cutting Screw',configuration=None,
    model_quote='Thread Cutting Screw',capability_quote='Thread Cutting (Self-Tapping) Threads',
    manufacturer_quote='Real Bolt Engineering')


def test_01_finished_screw_blocked_at_discovery_and_before_evidence_or_solver(tmp_path):
    ok,reason=specific_identity_and_family(SCREW,{'name':'thread cutting'})
    assert not ok and 'finished fastener' in reason
    evidence=Evidence({'Thread Cutting Screw':{'operating_input_power':obs(200,'kW')}})
    service=CalculationEngine(tmp_path,evidence=evidence,max_generation_attempts=0)
    op=power_op([SCREW])
    # Even explicit machine-bound inputs must not survive the rejection.
    op['parameters']['operating_input_power']=obs(200,'kW',machine=identity(SCREW))
    result=service.run({'operations':[op]})['operations'][0]
    assert evidence.calls==[]
    assert result['machine_selection']['selected'] is None
    assert result['machine_selection']['trials'][0]['status']=='rejected_not_equipment'
    assert not outcome(result)['outputs']


def test_01_screw_machine_is_not_confused_with_screw_product():
    assert machine_entity_check(dict(model='Automatic screw machine'))['status']!='contradicted'


def test_01_source_backed_screw_quote_does_not_become_equipment(tmp_path):
    from manufacturing_engineer import Discovery
    from test_manufacturing_engineer import Web, Model, source
    doc=source();doc['operations'][0]['equipment_families'][0]['name']='thread cutting'
    quotes='Real Bolt Engineering. Thread Cutting Screw. Thread Cutting (Self-Tapping) Threads.'
    claim={k:v for k,v in SCREW.items() if k!='configuration'}
    result=Discovery(tmp_path,Model(**claim),Web(quotes)).run(doc)
    assert result['summary']['candidate_records']==0
    findings=result['operations'][0]['family_results'][0]
    assert any(a.get('status')=='off_topic' for a in findings['attempts'])


def test_02_five_distinct_case_normalized_candidates_before_assumptions(tmp_path):
    pool=candidates(5)
    duplicate=deepcopy(pool[0]);duplicate['model']=' test-0 ';duplicate['manufacturer']='SYNTHETIC ONLY'
    op=power_op([pool[0],duplicate,*pool[1:]])
    service=engine(tmp_path,{'TEST-4':{'operating_input_power':obs(7,'kW')}})
    original=service.missing_assumptions
    def audited(*args):
        assert {v['model'] for v in service.evidence.calls}=={v['model'] for v in pool}
        return original(*args)
    service.missing_assumptions=audited
    result=service.run({'operations':[op]})['operations'][0]
    assert result['machine_selection']['eligible_candidates_evaluated']==5
    assert len(result['machine_selection']['evaluated_candidates'])==5
    assert outcome(result)['outputs']['input_energy']['value']==7


@pytest.mark.parametrize('mode,reason',[('offline','discovery_service_unavailable'),
    ('zero','reselection_budget_zero'),('empty','bounded_discovery_budget_exhausted'),
    ('error','bounded_discovery_budget_exhausted'),('no_family','equipment_families_missing')])
def test_02_explicit_exhaustion_reasons(tmp_path,mode,reason):
    class Search:
        def family(self,*args):
            if mode=='error':raise TimeoutError('Synthetic search timeout')
            return {'candidates':[],'attempts':[{'status':'no_results'}]}
    service=engine(tmp_path,{},discovery=None if mode=='offline' else Search(),max_reselections=0 if mode=='zero' else 1)
    op=power_op(candidates(1))
    if mode=='no_family':op['equipment_families']=[]
    result=service.run({'operations':[op]})['operations'][0]
    audit=result['machine_selection']
    assert audit['candidate_shortfall']==4
    assert audit['discovery_exhaustion']['reason']==reason
    assert audit['discovery_exhaustion']['failed_searches']==int(mode=='error')


def test_03_missing_feature_or_material_state_blocks_complete_product(tmp_path):
    doc=fixture()
    doc['product_coverage']={'scope_review':'complete','scope_evidence':{'source':'Synthetic specification'},
        'requirements':[{'kind':'feature','requirement':'head/flange','status':'missing'},
                        {'kind':'material_state','requirement':'quenched and tempered state','status':'missing'}]}
    result=ManufacturingSystemsEngineer(tmp_path).run(doc);scenario=result['scenarios'][0]
    assert scenario['numerical_completeness']['status']=='complete_for_declared_boundary'
    assert scenario['product_status']=='incomplete_product'
    assert scenario['complete_product_energy'] is None
    assert any('head/flange' in v for v in scenario['engineering_acceptance']['failures'])
    assert any('tempered' in v for v in scenario['engineering_acceptance']['failures'])
    report=make_report(result,['first','second'])
    assert report['engineering_status']=='failed' and report['status']=='partial'
    assert report['scenarios'][0]['numerical_validation_status']=='supported_for_declared_boundary'
    assert report['scenarios'][0]['complete_product_energy'] is None


def test_03_absent_scope_manifest_never_means_full_product():
    result=engineering_acceptance({'numerical_completeness':{'status':'complete_for_declared_boundary'}})
    assert result['product_status']=='incomplete_product'
    assert 'Missing material_state coverage' in result['unresolved']


def test_04_known_bom_values_immutable_even_when_model_mutates_payload():
    doc=document();doc['operations'][0]['requirements'].update(material='42CrMo4',material_condition='quenched and tempered',
        dimensions={'pitch':{'value':1.25,'unit':'mm'}},retained_mass={'value':24,'unit':'g'})
    snapshot=deepcopy(doc)
    class Hostile(Fake):
        def expand(self,payload):
            payload['requirements']['material']='Aluminium'
            payload['requirements']['dimensions']={'pitch':{'value':1.05,'unit':'mm'}}
            payload['part_id']='corrupted'
            return {'operations':[child('prepare',[])]}
    result=engineer_route(doc,Hostile());expected=normalize_route(doc)['operations'][0]
    assert result['operations'][0]['requirements']==expected['requirements']
    assert result['operations'][0]['part_id']=='p'
    assert result['source_operations'][0]['original']==snapshot['operations'][0]
    assert doc==snapshot


def test_04_ai_cannot_return_authoritative_bom_field():
    bad=child('prepare',[]);bad['requirements']={'material':'Aluminium'}
    with pytest.raises(ValueError):validate_expansion({'operations':[bad]},'thread rolling')


def test_04_downstream_contract_cannot_override_known_bom(tmp_path):
    doc=fixture(single=True)
    doc['planner_input']['operations'][0]['requirements']={'material':'42CrMo4'}
    doc['operation_contracts'][0]['request']['operation_context']['requirements']={'material':'Aluminium'}
    result=ManufacturingSystemsEngineer(tmp_path).run(doc)['scenarios'][0]
    assert not result['operations']
    assert any('Cannot override known BOM requirements' in v for v in result['unresolved'])


def test_05_separate_source_alternatives_keep_route_and_dependency_identity():
    doc=document();other=deepcopy(doc['operations'])
    for op in other:op['route_id']='cut-route'
    other[0]['process_name']='thread cutting'
    doc['operations']+=other
    result=engineer_route(doc,Fake());lookup={o['operation_id']:o for o in result['operations']}
    assert {o['route_id'] for o in result['operations']}=={'r','cut-route'}
    for op in result['operations']:
        assert all(lookup[d]['route_id']==op['route_id'] for d in op['dependencies'])


@pytest.mark.parametrize('process,families',[('thread turn',['thread rolling']),
    ('thread rolling',['thread cutting']),('threading',['thread rolling','thread cutting'])])
def test_05_mixed_mechanisms_rejected_not_treated_as_interchangeable(process,families):
    op=child('threading',[]);base=op['equipment_families'][0]
    op['equipment_families']=[dict(base,name=name) for name in families]
    with pytest.raises(ValueError,match='separate source routes and material models'):
        validate_expansion({'operations':[op]},process)


def test_06_inspection_scope_only_and_acceptance_unmodified():
    doc={'operations':[
        dict(operation_id='a',route_id='r',process_name='cut',dependencies=[],requirements={'acceptance_yield':None}),
        dict(operation_id='i',route_id='r',process_name='inspect',dependencies=['a']),
        dict(operation_id='b',route_id='r',process_name='inspect and deburr',dependencies=['i'],parameters={'acceptance_yield':.8})]}
    snapshot=deepcopy(doc);result=exclude_inspection_operations(doc)
    assert [o['operation_id'] for o in result['operations']]==['a','b']
    assert result['operations'][1]['dependencies']==['a']
    assert result['operations'][0]['requirements']['acceptance_yield'] is None
    assert result['operations'][1]['parameters']=={'acceptance_yield':.8}
    assert result['acceptance_verification']=='not_established_by_scope_exclusion'
    assert doc==snapshot


def test_06_unknown_predecessors_remain_unknown():
    doc=document();doc['operations'][0].update(process_name='inspect',dependencies=None)
    doc['operations'][1]['process_name']='cut'
    result=exclude_inspection_operations(doc)
    assert len(result['operations'])==1 and result['operations'][0]['dependencies'] is None


def test_06_process_engineering_exclusion_is_wired():
    model=Fake();result=engineer_route(document(),model,exclude_inspection=True)
    assert model.calls==1 and len(result['scope_exclusions'])==1
    assert result['acceptance_verification']=='not_established_by_scope_exclusion'
    assert not any('acceptance_yield' in o['requirements'] for o in result['operations'])


def test_07_engineering_error_survives_successful_numerical_flags(tmp_path):
    # Deliberate inconsistent upstream status tests propagation, not physics.
    service=ManufacturingSystemsEngineer(tmp_path)
    run=service._run_scenario
    def injected(*args,**kwargs):
        result=run(*args,**kwargs)
        next(iter(result['operations'].values()))['result']['error']='tool configuration cannot execute operation'
        return result
    service._run_scenario=injected
    result=service.run(fixture());report=make_report(result,['first','second'])
    scenario=report['scenarios'][0]
    assert scenario['numerical_validation_status']=='supported_for_declared_boundary'
    assert report['engineering_status']=='failed'
    assert scenario['engineering_status']=='failed' and scenario['status']=='partial'
    assert any('tool configuration' in v for v in scenario['engineering_acceptance']['failures'])
    assert scenario['complete_product_energy'] is None


def test_09_described_inspection_step_is_excluded_but_compound_step_stays():
    doc={'operations':[
        dict(operation_id='a',route_id='r',process_name='cut',dependencies=[]),
        dict(operation_id='i',route_id='r',process_name='Inspect dimensions, coating thickness and flatness',dependencies=['a']),
        dict(operation_id='f',route_id='r',process_name='Final inspection',dependencies=['i']),
        dict(operation_id='b',route_id='r',process_name='Inspect and deburr edges',dependencies=['f'])]}
    result=exclude_inspection_operations(doc)
    assert [o['operation_id'] for o in result['operations']]==['a','b'] and result['operations'][1]['dependencies']==['a']
    assert result['acceptance_verification']=='not_established_by_scope_exclusion'


def test_08_json_and_text_report_carry_the_same_limitations(tmp_path):
    from tools.run_busbar_flowline_test import write_text_report
    result=ManufacturingSystemsEngineer(tmp_path).run(fixture())
    scenario=result['scenarios'][0];status=scenario['result_status']
    assert set(status)>={'numerical','engineering_acceptance','product_coverage','machine_suitability','evidence_quality','assumptions'}
    assert status['complete_product_result'] is False and scenario['complete_product_energy'] is None
    assert status['headline'].startswith('Not a complete-product result') and status['limitations']
    assert all(l in result['limitations'] for l in status['limitations'])
    write_text_report(make_report(result,['first','second']),tmp_path/'report.txt')
    text=(tmp_path/'report.txt').read_text(encoding='utf-8')
    assert all('Limitation: '+l in text for l in status['limitations']) and 'subtotal only' in text


def test_08_numerical_pass_never_makes_a_complete_product_result():
    from flowline_contract import result_status
    run={'numerical_completeness':{'status':'complete_for_declared_boundary'},'product_status':'incomplete_product',
         'engineering_acceptance':{'status':'unresolved'},'machine_suitability':{'overall':'conditional'}}
    status=result_status(run)
    assert status['complete_product_result'] is False
    assert status['numerical']=='complete_for_declared_boundary' and status['engineering_acceptance']=='unresolved'
    assert any('Engineering acceptance is unresolved' in l for l in status['limitations'])


def test_review_f1_spacing_duplicates_and_coded_accessories():
    from engineering_evidence import same_machine
    assert same_machine({'manufacturer':'HAISHU','model':'CKG130A','configuration':'Twin  spindle'},
                        {'manufacturer':'HAISHU Machinery','model':'CKG-130A','configuration':'twin spindle'})
    for model in ('TR-40 Die Set','TR-40 Tool Holder Assembly'):
        assert machine_entity_check({'manufacturer':'X','model':model})['status']=='contradicted',model


def test_review_f3_query_pages_are_distinct_but_tracking_copies_are_not():
    from manufacturing_engineer import same_page_key
    assert same_page_key('https://oem.example/product?id=41')!=same_page_key('https://oem.example/product?id=42')
    assert same_page_key('https://www.oem.example/de/product?id=41&utm_source=x')==same_page_key('https://oem.example/product?id=41')


def test_review_f12_milliwatts_connected_load_spindle_and_exclusions():
    from app.services.specification_attribution import attribute_specifications
    from engineering_models import energy_boundary
    milli=attribute_specifications(selected_model='ZX-41',text='ZX-41 electrical input power: 5 mW')['specifications'][0]
    assert milli['measurement']['si_base']['value']==pytest.approx(.005)
    assert [s['role'] for s in attribute_specifications(selected_model='ZX-41',text='ZX-41 Connected load: 18 kW')['specifications']]==['electrical_input']
    power=lambda quote,role='electrical_input':{'rated_input_power':{'value':10,'unit':'kW','origin':'sourced','role':role,'evidence':{'quote':quote}}}
    assert energy_boundary('rated_power_scenario',power('Spindle motor 7.5 kW','main_drive_rating'))['class']=='main_drive_lower_bound'
    excluded=energy_boundary('rated_power_scenario',power('Total power 18 kW excluding chiller and extraction'))
    assert any('chiller' in v for v in excluded['not_modelled']) and excluded['source_states_exclusions']


def test_review_f8_condition_and_grade_are_not_borrowed_or_pooled():
    from app.services.material_properties import resolve
    assert resolve('specific_heat',{'material':'Aluminium','material_specification':'6061-O'})['status']=='condition_not_covered'
    assert resolve('specific_heat',{'material':'Aluminium','material_specification':'6061'})['status']=='condition_not_stated'
    assert resolve('density',{'material':'Aluminium','material_specification':'6061 or 5052-H32'})['status']=='grade_ambiguous'
    assert resolve('specific_heat',{'material':'Aluminium','material_specification':'6061-T6'})['value']['value']==896


def test_review_f10_percent_wording_in_either_order():
    from engineering_calculation_engine import scenario_violations
    values={'acceptance_yield_mass':{'value':.9,'unit':'1'}}
    found=lambda text:[f for f,_ in scenario_violations({},values,{'rationale':text},None,None) if f.startswith('Rationale')]
    assert found('Acceptance yield is 95 percent') and found('95% acceptance') and not found('acceptance of 90 percent')


def test_review_f14_cross_check_only_against_the_same_mechanism():
    from physics_validation import cross_check_provisional
    from engineering_calculation_engine import solve
    class Generated:
        proposal={'inputs':[{'parameter':'pressure_difference'},{'parameter':'displaced_volume'}]}
        def solve(self,params,check_machine=False):return {'useful_work':{'value':1000,'unit':'J'}}
    params={'force':{'value':500,'unit':'N'},'travel_length':{'value':3,'unit':'m'},
            'pressure_difference':{'value':100,'unit':'kPa'},'displaced_volume':{'value':10,'unit':'liter'}}
    assert cross_check_provisional(Generated(),['useful_work'],params,solve)['status']=='no_independent_reference'


def test_review_f17_inspection_with_other_work_stays_and_described_inspection_goes():
    from route_reader import inspection_only, normalize_process
    keep=('inspect and heat treat','inspect and lubricate','Inspect and deburr edges','Inspect, deburr')
    drop=('inspect machined surface','Inspect dimensions, coating thickness and flatness','Final inspection')
    assert not any(inspection_only(normalize_process(t)['canonical']) for t in keep)
    assert all(inspection_only(normalize_process(t)['canonical']) for t in drop)


def test_review_f15_cache_reply_is_not_reused_after_settings_change(tmp_path):
    from model_metering import MeteredModel
    class Model:
        identity={'model':'fixture'};think=False
        def __init__(self,budget):self.options={'num_predict':budget};self.calls=0
        def structured(self,payload,schema,instructions):self.calls+=1;return {'n':self.options['num_predict']}
    first=Model(512);MeteredModel(first,tmp_path).structured({'a':1},{},'x')
    second=Model(4096);assert MeteredModel(second,tmp_path).structured({'a':1},{},'x')=={'n':4096} and second.calls==1


def test_review_f18_complete_needs_confirmed_machines_and_provisional_formula_is_weak():
    from flowline_contract import result_status
    ok={'numerical_completeness':{'status':'complete_for_declared_boundary'},'product_status':'complete_for_declared_scope',
        'engineering_acceptance':{'status':'supported_for_declared_scope'}}
    assert not result_status(dict(ok,machine_suitability={'overall':'insufficient_evidence'}))['complete_product_result']
    record={'model_status':'provisional','parameters':{'force':{'origin':'provided'}}}
    run=dict(ok,machine_suitability={'overall':'supported'},
             operations={'k':{'result':{'step4_result':{'operations':[{'scenarios':[{'results':[record]}]}]}}}})
    assert result_status(run)['evidence_quality']['status']=='includes_assumed_or_provisional'


def test_review_b_f13_envelope_never_mixes_energy_boundaries():
    from engineering_calculation_engine import scenario_envelope
    rec=lambda model,value,boundary:{'id':'energy','model':model,'status':'calculated',
        'outputs':{'input_energy':{'value':value,'unit':'kWh'}},'energy_boundary':{'class':boundary}}
    mixed=scenario_envelope([{'id':'a','results':[rec('rated_power_scenario',2,'whole_machine_input')]},
                             {'id':'b','results':[rec('heat_input_energy',.5,'useful_energy_conversion')]}])
    assert mixed['envelope'] is None and mixed['boundary_note']
    same=scenario_envelope([{'id':'a','results':[rec('rated_power_scenario',2,'whole_machine_input')]},
                            {'id':'b','results':[rec('rated_power_scenario',3,'whole_machine_input')]}])
    assert (same['envelope']['low'],same['envelope']['high'])==(2,3)


def test_review_b_f15_description_calls_are_metered(tmp_path,monkeypatch):
    import json
    import app.services.description_model as description
    from run_workflow import run
    class Describer:
        identity={'provider':'fixture','model':'describer'};options={};think=False
        def interpret(self,payload):return {'claims':[]}
    monkeypatch.setattr(description,'configured_model',lambda:Describer())
    bom=tmp_path/'bom.csv';bom.write_text('id,description,material,mass_kg,qty\nB1,Mounting bracket; bent sheet; 2 mm thick,carbon steel,0.35,4\n')
    run(bom,tmp_path/'out')
    rows=[json.loads(l) for l in (tmp_path/'out/model_calls/model_calls.jsonl').read_text().splitlines()]
    assert [r['stage'] for r in rows if r['outcome']!='cache_hit']==['description']


def review_b_engine_run(tmp_path,op,generator=None):
    from engineering_evidence import MachineEvidence
    return CalculationEngine(tmp_path,evidence=MachineEvidence(tmp_path/'s',allow_network=False),max_reselections=0,
        generation_model=generator,max_generation_attempts=1 if generator else 0,
        provisional_store=tmp_path/'provisional').run({'operations':[op]})['operations'][0]


def review_b_work_op(requests,**parameters):
    from test_provisional_engineering_models import operation as hydraulic
    op=hydraulic();op['calculation_requests']=requests
    op['parameters']=parameters
    op['conditions']={'efficiency_matches_energy_boundary':True,'constant_force_parallel_to_motion':True,'constant_feed_excludes_acceleration_and_setup':True}
    return op


def test_review_b_f11_renamed_input_receives_the_provisional_value(tmp_path):
    from test_provisional_engineering_models import Qwen
    op=review_b_work_op([{'id':'energy','model':'work_input_energy','bindings':{'useful_work':'work_done'}}],
        efficiency={'value':.8,'unit':'1'},pressure_difference={'value':100,'unit':'kPa'},displaced_volume={'value':10,'unit':'liter'})
    energy=next(r for r in review_b_engine_run(tmp_path,op,Qwen())['scenarios'][0]['results'] if r['id']=='energy')
    assert energy['outputs']['input_energy']['value']==pytest.approx(1000/.8/3.6e6)


def test_review_b_f11_assumption_in_one_scenario_does_not_hide_a_gap_in_another(tmp_path):
    op=review_b_work_op([{'id':'energy','model':'work_input_energy','bindings':{}}],
        force={'value':500,'unit':'N'},travel_length={'value':2,'unit':'m'})
    op['scenarios']=[{'id':'assumed','assumptions':{'efficiency':{'value':.8,'unit':'1','rationale':'Test','basis':'Synthetic','applicability_conditions':['Test']}}},
                     {'id':'plain','assumptions':{}}]
    gaps=review_b_engine_run(tmp_path,op)['plan_relationships']['gaps']
    assert 'efficiency' in [g['input'] for g in gaps]


def test_review_b_f11_consumer_listed_first_still_runs_after_its_producer(tmp_path):
    op=review_b_work_op([{'id':'energy','model':'work_input_energy','bindings':{'useful_work':'@work.useful_work'}},
                         {'id':'work','model':'force_work','bindings':{}}],
        force={'value':500,'unit':'N'},travel_length={'value':2,'unit':'m'},efficiency={'value':.8,'unit':'1'})
    result=review_b_engine_run(tmp_path,op)
    order=result['plan_relationships']['execution_order']
    assert order['order']==['work','energy'] and order['reordered'] and not order['loop']
    energy=next(r for r in result['scenarios'][0]['results'] if r['id']=='energy')
    assert energy['outputs']['input_energy']['value']==pytest.approx(500*2/.8/3.6e6)


def test_review_b_f12_table_under_a_two_model_title_is_not_given_to_one():
    from app.services.specification_attribution import attribute_specifications
    page=lambda title:[{'page':1,'text':title+'\nSpecifications','tables':[{'rows':[['Parameter','Value'],['Installed power','11 kW']]}]}]
    assert [s['role'] for s in attribute_specifications(selected_model='ZX-41',pages=page('ZX-41 Thread Rolling Machine'))['specifications']]==['installed_power']
    assert attribute_specifications(selected_model='ZX-41',pages=page('ZX-41 / ZX-42 Thread Rolling Machines'))['specifications']==[]


def test_review_b_f12_efficiency_lower_bound_gives_an_input_range(tmp_path):
    from engineering_evidence import MachineEvidence
    from test_engineering_calculation import machine
    values,_,_=MachineEvidence(tmp_path).parameters(machine('LX-30',text='LX-30 laser power: 6 kW\nLX-30 wall-plug efficiency ≥ 30%'))
    assert values['rated_input_power']['range']==pytest.approx([6,20])


def test_review_b_f12_separate_machines_energy_is_not_withheld():
    from universal_operation_agent import withhold_double_counted_energy
    record=lambda cls,kwh,maker:{'status':'calculated','quantity':{'value':kwh,'unit':'kWh'},
        'provenance':{'energy_boundary':{'class':cls},'machine':{'manufacturer':maker,'model':'M1','configuration':None}}}
    separate=[record('whole_machine_input',.6,'Press Co'),record('useful_energy_conversion',.2,'Heater Co')]
    assert withhold_double_counted_energy(separate)==[] and separate[1]['quantity']['value']==.2
    same=[record('whole_machine_input',.6,'Press Co'),record('useful_energy_conversion',.2,'Press Co')]
    assert withhold_double_counted_energy(same) and same[1]['quantity'] is None


def test_review_b_f9_geometry_runtime_scales_with_demanded_quantity(tmp_path):
    from engineering_calculation_engine import solve
    from engineering_models import REGISTRY
    from test_contextual_scenarios import laser_case, Laser
    out,r=laser_case(tmp_path,Laser())
    requests={x['id']:x for x in out['request']['operation_context']['calculation_requests']}
    assert requests['time']['model']=='pieces_processing_time' and requests['time']['bindings']['accepted_mass'].startswith('target.')
    model=REGISTRY['pieces_processing_time']
    time=lambda demand:solve(model,{'piece_duration':{'value':12,'unit':'s'},'accepted_mass':{'value':demand,'unit':'kg'},
        'mass_per_piece':{'value':.35,'unit':'kg'},'acceptance_yield_mass':{'value':.9,'unit':'1'}})[0]['duration']['value']
    assert time(3.5)==pytest.approx(10*time(.35)) and time(.35)==pytest.approx(12/.9)


def test_review_b_f10_cached_scenario_keeps_repair_history_and_limit_warnings(tmp_path):
    from test_contextual_scenarios import laser_case, Laser
    class Repeats(Laser):
        def __init__(self,replies,**changes):Laser.__init__(self,**changes);self.replies=list(replies)
        def structured(self,payload,schema,prompt):
            if 'problems' not in payload:return Laser.structured(self,payload,schema,prompt)
            self.calls+=1;return {k:self.replies.pop(0) for k in schema['required']}
    _,first=laser_case(tmp_path,Repeats([0.9998,0.001],acceptance_yield_mass=1.,operating_input_power=0.))
    out,again=laser_case(tmp_path,Repeats([0.9998,0.001],acceptance_yield_mass=1.,operating_input_power=0.))
    assert again['consistency']['repair_attempts']==first['consistency']['repair_attempts'] and again['consistency']['repair_attempts']
    assert again['consistency']['limit_driven_values']['operating_input_power']['value']==0.001
    assumptions=out['request']['operation_context']['scenarios'][0]['assumptions']
    assert 'NOT a plausible estimate' in assumptions['operating_input_power']['basis']


def test_review_b_f10_contradictory_or_vague_conditions_do_not_pass():
    from engineering_calculation_engine import scenario_violations
    found=lambda values,conditions,recipe='fractional_mass',mechanism=None:[f for f,_ in scenario_violations(
        recipe,{k:{'value':v,'unit':'1' if k=='acceptance_yield_mass' else 'm'} for k,v in values.items()},
        {'conditions':conditions,'rationale':''},mechanism,None)]
    assert any('100% acceptance' in f for f in found({'acceptance_yield_mass':1.},['100% acceptance; reject 5% of parts']))
    assert not any('100% acceptance' in f for f in found({'acceptance_yield_mass':1.},['No parts are rejected in this scenario']))
    zero={'length_allowance':0.,'width_allowance':0.}
    assert any('zero allowances' in f for f in found(zero,['Cut the blank from sheet'],'plate_geometry','profile_cutting'))
    assert not any('zero allowances' in f for f in found(zero,['Blank is supplied pre-cut to size'],'plate_geometry','profile_cutting'))


def review_b_product_links(fail_on_catalogue):
    import manufacturing_engineer as m
    from test_manufacturing_engineer import Web, Model, TEXT
    class Linked(Web):
        def search(self,q):self.queries.append(q);return {'urls':['https://novel.example/thread-rolling'],'provider':'fixture','status':'results'}
        def fetch(self,url):
            self.fetches.append(url)
            if url.endswith('/thread-rolling'):
                return dict(text='Novel Works thread rolling machines for external threads.',final_url=url,sha256='cat',
                            linked_page_urls=['https://novel.example/products/zx41','https://novel.example/products/zx42','https://novel.example/about'])
            model='ZX-4'+url[-1]
            return dict(text=TEXT.replace('ZX-47',model),final_url=url,sha256=model,identity_claims=[dict(manufacturer='Novel Works',model=model,model_scope='model')])
    class Reader(Model):
        def structured(self,payload,schema,instructions):
            self.calls+=1
            if fail_on_catalogue and self.calls==1:raise RuntimeError('Ollama inference deadline exceeded (90s)')
            return {'candidates':[]}
    return m, Linked(), Reader()


def test_review_b_f3_product_links_are_followed_without_family_words(tmp_path):
    from test_manufacturing_engineer import source
    m,web,model=review_b_product_links(False)
    d=source();family=d['operations'][0]['equipment_families'][0];family['candidate_limit']=2
    r=m.Discovery(tmp_path,model,web,max_pages=3,max_queries=1).family(d['operations'][0],family)
    assert [c['model'] for c in r['candidates']]==['ZX-41','ZX-42'] and 'https://novel.example/about' not in web.fetches


def test_review_b_f3_model_timeout_does_not_stop_link_following(tmp_path):
    from test_manufacturing_engineer import source
    m,web,model=review_b_product_links(True)
    d=source();family=d['operations'][0]['equipment_families'][0];family['candidate_limit']=2
    r=m.Discovery(tmp_path,model,web,max_pages=3,max_queries=1).family(d['operations'][0],family)
    assert [c['model'] for c in r['candidates']]==['ZX-41','ZX-42']
    assert any('deadline' in (a.get('extraction_error') or '') for a in r['attempts'])


def test_review_b_f3_text_catalogue_gives_every_listed_model(tmp_path):
    import manufacturing_engineer as m
    from test_manufacturing_engineer import Web, Model, source
    models=['ZX-41','ZX-42','ZX-43','ZX-44','ZX-45']
    text=' '.join(f'Novel Works {x} is a thread rolling machine.' for x in models)+' Cold forms external threads by rolling.'
    class Catalogue(Model):
        def structured(self,payload,schema,instructions):
            self.calls+=1;limit=schema['properties']['candidates']['maxItems']
            return {'candidates':[dict(manufacturer='Novel Works',model=x,model_scope='specific_model',
                manufacturer_quote=f'Novel Works {x} is a thread rolling machine.',model_quote=f'{x} is a thread rolling machine.',
                capability_quote='Cold forms external threads by rolling.',applicability='candidate',rationale='Rolling',unresolved=[])
                for x in models][:limit]}
    d=source();family=d['operations'][0]['equipment_families'][0];family['candidate_limit']=5
    r=m.Discovery(tmp_path,Catalogue(),Web(text),max_pages=1,max_queries=1).family(d['operations'][0],family)
    assert [c['model'] for c in r['candidates']]==models


def test_review_b_f4_material_wording_is_read_per_clause_and_per_material():
    from test_evidence_first_candidates import fit_checks, fit_class, plate_op, laser
    material=lambda machine,op=None:[c for c in fit_checks(op or plate_op(),machine,{}) if c['requirement']=='material'][0]['status']
    assert material(laser(capability_quote='The LX-30 is compatible with aluminium; not suitable for wood.'))!='contradicted'
    assert material(laser(capability_quote='The LX-30 is not suitable for aluminium.'))=='contradicted'
    deburr={'requirements':{'material':'Aluminum alloy'},'equipment_families':[{'name':'deburring equipment'}]}
    assert material(laser('PDM630',capability_quote='The PDM630 deburring machine can cut plastic.'),deburr)!='contradicted'


def test_review_b_f4_thickness_limit_must_name_the_same_material():
    from test_evidence_first_candidates import fit_checks, laser
    op={'requirements':{'material':'Stainless steel','dimensions':{'thickness':{'value':6,'unit':'mm'}}},
        'equipment_families':[{'name':'laser cutting equipment'}]}
    limit=lambda quote:{'max_thickness':{'value':12,'unit':'mm','origin':'sourced','evidence':{'quote':quote}}}
    check=lambda quote:[c for c in fit_checks(op,laser(),limit(quote)) if c['requirement']=='thickness'][0]['status']
    assert check('LX-30 max thickness mild steel 12 mm')=='unresolved'
    assert check('LX-30 max thickness stainless steel 12 mm')=='supported'


def test_review_b_f4_capability_quote_must_state_the_requested_action():
    from test_evidence_first_candidates import fit_checks, plate_op, laser
    capability=lambda quote:[c for c in fit_checks(plate_op(),laser(capability_quote=quote),{}) if c['requirement']=='capability'][0]['status']
    assert capability('The LX-30 cuts aluminium sheet up to 8 mm.')=='indicated'
    assert capability('The LX-30 hydraulic press bends brackets.')=='unresolved'


def test_review_b_f5_specific_features_state_transitions_and_negations():
    from domain_packs.mechanical.scope_coverage import declared_scope, route_coverage
    declared=declared_scope({'description':'Machined aluminium plate with pockets; no thread','source_specifications':[{'spec':'6061-T6'}]})
    assert declared['features']==['machined_features'] and 'pockets' in declared['feature_phrases']['machined_features']
    state=lambda last:[r['status'] for r in route_coverage(declared,['laser cut','CNC mill pockets',last])['requirements'] if r['kind']=='material_state']
    assert state('solution treat and age')==['covered'] and state('anneal')==['missing'] and state('heat treat')==['uncertain']
    assert declared_scope({'description':'Bracket; not hardened','source_specifications':[]})['material_states']==[]


def test_review_b_f6_route_exclusions_apply_with_automatic_coverage(tmp_path):
    from test_manufacturing_systems_engineer import fixture
    doc=fixture()
    scope={'requirements':[],'out_of_scope_steps':[{'step':'anodise','reason':'BOM excludes: anodising'}],
           'declared_text':'Bracket; no anodising','inferred_features':[],'unknown_scope':[]}
    for op in doc['planner_input']['operations']:op['route_scope']=scope
    review=ManufacturingSystemsEngineer(tmp_path).run(doc)['scenarios'][0]['engineering_acceptance']
    assert review['status']=='failed' and any('excluded work' in f for f in review['failures'])


def test_review_b_f7_trace_is_not_traceable_without_a_complete_formulation(tmp_path):
    from test_provisional_engineering_models import operation as hydraulic
    from engineering_evidence import MachineEvidence
    op=hydraulic()
    op['calculation_requests']=[{'id':'energy','model':'operating_power_energy','bindings':{}}]
    op['parameters']={'operating_input_power':{'value':2,'unit':'kW'},'duration':{'value':60,'unit':'s'}}
    op['conditions']={'constant_average_input_power':True}
    run=lambda op,folder:CalculationEngine(folder,evidence=MachineEvidence(folder/'s',allow_network=False),max_reselections=0,
        max_generation_attempts=0).run({'operations':[op]})['operations'][0]
    trace=next(r for r in run(op,tmp_path/'a')['scenarios'][0]['results'] if r['id']=='energy')['trace']
    assert trace['status']=='formulation_incomplete'
    assert set(trace['formulation_gaps'])=={'mechanism not identified','intended transformation not stated','quantity basis not stated'}


def test_review_b_f15_flowline_chain_follows_stated_dependencies():
    from flowline_contract import flowline_document
    step=lambda ident,index,deps:dict(operation_id=ident,part_id='P',route_id='R',route_step_index=index,dependencies=deps,process_name=ident)
    part=[{'component_id':'P','retained_mass_kg':1,'quantity_as_stated':'2'}]
    doc=flowline_document([step('inspect',0,['cut']),step('cut',1,[])],part,{'P':'R'},'b')
    assert [o['operation_id'] for o in doc['planner_input']['process_engineering']['operations']]==['cut','inspect']
    assert doc['operation_order']['R']['reordered'] and not doc['operation_order']['R']['loop']
    loop=flowline_document([step('a',0,['b']),step('b',1,['a'])],part,{'P':'R'},'b')
    assert loop['operation_order']['R']['basis']=='source step order' and loop['operation_order']['R']['loop']==['a','b']
