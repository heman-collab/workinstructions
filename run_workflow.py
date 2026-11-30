"""Focused BOM -> process duties -> OEM machine discovery -> public PDF workflow."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT))
from app.services.bom_parser import parse_bom
from domain_packs.mechanical.reconstruction import reconstruct
from app.services.brochure_discovery import _discover_process_machines

STAGE_KEYS = {'01_parsed_bom.json': ('rows', 'source_sha256'),
              '02_reconstructed_processes.json': ('components', 'summary'),
              '05_flowline_input.json': ('planner_input', 'operation_contracts', 'scenarios'),
              '06_flowline_result.json': ('scenarios', 'engineering_status', 'product_status', 'result_status')}


def select_routes(components, routes=None):
    chosen, basis = {}, {}
    for component in components:
        ident = component['component_id']
        if 'cad_planning' in component:
            # Cached status flags are not authorization to execute a changed route.
            from domain_packs.mechanical.scope_coverage import component_scope
            checked = deepcopy(component)
            coverage = component_scope(checked)
            candidates = {f'{ident}:capability_candidates:{i}': r
                          for i, r in enumerate(checked.get('capability_candidates', []))}
            eligible = {key: r for key, r in candidates.items()
                        if r['scope_coverage']['status']=='covers_declared_scope'
                        and r['scope_coverage']['cad_scope_status']=='covered'}
            if len(checked['cad_planning']) != 1:
                reason = 'cad_multiple_definitions_require_separate_route_assignment'
                eligible = {}
            elif coverage['cad_scope_status'] != 'covered':
                reason = 'cad_coverage_incomplete'
                eligible = {}
            else:
                reason = 'no_covered_cad_route'
            if routes and ident in routes:
                requested = routes[ident]
                if requested not in eligible:
                    raise ValueError(f'{ident}: CAD route {requested!r} cannot be selected: {reason if not eligible else "route_missing_or_coverage_incomplete"}')
                chosen[ident], basis[ident] = requested, 'caller_selected_cad_coverage_validated'
            elif eligible:
                chosen[ident], basis[ident] = next(iter(eligible)), 'first_covered_cad_candidate_pending_review'
            else:
                basis[ident] = reason
        elif routes and ident in routes:
            chosen[ident], basis[ident] = routes[ident], 'caller_selected'
        elif component.get('reference_candidates'):
            chosen[ident], basis[ident] = ident + ':reference_candidates:0', 'first_reference_candidate_pending_review'
        elif component.get('capability_candidates'):
            chosen[ident], basis[ident] = ident + ':capability_candidates:0', 'first_capability_candidate_pending_review'
        else:
            basis[ident] = 'no_candidate_route'
    return chosen, basis


def run(bom, output, *, product_name='Mechanical product', context='generic', live=False,
        max_requests=None, workers=3, discovery=_discover_process_machines, leads=None,
        flowline=False, routes=None, process_model=None, quantities=None, cad_inputs=None, cost_inputs=None, assembly_inputs=None,
        assembly_planning_inputs=None):
    if assembly_inputs is not None and assembly_planning_inputs is not None:
        raise ValueError('Choose manual assembly_inputs or assembly_planning_inputs, not both')
    if assembly_planning_inputs is not None:
        from work_instruction.plan import validate_planning_input
        validate_planning_input(assembly_planning_inputs)
    if cad_inputs is not None and not isinstance(cad_inputs, dict):
        raise ValueError('cad_inputs must map prepared BOM component IDs to CAD entries')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    stages = []
    def save(name, payload):
        missing = [k for k in STAGE_KEYS.get(name, ()) if k not in payload]
        if missing:
            raise ValueError(name + ' does not meet its stage contract; missing ' + ', '.join(missing))
        text = json.dumps(payload, indent=2, ensure_ascii=False)
        (output/name).write_text(text, encoding='utf-8')
        stages.append({'file':name, 'sha256':hashlib.sha256(text.encode('utf-8')).hexdigest()})
    from model_metering import metered
    from app.services.description_model import configured_model as description_model
    description = metered(description_model(), output / 'model_calls')
    parsed = parse_bom(Path(bom), description_model=description)
    save('01_parsed_bom.json', parsed)
    cad_options = {'cad_inputs': cad_inputs} if cad_inputs else {}
    result = reconstruct(parsed, product_name=product_name, product_context=context, **cad_options)
    save('02_reconstructed_processes.json', result)
    cad_selection = None
    if any('cad_planning' in c for c in result['components']):
        chosen, basis = select_routes(result['components'], routes)
        cad_selection = {'selected_routes': chosen, 'selection_basis': basis,
            'components': {c['component_id']: c['scope_coverage'] for c in result['components'] if 'cad_planning' in c},
            'limitation': 'Coverage is not machine qualification or manufacturing feasibility. Multiple CAD definitions require separate route assignment.'}
        save('02_cad_route_selection.json', cad_selection)
    requests = result['process_machine_requests']
    if max_requests is not None and max_requests < 1:
        raise ValueError('max_requests must be positive')
    selected = requests if max_requests is None else requests[:max_requests]
    grouped = {}
    for original in selected:
        request = deepcopy(original)
        if leads and request['process'] in leads:
            request['product_page_urls'] = leads[request['process']]
        key = json.dumps({k: request.get(k) for k in ('process','material','industry','constraints','discovery_duty','product_page_urls')},sort_keys=True)
        if 'cad_definition_id' in request:
            key += json.dumps({k: request.get(k) for k in ('cad_definition_id','feature_id','feature_constraints')},sort_keys=True)
        grouped.setdefault(key, {'request':request,'origins':[]})['origins'].append(original)
    outcomes = {}
    if live:
        with ThreadPoolExecutor(max_workers=max(1,min(workers,4))) as pool:
            pending = {pool.submit(discovery,g['request']):key for key,g in grouped.items()}
            for future in as_completed(pending):
                key = pending[future]
                try:
                    outcomes[key] = future.result()
                except Exception as exc:
                    outcomes[key] = {'status':'discovery_error','machines':[], 'attempts':[], 'error':str(exc)}
    else:
        outcomes = {key:{'status':'not_run_offline','machines':[], 'attempts':[]} for key in grouped}
    discovery_rows = []
    brochure_rows = []
    for key, group in grouped.items():
        outcome = outcomes[key]
        for request in group['origins']:
            discovery_rows.append({'request_id':request['request_id'],'process':request['process'],
                'source_ids':request.get('source_ids',[]),'route_reference':request['route_reference'],**outcome})
            if 'cad_definition_id' in request:
                discovery_rows[-1]['cad_evidence'] = {k: deepcopy(request.get(k)) for k in
                    ('cad_definition_id','feature_id','feature_constraints','source_reference','source_face_ids','feature_qualification_status')}
            for machine in outcome.get('machines',[]):
                brochure_rows.append({'request_id':request['request_id'],
                    'source_ids':'; '.join(request.get('source_ids',[])),
                    'route_reference':json.dumps(request['route_reference'],sort_keys=True),
                    'process':request['process'],'machine_id':machine['id'],
                    'manufacturer':machine.get('manufacturer',''),'model':machine.get('model',''),
                    'oem_product_url':machine.get('oem_product_url',''),
                    'public_brochure_url':machine.get('source_url',''),
                    'document_sha256':machine.get('brochure',{}).get('document_sha256',''),
                    'raw_file':machine.get('brochure',{}).get('evidence',{}).get('raw_file',''),
                    'status':machine.get('selection_status',''), 'fit_status':machine.get('fit_status','')})
    save('03_machine_discovery.json', discovery_rows)
    save('04_public_brochures.json', brochure_rows)
    fields=['request_id','source_ids','route_reference','process','machine_id','manufacturer','model','oem_product_url','public_brochure_url','document_sha256','raw_file','status','fit_status']
    with (output/'04_public_brochures.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
        for row in brochure_rows:
            writer.writerow({k: "'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for k,v in row.items()})
    summary={'workflow':['BOM parsing','Manufacturing-process reconstruction','OEM machine/product discovery','Public OEM brochure retrieval and matching'],
        'source_bom_sha256':parsed['source_sha256'], 'live_discovery':live,
        'bom_rows':len(parsed['rows']), 'process_requests':len(requests),
        'submitted_route_requests':len(selected), 'unique_duties_submitted':len(grouped),
        'unsubmitted_request_ids':[r['request_id'] for r in requests[len(selected):]],
        'brochure_route_links':len(brochure_rows),
        'requests_without_accepted_brochures':[r['request_id'] for r in discovery_rows if not r.get('machines')],
        'energy_stage_enabled':flowline,'operation_agent_enabled':flowline,
        'scope_note':'Candidate routes require review. No OEM brochure is invented when discovery fails; offline does not attempt discovery.'}
    if flowline:
        summary['flowline']=run_flowline(result, output, save, live=live, routes=routes, process_model=process_model, quantities=quantities,
                                         ledger=getattr(description, 'ledger', None),
                                         batch_id='bom-'+parsed['source_sha256'][:12])
    if cad_selection is not None:
        summary['cad_route_selection'] = cad_selection
    if cost_inputs is not None:
        from project_cost_estimator import estimate_project
        cost_components=deepcopy(result)
        if quantities:
            for component in cost_components['components']:
                if component['component_id'] in quantities:
                    component['quantity_as_stated']=quantities[component['component_id']]
        costs=estimate_project(cost_components,cost_inputs,routes=routes)
        save('08_project_cost_estimate.json',costs)
        summary['project_cost']=costs
    if assembly_inputs is not None:
        from work_instruction.generate import generate_instructions, render_html
        instructions=generate_instructions(result,assembly_inputs)
        save('09_work_instructions.json',instructions)
        (output/'09_work_instructions.html').write_text(render_html(instructions),encoding='utf-8')
        summary['work_instruction']={'status':instructions['status'],'steps':len(instructions['steps']),
                                     'released':False,'category':'Work instruction'}
    if assembly_planning_inputs is not None:
        from work_instruction.plan import plan_instructions
        planning=plan_instructions(result,assembly_planning_inputs)
        save('09_assembly_planning.json',planning['diagnostics'])
        save('09_work_instructions.json',planning['instructions'])
        (output/'09_work_instructions.html').write_text(planning['html'],encoding='utf-8')
        summary['work_instruction']={'status':planning['instructions']['status'],
            'steps':len(planning['instructions']['steps']),'released':False,'category':'Work instruction',
            'mode':'planning','diagnostics':'09_assembly_planning.json'}
    summary['stages']=stages
    understanding=parsed.get('description_understanding_summary',{})
    summary['model_configuration']={'description':understanding.get('model'),'description_statuses':understanding.get('statuses'),
        'process_decomposition':(summary.get('flowline') or {}).get('process_decomposition','not_part_of_this_run')}
    (output/'RUN_SUMMARY.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False),encoding='utf-8')
    return summary


def run_flowline(reconstructed, output, save, *, live=False, routes=None, process_model=None, quantities=None, batch_id='bom', ledger=None):
    from route_reader import stage2_operations
    from flowline_contract import flowline_document
    from manufacturing_systems_engineer import ManufacturingSystemsEngineer
    from tools.run_busbar_flowline_test import make_report, write_text_report
    cad_ids = {c['component_id'] for c in reconstructed['components'] if 'cad_planning' in c}
    if cad_ids:
        from domain_packs.mechanical.scope_coverage import component_scope
        reconstructed = deepcopy(reconstructed)
        for component in reconstructed['components']:
            if component['component_id'] in cad_ids:
                component['scope_coverage'] = component_scope(component)
                component['cad_scope_status'] = component['scope_coverage']['cad_scope_status']
    chosen, basis = select_routes(reconstructed['components'], routes)
    operations = [o for o in stage2_operations(reconstructed) if chosen.get(o['part_id']) == o['route_id']]
    stock_only = {part: route for part, route in chosen.items() if part in cad_ids
                  and not any(o['part_id']==part for o in operations)}
    executable = {part: route for part, route in chosen.items() if part not in stock_only}
    cad_operations = [o for o in operations if o['part_id'] in cad_ids]
    bom_operations = [o for o in operations if o['part_id'] not in cad_ids]
    if process_model is None and live and (not cad_ids or bom_operations):
        from process_engineering_agent import configured_model
        process_model = configured_model()
    from model_metering import metered, MeteredModel
    process_model = (MeteredModel(process_model, ledger=ledger) if process_model is not None and ledger is not None
                     else metered(process_model, output / 'model_calls'))
    if process_model is not None and (not cad_ids or bom_operations):
        from process_engineering_agent import engineer_route
        planned = engineer_route({'operations':bom_operations if cad_ids else operations}, process_model)
        if planned['status'] != 'candidate_plan':
            raise ValueError('Process decomposition did not produce a plan: ' + '; '.join(planned.get('unresolved') or [planned['status']]))
        operations, decomposition = planned['operations'] + cad_operations, {'status':'model_decomposed', 'model':planned.get('model')}
    else:
        decomposition = {'status':'not_run', 'reason':'No process model configured or offline run; source route steps used as operations'}
    if cad_ids:
        decomposition['cad_sequence'] = 'validated_source_operations_preserved'
        decomposition['cad_operations_preserved'] = len(cad_operations)
    document = flowline_document(operations, reconstructed['components'], executable, batch_id, quantities)
    if cad_ids:
        document['cad_stock_covered_routes'] = stock_only
        document['cad_route_coverage'] = {c['component_id']: c['scope_coverage']
                                        for c in reconstructed['components'] if c['component_id'] in cad_ids}
        document['cad_selection_scope'] = 'Stock-covered routes have no creation operations; purchased-supply mass accounting is not calculated here.'
    document['route_selection_basis'] = basis
    document['process_decomposition'] = decomposition
    save('05_flowline_input.json', document)
    folder = output / 'flowline'
    search = None
    if live:
        from manufacturing_engineer import Discovery
        search = Discovery(folder / 'discovery', model=process_model, max_pages=3, max_queries=2)
    document['machine_search'] = 'live' if search else 'not_run_offline'
    coordinator = ManufacturingSystemsEngineer(folder, discovery=search, max_families=1)
    # Live discovery and technical evidence retrieval must share online mode.
    # Offline runs continue to use only explicitly supplied/cached evidence.
    coordinator.operator.engine.evidence.allow_network = bool(live)
    flow = coordinator.run(document)
    save('06_flowline_result.json', flow)
    report = make_report(flow, [o['operation_id'] for o in document['planner_input']['process_engineering']['operations']])
    write_text_report(report, output / '07_flowline_report.txt')
    return {'status':flow['status'], 'engineering_status':flow['engineering_status'], 'product_status':flow['product_status'],
            'headline':{k:v['headline'] for k,v in flow['result_status'].items()},
            'route_selection_basis':basis, 'process_decomposition':decomposition,
            'final_demand_basis':document['planner_input']['final_demand_basis'], 'missing_quantity':document['missing_quantity'],
            'machine_search':document['machine_search'],
            'model_calls':process_model.ledger.summary() if process_model is not None else None}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bom',required=True,type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'outputs/latest')
    parser.add_argument('--product-name',default='Mechanical product')
    parser.add_argument('--context',choices=['generic','battery'],default='generic')
    parser.add_argument('--live',action='store_true',help='Actually search product pages and retrieve public PDFs')
    parser.add_argument('--max-requests',type=int,help='Optional explicit partial-run cap; omitted requests are reported')
    parser.add_argument('--workers',type=int,choices=range(1,5),default=3)
    parser.add_argument('--leads',type=Path,help='Optional JSON: exact process name -> list of public product-page URLs; normal checks apply')
    parser.add_argument('--flowline',action='store_true',help='Also run selected routes through material, time and energy (stages 5-7)')
    parser.add_argument('--routes',type=Path,help='Optional JSON: component_id -> component_id:collection:index. CAD choices must pass coverage; BOM-only defaults retain reference priority')
    parser.add_argument('--quantities',type=Path,help='Optional JSON: component_id -> quantity; overrides the BOM quantity')
    parser.add_argument('--cad-inputs',type=Path,help='Optional JSON: prepared BOM component ID -> adapted CAD entries with link, stock, check and sequence declarations; not a STEP file')
    parser.add_argument('--cost-inputs',type=Path,help='Optional project cost currency, material prices and per-operation cost budgets')
    parser.add_argument('--assembly-inputs',type=Path,help='Optional explicit assembly parts, dependencies, methods, tools and acceptance checks')
    parser.add_argument('--assembly-planning-inputs',type=Path,help='Optional prepared assembly planning request, search/candidate, evidence and recipe declarations; mutually exclusive with --assembly-inputs')
    args=parser.parse_args()
    if args.assembly_inputs and args.assembly_planning_inputs:
        parser.error('Choose --assembly-inputs or --assembly-planning-inputs, not both')
    leads=json.loads(args.leads.read_text(encoding='utf-8')) if args.leads else None
    routes=json.loads(args.routes.read_text(encoding='utf-8')) if args.routes else None
    quantities=json.loads(args.quantities.read_text(encoding='utf-8')) if args.quantities else None
    cad_inputs=json.loads(args.cad_inputs.read_text(encoding='utf-8-sig')) if args.cad_inputs else None
    cost_inputs=json.loads(args.cost_inputs.read_text(encoding='utf-8-sig')) if args.cost_inputs else None
    assembly_inputs=json.loads(args.assembly_inputs.read_text(encoding='utf-8-sig')) if args.assembly_inputs else None
    assembly_planning_inputs=json.loads(args.assembly_planning_inputs.read_text(encoding='utf-8-sig')) if args.assembly_planning_inputs else None
    print(json.dumps(run(args.bom,args.output,product_name=args.product_name,context=args.context,
        live=args.live,max_requests=args.max_requests,workers=args.workers,leads=leads,
        flowline=args.flowline,routes=routes,quantities=quantities,cad_inputs=cad_inputs,cost_inputs=cost_inputs,assembly_inputs=assembly_inputs,
        assembly_planning_inputs=assembly_planning_inputs),indent=2))

if __name__=='__main__':
    main()
