"""Portable Programs 21-25 schemas/examples and source integrity indexes.

Fixtures are explicitly synthetic offline declarations, not qualified physics.
Run from a configured repository test runtime with upstream CAD dependencies.
"""
from pathlib import Path
import hashlib
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/'backend'),str(ROOT/'tests')]
from work_instruction import state_attachment_motion as mounting, state_support_bridge as support
from work_instruction import assembly_motion_validator as motion, native_validation_evidence as native, assembly_plan_validation as coverage
import test_wi_validation_programs as samples

ENTRIES = (
    (mounting,'subassembly-mounting-checks','SUBASSEMBLY_MOUNTING_CHECKS',samples.mounting_request,mounting.check_mounting),
    (support,'state-support-checks','STATE_SPECIFIC_SUPPORT_CHECKS',samples.support_request,support.check_support),
    (motion,'motion-clearance-engine','MOTION_AND_TOOL_CLEARANCE_ENGINE',samples.motion_request,motion.evaluate_motion),
    (native,'validation-evidence-verification','VALIDATION_EVIDENCE_VERIFICATION',samples.verification_request,native.verify_evidence),
    (coverage,'whole-plan-coverage','WHOLE_PLAN_COVERAGE_VALIDATION',samples.complete_coverage_request,coverage.validate_plan),
)


def write(path,data):
    target = ROOT/path
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')


def export():
    for module,slug,doc,fixture,evaluate in ENTRIES:
        request=fixture(); result=evaluate(request)
        schemas=[]; examples=[]
        for kind,value in (('request',request),('result',result)):
            schema=f'schemas/work_instruction/{slug}-{kind}.v1.schema.json'
            example=f'examples/work_instruction/{slug}-{kind}.v1.json'
            assert type(value).model_validate_json(value.model_dump_json()) == value
            write(schema,type(value).model_json_schema()); write(example,value.model_dump(mode='json'))
            schemas.append(dict(class_name=type(value).__name__,path=schema))
            examples.append(dict(class_name=type(value).__name__,path=example,purpose='Synthetic offline contract example; no production qualification or approval'))
        write(f'docs/{doc}_INDEX.json',dict(mindmap_bubble=module.OWNER_ID,implementation=Path(module.__file__).relative_to(ROOT).as_posix(),
            implementation_sha256=hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest(),documentation=f'docs/{doc}.txt',schemas=schemas,examples=examples,
            saved_result_lifecycle='Explicit source-owner fixture reload, then structural validation. Evidence and coverage reuse requires identical inputs; no downstream physical redispatch.'))
        print(slug+': exported and round-tripped',flush=True)


def cold_check():
    # Explicit owner reload of each upstream catalogue occurs in fixture(). No
    # downstream loader is allowed to invent/rebuild an unverified catalogue.
    loaded=[]
    for module,slug,doc,fixture,evaluate in ENTRIES:
        current=fixture()
        request=type(current).model_validate_json((ROOT/f'examples/work_instruction/{slug}-request.v1.json').read_text(encoding='utf-8'))
        assert request==current
        result_type={mounting:mounting.MountingResult,support:support.SupportResult,motion:motion.EngineResult,native:native.VerificationResult,coverage:coverage.PlanCoverageResult}[module]
        serialized=(ROOT/f'examples/work_instruction/{slug}-result.v1.json').read_text(encoding='utf-8')
        loaded.append((module,request,result_type,serialized))
    def forbidden(*args,**kwargs): raise AssertionError('Physical/domain redispatch forbidden during saved-result reuse')
    support.physics.evaluate_static=forbidden
    motion.evaluate_motion=forbidden
    samples.source.actions.geometry.generate_geometry_actions=forbidden
    samples.source.actions.joining.validator.validate_joining=forbidden
    for module,request,result_type,serialized in loaded:
        saved=result_type.model_validate_json(serialized)
        if module is native: assert native.reload_verification(serialized,request)==saved
        if module is coverage: assert coverage.reload_coverage(serialized,request)==saved
    print('Ten cold-process saved examples checked; no downstream physical redispatch',flush=True)


if __name__=='__main__':
    cold_check() if '--cold-check' in sys.argv else export()
