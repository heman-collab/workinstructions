"""Export/check synthetic offline Programs 26-30 contracts and preview artifacts."""
from pathlib import Path
import hashlib
import json
import sys
import warnings
from pydantic.json_schema import PydanticJsonSchemaWarning

warnings.filterwarnings('error',category=PydanticJsonSchemaWarning)

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend'),str(ROOT/'tests')]
from work_instruction import cad_instruction_output as content, assembly_recipe_adapter as adapter
from work_instruction import cad_instruction_illustrations as illustrations, generate as renderer, assembly_review as review
from work_instruction import assembly_contracts as contracts, assembly_plan_validation as coverage
import test_wi_instruction_programs as samples
import test_wi_instruction_render_review as page_samples


def review_request():
    before=page_samples.snapshot()
    return page_samples.edit_request(before,page_samples.wording_edit(before))


ENTRIES=(
    (content,'cad-instruction-content','CAD_INSTRUCTION_CONTENT_AND_EVIDENCE',samples.content_request,content.prepare_content,content.ContentResult),
    (adapter,'assembly-instruction-recipe','VALIDATED_PLAN_TO_INSTRUCTION_RECIPE',samples.recipe_request,adapter.convert_recipe,adapter.RecipeResult),
    (illustrations,'cad-instruction-illustrations','CAD_INSTRUCTION_ILLUSTRATIONS',samples.illustration_request,illustrations.build_illustrations,illustrations.IllustrationBuildResult),
    (renderer,'instruction-page-renderer','INSTRUCTION_PAGE_RENDERER',page_samples.render_request,renderer.render_instructions,renderer.RenderResult),
    (review,'review-decisions-revisions','REVIEW_DECISIONS_AND_REVISIONS',review_request,review.classify_edit,review.EditResult),
)


def write(path,value):
    p=ROOT/path; p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def export():
    for module,slug,doc,factory,evaluate,result_type in ENTRIES:
        request=factory(); result=evaluate(request)
        schemas=[]; examples=[]
        for kind,value in (('request',request),('result',result)):
            schema=f'schemas/work_instruction/{slug}-{kind}.v1.schema.json'
            example=f'examples/work_instruction/{slug}-{kind}.v1.json'
            assert type(value).model_validate_json(value.model_dump_json())==value
            write(schema,type(value).model_json_schema()); write(example,value.model_dump(mode='json'))
            schemas.append({'class_name':type(value).__name__,'path':schema})
            examples.append({'class_name':type(value).__name__,'path':example,'purpose':'Synthetic offline fixture; no factory qualification or approval'})
        write(f'docs/{doc}_INDEX.json',{'mindmap_bubble':module.OWNER_ID,'implementation':Path(module.__file__).relative_to(ROOT).as_posix(),
            'implementation_sha256':hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest(),'documentation':f'docs/{doc}.txt',
            'schemas':schemas,'examples':examples,'saved_result_lifecycle':'Explicit upstream owner reload in dependency order; exact current hashes; no downstream physics or sequence dispatch'})
        if module is renderer:
            preview=ROOT/'examples/work_instruction/instruction-preview'; preview.mkdir(exist_ok=True)
            (preview/'instructions.html').write_text(result.html,encoding='utf-8')
            (preview/'instructions.json').write_text(result.instruction_json,encoding='utf-8')
            for image in result.request.images:
                path=preview/image.asset.artifact.location; path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(image.svg,encoding='utf-8')
        print(slug+': exported and round-tripped',flush=True)
    # The exact-receipt handoff extends shared contract schemas compatibly.
    for model,slug in ((contracts.RecipeHandoff,'recipe-handoff'),(contracts.InstructionPackage,'instruction-package')):
        write(f'schemas/work_instruction/{slug}.v1.schema.json',model.model_json_schema())
    shared_path=ROOT/'docs/ASSEMBLY_CONTRACT_INDEX.json'
    shared=json.loads(shared_path.read_text(encoding='utf-8'))
    for entry in shared['examples']:
        model=getattr(contracts,entry['class'])
        value=model.model_validate_json((ROOT/entry['path']).read_text(encoding='utf-8'))
        entry['record_sha256']=value.fingerprint()
        write(entry['path'],value.model_dump(mode='json'))
    write(shared_path.relative_to(ROOT),shared)
    # Coverage owner stamp changed for verified reuse. Refresh that owner's
    # portable example/index without changing historical checkpoint evidence.
    req=samples.content_request().coverage.request; result=coverage.validate_plan(req)
    for kind,value in (('request',req),('result',result)):
        write(f'examples/work_instruction/whole-plan-coverage-{kind}.v1.json',value.model_dump(mode='json'))
        write(f'schemas/work_instruction/whole-plan-coverage-{kind}.v1.schema.json',type(value).model_json_schema())
    index=ROOT/'docs/WHOLE_PLAN_COVERAGE_VALIDATION_INDEX.json'
    data=json.loads(index.read_text(encoding='utf-8'))
    data['implementation_sha256']=hashlib.sha256(Path(coverage.__file__).read_bytes()).hexdigest()
    write(index.relative_to(ROOT),data)


def cold_check():
    # Source-owner fixture reload is explicit and permitted. Disable physical
    # and coverage redispatch after this boundary, before every downstream load.
    samples.content_request()
    def forbidden(*args,**kwargs): raise AssertionError('No downstream engineering redispatch')
    samples.upstream.engine.evaluate_motion=forbidden
    samples.upstream.support.physics.evaluate_static=forbidden
    samples.upstream.source.actions.geometry.generate_geometry_actions=forbidden
    samples.upstream.source.actions.joining.validator.validate_joining=forbidden
    coverage.validate_plan=forbidden
    for module,slug,doc,factory,evaluate,result_type in ENTRIES:
        request_path=ROOT/f'examples/work_instruction/{slug}-request.v1.json'
        request_class={content:content.ContentRequest,adapter:adapter.RecipeRequest,illustrations:illustrations.IllustrationBuildRequest,renderer:renderer.RenderRequest,review:review.EditRequest}[module]
        request=request_class.model_validate_json(request_path.read_text(encoding='utf-8'))
        raw=(ROOT/f'examples/work_instruction/{slug}-result.v1.json').read_text(encoding='utf-8')
        if module is content: result=content.reload_content(raw,request)
        elif module is adapter: result=adapter.reload_recipe(raw,request)
        elif module is illustrations: result=illustrations.reload_illustrations(raw,request)
        else:
            result=result_type.model_validate_json(raw)
            assert result==evaluate(request)
        assert result_type.model_validate_json(raw)==result
        print(slug+': cold reuse passed',flush=True)


if __name__=='__main__':
    cold_check() if '--cold-check' in sys.argv else export()
