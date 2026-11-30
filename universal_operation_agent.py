"""Simulate one operation through Step 4 and publish an explicit result contract.

No route planning, scheduling, cross-operation aggregation or direct planner write.
Default CLI mode is offline. See UNIVERSAL_OPERATION_AGENT.txt.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from engineering_calculation_engine import CalculationEngine, FlowQuantityCalculator, resolve_value, validate_quantity_target
from engineering_models import Parameter
from engineering_evidence import identity

VERSION = 'giga-universal-operation-1'
CATEGORIES = ('outgoing_state', 'required_inputs', 'additions', 'scrap', 'reusable_remnants',
              'losses', 'rejected_outputs', 'material_retention', 'acceptance_yield',
              'processing_time', 'energy', 'consumables')
SUCCESS = {'calculated', 'conditional_estimate', 'provisional_estimate'}


def require_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + ' must be a nonempty string')
    return value


def prepare(document):
    """Adapt state/configuration namespaces without guessing any quantity or yield."""
    op = deepcopy(document.get('operation_context'))
    if not isinstance(op, dict):
        raise ValueError('operation_context object is required')
    for name in ('operation_id', 'part_id', 'route_id', 'name'):
        require_text(op.get(name), name)
    parameters = deepcopy(op.get('parameters', {}))
    if not isinstance(parameters, dict):
        raise ValueError('parameters must map names to observations')
    for name in parameters:
        if name.startswith(('incoming.', 'target.', 'tool.')):
            raise ValueError('Reserved state/tool parameter namespace: ' + name)
    incoming = deepcopy(document.get('incoming_material_states', []))
    if not isinstance(incoming, list):
        raise ValueError('incoming_material_states must be a list')
    target = deepcopy(document.get('target_output', {}))
    if not isinstance(target, dict):
        raise ValueError('target_output must be an object')
    machine = deepcopy(document.get('machine_configuration'))
    if machine is not None:
        if not isinstance(machine, dict):
            raise ValueError('machine_configuration must be an object or null')
        require_text(machine.get('manufacturer'), 'manufacturer')
        require_text(machine.get('model'), 'model')
        if 'selected_machine' in op and op['selected_machine'] != machine:
            raise ValueError('Conflicting selected machine and machine_configuration')
        op['selected_machine'] = machine
    else:
        machine = deepcopy(op.get('selected_machine'))
    tool = deepcopy(document.get('tool_configuration'))
    seen = set()

    def inputs(prefix, values, pointer, tool_scope=False):
        if not isinstance(values, dict):
            raise ValueError(pointer + ' parameters must be an object')
        for name, value in values.items():
            require_text(name, 'parameter name')
            if not isinstance(value, dict):
                raise ValueError('Structured measurement required: ' + prefix + name)
            obs = deepcopy(value)
            obs.setdefault('source_pointer', pointer + '/parameters/' + name)
            if tool_scope:
                if not machine:
                    raise ValueError('Tool numerical parameters require their machine/configuration identity')
                if obs.get('machine') is not None and obs['machine'] != identity(machine):
                    raise ValueError('Tool parameter belongs to a different machine configuration')
                obs['machine'] = identity(machine)
                obs['tool'] = {k: tool.get(k) for k in ('tool_id', 'configuration')}
            if prefix + name in parameters:
                raise ValueError('Colliding state/tool parameter path: ' + prefix + name)
            parameters[prefix + name] = obs

    for index, state in enumerate(incoming):
        state_id = require_text(state.get('state_id'), 'incoming state_id')
        if state_id in seen:
            raise ValueError('State IDs must be unique')
        seen.add(state_id)
        inputs('incoming.' + state_id + '.', state.get('parameters', {}), '/incoming_material_states/' + str(index))
    inputs('target.', target.get('parameters', {}), '/target_output')
    if tool is not None:
        if not isinstance(tool, dict):
            raise ValueError('tool_configuration must be an object or null')
        require_text(tool.get('tool_id'), 'tool_id')
        inputs('tool.', tool.get('parameters', {}), '/tool_configuration', tool_scope=True)
    op['parameters'] = parameters
    op['product_state'] = dict(op.get('product_state', {}), incoming_states=incoming, target_output=target,
                               tool_configuration=tool)
    op.setdefault('assumptions', [])
    contracts = deepcopy(document.get('result_contract', []))
    if not isinstance(contracts, list) or len(contracts) > 64:
        raise ValueError('result_contract must contain at most 64 entries')
    ids = set()
    for entry in contracts:
        ident = require_text(entry.get('id'), 'result id')
        if ident in ids:
            raise ValueError('Duplicate result id: ' + ident)
        ids.add(ident)
        require_text(entry.get('category'), 'category')
        require_text(entry.get('meaning'), 'meaning')
        applicability = entry.setdefault('applicability', 'required')
        if applicability not in {'required', 'not_applicable', 'unknown'}:
            raise ValueError('Unknown applicability: ' + applicability)
        if applicability == 'not_applicable':
            require_text(entry.get('rationale'), 'not_applicable rationale')
            if entry.get('binding'):
                raise ValueError('A not-applicable result cannot also bind a calculation')
        elif applicability == 'required':
            require_text(entry.get('unit'), 'result unit')
            require_text(entry.get('quantity_basis'), 'quantity_basis')
            binding = require_text(entry.get('binding'), 'calculation output binding')
            if not binding.startswith('@') or '.' not in binding:
                raise ValueError('Result bindings must be @request_id.output, never copied target quantities')
            if entry['category'] == 'acceptance_yield' and entry.get('yield_basis') not in {'mass', 'count'}:
                raise ValueError('acceptance_yield requires yield_basis mass or count')
    return op, contracts


def withhold_double_counted_energy(records):
    """Don't add useful-work energy on top of whole-machine input (it's already in there)."""
    def boundary_class(record):
        return ((record.get('provenance') or {}).get('energy_boundary') or {}).get('class')
    def machine(record):
        value = (record.get('provenance') or {}).get('machine')
        return json.dumps(value, sort_keys=True) if value else None
    whole = {machine(r) for r in records if r.get('quantity') is not None and boundary_class(r) == 'whole_machine_input'}
    if not whole:
        return []
    withheld = False
    for record in records:
        if record.get('quantity') is not None and boundary_class(record) == 'useful_energy_conversion':
            if machine(record) is None or None in whole or machine(record) in whole:
                record.update(status='unknown', quantity=None,
                              reason='Useful-work energy withheld: whole-machine electrical input for the same machine already includes it')
                withheld = True
    return ['energy: useful-work energy not added to whole-machine electrical input of the same machine (would double count)'] if withheld else []


class UniversalOperationAgent:
    def __init__(self, folder, engine=None):
        self.folder = Path(folder)
        self.engine = engine or CalculationEngine(self.folder / 'step4', max_reselections=0,
            max_generation_attempts=0, provisional_store=self.folder / 'provisional_models')
        self.quantities = FlowQuantityCalculator()

    def simulate(self, document):
        source = deepcopy(document)
        op, contracts = prepare(source)
        # All model selection, numeric assumptions, reselection and generation stay in Step 4.
        execution = self.engine.run({'operations': [op]})
        calculation = execution['operations'][0]
        scenarios = calculation.get('scenarios', [])
        if not scenarios:
            scenarios = [dict(id='unresolved', results=[], assumptions=[], status='partial')]
        outcomes = [self._scenario(s, contracts, calculation, source) for s in scenarios]
        statuses = {o['status'] for o in outcomes}
        status = 'partial' if 'partial' in statuses else 'provisional' if 'provisional' in statuses else 'conditional' if 'conditional' in statuses else 'calculated_for_declared_contract'
        return dict(schema_version=VERSION, status=status, operation_id=op['operation_id'],
            part_id=op['part_id'], route_id=op['route_id'], name=op['name'],
            source_sha256=hashlib.sha256(json.dumps(source, sort_keys=True, allow_nan=False).encode()).hexdigest(),
            input_snapshot=source, machine_selection=calculation.get('machine_selection'),
            tool_configuration=deepcopy(source.get('tool_configuration')), scenarios=outcomes,
            step4_result=execution,
            handoff=dict(recipient='Manufacturing Systems Engineer', connection_status='available_via_coordinator',
                eventual_destination='route_state_planner.py', direct_planner_write=False,
                identity_fields=['part_id', 'route_id', 'operation_id', 'scenario_id', 'state_id', 'stream_id'],
                instruction='Select one scenario, preserve quantity bases, dispositions and evidence, and resolve partial results before updating a flowline.',
                yield_warning='Material retention includes formed rejects. Acceptance yield is separate and explicitly mass- or count-based. Never copy either alone into a combined route yield.'),
            scope='Single-operation simulation only; no decomposition, route choice, schedule or route/resource aggregation.',
            limitations=['A calculated result is not an observed production result.',
                'Coverage grows through Step 4 models and explicit result contracts; arbitrary processes are not guaranteed complete.',
                'No default 100% yield, zero loss, geometry or waste disposition is supplied.',
                'Scenarios and alternative resource models are returned separately, never summed.'])

    def _scenario(self, scenario, contracts, calculation, source):
        results = {r['id']: r for r in scenario.get('results', [])}
        unresolved = list(calculation.get('unresolved', []))
        if calculation.get('error'):
            unresolved.append(calculation['error'])
        categories = {name: [] for name in CATEGORIES}
        target_checks = {}
        stream_bindings = {}
        for entry in contracts:
            category = entry['category']
            record = dict(contract=deepcopy(entry), status='unknown', quantity=None, provenance=None)
            categories.setdefault(category, []).append(record)
            if entry['applicability'] == 'not_applicable':
                record.update(status='not_applicable', rationale=entry['rationale'])
                continue
            if entry['applicability'] == 'unknown':
                record['reason'] = entry.get('rationale', 'Applicability is unresolved')
                unresolved.append(entry['id'] + ': ' + record['reason'])
                continue
            request_id, output_name = entry['binding'][1:].split('.', 1)
            result = results.get(request_id)
            if not result or result.get('status') not in SUCCESS or output_name not in result.get('outputs', {}):
                record['reason'] = 'Step 4 output unavailable or failed validation: ' + entry['binding']
                if result: record['step4_missing'] = deepcopy(result.get('missing', []))
                unresolved.append(entry['id'] + ': ' + record['reason'])
                continue
            try:
                if category in {'outgoing_state','additions','scrap','reusable_remnants','losses','rejected_outputs'}:
                    previous = stream_bindings.get(entry['binding'])
                    if previous:
                        raise ValueError('One physical output cannot be counted twice in disjoint destinations: ' + previous)
                    stream_bindings[entry['binding']] = entry['id']
                if category == 'material_retention' and ('acceptance' in output_name or output_name == 'yield_fraction'):
                    raise ValueError('Acceptance/ambiguous yield cannot be mapped as material retention')
                if category == 'acceptance_yield':
                    if output_name in {'material_retention', 'yield_fraction'}:
                        raise ValueError('Retention/ambiguous yield cannot be mapped as acceptance yield')
                    if output_name.endswith(('_mass', '_count')) and not output_name.endswith('_' + entry['yield_basis']):
                        raise ValueError('Mass and count acceptance bases are not interchangeable')
                if category == 'scrap' and output_name.startswith('rejected_'):
                    raise ValueError('Rejected output disposition is not automatically scrap')
                quantity = result['outputs'][output_name]
                if category in {'material_retention', 'acceptance_yield'}:
                    resolve_value(quantity, Parameter('1', positive=False, maximum=1))
                if category == 'processing_time': resolve_value(quantity, Parameter('s', positive=False))
                if category == 'energy': resolve_value(quantity, Parameter('J', positive=False))
                converted = self.quantities.calculate('identity', [quantity], entry['unit'])
                record.update(status=result['status'], quantity=converted['quantity'], provenance=dict(
                    program='engineering_calculation_engine.py', request_id=request_id,
                    output_name=output_name, model=result.get('model'), model_status=result.get('model_status', 'registered'),
                    equation=result.get('equation', result.get('equations')), parameters=deepcopy(result.get('parameters')),
                    assumptions=deepcopy(result.get('assumptions', [])), lineage=deepcopy(result.get('lineage', [])),
                    validation=deepcopy(result.get('validation')), conversion=converted,
                    machine=deepcopy(result.get('machine')), model_file=result.get('model_file'),
                    energy_boundary=deepcopy(result.get('energy_boundary')), trace=deepcopy(result.get('trace'))))
                target_parameter = entry.get('target_parameter')
                if category == 'outgoing_state' and target_parameter:
                    target = source.get('target_output', {}).get('parameters', {}).get(target_parameter)
                    if target is None: raise ValueError('Unknown target parameter: ' + target_parameter)
                    check = validate_quantity_target(converted['quantity'], target, entry['unit'], entry.get('target_comparison','at_least'))
                    record['target_validation'] = check
                    target_checks[target_parameter] = check
                    if check['status'] != 'supported':
                        unresolved.append('Target not met or uncertain: ' + target_parameter)
            except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                record.update(status='unknown',quantity=None)
                record['reason'] = str(exc)
                unresolved.append(entry['id'] + ': ' + str(exc))
        unresolved.extend(withhold_double_counted_energy(categories.get('energy', [])))
        for record in categories.get('energy', []):
            trace = (record.get('provenance') or {}).get('trace') or {}
            if trace.get('status') == 'missing_relationship':
                unresolved.append('energy: ' + trace['missing_relationship'])
        for category in CATEGORIES:
            if not categories[category]:
                categories[category] = [dict(status='unknown', quantity=None, reason='No result contract supplied')]
                unresolved.append(category + ': no result contract supplied')
        for parameter in source.get('target_output', {}).get('parameters', {}):
            if parameter not in target_checks:
                unresolved.append('Target parameter not validated by outgoing result: ' + parameter)
        selection = calculation.get('machine_selection', {})
        if selection.get('candidate_shortfall'):
            unresolved.append('Evidence-first machine search evaluated fewer than five eligible configurations: '
                              + str(selection.get('eligible_candidates_evaluated',0)) + '/5; bounded search shortfall')
        if source.get('tool_configuration') and selection.get('replacement'):
            unresolved.append('Machine replaced: original tool configuration requires compatibility/rebinding review')
        failed = [r for r in scenario.get('results', []) if r.get('status') not in SUCCESS]
        for result in failed:
            unresolved.extend(str(m) for m in result.get('missing', []))
            if result.get('status') == 'validation_failed':
                unresolved.append('Physical validation failed: ' + result['id'])
        balance_records = [r for r in scenario.get('results', []) if 'mass_closure' in r.get('validation', {})]
        balance_status = ('passed' if balance_records and all(r['validation']['mass_closure'] == 'passed' for r in balance_records)
                          else 'failed_or_uncertain' if balance_records else 'not_calculated')
        if balance_status != 'passed':
            unresolved.append('Material balance: ' + balance_status)
        all_records = [r for group in categories.values() for r in group]
        has_provisional = any(r['status'] == 'provisional_estimate' for r in all_records)
        has_conditional = any(r['status'] == 'conditional_estimate' for r in all_records)
        status = 'partial' if unresolved or failed or any(r['status'] == 'unknown' for r in all_records) else 'provisional' if has_provisional else 'conditional' if has_conditional else 'calculated_for_declared_contract'
        return dict(scenario_id=scenario['id'], status=status, categories=categories,
            machine_compatibility=dict(status='unresolved' if selection.get('unresolved_compatibility_checks') else 'see_step4_selection',
                suitability=(selection.get('suitability') or {}).get('status'),
                checks=deepcopy(selection.get('unresolved_compatibility_checks', [])),
                limitation='Numerical completion does not confirm machine or tool suitability.'),
            outgoing_state=dict(state_id=source.get('target_output', {}).get('state_id'),
                calculated_properties=categories['outgoing_state'],
                target_validation=target_checks,
                target_requirements=deepcopy(source.get('target_output', {})),
                physical_properties_status='Only bound calculation outputs simulated; target geometry/condition is not automatically achieved.'),
            material_balance_status=balance_status, assumptions=deepcopy(scenario.get('assumptions', [])),
            completeness=dict(unresolved=list(dict.fromkeys(unresolved)),
                provisional_outputs=has_provisional, conditional_outputs=has_conditional,
                categories_resolved=[k for k,v in categories.items() if all(r['status'] != 'unknown' for r in v)]),
            aggregation_performed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--online', action='store_true', help='Enable bounded Step 4 local AI/evidence/reselection; offline by default')
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve(): parser.error('Input and output must differ')
    engine = None
    if args.online:
        from process_engineering_agent import configured_model, OllamaProcessModel
        from manufacturing_engineer import Discovery
        from engineering_evidence import MachineEvidence
        model = configured_model()
        if model:
            model.options.update(num_ctx=4096, num_thread=2)
            model.keep_alive = '60s'
        generation = OllamaProcessModel('qwen3:4b', num_ctx=4096, num_predict=1536, timeout=90, keep_alive='60s')
        generation.options['num_thread'] = 2
        folder = args.output.parent / 'step4'
        engine = CalculationEngine(folder, model=model,
            discovery=Discovery(folder/'discovery',model=model,max_pages=2,max_queries=2) if model else None,
            evidence=MachineEvidence(folder/'sources',allow_network=True),max_reselections=1,
            generation_model=generation,max_generation_attempts=1,generation_timeout=90,
            provisional_store=folder/'provisional_models')
    agent = UniversalOperationAgent(args.output.parent, engine=engine)
    result = agent.simulate(json.loads(args.input.read_text(encoding='utf-8-sig')))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    print(json.dumps(dict(status=result['status'], operation_id=result['operation_id'], output=str(args.output))))


if __name__ == '__main__':
    main()
