"""Shared flowline envelopes; numerical work remains in Step 4.

Contracts are declarative, not executable expressions. See MANUFACTURING_SYSTEMS_ENGINEER.txt.
"""
from copy import deepcopy
import hashlib
import json

VERSION = 'giga-flowline-1'
BASIS = 'total_for_selection'
QUANTITY_STATUSES = {'calculated', 'conditional_estimate', 'provisional_estimate'}
ADDITIVE = ('additions', 'scrap', 'reusable_remnants', 'losses', 'rejected_outputs',
            'consumables', 'energy', 'processing_time', 'accumulation')
MATERIAL = {'outgoing_state', 'required_inputs', 'additions', 'scrap',
            'reusable_remnants', 'losses', 'rejected_outputs'}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(name + ' requires nonempty text')
    return value


def usable(record):
    return record.get('status') in QUANTITY_STATUSES and isinstance(record.get('quantity'), dict)


def validate_contract(spec, operation, states):
    """Require explicit state mapping and quantity basis; never infer physics."""
    for name in ('part_id', 'route_id', 'operation_id'):
        if spec.get(name) != operation['source'][name]:
            raise ValueError('Operation contract identity mismatch: ' + name)
    for field, ports in (('input_bindings', operation['input_states']), ('target_bindings', operation['output_states'])):
        bindings = spec.get(field, {})
        if set(bindings) != set(ports):
            raise ValueError(field + ' must identify every selected state port exactly once')
        names = set()
        for state_id, binding in bindings.items():
            parameter = text(binding.get('parameter'), 'state parameter')
            text(binding.get('unit'), 'state unit')
            if field == 'target_bindings' and parameter in names:
                raise ValueError('Target parameter names must be unique across output ports')
            names.add(parameter)
            if (states[state_id].get('quantity_basis') or {}).get('basis') != BASIS:
                raise ValueError('State quantity basis must be ' + BASIS)
    request = spec.get('request', {})
    for name in ('incoming_material_states', 'target_output'):
        if name in request:
            raise ValueError(name + ' is owned by the flowline state adapter')
    override = request.get('operation_context', {})
    for name in ('part_id', 'route_id', 'operation_id'):
        if name in override and override[name] != spec[name]:
            raise ValueError('Cannot override operation identity')
    for name in ('part_name', 'requirements'):
        original=operation['source'].get(name)
        if original not in (None, {}, '') and name in override and override[name]!=original:
            raise ValueError('Cannot override known BOM '+name+'; keep scenarios separate from source requirements')
    for entry in request.get('result_contract', []):
        category = entry.get('category')
        if entry.get('applicability', 'required') != 'required':
            continue
        if category in MATERIAL or category in ADDITIVE:
            if entry.get('quantity_basis') != BASIS:
                raise ValueError('Flowline quantities must explicitly use total_for_selection, not per-piece totals')
            text(entry.get('stream_id'), 'result stream_id')
        if category in {'outgoing_state', 'required_inputs'}:
            ports = operation['output_states'] if category == 'outgoing_state' else operation['input_states']
            if entry.get('state_id') not in ports:
                raise ValueError('Result state_id does not belong to selected operation port')
        if entry.get('accounting_id'):
            scope = text(entry.get('accounting_scope'), 'shared accounting_scope')
            if scope not in {'single_operation', 'whole_selected_batch'}:
                raise ValueError('Accounting scope must be single_operation or whole_selected_batch')
            owner = text(entry.get('owner_operation_key'), 'shared accounting owner_operation_key')
            if scope == 'single_operation' and owner != operation['operation_key']:
                raise ValueError('Single-operation consumption must belong to this operation')
    return deepcopy(spec)


def choose_scenario(result, requested=None):
    choices = result.get('scenarios', [])
    if requested is not None:
        matches = [s for s in choices if s.get('scenario_id') == requested]
        return matches[0] if len(matches) == 1 else None
    return choices[0] if len(choices) == 1 else None


def planned_operations(plan_input):
    return (plan_input.get('process_engineering') or {}).get('operations') or plan_input.get('operations') or []

PROPOSAL_STATUS='automatic_proposal_requires_review'
COVERAGE_STATUS={'covered':'supported','uncertain':'uncertain','missing':'missing','unresolved':'unresolved'}

