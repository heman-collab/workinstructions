"""Flowline regression fixtures use the real planner, operator and Step 4.

All machines, rates, yields and removal allocations here are explicitly synthetic
test scenarios. These are integration checks, not manufacturing predictions.
No network, Ollama or real machine is invoked.
"""
from copy import deepcopy

import pytest

from manufacturing_systems_engineer import ManufacturingSystemsEngineer
from route_state_planner import RouteStatePlanner, key


BASIS = 'total_for_selection'
MACHINE = dict(manufacturer='Synthetic fixture only', model='FIXTURE-01', configuration='fixture setup')


def q(value, unit='kg', **kwargs):
    return dict(value=value, unit=unit, source='Synthetic integration-test quantity; not empirical data', **kwargs)


def state(sid, external=False):
    return dict(state_id=sid, part_id='sample-part', external_supply=external,
                quantity_basis=dict(unit='kg', basis=BASIS))


def operation(ident, dependencies=()):
    return dict(part_id='sample-part', route_id='sample-route', operation_id=ident,
                name='Synthetic material transformation ' + ident, dependencies=list(dependencies), requirements={},
                rationale='Explicit synthetic regression fixture, not an empirical manufacturing route',
                equipment_families=[dict(name='Synthetic fixture equipment', required_capability='Test declared flow only')])


def request(ident, model, **bindings):
    return dict(id=ident, model=model, bindings=bindings, condition_assumptions={},
                rationale='Synthetic fixture calculation with declared control boundary')


def contract(op, input_id, output_id):
    params = dict(material_retention=q(.8, '1'), acceptance_yield_mass=q(.9, '1'),
        scrap_fraction=q(.5, '1'), remnant_of_unscrapped=q(.6, '1'),
        addition_mass=q(0), accumulation_mass=q(0),
        mass_rate=q(.01, 'kg/s', machine=MACHINE), operating_input_power=q(2, 'kW', machine=MACHINE))
    models = [request('demand', 'operation_backward_mass_demand', accepted_mass='target.mass'),
        request('removed', 'mass_forward', input_mass='incoming.' + input_id + '.mass', yield_fraction='material_retention'),
        request('scrap_allocation', 'mass_forward', input_mass='@removed.loss_mass', yield_fraction='scrap_fraction'),
        request('remnant_allocation', 'mass_forward', input_mass='@scrap_allocation.loss_mass', yield_fraction='remnant_of_unscrapped'),
        request('material', 'operation_forward_material', input_mass='incoming.' + input_id + '.mass',
                scrap_mass='@scrap_allocation.output_mass', remnant_mass='@remnant_allocation.output_mass',
                loss_mass='@remnant_allocation.loss_mass'),
        request('time', 'mass_throughput_time', mass='incoming.' + input_id + '.mass'),
        request('energy', 'operating_power_energy', duration='@time.duration')]
    entries = []
    def entry(category, binding, unit='kg', **kwargs):
        entries.append(dict(id=category, category=category, binding=binding, unit=unit,
            meaning='Explicit synthetic ' + category, quantity_basis=BASIS,
            stream_id=op['operation_id'] + ':' + category, **kwargs))
    entry('outgoing_state', '@material.accepted_mass', state_id=output_id, target_parameter='mass')
    entry('required_inputs', '@demand.required_material_mass', state_id=input_id)
    for category, name in [('additions','addition_mass'), ('scrap','scrap_mass'), ('reusable_remnants','remnant_mass'),
                           ('losses','loss_mass'), ('rejected_outputs','rejected_mass'), ('accumulation','accumulation_mass')]:
        entry(category, '@material.' + name)
    entry('material_retention', '@material.material_retention', '1')
    entry('acceptance_yield', '@material.acceptance_yield_mass', '1', yield_basis='mass')
    entry('processing_time', '@time.duration', 's')
    entry('energy', '@energy.input_energy', 'kWh')
    entries.append(dict(id='consumables', category='consumables', meaning='Synthetic boundary excludes media',
                        applicability='not_applicable', rationale='Explicit regression fixture excludes consumed media'))
    context = dict(parameters=params, conditions={name:True for name in (
        'same_material_boundary_and_run','disjoint_mass_destinations','acceptance_is_mass_based',
        'retention_precedes_acceptance','yield_includes_all_mass_exits',
        'rate_applies_to_material_and_configuration','constant_average_input_power')}, calculation_requests=models)
    return dict(**{k:op[k] for k in ('part_id','route_id','operation_id')},
        input_bindings={input_id:dict(parameter='mass', unit='kg')},
        target_bindings={output_id:dict(parameter='mass', unit='kg')},
        request=dict(operation_context=context, machine_configuration=deepcopy(MACHINE), result_contract=entries))


