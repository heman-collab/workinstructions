"""Regenerate Programs 6-10 schemas and explicitly synthetic offline examples.

Run from repository root using the CAD development/test environment. Examples
exercise contracts, not engineering qualification. Existing test fixtures supply
source-verified CAD and declaration records; no remote model call is made.
"""
from pathlib import Path
import hashlib
import json
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend'),str(ROOT/'tests')]
from work_instruction import structural_base_planner as structural, base_support_planner as support
from work_instruction import base_selection as selection, subassembly_planner as units, geometry_actions as geometry
import test_wi_structural_base_planner as structural_samples
import test_wi_base_support_planner as support_samples
import test_wi_base_selection as selection_samples
import test_wi_subassembly_planner as unit_samples
import test_wi_geometry_actions as geometry_samples


def write_json(path,data):
    (ROOT/path).write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')


def export():
    entries=(
        (structural,'structural-base-candidates','STRUCTURAL_BASE_CANDIDATES',structural.CandidateRequest,structural.CandidateResult,structural_samples.request,structural.generate_base_candidates),
        (support,'base-support','BASE_SUPPORT_AND_STABILITY',support.SupportRequest,support.SupportResult,support_samples.request,support.evaluate_support),
        (selection,'base-selection','BASE_SELECTION',selection.SelectionRequest,selection.SelectionResult,selection_samples.request,selection.select_base),
        (units,'independent-subassembly','INDEPENDENT_SUBASSEMBLY_PLANNING',units.SubassemblyRequest,units.SubassemblyResult,unit_samples.request,units.plan_subassemblies),
        (geometry,'geometry-actions','GEOMETRY_ACTION_CANDIDATES',geometry.GeometryRequest,geometry.GeometryResult,geometry_samples.request,geometry.generate_geometry_actions),
    )
    for module,slug,doc,request_type,result_type,make_request,evaluate in entries:
        schemas=[]
        for kind,cls in (('request',request_type),('result',result_type)):
            path=f'schemas/work_instruction/{slug}-{kind}.v1.schema.json'
            schema=cls.model_json_schema()
            write_json(path,schema)
            schemas.append(dict(class_name=cls.__name__,path=path))
        request=make_request()
        result=evaluate(request)
        # Validate all generated examples before advertising them. The joining
        # owner cache is populated by fixture evaluation in this process.
        request_type.model_validate_json(request.model_dump_json())
        result_type.model_validate_json(result.model_dump_json())
        examples=[]
        for kind,value in (('request',request),('result',result)):
            path=f'examples/work_instruction/{slug}-{kind}.v1.json'
            write_json(path,value.model_dump(mode='json'))
            examples.append(dict(class_name=type(value).__name__,path=path,
                purpose='Synthetic contract example; missing physical/native validation inputs intentionally remain unresolved.'))
        implementation=Path(module.__file__).relative_to(ROOT).as_posix()
        write_json(f'docs/{doc}_INDEX.json',dict(name=module.BUBBLE_NAME,mindmap_bubble=module.OWNER_ID,
            implementation=implementation,implementation_sha256=hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest(),
            documentation=f'docs/{doc}.txt',schemas=schemas,examples=examples,
            saved_result_lifecycle='Cold joining validator artifacts require explicit owner reload once; downstream consumers never derive joining semantics.'))
        print(module.BUBBLE_NAME+': schemas and request/result examples validated')


if __name__=='__main__': export()
