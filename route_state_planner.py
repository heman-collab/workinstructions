"""Connect existing operations into material flow; delegate all arithmetic to Step 4.

This is a planning contract, not a process decomposer, scheduler or factory simulator.
See ROUTE_STATE_PLANNER.txt for the input schema and supported transfer relationships.
"""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from route_reader import normalize_route, requirement
from app.services.assembly_context import understand_assembly
from engineering_evidence import observation
from engineering_calculation_engine import FlowQuantityCalculator, validate_quantity_target

VERSION = 'giga-route-state-plan-1'
TOTAL_BASIS = 'total_for_selection'


def key(row):
    """Part-scoped route/operation identity; delimiter-safe and stable."""
    return json.dumps([row.get('part_id'), row.get('route_id'), row['operation_id']], separators=(',', ':'))


def unwrapped(value):
    if isinstance(value, dict):
        if 'status' in value and 'original' in value:
            return deepcopy(value['original'])
        return {k: unwrapped(v) for k, v in value.items()}
    if isinstance(value, list):
        return [unwrapped(v) for v in value]
    return deepcopy(value)


def unique(rows, field):
    found = {}
    for row in rows:
        ident = row.get(field)
        if not isinstance(ident, str) or not ident.strip() or ident in found:
            raise ValueError(f'Missing or duplicate {field}: {ident!r}')
        found[ident] = deepcopy(row)
    return found