def propose_product_coverage(plan_input, scenario):
    keys={json.loads(k)[2]:k for k in scenario.get('operations',{}) if k.startswith('[')}
    ops=[o for o in planned_operations(plan_input) if o.get('operation_id') in keys]
    states=plan_input.get('states',[])
    requirements=[];unknown=[];sources=[]
    for route_id,scope in {o['route_id']:o['route_scope'] for o in ops if o.get('route_scope')}.items():
        route_ops=[o for o in ops if o['route_id']==route_id]
        part=route_ops[0].get('part_id')
        sources.append({'route_id':route_id,'bom_text':scope.get('declared_text')})
        declared_names=set()
        for item in scope.get('requirements',[]):
            declared_names.add(item['requirement'].replace(' ','_'))
            covering=sorted(keys[o['operation_id']] for o in route_ops if o.get('route_step_index') in item.get('covered_by_steps',[]))
            entry=dict(kind=item['kind'],requirement=item['requirement'],status=COVERAGE_STATUS[item['status']],basis='declared',
                       evidence={'source':'BOM row text','quote':scope.get('declared_text'),'scope_check':item['reason']},operation_keys=covering)
            if entry['status']=='supported' and not covering:
                entry['state_ids']=[s['state_id'] for s in states if s.get('part_id')==part and s.get('external_supply')]
                if item['kind']=='feature' or not entry['state_ids']:entry['status']='unresolved'
            requirements.append(entry)
        for feature in scope.get('inferred_features',[]):
            if str(feature.get('feature')) in declared_names:continue
            requirements.append(dict(kind='feature',requirement=f"{feature.get('feature')} ({feature.get('kind')})",
                status='inferred_unverified',basis='inferred',operation_keys=[],
                evidence={'source':'stage 2 description inference','reason':feature.get('reason'),'likelihood':feature.get('likelihood')}))
        for gap in scope.get('unknown_scope',[]):
            unknown.append(gap)
            requirements.append(dict(kind='feature',requirement=gap,status='unknown',basis='unknown',operation_keys=[],
                evidence={'source':'stage 2 missing requirements'}))
    return {'scope_review':'proposed','proposal_status':PROPOSAL_STATUS,
            'scope_evidence':{'source':'Automatic proposal from BOM row text, stage 2 scope check and the selected operations','routes':sources},
            'requirements':requirements,'unknown_scope':unknown,
            'limitation':'Lists stated, inferred and unknown scope; it cannot prove every feature and material state was captured. '
                         'A reviewer confirms it by setting scope_review to complete.'}