def fixture(branch=False, single=False):
    a, b = operation('first'), operation('second', ['first'])
    operations = [a] if single else [a,b]
    ports = [('raw','finished')] if single else [('raw','intermediate'), ('intermediate','finished')]
    if branch:
        operations.append(operation('third', ['first']))
        ports.append(('intermediate','finished_other'))
    state_ids = list(dict.fromkeys(s for pair in ports for s in pair))
    planner = dict(operations=operations, states=[state(s, s=='raw') for s in state_ids],
        selected_routes={'sample-part':'sample-route'},
        operation_flows=[dict(**{k:o[k] for k in ('part_id','route_id','operation_id')},
            inputs=[i], outputs=[out], kind='transform', provenance=dict(basis='explicit synthetic flow'))
            for o,(i,out) in zip(operations,ports)],
        final_demands=[dict(state_id='finished', quantity=q(.72))])
    if branch:
        planner['final_demands'].append(dict(state_id='finished_other', quantity=q(.36)))
    return dict(batch_id='synthetic-regression-batch', description=__doc__, planner_input=planner,
                operation_contracts=[contract(o,i,out) for o,(i,out) in zip(operations,ports)])


def run(tmp_path, doc=None, **kwargs):
    return ManufacturingSystemsEngineer(tmp_path, **kwargs).run(doc or fixture())


def selected(result):
    return result['scenarios'][0]


def demand(scenario, state_id='raw'):
    return next(d for d in scenario['material_plan']['state_demands'] if d['state_id']==state_id)


def energy_in_kwh(scenario):
    rows = scenario['aggregates']['batch']['energy']['totals']
    from engineering_calculation_engine import FlowQuantityCalculator
    return FlowQuantityCalculator().calculate('sum', [r['quantity'] for r in rows], 'kWh')['quantity']['value']


def test_two_operation_backward_forward_and_energy_use_real_step4(tmp_path):
    doc=fixture(); before=deepcopy(doc)
    result=run(tmp_path,doc); s=selected(result)
    assert s['converged']
    assert demand(s,'intermediate')['quantity']['value']==pytest.approx(1)
    assert demand(s)['quantity']['value']==pytest.approx(1/.72)
    assert s['final_output'][0]['delivered']['value']==pytest.approx(.72)
    assert all(e['material_execution_status']=='simulated' for e in s['operations'].values())
    assert all(e['selected_scenario']['material_balance_status']=='passed' for e in s['operations'].values())
    assert energy_in_kwh(s)==pytest.approx(((1/.72)+1)/.01*2/3600)
    assert s['aggregates']['batch']['energy']['status']=='calculated_subtotal'
    assert len(s['aggregates']['ledger'])==16  # eight numeric categories; consumables explicitly N/A
    assert any('compatibility unresolved' in gap for gap in s['unresolved'])
    assert result['status']=='partial'  # Synthetic arithmetic does not certify tooling/configuration.
    assert doc==before
    assert all(c['program']=='engineering_calculation_engine.py' for c in s['quantity_calculations'])
    assert all(e['result']['handoff']['connection_status'].startswith('connected_') for e in s['operations'].values())
    destinations={category:sum(r['quantity']['value'] for r in s['aggregates']['ledger'] if r['category']==category)
                  for category in ('scrap','reusable_remnants','losses','rejected_outputs')}
    assert sum(destinations.values())==pytest.approx(1/.72-.72)
    assert destinations['scrap']>destinations['reusable_remnants']>destinations['losses']


