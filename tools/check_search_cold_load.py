"""Cold-process owner reload followed by Programs 16-20 saved artifact checks."""
from pathlib import Path
import json
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend')]
from work_instruction import assembly_joint_rules as joining, geometry_actions as geometry, assembly_action_plan as catalogue
from work_instruction import cad_sequence_bridge as bridge, assembly_sequence_planner as search
from work_instruction import state_execution_checks as execution, state_motion_bridge as motion, start_position_planner as starts


def read(slug,kind): return (ROOT/f'examples/work_instruction/{slug}-{kind}.v1.json').read_text(encoding='utf-8')


def load_catalogue(prefix,plan):
    raw=json.loads(read(prefix+'-source-catalogue','request'))
    value=raw['joining']['validation']
    joining.reload_validation(json.dumps(value),joining.ValidationRequest.model_validate(value['request']))
    value=raw['geometry']
    geometry.reload_geometry_actions(json.dumps(value),geometry.GeometryRequest.model_validate(value['request']))
    catalogue.reload_catalogue(json.dumps(plan),catalogue.CatalogueRequest.model_validate(raw))


load_catalogue('search',json.loads(read('search-validation-adapter','request'))['journal']['plan'])
load_catalogue('motion',json.loads(read('state-installation-checks','request'))['execution']['journal']['plan'])


def forbidden(*args,**kwargs): raise AssertionError('Downstream domain redispatch forbidden')


joining._derive=forbidden
geometry._derive=forbidden
catalogue.build_catalogue=forbidden
entries=(('search-validation-adapter',bridge.SearchInput,bridge.ValidationAudit),
         ('assembly-sequence-search',bridge.SearchInput,search.SearchOutcome),
         ('action-validation-coordinator',execution.CheckExecutionRequest,execution.ExecutionResult),
         ('state-installation-checks',motion.InstallationRequest,motion.InstallationResult),
         ('starting-position-candidates',starts.StartRequest,starts.StartResult))
for slug,request_type,result_type in entries:
    request=request_type.model_validate_json(read(slug,'request'))
    result=result_type.model_validate_json(read(slug,'result'))
    if slug=='assembly-sequence-search': search._verify_snapshot(request,result.snapshot)
    if slug=='starting-position-candidates': starts.verify_result(result)
    print(slug+': cold saved request/result verified without domain redispatch',flush=True)
