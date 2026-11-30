"""Run the existing four-operation copper busbar route through the flowline service.

Discovery is enabled unless --offline is supplied. This is an evidence-seeking
integration run, not a source of invented machine constants or default yields.
All numerical calculations remain in Step 4. Runs sequentially with bounded
local-model context, CPU threads, network search and flowline iterations.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time

os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engineering_calculation_engine import CalculationEngine
from engineering_evidence import MachineEvidence
from manufacturing_systems_engineer import ManufacturingSystemsEngineer
from universal_operation_agent import UniversalOperationAgent


def make_report(result, expected_ids):
    """Summarize dispatched operations separately from numerical validation."""
    scenarios = []
    for scenario in result.get('scenarios', []):
        rows = []
        for operation_key, execution in scenario.get('operations', {}).items():
            operator_result = execution.get('result', {})
            outcome = execution.get('selected_scenario') or {}
            categories = outcome.get('categories', {})
            discovery = scenario.get('discovery', {}).get(operation_key, {})
            step4_operations = operator_result.get('step4_result', {}).get('operations', [])
            sources = sorted({evidence['url'] for candidate in discovery.get('candidates', [])
                for evidence in candidate.get('evidence', []) if evidence.get('url')})
            rows.append({
                'operation_key':operation_key,
                'operation_id':operator_result.get('operation_id'),
                'name':operator_result.get('name'),
                'operator_status':operator_result.get('status'),
                'material_execution_status':execution.get('material_execution_status'),
                'mass_balance_status':outcome.get('material_balance_status', 'not_calculated'),
                'machine_discovery_status':discovery.get('status'),
                'machine_candidates':len(discovery.get('candidates', [])),
                'selected_machine':(operator_result.get('machine_selection') or {}).get('selected'),
                'machine_suitability':((operator_result.get('machine_selection') or {}).get('suitability') or {}).get('status'),
                'source_urls':sources,
                'discovery_gap':discovery.get('gap'),
                'assumption_resolution':[r.get('assumption_resolution') for r in step4_operations
                    if r.get('assumption_resolution') is not None],
                'energy':[{'status':r.get('status'), 'quantity':r.get('quantity'),
                           'reason':r.get('reason')} for r in categories.get('energy', [])],
                'material_quantities':{k:[dict(status=r.get('status'),quantity=r.get('quantity'),provenance=r.get('provenance')) for r in categories.get(k,[])]
                    for k in ('required_inputs','outgoing_state','scrap','reusable_remnants','losses','rejected_outputs','material_retention','acceptance_yield','processing_time')},
                'contextual_scenario':scenario.get('contextual_scenarios',{}).get(operation_key),
                'unresolved':outcome.get('completeness', {}).get('unresolved', [])})
        dispatched = {row['operation_id'] for row in rows}
        raw_material = scenario.get('raw_material_demand', [])
        finals = scenario.get('final_output', [])
        energy = scenario.get('aggregates', {}).get('batch', {}).get('energy', {})
        demand_ok = bool(raw_material) and all(r.get('status') == 'resolved' for r in raw_material)
        material_ok = (bool(rows) and all(r['material_execution_status'] == 'simulated'
            and r['mass_balance_status'] == 'passed' for r in rows)
            and bool(finals) and all(r.get('status') == 'simulated' for r in finals))
        energy_ok = energy.get('status') == 'calculated_subtotal' and bool(energy.get('totals'))
        scenarios.append({
            'scenario_id':scenario.get('scenario_id'), 'status':scenario.get('status'),
            'engineering_status':scenario.get('engineering_status','not_assessed'),
            'product_status':scenario.get('product_status','not_assessed'),
            'machine_suitability':scenario.get('machine_suitability'),
            'engineering_acceptance':scenario.get('engineering_acceptance'),
            'complete_product_energy':scenario.get('complete_product_energy'),
            'result_status':scenario.get('result_status'),
            'operations_expected':len(expected_ids), 'operations_dispatched':len(rows),
            'all_expected_operations_dispatched':set(expected_ids).issubset(dispatched),
            'missing_operation_ids':sorted(set(expected_ids) - dispatched),
            'planner_status':scenario.get('material_plan', {}).get('status'),
            'feedback_iterations':len(scenario.get('iterations', [])),
            'converged':scenario.get('converged'),
            'backward_demand_check':'supported' if demand_ok else 'unresolved',
            'forward_balance_check':'supported' if material_ok else 'unresolved',
            'energy_accounting_check':'supported' if energy_ok else 'unresolved',
            'numerical_validation_status':'supported_for_declared_boundary' if demand_ok and material_ok and energy_ok else 'partial_not_numerically_validated',
            'final_output':finals, 'raw_material_demand':raw_material,
            'batch_energy':energy, 'operations':rows,
            'batch_aggregates':scenario.get('aggregates',{}).get('batch'),
            'numerical_completeness':scenario.get('numerical_completeness'),
            'unresolved':scenario.get('unresolved', [])})
    return {'status':result.get('status'), 'engineering_status':result.get('engineering_status','not_assessed'),
        'product_status':result.get('product_status','not_assessed'),
        'machine_suitability':result.get('machine_suitability','not_assessed'), 'batch_id':result.get('batch_id'), 'scenarios':scenarios,
        'limitations':result.get('limitations',[]),
        'interpretation':'Dispatching all operations tests service integration. It does not establish numerical material/energy completeness when required inputs remain unknown.'}


def write_text_report(report, path):
    """Human-readable audit alongside full source/parameter lineage in JSON."""
    lines=['BUSBAR FLOWLINE — SCENARIO AUDIT',
        'Unsupported generated inputs are hypothetical sensitivity choices, not measured production estimates.',
        'Final demand: one reporting piece with 0.18 kg retained copper. Production order quantity was not supplied.',
        'Numerical completeness, machine suitability and source quality are separate.', '']
    for scenario in report['scenarios']:
        status=scenario.get('result_status') or {}
        lines += ['Scenario: '+scenario['scenario_id'],
            'Result: '+status.get('headline','not assessed'),
            'Numerical: '+str(status.get('numerical'))+'; product coverage: '+str((status.get('product_coverage') or {}).get('status'))
                +'; machine suitability: '+str(status.get('machine_suitability'))
                +'; evidence: '+str((status.get('evidence_quality') or {}).get('status'))
                +'; assumptions: '+str((status.get('assumptions') or {}).get('status')),
            *['Limitation: '+l for l in status.get('limitations',[])],
            'Overall: '+scenario['status'],
            'Engineering: '+scenario.get('engineering_status','not_assessed')+'; product: '+scenario.get('product_status','not_assessed'),
            'Machine suitability: '+str((scenario.get('machine_suitability') or {}).get('overall','not_assessed')),
            'Engineering review: '+json.dumps(scenario.get('engineering_acceptance') or {}),
            'Numerical checks: '+json.dumps(scenario.get('numerical_completeness') or {}),
            'Raw material demand: '+json.dumps(scenario['raw_material_demand'],ensure_ascii=False), '']
        for row in scenario['operations']:
            context=row.get('contextual_scenario') or {}
            lines += [str(row['name']), 'Machine: '+json.dumps(row['selected_machine'],ensure_ascii=False)+' ('+str(row.get('machine_suitability') or 'no machine')+')',
                'Discovery: '+str(row['machine_discovery_status']),
                'Source URLs: '+(', '.join(row['source_urls']) or 'No source-supported machine found within the search budget'),
                'Scenario: '+context.get('status','not_generated')+'; '+str(context.get('reason') or ''),
                'Recipe/choices (all unsupported unless separately sourced): '+json.dumps(context.get('proposal'),ensure_ascii=False)]
            for category,entries in row.get('material_quantities',{}).items():
                lines.append(category+': '+json.dumps([dict(status=r['status'],quantity=r['quantity']) for r in entries],ensure_ascii=False))
            lines += ['Energy: '+json.dumps(row['energy'],ensure_ascii=False),
                'Suitability checks: '+json.dumps(context.get('machine_checks',[]),ensure_ascii=False),
                'Remaining inputs: '+json.dumps(row['unresolved'],ensure_ascii=False),'']
        lines += ['BATCH AGGREGATES ('+('complete for the declared scope' if status.get('complete_product_result') else
                  'subtotal only, not a complete-product result')+')',
            json.dumps(scenario.get('batch_aggregates'),indent=2,ensure_ascii=False),'',
            'UNRESOLVED FLOWLINE REQUIREMENTS',*scenario['unresolved'],'']
    lines += ['PROGRAMS', 'manufacturing_engineer.py -> engineering_evidence.py / specification_attribution.py',
        'engineering_calculation_engine.py contextual_scenario -> engineering_models.py',
        'manufacturing_systems_engineer.py -> universal_operation_agent.py -> Step 4 -> route_state_planner.py feedback',
        'Full exact input values, units, equations, source receipts and scenario hashes: flowline_result.json',
        'Run configuration: '+json.dumps(report.get('test_run',{}),ensure_ascii=False)]
    path.write_text('\n'.join(lines),encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=ROOT / 'examples' / 'copper_busbar_flowline.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs' / 'copper-busbar-flowline' / 'flowline_result.json')
    parser.add_argument('--offline', action='store_true', help='Disable network and local-model calls; retain explicit partial quantities.')
    parser.add_argument('--hypothetical', action='store_true', help='Opt in to context-generated, explicitly unsupported sensitivity scenarios.')
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error('Input and output must differ')
    document = json.loads(args.input.read_text(encoding='utf-8-sig'))
    if args.hypothetical:
        document['contextual_scenario_policy'] = dict(allow_hypothetical=True, allow_hypothetical_equipment=True)
    operations = document['planner_input']['process_engineering']['operations']
    if len(operations) != 4:
        parser.error('This copper busbar test requires the preserved four-operation route')
    folder = args.output.parent
    folder.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    progress_path = folder / 'test_progress.jsonl'

    def emit(event, **values):
        record = {'event':event, 'elapsed_seconds':round(time.monotonic() - started, 2), **values}
        line = json.dumps(record, ensure_ascii=False)
        print(line, flush=True)
        with progress_path.open('a', encoding='utf-8') as stream:
            stream.write(line + '\n')

    model = discovery = generation = None
    if not args.offline:
        from manufacturing_engineer import Discovery
        from process_engineering_agent import configured_model, OllamaProcessModel
        model = configured_model()
        if model is not None:
            model.timeout = 90
            model.options.update(num_ctx=4096, num_predict=700, num_thread=2)
            model.keep_alive = '60s'
        # Generation remains a Step 4 fallback for missing applicable models.
        # It must not be used to invent values for absent numerical inputs.
        generation = OllamaProcessModel('qwen3:4b', timeout=40, num_ctx=4096,
                                         num_predict=1536, keep_alive='60s')
        generation.options['num_thread'] = 2

        class ProgressDiscovery(Discovery):
            def family(self, operation, family):
                detail = {'operation_id':operation['operation_id'], 'operation':operation.get('name'),
                          'equipment_family':family.get('name')}
                emit('discovery_started', **detail)
                try:
                    found = super().family(operation, family)
                except Exception as exc:
                    emit('discovery_failed', error=str(exc), **detail)
                    raise
                emit('discovery_finished', status=found.get('status'),
                    candidates=len(found.get('candidates', [])), attempts=len(found.get('attempts', [])), **detail)
                return found

        discovery = ProgressDiscovery(folder / 'discovery', model=model, max_pages=3, max_queries=2)
    engine = CalculationEngine(folder / 'step4', model=model, discovery=discovery,
        evidence=MachineEvidence(folder / 'technical_sources', allow_network=not args.offline),
        max_reselections=0 if args.offline else 2, generation_model=generation,
        max_generation_attempts=0 if args.offline else 1, generation_timeout=40,
        provisional_store=folder / 'provisional_models',
        resolve_missing_assumptions=not args.offline and not args.hypothetical, max_assumption_calls=8 if args.hypothetical else 4)

    class ProgressOperator(UniversalOperationAgent):
        def simulate(self, request):
            operation_id = request['operation_context']['operation_id']
            emit('operation_simulation_started', operation_id=operation_id)
            try:
                output = super().simulate(request)
            except Exception as exc:
                emit('operation_simulation_failed', operation_id=operation_id, error=str(exc))
                raise
            emit('operation_simulation_finished', operation_id=operation_id,
                 status=output.get('status'), scenarios=len(output.get('scenarios', [])))
            return output

    operator = ProgressOperator(folder / 'operation_runs', engine=engine)
    service = ManufacturingSystemsEngineer(folder, discovery=discovery,
        operator=operator, max_iterations=2, max_families=1)
    emit('starting', operations=len(operations), machine_discovery_enabled=not args.offline,
         input=str(args.input), output=str(args.output))
    result = service.run(document)
    result['test_run'] = {
        'created_at_utc':datetime.now(timezone.utc).isoformat(),
        'elapsed_seconds':round(time.monotonic() - started, 2),
        'program':str(Path(__file__).resolve()),
        'input':str(args.input.resolve()),
        'expected_operation_ids':[op['operation_id'] for op in operations],
        'machine_discovery_enabled':not args.offline,
        'resource_budget':{
            'parallel_operations':1, 'flowline_iterations':2,
            'initial_equipment_families_per_operation':1,
            'discovery_pages_per_family':3, 'discovery_queries_per_family':2,
            'local_model_context_tokens':4096, 'local_model_threads':2,
            'local_model_request_timeout_seconds':90,
            'supported_assumption_suggestion_calls':0 if args.offline or args.hypothetical else 4,
            'contextual_scenario_calls_including_repairs':8 if args.hypothetical and not args.offline else 0,
            'machine_reselection_rounds_per_step4_run':0 if args.offline or args.hypothetical else 1,
            'new_model_generation_attempts':0 if args.offline else 1},
        'assumption_loop_status':'Opt-in contextual scenarios use registered Step 4 equations, mandatory common inputs and at most one targeted repair per proposal within a global eight-call budget. Generated inputs are unsupported sensitivity choices, not empirical estimates.' if args.hypothetical else 'Existing supported assumption bases only; no empirical defaults invented.',
        'discovery_scope':'Only the first equipment family per operation is initially searched to limit laptop load. Step 4 evaluates up to five distinct candidates or records bounded discovery exhaustion before assumptions. Compound-operation capability coverage remains unresolved.',
        'basis':'One-piece reporting scenario with 0.18 kg retained copper from the BOM. '+('Unsupported geometry, yield, power and duration may be proposed as labeled hypothetical sensitivity choices; see contextual_scenarios.' if args.hypothetical else 'No numerical yield, geometry, time, power or waste input invented.'),
        'interpretation':'A partial result documents unresolved material balance or energy inputs; it is not evidence of zero consumption or 100% yield.'}
    report = make_report(result, [op['operation_id'] for op in operations])
    report['test_run'] = result['test_run']
    report_path = folder / 'test_report.json'
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    write_text_report(report,folder/'BUSbar_SCENARIO_REPORT.txt')
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    emit('finished', status=result.get('status'), engineering_status=result.get('engineering_status'),
        product_status=result.get('product_status'), scenarios=[{k:s[k] for k in (
        'scenario_id', 'operations_dispatched', 'all_expected_operations_dispatched',
        'backward_demand_check', 'forward_balance_check', 'energy_accounting_check',
        'numerical_validation_status','engineering_status','product_status','complete_product_energy')} for s in report['scenarios']],
        output=str(args.output), report=str(report_path))


if __name__ == '__main__':
    main()