def engineering_acceptance(scenario, coverage=None, route_scope=None):
    """Independent scope gate; conservation is not proof of product manufacture.

    A coverage declaration must enumerate features AND material states, identify
    selected operations/states, and retain supporting evidence. The service checks
    that contract; it cannot certify an exhaustive feature list from arbitrary prose.
    Absence of such a review is deliberately incomplete, never complete-product.
    """
    coverage=coverage or {}
    failures=[];gaps=[]
    for scope in route_scope or []:
        for item in scope.get('requirements',[]):
            label=item['kind'].replace('_',' ')+' '+item['requirement']+(' ("'+item['stated_as']+'")' if item.get('stated_as') else '')
            if item['status']=='missing':failures.append('Selected route omits declared '+label)
            elif item['status'] in {'uncertain','unresolved'}:gaps.append('Selected route: '+label+' '+item['status']+' ('+item.get('reason','')+')')
        for step in scope.get('out_of_scope_steps',[]):
            failures.append('Selected route performs excluded work: '+step['step']+' ('+step['reason']+')')
    operations=scenario.get('operations',{})
    states={s['state_id'] for s in scenario.get('material_plan',{}).get('states',[])}
    checks=coverage.get('requirements',[])
    if coverage.get('proposal_status')==PROPOSAL_STATUS and coverage.get('scope_review')!='complete':
        gaps.append('Coverage is an automatic proposal; a reviewer must confirm it lists every feature and material state')
    elif not coverage.get('scope_evidence') or coverage.get('scope_review')!='complete':
        gaps.append('Complete feature and material-state coverage review is absent')
    for kind in ('feature','material_state'):
        if not any(c.get('kind')==kind for c in checks):gaps.append('Missing '+kind+' coverage')
    for check in checks:
        name=check.get('requirement','unnamed requirement')
        if check.get('status') in {'missing','contradicted','failed'}:
            failures.append(name+': '+check['status']);continue
        refs=check.get('operation_keys',[]);state_refs=check.get('state_ids',[])
        if (check.get('status')!='supported' or not check.get('evidence') or not (refs or state_refs)
            or any(r not in operations for r in refs) or any(r not in states for r in state_refs)):
            gaps.append(name+': coverage or selected-route evidence unresolved')
    for key,execution in operations.items():
        result=execution.get('result',{})
        if result.get('error') or result.get('status') in {'failed','engineering_failed'}:
            failures.append(key+': '+str(result.get('error') or result['status']))
        for op in result.get('step4_result',{}).get('operations',[]):
            selection=op.get('machine_selection',{})
            if selection.get('status')=='unresolved' and any(t.get('status')=='rejected_not_equipment' for t in selection.get('trials',[])):
                failures.append(key+': selected entity rejected as manufacturing equipment')
            for outcome in op.get('scenarios',[]):
                if any(r.get('status') in {'invalid_inputs','failed','validation_failed'} for r in outcome.get('results',[])):
                    failures.append(key+': engineering calculation failure')
        if result.get('status')=='partial':gaps.append(key+': operation remains partial')
    gaps.extend(scenario.get('unresolved',[]))
    if scenario.get('numerical_completeness',{}).get('status')!='complete_for_declared_boundary':
        gaps.append('Numerical completeness not established')
    status='failed' if failures else 'unresolved' if gaps else 'supported_for_declared_scope'
    return dict(status=status,product_status='complete_for_declared_scope' if status=='supported_for_declared_scope' else 'incomplete_product',
        failures=list(dict.fromkeys(failures)),unresolved=list(dict.fromkeys(gaps)),coverage=deepcopy(coverage),
        acceptance_verified=False,
        limitation='Scope declarations and conditional simulations do not verify physical product acceptance.')


WEAK_ORIGINS = ('assumption', 'provisional', 'provisional_formula')


def calculation_records(run):
    for execution in run.get('operations', {}).values():
        for op in execution.get('result', {}).get('step4_result', {}).get('operations', []):
            for outcome in op.get('scenarios', []):
                yield from outcome.get('results', [])


def result_status(run):
    origins = {}
    assumptions = []
    for record in calculation_records(run):
        for value in (record.get('parameters') or {}).values():
            if isinstance(value, dict) and value.get('origin'):
                origins[value['origin']] = origins.get(value['origin'], 0) + 1
        if record.get('model_status') == 'provisional':
            origins['provisional_formula'] = origins.get('provisional_formula', 0) + 1
        assumptions += [a.get('parameter') or a.get('condition') for a in record.get('assumptions') or []
                        if isinstance(a, dict) and (a.get('parameter') or a.get('condition'))]
    weak = sum(origins.get(o, 0) for o in WEAK_ORIGINS)
    review = run.get('engineering_acceptance') or {}
    coverage = review.get('coverage') or {}
    status = dict(
        numerical=(run.get('numerical_completeness') or {}).get('status', 'not_assessed'),
        engineering_acceptance=review.get('status', 'not_assessed'),
        product_coverage=dict(status=run.get('product_status', 'not_assessed'),
                              review=coverage.get('scope_review', 'absent'), source=run.get('product_coverage_source')),
        machine_suitability=(run.get('machine_suitability') or {}).get('overall', 'not_assessed'),
        evidence_quality=dict(status='no_inputs' if not origins else 'sourced_or_provided' if not weak else 'includes_assumed_or_provisional',
                              input_origins=dict(sorted(origins.items()))),
        assumptions=dict(status='none' if not assumptions else 'stated', parameters=sorted(set(assumptions))))
    complete = (status['engineering_acceptance'] == 'supported_for_declared_scope'
                and status['product_coverage']['status'] == 'complete_for_declared_scope'
                and status['numerical'] == 'complete_for_declared_boundary'
                and status['machine_suitability'] in ('supported', 'not_required'))
    limits = []
    if status['engineering_acceptance'] != 'supported_for_declared_scope':
        limits.append('Engineering acceptance is ' + status['engineering_acceptance'] + '; numbers are not a complete-product result')
    if status['product_coverage']['status'] != 'complete_for_declared_scope':
        limits.append('Product coverage is incomplete; energy and material totals are subtotals')
    if status['numerical'] != 'complete_for_declared_boundary':
        limits.append('Numerical completeness not established')
    if status['machine_suitability'] not in ('supported', 'not_required'):
        limits.append('Machine suitability is ' + status['machine_suitability'] + ', not confirmed')
    if weak:
        limits.append(f'{weak} calculation inputs are assumed or provisional, not sourced')
    if assumptions:
        limits.append('Results depend on stated assumptions: ' + ', '.join(sorted(set(assumptions))))
    status.update(complete_product_result=complete,
                  headline=('Complete for the declared scope' if complete else
                            'Not a complete-product result: ' + (limits[0] if limits else 'see limitations')),
                  limitations=limits)
    return status


