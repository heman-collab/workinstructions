"""Integration regressions for native evidence crossing coordinator boundaries."""
import json
import pytest
import test_wi_complete_contracts as samples
from work_instruction import plan, cad_entry
from work_instruction.assembly_contracts import AssemblyModel
from work_instruction.workflow_runtime import NativeRun


def test_coordinator_accepts_derived_evidence_without_rebinding_original_product():
    parent = samples.context()
    derived = parent.validated_replace(dependencies=(*parent.dependencies, samples.ref('actual-scene-result')))
    scene = samples.model().validated_replace(context=derived)
    result = cad_entry.CadOwnerResult(record_id='bound-scene', revision='1', stage_id='scene', owner_id='wi_scene',
        call=samples.ref('call'), context=parent, outcome='needs_information', scene=scene)
    assert result.scene == scene
    assert result.scene.context.dependencies == derived.dependencies
    # Native reuse remains exact, even though coordinator envelopes accept a
    # correctly sourced evidence extension.
    with pytest.raises(ValueError): derived.assert_current(parent)
    derived.assert_extension_of(parent)


@pytest.mark.parametrize('change', [
    {'dependencies':()},
    {'dependencies':(samples.ref('engineering-specifications','2'),)},
    {'assembly_revision':'other'},
    {'request':samples.ref('other-request')},
    {'sources':()},
    {'settings':()},
])
def test_extension_rejects_missing_or_changed_parent_bindings(change):
    parent = samples.context()
    with pytest.raises(ValueError): parent.validated_replace(**change).assert_extension_of(parent)


def test_explicit_revision_feedback_blocks_publication_even_when_reviews_are_optional(tmp_path,monkeypatch):
    # Coordinator protocol fixture; this checks the gate, not native physics.
    import test_wi_workflow as fixture
    owners=fixture.Owners(monkeypatch)
    def pending(call,response):
        issue=plan.WorkflowIssue(code='revision_review_required',owner_id='wi_decisions',stage='review',
            message='An explicit engineering edit requires original-owner revalidation.')
        return plan.OwnerResponse(response.result.validated_replace(outcome='needs_information',findings=(issue,)))
    owners.changes['wi_decisions']=pending
    result=plan.plan_instructions(fixture.request(tmp_path),services=owners.services)
    assert result.output_scope.requested_completion=='blocked'
    assert result.gate_report.review_ready is False


def test_real_cad_and_bom_are_dispatched_inside_main_and_cad_coordinators(tmp_path):
    import cadquery as cq
    from work_instruction.assembly_contracts import VersionedRecord
    source = tmp_path/'block.step'
    cq.exporters.export(cq.Workplane('XY').box(10,20,30),str(source))
    directory = tmp_path/'run'; directory.mkdir()
    bom = directory/'bom.csv'
    bom.write_text('Part number,Description,Qty,Unit\nblock,Test block,1,each\n')
    inputs = {'bom':{'path':str(bom), 'quantity_bases':[{
        'source_row_id':'row:2','basis':'run_total',
        'evidence':VersionedRecord(record_id='test-bom-basis',revision='1').as_reference().model_dump(),
        'explanation':'Test BOM quantity explicitly covers this one assembly.'}]}}
    session = NativeRun(source,directory,inputs)
    report = session.run()
    workflow = plan.WorkflowResult.model_validate_json((directory/'wi_plan.json').read_text())
    assert session.products['instruction'].mode_inputs.mode == 'cad_bom'
    calls = [s for s in workflow.stages if s.owner_id == 'wi_cad_entry']
    assert calls, [(s.owner_id,s.outcome) for s in workflow.stages]
    nested = cad_entry.CadReport.model_validate_json(next(p.data_json for p in calls[0].result.payloads if p.owner_schema==cad_entry.VERSION))
    assert next(s for s in nested.stages if s.stage_id=='interpretation').outcome == 'succeeded'
    scene = next(s for s in nested.stages if s.stage_id=='scene')
    assert scene.result is not None, scene
    assert scene.result.scene is not None, scene
    assert 'plan_matcher' in session.products
    assert report['status']=='needs_information'  # Missing mapping and engineering are not success.
    assert not report['release_authorized']
    assert not (directory/'instructions.html').exists()
    manifest=json.loads((directory/'workflow-connections.json').read_text(encoding='utf-8'))
    assert len(manifest['nodes'])==86
    assert len(manifest['links'])==537
    assert manifest['entry_point']=='wi_plan' and manifest['cad_delegate']=='wi_cad_entry'
    assert next(s for s in report['stages'] if s['owner']=='wi_cad_entry')['status']=='reported'