def test_selected_sensitivity_scenarios_do_not_mix_or_mutate_inputs(tmp_path):
    doc=fixture(); ids=[]
    for spec in doc['operation_contracts']:
        ids.append(key(spec))
        context=spec['request']['operation_context']
        context['parameters'].pop('acceptance_yield_mass')
        context['scenarios']=[dict(id=name, assumptions={'acceptance_yield_mass':dict(value=value,unit='1',
            rationale='Synthetic sensitivity acceptance', basis='Explicit hypothetical test value',
            applicability_conditions=['Only this fixture; same inspection population'])})
            for name,value in [('low',.8),('high',.9)]]
    doc['scenarios']=[dict(scenario_id=name,selection_id='selected',operation_scenarios={i:name for i in ids})
                      for name in ['low','high']]
    result=run(tmp_path,doc)
    low,high=result['scenarios']
    assert demand(low)['quantity']['value']==pytest.approx(.72/(.8*.8)**2)
    assert demand(high)['quantity']['value']==pytest.approx(.72/(.8*.9)**2)
    assert all(s['final_output'][0]['delivered']['value']==pytest.approx(.72) for s in (low,high))
    assert energy_in_kwh(low)>energy_in_kwh(high)
    assert {e['selected_scenario']['scenario_id'] for e in low['operations'].values()}=={'low'}
    assert {e['selected_scenario']['scenario_id'] for e in high['operations'].values()}=={'high'}


def test_shared_intermediate_is_allocated_per_consumer_once(tmp_path):
    s=selected(run(tmp_path,fixture(branch=True)))
    assert demand(s,'intermediate')['quantity']['value']==pytest.approx(1.5)
    assert demand(s)['quantity']['value']==pytest.approx(1.5/.72)
    consumptions=[e for e in s['state_ledger'] if e['event']=='consumed' and e['state_id']=='intermediate']
    assert sorted(e['quantity']['value'] for e in consumptions)==pytest.approx([.5,1])
    assert len({e['operation_key'] for e in consumptions})==2
    assert [f['delivered']['value'] for f in s['final_output']]==pytest.approx([.72,.36])
    assert energy_in_kwh(s)==pytest.approx((1.5/.72+1.5)/.01*2/3600)


def with_shared_energy(doc):
    owner=key(doc['operation_contracts'][0])
    for spec in doc['operation_contracts']:
        context=spec['request']['operation_context']
        context['parameters'].update(batches=q(1,'1'),cycle_time=q(60,'s',machine=MACHINE),setup_time=q(0,'s'))
        context['conditions']['serial_batches_same_cycle']=True
        context['calculation_requests'].extend([request('shared_time','batch_time'),
            request('shared_energy','operating_power_energy',duration='@shared_time.duration')])
        spec['request']['result_contract'].append(dict(id='shared_auxiliary',category='energy',meaning='Single shared auxiliary event',
            unit='kWh',quantity_basis=BASIS,binding='@shared_energy.input_energy',stream_id='shared_auxiliary',
            accounting_id='shared_energy_event',accounting_scope='whole_selected_batch',owner_operation_key=owner))
    return doc


def test_shared_energy_event_counted_once_and_attributed_to_owner(tmp_path):
    s=selected(run(tmp_path,with_shared_energy(fixture())))
    assert energy_in_kwh(s)==pytest.approx(((1/.72)+1)/.01*2/3600+2/60)
    events=[e for e in s['aggregates']['ledger'] if e['accounting_id']=='shared_energy_event']
    assert len(events)==1 and len(events[0]['references'])==2
    assert s['aggregates']['shared_references'][0]['counted_again'] is False
    assert events[0]['operation_key']==key(fixture()['operation_contracts'][0])


def test_conflicting_shared_event_withheld_and_total_partial(tmp_path):
    doc=with_shared_energy(fixture())
    doc['operation_contracts'][1]['request']['operation_context']['parameters']['cycle_time']=q(120,'s',machine=MACHINE)
    s=selected(run(tmp_path,doc))
    assert s['aggregates']['batch']['energy']['status']=='partial'
    assert energy_in_kwh(s)==pytest.approx(((1/.72)+1)/.01*2/3600)
    assert any('Conflicting shared consumption' in gap for gap in s['unresolved'])


def test_missing_acceptance_never_becomes_lossless_or_complete(tmp_path):
    doc=fixture()
    doc['operation_contracts'][1]['request']['operation_context']['parameters'].pop('acceptance_yield_mass')
    s=selected(run(tmp_path,doc))
    assert s['status']=='partial'
    assert demand(s)['quantity'] is None
    assert s['final_output'][0]['delivered'] is None
    assert s['aggregates']['batch']['energy']['status']=='partial'
    assert s['aggregates']['batch']['energy']['totals']==[]


