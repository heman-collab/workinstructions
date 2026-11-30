"""Real STEP scene integration; native identities and source declarations are fixtures."""
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from types import MappingProxyType
from typing import get_args
from uuid import uuid4

import pytest

cq = pytest.importorskip("cadquery")
import cad_interpretation_coverage as coverage
import cad_part_catalog as catalog
import cad_assembly_structure as structure
import cad_format_adapters as adapters
import test_wi_cad_feature_recognition as geometry_samples
import test_wi_cad_bom_matcher as matching_samples
import test_wi_cad_mating_analysis as mating_samples
import test_wi_cad_entry as coordinator_samples
import test_wi_workflow as workflow_samples
from work_instruction import assembly_scene_adapter as scene
from work_instruction import cad_bom_matcher as matching
from work_instruction import cad_entry as cad
from work_instruction import plan
from work_instruction.assembly_contracts import ContractContext, InputSnapshot, SourceRecord
from work_instruction.planning_settings import ConsumerId, resolve_settings
from run_records import RunManifest, RunStore


def prepared(tmp_path, *, nested=False, missing_definition=False, specs=None, identified=True, quantity=True, consumers=None, **geometry_options):
    if nested:
        _, features, _ = mating_samples.prepared(tmp_path, nested=True, **geometry_options)
        fr, cp = features.result.request, features.catalog
    else:
        fr, cp, _ = geometry_samples.prepared(tmp_path, **geometry_options)
    if missing_definition:
        source = cp.structure.source
        report = source.result.semantics
        first, *others = report.instances
        first = first.validated_replace(definition=None, issues=("Explicit source fixture: definition is unresolved",))
        report = report.validated_replace(instances=(first, *others),fields=geometry_samples.tree.field_status(report,assembly_tree="partial"))
        geo = source.result.geometry.validated_replace(semantics=report.as_reference())
        result = adapters._result(source.result.request, source.result.selection, report, geo)
        source = replace(source, result=result)
        sp = structure.build_assembly_structure(cp.structure.result.request.validated_replace(adapter=result), source)
        cr = cp.result.request
        refs = tuple(sp.result.as_reference() if r.record_id == cr.structure.record_id else r for r in cr.current_context.dependencies)
        cr = cr.validated_replace(structure=sp.result, current_context=cr.current_context.validated_replace(dependencies=refs))
        cp = catalog.build_part_catalog(cr, sp)
        unresolved = {o.occurrence_id for o in sp.result.structure.occurrences if o.definition_id is None}
        fr = fr.validated_replace(catalog=cp.result, placements=tuple(p for p in fr.placements if p.occurrence_id not in unresolved))
    count = len(cp.result.request.structure.structure.occurrences)
    bom, originals = matching_samples.prepared_bom(specs if specs is not None else [dict(number="P1", quantity=float(count), unit="each", basis="per_assembly")])
    mr = matching.MatchingRequest(record_id="scene-matching", revision="7", structure=cp.structure.result,
        bom=bom, context=matching_samples.context(cp.structure.result, None, bom), engine=matching.engine_stamp())
    data = (mr, cp.structure, None, originals)
    if identified:
        data = matching_samples.identified(data, quantity=quantity)
    mp = matching.build_matching(*data)
    cr = coverage.CoverageRequest(record_id="scene-coverage", revision="9", owner_sha256=coverage.owner_stamp(), catalogue=cp.result)
    cv = coverage.build_interpretation_coverage(cr, coverage.CoverageRuntime((cp,)))
    refs = {}
    sources = {}
    for context in (cp.result.request.current_context, mp.result.request.context):
        for ref in context.dependencies:
            if ref.record_id in refs:
                assert refs[ref.record_id] == ref
            refs[ref.record_id] = ref
        for source in context.sources:
            sources[source.source_id] = source
    for value in (cp.result, mp.result, cv.result):
        refs[value.record_id] = value.as_reference()
    context = ContractContext(assembly_id="assembly", assembly_revision="A", request=matching_samples.ref("wi-request"),
        sources=tuple(sources.values()), settings=(), dependencies=tuple(refs.values()))
    source_records = tuple(f.source for f in cp.structure.source.result.request.intake.request.files)
    source_records += (SourceRecord(source_id=bom.source.source_id, revision=bom.source.revision, kind="bom", declared_format="json",
        location="synthetic-source.json", availability="available", content_sha256=bom.source.content_sha256),)
    req = scene.SceneRequest(record_id="scene-request", revision="3", context=context, catalog=cp.result, matching=mp.result,
        coverage=cv.result, sources=source_records, placements=fr.placements, engine=scene.engine_stamp(),
        consumers=consumers or (scene.SceneConsumer(consumer_id="planning", inputs=("geometry", "mapping", "quantity")),))
    return req, scene.SceneRuntime(catalog=cp, matching=mp)


