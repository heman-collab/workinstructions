"""One-process checkpoint verification and final portable artifact regeneration."""
from pathlib import Path
import hashlib
import sys
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend'),str(ROOT/'tests'),str(ROOT/'tools')]
PROTECTED={'Full_Process_Mindmap.html':'eaf1ba69c4afe0dceba6d9e61ee7cc061d9b180cb3ad34a1cc0af1f5c37fdd9f',
           'run_workflow.py':'62e6bffd5d2311f90c565ba9e100ebe83b63f87f7130399f4a8d610072e6d3b6'}


def verify_protected():
    for name,digest in PROTECTED.items():
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,name+' changed'


verify_protected()
suite=['test_wi_cad_sequence_bridge.py','test_wi_assembly_sequence_planner.py','test_wi_state_execution_checks.py',
       'test_wi_state_motion_bridge.py','test_wi_start_position_planner.py','test_wi_search_checkpoint_regressions.py',
       'test_wi_search_independent_regressions.py','test_wi_assembly_loop.py','test_wi_assembly_action_plan.py',
       'test_wi_support_prerequisite_bridge.py','test_wi_assembly_precedence.py','test_wi_assembly_state.py',
       'test_wi_action_independent_regressions.py','test_wi_prerequisite_independent_regressions.py']
result=pytest.main(['-q','-W','error','-p','no:cacheprovider',*[str(ROOT/'tests'/name) for name in suite]])
if result: raise SystemExit(result)
from export_search_programs import export
export()
verify_protected()
print('Protected architecture and run_workflow.py unchanged',flush=True)
