"""Export Programs 16-20 portable schemas and explicitly synthetic offline examples."""
from pathlib import Path
import hashlib
import json
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend'),str(ROOT/'tests')]
from work_instruction import cad_sequence_bridge as bridge, assembly_sequence_planner as search
from work_instruction import state_execution_checks as execution, state_motion_bridge as motion, start_position_planner as starts
import test_wi_search_program_samples as samples
import test_wi_assembly_sequence_planner as search_samples
import test_wi_state_execution_checks as execution_samples
import test_wi_state_motion_bridge as motion_samples
import test_wi_start_position_planner as start_samples


def write(path,data):
    destination=ROOT/path; destination.parent.mkdir(parents=True,exist_ok=True)
    destination.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')


def export():
    req=samples.request()
    exe=execution_samples.request()
    adapter=bridge.ValidationAdapter(req,execution_samples.request,execution_samples.handlers(exe))
    adapter(exe.journal,exe.intent,exe.proposed)
    search_req=search_samples.single_goal()
    search_req=search_req.validated_replace(limits=search_req.limits.validated_replace(max_solutions=1,max_seconds=300.))
    found=search.search(search_req,samples.validate)
    assert found.incumbent is not None
    motion_req=motion_samples.request()
    start_req=start_samples.request(motion_req.execution)
    entries=(
        (bridge,'search-validation-adapter','SEARCH_AND_VALIDATION_ADAPTER',req,adapter.audit[0]),
        (search,'assembly-sequence-search','ASSEMBLY_SEQUENCE_SEARCH',search_req,found),
        (execution,'action-validation-coordinator','ACTION_VALIDATION_COORDINATOR',exe,execution.check_state_execution(exe)),
        (motion,'state-installation-checks','STATE_SPECIFIC_INSTALLATION_CHECKS',motion_req,motion.check_installation(motion_req)),
        (starts,'starting-position-candidates','STARTING_POSITION_CANDIDATES',start_req,starts.generate_starts(start_req)))
    for module,slug,doc,request,result in entries:
        schemas=[]; examples=[]
        for kind,value in (('request',request),('result',result)):
            schema=f'schemas/work_instruction/{slug}-{kind}.v1.schema.json'
            write(schema,type(value).model_json_schema()); schemas.append(dict(class_name=type(value).__name__,path=schema))
            example=f'examples/work_instruction/{slug}-{kind}.v1.json'
            assert type(value).model_validate_json(value.model_dump_json())==value
            write(example,value.model_dump(mode='json'))
            examples.append(dict(class_name=type(value).__name__,path=example,purpose='Synthetic offline contract example; no native physical qualification or production approval.'))
        write(f'docs/{doc}_INDEX.json',dict(mindmap_bubble=module.OWNER_ID,implementation=Path(module.__file__).relative_to(ROOT).as_posix(),
            implementation_sha256=hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest(),documentation=f'docs/{doc}.txt',schemas=schemas,examples=examples,
            saved_result_lifecycle='Explicit upstream joining/geometry/catalogue reload; then structural validation with no downstream physics redispatch.'))
        print(slug+': schemas and examples round-tripped',flush=True)
    raw=samples.source.request()
    altered=raw.validated_replace(record_id='motion-catalogue',definitions=tuple(d.validated_replace(
        checks=tuple(c.validated_replace(owner_id=motion.OWNER_ID) for c in d.checks)) for d in raw.definitions))
    write('examples/work_instruction/search-source-catalogue-request.v1.json',raw.model_dump(mode='json'))
    write('examples/work_instruction/motion-source-catalogue-request.v1.json',altered.model_dump(mode='json'))
    write('schemas/work_instruction/search-frontier-checkpoint.v1.schema.json',search.SearchSnapshot.model_json_schema())
    write('schemas/work_instruction/validation-environment-manifest.v1.schema.json',execution.EnvironmentManifest.model_json_schema())


if __name__=='__main__': export()