def by_occurrence(result):
    return {o.original.occurrence_id:o for o in result.occurrences}


def test_repeated_physical_occurrences_and_all_original_bom_evidence_survive(tmp_path):
    req, runtime = prepared(tmp_path)
    package = scene.build_scene(req, runtime)
    result = package.result
    originals = req.catalog.request.structure.structure.occurrences
    assert tuple(o.original for o in result.occurrences) == originals
    assert len({o.original.occurrence_id for o in result.occurrences}) == 3
    assert len({o.original.definition_id for o in result.occurrences}) == 1
    assert result.request.matching == req.matching
    assert result.request.matching.request.bom == req.matching.request.bom
    assert result.request.coverage == req.coverage
    assert result.model is not None
    assert result.model.inputs.bom_rows == req.matching.request.bom.rows
    assert result.model.inputs.mappings == req.matching.matching.mappings
    assert not result.model.groups and not result.model.joints and not result.model.authored_occurrences
    assert len(package.geometry) == 1  # One local definition handle, three distinct source occurrences.


@pytest.mark.parametrize("direct", [False, True])
def test_geometry_binds_exact_original_or_converted_bytes(tmp_path, direct):
    req, runtime = prepared(tmp_path, direct=direct)
    package = scene.build_scene(req, runtime)
    loaded = package.result.geometry[0]
    link = req.catalog.request.geometry_links[0]
    report = req.catalog.request.interpreter_reports[0]
    assert loaded.source == report.source
    assert loaded.report == report.as_reference()
    assert loaded.interpreter_part_id == link.interpreter_part_id
    assert loaded.local_frame_id == link.local_frame_id
    assert package.result.model is not None
    assert (report.input_artifact is None) is direct
    # CAD, prepared BOM, catalogue and matching revisions legitimately differ.
    assert req.catalog.revision != req.matching.revision
    assert req.sources[0].revision != req.sources[-1].revision


def test_nonidentity_geometry_mapping_composes_once_and_keeps_handle_local(tmp_path):
    req, runtime = prepared(tmp_path, translations=((10., 20., 30.),), rotated=True, geometry_shift=(2., 3., 4.))
    package = scene.build_scene(req, runtime)
    entry = package.result.occurrences[0]
    # 90-degree source rotation sends geometry-local (2,3,4) to (-3,2,4).
    assert tuple(entry.world_geometry_pose.matrix[i] for i in (3, 7, 11)) == pytest.approx((7., 22., 34.))
    assert entry.original.source_local_transform == req.catalog.request.structure.structure.occurrences[0].source_local_transform
    handle = next(iter(package.geometry.values()))
    bounds = handle.BoundingBox()
    assert (bounds.xmin, bounds.ymin, bounds.zmin) == pytest.approx((-10., -10., -5.))
    assert package.result.model.inputs.occurrences[0].placement == entry.original.world_transform