def test_pre_enriched_compiler_groups_reach_catalogue_without_changing_membership():
    import test_wi_action_program_samples as source
    from work_instruction import assembly_action_plan as actions
    compiled=source.compiler.compile_subassemblies(source.compiler_request())
    request=source.raw_request().validated_replace(compilation=compiled)
    groups=actions.compiled_groups(request.model,request.compilation)
    enriched=request.model.validated_replace(record_id='enriched-model',groups=groups)
    result=actions.build_catalogue(request.validated_replace(model=enriched))
    assert result.catalogue.model==enriched
    assert groups
    bad=groups[0].validated_replace(rigidity='verified_rigid')
    with pytest.raises(ValueError):request.validated_replace(model=enriched.validated_replace(groups=(bad,*groups[1:])))


def test_installation_dispatch_uses_real_motion_engine_and_retains_original_payload(tmp_path):
    import test_wi_validation_programs as source
    from work_instruction import assembly_motion_validator as engine, state_motion_bridge as installation
    from work_instruction import native_validation_evidence as native
    from work_instruction.contract_core import canonical_json_bytes
    from hashlib import sha256
    er=source.motion_request()
    base=source.installation_sample.request()
    exe=base.execution.validated_replace(dependencies=(*base.execution.dependencies,engine.engine_revision(),
        er.policy.as_reference(),er.phase_plan.as_reference(),*(b.as_reference() for b in er.geometry)))
    request=base.validated_replace(execution=exe,clearance_policy=(er.policy.as_reference(),),engine_revision=engine.engine_revision())
    session=NativeRun(tmp_path/'unused.step',tmp_path/'run')
    from types import SimpleNamespace
    session.products.update(source=SimpleNamespace(context=exe.journal.accepted.context),
                            sources=exe.journal.accepted.context.sources)
    inputs=er.model_dump()
    inputs.update(motion={'$ref':'runtime.motion'},validation={'$ref':'runtime.validation'})
    callbacks=session.specialist_arguments('wi_state_motion',request,{'motion_engine':{'request':inputs}}, {'execution':exe})
    result=installation.check_installation(request,**callbacks)
    assert result.receipt.outcome=='passed',result
    assert list((tmp_path/'run').glob('motion-*.json'))
    data=canonical_json_bytes(result.model_dump(mode='json')).decode()
    original=native.OriginalPayload(record_id='installation-original',revision='1',receipt=result.receipt,
        method=source.ref('installation-bridge'),payload_utf8=data,payload_sha256=sha256(data.encode()).hexdigest(),
        payload_kind='installation_result',dependencies=exe.dependencies,tested_segments=result.attempts[0].assessment.assessed_segments,
        tested_phases=result.receipt.scope.phases,geometry_basis=result.receipt.scope.geometry_basis,
        clearance_basis=request.clearance_policy,applicability_evidence=(),limitations=result.limitations)
    assert original.receipt==result.attempts[0].assessment.receipt
    damaged=result.validated_replace(selected_path=None)
    data=canonical_json_bytes(damaged.model_dump(mode='json')).decode()
    with pytest.raises(ValueError,match='installation findings'):
        original.validated_replace(payload_utf8=data,payload_sha256=sha256(data.encode()).hexdigest())
    session.capture_original(exe,er.validation,er.validation.checks[0],'wi_state_motion',{},result,result.receipt,request=request)
    saved=session.original_payloads[exe.fingerprint()][0]
    assert saved.method==engine.engine_revision()
    assert saved.payload_kind=='installation_result'
    assert session.original_paths[exe.fingerprint()]==request.paths


