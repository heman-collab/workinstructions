"""Reproduced independent findings and scoped follow-up regressions."""
import pytest
from work_instruction import cad_instruction_illustrations as illustrations, generate as renderer
from work_instruction import assembly_review as review, assembly_plan_validation as coverage
from work_instruction import cad_instruction_output as content
from work_instruction.assembly_contracts import IllustrationManifest, RecipeHandoff
import test_wi_complete_contracts as contracts
import test_wi_instruction_programs as source


def test_source_tessellation_binds_cad_bytes_even_when_revision_label_is_reused():
    cat=contracts.catalogue(); occurrence=cat.model.inputs.occurrences[0]
    original=illustrations.occurrence_source(occurrence,cat.context)
    changed=cat.context.validated_replace(sources=tuple(s.validated_replace(content_sha256='b'*64 if s.content_sha256!='b'*64 else 'c'*64)
        if s.source_id==occurrence.source_id else s for s in cat.context.sources))
    assert illustrations.occurrence_source(occurrence,changed)!=original


def test_stale_upstream_engine_invalidates_cached_coverage_and_content(monkeypatch):
    req=source.content_request()
    monkeypatch.setattr(coverage.state.actions,'source_engine',lambda:'0'*64)
    with pytest.raises(ValueError,match='stale catalogue'):
        coverage.verified_result(req.coverage)
    with pytest.raises(ValueError,match='stale catalogue'):
        content.prepare_content(req)


def test_visual_owner_cannot_classify_engineering_wording_as_editorial():
    with pytest.raises(ValueError):
        review.MeaningPreservation(record_id='claim',revision='1',before=contracts.ref('old'),after=contracts.ref('new'),
            responsible_owner='visual-layout-reviewer',provider='supplied-name',evidence=(contracts.ref('source'),),
            explanation='Claiming changed tightening torque has the same meaning')


def manual_render_request():
    # Standalone authored-recipe fixture; worksheet rendering uses its native owner.
    cat=contracts.catalogue(); recipe=contracts.recipe(cat,origin='manual_recipe')
    declarations=tuple(content.ContentDeclaration(record_id=a.record_id+':'+category,revision='1',action=a.as_reference(),
        category=category,disposition='supplied',text='Synthetic authored '+category,evidence=(contracts.ref('manual-source'),),author='manual-author')
        for a in recipe.actions for category in content.CATEGORIES)
    manifest=IllustrationManifest(record_id='manual-images',revision='1',context=recipe.context,recipe=recipe.as_reference(),
        requests=(),assets=(),required_request_ids=(),status='ready')
    return renderer.RenderRequest(record_id='manual-render',revision='1',handoff=RecipeHandoff(catalogue=cat,recipe=recipe),
        declarations=declarations,manifest=manifest,images=(),title='Manual draft',owner_sha256=renderer.owner_stamp(),
        asset_declarations=tuple(illustrations.AssetDeclaration(step_id=s.step_id,required=False,reason='Author explicitly requested text-only step') for s in recipe.steps))


def test_manual_render_cannot_silently_omit_asset_declarations():
    req=manual_render_request()
    with pytest.raises(ValueError,match='explicit required/optional'):
        req.validated_replace(asset_declarations=())
    result=renderer.render_instructions(req)
    assert result.produced_profile=='authored_manual_draft'
    assert 'Optional illustration omitted' in result.html
    assert 'declared_model' not in result.html


def test_manual_required_asset_cannot_be_bypassed_with_empty_ready_manifest():
    req=manual_render_request()
    req=req.validated_replace(asset_declarations=tuple(d.validated_replace(required=True) for d in req.asset_declarations))
    result=renderer.render_instructions(req)
    assert result.produced_profile=='diagnostic' and result.package.status=='blocked'


def test_recipe_planning_receipts_keep_canonical_conditions_immutable():
    converted=source.adapter.convert_recipe(source.recipe_request())
    assert converted.handoff.planning_condition_evidence
    for action in converted.handoff.recipe.actions:
        assert action==next(a for a in converted.handoff.catalogue.actions if a.record_id==action.record_id)
    receipt=converted.handoff.planning_condition_evidence[0]
    with pytest.raises(ValueError,match='planning requirements'):
        converted.handoff.validated_replace(planning_condition_evidence=tuple(r for r in converted.handoff.planning_condition_evidence if r!=receipt))


def test_cold_owner_results_require_ordered_explicit_reload():
    req=source.recipe_request(); prepared=req.content; converted=source.adapter.convert_recipe(req)
    with content._LOCK: content._RESULTS.pop(content._key(prepared))
    with pytest.raises(ValueError,match='cold cache'): source.adapter.verified_recipe(converted)
    content.reload_content(prepared.model_dump_json(),prepared.request)
    with source.adapter._LOCK: source.adapter._RESULTS.pop(source.adapter._key(converted))
    with pytest.raises(ValueError,match='cold cache'): source.adapter.verified_recipe(converted)
    assert source.adapter.reload_recipe(converted.model_dump_json(),req)==converted


def test_content_carries_exact_physical_tool_selection_and_action_semantics():
    req=source.content_request(); result=content.prepare_content(req)
    for action in result.actions:
        originals=[e for e in req.coverage.request.evidence if e.bundle.request.action==action.action.as_reference()]
        expected=tuple(e.request.execution.tool_selection for e in originals if e.request.execution.tool_selection)
        assert action.tool_selections==expected
        assert action.selected_devices==tuple(d for e in originals for d in e.request.execution.selected_devices)
        assert action.semantics==next(s for s in req.coverage.request.journal.plan.semantics if s.action==action.action.as_reference())
    assert any(a.selected_devices for a in result.actions)


def test_current_inspected_visual_review_is_consumed_without_resetting_integrity():
    req=manual_render_request(); base=renderer.render_instructions(req); page=base.package.pages[0]
    reports=tuple(renderer.VisualInspection(record_id='actual-'+mode,revision='1',page=page.as_reference(),artifact=page.artifact,
        manifest=req.manifest.as_reference(),mode=mode,layout='passed',callouts='not_applicable',inspector='synthetic-inspector',
        evidence=(contracts.ref('inspection-'+mode),),explanation='Synthetic exact-page inspection') for mode in ('screen','print'))
    inspected=renderer.inspect_render(base,reports)
    snapshot=review.ReviewSnapshot(record_id='reviewed-manual',revision='1',context=req.handoff.recipe.context,
        recipe=req.handoff.recipe,declarations=req.declarations,coverage=(),geometry=(),assets=(),pages=(page.as_reference(),),
        integrity=(inspected.integrity.as_reference(),))
    from work_instruction.assembly_contracts import ReviewDecision
    log=review.ReviewLog(record_id='visual-review',revision='1',decisions=(ReviewDecision(record_id='accepted-visual',revision='1',
        context=snapshot.context,reviewer_id='supplied-reviewer',scope='visual',outcome='accepted',targets=(snapshot.as_reference(),),
        evidence=(contracts.ref('visual-review-evidence'),),explanation='Exact inspected artifact review'),))
    result=renderer.render_instructions(req.validated_replace(inspections=reports,review_snapshot=snapshot,review_log=log))
    assert result.package==inspected
    assert dict(result.review_scopes)['visual']=='accepted'
    assert result.html==base.html
    assert not result.release_authorized