def test_feedback_iteration_budget_bounds_inconsistent_requirement_loop(tmp_path):
    doc=fixture(single=True)
    doc['planner_input']['operation_flows'][0]['yield_fraction']=q(.72,'1')
    spec=doc['operation_contracts'][0]
    ctx=spec['request']['operation_context']
    ctx['parameters']['revision_yield']=q(.9,'1')
    # Deliberately unstable demand interpretation: requires 1/.9 times the current
    # allocation on every pass. Valid mathematics must not create an unbounded loop.
    ctx['calculation_requests'].insert(0,request('revision','mass_upstream',
        output_mass='incoming.raw.mass',yield_fraction='revision_yield'))
    next(c for c in spec['request']['result_contract'] if c['category']=='required_inputs')['binding']='@revision.input_mass'
    s=selected(run(tmp_path,doc,max_iterations=1))
    assert not s['converged']
    assert len(s['iterations'])==1
    assert s['iterations'][0]['forward_requires_recalculation']
    assert any('iteration limit reached' in gap for gap in s['unresolved'])
    assert s['aggregates']['batch']['energy']['status']=='partial'
    assert s['final_output'][0]['delivered'] is None


def test_stale_feedback_remains_unresolved_if_operator_cannot_refresh(tmp_path):
    doc=fixture(single=True)
    operation_key=key(doc['operation_contracts'][0])
    stale=dict(selection_id='selected',quantity_basis=BASIS,
        output_demands={'finished':q(.36)},required_inputs={'raw':q(.5)},provenance=dict(source='Old synthetic revision'))
    doc['planner_input']=RouteStatePlanner().apply_feedback(doc['planner_input'],'selected',operation_key,stale)
    spec=doc['operation_contracts'][0]
    next(c for c in spec['request']['result_contract'] if c['category']=='required_inputs')['binding']='@unavailable.input_mass'
    s=selected(run(tmp_path,doc))
    assert demand(s)['quantity'] is None
    assert s['final_output'][0]['delivered'] is None
    assert any('stale' in gap for gap in s['unresolved'])
    assert s['status']=='partial'


def test_wrong_result_basis_is_blocked_before_dispatch(tmp_path):
    doc=fixture(single=True)
    doc['operation_contracts'][0]['request']['result_contract'][0]['quantity_basis']='per_piece'
    s=selected(run(tmp_path,doc))
    assert not s['operations']
    assert s['status']=='partial'
    assert any('total_for_selection' in gap for gap in s['unresolved'])


def test_step4_scalar_allocation_roundoff_does_not_create_negative_stock():
    from engineering_calculation_engine import FlowQuantityCalculator
    result=FlowQuantityCalculator().calculate('difference',[q(.5),q(.5000000000000001)],'kg')
    assert result['quantity']==dict(value=0,unit='kg')


@pytest.mark.parametrize('available,required',[
    (q(.5),q(.5001)),
    (dict(range=[.5,.6],unit='kg'),dict(range=[.5,.6],unit='kg')),
    (dict(range=[.5,.6],unit='kg'),q(.55)),
])
def test_step4_actual_shortage_or_ambiguous_interval_still_rejected(available,required):
    from engineering_calculation_engine import FlowQuantityCalculator
    with pytest.raises(ValueError,match='negative or interval'):
        FlowQuantityCalculator().calculate('difference',[available,required],'kg')


class AssumptionFixture:
    """Returns even forbidden suggestions to verify the real resolver filters them."""
    def __init__(self):
        self.payloads=[]
    def structured(self,payload,*_args):
        self.payloads.append(deepcopy(payload))
        return dict(requests=[],unresolved=[],assumptions=[dict(basis_id=ident,
            rationale='Explicit fixture suggestion',applicability_conditions=['Synthetic test only'])
            for ident in ['full_nameplate_load','lossless_yield','ideal_conversion']])


