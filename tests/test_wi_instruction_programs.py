"""Programs 26-30 synthetic offline checks; no factory qualification implied."""
from functools import lru_cache
import pytest
from work_instruction import assembly_plan_validation as coverage
from work_instruction import cad_instruction_output as content
from work_instruction import assembly_recipe_adapter as adapter
from work_instruction import cad_instruction_illustrations as illustrations
from work_instruction.assembly_contracts import StepActionUse
import test_wi_validation_programs as upstream


@lru_cache(maxsize=1)
def content_request():
    result = coverage.validate_plan(upstream.complete_coverage_request())
    declarations = tuple(content.ContentDeclaration(record_id=a.record_id+':'+category, revision='1',
        action=a.as_reference(), category=category, disposition='supplied',
        text='Synthetic sourced '+category+' content; see exact canonical engineering fields.',
        evidence=(upstream.ref('specification:'+category),), author='offline-fixture')
        for a in result.request.journal.plan.catalogue.actions for category in content.CATEGORIES)
    return content.ContentRequest(record_id='instruction-content', revision='1', coverage=result,
        inputs=result.request.journal.plan.catalogue.model.inputs, declarations=declarations,
        owner_sha256=content.owner_stamp())


def test_content_preserves_canonical_facts_original_receipts_and_sources(monkeypatch):
    req = content_request()
    def forbidden(*a, **k): raise AssertionError('No downstream coverage or physics replay')
    monkeypatch.setattr(coverage, 'validate_plan', forbidden)
    monkeypatch.setattr(upstream.engine, 'evaluate_motion', forbidden)
    result = content.prepare_content(req)
    assert result.status == 'prepared_draft', result.findings
    assert tuple(a.step for a in result.actions) == req.coverage.request.candidate.steps
    for action in result.actions:
        assert action.original_evidence and action.review_required
        assert action.action in req.coverage.request.journal.plan.catalogue.actions
    assert content.verified_content(result) == result
    assert not result.release_authorized


def test_content_missing_categories_are_action_scoped_diagnostics():
    result = content.prepare_content(content_request().validated_replace(declarations=()))
    assert result.status == 'diagnostic'
    assert all(a.missing == content.CATEGORIES for a in result.actions)
    assert result.illustration_requests and all(r.depiction == 'static' for r in result.illustration_requests)


def test_content_rejects_changed_bom_stale_action_and_forged_coverage():
    req = content_request()
    with pytest.raises(ValueError, match='source revisions'):
        req.validated_replace(inputs=req.inputs.validated_replace(bom_rows=tuple(r.validated_replace(description='Changed BOM') for r in req.inputs.bom_rows)))
    with pytest.raises(ValueError, match='stale or unselected'):
        req.validated_replace(declarations=(req.declarations[0].validated_replace(action=upstream.ref('other')),))
    with pytest.raises(ValueError, match='Unverified'):
        req.validated_replace(coverage=req.coverage.validated_replace(limitations=()))


def test_content_not_required_cannot_erase_existing_engineering_fields():
    req = content_request()
    target = next(d for d in req.declarations if d.category=='acceptance' and next(a for a in req.coverage.request.journal.plan.catalogue.actions if a.as_reference()==d.action).completion_conditions)
    declarations = tuple(d.validated_replace(disposition='not_required') if d==target else d for d in req.declarations)
    result = content.prepare_content(req.validated_replace(declarations=declarations))
    assert result.status == 'diagnostic' and any('contradicts' in s for s in result.findings)


def test_modified_content_cannot_be_reused():
    result = content.prepare_content(content_request())
    with pytest.raises(ValueError, match='Altered instruction'):
        content.verified_content(result.validated_replace(actions=(result.actions[0].validated_replace(text='Invented facts'), *result.actions[1:])))


