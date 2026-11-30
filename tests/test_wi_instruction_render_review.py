"""Renderer and review boundaries, using exact synthetic upstream fixtures."""
import json
import pytest
from work_instruction import generate as renderer, assembly_review as review
from work_instruction import cad_instruction_illustrations as illustrations
from work_instruction.assembly_contracts import ReviewDecision
import test_wi_instruction_programs as source


def render_request():
    drawing=illustrations.build_illustrations(source.illustration_request())
    conversion=drawing.request.recipe
    covered=conversion.request.content.request.coverage
    return renderer.RenderRequest(record_id='instruction-pages',revision='1',handoff=conversion.handoff,conversion=conversion,
        declarations=conversion.request.content.request.declarations,future_requirements=covered.future_obligations,
        future_constraints=covered.future_constraints,manifest=drawing.manifest,images=drawing.images,illustration_result=drawing,
        asset_declarations=drawing.request.assets,title='Synthetic assembly <example>',owner_sha256=renderer.owner_stamp())


def inspection(result,mode,**kwargs):
    page=result.package.pages[0]
    return renderer.VisualInspection(record_id='inspection:'+mode,revision='1',page=page.as_reference(),artifact=page.artifact,
        manifest=result.request.manifest.as_reference(),mode=mode,layout='passed',callouts='passed',inspector='synthetic-test',
        evidence=(source.upstream.ref('synthetic-'+mode+'-inspection'),),explanation='Test-only supplied inspection',**kwargs)


def test_html_json_preserve_engineering_and_never_infer_visual_integrity():
    result=renderer.render_instructions(render_request())
    assert result.produced_profile=='validated_planning_draft', result.diagnostics
    assert result.package.status=='draft' and result.review_status=='pending'
    assert '<example>' not in result.html and '&lt;example&gt;' in result.html
    assert 'data:image/svg+xml;base64,' in result.html
    data=json.loads(result.instruction_json)
    assert data['recipe']==result.request.handoff.recipe.model_dump(mode='json')
    assert data['content']==[d.model_dump(mode='json') for d in result.request.declarations]
    assert all(c.outcome=='unassessed' for c in result.package.integrity.checks[3:])
    assert not result.release_authorized


def test_render_rejects_missing_or_stale_auto_content_and_assets():
    req=render_request()
    with pytest.raises(ValueError,match='omit/change'): req.validated_replace(declarations=req.declarations[:-1])
    with pytest.raises(ValueError,match='owner result'): req.validated_replace(images=())
    with pytest.raises(ValueError,match='recipe revision|stale recipe'):
        req.validated_replace(manifest=req.manifest.validated_replace(recipe=source.upstream.ref('stale-recipe')))


def test_required_image_failure_produces_incomplete_diagnostic_preview():
    req=render_request()
    drawing=illustrations.build_illustrations(req.illustration_result.request.validated_replace(meshes=()))
    result=renderer.render_instructions(req.validated_replace(manifest=drawing.manifest,images=drawing.images,illustration_result=drawing))
    assert result.produced_profile=='diagnostic' and result.package.status=='blocked'
    assert 'Required illustration omitted' in result.html


def test_actual_screen_and_print_reports_bind_exact_output_revision():
    result=renderer.render_instructions(render_request())
    screen=inspection(result,'screen'); printed=inspection(result,'print')
    assert renderer.inspect_render(result,(screen,)).status=='draft'
    assert renderer.inspect_render(result,(screen,printed)).status=='delivery_ready_draft'
    assert renderer.inspect_render(result,(screen.validated_replace(layout='failed'),printed)).status=='blocked'
    with pytest.raises(ValueError,match='stale'):
        renderer.inspect_render(result,(screen.validated_replace(page=source.upstream.ref('stale-page')),printed))


def snapshot():
    result=renderer.render_instructions(render_request())
    return review.ReviewSnapshot(record_id='review-snapshot',revision='1',context=result.request.handoff.recipe.context,
        recipe=result.request.handoff.recipe,declarations=result.request.declarations,
        coverage=(result.request.conversion.request.content.request.coverage.as_reference(),),
        geometry=tuple(m.as_reference() for m in result.request.illustration_result.request.meshes),
        assets=tuple(a.as_reference() for a in result.request.manifest.assets),pages=tuple(p.as_reference() for p in result.package.pages),
        integrity=(result.package.integrity.as_reference(),))


def edit_request(before,after,meaning=None):
    return review.EditRequest(record_id='edit',revision='1',before=before,after=after,provider='synthetic-author',
        provenance=(source.upstream.ref('edit-source'),),meaning=meaning,owner_sha256=review.owner_stamp())


def wording_edit(before):
    step=before.recipe.steps[0].validated_replace(text='Source-grounded wording revision')
    recipe=before.recipe.validated_replace(revision='wording-2',steps=(step,*before.recipe.steps[1:]))
    return before.validated_replace(revision='2',recipe=recipe)