def assumption_call_inputs():
    op=dict(operation_id='assumption-op',part_id='part',route_id='r',context=dict(name='Test missing parameters'))
    requests=[request('power','rated_power_scenario'),request('material','mass_forward'),request('work','work_input_energy')]
    parameters=dict(rated_input_power=q(2,'kW',machine=MACHINE),duration=q(60,'s'),input_mass=q(1),useful_work=q(100,'J'))
    return op,requests,parameters


def test_missing_assumptions_cached_bounded_and_excludes_lossless_defaults(tmp_path):
    from engineering_calculation_engine import CalculationEngine
    model=AssumptionFixture()
    engine=CalculationEngine(tmp_path/'assumptions',model=model,resolve_missing_assumptions=True,
                             max_assumption_calls=1,max_generation_attempts=0)
    op,requests,parameters=assumption_call_inputs()
    first=engine.missing_assumptions(op,requests,parameters,MACHINE)
    again=engine.missing_assumptions(op,requests,parameters,MACHINE)
    assert len(model.payloads)==1 and first==again
    suggestions,report=first
    assert report['status']=='suggestions'
    assert [s['basis_id'] for s in suggestions]==['full_nameplate_load']
    assert set(model.payloads[0]['assumption_bases'])=={'full_nameplate_load'}
    op['operation_id']='second-operation'
    suggestions,report=engine.missing_assumptions(op,requests,parameters,MACHINE)
    assert report['status']=='budget_exhausted' and suggestions==[]
    assert len(model.payloads)==1


def test_missing_assumption_loop_is_optional_and_ideal_requires_explicit_flag(tmp_path):
    from engineering_calculation_engine import CalculationEngine
    model=AssumptionFixture(); op,requests,parameters=assumption_call_inputs()
    disabled=CalculationEngine(tmp_path/'disabled',model=model,max_generation_attempts=0)
    suggestions,report=disabled.missing_assumptions(op,requests,parameters,MACHINE)
    assert report['status']=='disabled' and suggestions==[] and not model.payloads
    enabled=CalculationEngine(tmp_path/'explicit',model=model,resolve_missing_assumptions=True,max_generation_attempts=0)
    op['allow_ideal_scenarios']=True
    suggestions,report=enabled.missing_assumptions(op,requests,parameters,MACHINE)
    assert {s['basis_id'] for s in suggestions}=={'full_nameplate_load','lossless_yield','ideal_conversion'}


@pytest.mark.parametrize('conflict',[False,True])
def test_alternative_models_for_same_energy_stream_are_not_added(tmp_path,conflict):
    doc=fixture(single=True)
    spec=doc['operation_contracts'][0]; ctx=spec['request']['operation_context']
    ctx['parameters']['alternate_power']=q(3 if conflict else 2,'kW',machine=MACHINE)
    ctx['calculation_requests'].append(request('alternative_energy','operating_power_energy',
        duration='@time.duration',operating_input_power='alternate_power'))
    original=next(r for r in spec['request']['result_contract'] if r['category']=='energy')
    spec['request']['result_contract'].append(dict(original,id='alternative_energy',binding='@alternative_energy.input_energy'))
    s=selected(run(tmp_path,doc))
    total=s['aggregates']['batch']['energy']
    if conflict:
        assert total['status']=='partial' and total['totals']==[]
        assert any('Conflicting shared consumption' in gap for gap in s['unresolved'])
    else:
        assert total['status']=='calculated_subtotal'
        assert energy_in_kwh(s)==pytest.approx(1/.01*2/3600)
        assert len([e for e in s['aggregates']['ledger'] if e['category']=='energy'])==1


def test_duplicate_output_models_cannot_multiply_physical_material(tmp_path):
    doc=fixture(single=True)
    planner=doc['planner_input']; spec=doc['operation_contracts'][0]
    planner['states'].append(state('finished_copy'))
    planner['operation_flows'][0]['outputs'].append('finished_copy')
    planner['final_demands'].append(dict(state_id='finished_copy',quantity=q(.72)))
    spec['target_bindings']['finished_copy']=dict(parameter='copy_mass',unit='kg')
    ctx=spec['request']['operation_context']
    material=next(r for r in ctx['calculation_requests'] if r['id']=='material')
    ctx['calculation_requests'].append(dict(deepcopy(material),id='duplicate_material'))
    outgoing=next(r for r in spec['request']['result_contract'] if r['category']=='outgoing_state')
    spec['request']['result_contract'].append(dict(outgoing,id='duplicate_output',stream_id='second_physical_output',
        state_id='finished_copy',binding='@duplicate_material.accepted_mass',target_parameter='copy_mass'))
    s=selected(run(tmp_path,doc))
    assert s['status']=='partial'
    assert all(f['delivered'] is None for f in s['final_output'])
    assert next(iter(s['operations'].values()))['material_execution_status']=='blocked'
    assert any('closure' in gap.lower() or 'balance' in gap.lower() for gap in s['unresolved'])