def test_nested_hierarchy_preserves_both_source_and_assembly_placements(tmp_path):
    req, runtime = prepared(tmp_path, nested=True, translations=((10., 0., 0.), (0., 5., 0.)))
    package = scene.build_scene(req, runtime)
    originals = req.catalog.request.structure.structure.occurrences
    entries = by_occurrence(package.result)
    for original in originals:
        assert entries[original.occurrence_id].original == original
    child = next(o for o in originals if o.parent_occurrence_id is not None)
    assert tuple(child.world_transform.matrix[i] for i in (3,7,11)) == pytest.approx((10.,5.,0.))
    assert entries[child.occurrence_id].world_geometry_pose.matrix == child.world_transform.matrix
    assert next(o for o in package.result.model.inputs.occurrences if o.occurrence_id == child.occurrence_id).parent_occurrence_id == child.parent_occurrence_id


def test_missing_mapping_blocks_only_affected_occurrence_and_never_drops_it(tmp_path):
    req, runtime = prepared(tmp_path)
    missing = req.placements[-1].occurrence_id
    req = req.validated_replace(placements=req.placements[:-1])
    result = scene.build_scene(req, runtime).result
    assert len(result.occurrences) == 3
    assert by_occurrence(result)[missing].world_geometry_pose is None
    assert result.availability[0].blocking_occurrence_ids == (missing,)
    assert result.model is None


def test_configuration_uncertainty_and_suppression_remain_explicit(tmp_path):
    req, runtime = prepared(tmp_path, states=("active", "suppressed", "unresolved"),
        consumers=(scene.SceneConsumer(consumer_id="geometry",inputs=("geometry",)),))
    result = scene.build_scene(req, runtime).result
    originals = req.catalog.request.structure.structure.occurrences
    assert tuple(o.original.effective_configuration_state for o in result.occurrences) == tuple(o.effective_configuration_state for o in originals)
    assert {o.effective_configuration_state for o in originals} == {"active", "suppressed", "unresolved"}
    assert len(result.occurrences) == 3
    assert len(result.availability[0].blocking_occurrence_ids) == 2


def test_unknown_definition_stays_in_full_scene_without_invented_shared_model(tmp_path):
    req, runtime = prepared(tmp_path, missing_definition=True)
    result = scene.build_scene(req, runtime).result
    unknown = next(o for o in req.catalog.request.structure.structure.occurrences if o.definition_id is None)
    assert by_occurrence(result)[unknown.occurrence_id].original == unknown
    assert len(result.occurrences) == 3
    assert result.model is None
    assert unknown.occurrence_id in result.availability[0].blocking_occurrence_ids


def test_matcher_ambiguity_is_carried_without_selecting_a_winner(tmp_path):
    req, runtime = prepared(tmp_path, specs=[dict(number="P1",quantity=3.,unit="each",basis="per_assembly"),dict(number="P1",quantity=3.,unit="each",basis="per_assembly")])
    result = scene.build_scene(req, runtime).result
    assert result.request.matching == req.matching
    assert all(m.status == "ambiguous" for m in req.matching.matching.occurrences)
    assert set(result.availability[0].blocking_occurrence_ids) == {o.original.occurrence_id for o in result.occurrences}
    assert result.model.inputs.mappings == req.matching.matching.mappings


def test_quantity_mismatch_remains_scoped_and_blocks_planning_readiness(tmp_path):
    req, runtime = prepared(tmp_path, specs=[dict(number="P1",quantity=17.,unit="each",basis="per_assembly")])
    result = scene.build_scene(req, runtime).result
    assert result.request.matching.matching.quantities[0].status == "mismatch_in_declared_scope"
    assert result.request.matching.matching.quantities[0].expected_instances == 17
    assert len(result.model.inputs.occurrences) == 3
    assert result.availability[0].blocking_occurrence_ids


def test_legacy_diagnostic_order_does_not_change_scene_facts(tmp_path):
    req,runtime=prepared(tmp_path,identified=False)
    result=scene.build_scene(req,runtime).result
    raw=result.model_dump(mode='json')
    raw['availability'][0]['issues'].reverse()
    loaded=scene.SceneResult.model_validate(raw)
    assert loaded.availability[0].issues==tuple(raw['availability'][0]['issues'])
    assert loaded.occurrences==result.occurrences
    raw['availability'][0]['issues'].pop()
    with pytest.raises(ValueError,match='Scene snapshot differs'):
        scene.SceneResult.model_validate(raw)


