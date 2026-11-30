"""Export Programs 11-15 schemas and synthetic offline contract examples."""
from pathlib import Path
import hashlib
import json
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend'),str(ROOT/'tests')]
from work_instruction import assembly_loop as compiler, assembly_action_plan as catalogue
from work_instruction import support_prerequisite_bridge as bridge, assembly_precedence as prerequisites, assembly_state as state
import test_wi_action_program_samples as samples
import test_wi_support_prerequisite_bridge as base_samples

def write(path,data):
    (ROOT/path).write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')

def export():
    compiler_request=samples.compiler_request(); compilation=compiler.compile_subassemblies(compiler_request)
    request=samples.request(); plan=catalogue.build_catalogue(request)
    base_request=base_samples.request(); base=bridge.handoff_prerequisites(base_request)
    constraints=prerequisites.normalize_plan(plan)
    initial=state.new_journal(plan,constraints); packet=samples.packet(initial)
    journal,event=state.transition(initial,packet)
    assert event.outcome.outcome=='accepted'
    entries=(
        (compiler,'subassembly-action-compiler','SUBASSEMBLY_ACTION_COMPILER',compiler_request,compilation),
        (catalogue,'assembly-action-catalogue','ASSEMBLY_ACTION_CATALOGUE',request,plan),
        (bridge,'base-prerequisite-handoff','BASE_TO_PREREQUISITE_HANDOFF',base_request,base),
        (prerequisites,'prerequisite-constraints','PREREQUISITE_CONSTRAINTS',constraints.request,constraints),
        (state,'assembly-state-transitions','ASSEMBLY_STATE_AND_TRANSITIONS',packet,journal),
    )
    for module,slug,doc,request,result in entries:
        schemas=[]; examples=[]
        for kind,value in (('request',request),('result',result)):
            schema=f'schemas/work_instruction/{slug}-{kind}.v1.schema.json'
            write(schema,type(value).model_json_schema()); schemas.append(dict(class_name=type(value).__name__,path=schema))
            path=f'examples/work_instruction/{slug}-{kind}.v1.json'
            # Saved artifacts must round-trip through their owner boundaries.
            type(value).model_validate_json(value.model_dump_json())
            write(path,value.model_dump(mode='json')); examples.append(dict(class_name=type(value).__name__,path=path,
                purpose='Synthetic contract example; no native physics run or production approval claimed.'))
        implementation=Path(module.__file__).relative_to(ROOT).as_posix()
        write(f'docs/{doc}_INDEX.json',dict(name=module.BUBBLE_NAME,mindmap_bubble=module.OWNER_ID,
            implementation=implementation,implementation_sha256=hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest(),
            documentation=f'docs/{doc}.txt',schemas=schemas,examples=examples,
            saved_result_lifecycle='Explicit source-owner reload then catalogue-owner reload; downstream consumers never rerun physical owners.'))
        print(module.BUBBLE_NAME+': schemas and examples validated',flush=True)
    write('schemas/work_instruction/planning-state.v1.schema.json',state.PlanningState.model_json_schema())
    write('schemas/work_instruction/planning-condition-evidence.v1.schema.json',state.ConditionEvidence.model_json_schema())

if __name__=='__main__': export()