def operation_contract(op, input_id, output_id):
    ident = op['operation_id']
    owner = json.dumps([op['part_id'], op['route_id'], ident], separators=(',', ':'))
    boundary = {'same_material_boundary_and_run': 'Conditional single-material operation boundary on total_for_selection basis.',
                'acceptance_is_mass_based': 'Only mass acceptance is requested; no count-to-mass yield conversion.',
                'retention_precedes_acceptance': 'Material removed before acceptance stays separate from rejected output.'}
    requests = [dict(id='backward', model='operation_backward_mass_demand', bindings={'accepted_mass': 'target.mass'},
                     rationale='Gross material demand only if retention and acceptance are supported.', condition_assumptions=dict(boundary)),
                dict(id='material', model='operation_forward_material', bindings={'input_mass': 'incoming.' + input_id + '.mass'},
                     rationale='Each mass destination accounted separately; no zero waste or full acceptance presumed.',
                     condition_assumptions=dict(boundary, disjoint_mass_destinations='Scrap, remnants, losses and rejects do not overlap.')),
                dict(id='time', model='batch_time', bindings={}, rationale='Cycle time, batches and setup only if supported.', condition_assumptions={}),
                dict(id='energy', model='rated_power_scenario', bindings={'duration': '@time.duration'},
                     rationale='Sourced rated input power of the selected configuration with a supported load factor.', condition_assumptions={})]
    entries = []

    def entry(name, category, binding, unit='kg', owned=True, **extra):
        row = dict(id=name, category=category, meaning=category.replace('_', ' ') + ' for ' + str(op.get('name') or ident),
                   binding=binding, unit=unit, quantity_basis=BASIS, stream_id=ident + ':' + name, **extra)
        if owned:
            row.update(accounting_id=ident + ':' + name, accounting_scope='single_operation', owner_operation_key=owner)
        entries.append(row)
    entry('required_feed', 'required_inputs', '@backward.required_material_mass', state_id=input_id)
    entry('accepted', 'outgoing_state', '@material.accepted_mass', owned=False, state_id=output_id, target_parameter='mass')
    for name, category, field in (('additions', 'additions', 'addition_mass'), ('scrap', 'scrap', 'scrap_mass'),
                                  ('remnants', 'reusable_remnants', 'remnant_mass'), ('losses', 'losses', 'loss_mass'),
                                  ('rejects', 'rejected_outputs', 'rejected_mass'), ('accumulation', 'accumulation', 'accumulation_mass')):
        entry(name, category, '@material.' + field)
    entry('retention', 'material_retention', '@material.material_retention', '1', owned=False)
    entry('acceptance', 'acceptance_yield', '@material.acceptance_yield_mass', '1', owned=False, yield_basis='mass')
    entry('time', 'processing_time', '@time.duration', 's')
    entry('energy', 'energy', '@energy.input_energy', 'kWh')
    entries.append(dict(id='consumables', category='consumables', applicability='unknown',
                        meaning='Consumables are not identified; unresolved, not zero'))
    return dict(part_id=op['part_id'], route_id=op['route_id'], operation_id=ident,
                input_bindings={input_id: dict(parameter='mass', unit='kg')},
                target_bindings={output_id: dict(parameter='mass', unit='kg')},
                request=dict(operation_context=dict(parameters={}, conditions={}, calculation_requests=requests,
                    assumptions=['Every yield, removed-stream, time and energy value is missing until supplied, sourced or supported by a stated scenario.']),
                    result_contract=entries))