def test_coverage_owner_cache_requires_explicit_reload_after_eviction():
    req = content_request()
    saved = req.coverage
    with coverage._RESULT_LOCK:
        coverage._VERIFIED_RESULTS.pop(coverage._result_key(saved), None)
    with pytest.raises(ValueError, match='explicitly reload'):
        content.prepare_content(req)
    assert coverage.reload_coverage(saved.model_dump_json(), saved.request) == saved
    assert content.prepare_content(req).status == 'prepared_draft'


def recipe_request():
    return adapter.RecipeRequest(record_id='instruction-recipe', revision='1',
        content=content.prepare_content(content_request()), owner_sha256=adapter.owner_stamp())


def test_recipe_preserves_every_action_and_bidirectional_trace_without_revalidation(monkeypatch):
    req = recipe_request()
    def forbidden(*a, **k): raise AssertionError('No coverage replay')
    monkeypatch.setattr(coverage, 'validate_plan', forbidden)
    result = adapter.convert_recipe(req)
    assert result.status == 'ready_for_rendering', result.blockers
    recipe = result.handoff.recipe
    assert recipe.actions == tuple(a.action for a in req.content.actions)
    assert len(recipe.action_to_steps) == len(recipe.actions)
    assert result.review_status == 'pending' and not result.release_authorized
    assert adapter.verified_recipe(result) == result


def test_recipe_missing_content_and_order_changes_are_blockers():
    req = recipe_request()
    actions = [c.action.record_id for c in req.content.actions]
    presentation = tuple(adapter.PresentationStep(step_id='s'+str(i), actions=(StepActionUse(action_id=a, segment=1),)) for i,a in enumerate(reversed(actions)))
    result = adapter.convert_recipe(req.validated_replace(presentation=presentation))
    assert result.status == 'blocked' and result.handoff is None
    partial = content.prepare_content(content_request().validated_replace(declarations=()))
    assert adapter.convert_recipe(req.validated_replace(content=partial)).produced_profile == 'diagnostic'


def test_split_action_references_do_not_duplicate_canonical_quantities():
    req = recipe_request()
    first, *rest = [c.action.record_id for c in req.content.actions]
    presentation = (adapter.PresentationStep(step_id='first-a', actions=(StepActionUse(action_id=first, segment=1),)),
        adapter.PresentationStep(step_id='first-b', actions=(StepActionUse(action_id=first, segment=2),)),
        *(adapter.PresentationStep(step_id='s'+str(i), actions=(StepActionUse(action_id=a, segment=1),)) for i,a in enumerate(rest)))
    result = adapter.convert_recipe(req.validated_replace(presentation=presentation))
    assert result.status == 'ready_for_rendering', result.blockers
    assert result.handoff.recipe.action_to_steps[0].step_ids == ('first-a','first-b')
    assert len(result.handoff.recipe.actions) == len(req.content.actions)
    bad = (presentation[0],presentation[1].validated_replace(actions=(StepActionUse(action_id=first,segment=3),)),*presentation[2:])
    assert adapter.convert_recipe(req.validated_replace(presentation=bad)).status == 'blocked'


def test_recipe_never_interleaves_split_completion_with_next_action():
    req = recipe_request(); ids = [c.action.record_id for c in req.content.actions]
    order = [ids[0], ids[1], ids[0], *ids[2:]]
    presentation = tuple(adapter.PresentationStep(step_id='s'+str(i),actions=(StepActionUse(action_id=a,segment=2 if i==2 else 1),)) for i,a in enumerate(order))
    assert adapter.convert_recipe(req.validated_replace(presentation=presentation)).status == 'blocked'