def test_native_connection_joining_and_unit_model_updates_reach_catalogue(tmp_path):
    # Real native owner fixtures; only the coordinator invocation envelope is
    # a local harness. This is not a new-CAD production acceptance claim.
    from types import SimpleNamespace
    import test_wi_action_program_samples as source
    from work_instruction.workflow_bindings import CadBindings
    from work_instruction import assembly_action_plan as actions
    raw=source.raw_request()
    connection=raw.geometry.request.connections
    compiled=source.compiler.compile_subassemblies(source.compiler_request())
    session=NativeRun(tmp_path/'unused.step',tmp_path/'run',{'owners':{
        'wi_joint_rules':{'request':{'specifications':raw.joining.validation.request.specifications}},
        'wi_action_plan':{'request':{'evidence':source.request().evidence}}}})
    session.products.update(source=SimpleNamespace(context=raw.joining.request.context),
        sources=connection.request.scene.request.sources,wi_scene=SimpleNamespace(result=connection.request.scene),
        wi_interfaces=connection,wi_reviewed_joining=raw.joining,wi_independent=compiled.request.units,
        wi_loop=compiled,wi_geometry_actions=raw.geometry)
    # The harness root uses the captured source set, as NativeRun does. The
    # reusable joining fixture also carries unrelated optional source bindings.
    root=session.context().validated_replace(dependencies=())
    binding=CadBindings(session,None)
    model=connection.request.scene.model
    for stage,owner in [('connections','wi_interfaces'),('joining','wi_reviewed_joining'),('independent','wi_independent')]:
        call=SimpleNamespace(record_id='call:'+stage,stage_id=stage,owner_id=owner,context=root,
            planning_model=model,as_reference=lambda:samples.ref('call:'+stage))
        response=binding.run(SimpleNamespace(call=call))
        assert response.result.outcome=='succeeded',response.result.findings
        update=response.result.model_update
        assert update.base_model==model.as_reference()
        assert update.model.inputs==model.inputs
        model=update.model
    assert model.groups==actions.compiled_groups(connection.request.scene.model,compiled)
    request=raw.validated_replace(model=model,compilation=compiled)
    expected=actions.build_catalogue(request)
    session.products['wi_action_plan']=expected
    call=SimpleNamespace(record_id='call:catalogue',stage_id='catalogue',owner_id='wi_action_plan',context=root,
        planning_model=model,as_reference=lambda:samples.ref('call:catalogue'))
    response=binding.run(SimpleNamespace(call=call))
    assert response.result.catalogue.model==model


def test_native_search_without_specialists_retains_audits_and_incomplete_evidence(tmp_path):
    import test_wi_search_program_samples as source
    from work_instruction import cad_sequence_bridge as bridge
    from work_instruction.workflow_bindings import common_search
    request=source.request()
    request=request.validated_replace(limits=request.limits.validated_replace(max_attempts=1))
    result=bridge.run_search(request)  # Deliberately absent capability; no passed receipts.
    session=NativeRun(tmp_path/'unused.step',tmp_path/'run')
    session.finish_search(request,result)
    rows={r['owner']:r for r in session.stages}
    assert rows['wi_execution']['execution_count']==len(result[1])
    assert rows['wi_native']['native_status']=='incomplete'
    assert session.products['search_outcome'].incumbent is None
    common=common_search(request,result[0])
    assert common.quality=='no_complete_candidate'
    assert common.checkpoint.catalogue==request.journal.plan.catalogue.as_reference()
