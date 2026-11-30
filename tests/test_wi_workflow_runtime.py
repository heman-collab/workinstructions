import importlib
import inspect
import pytest
from hashlib import sha256
import json
from types import SimpleNamespace
from work_instruction import workflow_runtime as runtime


def test_every_declared_owner_is_a_real_native_api():
    assert len(runtime.BY_ID)==len(runtime.OWNERS)
    for owner in runtime.OWNERS:
        module=importlib.import_module(owner.module)
        function=getattr(module,owner.method)
        assert callable(function)
        if owner.request:
            model=getattr(module,owner.request)
            assert hasattr(model,'model_validate')
            assert {key for key,_ in owner.defaults} <= model.model_fields.keys(),owner.id
        assert {key for key,_ in owner.arguments} <= inspect.signature(function).parameters.keys(),owner.id


def test_input_references_are_data_only(tmp_path):
    session=runtime.NativeRun(tmp_path/'source.step',tmp_path/'run')
    session.products['data']={'value':[3]}
    assert session.resolve({'$ref':'data.value.0'})==3
    with pytest.raises(ValueError):session.resolve({'$ref':'data.__class__'})
    with pytest.raises(ValueError):session.resolve({'$record':'data.value'})
    with pytest.raises(runtime.MissingInput):session.resolve({'$ref':'absent.result'})


def test_unrecognized_owner_cannot_execute_uploaded_python(tmp_path):
    with pytest.raises(ValueError,match='owner ID'):
        runtime.NativeRun(tmp_path/'source.step',tmp_path/'run',{'owners':{'os.system':{}}})


def test_raw_cad_run_keeps_missing_engineering_and_never_falls_back_to_manual(tmp_path):
    cq=pytest.importorskip('cadquery')
    shape=cq.Workplane('XY').box(10,20,30)
    path=tmp_path/'part.step';cq.exporters.export(shape,str(path))
    result=runtime.NativeRun(path,tmp_path/'run').run()
    assert result['status']=='needs_information'
    assert result['release_authorized'] is False
    statuses={s['owner']:s for s in result['stages']}
    assert statuses['cad_task_features']['status']=='reported'
    assert statuses['cad_task_properties']['status']=='reported',statuses['cad_task_properties']
    assert statuses['parse']['status']=='needs_information'
    assert statuses['wi_adapter']['status']=='waiting_for_upstream'
    assert not (tmp_path/'run'/'instructions.html').exists()
    assert 'wi_generate' in statuses
    assert statuses['wi_plan']['native_status']=='diagnostic'
    assert result['coordinator_scope']['requested_completion']=='blocked'
    assert result['coordinator_scope']['publication']=='complete'
    assert (tmp_path/'run'/'wi_plan.json').is_file()
    coverage=json.loads((tmp_path/'run'/'cad_coverage.json').read_text(encoding='utf-8'))
    physical=json.loads((tmp_path/'run'/'cad_task_properties.json').read_text(encoding='utf-8'))
    assert coverage['request']['properties']==physical
    assert next(o for o in coverage['coverage']['owners'] if o['owner']=='mates')['status']=='not_supplied'


def test_actual_step_and_uploaded_bom_reach_matching_and_scene_without_model_calls(tmp_path,monkeypatch):
    cq=pytest.importorskip('cadquery')
    path=tmp_path/'part.step';cq.exporters.export(cq.Workplane('XY').box(10,20,30),str(path))
    directory=tmp_path/'run';directory.mkdir()
    bom=directory/'bom.csv';bom.write_text('Part number,Description,Qty,Unit\nblock,Test block,1,each\n',encoding='utf-8')
    # The local standalone path must not discover or call any configured model.
    import sys
    sys.path.insert(0,str(__import__('pathlib').Path(runtime.__file__).resolve().parents[1]/'backend'))
    from app.services import bom_parser
    def forbidden():raise AssertionError('Standalone BOM intake must remain offline')
    monkeypatch.setattr(bom_parser,'configured_model',forbidden)
    from work_instruction.assembly_contracts import VersionedRecord
    session=runtime.NativeRun(path,directory,{'bom':{'path':str(bom),'quantity_bases':[{
        'source_row_id':'row:2','basis':'run_total','evidence':VersionedRecord(record_id='basis',revision='1').as_reference().model_dump(),
        'explanation':'Test BOM explicitly describes one complete build.'}]}})
    result=session.run();stages={r['owner']:r for r in result['stages']}
    assert stages['parse']['status']=='reported',stages['parse']
    assert stages['plan_matcher']['status']=='reported',stages['plan_matcher']
    assert stages['wi_scene']['status'] in {'reported','needs_information'},stages['wi_scene']
    assert session.products['parse'].source.content_sha256==sha256(bom.read_bytes()).hexdigest()
    assert session.products['wi_scene'].result.model is not None
    model=session.products['wi_scene'].result.model
    meshes=session.scene_meshes(SimpleNamespace(handoff=SimpleNamespace(catalogue=SimpleNamespace(model=model,context=model.context))))
    assert len(meshes)==1 and meshes[0].triangles
    assert meshes[0].object_id==model.inputs.occurrences[0].occurrence_id
    assert meshes[0].local_frame_id==model.inputs.occurrences[0].placement.child_frame_id
    assert result['status']=='needs_information'
    assert result['release_authorized'] is False
    assert not (directory/'instructions.html').exists()