def test_consumer_scope_and_inputs_do_not_promote_unmatched_rows(tmp_path):
    req, runtime = prepared(tmp_path, identified=False)
    first = req.placements[0].occurrence_id
    req = req.validated_replace(consumers=(scene.SceneConsumer(consumer_id="illustration", occurrence_ids=(first,), inputs=("geometry",)),
        scene.SceneConsumer(consumer_id="planning", inputs=("geometry", "mapping", "quantity"))))
    result = scene.build_scene(req, runtime).result
    assert not result.availability[0].blocking_occurrence_ids
    assert result.availability[1].blocking_occurrence_ids
    assert result.request.matching.matching.mappings == req.matching.matching.mappings


@pytest.mark.parametrize("which", ["original", "artifact", "bom"])
def test_modified_source_bytes_are_rejected_before_geometry_use(tmp_path, which):
    req, runtime = prepared(tmp_path)
    if which == "bom":
        runtime = replace(runtime, matching=replace(runtime.matching, bom_originals={"bom":b"changed"}))
    else:
        source = runtime.catalog.structure.source
        field = "originals" if which == "original" else "artifacts"
        changed = dict(getattr(source, field))
        changed[next(iter(changed))] = b"changed"
        source = replace(source, **{field:changed})
        runtime = replace(runtime, catalog=replace(runtime.catalog, structure=replace(runtime.catalog.structure, source=source)))
    with pytest.raises(ValueError):
        scene.build_scene(req, runtime)


def test_stale_engine_is_rejected(tmp_path):
    req, runtime = prepared(tmp_path)
    changed = req.engine.validated_replace(geometry=req.engine.geometry.validated_replace(ocp_version="stale-kernel"))
    with pytest.raises(ValueError):
        scene.build_scene(req.validated_replace(engine=changed), runtime)


def test_unknown_consumer_occurrence_is_rejected(tmp_path):
    req, _ = prepared(tmp_path)
    with pytest.raises(ValueError):
        req.validated_replace(consumers=(scene.SceneConsumer(consumer_id="bad-scope", occurrence_ids=("invented",), inputs=("geometry",)),))


def test_serialized_scene_reload_rechecks_sources_and_preserves_exact_result(tmp_path):
    req, runtime = prepared(tmp_path)
    package = scene.build_scene(req, runtime)
    restored = scene.reload_scene(package.result.model_dump_json(), req, runtime)
    assert restored.result == package.result
    assert restored.geometry
    raw = package.result.model_dump(mode="json")
    raw["occurrences"][0]["original"]["occurrence_id"] = "invented"
    with pytest.raises(ValueError):
        scene.reload_scene(json.dumps(raw), req, runtime)


def test_verified_loaded_cache_avoids_all_file_imports(tmp_path, monkeypatch):
    req, runtime = prepared(tmp_path)
    loaded = scene.materialize_scene_geometry(req, runtime)
    def forbidden(*args, **kwargs):
        raise AssertionError("Reused geometry must not import any CAD file")
    monkeypatch.setattr(cq.Assembly, "load", forbidden)
    monkeypatch.setattr(cq.importers, "importStep", forbidden)
    import universal_cad_interpreter as interpreter
    monkeypatch.setattr(interpreter, "interpret_cad", forbidden)
    result = scene.build_scene(req, replace(runtime, loaded=loaded))
    assert result.geometry
    assert result.result.model is not None


def test_cache_without_solids_materializes_verified_step_once(tmp_path, monkeypatch):
    req, runtime = prepared(tmp_path)
    calls = []
    original = cq.Assembly.load
    def observe(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)
    monkeypatch.setattr(cq.Assembly, "load", observe)
    result = scene.build_scene(req, runtime)
    assert result.geometry and len(calls) == 1


def test_copied_cache_receipt_does_not_authenticate_fabricated_runtime_package(tmp_path):
    req, runtime = prepared(tmp_path)
    loaded = scene.materialize_scene_geometry(req, runtime)
    forged = scene.LiveGeometryCache(loaded.receipt, loaded.handles)
    with pytest.raises(ValueError):
        scene.build_scene(req, replace(runtime, loaded=forged))