def dependency_order(chain):
    ids = [o['operation_id'] for o in chain]
    needs = {o['operation_id']: {d for d in (o.get('dependencies') or []) if d in ids} for o in chain}
    ordered, done, pending = [], set(), list(chain)
    while pending:
        ready = next((o for o in pending if needs[o['operation_id']] <= done), None)
        if ready is None:
            return chain, {'basis': 'source step order', 'reordered': False, 'loop': sorted(o['operation_id'] for o in pending)}
        ordered.append(ready); done.add(ready['operation_id']); pending.remove(ready)
    return ordered, {'basis': 'stated dependencies, then source step order', 'reordered': ordered != chain, 'loop': []}


def flowline_document(operations, components, selected_routes, batch_id, quantities=None):
    by_id = {c['component_id']: c for c in components}
    ops, states, flows, contracts, demands, bases, order = [], [], [], [], [], [], {}
    for part, route in selected_routes.items():
        chain = sorted((o for o in operations if o['part_id'] == part and o['route_id'] == route),
                       key=lambda o: (o.get('route_step_index') or 0, o.get('subsequence') or 0))
        if not chain:
            raise ValueError('Selected route has no operations: ' + part + ' / ' + route)
        chain, order[route] = dependency_order(chain)
        component = by_id.get(part) or {}
        material = (component.get('interpretation') or {}).get('effective_material') or (chain[0].get('requirements') or {}).get('material')
        ids = [route + ':state:' + str(i) for i in range(len(chain) + 1)]
        states += [dict(state_id=s, part_id=part, material=material, quantity_basis=dict(unit='kg', basis=BASIS), external_supply=i == 0,
                        provenance={'basis': 'Serial material stream in source step order (inferred)'}) for i, s in enumerate(ids)]
        for i, op in enumerate(chain):
            op = dict(op, name=op.get('name') or op.get('process_name'), route_selection='selected',
                      source_dependencies=op.get('dependencies'), dependencies=[chain[i - 1]['operation_id']] if i else [])
            ops.append(op)
            flows.append(dict(**{k: op[k] for k in ('part_id', 'route_id', 'operation_id')}, inputs=[ids[i]], outputs=[ids[i + 1]],
                              kind='transform', basis='inferred',
                              provenance={'source_operation': op['operation_id'], 'basis': 'Serial material continuity in source step order'},
                              unresolved=['No operation yield, scrap, reject rate or starting blank mass supplied in the BOM.']))
            contracts.append(operation_contract(op, ids[i], ids[i + 1]))
        mass = component.get('retained_mass_kg')
        mass = float(mass) if mass not in (None, '') else None
        stated = component.get('quantity_as_stated')
        source = 'user' if part in (quantities or {}) else 'bom'
        count = (quantities or {}).get(part, stated)
        try:
            count = float(count) if count not in (None, '') else None
        except (TypeError, ValueError):
            count = None
        status = ('missing_quantity' if count is None else 'missing_retained_mass' if mass is None else source + '_quantity')
        demands.append(dict(state_id=ids[-1], quantity={'value': count * mass, 'unit': 'kg'} if count is not None and mass is not None else None))
        bases.append(dict(part_id=part, part=component.get('description'), quantity={'value': count, 'unit': 'piece'} if count is not None else None,
                          retained_mass_kg=mass, status=status, bom_quantity_as_stated=stated))
    missing = [dict(part_id=b['part_id'], part=b['part']) for b in bases if b['status'] == 'missing_quantity']
    return dict(schema_version=VERSION, batch_id=batch_id,
                planner_input=dict(process_engineering=dict(operations=ops), states=states, operation_flows=flows,
                                   selected_routes=dict(selected_routes), final_demands=demands, final_demand_basis=bases),
                operation_contracts=contracts, scenarios=[dict(scenario_id='selected', selection_id='selected')],
                operation_order=order,
                missing_quantity=missing,
                limitations=(['Missing quantity for: ' + ', '.join(str(m['part'] or m['part_id']) for m in missing) + '; their demand is unknown.'] if missing else [])
                            + ['Final demand is the stated or passed quantity times the stated retained mass per part.',
                             'Each part is one serial material stream in the order its stated dependencies require (source step order breaks ties); parallel branches and assembly joins between parts are not modelled here.',
                             'Contracts carry no yields, times or powers; those come from evidence or remain missing, and totals stay partial.'])