def decision(current,scope='content',outcome='accepted',record_id=None):
    return ReviewDecision(record_id=record_id or 'decision:'+scope,revision='1',context=current.context,
        reviewer_id='supplied-reviewer',scope=scope,outcome=outcome,targets=(current.as_reference(),),
        evidence=(source.upstream.ref('review-source'),),explanation='Supplied review only, not authenticated release')


def test_wording_edits_are_pending_until_exact_meaning_classification():
    before=snapshot(); after=wording_edit(before)
    result=review.classify_edit(edit_request(before,after))
    assert result.change.classification=='ambiguous' and result.revalidation=='required'
    assert result.affected_steps==(before.recipe.steps[0].step_id,)
    assert result.diff and result.change.resolution=='pending'
    meaning=review.MeaningPreservation(record_id='meaning',revision='1',before=before.as_reference(),after=after.as_reference(),
        responsible_owner='wi_action_plan',provider='engineering-content-owner',evidence=(source.upstream.ref('meaning-evidence'),),explanation='Engineering facts unchanged')
    editorial=review.classify_edit(edit_request(before,after,meaning))
    assert editorial.change.classification=='editorial'
    assert editorial.change.required_reviews==('content','visual')
    assert editorial.change.invalidations
    with pytest.raises(ValueError,match='stale'):
        edit_request(before,after,meaning.validated_replace(after=source.upstream.ref('wrong-edit')))
    with pytest.raises(ValueError):
        meaning.validated_replace(responsible_owner='visual-layout-reviewer')


def test_geometry_and_applicability_edits_require_engineering_revalidation():
    before=snapshot()
    after=before.validated_replace(revision='2',geometry=(source.upstream.ref('changed-geometry'),))
    result=review.classify_edit(edit_request(before,after))
    assert result.change.classification=='engineering'
    assert {i.owner_id for i in result.change.invalidations}>={'wi_action_plan','wi_review','wi_output','wi_illustrations','wi_generate'}
    declarations=(before.declarations[0].validated_replace(revision='2',disposition='not_required'),*before.declarations[1:])
    after=before.validated_replace(revision='2',declarations=declarations)
    assert review.classify_edit(edit_request(before,after)).change.classification=='engineering'


def test_decisions_are_immutable_scoped_and_stale_on_any_target_revision():
    before=snapshot(); after=wording_edit(before)
    log=review.ReviewLog(record_id='review-log',revision='1')
    old=decision(before)
    log=review.record_decision(log,old)
    assert review.record_decision(log,old)==log
    assert review.review_status(log,before,'content')=='accepted'
    assert review.review_status(log,after,'content')=='stale'
    assert review.review_status(log,before,'engineering')=='pending'
    with pytest.raises(ValueError,match='immutable'):
        review.record_decision(log,old.validated_replace(outcome='rejected'))
    log=review.record_decision(log,decision(before,outcome='changes_requested',record_id='new-decision'))
    assert review.review_status(log,before,'content')=='changes_requested'


def test_content_visual_decisions_cannot_approve_engineering_change_or_release():
    before=snapshot(); after=before.validated_replace(revision='2',geometry=(source.upstream.ref('new-geometry'),))
    result=review.classify_edit(edit_request(before,after))
    log=review.ReviewLog(record_id='review-log',revision='1',decisions=(decision(after,'content'),decision(after,'visual')))
    assert review.apply_decisions(result,log).resolution=='pending'
    log=review.record_decision(log,decision(after,'engineering'))
    changed=review.apply_decisions(result,log)
    assert changed.resolution=='reviewed' and changed.invalidations
    assert all(not d.release_authorized for d in changed.decisions)


def test_ambiguous_edit_remains_pending_despite_all_supplied_reviews():
    before=snapshot(); after=wording_edit(before)
    result=review.classify_edit(edit_request(before,after))
    log=review.ReviewLog(record_id='review-log',revision='1',decisions=tuple(decision(after,s) for s in ('engineering','content','visual')))
    assert review.apply_decisions(result,log).resolution=='pending'


def test_renderer_requires_explicit_asset_scope_for_manual_and_automatic_steps():
    req=render_request()
    with pytest.raises(ValueError,match='explicit required/optional'):
        req.validated_replace(asset_declarations=())


def test_renderer_preserves_current_scoped_reviews_without_changing_reviewed_html():
    req=render_request(); base=renderer.render_instructions(req); current=snapshot()
    log=review.ReviewLog(record_id='review-log',revision='1',decisions=tuple(decision(current,s) for s in ('engineering','content','visual')))
    result=renderer.render_instructions(req.validated_replace(review_snapshot=current,review_log=log))
    assert result.review_status=='accepted'
    assert result.html==base.html and result.package.pages==base.package.pages
    assert json.loads(result.instruction_json)['review_scopes']=={s:'accepted' for s in ('engineering','content','visual')}
    assert not result.release_authorized
    with pytest.raises(ValueError,match='snapshot is stale'):
        renderer.render_instructions(req.validated_replace(review_snapshot=current.validated_replace(revision='2',pages=(source.upstream.ref('stale-page'),)),review_log=log))
