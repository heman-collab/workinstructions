"""One-process focused verification and portable artifact regeneration."""
from pathlib import Path
import hashlib
import sys
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend'),str(ROOT/'tests'),str(ROOT/'tools')]
expected={'Full_Process_Mindmap.html':'eaf1ba69c4afe0dceba6d9e61ee7cc061d9b180cb3ad34a1cc0af1f5c37fdd9f',
          'run_workflow.py':'62e6bffd5d2311f90c565ba9e100ebe83b63f87f7130399f4a8d610072e6d3b6'}
for filename,digest in expected.items():
    assert hashlib.sha256((ROOT/filename).read_bytes()).hexdigest()==digest,filename+' changed'
suite=['test_wi_assembly_loop.py','test_wi_assembly_action_plan.py','test_wi_support_prerequisite_bridge.py',
       'test_wi_assembly_precedence.py','test_wi_assembly_state.py','test_wi_action_independent_regressions.py',
       'test_wi_prerequisite_independent_regressions.py']
result=pytest.main(['-q','-W','error','-p','no:cacheprovider',*[str(ROOT/'tests'/s) for s in suite]])
if result: raise SystemExit(result)
from export_planning_programs import export as export_upstream
from export_action_programs import export as export_actions
export_upstream()
export_actions()
for filename,digest in expected.items():
    assert hashlib.sha256((ROOT/filename).read_bytes()).hexdigest()==digest
print('Protected architecture and run_workflow.py unchanged',flush=True)
