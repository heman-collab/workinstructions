"""Remaining frozen-graph handoffs; synthetic fixtures are not factory approval."""
from types import SimpleNamespace
import pytest
from work_instruction.workflow_runtime import NativeRun, BY_ID
from work_instruction import planning_settings, validation_settings_bridge
import test_wi_instruction_programs as instructions
import test_wi_search_program_samples as search
import test_wi_validation_programs as native


def runtime(tmp_path,owner,request):
    run=NativeRun(tmp_path/'source.step',tmp_path/'run',{'owners':{owner:{'request':request.model_dump(mode='json')}}})
    ctx=search.request().journal.accepted.context
    run.products.update(source=SimpleNamespace(context=ctx),sources=ctx.sources,settings=object())
    return run


@pytest.mark.parametrize('owner',['wi_sequence','wi_search_bridge'])
def test_nodes70_71_effective_search_limits(owner):
    req=search.request()
    snapshot=planning_settings.resolve_settings({'consumers':[{'consumer_id':owner}]})
    assert validation_settings_bridge.bind(snapshot,owner,req).dependencies==(req.as_reference(),)
    too_many=req.validated_replace(limits=req.limits.validated_replace(max_attempts=10001))
    with pytest.raises(ValueError,match='effective settings limit'):
        validation_settings_bridge.bind(snapshot,owner,too_many)


def test_nodes70_71_native_resume_and_rejected_refresh_clear_old_selection(tmp_path):
    req=search.request().validated_replace(costs=())
    run=runtime(tmp_path,'wi_search_bridge',req)
    run.products.update(wi_state=req.journal,wi_action_plan=req.journal.plan)
    run.inputs['search']={'execution':{'record_id':'unused-without-costs'}}
    run.invoke(BY_ID['wi_search_bridge'])
    first=run.products['search_outcome']
    assert first.snapshot.attempts and not first.incumbent
    assert (run.directory/'search-checkpoint.json').is_file()
    run.inputs['search_checkpoint']='search-checkpoint.json'
    run.invoke(BY_ID['wi_search_bridge'])
    assert run.products['search_outcome'].snapshot.resumed
    run.products['selected_journal']=req.journal
    run.inputs['search_checkpoint']='../outside.json'
    run.invoke(BY_ID['wi_search_bridge'])
    assert 'search_outcome' not in run.products and 'selected_journal' not in run.products
    assert 'captured run directory' in str(run.stages[-1])


@pytest.mark.parametrize('owner',['wi_review','wi_output','wi_adapter','wi_illustrations','wi_generate'])
def test_nodes73_77_failed_refresh_retracts_published_aliases(tmp_path,owner):
    run=NativeRun(tmp_path/'source.step',tmp_path/'run')
    run.products.update({owner:object(),'wi_decisions':object(),'review_snapshot':object()})
    for name in ('instructions.html','instructions.json'):(run.directory/name).write_text('old revision')
    run.invoke(BY_ID[owner])
    assert owner not in run.products
    assert 'wi_decisions' not in run.products and 'review_snapshot' not in run.products
    assert not (run.directory/'instructions.html').exists()


def test_node72_boundary_retains_pending_and_exact_native_coverage(tmp_path):
    run=NativeRun(tmp_path/'source.step',tmp_path/'run')
    run.update_planning_boundary()
    assert run.products['wi_independent_gap']['status']=='pending_native_coverage'
    coverage=native.coverage.validate_plan(native.complete_coverage_request())
    run.products['wi_review']=coverage
    run.update_planning_boundary()
    boundary=run.products['wi_independent_gap']
    assert boundary['coverage']==coverage.as_reference().model_dump(mode='json')
    assert boundary['status']=='covered_draft' and not boundary['release_authorized']


def test_node74_content_rejects_overridden_current_coverage(tmp_path):
    req=instructions.content_request()
    run=runtime(tmp_path,'wi_output',req)
    other=native.coverage.validate_plan(req.coverage.request.validated_replace(record_id='other-coverage'))
    run.products['wi_review']=other
    with pytest.raises(ValueError,match='Stale current wi_output'):
        run.request_for(BY_ID['wi_output'])


