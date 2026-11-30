"""Exact frozen-mindmap integration inventory; never edits the architecture."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT/'docs/WORK_INSTRUCTION_INTEGRATION_LEDGER.json'
# Integration audit order, not a replacement for coordinator execution order.
ORDER = '''wi_contracts module_29 wi_settings plan_contract wi_plan wi_cad_entry
cad_source bom plan_intent joining_spec_input wi_recipe wi_manual_editor
module_61 cad_intake_validation cad_native_adapter cad_structure cad_metadata
module_53 module_54 module_56 cad_task_parts cad_task_features cad_output cad_coverage
cad_task_mates cad_task_fasteners cad_task_properties cad_task_fastener_locations
parse sem module_31 module_32 module_39 ai meter intake parsed plan_matcher wi_scene
ops_context workplace_context handling_context safety_sources cad_osha
wi_interfaces wi_proposals joining_calculations joining_tooling wi_joint_rules wi_reviewed_joining
wi_support_bridge wi_structural wi_base wi_selection wi_independent wi_independent_graph
wi_geometry_actions wi_loop wi_action_plan wi_prereq_bridge wi_precedence wi_state
wi_start wi_motion wi_state_motion wi_state_support wi_attach wi_execution wi_native
wi_sequence wi_search_bridge wi_independent_gap wi_review wi_output wi_adapter
wi_illustrations wi_generate wi_manual_graph wi_manual_adapter wi_manual_service
wi_decisions wi_run_records wi_pages wi_auto wi_auto_cli wi_action_motion'''.split()

ACTUAL = {
 'plan_matcher': ['work_instruction/cad_bom_matcher.py'],
 'plan_contract': ['work_instruction/assembly_requirements.py', 'routing_requirements.py'],
 'plan_intent': ['work_instruction/assembly_contracts.py', 'work_instruction/assembly_requirements.py'],
 'wi_recipe': ['work_instruction/assembly_contracts.py'],
 'parsed': ['work_instruction/plan.py'],
 'cad_source': [], 'bom': [], 'joining_spec_input': ['work_instruction/welding_input_bridge.py'], 'cad_output': [], 'wi_pages': [],
 'wi_settings': ['work_instruction/planning_settings.py'],
 'wi_manual_editor': ['work_instruction/manual_assembly_worksheet.py', 'work_instruction/manual_assembly_worksheet.html', 'work_instruction/manual_assembly_worksheet.js'],
 'wi_independent_graph': ['work_instruction/subassembly_planner.py', 'work_instruction/assembly_loop.py', 'work_instruction/assembly_precedence.py'],
 'wi_independent_gap': ['work_instruction/subassembly_planner.py', 'work_instruction/assembly_loop.py', 'work_instruction/assembly_action_plan.py', 'work_instruction/cad_sequence_bridge.py', 'work_instruction/assembly_plan_validation.py'],
}
SOURCE_CALLS = {
 'cad_intake_validation': 'cad_intake_validation.validate_cad_intake',
 'cad_native_adapter': 'cad_format_adapters.adapt_cad',
 'cad_structure': 'cad_assembly_structure.build_assembly_structure',
 'cad_metadata': 'cad_metadata_pmi.build_cad_metadata',
 'cad_task_parts': 'cad_part_catalog.build_part_catalog',
 'cad_task_features': 'cad_feature_recognition.build_part_features',
 'cad_coverage': 'cad_interpretation_coverage.build_interpretation_coverage',
}
UI = [
 {'id':'UI-1', 'connection':'CAD upload -> local HTTP host -> immutable source capture', 'files':['work_instruction/standalone_assets/app.js','work_instruction/standalone.py'], 'status':'verified', 'tests':['tests/test_wi_standalone_workflow.py','tests/test_wi_run_controls.py','docs/process_controls_visual_check/browser-check.json','docs/integration_conveyor_visual_check/acceptance-result.json']},
 {'id':'UI-2', 'connection':'Workflow request -> native coordinator adapter; settings schema and resolver preflight', 'files':['work_instruction/standalone.py','work_instruction/workflow_runtime.py','work_instruction/standalone_assets/index.html'], 'status':'verified_for_recorded_cases', 'tests':['tests/test_wi_settings_workflow_integration.py','tests/test_wi_standalone_workflow.py']},
 {'id':'UI-3', 'connection':'Native missing-input questions -> saved answers -> same-stage resume; explicit reruns create revisions', 'files':['work_instruction/standalone.py','work_instruction/standalone_assets/app.js'], 'status':'verified', 'tests':['tests/test_wi_standalone_workflow.py','tests/test_wi_missing_input_questions.py','docs/integration_conveyor_visual_check/saved-revision-check.json','docs/question_popup_visual_check/browser-check.json']},
 {'id':'UI-4', 'connection':'Native results -> stage reports / instruction viewer / downloads', 'files':['work_instruction/standalone.py','work_instruction/standalone_assets/app.js'], 'status':'engineering_review_viewer_verified_production_validation_pending', 'tests':['tests/check_standalone_workflow_browser.cjs','tests/check_review_draft_browser.cjs','tests/test_wi_review_draft.py','docs/review_draft_visual_check/browser-check.json','tests/test_wi_workflow_runtime.py::test_native_content_recipe_illustration_render_handoffs_preserve_real_owner_products']},
]


def architecture(root=ROOT):
    path=root/'Full_Process_Mindmap.html'
    raw=path.read_bytes()
    data=json.loads(re.search(r'const D=(.*?);\s*\n',raw.decode('utf-8')).group(1))
    ids=data['work_instruction_view']['node_ids']
    edges=[e for e in data['links'] if e['source'] in ids and e['target'] in ids]
    assert len(ids)==len(set(ids))==86, 'Frozen WI node set differs from the agreed 86 nodes'
    assert len(edges)==len({e['id'] for e in edges})==537, 'Frozen WI edge set differs from the agreed 537 connections'
    return data, ids, edges, sha256(raw).hexdigest()


def new_audit():
    return {'status':'unreviewed', 'code_evidence':[], 'tests':[], 'blocker':None}


def build(root=ROOT, previous=None):
    data, ids, edges, digest=architecture(root)
    assert len(ORDER)==86 and set(ORDER)==set(ids), 'Audit sequence must cover every frozen node exactly once'
    inventory=json.loads((root/'docs/WORKFLOW_CONNECTIONS.json').read_text(encoding='utf-8'))
    assert inventory['mindmap_sha256']==digest, 'Existing code-binding inventory refers to another architecture'
    bindings={n['id']:n for n in inventory['nodes']}
    assert set(bindings)==set(ids)
    previous=previous or {}
    old_nodes={n['id']:n for n in previous.get('nodes',[])}
    old_edges={e['id']:e for e in previous.get('connections',[])}
    nodes=[]
    for number,identity in enumerate(ORDER,1):
        n=data['nodes'][identity]; b=bindings[identity]
        frozen_path=n.get('path','')
        path=re.sub(r'\s*\(not created\)$','',frozen_path.removeprefix('Proposed: '))
        paths=ACTUAL.get(identity,[path] if (root/path).is_file() else [])
        assert all((root/p).is_file() for p in paths), (identity,paths)
        nodes.append({'number':number,'id':identity,'name':n['name'],'role':b['role'],
            'architecture_path':frozen_path,'implementation_files':paths,
            'declared_code_binding':SOURCE_CALLS.get(identity,b['binding']),
            'incoming_connections':[e['id'] for e in edges if e['target']==identity],
            'outgoing_connections':[e['id'] for e in edges if e['source']==identity],
            'audit':deepcopy(old_nodes.get(identity,{}).get('audit',new_audit()))})
    connections=[{'number':i,'id':edge['id'],'source':edge['source'],'target':edge['target'],
                  'architecture':deepcopy(edge),
                  'integration_owner_node':edge['target'],
                  'audit':deepcopy(old_edges.get(edge['id'],{}).get('audit',new_audit()))}
                 for i,edge in enumerate(edges,1)]
    return {'schema_version':'work-instruction-integration-ledger/1','architecture_file':'Full_Process_Mindmap.html',
            'architecture_sha256':digest,'node_count':86,'connection_count':537,
            'completion_rule':'All 86 nodes and 537 exact connections require explicit evidence. Registered bindings, diagnostic results and conditional omission are not completion.',
            'audit_order_rule':'Numbered order is for integration work. Original coordinators retain execution order, conditional paths and feedback. Each edge is checked under its target node.',
            'current_node_id':previous.get('current_node_id','wi_contracts'),
            'factory_acceptance':deepcopy(previous.get('factory_acceptance',{})),
            'nodes':nodes,'connections':connections,'ui_integrations_outside_mindmap_count':deepcopy(UI)}


def validate(ledger, root=ROOT):
    data,ids,edges,digest=architecture(root)
    assert ledger['architecture_sha256']==digest, 'Wrong architecture hash'
    nodes=ledger['nodes']; actual=ledger['connections']
    assert ledger['node_count']==len(nodes)==86 and {n['id'] for n in nodes}==set(ids), 'Missing, duplicate or extra nodes'
    assert ledger['connection_count']==len(actual)==537 and {e['id'] for e in actual}=={e['id'] for e in edges}, 'Missing, duplicate or extra connections'
    assert [n['number'] for n in nodes]==list(range(1,87)), 'Non-contiguous node sequence'
    assert [e['number'] for e in actual]==list(range(1,538)), 'Non-contiguous edge ledger'
    frozen={e['id']:e for e in edges}
    for e in actual:
        assert e['architecture']==frozen[e['id']], 'Changed frozen edge contract: '+e['id']
        assert (e['source'],e['target'])==(frozen[e['id']]['source'],frozen[e['id']]['target'])
        assert e['integration_owner_node']==e['target']
        if e['audit']['status']=='verified':
            assert e['audit']['code_evidence'] and e['audit']['tests'], 'Verified connection lacks evidence: '+e['id']
    for n in nodes:
        assert n['name']==data['nodes'][n['id']]['name']
        assert n['incoming_connections']==[e['id'] for e in edges if e['target']==n['id']]
        assert n['outgoing_connections']==[e['id'] for e in edges if e['source']==n['id']]
        if n['audit']['status']=='verified':
            owned=[e for e in actual if e['integration_owner_node']==n['id']]
            assert n['audit']['code_evidence'] and n['audit']['tests'], 'Verified node lacks evidence'
            assert all(e['audit']['status']=='verified' for e in owned), 'Verified node has unverified incoming edges'
    return {'nodes':len(nodes),'connections':len(actual),
            'verified_nodes':sum(n['audit']['status']=='verified' for n in nodes),
            'verified_connections':sum(e['audit']['status']=='verified' for e in actual)}


def cell(value):
    return str(value).replace('|','\\|').replace('\n',' ')


def render(ledger, root=ROOT):
    counts=validate(ledger,root)
    by_id={n['id']:n for n in ledger['nodes']}
    lines=['# Complete work-instruction integration sequence','',
      '**86 frozen mindmap nodes. 537 frozen connections. UI integrations are counted separately.**','',
      'This replaces the incomplete 59-entry checklist. Every shared program, helper, optional branch, data boundary and feedback path is included. Node numbers are the integration work order, not a new runtime scheduler. The existing instruction and CAD coordinators remain authoritative.','',
      'Some frozen nodes are data boundaries rather than executable files; their contract and owner still require integration checks. The frozen manual-worksheet node remains in the 86; extra standalone UI transport work is listed separately.','',
      ('**Full-graph integration audit complete: 86/86 nodes and 537/537 connections verified.**'
       if counts['verified_nodes']==86 and counts['verified_connections']==537 else
       '**Current full-graph audit position: '+str(by_id[ledger['current_node_id']]['number'])+' — '+by_id[ledger['current_node_id']]['name']+' (`'+ledger['current_node_id']+'`).**'),'',
      'For each row: inspect its incoming connections in [INTEGRATION_CONNECTIONS.md](INTEGRATION_CONNECTIONS.md); verify source data and consumer contract; wire missing calls using existing owners; test forward, rejection and relevant feedback behavior; record exact code and test evidence in the JSON ledger; only then mark the row verified and advance. Outgoing connections remain visible and are verified at their target row.','',
      'Existing tests and UI fixes remain valid scoped evidence. They do not prove all 537 connections. The exact graph audit starts with unreviewed statuses instead of silently promoting the earlier partial checklist.','',
      '| # | Frozen node ID | Program / boundary name | Actual file(s) or contract binding | Role | Incoming / outgoing | Audit status |',
      '|---|---|---|---|---|---|---|']
    for n in ledger['nodes']:
        files='; '.join('`'+p+'`' for p in n['implementation_files']) or n['declared_code_binding']
        lines.append('| '+ ' | '.join(map(cell,[n['number'],n['id'],n['name'],files,n['role'],str(len(n['incoming_connections']))+' / '+str(len(n['outgoing_connections'])),n['audit']['status']]))+' |')
    lines+=['','## Standalone UI integration — outside the 86 / 537 counts','','| ID | Connection | Status |','|---|---|---|']
    for u in ledger['ui_integrations_outside_mindmap_count']:lines.append('| '+ ' | '.join(map(cell,[u['id'],u['connection'],u['status']]))+' |')
    lines+=['','## Files and evidence','',
      '- [INTEGRATION_CONNECTIONS.md](INTEGRATION_CONNECTIONS.md): all 537 exact connection IDs, owners, handoff descriptions and audit status.',
      '- [Machine-readable ledger](docs/WORK_INSTRUCTION_INTEGRATION_LEDGER.json): original edge input/output/notes, code evidence, tests and blockers. This is the editable progress record.',
      '- `tools/build_work_instruction_integration_ledger.py`: validates the exact frozen graph and regenerates both readable files while preserving audit evidence.',
      '- [BUILD_STATUS.md](BUILD_STATUS.md): implementation/test history and assembly-specific acceptance limitations.',
      '',f"Graph audit coverage recorded: {counts['verified_nodes']}/86 nodes and {counts['verified_connections']}/537 connections verified. This measures the new explicit edge audit, not whether backend programs exist."]
    acceptance=ledger.get('factory_acceptance',{})
    if acceptance:
        lines+=['','## Conveyor factory acceptance','',
            'Status: **'+acceptance['status']+'**. [Actual run and blockers]('+acceptance['result_file']+'). Integration audit counts do not establish factory acceptance or production release.']
    (root/'INTEGRATION_SEQUENCE.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    lines=['# Complete work-instruction connection ledger','',
      '**537 exact frozen connections; no standalone UI edges added.**','',
      'Source: `Full_Process_Mindmap.html`. Forward flow, feedback, dependencies and conditional paths are all retained. Read the JSON ledger for the complete original input/output contract and detailed evidence. A binding is not a passing integration test.','',
      '| # | Exact connection ID | Source node (#) | Target / integration owner (#) | Kind | Feedback | Purpose | Status | Code evidence | Test evidence |',
      '|---|---|---|---|---|---|---|---|---|---|']
    for e in ledger['connections']:
        a=e['architecture'];audit=e['audit']
        lines.append('| '+ ' | '.join(map(cell,[e['number'],e['id'],e['source']+' (#'+str(by_id[e['source']]['number'])+')',e['target']+' (#'+str(by_id[e['target']]['number'])+')',a.get('kind',''),a.get('feedback',False),a.get('purpose',''),audit['status'],'; '.join(audit['code_evidence']),'; '.join(audit['tests'])]))+' |')
    (root/'INTEGRATION_CONNECTIONS.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def main():
    previous=json.loads(LEDGER.read_text(encoding='utf-8')) if LEDGER.exists() else None
    ledger=build(previous=previous)
    result=validate(ledger)
    LEDGER.write_text(json.dumps(ledger,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    render(ledger)
    print(json.dumps(result))

if __name__=='__main__':main()