def test_mutated_live_shape_is_rejected_even_when_python_identity_is_unchanged(tmp_path):
    req, runtime = prepared(tmp_path)
    loaded = scene.materialize_scene_geometry(req, runtime)
    handle = next(iter(loaded.handles.values()))
    handle.wrapped = handle.translate((50., 0., 0.)).wrapped
    with pytest.raises(ValueError):
        scene.build_scene(req, replace(runtime, loaded=loaded))


def test_consumer_handoff_retains_exact_scope_and_source_authority(tmp_path):
    req, runtime = prepared(tmp_path)
    chosen = req.placements[1].occurrence_id
    req = req.validated_replace(consumers=(scene.SceneConsumer(consumer_id="illustration",occurrence_ids=(chosen,),inputs=("geometry",)),))
    package = scene.build_scene(req, runtime)
    handoff = scene.scene_handoff(package,req,"illustration")
    assert tuple(o.original.occurrence_id for o in handoff.occurrences) == (chosen,)
    assert handoff.scene == package.result.as_reference()
    assert handoff.request == req.as_reference()
    assert handoff.authority == "source_scene_input_only"
    assert handoff.availability.status == "inputs_available"
    with pytest.raises(ValueError):
        scene.scene_handoff(package,req,"undeclared-consumer")


class CoordinatorCase:
    """Real coordinator/scene/STEP; captured native source declarations remain fixtures."""
    def __init__(self, tmp_path, *, modify_interpretation=None, modify_provider=None):
        self.scene_request, self.runtime = prepared(tmp_path, direct=True)
        self.calls = []
        self.modify_interpretation = modify_interpretation
        self.modify_provider = modify_provider
        self.binding = scene.bind_scene(self.provide)
        self.config = cad.CadConfiguration(record_id="scene-coordinator-config", revision="1", stages=cad.stage_scope("scene"),
            policy_references=(matching_samples.ref("source-policy"),), runtime_versions=self.binding.runtime_versions,
            interpretation_schema="stonair-universal-cad-interpretation-7")
        base = workflow_samples.request(tmp_path, "cad_bom", profile="diagnostic", publish=False)
        instruction = base.instruction.validated_replace(run_id="scene-"+uuid4().hex, assembly_id="assembly", assembly_revision="A",
            inputs=InputSnapshot(sources=self.scene_request.sources),
            mode_inputs=dict(mode="cad_bom", bom_source_id="bom", cad_source_ids=("model",)))
        request = base.validated_replace(instruction=instruction, evidence=(*self.scene_request.context.dependencies,self.config.as_reference()),
            quantity_bases=self.scene_request.matching.request.bom.bases,
            settings=base.settings.validated_replace(consumers=tuple(dict(consumer_id=c) for c in get_args(ConsumerId))))
        self.request = request
        self.settings = resolve_settings(request.settings)
        self.context = plan._context(request, self.settings)
        self.scene_request = self.scene_request.validated_replace(context=self.context)
        self.bom_result = plan.OwnerResult(record_id="scene-prepared-bom",revision="1",owner_id="parse",operation="prepare_bom",
            call=matching_samples.ref("parse-call"),context=self.context,outcome="succeeded",bom=self.scene_request.matching.request.bom)
        self.sources = {**self.runtime.catalog.structure.source.originals, **self.runtime.matching.bom_originals}
        interpreter_binding = cad.CadOwnerBinding("captured-real-step-observations",self.interpret,runtime_versions=self.binding.runtime_versions)
        self.coordinator = cad.AssemblyPlanningCoordinator(self.config, cad.CadServices({"module_61":interpreter_binding,"wi_scene":self.binding}))
        self.store = RunStore(request.instruction.output.destination)
        captured_paths = []
        for source_id, content in self.sources.items():
            path = tmp_path / ("captured-"+source_id+".source")
            path.write_bytes(content)
            captured_paths.append(str(path))
        self.store.create_run(RunManifest(run_id=request.instruction.run_id,invocation_id=uuid4().hex,created_at=datetime.now(timezone.utc),
            context=self.context,effective_settings=plan.record_reference(self.settings,"effective-settings",self.settings.schema_version),
            code_revision="scene-owner-integration-test",schema_versions=(dict(component="cad",version=cad.VERSION),),runtime_versions=self.config.runtime_versions,
            input_paths=tuple(captured_paths),requested_profile="diagnostic"))
        self.count = 0

    def interpret(self, invocation):
        call = invocation.call
        observations = [dict(source=r.source.model_dump(mode="json"), observation=json.loads(r.report_json))
            for r in self.scene_request.catalog.request.interpreter_reports]
        if self.modify_interpretation:
            observations = self.modify_interpretation(observations)
        payload = plan.OwnerPayload(record_id="captured-interpretation:"+call.record_id,revision="1",
            owner_schema=self.config.interpretation_schema,data_json=cad.canonical_json_bytes(dict(observations=observations)).decode(),
            evidence=(self.config.as_reference(),))
        return cad.CadOwnerResponse(cad.CadOwnerResult(record_id="interpreter:"+call.record_id,revision="1",stage_id=call.stage_id,
            owner_id=call.owner_id,call=call.as_reference(),context=call.context,outcome="succeeded",interpretation=payload))

    def provide(self, invocation):
        self.calls.append(invocation)
        request = self.scene_request.validated_replace(context=invocation.call.context)
        runtime = self.runtime
        if self.modify_provider:
            request, runtime = self.modify_provider(invocation, request, runtime)
        return request, runtime

    def run(self, phase="prepare", previous=None):
        self.count += 1
        call = plan.StageCall(record_id=f"scene-parent-{self.count}",revision="1",instruction=self.request.instruction,context=self.context,
            settings=self.settings,owner_id="wi_cad_entry",operation=phase,
            dependencies=(self.bom_result,*((previous.result,) if previous else ())),requirements=(),quantity_bases=self.request.quantity_bases)
        return self.coordinator.run(plan.Invocation(call,MappingProxyType(self.sources),plan.RunControl()))


