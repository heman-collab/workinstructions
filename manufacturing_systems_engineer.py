"""Coordinate selected flowlines, not process decomposition or physical formulas.

5A backward planning -> single-operation simulations -> scoped demand feedback ->
forward state allocation -> non-overlapping batch/part ledgers. Offline by default.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path

from route_state_planner import RouteStatePlanner, key
from universal_operation_agent import UniversalOperationAgent
from engineering_calculation_engine import FlowQuantityCalculator, validate_quantity_target, solve
from engineering_models import REGISTRY
from engineering_evidence import identity
from flowline_contract import (VERSION, BASIS, ADDITIVE, fingerprint, text, usable,
                               validate_contract, choose_scenario, engineering_acceptance, result_status,
                               propose_product_coverage, planned_operations)

SUITABILITY_RANK = {'not_required': -1, 'supported': 0, 'conditional': 1, 'insufficient_evidence': 2, 'no_machine': 3}


def machine_suitability_summary(run):
    """Machine and suitability per operation for the final results.

    Overall = the weakest operation, so it never looks better than it is.
    """
    rows = []
    for ident, execution in run.get('operations', {}).items():
        result = execution.get('result', {})
        selection = result.get('machine_selection') or {}
        machine = selection.get('selected')
        hypothetical = bool(machine) and str(machine.get('manufacturer', '')).startswith('Hypothetical')
        status = ('not_required' if selection.get('evaluation_status') == 'machine_not_required' else
                  'no_machine' if not machine else 'insufficient_evidence' if hypothetical else
                  (selection.get('suitability') or {}).get('status') or 'insufficient_evidence')
        rows.append(dict(operation_key=ident, operation=result.get('name'), machine=machine,
            hypothetical_equipment=hypothetical, suitability=status,
            open_checks=[c['requirement'] for c in selection.get('unresolved_compatibility_checks', [])],
            selection_reason=selection.get('reason'),
            candidates_evaluated=selection.get('eligible_candidates_evaluated')))
    # steps that need no machine don't count
    needed = [r['suitability'] for r in rows if r['suitability'] != 'not_required']
    overall = max(needed, key=SUITABILITY_RANK.get) if needed else 'not_required'
    return dict(overall=overall, operations=rows,
        meaning=dict(supported='Every requirement backed by configuration-specific evidence',
            conditional='Nothing rules the machine out; open checks are not confirmed',
            insufficient_evidence='No source supports a machine for this operation (or hypothetical equipment)',
            no_machine='No machine selected', not_required='Step needs no machine'),
        limitation='Results calculated with conditional or insufficient-evidence machines are estimates, not confirmed machine suitability.')


def suitability_line(name, selection):
    machine = selection.get('selected') or {}
    label = ' '.join(str(machine.get(k)) for k in ('manufacturer', 'model') if machine.get(k)) or 'no machine'
    status = (selection.get('suitability') or {}).get('status', 'unresolved').replace('_', ' ')
    open_checks = ', '.join(c['requirement'] for c in selection.get('unresolved_compatibility_checks', []))
    return 'Machine/tool compatibility unresolved: ' + (name or 'operation') + ': machine suitability ' + status + ' (' + label + (('; open: ' + open_checks) if open_checks else '') + ')'


class ManufacturingSystemsEngineer:
    def __init__(self, folder, operator=None, planner=None, discovery=None, max_iterations=2,
                 max_families=2):
        if not 1 <= max_iterations <= 4 or not 1 <= max_families <= 4:
            raise ValueError('Iterations must be 1..4 and families per operation 1..4')
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.operator = operator or UniversalOperationAgent(self.folder / 'operator')
        self.planner = planner or RouteStatePlanner()
        self.discovery = discovery
        # Reuse the same discovery service for initial candidates and Step 4
        # reselection. Explicit caller engine budgets (including offline zero)
        # remain intact; the default operator enables bounded reselection online.
        if discovery is not None and getattr(self.operator,'engine',None) is not None:
            if self.operator.engine.discovery is None:self.operator.engine.discovery=discovery
            if operator is None:self.operator.engine.max_reselections=2
        self.max_iterations = max_iterations
        self.max_families = max_families
        self.quantities = FlowQuantityCalculator()
        self.cache = {}
        self.discovery_cache = {}

    def run(self, document):
        source = deepcopy(document)
        text(source.get('batch_id'), 'batch_id')
        plan_input = source.get('planner_input')
        if not isinstance(plan_input, dict):
            raise ValueError('planner_input must contain the existing route/state input document')
        initial = self.planner.plan(plan_input)
        if len(initial['operation_catalog']) > 256:
            raise ValueError('At most 256 operations per bounded flowline run')
        specs = {}
        for spec in source.get('operation_contracts', []):
            ident = key(spec)
            if ident in specs:
                raise ValueError('Duplicate operation contract: ' + ident)
            specs[ident] = spec
        selections = {s['selection_id']: s for s in initial['selections']}
        scenarios = source.get('scenarios') or [dict(scenario_id=s, selection_id=s) for s in selections]
        if not 1 <= len(scenarios) <= 8 or len({s['scenario_id'] for s in scenarios}) != len(scenarios):
            raise ValueError('Provide 1..8 uniquely identified flowline scenarios')
        runs = []
        for scenario in scenarios:
            text(scenario.get('scenario_id'), 'scenario_id')
            if scenario['selection_id'] not in selections:
                raise ValueError('Unknown planner selection')
            runs.append(self._run_scenario(plan_input, specs, scenario, source['batch_id'],
                scenario.get('contextual_scenario_policy', source.get('contextual_scenario_policy', {}))))
            run=runs[-1]
            # Coverage is scenario/route-specific; never borrow it from an alternative.
            routes={json.loads(key)[1] for key in run.get('operations',{}) if key.startswith('[')}
            scopes={o['route_id']:o['route_scope'] for o in planned_operations(plan_input)
                    if o.get('route_scope') and o.get('route_id') in routes}
            declared=scenario.get('product_coverage',source.get('product_coverage'))
            run['product_coverage_proposal']=propose_product_coverage(plan_input,run)
            review=(engineering_acceptance(run,declared,list(scopes.values())) if declared is not None
                    else engineering_acceptance(run,run['product_coverage_proposal'],list(scopes.values())))
            run['product_coverage_source']='caller_declaration' if declared is not None else 'automatic_proposal'
            run['engineering_acceptance']=review
            run['machine_suitability']=machine_suitability_summary(run)
            run['engineering_status']=review['status']
            run['product_status']=review['product_status']
            run['complete_product_energy']=(deepcopy(run['aggregates']['batch'].get('energy'))
                if review['product_status']=='complete_for_declared_scope' else None)
            if review['status']!='supported_for_declared_scope':run['status']='partial'
            run['result_status']=result_status(run)
            if not run['result_status']['complete_product_result']:run['complete_product_energy']=None
        result = dict(schema_version=VERSION, batch_id=source['batch_id'], source_sha256=fingerprint(source),
            status='partial' if any(s['status'] == 'partial' for s in runs) else 'simulated_for_declared_contracts',
            input_snapshot=source, scenarios=runs, route_alternatives=initial['route_alternatives'],
            scope='Selected material flow and declared operation resources; no scheduling or process decomposition.',
            ownership=dict(flowline='manufacturing_systems_engineer.py', demand='route_state_planner.py',
                operation='universal_operation_agent.py', mathematics='engineering_calculation_engine.py'),
            limitations=['Scenario totals are separate and must never be summed.',
                'External supply represents virtual procurement, not verified inventory.',
                'A partial total is a known subtotal, never a whole-batch estimate.',
                'Machine compatibility and missing applicability remain separate from numerical conservation.'])
        result['engineering_status']=('failed' if any(s['engineering_status']=='failed' for s in runs) else
            'unresolved' if any(s['engineering_status']=='unresolved' for s in runs) else 'supported_for_declared_scope')
        result['product_status']='incomplete_product' if any(s['product_status']=='incomplete_product' for s in runs) else 'complete_for_declared_scope'
        result['machine_suitability']=max((s['machine_suitability']['overall'] for s in runs),key=SUITABILITY_RANK.get)
        result['result_status']={s['scenario_id']:s['result_status'] for s in runs}
        result['limitations']+=list(dict.fromkeys(l for s in runs for l in s['result_status']['limitations']))
        (self.folder / 'flowline_result.json').write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        return result

    def _calc(self, operation, quantities, unit, audit, purpose):
        value = self.quantities.calculate(operation, quantities, unit)
        audit.append(dict(purpose=purpose, **value))
        return value['quantity']

    @staticmethod
    def _selection(plan, selection_id):
        return next(s for s in plan['selections'] if s['selection_id'] == selection_id)

    def _discover(self, operation):
        op = operation['source']
        signature = fingerprint({k: op.get(k) for k in ('part_id', 'route_id', 'operation_id', 'name',
            'equipment_families', 'requirements', 'rationale')})
        if signature in self.discovery_cache:
            return deepcopy(self.discovery_cache[signature])
        record = dict(status='disabled' if self.discovery is None else 'unresolved', families=[], candidates=[])
        if self.discovery:
            for family in op.get('equipment_families', [])[:self.max_families]:
                try:
                    search_family=deepcopy(family)
                    search_family['candidate_limit']=5
                    found = self.discovery.family(op, search_family)
                    record['families'].append(found)
                    for candidate in found.get('candidates', []):
                        record['candidates'].append(dict(deepcopy(candidate), equipment_family=deepcopy(family),
                            _source_evidence_directory=str((self.discovery.folder / 'sources').resolve())))
                except Exception as exc:
                    record['families'].append(dict(status='failed', error=str(exc), equipment_family=deepcopy(family)))
            record['status'] = 'candidates' if record['candidates'] else 'unresolved'
            if not op.get('equipment_families'):
                record['gap'] = 'No equipment family supplied by the existing route/operation contract'
            if len(op.get('equipment_families', [])) > self.max_families:
                record['gap'] = 'Additional equipment families exceed the bounded discovery budget'
        self.discovery_cache[signature] = deepcopy(record)
        return record

    def _request(self, operation, spec, demand, state_index, incoming, audit, discovered, scenario):
        request = deepcopy(spec.get('request', {}))
        op = deepcopy(operation['source'])
        op.update(request.pop('operation_context', {}))
        op.setdefault('name', op.get('process_name'))
        prior = operation.get('transfer', {}).get('operator_feedback', {}).get(scenario['selection_id'])
        if prior:
            op.setdefault('product_state', {})['prior_flowline_feedback'] = {
                name:deepcopy(prior.get(name)) for name in ('material_retention', 'acceptance_yield', 'machine_constraints', 'machine_selection')}
        for field in ('part_id', 'route_id', 'operation_id'):
            op[field] = operation['source'][field]
        op['candidate_machines'] = op.get('candidate_machines', []) + deepcopy(discovered['candidates'])
        selected = scenario.get('operation_scenarios', {}).get(operation['operation_key'])
        # Explicit caller scenarios remain isolated inside each flowline selection.
        if selected is not None and op.get('scenarios'):
            op['scenarios'] = [s for s in op['scenarios'] if s['id'] == selected]
            if not op['scenarios']:
                raise ValueError('Requested operation scenario is not supplied: ' + selected)
        request['operation_context'] = op
        request['incoming_material_states'] = []
        for sid, binding in spec['input_bindings'].items():
            state = deepcopy(state_index[sid])
            state['parameters'] = deepcopy(state.get('parameters', {}))
            supplied = incoming.get(sid)
            if supplied and supplied.get('state'):
                state['carried_state'] = deepcopy(supplied['state'])
                # A produced state may only carry achieved properties. Its declared
                # target geometry must not become a fabricated actual measurement.
                state['declared_requirements'] = deepcopy(state.get('parameters', {}))
                state['parameters'] = deepcopy(supplied['state'].get('parameters', {}))
            state['parameters'].pop(binding['parameter'], None)
            if supplied and supplied.get('quantity') is not None:
                q = self._calc('identity', [supplied['quantity']], binding['unit'], audit, 'input:' + sid)
                state['parameters'][binding['parameter']] = dict(q, source='Manufacturing Systems Engineer allocated flow',
                    quantity_basis=BASIS, provenance=deepcopy(supplied.get('provenance')),
                    conditional=bool(supplied.get('conditional')))
            state['flowline_availability'] = deepcopy(supplied)
            request['incoming_material_states'].append(state)
        target = dict(state_id=operation['output_states'][0] if len(operation['output_states']) == 1 else None,
            states=[deepcopy(state_index[s]) for s in operation['output_states']], parameters={}, quantity_basis=BASIS)
        for sid, binding in spec['target_bindings'].items():
            q = demand['outputs'][sid].get('quantity')
            if q is not None and demand['outputs'][sid]['status'] == 'resolved':
                target['parameters'][binding['parameter']] = dict(self._calc('identity', [q], binding['unit'], audit,
                    'target:' + sid), source='5A exact selected demand', quantity_basis=BASIS, state_id=sid)
        request['target_output'] = target
        request['coordinator_context'] = dict(program='manufacturing_systems_engineer.py', selection_id=scenario['selection_id'],
            scenario_id=scenario['scenario_id'], operation_key=operation['operation_key'], quantity_basis=BASIS)
        return request

    def _simulate(self, request, scenario_choice):
        signature = fingerprint(request)
        if signature not in self.cache:
            try:
                result = self.operator.simulate(request)
                result['handoff'] = dict(result.get('handoff', {}), recipient='Manufacturing Systems Engineer',
                    connection_status='connected_via_manufacturing_systems_engineer.py', direct_planner_write=False)
            except Exception as exc:
                result = dict(status='partial', error=str(exc), scenarios=[])
            self.cache[signature] = deepcopy(result)
        result = deepcopy(self.cache[signature])
        selected = choose_scenario(result, scenario_choice)
        return dict(request_sha256=signature, result=result, selected_scenario=selected,
            scenario_selection_status='selected' if selected else 'unresolved_choose_one_operation_scenario')

    def _feedback(self, operation, demand, execution, scenario, audit):
        outcome = execution['selected_scenario']
        if not outcome:
            return None
        inputs = {}
        records = outcome['categories'].get('required_inputs', [])
        provenance = {}
        for sid in operation['input_states']:
            mapped = [r for r in records if r.get('contract', {}).get('state_id') == sid]
            if len(mapped) != 1 or not usable(mapped[0]):
                return None
            inputs[sid] = deepcopy(mapped[0]['quantity'])
            provenance[sid] = deepcopy(mapped[0].get('provenance'))
        outputs = {}
        for sid, value in demand['outputs'].items():
            if value['status'] not in {'resolved', 'not_required'}:
                return None
            outputs[sid] = deepcopy(value.get('quantity'))
        return dict(selection_id=scenario['selection_id'], quantity_basis=BASIS, output_demands=outputs,
            required_inputs=inputs, provenance=dict(program='universal_operation_agent.py',
                coordinator='manufacturing_systems_engineer.py', request_sha256=execution['request_sha256'],
                scenario_id=outcome['scenario_id'], requirements=provenance),
            material_retention=deepcopy(outcome['categories'].get('material_retention', [])),
            acceptance_yield=deepcopy(outcome['categories'].get('acceptance_yield', [])),
            machine_constraints=deepcopy(outcome.get('machine_compatibility', {})),
            machine_selection=deepcopy(execution['result'].get('machine_selection')),
            assumptions=deepcopy(outcome.get('assumptions', [])))

    @staticmethod
    def _feedback_signature(feedback):
        if not feedback:
            return None
        # Trace text can grow each pass; convergence uses physical quantities, not audit IDs.
        def quantity(q):
            return {k: q[k] for k in ('value', 'range', 'unit') if k in q} if q else None
        return fingerprint(dict(inputs={k: quantity(v) for k, v in feedback['required_inputs'].items()},
            outputs={k: quantity(v) for k, v in feedback['output_demands'].items()},
            machine=(feedback.get('machine_selection') or {}).get('selected'),
            machine_constraints=feedback.get('machine_constraints'),
            retention=[quantity(r.get('quantity')) for r in feedback.get('material_retention', [])],
            acceptance=[dict(quantity=quantity(r.get('quantity')),basis=r.get('contract', {}).get('yield_basis'))
                        for r in feedback.get('acceptance_yield', [])]))

    def _run_scenario(self, plan_input, specs, scenario, batch_id, contextual_policy=None):
        working = deepcopy(plan_input)
        selection_id = scenario['selection_id']
        audit, history, feedback_signatures = [], [], {}
        discoveries = {}
        contextual = {}
        plan = self._selection(self.planner.plan(working), selection_id)
        operation_specs = {}
        setup_gaps = []
        states = {s['state_id']: s for s in plan['states']}
        for operation in plan['operations']:
            ident = operation['operation_key']
            if ident not in specs:
                setup_gaps.append('Missing operation contract: ' + ident)
                continue
            try:
                operation_specs[ident] = validate_contract(specs[ident], operation, states)
            except (ValueError, TypeError, KeyError) as exc:
                setup_gaps.append(ident + ': ' + str(exc))
                continue
            discovery_operation = deepcopy(operation)
            discovery_operation['source'].update(specs[ident].get('request', {}).get('operation_context', {}))
            discoveries[ident] = self._discover(discovery_operation)
            if contextual_policy and contextual_policy.get('allow_hypothetical'):
                policy=deepcopy(contextual_policy)
                upstream=[r for k,r in contextual.items() if r.get('status')=='hypothetical_scenario_ready'
                    and any(s in operation['input_states'] for s in operation_specs[k]['target_bindings'])]
                if upstream:
                    # A scalar mass recipe must not invent a fresh incompatible
                    # geometry at every downstream operation.
                    policy['allowed_recipes']=['fractional_mass']
                    policy['upstream_scenario_context']=[dict(geometry=r.get('geometry_check'),
                        conditions=r['proposal']['conditions']) for r in upstream]
                proposed, contextual[ident] = self.operator.engine.contextual_scenario(
                    operation['source'], operation_specs[ident], discoveries[ident]['candidates'], policy)
                # Repair-chosen limit values stay visible in the run's open items.
                for name, choice in ((contextual[ident].get('consistency') or {}).get('limit_driven_values') or {}).items():
                    setup_gaps.append(f"{ident}: {name}={choice['value']} {choice.get('unit') or ''} was chosen by a consistency repair "
                                      f"only to clear a limit ({choice.get('required_range')}); not a plausible estimate")
                operation_specs[ident] = validate_contract(proposed, operation, states)
                (self.folder/'contextual_checkpoint.json').write_text(json.dumps(contextual,indent=2),encoding='utf-8')

        converged = False
        forward = None
        probes = {}
        for iteration in range(1, self.max_iterations + 1):
            changes = []
            # Downstream first exposes exact target demand before probing upstream operations.
            for ident in reversed(plan['topological_order']):
                if ident not in operation_specs:
                    continue
                plan = self._selection(self.planner.plan(working), selection_id)
                operation = next(o for o in plan['operations'] if o['operation_key'] == ident)
                demand = next(d for d in plan['operation_demands'] if d['operation_key'] == ident)
                if demand['status'] == 'not_required':
                    continue
                states = {s['state_id']: s for s in plan['states']}
                incoming = {sid: dict(quantity=v['known_quantity'], provenance=dict(phase='backward_demand_probe',
                    warning='Planned input is not a produced state'), conditional=True) for sid, v in demand['inputs'].items()
                    if v['status'] == 'resolved'}
                try:
                    request = self._request(operation, operation_specs[ident], demand, states, incoming, audit,
                        discoveries[ident], scenario)
                    execution = self._simulate(request, scenario.get('operation_scenarios', {}).get(ident))
                except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                    execution = dict(result=dict(status='partial', error=str(exc), operation_id=operation['source']['operation_id']),
                        selected_scenario=None, scenario_selection_status='input_adaptation_unresolved')
                probes[ident] = execution
                feedback = self._feedback(operation, demand, execution, scenario, audit)
                signature = self._feedback_signature(feedback)
                if feedback:
                    working = self.planner.apply_feedback(working, selection_id, ident, feedback)
                if feedback and signature != feedback_signatures.get(ident):
                    feedback_signatures[ident] = signature
                    changes.append(dict(operation_key=ident, phase='backward_probe', feedback=feedback))
            plan = self._selection(self.planner.plan(working), selection_id)
            forward = self._forward(plan, operation_specs, discoveries, scenario, audit)
            forward_changed = False
            for ident, execution in forward['executions'].items():
                operation = next(o for o in plan['operations'] if o['operation_key'] == ident)
                demand = next(d for d in plan['operation_demands'] if d['operation_key'] == ident)
                feedback = self._feedback(operation, demand, execution, scenario, audit)
                signature = self._feedback_signature(feedback)
                if feedback:
                    working = self.planner.apply_feedback(working, selection_id, ident, feedback)
                if feedback and signature != feedback_signatures.get(ident):
                    feedback_signatures[ident] = signature
                    changes.append(dict(operation_key=ident, phase='forward_execution', feedback=feedback))
                    forward_changed = True
            history.append(dict(iteration=iteration, feedback_changes=changes,
                forward_requires_recalculation=forward_changed, simulated_operations=list(forward['executions'])))
            if not forward_changed:
                converged = True
                break
        unresolved = setup_gaps + list(forward['unresolved'])
        if not converged:
            unresolved.append('Feedback iteration limit reached; forward results precede the pending revised plan')
        final_plan = self._selection(self.planner.plan(working), selection_id)
        if final_plan['status'] == 'partial':
            unresolved.extend('Planner: ' + json.dumps(g, sort_keys=True) for g in final_plan['unresolved'])
        totals = self._aggregate(forward, final_plan, audit)
        if not converged:
            for group in [totals['batch'], *totals['parts'].values(), *totals['operations'].values()]:
                for total in group.values():
                    total['status'] = 'partial'
        unresolved.extend(totals['unresolved'])
        numerical=dict(
            backward_demand=bool(final_plan['external_requirements']) and all(r['status']=='resolved' for r in final_plan['external_requirements']),
            forward_material=bool(forward['executions']) and all(r.get('material_execution_status')=='simulated' for r in forward['executions'].values()),
            final_output=bool(forward['final_output']) and all(r['status']=='simulated' for r in forward['final_output']),
            energy=totals['batch'].get('energy',{}).get('status')=='calculated_subtotal',
            feedback_converged=converged)
        numerical['status']='complete_for_declared_boundary' if all(numerical.values()) else 'partial'
        return dict(scenario_id=scenario['scenario_id'], selection_id=selection_id, batch_id=batch_id,
            status='partial' if unresolved else 'simulated_for_declared_contracts', converged=converged,
            iterations=history, material_plan=final_plan, revised_planner_input=working,
            demand_probes=probes, operations=forward['executions'], state_ledger=forward['state_ledger'],
            remaining_states=forward['remaining_states'],
            final_output=forward['final_output'], raw_material_demand=final_plan['external_requirements'],
            discovery=discoveries, contextual_scenarios=contextual, numerical_completeness=numerical,
            aggregates=totals, quantity_calculations=audit,
            unresolved=list(dict.fromkeys(unresolved)), assumptions=deepcopy(final_plan['assumptions']),
            scheduling_performed=False)

    def _forward(self, plan, specs, discoveries, scenario, audit):
        states = {s['state_id']: s for s in plan['states']}
        demands = {d['operation_key']: d for d in plan['operation_demands']}
        pools, ledger, executions, issues = {}, [], {}, []
        for supply in plan['external_requirements']:
            if supply['status'] == 'resolved' and supply['supply_status'] == 'external_supply':
                pools[supply['state_id']] = dict(quantity=deepcopy(supply['quantity']), conditional=True,
                    provenance=dict(basis='virtual_procurement_at_selected_boundary', state_id=supply['state_id'],
                        demand=deepcopy(supply)))
        operation_by_key = {o['operation_key']: o for o in plan['operations']}
        for ident in plan['topological_order']:
            operation = operation_by_key[ident]
            demand = demands[ident]
            if demand['status'] == 'not_required':
                continue
            if ident not in specs:
                issues.append('Operation not simulated because contract is missing/invalid: ' + ident)
                continue
            incoming, allocations = {}, {}
            supply_ok = True
            for sid in operation['input_states']:
                required = demand['inputs'].get(sid, {})
                pool = pools.get(sid)
                quantity = required.get('known_quantity') if required.get('status') == 'resolved' else None
                if quantity is None or not pool:
                    supply_ok = False
                    issues.append('Unresolved incoming state: ' + ident + '/' + sid)
                    continue
                try:
                    check = validate_quantity_target(pool['quantity'], quantity, quantity['unit'], 'at_least')
                    if check['status'] != 'supported':
                        raise ValueError('Upstream quantity insufficient or range allocation uncertain')
                    incoming[sid] = dict(quantity=deepcopy(quantity), conditional=pool.get('conditional', True),
                        state=deepcopy(pool.get('state')),
                        provenance=dict(source_state=sid, producer=deepcopy(pool['provenance']), allocation_check=check))
                    allocations[sid] = quantity
                except (ValueError, TypeError, KeyError) as exc:
                    supply_ok = False
                    issues.append(ident + ': ' + str(exc))
            try:
                request = self._request(operation, specs[ident], demand, states, incoming, audit, discoveries[ident], scenario)
                execution = self._simulate(request, scenario.get('operation_scenarios', {}).get(ident))
                execution['incoming_states'] = deepcopy(request['incoming_material_states'])
            except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                execution = dict(result=dict(status='partial', error=str(exc), operation_id=operation['source']['operation_id']),
                    selected_scenario=None, scenario_selection_status='input_adaptation_unresolved', incoming_states=[])
                issues.append('State/unit adaptation unresolved: ' + ident + ': ' + str(exc))
            execution['machine_discovery_status'] = discoveries[ident]['status']
            executions[ident] = execution
            outcome = execution['selected_scenario']
            if not outcome:
                issues.append('Operation scenario unavailable or requires explicit choice: ' + ident)
                execution['material_execution_status'] = 'blocked'
                continue
            if outcome['status'] == 'partial':
                issues.extend(ident + ': ' + str(g) for g in outcome['completeness']['unresolved'])
            selection = execution['result'].get('machine_selection') or {}
            if outcome.get('machine_compatibility', {}).get('status') == 'unresolved':
                issues.append(suitability_line(execution['result'].get('name'), selection))
            if not selection.get('selected'):
                issues.append('Machine configuration unresolved: ' + ident)
            required_records = outcome['categories'].get('required_inputs', [])
            for sid in operation['input_states']:
                records = [r for r in required_records if r.get('contract', {}).get('state_id') == sid]
                if len(records) != 1 or not usable(records[0]) or sid not in allocations:
                    supply_ok = False
                    continue
                # Exact consumed quantities must agree with the reserved allocation; no leftover is silently discarded.
                try:
                    matches = validate_quantity_target(allocations[sid], records[0]['quantity'], allocations[sid]['unit'], 'equal')['status'] == 'supported'
                except (ValueError, TypeError, KeyError):
                    matches = False
                if not matches:
                    supply_ok = False
                    issues.append('Revised operation input requires replanning: ' + ident + '/' + sid)
            outputs = {}
            for sid in operation['output_states']:
                primary = specs[ident]['target_bindings'][sid]['parameter']
                records = [r for r in outcome['categories'].get('outgoing_state', [])
                    if r.get('contract', {}).get('state_id') == sid
                    and r.get('contract', {}).get('state_parameter', r.get('contract', {}).get('target_parameter', primary)) == primary]
                if len(records) != 1 or not usable(records[0]):
                    supply_ok = False
                    issues.append('Outgoing state quantity unresolved: ' + ident + '/' + sid)
                else:
                    outputs[sid] = records[0]
            if outcome.get('material_balance_status') != 'passed':
                supply_ok = False
                issues.append('Forward material closure unresolved: ' + ident)
            execution['port_material_balance'] = self._port_balance(allocations, outputs, outcome, audit)
            if execution['port_material_balance']['status'] != 'passed':
                supply_ok = False
                issues.append('Mapped port material balance unresolved: ' + ident + ': ' + str(execution['port_material_balance'].get('reason')))
            if not supply_ok:
                execution['material_execution_status'] = 'blocked'
                continue
            try:
                remaining = {sid: self._calc('difference', [pools[sid]['quantity'], quantity], quantity['unit'], audit,
                    'allocate:' + ident + ':' + sid) for sid, quantity in allocations.items()}
            except (ValueError, TypeError, KeyError) as exc:
                execution['material_execution_status'] = 'blocked'
                issues.append('Allocation unresolved: ' + str(exc))
                continue
            for sid, quantity in allocations.items():
                pools[sid]['quantity'] = remaining[sid]
                stream_id = next(r['contract']['stream_id'] for r in required_records if r.get('contract', {}).get('state_id') == sid)
                ledger.append(dict(event='consumed', operation_key=ident, state_id=sid, stream_id=stream_id,
                    quantity=quantity, quantity_basis=BASIS, provenance=deepcopy(incoming[sid]['provenance'])))
            for sid, record in outputs.items():
                properties = {specs[ident]['target_bindings'][sid]['parameter']:deepcopy(record['quantity'])}
                for extra in outcome['categories'].get('outgoing_state', []):
                    contract = extra.get('contract', {})
                    if contract.get('state_id') == sid and contract.get('state_parameter') and usable(extra):
                        properties[contract['state_parameter']] = deepcopy(extra['quantity'])
                pools[sid] = dict(quantity=deepcopy(record['quantity']), conditional=record['status'] != 'calculated',
                    state=dict(state_id=sid, part_id=states[sid].get('part_id'), material=states[sid].get('material'),
                        quantity_basis=deepcopy(states[sid].get('quantity_basis')),
                        parameters=properties,
                        assumptions=deepcopy(outcome.get('assumptions', [])),
                        physical_properties_status='Only calculated properties are carried; target geometry is not asserted achieved.'),
                    provenance=dict(operation_key=ident, state_id=sid, stream_id=record['contract']['stream_id'],
                        calculation=deepcopy(record.get('provenance')), scenario_id=outcome['scenario_id']))
                ledger.append(dict(event='produced', operation_key=ident, state_id=sid,
                    stream_id=record['contract']['stream_id'], quantity=deepcopy(record['quantity']),
                    quantity_basis=BASIS, provenance=deepcopy(pools[sid]['provenance'])))
            execution['material_execution_status'] = 'simulated'
        finals = []
        for demand in plan['state_demands']:
            # Each final contribution is fulfilled once, from the remaining state pool after internal consumption.
            for contribution in demand['contributions']:
                if 'final_demand_index' not in contribution['origin']:
                    continue
                sid = demand['state_id']
                target = contribution.get('quantity')
                pool = pools.get(sid)
                record = dict(state_id=sid, required=target, available=deepcopy(pool), delivered=None, status='partial')
                if pool and target:
                    try:
                        check = validate_quantity_target(pool['quantity'], target, target['unit'], 'at_least')
                        record['validation'] = check
                        if check['status'] == 'supported':
                            pool['quantity'] = self._calc('difference', [pool['quantity'], target], target['unit'], audit, 'final:' + sid)
                            record.update(delivered=deepcopy(target), status='simulated')
                    except (ValueError, TypeError, KeyError) as exc:
                        record['error'] = str(exc)
                if record['status'] == 'partial':
                    issues.append('Final output not demonstrated: ' + sid)
                finals.append(record)
        return dict(executions=executions, state_ledger=ledger, final_output=finals,
            remaining_states=pools, unresolved=issues)

    def _port_balance(self, allocations, outputs, outcome, audit):
        """Validate the mapped physical boundary, not merely a model's internal ledger.

        Mass-compatible port quantities use the existing Step 4 mass_closure model.
        Count/volume-only flows need explicit mass quantities before this check can
        establish material conservation. No density or equal-piece mass is invented.
        """
        try:
            if not allocations or not outputs:
                raise ValueError('Missing calculated mass ports')
            categories = outcome['categories']
            output_streams = [r['contract']['stream_id'] for r in outputs.values()]
            if len(output_streams) != len(set(output_streams)):
                raise ValueError('Duplicate physical outgoing stream')
            seen_streams = set(output_streams)
            def material(category):
                records = categories.get(category, [])
                if not records:
                    raise ValueError('Explicit ' + category + ' contract needed for mapped material closure')
                values = []
                for record in records:
                    if record['status'] == 'not_applicable':
                        # Explicit caller declaration, not an inferred zero loss.
                        values.append(dict(value=0, unit='kg', basis='Declared not applicable', rationale=record.get('rationale')))
                        continue
                    if not usable(record):
                        raise ValueError('Unresolved mapped material quantity: ' + category)
                    contract = record['contract']
                    sid = contract.get('stream_id')
                    if sid in seen_streams:
                        raise ValueError('Duplicate physical material stream: ' + str(sid))
                    seen_streams.add(sid)
                    if category == 'additions' and contract.get('included_in_input_state'):
                        if contract['included_in_input_state'] not in allocations:
                            raise ValueError('Addition refers to unknown input state')
                        continue  # Declared subset of feed already counted at the input port.
                    values.append(record['quantity'])
                return values
            additions = material('additions')
            exits = [q for category in ('scrap', 'reusable_remnants', 'losses', 'rejected_outputs') for q in material(category)]
            inventory = material('accumulation')
            incoming = self._calc('sum', list(allocations.values()) + additions, 'kg', audit, 'mapped_material_inputs')
            outgoing = self._calc('sum', [r['quantity'] for r in outputs.values()], 'kg', audit, 'mapped_material_outputs')
            losses = self._calc('sum', exits or [dict(value=0,unit='kg',basis='All exits declared inapplicable')], 'kg', audit, 'mapped_material_exits')
            held = self._calc('sum', inventory, 'kg', audit, 'mapped_in_process_inventory')
            parameters = dict(input_mass=incoming, output_mass=outgoing, loss_mass=losses, accumulation_mass=held)
            calculated, validation = solve(REGISTRY['mass_closure'], parameters)
            report = dict(status=validation['mass_closure'], program='engineering_calculation_engine.py',
                model='mass_closure', parameters=parameters, outputs=calculated, validation=validation,
                limitation='Mapped total mass only; elemental/chemical conservation and physical suitability remain separate.')
            audit.append(dict(purpose='mapped_port_mass_closure', **report))
            return report
        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            return dict(status='unresolved', reason=str(exc), program='engineering_calculation_engine.py')

    def _aggregate(self, forward, plan, audit):
        issues, events, references = [], {}, []
        operation_index = {o['operation_key']: o for o in plan['operations']}
        active = {d['operation_key'] for d in plan['operation_demands'] if d['status'] != 'not_required'}
        unresolved_categories = defaultdict(set)
        for ident in active:
            execution = forward['executions'].get(ident, {})
            outcome = execution.get('selected_scenario')
            if not outcome:
                for category in ADDITIVE:
                    unresolved_categories[category].add(ident)
                continue
            for category in ADDITIVE:
                records = outcome['categories'].get(category, [])
                if not records:
                    unresolved_categories[category].add(ident)
                for index, record in enumerate(records):
                    contract = record.get('contract', {})
                    if record['status'] == 'not_applicable':
                        continue
                    if not usable(record):
                        unresolved_categories[category].add(ident)
                        continue
                    if execution.get('material_execution_status') != 'simulated':
                        # A valid independent estimate remains visible, but cannot complete the batch total.
                        unresolved_categories[category].add(ident)
                    # Stream identity, rather than equation name, prevents counting
                    # two alternative calculations of the same physical consumption.
                    event_id = contract.get('accounting_id') or fingerprint([ident, category, contract.get('stream_id')])
                    owner = contract.get('owner_operation_key', ident)
                    event = dict(accounting_id=event_id, category=category, operation_key=owner,
                        part_id=operation_index[owner]['source']['part_id'] if owner in operation_index else None,
                        stream_id=contract.get('stream_id'), quantity=deepcopy(record['quantity']), quantity_basis=BASIS,
                        accounting_scope=contract.get('accounting_scope', 'single_operation'),
                        forward_material_status=execution.get('material_execution_status'),
                        status=record['status'], provenance=deepcopy(record.get('provenance')), references=[ident])
                    if owner not in active:
                        unresolved_categories[category].add(ident)
                        issues.append('Unknown/inactive shared consumption owner: ' + event_id)
                        continue
                    if event_id in events:
                        previous = events[event_id]
                        try:
                            equal = validate_quantity_target(previous['quantity'], event['quantity'], previous['quantity']['unit'], 'equal')['status'] == 'supported'
                        except (ValueError, TypeError, KeyError):
                            equal = False
                        machine_conflict = (previous.get('provenance') or {}).get('machine') != (event.get('provenance') or {}).get('machine')
                        if not equal or machine_conflict or any(previous[k] != event[k] for k in ('category', 'operation_key', 'accounting_scope')):
                            previous['conflict'] = True
                            unresolved_categories[category].update([ident, previous['operation_key']])
                            unresolved_categories[previous['category']].update(previous['references'] + [ident])
                            issues.append('Conflicting shared consumption event: ' + event_id)
                        previous['references'].append(ident)
                        if event['status']=='provisional_estimate' or previous['status']=='provisional_estimate':
                            previous['status']='provisional_estimate'
                        elif event['status']=='conditional_estimate':
                            previous['status']='conditional_estimate'
                        references.append(dict(accounting_id=event_id, operation_key=ident, counted_again=False))
                    else:
                        events[event_id] = event
        # Shared records must actually occur at their named owner; attribution cannot be invented.
        for event in events.values():
            if event['operation_key'] not in event['references']:
                event['conflict'] = True
                unresolved_categories[event['category']].update(event['references'])
                issues.append('Shared consumption missing owner record: ' + event['accounting_id'])
        good = [e for e in events.values() if not e.get('conflict')]

        def totals(owned):
            result = {}
            for category in ADDITIVE:
                groups = defaultdict(list)
                for event in good:
                    if event['category'] == category and event['operation_key'] in owned:
                        # Dimensional grouping: canonical units come from the existing unit engine.
                        from app.core.measurements import normalize_measurement
                        canonical = normalize_measurement({'value':1, 'unit':event['quantity']['unit']})['unit']
                        groups[canonical].append(event)
                quantities = []
                for unit, records in groups.items():
                    display_unit = {'energy':'kWh','processing_time':'s'}.get(category, records[0]['quantity']['unit'])
                    quantity = self._calc('sum', [r['quantity'] for r in records], display_unit, audit, 'aggregate:' + category)
                    quantities.append(dict(quantity=quantity, accounting_ids=[r['accounting_id'] for r in records]))
                missing = sorted(unresolved_categories[category].intersection(owned))
                result[category] = dict(status='partial' if missing else 'calculated_subtotal' if quantities else 'not_applicable',
                    totals=quantities, unresolved_operations=missing, quantity_basis=BASIS,
                    conditional_outputs=any(e['status']=='conditional_estimate' for e in good if e['category']==category and e['operation_key'] in owned),
                    provisional_outputs=any(e['status']=='provisional_estimate' for e in good if e['category']==category and e['operation_key'] in owned),
                    limitation='Separate dimensions/material streams are retained in ledger; time is summed machine time, not a schedule.')
            return result
        by_part = defaultdict(set)
        for ident in active:
            by_part[operation_index[ident]['source']['part_id']].add(ident)
        if any(unresolved_categories.values()):
            issues.append('Resource/material totals have missing operation contributions; reported numbers are known subtotals only')
        return dict(batch=totals(active), parts={p: totals(ids) for p, ids in by_part.items()},
            material_by_part={p:dict(raw_material_demand=[deepcopy(s) for s in plan['external_requirements']
                if next(st for st in plan['states'] if st['state_id']==s['state_id']).get('part_id')==p],
                final_output=[deepcopy(f) for f in forward['final_output']
                    if next(st for st in plan['states'] if st['state_id']==f['state_id']).get('part_id')==p]) for p in by_part},
            operations={ident: totals({ident}) for ident in active}, ledger=list(events.values()),
            shared_references=references, unresolved=issues,
            material_yields='Retention and acceptance remain operation-specific; ratios are not added.',
            final_output_policy='Only demanded terminal deliveries are final output; intermediate transfers are excluded.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--max-iterations', type=int, default=2)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error('Input and output must differ')
    result = ManufacturingSystemsEngineer(args.output.parent, max_iterations=args.max_iterations).run(
        json.loads(args.input.read_text(encoding='utf-8-sig')))
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    print(json.dumps(dict(status=result['status'], engineering_status=result['engineering_status'],
        product_status=result['product_status'], scenarios=len(result['scenarios']), output=str(args.output))))


if __name__ == '__main__':
    main()