def test_dotted_material_state_ids_are_preserved_end_to_end(tmp_path):
    doc=fixture(single=True)
    planner=doc['planner_input']; spec=doc['operation_contracts'][0]
    planner['states'][0]['state_id']='raw.lot1'
    planner['operation_flows'][0]['inputs']=['raw.lot1']
    spec['input_bindings']['raw.lot1']=spec['input_bindings'].pop('raw')
    next(r for r in spec['request']['result_contract'] if r['category']=='required_inputs')['state_id']='raw.lot1'
    for calculation in spec['request']['operation_context']['calculation_requests']:
        calculation['bindings']={k:v.replace('incoming.raw.mass','incoming.raw.lot1.mass') for k,v in calculation['bindings'].items()}
    s=selected(run(tmp_path,doc))
    assert demand(s,'raw.lot1')['quantity']['value']==pytest.approx(1)
    assert s['final_output'][0]['delivered']['value']==pytest.approx(.72)
    assert next(iter(s['operations'].values()))['incoming_states'][0]['state_id']=='raw.lot1'


def test_shared_id_conflict_marks_both_affected_categories_partial(tmp_path):
    doc=fixture(single=True); spec=doc['operation_contracts'][0]
    for record in spec['request']['result_contract']:
        if record['category'] in {'energy','processing_time'}:
            record.update(accounting_id='invalid_cross_category',accounting_scope='single_operation',owner_operation_key=key(spec))
    s=selected(run(tmp_path,doc))
    for category in ('energy','processing_time'):
        assert s['aggregates']['batch'][category]['status']=='partial'
        assert not s['aggregates']['batch'][category]['totals']


def test_invalid_unit_mapping_returns_partial_instead_of_aborting_batch(tmp_path):
    doc=fixture(single=True)
    doc['operation_contracts'][0]['target_bindings']['finished']['unit']='kWh'
    s=selected(run(tmp_path,doc))
    assert s['status']=='partial'
    assert s['final_output'][0]['delivered'] is None
    assert any('State/unit adaptation unresolved' in gap for gap in s['unresolved'])


def test_combined_flow_alternatives_shared_state_shared_energy_and_every_destination(tmp_path):
    doc=with_shared_energy(fixture(branch=True))
    planner=doc['planner_input']
    direct=dict(operation('direct'),route_id='other-route')
    planner['operations'].append(direct)
    planner['operation_flows'].append(dict(**{k:direct[k] for k in ('part_id','route_id','operation_id')},
        inputs=['raw'],outputs=['finished'],kind='transform',provenance=dict(basis='explicit synthetic alternative')))
    doc['operation_contracts'].append(contract(direct,'raw','finished'))
    planner['selections']=[dict(selection_id='main',selected_routes={'sample-part':'sample-route'},final_demands=planner.pop('final_demands')),
                           dict(selection_id='alt',selected_routes={'sample-part':'other-route'},final_demands=[dict(state_id='finished',quantity=q(.72))])]
    planner.pop('selected_routes')
    doc['scenarios']=[dict(scenario_id=s,selection_id=s) for s in ('main','alt')]
    result=run(tmp_path,doc);main,alt=result['scenarios']
    assert demand(main)['quantity']['value']==pytest.approx(1.5/.72) and demand(alt)['quantity']['value']==pytest.approx(1)
    assert any('never be summed' in l for l in result['limitations'])
    destinations=sum(r['quantity']['value'] for r in main['aggregates']['ledger'] if r['category'] in ('scrap','reusable_remnants','losses','rejected_outputs'))
    assert destinations==pytest.approx(1.5/.72-(.72+.36))
    events=[e for e in main['aggregates']['ledger'] if e['accounting_id']=='shared_energy_event']
    assert len(events)==1 and events[0]['operation_key']==key(doc['operation_contracts'][0])
    assert energy_in_kwh(main)==pytest.approx((1.5/.72+1.5)/.01*2/3600+2/60)