def test_actual_coordinator_prepares_and_restores_exact_scene_after_geometry_release(tmp_path):
    case = CoordinatorCase(tmp_path)
    first = case.run()
    before = coordinator_samples.report(first)
    assert first.result.outcome == "succeeded", before.findings
    before_scene = next(s.result for s in before.stages if s.stage_id == "scene")
    assert before_scene.scene is not None
    assert before_scene.geometry
    assert before_scene.payloads
    case.coordinator.clear_geometry()
    restored = case.run("plan",first)
    after = coordinator_samples.report(restored)
    assert restored.result.outcome == "succeeded", after.findings
    after_scene = next(s.result for s in after.stages if s.stage_id == "scene")
    assert after_scene.scene == before_scene.scene
    assert after_scene.geometry == before_scene.geometry
    assert [i.call.operation for i in case.calls] == ["prepare", "restore_geometry"]
    assert case.coordinator._geometry
    assert not restored.result.recipe and not restored.result.coverage


def test_coordinator_rejects_geometry_packages_for_different_interpreter_observations(tmp_path):
    def change(observations):
        observations[0]["observation"]["parts"][0]["name"] = "Different retained observation"
        return observations
    case = CoordinatorCase(tmp_path,modify_interpretation=change)
    response = case.run()
    report = coordinator_samples.report(response)
    assert response.result.outcome == "failed"
    assert next(s for s in report.stages if s.stage_id=="scene").result is None
    assert any(i.owner_id=="wi_scene" for i in report.findings)


def test_coordinator_rejects_provider_context_for_different_instruction(tmp_path):
    def change(invocation, request, runtime):
        return request.validated_replace(context=request.context.validated_replace(request=matching_samples.ref("another-instruction"))), runtime
    case = CoordinatorCase(tmp_path,modify_provider=change)
    response = case.run()
    assert response.result.outcome == "failed"
    assert not case.coordinator._geometry