def test_nodes73_74_original_safety_evidence_is_not_a_physics_receipt():
    import test_wi_validation_source_integration as samples
    import osha_safety_bridge as safety
    from work_instruction.validation_source_bridge import capture,bind_sources
    from work_instruction.instruction_source_bridge import requirements,safety_evidence,describe
    original=capture('cad_osha',safety.evaluate_safety(samples.safety_request()))
    req=native.verification_request();exe=bind_sources(req.execution,(original,))
    verified=native.native.verify_evidence(req.validated_replace(execution=exe,payloads=(native.original(exe),)))
    requirement=requirements((original,))[0]
    assert safety_evidence(verified,requirement)==set(requirement.evidence_references)
    assert not safety_evidence(verified,requirement.validated_replace(revision='stale'))
    assert describe((original,),exe.journal.plan.catalogue)
    assert verified.bundle.receipts==tuple(p.receipt for p in verified.originals)


def test_nodes74_75_joining_source_survives_content_and_recipe():
    from work_instruction.validation_source_bridge import capture
    original=capture('wi_reviewed_joining',native.source.request().joining)
    content=instructions.content.prepare_content(instructions.content_request().validated_replace(source_context=(original,)))
    assert any('Joining source' in row.text for row in content.actions)
    converted=instructions.adapter.convert_recipe(instructions.adapter.RecipeRequest(record_id='source-recipe',revision='1',
        content=content,owner_sha256=instructions.adapter.owner_stamp()))
    assert converted.handoff and any('Joining source' in s.text for s in converted.handoff.recipe.steps)


def test_node79_manual_source_rejects_foreign_assembly():
    import test_wi_manual_programs as manual
    import test_wi_validation_source_integration as samples
    import osha_safety_bridge as safety
    from work_instruction import manual_assembly_adapter as adapter
    from work_instruction.validation_source_bridge import capture
    graph=manual.graph.validate_graph(manual.request())
    original=capture('cad_osha',safety.evaluate_safety(samples.safety_request()))
    with pytest.raises(ValueError):
        adapter.convert_recipe(adapter.ManualRecipeRequest(record_id='foreign-controls',revision='1',graph=graph,
            source_context=(original,),owner_sha256=adapter.owner_stamp()))


def test_nodes76_78_79_manual_images_use_native_owner_and_explicit_scope():
    import test_wi_manual_programs as manual
    from work_instruction import manual_assembly_adapter as adapter,cad_instruction_illustrations as images
    graph=manual.graph.validate_graph(manual.request())
    recipe=adapter.convert_recipe(adapter.ManualRecipeRequest(record_id='manual-images-recipe',revision='1',graph=graph,owner_sha256=adapter.owner_stamp()))
    assert recipe.handoff
    req=images.ManualIllustrationRequest(record_id='manual-images',revision='1',recipe=recipe,owner_sha256=images.owner_stamp(),
        assets=tuple(images.AssetDeclaration(step_id=s.step_id,required=False,reason='Explicit authored text-only scope') for s in recipe.handoff.recipe.steps))
    result=images.bind_manual_illustrations(req)
    assert result.manifest.status=='ready' and result.omissions and not result.images
    assert result.physical_validation=='unassessed'
    with pytest.raises(ValueError,match='source geometry/state'):
        images.bind_manual_illustrations(req.validated_replace(assets=tuple(a.validated_replace(required=True) for a in req.assets)))


def test_node74_authored_wording_preserves_exact_recipe_provenance():
    import test_wi_manual_programs as manual
    from work_instruction import manual_assembly_adapter as adapter
    from work_instruction.instruction_source_bridge import authored_content
    checked=manual.graph.validate_graph(manual.request())
    result=adapter.convert_recipe(adapter.ManualRecipeRequest(record_id='authored-content',revision='1',graph=checked,owner_sha256=adapter.owner_stamp()))
    declarations=authored_content(result.handoff,result.handoff.catalogue,())
    assert len(declarations)==len(result.handoff.catalogue.actions)
    assert all(d.evidence==(result.handoff.recipe.as_reference(),) for d in declarations)
    assert declarations[0].text==result.handoff.recipe.steps[0].text
    with pytest.raises(ValueError,match='another canonical'):
        authored_content(result.handoff,search.request().journal.plan.catalogue,())


def test_node84_original_selected_units_remain_hypotheses():
    from work_instruction.instruction_source_bridge import unit_hypotheses
    original=native.source.unit_result();candidate=original.candidates[0]
    units=unit_hypotheses(original,(candidate.scope_id,))
    assert units[0].occurrence_ids==candidate.members and units[0].status=='hypothesis'
    assert units[0].evidence==(original.as_reference(),candidate.as_reference())
    with pytest.raises(ValueError,match='explicit current selection'):unit_hypotheses(original,('unknown',))