def bom_component(description, spec, *routes):
    return {'description':description,'source_specifications':[{'proposed_grade_or_spec':spec}],
            'capability_candidates':[{'steps':[{'process':s} for s in r]} for r in routes],'reference_candidates':[]}


def statuses(coverage):
    return {r['requirement']:r['status'] for r in coverage['requirements']}


def test_route_without_declared_machining_is_incomplete():
    from domain_packs.mechanical.scope_coverage import component_scope
    c=bom_component('Machined aluminum cooling plate body 0.16 inch thick','6061-T6, ',['laser cut','deburr','inspect'])
    c['interpretation']={'features':['through_hole'],'feature_evidence':{}}
    scope=component_scope(c)
    assert statuses(c['capability_candidates'][0]['scope_coverage'])=={'machined features':'missing','T6':'unresolved'}
    assert scope['status']=='no_route_covers_declared_scope'
    milled=bom_component('Machined aluminum cooling plate body','6061-T6',['laser cut','CNC mill pockets and channels','deburr'])
    component_scope(milled)
    assert statuses(milled['capability_candidates'][0]['scope_coverage'])['machined features']=='covered'


def test_route_scope_findings_bind_the_completeness_gate():
    from flowline_contract import engineering_acceptance
    run={'operations':{},'material_plan':{'states':[]},'numerical_completeness':{'status':'complete_for_declared_boundary'}}
    declared={'scope_review':'complete','scope_evidence':{'source':'reviewer'},'requirements':[]}
    missing={'requirements':[{'kind':'feature','requirement':'machined features','status':'missing','reason':'x'}],'out_of_scope_steps':[]}
    review=engineering_acceptance(run,declared,[missing])
    assert review['status']=='failed' and review['product_status']=='incomplete_product'


def coverage_plan(description, spec, steps, unknown=()):
    import json
    from domain_packs.mechanical.scope_coverage import declared_scope, route_coverage
    declared=declared_scope({'description':description,'source_specifications':[{'spec':spec}]})
    coverage=route_coverage(declared,steps)
    coverage.update(declared_text=declared['text'],inferred_features=[],unknown_scope=list(unknown))
    ops=[{'operation_id':f'op{i}','route_id':'R1','part_id':'P1','route_step_index':i,'route_scope':coverage} for i in range(len(steps))]
    states=[{'state_id':'s0','part_id':'P1','external_supply':True},{'state_id':'s1','part_id':'P1'}]
    run={'operations':{json.dumps(['P1','R1',f'op{i}']):{'result':{'status':'calculated'}} for i in range(len(steps))},
         'material_plan':{'states':states},'numerical_completeness':{'status':'complete_for_declared_boundary'}}
    return {'process_engineering':{'operations':ops},'states':states},run


def test_coverage_proposal_lists_declared_and_unknown_scope():
    from flowline_contract import propose_product_coverage
    plan_input,run=coverage_plan('Machined aluminum cooling plate body','6061-T6',['laser cut outline','CNC mill channels','deburr'],
                                 unknown=['geometric features from BOM, drawing or CAD'])
    proposal=propose_product_coverage(plan_input,run)
    found={r['requirement']:r for r in proposal['requirements']}
    assert found['machined features']['status']=='supported' and found['T6']['status']=='unresolved'
    assert found['geometric features from BOM, drawing or CAD']['status']=='unknown'
    assert proposal['scope_review']=='proposed'


def test_coverage_proposal_is_not_complete_until_reviewed():
    from flowline_contract import propose_product_coverage, engineering_acceptance
    plan_input,run=coverage_plan('Flange Bolt M10 x 1.25','42CrMo4 quenched and tempered as incoming stock condition',
                                 ['cold head flange','roll thread'])
    proposal=propose_product_coverage(plan_input,run)
    assert engineering_acceptance(run,proposal)['product_status']=='incomplete_product'
    assert engineering_acceptance(run,dict(proposal,scope_review='complete'))['product_status']=='complete_for_declared_scope'
