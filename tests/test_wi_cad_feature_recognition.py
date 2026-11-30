"""Real STEP/kernel owner integration; native semantic fixtures are explicitly synthetic."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import pytest

cq = pytest.importorskip("cadquery")
import cad_feature_recognition as features
import cad_part_catalog as catalog
import cad_assembly_structure as structure
import cad_format_adapters as adapters
import universal_cad_interpreter as interpreter
import test_wi_cad_assembly_structure as tree
import test_wi_cad_part_catalog as inventory
import test_wi_cad_format_adapters as native
from work_instruction.assembly_contracts import ArtifactReference


def prepared(tmp_path, shape=None, *, translations=((0.,0.,0.), (0.,0.,30.), (0.,0.,60.)), states=None,
             rotated=False, geometry_shift=(0.,0.,0.), format_name="step", direct=False):
    if shape is None:
        shape = cq.Workplane().box(20,20,10).faces(">Z").workplane().hole(4)
    path = tmp_path / "part.step"
    cq.exporters.export(shape, str(path))
    content = path.read_bytes()
    actual = interpreter.interpret_cad(path)

    def semantics(call):
        original = native.semantics(call)
        definition = original.entities[0]
        definitions = (definition, *(definition.validated_replace(entity_id=f"design-{i}") for i in range(1, len(actual["parts"]))))
        document = native.entity(call, "document", "document")
        occurrences = tuple(native.entity(call, f"copy-{i}", "occurrence") for i in range(len(translations)))
        instances = tuple(adapters.NativeInstance(occurrence=o, definition=definitions[i % len(definitions)], parent=None,
            instance_path=(o.entity_id,), configuration_state=states[i] if states else "active",
            issues=("Explicit test configuration uncertainty",) if states and states[i] == "unresolved" else (),
            local_transform=tree.matrix("assembly", f"source-frame-{i}", translation=t, z90=rotated))
            for i, (o, t) in enumerate(zip(occurrences, translations)))
        return original.validated_replace(entities=(*definitions, document, *occurrences), instances=instances, mates=(),
            fields=tree.field_status(original, declared_mates="not_present", assembly_tree="partial" if states and "unresolved" in states else "recognized"))

    def geometry(call):
        base = native.geometry(call).report
        artifact = ArtifactReference(artifact_id="real-step", location="artifact:real-step", media_type="model/step",
            content_sha256=sha256(content).hexdigest(), byte_count=len(content))
        asset = base.assets[0].validated_replace(artifact=artifact, format=format_name, frame_id="interpreter-local",
            normalization_basis="Generated real STEP in mm; synthetic source-to-geometry mapping for owner tests",
            subject=next(e for e in call.semantics.entities if e.kind == "document") if len(actual["parts"]) > 1 else base.assets[0].subject)
        return adapters.GeometryOutput(base.validated_replace(assets=(asset,)), {artifact.artifact_id: content})

    if direct:
        import cad_intake_validation as intake
        spec = native.specification(family="neutral")
        spec = spec.validated_replace(reader=spec.reader.validated_replace(formats=("step_part21",)))
        registry = adapters.AdapterRegistry(record_id="step-registry", revision="1", adapters=(spec,))
        state = native.runtime(spec)
        captured, originals = native.source_samples.request({"model": content}, path="real.step")
        captured = captured.validated_replace(readers=(intake.ReaderAssignment(source_id="model", capability=spec.reader),))
        inspect = lambda call: native.inspect(call).validated_replace(format="step_part21")
        driver = adapters.BoundAdapter(spec, inspect=inspect, read_semantics=semantics, read_geometry=geometry)
        inspectors = adapters.intake_inspectors(captured, registry, (state,), {spec.record_id: driver})
        preserved = intake.validate_cad_intake(captured, originals, inspectors=inspectors)
        ar = adapters.AdapterRequest(record_id="step-adapter-request", revision="1", intake=preserved.result, registry=registry, runtimes=(state,))
        source = adapters.adapt_cad(ar, originals, drivers={spec.record_id: driver})
        sr = structure.StructureRequest(record_id="structure", revision="1", adapter=source.result, world_frame_id="assembly")
    else:
        sr, source = tree.prepared(semantic_reader=semantics, geometry_reader=geometry)
    assert source.result.failure is None, source.result.failure
    structured = structure.build_assembly_structure(sr, source)
    cr = catalog.CatalogRequest(record_id="catalog", revision="1", structure=structured.result)
    definitions = sorted(structured.result.structure.definitions, key=lambda d: (d.source.entity_id != "design-id", d.source.entity_id))
    definition = definitions[0]
    report = catalog.InterpreterEvidence(record_id="real-interpretation", revision="1", source=definition.source.source,
        input_artifact=None if direct else source.result.geometry.assets[0].artifact, report_json=json.dumps(actual))
    mapping = native.source_samples.ref("geometry-map")
    frame_evidence = native.source_samples.ref("geometry-frame-map")
    links = tuple(catalog.DefinitionGeometryLink(definition_id=d.definition_id, report=report.as_reference(),
        interpreter_part_id=p["id"], local_frame_id="interpreter-local" if len(definitions) == 1 else f"interpreter-local-{i}", evidence=(mapping,))
        for i, (d, p) in enumerate(zip(definitions, actual["parts"])))
    cr = cr.validated_replace(interpreter_reports=(report,), geometry_links=links,
        current_context=inventory.context(cr, report.as_reference(), mapping, frame_evidence))
    package = catalog.build_part_catalog(cr, structured)
    local_frames = {l.definition_id: l.local_frame_id for l in links}
    placements = tuple(features.GeometryPlacement(occurrence_id=o.occurrence_id,
        occurrence_from_geometry=tree.matrix(o.world_transform.child_frame_id, local_frames[o.definition_id], translation=geometry_shift),
        evidence=(frame_evidence,)) for o in sorted(structured.result.structure.occurrences, key=lambda o: o.source.entity_id))
    request = features.FeatureRequest(record_id="features-request", revision="1", catalog=package.result,
        engine=features.engine_stamp(), placements=placements)
    return request, package, actual


@pytest.fixture
def sample(tmp_path):
    return prepared(tmp_path)


def relation(request, kind, *, axis=True):
    ids = tuple(p.occurrence_id for p in request.placements)
    native_ids = ()
    if kind == "coaxiality":
        report = json.loads(request.catalog.request.interpreter_reports[0].report_json)
        native_id = report["parts"][0]["geometry"]["hole_features"][0]["id"]
        native_ids = (native_id, native_id)
    query = features.RelationQuery(query_id="relation", kind=kind, occurrence_ids=ids if kind == "regular_translation_pattern" else ids[:2],
        feature_native_ids=native_ids)
    return request.validated_replace(relations=(query,))


def test_executes_three_existing_recognizers_from_verified_bytes(sample, monkeypatch):
    import cad_hole_recognition, cad_surface_features, cad_external_forms
    calls = []
    for module, method in ((cad_hole_recognition, "recognize_holes"), (cad_surface_features, "recognize_surface_features"), (cad_external_forms, "recognize_external_forms")):
        original = getattr(module, method)
        def wrapped(*args, original=original, method=method, **kwargs):
            calls.append(method)
            return original(*args, **kwargs)
        monkeypatch.setattr(module, method, wrapped)
    request, package, actual = sample
    result = features.build_part_features(request, package).result
    assert calls == ["recognize_holes", "recognize_surface_features", "recognize_external_forms"]
    definition = result.features.definitions[0]
    assert len([f for f in definition.features if f.family == "hole"]) == 1
    hole = next(f for f in definition.features if f.family == "hole")
    assert hole.definition_id == request.catalog.catalog.definitions[0].definition.definition_id
    assert hole.local_frame_id == "interpreter-local" and hole.face_ids and hole.edge_ids
    assert any(d.path == "depth_mm" and d.value == pytest.approx(10) for d in hole.dimensions)
    assert json.loads(hole.observations_json)["manufacturing_process"] is None
    assert definition.face_count == sum((definition.recognized_faces, definition.unresolved_faces, definition.description_only_faces, definition.boundary_labeled_faces, definition.unclassified_faces))
    assert not definition.complete_feature_recovery
    assert result.features.coverage.input_executions == 1


SHAPES = {
    "blind_hole": (lambda: cq.Workplane().box(20,20,10).faces(">Z").workplane().hole(4,6), "hole"),
    "counterbore": (lambda: cq.Workplane().box(20,20,10).faces(">Z").workplane().cboreHole(4,8,3), "hole"),
    "countersink": (lambda: cq.Workplane().box(20,20,10).faces(">Z").workplane().cskHole(4,8,90), "hole"),
    "pocket": (lambda: cq.Workplane().box(30,25,15).faces(">Z").workplane().rect(12,8).cutBlind(-5), "pocket"),
    "slot": (lambda: cq.Workplane().box(30,25,15).faces(">Z").workplane().slot2D(14,4).cutBlind(-5), "slot"),
    "channel": (lambda: cq.Workplane().rect(20,30).rect(14,24).extrude(100), "rectangular_channel"),
    "fillet": (lambda: cq.Workplane().box(20,20,10).edges("|Z").fillet(2), "fillet"),
    "chamfer": (lambda: cq.Workplane().box(20,20,10).edges("|Z").chamfer(2), "chamfer"),
    "cylinder": (lambda: cq.Workplane().circle(3).extrude(20), "external_cylinder"),
    "shoulder": (lambda: cq.Solid.makeCylinder(5,5).fuse(cq.Solid.makeCylinder(2,10,cq.Vector(0,0,5))), "shoulder"),
    "profile": (lambda: cq.Workplane().polyline([(0,0),(20,0),(20,3),(3,3),(3,30),(0,30)]).close().extrude(40), "L_profile"),
}


@pytest.mark.parametrize("name", SHAPES)
def test_real_step_supported_families(tmp_path, name):
    factory, kind = SHAPES[name]
    request, package, _ = prepared(tmp_path, factory())
    result = features.build_part_features(request, package).result
    matches = [f for f in result.features.definitions[0].features if f.kind == kind and f.status == "recognized"]
    assert matches and matches[0].dimensions


@pytest.mark.parametrize("factory", [
    lambda: cq.Workplane().box(30,25,15).faces(">Z").workplane().rect(12,8).rect(4,2).cutBlind(-5),
    lambda: cq.Solid.makeTorus(5,1),
    lambda: cq.Workplane().box(20,20,20).val().cut(cq.Solid.makeCylinder(3,20,cq.Vector(0,0,-10))).cut(cq.Solid.makeCylinder(3,20,cq.Vector(-10,0,0),cq.Vector(1,0,0))),
])
def test_unsupported_candidates_preserved(tmp_path, factory):
    request, package, _ = prepared(tmp_path, factory())
    definition = features.build_part_features(request, package).result.features.definitions[0]
    assert definition.status == "partial" and any(f.status == "unresolved" for f in definition.features)
    assert definition.unresolved_faces > 0 and not definition.complete_feature_recovery


def test_plain_box_retains_boundary_labels_not_full_feature_recovery(tmp_path):
    request, package, _ = prepared(tmp_path, cq.Workplane().box(20,20,10))
    data = features.build_part_features(request, package).result.features
    assert data.definitions[0].boundary_labeled_faces == 6
    assert data.coverage.feature_recovery == "not_established"


@pytest.mark.parametrize("kind", ["coaxiality", "regular_translation_pattern", "world_envelope_separation"])
def test_occurrence_relations_are_scoped_geometric_observations(sample, kind):
    request, package, _ = sample
    request = relation(request, kind)
    observed = features.build_part_features(request, package).result.features.relations[0]
    assert observed.status == "observed" and observed.occurrence_ids == request.relations[0].occurrence_ids
    assert len(observed.world_geometry_poses) == len(observed.occurrence_ids)
    assert observed.authority == "geometric_observation_only"
    if kind == "world_envelope_separation":
        assert observed.measurements[0].value == pytest.approx(20)
    if kind == "coaxiality":
        assert len(observed.feature_ids) == 2


def test_geometry_to_occurrence_frame_rotation_and_translation_not_doubled(tmp_path):
    request, package, _ = prepared(tmp_path, cq.Workplane().box(10,20,6), translations=((0.,0.,0.),(0.,40.,0.)), rotated=True, geometry_shift=(3.,7.,2.))
    request = relation(request, "world_envelope_separation")
    observed = features.build_part_features(request, package).result.features.relations[0]
    assert observed.measurements[0].value == pytest.approx(30)
    assert tuple(observed.world_geometry_poses[0].matrix[i] for i in (3,7,11)) == (-7.,3.,2.)


def test_overlapping_envelopes_do_not_claim_collision(tmp_path):
    request, package, _ = prepared(tmp_path, translations=((0.,0.,0.),(0.,0.,0.)))
    observed = features.build_part_features(relation(request, "world_envelope_separation"), package).result.features.relations[0]
    assert observed.measurements[0].value == 0
    assert "undetermined, not collision/contact" in observed.detail


@pytest.mark.parametrize("kind", ["coaxiality", "regular_translation_pattern"])
def test_negative_relations_are_explicit(tmp_path, kind):
    request, package, _ = prepared(tmp_path, translations=((0.,0.,0.), (4.,0.,30.), (9.,0.,60.)))
    assert features.build_part_features(relation(request, kind), package).result.features.relations[0].status == "not_observed"


@pytest.mark.parametrize("state", ["suppressed", "unresolved"])
def test_nonactive_participants_are_unassessed(tmp_path, state):
    request, package, _ = prepared(tmp_path, states=("active",state,"active"))
    assert features.build_part_features(relation(request, "coaxiality"), package).result.features.relations[0].status == "unassessed"


def test_missing_frame_mapping_is_not_an_implicit_identity(sample):
    request, package, _ = sample
    request = relation(request, "coaxiality").validated_replace(placements=())
    observed = features.build_part_features(request, package).result.features.relations[0]
    assert observed.status == "unassessed" and "frame binding" in observed.detail


def test_wrong_frame_and_stale_mapping_evidence_rejected(sample):
    request, _, _ = sample
    p = request.placements[0]
    with pytest.raises(ValueError, match="exact occurrence-local"):
        request.validated_replace(placements=(p.validated_replace(occurrence_from_geometry=p.occurrence_from_geometry.validated_replace(child_frame_id="wrong")),))
    with pytest.raises(ValueError, match="stale geometry frame"):
        request.validated_replace(placements=(p.validated_replace(evidence=(native.source_samples.ref("absent"),)),))


def test_budgets_keep_actual_unchecked_work(sample):
    request, package, _ = sample
    request = relation(request, "coaxiality").validated_replace(settings=features.FeatureSettings(max_input_executions=0, max_relation_evaluations=0))
    result = features.build_part_features(request, package).result
    assert result.executions[0].status == "budget_exhausted"
    assert result.features.definitions[0].status == "unavailable"
    assert result.features.coverage.input_executions == 0
    assert result.features.coverage.budget_exhausted_relations == 1


def test_real_runtime_failure_is_explicit(sample, monkeypatch):
    request, package, _ = sample
    def fail(*args):
        raise RuntimeError("test input reader failure")
    monkeypatch.setattr(interpreter, "interpret_cad", fail)
    result = features.build_part_features(request, package).result
    assert result.executions[0].status == "failed"
    assert "test input reader failure" in result.executions[0].issue
    assert result.features.coverage.unavailable_definitions == 1


def test_unavailable_kernel_does_not_fabricate_observations(sample, monkeypatch):
    request, package, _ = sample
    unavailable = request.engine.validated_replace(available=False, cadquery_version=None, ocp_version=None, issue="test missing kernel")
    monkeypatch.setattr(features, "engine_stamp", lambda: unavailable)
    result = features.build_part_features(request.validated_replace(engine=unavailable), package).result
    assert result.executions[0].status == "runtime_unavailable" and not result.features.definitions[0].features


def test_unsupported_input_format_remains_explicit(tmp_path):
    request, package, _ = prepared(tmp_path, format_name="synthetic-brep")
    assert features.build_part_features(request, package).result.executions[0].status == "unsupported_input"


def test_tampered_source_bytes_fail_before_execution(sample):
    request, package, _ = sample
    bad_source = replace(package.structure.source, artifacts={"real-step": b"changed"})
    bad_package = replace(package, structure=replace(package.structure, source=bad_source))
    with pytest.raises(ValueError):
        features.build_part_features(request, bad_package)


def test_snapshot_reloads_with_real_kernel_and_rejects_stale_settings(sample):
    request, package, _ = sample
    original = features.build_part_features(relation(request, "coaxiality"), package)
    reloaded = features.reload_part_features(original.result.model_dump_json(), original.result.request, package)
    assert reloaded.result == original.result
    changed = original.result.request.validated_replace(settings=features.FeatureSettings(max_relation_evaluations=0))
    with pytest.raises(ValueError, match="Stale"):
        features.reload_part_features(original.result.model_dump_json(), changed, package)


def test_self_consistent_forged_geometry_is_rejected_on_byte_kernel_handoff(sample):
    request, package, _ = sample
    result = features.build_part_features(request, package).result
    execution = result.executions[0]
    parts = json.loads(execution.parts_json)
    parts[0]["geometry"]["hole_features"][0]["depth_mm"] = 99.
    forged = execution.validated_replace(parts_json=json.dumps(parts))
    edited = result.validated_replace(executions=(forged,), features=features._derive(request, (forged,)))
    with pytest.raises(ValueError, match="actual current source/kernel"):
        features.reload_part_features(edited.model_dump_json(), request, package)


@pytest.mark.parametrize("edit", ["ownership", "coverage", "topology", "engine"])
def test_snapshot_tampering_and_stale_engine_rejected(sample, edit):
    request, package, _ = sample
    result = features.build_part_features(request, package).result
    data = result.model_dump(mode="json")
    if edit == "ownership":
        data["features"]["definitions"][0]["features"][0]["definition_id"] = "wrong"
    elif edit == "coverage":
        data["features"]["coverage"]["reported_definitions"] = 99
    elif edit == "topology":
        parts = json.loads(data["executions"][0]["parts_json"])
        parts[0]["geometry"]["hole_features"][0]["face_ids"] = ["absent-face"]
        data["executions"][0]["parts_json"] = json.dumps(parts)
    else:
        data["request"]["engine"]["cadquery_version"] = "old-engine"
    with pytest.raises(ValueError):
        features.reload_part_features(json.dumps(data), request, package)


def test_missing_geometry_mapping_is_a_reported_gap():
    cr, parent, _ = inventory.prepared()
    package = catalog.build_part_catalog(cr, parent)
    request = features.FeatureRequest(record_id="missing", revision="1", catalog=package.result, engine=features.engine_stamp())
    result = features.build_part_features(request, package).result
    assert result.features.coverage.unavailable_definitions == 1 and not result.executions


def test_fixed_recognizer_tolerance_cannot_be_misrepresented():
    with pytest.raises(ValueError):
        features.FeatureSettings(recognizer_linear_tolerance_mm=0.1)


def test_direct_step_original_uses_actual_intake_format_vocabulary(tmp_path):
    request, package, _ = prepared(tmp_path, direct=True)
    assert package.structure.source.result.request.intake.files[0].detection.format == "step_part21"
    result = features.build_part_features(request, package).result
    assert result.executions[0].status == "executed"
    assert any(f.family == "hole" for f in result.features.definitions[0].features)


def test_existing_safety_owner_accepts_geometry_evidence_without_hazard_inference(sample):
    import osha_safety_bridge as safety
    import test_wi_safety_applicability as safety_samples
    import test_wi_complete_contracts as shared
    request, parent, _ = sample
    package = features.build_part_features(request, parent)
    evidence = features.safety_geometry_input(package, request)
    assert evidence.record == package.result.as_reference()
    assert {e.target_id for e in evidence.entities} == {o.occurrence.occurrence_id for o in parent.result.catalog.occurrences}
    base = shared.catalogue()
    context = base.context.validated_replace(sources=(*base.context.sources, *evidence.sources))
    actions = base.validated_replace(context=context, model=base.model.validated_replace(context=context))
    safety_request = safety_samples.request(actions)
    safety_request = safety_request.validated_replace(inputs=(*safety_request.inputs, evidence), facts=())
    result = safety.evaluate_safety(safety_request)
    assert result.findings[0].applicability == "insufficient_information"
    assert result.live_execution_authorization == "not_granted"
    with pytest.raises(ValueError, match="Stale"):
        features.safety_geometry_input(package, request.validated_replace(revision="other"))


@pytest.mark.parametrize("kind,ids,selectors", [("coaxiality", ("a","b"), ()), ("regular_translation_pattern", ("a","b"), ()), ("world_envelope_separation", ("a","a"), ())])
def test_relation_contract_rejects_bad_scope(kind, ids, selectors):
    with pytest.raises(ValueError):
        features.RelationQuery(query_id="bad", kind=kind, occurrence_ids=ids, feature_native_ids=selectors)


def test_schemas_and_example_preserve_unavailable_geometry():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root / "docs/PART_AND_ASSEMBLY_FEATURES_INDEX.json").read_text(encoding="utf-8"))
    for item in index["schemas"]:
        assert json.loads((root / item["path"]).read_text(encoding="utf-8")) == getattr(features, item["class_name"]).model_json_schema()
    example = index["examples"][0]
    request = features.FeatureRequest.model_validate_json((root / example["path"]).read_text(encoding="utf-8"))
    request = request.validated_replace(engine=features.engine_stamp())
    cr = request.catalog.request
    ar = cr.structure.request.adapter
    source = adapters.reload_adapted_package(ar.model_dump_json(), ar.request, {"model": (root / example["original"]).read_bytes()}, {})
    structured = structure.reload_assembly_structure(cr.structure.model_dump_json(), cr.structure.request, source)
    parent = catalog.build_part_catalog(cr, structured)
    result = features.build_part_features(request, parent).result
    assert result.features.coverage.feature_recovery == "not_established" and not result.features.definitions