def test_node81_review_retains_unresolved_original_safety_tasks(tmp_path):
    import test_wi_instruction_render_review as rendering
    import test_wi_validation_source_integration as source
    import osha_safety_bridge as safety
    from work_instruction.workflow_bindings import review_products
    rendered=rendering.renderer.render_instructions(rendering.render_request())
    result=safety.evaluate_safety(source.safety_request().validated_replace(submissions=()))
    assert result.review_tasks
    run=NativeRun(tmp_path/'a.step',tmp_path/'run')
    run.products.update(wi_generate=rendered,cad_osha=result)
    fields,ready=review_products(run,SimpleNamespace(record_id='review-source'))
    assert not ready and fields['findings']
    assert any(result.as_reference() in p.evidence for p in fields['payloads'])


def test_node70_resume_rechecks_original_evidence_and_keeps_only_checkpoint_bundles(tmp_path):
    import json
    req=native.complete_coverage_request()
    run=NativeRun(tmp_path/'a.step',tmp_path/'run')
    path=run.directory/'saved-evidence.json'
    path.write_text(json.dumps([v.model_dump(mode='json') for v in req.evidence]),encoding='utf-8')
    allowed={req.evidence[0].bundle.request.as_reference():req.evidence[0].bundle.receipts}
    restored=run.load_search_evidence(path,req.journal.plan,allowed)
    assert restored==(req.evidence[0],)
    changed=json.loads(path.read_text(encoding='utf-8'));changed[0]['status']='incomplete'
    path.write_text(json.dumps(changed),encoding='utf-8')
    with pytest.raises(ValueError,match='original owner verification'):
        run.load_search_evidence(path,req.journal.plan,allowed)


def test_nodes74_through77_runtime_retains_exact_native_pipeline(tmp_path):
    import test_wi_instruction_render_review as rendering
    req=rendering.render_request()
    run=runtime(tmp_path,'wi_generate',req)
    run.products.update(wi_adapter=req.conversion,wi_illustrations=req.illustration_result)
    run.invoke(BY_ID['wi_generate'])
    assert run.products['wi_generate'].request==req,run.stages
    assert run.products['wi_generate'].package.recipe==req.handoff
    stale=req.validated_replace(conversion=req.conversion)  # Exact current native input succeeds above.
    run.inputs['owners']['wi_generate']['request']=stale.model_dump(mode='json')
    run.products['wi_illustrations']=req.illustration_result.validated_replace(record_id='different-images')
    run.invoke(BY_ID['wi_generate'])
    assert 'wi_generate' not in run.products


def test_node82_real_meter_events_retain_cache_budget_and_zero_metrics(tmp_path):
    from model_metering import MeteredModel,run_record_sink
    import test_wi_run_records as records
    store=records.rr.RunStore(tmp_path/'reports');manifest=records.manifest()
    store.create_run(manifest)
    class OfflineFixture:
        identity='offline-fixture'
        last_metrics={'prompt_eval_count':0,'eval_count':0}
        def interpret(self,payload):return {'original':payload}
    meter=MeteredModel(OfflineFixture(),tmp_path/'meter',max_calls=1,
        event_sink=run_record_sink(store,manifest,provider='offline-fixture',model_revision='fixture-1'))
    meter.interpret({'value':1});meter.interpret({'value':1})
    with pytest.raises(RuntimeError,match='budget exhausted'):meter.interpret({'value':2})
    report=store.read_report(manifest.run_id,expected_manifest=manifest.as_reference())
    events=[e.event for e in report.events]
    assert [e.telemetry.outcome for e in events]==['response','cache_hit','budget_limited']
    assert events[0].telemetry.input_tokens==events[0].telemetry.output_tokens==0
    assert events[1].telemetry.input_tokens is None
    assert all(e.owner_id=='meter' and e.related_records for e in events)


def test_coordinator_matches_original_receipts_across_distinct_owner_envelopes(tmp_path):
    from work_instruction.workflow_bindings import CadBindings
    request=native.verification_request()
    verified=native.native.verify_evidence(request)
    receipts={p.receipt.owner_id:p.receipt for p in request.payloads}
    result=native.execution.check_state_execution(request.execution,
        specialists={key:(lambda execution,validation,check,key=key:receipts[key]) for key in receipts})
    assert result.bundle.status=='complete' and result.bundle.as_reference()!=verified.bundle.as_reference()
    run=runtime(tmp_path,'wi_execution',request.execution)
    run.products.update(wi_execution=result,wi_native=verified)
    call=SimpleNamespace(record_id='validation-call',stage_id='validation',owner_id='wi_execution',
        context=request.execution.journal.accepted.context,as_reference=lambda:native.ref('validation-call'))
    answer=CadBindings(run,None).run(SimpleNamespace(call=call))
    assert answer.result.outcome=='succeeded'