def illustration_request(required=True):
    result = adapter.convert_recipe(recipe_request())
    cat = result.handoff.catalogue
    meshes = []
    for o in cat.model.inputs.occurrences:
        meshes.append(illustrations.CadMesh(record_id='mesh:'+o.occurrence_id,revision='1',object_id=o.occurrence_id,
            source_object=illustrations.occurrence_source(o,cat.context),geometry_key=o.geometry_reference,local_frame_id=o.placement.child_frame_id,
            vertices_mm=((0.,0.,0.),(2.,0.,0.),(0.,2.,0.),(0.,0.,2.)),triangles=((0,1,2),(0,1,3),(0,2,3),(1,2,3)),
            tessellation_evidence=(upstream.ref('synthetic-cad-tessellation'),)))
    objects = {o.object_id:o for e in result.request.content.request.coverage.request.evidence
        for o in e.request.execution.environment.objects if o.category in {'tool_attachment','fixture'} and o.disposition=='included'}
    for o in objects.values():
        meshes.append(illustrations.CadMesh(record_id='mesh:'+o.object_id,revision='1',object_id=o.object_id,source_object=o.as_reference(),
            geometry_key=o.geometry.record_sha256,local_frame_id=o.placement.child_frame_id,vertices_mm=((0.,0.,0.),(1.,0.,0.),(0.,1.,0.)),triangles=((0,1,2),),
            tessellation_evidence=(upstream.ref('synthetic-tool-tessellation'),)))
    return illustrations.IllustrationBuildRequest(record_id='instruction-illustrations',revision='1',recipe=result,meshes=tuple(meshes),
        assets=tuple(illustrations.AssetDeclaration(step_id=s.step_id,required=required,reason='Explicit synthetic illustration scope') for s in result.handoff.recipe.steps),
        owner_sha256=illustrations.owner_stamp())


def test_illustrations_bind_exact_geometry_states_tools_and_bytes():
    req = illustration_request(); result = illustrations.build_illustrations(req)
    assert result.manifest.status == 'ready', result.omissions
    assert len(result.images) == len(req.assets)
    result.manifest.assert_recipe(req.recipe.handoff.recipe)
    for image in result.images:
        image.asset.artifact.assert_bytes(image.svg.encode())
        assert 'no validated motion' in image.svg
        assert image.visual_review == 'pending'
        assert [f.phase for f in image.frames] == ['before','after']
        assert 'foreignObject' not in image.svg
        assert 'font:14px monospace' in image.svg
    assert any(o.category=='tool' for image in result.images for f in image.frames for o in f.objects)


def test_missing_stale_and_optional_geometry_are_not_silently_substituted():
    req = illustration_request()
    missing = illustrations.build_illustrations(req.validated_replace(meshes=()))
    assert missing.manifest.status == 'incomplete' and not missing.images and missing.omissions
    optional = req.validated_replace(meshes=(),assets=tuple(d.validated_replace(required=False) for d in req.assets))
    optional_result = illustrations.build_illustrations(optional)
    assert optional_result.manifest.status == 'ready' and optional_result.omissions
    changed = tuple(m.validated_replace(geometry_key='wrong-source') for m in req.meshes)
    stale = illustrations.build_illustrations(req.validated_replace(meshes=changed))
    assert stale.manifest.status == 'incomplete' and not stale.images


def test_mesh_indices_units_and_asset_hashes_are_checked():
    req = illustration_request(); mesh=req.meshes[0]
    with pytest.raises(ValueError,match='indices'): mesh.validated_replace(triangles=((0,1,99),))
    with pytest.raises(ValueError): mesh.validated_replace(unit='inch')
    result=illustrations.build_illustrations(req)
    with pytest.raises(ValueError,match='size/hash'):
        result.images[0].validated_replace(svg=result.images[0].svg+' ')


def test_illustration_pose_applies_translation_once_and_omits_uninstalled_context():
    req=illustration_request(); result=illustrations.build_illustrations(req)
    image=result.images[0]; before=image.frames[0]
    covered=req.recipe.request.content.request.coverage
    state=next(s for s in (covered.request.journal.initial,*(e.candidate for e in covered.request.journal.events)) if s.as_reference()==before.state)
    visible={o.object_id for o in before.objects if o.category=='occurrence'}
    assert visible=={o.occurrence_id for o in state.occurrences if o.installation not in {'uninstalled','removed'}}
    obj=image.frames[-1].objects[0]; p=illustrations._point(obj.placement,(0.,0.,0.))
    assert p==(obj.placement.matrix[3],obj.placement.matrix[7],obj.placement.matrix[11])
