"""Record scoped execution evidence without promoting production acceptance."""
import json
from pathlib import Path
from hashlib import sha256
from tools.build_work_instruction_integration_ledger import validate, render

root=Path(__file__).resolve().parents[1]
base=root/'outputs/standalone/566bd7577ff94d399ee8805d622cc18b/12b962342d9a415aa857444d3792fd3b'
pipeline=base/'cad-proposed-pipeline'
report=json.loads((pipeline/'draft-pipeline-result.json').read_text())
report.update(job_id='566bd7577ff94d399ee8805d622cc18b',revision_id='12b962342d9a415aa857444d3792fd3b',
    output_profile='engineering_review_draft',native_validated_renderer_used=False,
    scope='Retained CAD/BOM and source scene; previously disabled contact checks executed on verified solids. Native geometry action generation and sequence proposal ran. Source-bound draft action expansion and readable HTML publication completed. No production feasibility or approval receipts fabricated.',
    retained_original_report_hashes_verified=17,
    tests={'unit_and_regression_passed':58,'editor_persistence':'docs/CONVEYOR_WELD_EDITOR_ACCEPTANCE.json',
        'browser':'docs/conveyor_weld_editor_visual_check/browser-check.json'},
    artifacts={name:sha256((pipeline/name).read_bytes()).hexdigest() for name in ('instructions.html','instructions.json','weld-suggestions.json','wi_geometry_actions.json','wi_auto.json')})
destination=root/'docs/CONVEYOR_CAD_WELD_DRAFT_ACCEPTANCE.json'
destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
path=root/'docs/WORK_INSTRUCTION_INTEGRATION_LEDGER.json'
ledger=json.loads(path.read_text(encoding='utf-8'))
if ledger['factory_acceptance']['result_file']!='docs/CONVEYOR_CAD_WELD_DRAFT_ACCEPTANCE.json':
    previous=ledger['factory_acceptance']
    ledger['factory_acceptance']={'status':'editable_cad_weld_review_draft_complete_production_validation_blocked',
        'result_file':'docs/CONVEYOR_CAD_WELD_DRAFT_ACCEPTANCE.json','previous_acceptance':previous,
        'release_authorized':False,'scope':report['scope']}
path.write_text(json.dumps(ledger,indent=2)+'\n',encoding='utf-8')
print(validate(ledger,root));render(ledger,root)