class RouteStatePlanner:
    def __init__(self, calculator=None):
        self.calculator = calculator or FlowQuantityCalculator()

    def apply_feedback(self, document, selection_id, operation_key, feedback):
        """Return a scenario-scoped copy; physical arithmetic remains in Step 4.

        Materialize the chosen plan's ports locally, because inferred assembly
        connections may differ between route selections. Never edit another
        selection's material relationships or the caller's document.
        """
        result = deepcopy(document)
        planned = self.plan(result)
        selected = next((p for p in planned['selections'] if p['selection_id'] == selection_id), None)
        if selected is None:
            raise ValueError('Unknown feedback selection: ' + str(selection_id))
        operation = next((o for o in selected['operations'] if o['operation_key'] == operation_key), None)
        if operation is None:
            raise ValueError('Unknown selected feedback operation: ' + str(operation_key))
        if 'selections' not in result:
            result['selections'] = [dict(selection_id='selected', selected_routes=deepcopy(result.get('selected_routes', {})),
                                        final_demands=deepcopy(result.get('final_demands', [])))]
        selection = next(s for s in result['selections'] if s['selection_id'] == selection_id)
        local_states = unique(selection.get('states', []), 'state_id')
        local_states.update({s['state_id']: deepcopy(s) for s in selected['states']})
        selection['states'] = list(local_states.values())
        local_flows = {key(f): deepcopy(f) for f in selection.get('operation_flows', [])}
        for op in selected['operations']:
            explicit = deepcopy(op['transfer'])
            explicit.update({field: op['source'][field] for field in ('part_id', 'route_id', 'operation_id')})
            local_flows[op['operation_key']] = explicit
        flow = local_flows[operation_key]
        scoped = flow.setdefault('operator_feedback', {})
        if not isinstance(scoped, dict):
            raise ValueError('operator_feedback must map selection IDs to feedback records')
        scoped[selection_id] = deepcopy(feedback)
        selection['operation_flows'] = list(local_flows.values())
        return result

    def plan(self, document):
        source = deepcopy(document)
        raw = source.get('process_engineering', source).get('operations')
        if not isinstance(raw, list):
            raise ValueError('Provide the existing process-engineering operations list')
        adapted = []
        originals = {}
        alternatives = defaultdict(list)
        for row in raw:
            for field in ('part_id', 'route_id', 'operation_id'):
                if not isinstance(row.get(field), str) or not row[field].strip():
                    raise ValueError(f'Existing operation requires {field}')
            ident = key(row)
            if ident in originals:
                raise ValueError('Duplicate operation: ' + ident)
            originals[ident] = row
            alternatives[(row['part_id'], row['route_id'])].append(ident)
            op = deepcopy(row)
            op['route_id'] = json.dumps([row['part_id'], row['route_id']])
            op['process_name'] = row.get('process_name', row.get('name'))
            op['requirements'] = unwrapped(row.get('requirements', {}))
            adapted.append(op)
        normalized = normalize_route({'operations': adapted})
        catalog = {}
        for row, norm in zip(raw, normalized['operations']):
            catalog[key(row)] = dict(operation_key=key(row), source=deepcopy(row),
                                    process=norm['process'], requirements=norm['requirements'],
                                    unresolved_requirements=norm['unresolved'])

        bom = deepcopy(source.get('bom', {'components': source.get('bom_items', [])}))
        unique(bom.get('components', []), 'component_id')
        assembly = understand_assembly(bom)
        states = unique(source.get('states', []), 'state_id')
        flows = {}
        for flow in source.get('operation_flows', []):
            ident = key(flow)
            if ident not in catalog or ident in flows:
                raise ValueError('Unknown or duplicate operation flow: ' + ident)
            flows[ident] = deepcopy(flow)
        selections = source.get('selections')
        if selections is None:
            selections = [dict(selection_id='selected', selected_routes=source.get('selected_routes', {}),
                               final_demands=source.get('final_demands', []))]
        if not selections:
            raise ValueError('selections must contain at least one independent selection')
        unique(selections, 'selection_id')
        plans = [self._selection(s, catalog, states, flows, bom, assembly, source) for s in selections]
        return dict(schema_version=VERSION, status='partial' if any(p['status'] == 'partial' for p in plans) else 'planned',
                    source_sha256=hashlib.sha256(json.dumps(source, sort_keys=True, allow_nan=False).encode()).hexdigest(),
                    source_document=source, assembly_context=assembly,
                    route_alternatives=[dict(part_id=p, route_id=r, operation_keys=ids) for (p, r), ids in alternatives.items()],
                    operation_catalog=list(catalog.values()), selections=plans,
                    consumer_contract=dict(version=VERSION, intended_consumer='manufacturing_systems_engineer.py',
                        entry_point='RouteStatePlanner.plan(document)',
                        quantities='State demands are totals for one selection; partial quantities are known subtotals only.',
                        alternatives='Selections are independent scenarios; never sum them.',
                        execution='Topological order expresses precedence only; it is not a schedule.',
                        readiness='Inspect unresolved, inferred relationships and quantity statuses before simulation.',
                        exclusions=['process decomposition', 'machine discovery', 'scheduling', 'factory execution', 'energy aggregation']))

    def _selection(self, selection, catalog, supplied_states, supplied_flows, bom, assembly, document):
        issues, assumptions, calculations = [], [], []

        # Feedback-installed port snapshots belong to this selection only.
        supplied_states = dict(supplied_states)
        supplied_states.update(unique(selection.get('states', []), 'state_id'))
        supplied_flows = dict(supplied_flows)
        local_flow_keys = set()
        for flow in selection.get('operation_flows', []):
            ident = key(flow)
            if ident not in catalog or ident in local_flow_keys:
                raise ValueError('Unknown or duplicate selection operation flow: ' + ident)
            local_flow_keys.add(ident)
            supplied_flows[ident] = deepcopy(flow)

        def gap(reason, **details):
            issues.append(dict(reason=reason, **details))

        def calc(model, operands, unit, context):
            ident = f"{selection['selection_id']}:calc:{len(calculations) + 1}"
            try:
                result = self.calculator.calculate(model, operands, unit)
                calculations.append(dict(calculation_id=ident, context=context, **result))
                return dict(result['quantity'], calculation_id=ident)
            except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                calculations.append(dict(calculation_id=ident, context=context, status='unresolved',
                                         model='flow_quantity.' + model, operands=deepcopy(operands), error=str(exc),
                                         program='engineering_calculation_engine.py'))
                gap('quantity_calculation_failed', calculation_id=ident, context=context, detail=str(exc))
                return None

        routes = selection.get('selected_routes', {})
        if not isinstance(routes, dict):
            raise ValueError('selected_routes must map each part ID to one route ID')
        selected = {k: deepcopy(v) for k, v in catalog.items()
                    if routes.get(v['source']['part_id']) == v['source']['route_id']}
        available = {(v['source']['part_id'], v['source']['route_id']) for v in catalog.values()}
        for part, route in routes.items():
            if (part, route) not in available:
                raise ValueError(f'Unknown selected route: {part}/{route}')
        if not selected:
            gap('no_routes_selected', detail='Select a route per participating part; alternatives are not chosen automatically.')
        states, flows = {}, {}
        execution = []
        deps = {k: set() for k in selected}
        for ident, op in selected.items():
            row = op['source']
            if row.get('dependencies') is None:
                gap('execution_dependencies_unknown', operation_key=ident)
            for dependency in row.get('dependencies') or []:
                predecessor = key(dict(row, operation_id=dependency))
                if predecessor not in selected:
                    raise ValueError('Unresolved selected dependency: ' + predecessor)
                deps[ident].add(predecessor)
                execution.append(dict(source_operation=predecessor, target_operation=ident,
                                      relationship='execution_dependency', basis='provided',
                                      provenance=dict(operation_key=ident, field='dependencies')))
            flow = deepcopy(supplied_flows.get(ident, row.get('material_flow')))
            if flow is None:
                # Ports are placeholders, not new operations or inferred yields.
                flow = dict(inputs=[ident + ':input'], outputs=[ident + ':output'], kind='unknown', basis='inferred',
                            provenance=dict(operation_key=ident, reason='Generated unresolved state ports for existing operation'))
                req = unwrapped(row.get('requirements', {}))
                quantity = observation(req.get('quantity'))
                for port, state_id in [('input', flow['inputs'][0]), ('output', flow['outputs'][0])]:
                    if state_id in supplied_states:
                        raise ValueError('Generated state ID conflicts with supplied state: ' + state_id)
                    states[state_id] = dict(state_id=state_id, part_id=row['part_id'],
                        material=req.get('material'), material_condition=None, geometry=None, dimensions=None,
                        quantity_basis=dict(unit=quantity.get('unit') if quantity else None, basis=TOTAL_BASIS),
                        external_supply=False, basis='inferred',
                        provenance=dict(operation_key=ident, port=port, reason='Material identity/quantity unit from part context; state details unknown'))
                assumptions.append(dict(operation_key=ident, reason='Generated input/output ports and total planning basis; no transfer relationship assumed.'))
            flow.setdefault('basis', 'provided')
            flow.setdefault('kind', 'unknown')
            flow.setdefault('provenance', dict(operation_key=ident, field='operation_flows or material_flow'))
            for port in ('inputs', 'outputs'):
                if not isinstance(flow.get(port), list) or not flow[port] or any(not isinstance(s, str) for s in flow[port]):
                    raise ValueError('Each operation flow requires nonempty input and output state ID lists')
                if len(set(flow[port])) != len(flow[port]):
                    raise ValueError('Duplicate state port in ' + ident)
                for state_id in flow[port]:
                    if state_id not in states:
                        if state_id not in supplied_states:
                            raise ValueError('Unknown state: ' + state_id)
                        states[state_id] = deepcopy(supplied_states[state_id])
            flows[ident] = flow

        # Optional state continuity proposals are deliberately separate from execution links.
        if document.get('infer_linear_flows', True):
            successor_counts = defaultdict(int)
            for predecessors in deps.values():
                for predecessor in predecessors:
                    successor_counts[predecessor] += 1
            for ident, predecessors in deps.items():
                flow = flows[ident]
                if len(predecessors) != 1 or flow['basis'] != 'inferred':
                    continue
                predecessor = next(iter(predecessors))
                prev = flows[predecessor]
                if successor_counts[predecessor] == 1 and len(prev['outputs']) == 1:
                    flow['inputs'] = list(prev['outputs'])
                    flow['connection_basis'] = 'inferred'
                    assumptions.append(dict(operation_key=ident, reason='Single same-route predecessor proposed as material supplier; execution order alone does not prove this.',
                                            source_operation=predecessor))

        # Reuse explicit BOM ancestry and explicitly per-parent quantities; no label heuristics.
        bom_rows = {c['component_id']: c for c in bom.get('components', [])}
        context = {c['component_id']: c for c in assembly['components']}
        if document.get('infer_assembly_flows', True):
            has_successor = {k for predecessors in deps.values() for k in predecessors}
            exits = defaultdict(list)
            joins = defaultdict(list)
            for k, candidate in selected.items():
                if k not in has_successor:
                    exits[candidate['source']['part_id']].append(k)
                if candidate['source'].get('assembly_join') is True or candidate['process']['canonical'] in {'assembly', 'assembling', 'final assembly'}:
                    joins[candidate['source']['part_id']].append(k)
            for ident, flow in flows.items():
                op = selected[ident]
                if flow['basis'] != 'inferred' or not (op['source'].get('assembly_join') is True or
                                                      op['process']['canonical'] in {'assembly', 'assembling', 'final assembly'}):
                    continue
                parent = op['source']['part_id']
                if len(joins[parent]) != 1:
                    gap('multiple_parent_assembly_operations_require_explicit_ports', part_id=parent, operation_key=ident)
                    continue
                children = [c for c, ctx in context.items() if len(ctx['path']) > 1 and ctx['path'][1]['id'] == parent]
                if not children:
                    continue
                ports = list(flow['inputs']) if flow.get('connection_basis') == 'inferred' else []
                for child in children:
                    candidates = exits[child]
                    if len(candidates) == 1 and len(flows[candidates[0]]['outputs']) == 1:
                        ports.extend(flows[candidates[0]]['outputs'])
                    else:
                        missing = ident + ':unresolved_child:' + child
                        states[missing] = dict(state_id=missing, part_id=child, external_supply=False,
                                               quantity_basis=None, basis='inferred', provenance=dict(component_id=child))
                        ports.append(missing)
                        gap('assembly_child_route_exit_ambiguous_or_unselected', operation_key=ident, child=child)
                flow.update(inputs=ports, kind='assembly', connection_basis='inferred')
                assumptions.append(dict(operation_key=ident, reason='Proposed unique selected child route exits as assembly inputs from BOM ancestry; physical attachment and completeness require review.',
                                        basis='inferred', children=children))
        for ident, flow in flows.items():
            if flow['kind'] != 'assembly' or len(flow['outputs']) != 1:
                continue
            parent = states[flow['outputs'][0]].get('part_id')
            coefficients = flow.setdefault('coefficients', {})
            for state_id in flow['inputs']:
                child = states[state_id].get('part_id')
                row = bom_rows.get(child, {})
                ancestry = context.get(child, {})
                path = ancestry.get('path', [])
                direct_parent = path[1]['id'] if len(path) > 1 else None
                if direct_parent != parent or 'parent_cycle' in ancestry.get('gaps', []):
                    gap('assembly_relationship_not_grounded_in_bom', operation_key=ident, child=child, parent=parent)
                if state_id not in coefficients:
                    coefficient = row.get('per_parent_quantity')
                    if direct_parent == parent and 'parent_cycle' not in ancestry.get('gaps', []) and isinstance(coefficient, dict) and coefficient.get('basis') == 'per_parent_output':
                        coefficients[state_id] = deepcopy(coefficient)
                        assumptions.append(dict(operation_key=ident, state_id=state_id,
                            reason='Mapped BOM per_parent_quantity to this declared assembly port; applicability requires this state to represent the entire child contribution.',
                            basis='inferred_quantity_mapping', provenance=dict(component_id=child, field='per_parent_quantity')))

        # Discard superseded placeholder ports, keeping every selected physical port.
        used_states = {s for f in flows.values() for port in ('inputs', 'outputs') for s in f[port]}
        states = {s: state for s, state in states.items() if s in used_states}
        for state in states.values():
            state['normalized_properties'] = {}
            state['unresolved_properties'] = []
            for prop in ('material', 'material_condition', 'geometry', 'dimensions', 'tolerances'):
                state.setdefault(prop, None)
                state['normalized_properties'][prop] = requirement(state[prop], 'state.' + prop, state['unresolved_properties'])

        producers, consumers = {}, defaultdict(list)
        for ident, flow in flows.items():
            for state_id in flow['outputs']:
                if state_id in producers:
                    raise ValueError('Multiple selected producers for state: ' + state_id)
                if states[state_id].get('external_supply'):
                    raise ValueError('State cannot be external supply and produced in selected route: ' + state_id)
                producers[state_id] = ident
            for state_id in flow['inputs']:
                consumers[state_id].append(ident)
        connections = []
        for state_id, targets in consumers.items():
            producer = producers.get(state_id)
            for target in targets:
                if producer:
                    deps[target].add(producer)
                connections.append(dict(state_id=state_id, source_operation=producer, target_operation=target,
                    relationship='material_flow', basis=flows[target].get('connection_basis', flows[target]['basis']),
                    quantity_basis=deepcopy(states[state_id].get('quantity_basis')),
                    provenance=deepcopy(flows[target]['provenance'])))
        followers = defaultdict(set)
        for target, predecessors in deps.items():
            for predecessor in predecessors:
                followers[predecessor].add(target)
        degrees = {k: len(v) for k, v in deps.items()}
        ready = deque(k for k, n in degrees.items() if n == 0)
        order = []
        while ready:
            ident = ready.popleft()
            order.append(ident)
            for follower in sorted(followers[ident]):
                degrees[follower] -= 1
                if degrees[follower] == 0:
                    ready.append(follower)
        if len(order) != len(selected):
            looped = sorted(k for k in selected if k not in order)
            raise ValueError('Selected execution/material-flow dependency graph contains a cycle (rework or loop is not supported; '
                             'model it as a separate scenario): ' + ', '.join(looped))

        demands = defaultdict(list)

        def unit(state_id):
            basis = states[state_id].get('quantity_basis') or {}
            if basis.get('basis') != TOTAL_BASIS or not basis.get('unit'):
                return None
            return basis['unit']

        def contribute(state_id, quantity, origin, reason=None):
            if quantity is not None:
                quantity = calc('identity', [quantity], unit(state_id), 'state-demand:' + state_id) if unit(state_id) else None
                if quantity is None:
                    reason = reason or 'Missing/invalid state unit or total_for_selection quantity basis'
            demands[state_id].append(dict(quantity=quantity, origin=origin, unresolved_reason=reason))
            if reason:
                gap('unresolved_state_demand', state_id=state_id, origin=origin, detail=reason)

        def aggregate(state_id):
            entries = demands[state_id]
            known = [e['quantity'] for e in entries if e['quantity'] is not None]
            q = calc('sum', known, unit(state_id), 'aggregate:' + state_id) if known and unit(state_id) else None
            status = 'not_required' if not entries else ('resolved' if q is not None and len(known) == len(entries) else 'partial' if q else 'unknown')
            return dict(state_id=state_id, status=status, quantity=q, quantity_basis=states[state_id].get('quantity_basis'),
                        contributions=deepcopy(entries))

        finals = selection.get('final_demands', [])
        if not finals:
            gap('final_demand_missing')
        for i, demand in enumerate(finals):
            state_id = demand['state_id']
            if state_id not in states:
                raise ValueError('Final demand state is not in the selected flow: ' + state_id)
            contribute(state_id, demand.get('quantity'), dict(final_demand_index=i),
                       None if demand.get('quantity') is not None else 'Final demand quantity missing')

        operation_demands = []
        for ident in reversed(order):
            flow = flows[ident]
            outputs = {s: aggregate(s) for s in flow['outputs']}
            active = any(r['status'] != 'not_required' for r in outputs.values())
            record = dict(operation_key=ident, outputs=outputs, inputs={}, transfer=deepcopy(flow), status='not_required')
            operation_demands.append(record)
            if not active:
                continue
            kind = flow['kind']
            inputs = {s: None for s in flow['inputs']}
            incomplete = any(r['status'] in {'unknown', 'partial'} for r in outputs.values())
            reason = None
            scoped_feedback = flow.get('operator_feedback', {})
            has_feedback = (not isinstance(scoped_feedback, dict) or 'selection_id' in scoped_feedback
                            or selection['selection_id'] in scoped_feedback)
            if has_feedback:
                # Absolute feedback is valid only for precisely this demand. A
                # stale observation must not fall back to an earlier yield.
                feedback = scoped_feedback.get(selection['selection_id']) if isinstance(scoped_feedback, dict) else None
                record['operator_feedback'] = dict(status='unresolved', source=deepcopy(feedback))
                try:
                    if not isinstance(feedback, dict) or feedback.get('selection_id') != selection['selection_id']:
                        raise ValueError('Feedback selection identity does not match')
                    basis = feedback.get('quantity_basis')
                    if isinstance(basis, dict):
                        basis = basis.get('basis')
                    if basis != TOTAL_BASIS or any(not unit(s) for s in list(inputs) + list(outputs)):
                        raise ValueError('Feedback and every port require total_for_selection quantity bases and units')
                    if not isinstance(feedback.get('provenance'), dict) or not feedback['provenance']:
                        raise ValueError('Feedback requires nonempty provenance')
                    stated_outputs = feedback.get('output_demands')
                    stated_inputs = feedback.get('required_inputs')
                    if not isinstance(stated_outputs, dict) or set(stated_outputs) != set(outputs):
                        raise ValueError('Feedback output port set does not match selected operation')
                    if not isinstance(stated_inputs, dict) or set(stated_inputs) != set(inputs):
                        raise ValueError('Feedback input port set does not match selected operation')
                    checks = {}
                    for s, demand in outputs.items():
                        supplied = stated_outputs[s]
                        if demand['status'] == 'not_required' and supplied is None:
                            continue
                        current = demand['quantity']
                        if (demand['status'] != 'resolved' or not isinstance(supplied, dict) or current is None
                                or 'range' in supplied or 'range' in current or 'value' not in supplied):
                            raise ValueError('Feedback requires resolved scalar output demands: ' + s)
                        checks[s] = validate_quantity_target(supplied, current, unit(s), 'equal')
                        if checks[s]['status'] != 'supported':
                            raise ValueError('Feedback is stale for current output demand: ' + s)
                    converted_inputs = {}
                    for s, quantity in stated_inputs.items():
                        if not isinstance(quantity, dict) or 'value' not in quantity or 'range' in quantity:
                            raise ValueError('Feedback requires scalar input quantities: ' + s)
                        converted_inputs[s] = calc('identity', [quantity], unit(s), ident + ':operator_feedback:' + s)
                        if converted_inputs[s] is None:
                            raise ValueError('Feedback input quantity conversion failed: ' + s)
                    inputs = converted_inputs
                    record['operator_feedback'].update(status='applied', demand_validation=checks,
                        limitation='Absolute input requirements apply only to the matched selected demand; yield categories remain separate.')
                except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                    reason = str(exc)
                    incomplete = True
                    gap('operator_feedback_rejected', operation_key=ident, detail=reason)
                    record['operator_feedback']['reason'] = reason
            elif kind in {'identity', 'transform', 'assembly'} and len(outputs) == 1:
                output = next(iter(outputs.values()))['quantity']
                if output is not None:
                    if kind in {'identity', 'transform'} and len(inputs) == 1:
                        s = next(iter(inputs))
                        if kind == 'identity':
                            inputs[s] = calc('identity', [output], unit(s), ident) if unit(s) else None
                        elif flow.get('yield_fraction') is not None:
                            inputs[s] = calc('upstream_yield', [output, flow['yield_fraction']], unit(s), ident) if unit(s) else None
                        else:
                            reason = 'Transfer yield is unknown; lossless production has not been assumed'
                    elif kind == 'assembly':
                        for s in inputs:
                            coefficient = flow.get('coefficients', {}).get(s)
                            if coefficient is not None and coefficient.get('basis') == 'per_parent_output' and unit(s):
                                inputs[s] = calc('scale', [output, coefficient], unit(s), ident + ':' + s)
                    else:
                        reason = 'Transfer requires one input and one output'
            elif kind == 'split' and len(inputs) == 1:
                s = next(iter(inputs))
                fractions = flow.get('fractions', {})
                normalized_fractions = {}
                for out in outputs:
                    if out in fractions:
                        q = calc('identity', [fractions[out]], '1', ident + ':fraction:' + out)
                        if q and 'value' in q and 0 < q['value'] <= 1:
                            normalized_fractions[out] = q
                total = calc('sum', list(normalized_fractions.values()), '1', ident + ':fraction_total') if normalized_fractions else None
                valid = (set(normalized_fractions) == set(outputs) and total is not None and total['value'] <= 1
                         and (total['value'] == 1 or flow.get('remainder') == 'loss'))
                if valid and unit(s):
                    needs = []
                    for out, demand in outputs.items():
                        if demand['quantity'] is not None:
                            q = calc('divide', [demand['quantity'], normalized_fractions[out]], unit(s), ident + ':split:' + out)
                            if q: needs.append(q)
                            else: incomplete = True
                    if needs:
                        inputs[s] = calc('maximum', needs, unit(s), ident + ':fixed_coproduct_input')
                    if inputs[s] is not None:
                        record['coproduct_production'] = {}
                        for out, fraction in normalized_fractions.items():
                            produced = calc('scale', [inputs[s], fraction], unit(out), ident + ':production:' + out) if unit(out) else None
                            requested = outputs[out]['quantity']
                            surplus = (calc('difference', [produced, requested], unit(out), ident + ':surplus:' + out)
                                       if produced and requested and 'value' in produced and 'value' in requested else produced if not demands[out] else None)
                            record['coproduct_production'][out] = dict(quantity=produced, surplus=surplus,
                                status='conditional_subtotal' if incomplete else 'planned',
                                limitation='Independent ranges do not define a correlated surplus interval.')
                else:
                    reason = 'Split needs positive scalar fractions for every output, total <= 1 and explicit loss remainder when total < 1'
            else:
                reason = 'Transfer relationship unknown or unsupported; provide an applicable state transfer contract'
            for s, q in inputs.items():
                if q is not None:
                    contribute(s, q, dict(operation_key=ident))
                if q is None or incomplete:
                    contribute(s, None, dict(operation_key=ident), reason or 'Missing quantity, valid coefficient/unit, or unresolved downstream demand')
                record['inputs'][s] = dict(known_quantity=q, status='partial' if q and incomplete else 'resolved' if q else 'unknown')
            record['status'] = 'partial' if incomplete or any(q is None for q in inputs.values()) else 'resolved'

        state_demands = [aggregate(s) for s in states]
        supplies = []
        for demand in state_demands:
            s = demand['state_id']
            if demand['status'] != 'not_required' and s not in producers:
                external = states[s].get('external_supply') is True
                supplies.append(dict(demand, supply_status='external_supply' if external else 'unresolved_origin'))
                if not external:
                    gap('demanded_state_has_no_producer_or_external_supply', state_id=s)
        operations = []
        for ident, op in selected.items():
            flow = flows[ident]
            boundary = flow.get('boundary')
            if boundary is None:
                boundary = dict(boundary_id=ident + ':boundary', basis='inferred_structural_boundary',
                    inputs=list(flow['inputs']), outputs=list(flow['outputs']),
                    limitation='Operation port boundary only; waste, auxiliaries and energy scope are not established.')
            operations.append(dict(op, input_states=flow['inputs'], output_states=flow['outputs'], boundary=boundary,
                                   transfer=flow))
        return dict(selection_id=selection['selection_id'], selected_routes=deepcopy(routes),
                    status='partial' if issues else 'planned', operations=operations, states=list(states.values()),
                    relationship_review='inferred_relationships_or_quantity_mappings' if assumptions else 'provided_contracts_not_independently_verified',
                    material_connections=connections, execution_dependencies=execution, topological_order=order,
                    state_demands=state_demands, operation_demands=list(reversed(operation_demands)),
                    external_requirements=supplies, calculations=calculations, assumptions=assumptions,
                    unresolved=issues, scheduling_performed=False,
                    calculation_boundary=dict(basis='selected_material_flow_only',
                        incoming_states=[s['state_id'] for s in supplies],
                        demanded_output_states=[d['state_id'] for d in finals],
                        limitation='Does not establish life-cycle, energy, waste-treatment or auxiliary equipment coverage.'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error('Input and output must differ')
    result = RouteStatePlanner().plan(json.loads(args.input.read_text(encoding='utf-8-sig')))
    result['source_file'] = str(args.input.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    print(json.dumps(dict(status=result['status'], selections=len(result['selections']), output=str(args.output))))


if __name__ == '__main__':
    main()