def test_search_execution_template_is_not_replaced_by_last_specialist_config(tmp_path,monkeypatch):
    session=runtime.NativeRun(tmp_path/'source.step',tmp_path/'run',{
        'search':{'execution':{'marker':'state-specific execution'}},
        'specialists':{'wi_motion':{'owner':'wi_motion','inputs':{'request':{}}}}})
    seen=[];expected=SimpleNamespace(fingerprint=lambda:'exact-execution')
    def request_for(owner,overrides,runtime):
        seen.append((owner.id,overrides,runtime));return None,expected,{}
    monkeypatch.setattr(session,'request_for',request_for)
    callbacks=session.search_arguments()
    assert callbacks['prepare']('journal','intent','proposed') is expected
    assert seen[0][1]=={'request':{'marker':'state-specific execution'}}
    assert seen[0][2]=={'journal':'journal','intent':'intent','proposed':'proposed'}


def test_native_content_recipe_illustration_render_handoffs_preserve_real_owner_products(tmp_path):
    # Native owner fixture uses real geometry/motion/coverage implementations.
    # It qualifies downstream wiring, not a new CAD end-to-end acceptance run.
    import test_wi_instruction_programs as source
    from work_instruction import cad_instruction_illustrations as drawings
    drawing_request=source.illustration_request()
    converted=drawing_request.recipe
    content=converted.request.content
    covered=content.request.coverage
    session=runtime.NativeRun(tmp_path/'source.step',tmp_path/'run',{'title':'Native wiring regression',
        'owners':{'wi_output':{'request':{'declarations':content.request.declarations}},
                  'wi_illustrations':{'request':{'meshes':drawing_request.meshes,'assets':drawing_request.assets}}}})
    session.products.update(wi_review=covered,wi_action_plan=covered.request.journal.plan)
    for identity in ('wi_output','wi_adapter','wi_illustrations','wi_generate'):session.invoke(runtime.BY_ID[identity])
    assert all(row['status']=='reported' for row in session.stages if row['status']!='running'),session.stages
    rendered=session.products['wi_generate']
    assert rendered.produced_profile=='validated_planning_draft'
    assert rendered.request.handoff.recipe.origin=='validated_plan'
    assert rendered.release_authorized is False
    assert rendered.request.conversion.request.content.request.coverage is covered
    assert rendered.request.illustration_result.images
    assert 'Native wiring regression' in rendered.html
    assert rendered.package.pages[0].artifact.location=='09_work_instructions.html'
    from work_instruction.workflow_bindings import review_products
    call=SimpleNamespace(record_id='review-call')
    fields,ready=review_products(session,call)
    assert ready and not fields['reviews']
    assert session.products['review_snapshot'].recipe==rendered.package.recipe.recipe
    from work_instruction.assembly_contracts import ReviewDecision,VersionedRecord
    decision=ReviewDecision(record_id='test-content-review',revision='1',context=rendered.package.context,
        reviewer_id='test-reviewer',scope='content',outcome='accepted',targets=(rendered.package.as_reference(),),
        evidence=(VersionedRecord(record_id='test-review-evidence',revision='1').as_reference(),),
        explanation='Synthetic test of exact-package review transport, not a production approval.')
    session.inputs['review']={'decisions':[decision.model_dump(mode='json')]}
    fields,ready=review_products(session,call)
    assert ready and fields['reviews']==(decision,)
    assert not fields['reviews'][0].release_authorized
    session.inputs['review']['decisions'][0]['targets']=[VersionedRecord(record_id='stale-package',revision='1').as_reference().model_dump()]
    with pytest.raises(ValueError,match='stale'):review_products(session,call)
