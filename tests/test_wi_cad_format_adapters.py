"""Synthetic provider acceptance for the registry; no native vendor support claim."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

import cad_format_adapters as adapters
import cad_intake_validation as intake
import test_wi_cad_intake_validation as source_samples
from work_instruction.assembly_contracts import ArtifactReference, RigidPose


SUPPORTED = {"geometry", "source_ids", "assembly_tree", "transforms", "metadata", "declared_mates"}
GEOMETRY = b"synthetic normalized geometry contract fixture; not real CAD"


def specification(*, family="native", basis="original"):
    reader = intake.ReaderCapability(reader=source_samples.ref("synthetic-reader"), formats=("synthetic_native",),
        versions=("test-version-1",), checks=("units", "dependencies"), geometry_basis=basis,
        verification_basis="Synthetic fixture only; no vendor verification claimed")
    return adapters.AdapterSpecification(record_id="synthetic-adapter", revision="1", family=family,
        reader=reader, runtime_version="test-runtime-1", verification=source_samples.ref("synthetic-verification"),
        license_required=True, fields=tuple(adapters.FieldCapability(field=f, supported=f in SUPPORTED,
            scope="Synthetic source scope") for f in adapters.FIELDS))


def runtime(spec):
    return adapters.RuntimeState(record_id="synthetic-runtime", revision="1", adapter=spec.as_reference(),
        runtime_version=spec.runtime_version, available=True, license_status="valid", macros_disabled=True,
        evidence=source_samples.ref("synthetic-runtime-check"), detail="Synthetic runtime, not installed vendor software")


def inspect(call):
    return intake.InspectionReport(record_id="synthetic-intake-report", revision="1", scope=call.scope,
        format="synthetic_native", version="test-version-1", dependency_inventory="complete_for_file",
        units=(intake.UnitEvidence(unit="mm", scope="file", basis="file", detail="Synthetic source declaration"),),
        limitations=("Synthetic content recognition, no real native reader",))


def request(*, family="native", basis="original", missing_dependency=False):
    spec = specification(family=family, basis=basis)
    registry = adapters.AdapterRegistry(record_id="registry", revision="1", adapters=(spec,))
    state = runtime(spec)
    captured, originals = source_samples.request({"model": b"SYNTHETIC NATIVE INPUT"})
    captured = captured.validated_replace(readers=(intake.ReaderAssignment(source_id="model", capability=spec.reader),))
    if missing_dependency:
        captured = captured.validated_replace(required_references=(intake.RequiredReference(
            owner_source_id="model", reference="missing-child", target_source_id="missing"),))
    driver = adapters.BoundAdapter(spec, inspect=inspect)
    inspectors = adapters.intake_inspectors(captured, registry, (state,), {spec.record_id: driver})
    preserved = intake.validate_cad_intake(captured, originals, inspectors=inspectors)
    req = adapters.AdapterRequest(record_id="adapter-request", revision="1", intake=preserved.result,
        registry=registry, runtimes=(state,), allow_neutral_conversion=basis == "translated")
    return req, originals


def entity(call, name, kind):
    req = call.request.intake.request
    spec = call.request.registry.adapters[0]
    return adapters.SourceEntity(source=req.context.sources[0], document_id="native-document-id",
        configuration=req.selected_configuration, entity_id=name, kind=kind,
        identity_basis="source_native_id" if spec.family == "native" else "source_neutral_id",
        display_name="Same display name")


def pose(parent, child):
    return RigidPose(parent_frame_id=parent, child_frame_id=child,
        matrix=(1., 0., 0., 2., 0., 1., 0., 3., 0., 0., 1., 4., 0., 0., 0., 1.))


def semantics(call):
    definition = entity(call, "design-id", "definition")
    first = entity(call, "occurrence-id-1", "occurrence")
    second = entity(call, "occurrence-id-2", "occurrence")
    mate = entity(call, "mate-id", "mate")
    return adapters.SemanticReport(record_id="native-semantics", revision="1", scope=call.scope,
        entities=(definition, first, second, mate),
        instances=(adapters.NativeInstance(occurrence=first, definition=definition, parent=None,
            instance_path=("source-instance-1",), configuration_state="active", local_transform=pose("assembly", "frame-1")),
            adapters.NativeInstance(occurrence=second, definition=definition, parent=first,
            instance_path=("source-instance-1", "source-instance-2"), configuration_state="suppressed", local_transform=pose("frame-1", "frame-2"))),
        properties=(adapters.SourceProperty(subject=definition, field="metadata", property_id="source-property",
            name="Source label", value="Original declared value"),),
        mates=(adapters.DeclaredMate(subject=mate, participants=(first, second), mate_type="declared-coincident",
            source_statement="Synthetic declaration, not inferred from contact"),),
        fields=tuple(adapters.FieldOutcome(field=f, status="recognized" if f in SUPPORTED else "unsupported",
            scope="Synthetic source inventory", detail="Explicit synthetic evidence") for f in adapters.SEMANTIC_FIELDS),
        limitations=("Synthetic native data only; no release or feasibility approval",))


def geometry(call):
    spec = call.source.request.registry.adapters[0]
    artifact = ArtifactReference(artifact_id="normalized-geometry", location="artifact:normalized-geometry",
        media_type="application/octet-stream", content_sha256=sha256(GEOMETRY).hexdigest(), byte_count=len(GEOMETRY))
    effects = tuple(adapters.TranslationEffect(field=f.field,
        status="lost" if f.field in {"metadata", "declared_mates"} else "preserved" if f.status == "recognized" else "not_assessed",
        detail="Synthetic translation field effect") for f in call.semantics.fields) if spec.reader.geometry_basis == "translated" else ()
    report = adapters.GeometryReport(record_id="geometry-report", revision="1", scope=call.source.scope,
        semantics=call.semantics.as_reference(), basis=spec.reader.geometry_basis,
        assets=(adapters.GeometryAsset(subject=call.semantics.entities[0], artifact=artifact, format="synthetic-brep",
            representation="brep", frame_id="definition-frame", normalization_basis="Synthetic mm coordinate fixture"),),
        field=adapters.FieldOutcome(field="geometry", status="recognized", scope="Synthetic definition", detail="Synthetic geometry artifact"),
        translation_effects=effects, limitations=("Fixture bytes are not a real CAD import",))
    return adapters.GeometryOutput(report, {artifact.artifact_id: GEOMETRY})


def run(req, originals, *, semantic_reader=semantics, geometry_reader=geometry):
    spec = req.registry.adapters[0]
    return adapters.adapt_cad(req, originals, drivers={spec.record_id: adapters.BoundAdapter(
        spec, inspect=inspect, read_semantics=semantic_reader, read_geometry=geometry_reader)})


def test_registry_intake_adapter_roundtrip_preserves_native_identity_and_originals():
    req, originals = request()
    package = run(req, originals)
    result = package.result
    assert result.selection.status == "selected" and result.outcome == "reported"
    assert result.assembly_coverage == "not_established"
    first, second = result.semantics.instances
    assert first.definition == second.definition
    assert first.occurrence.entity_id != second.occurrence.entity_id
    assert first.occurrence.display_name == second.occurrence.display_name
    assert second.configuration_state == "suppressed"
    assert second.local_transform.parent_frame_id == first.local_transform.child_frame_id
    assert result.semantics.properties[0].value == "Original declared value"
    assert package.originals == originals and package.artifacts["normalized-geometry"] == GEOMETRY
    restored = adapters.reload_adapted_package(result.model_dump_json(), req, originals, package.artifacts)
    assert restored.result == result
    with pytest.raises(TypeError):
        package.originals["model"] = b"changed"
    with pytest.raises(TypeError):
        package.artifacts["normalized-geometry"] = b"changed"


@pytest.mark.parametrize("family", ["native", "neutral", "mesh", "drawing", "analysis"])
def test_each_source_family_uses_its_explicit_capabilities(family):
    req, originals = request(family=family)
    result = run(req, originals).result
    assert result.selection.status == "selected"
    assert next(f for f in result.fields if f.field == "semantic_pmi").status == "unsupported"
    assert all(e.identity_basis == ("source_native_id" if family == "native" else "source_neutral_id") for e in result.semantics.entities)


def test_native_semantics_precede_translation_and_survive_export_losses():
    req, originals = request(basis="translated")
    order = []
    def read(call):
        order.append("native semantics")
        return semantics(call)
    def convert(call):
        assert order == ["native semantics"]
        assert call.semantics.properties[0].value == "Original declared value"
        order.append("neutral conversion")
        return geometry(call)
    result = run(req, originals, semantic_reader=read, geometry_reader=convert).result
    assert order == ["native semantics", "neutral conversion"]
    assert result.semantics.mates and result.semantics.properties
    assert next(f for f in result.fields if f.field == "metadata").status == "recognized"
    assert next(e for e in result.geometry.translation_effects if e.field == "metadata").status == "lost"
    assert result.outcome == "partial"
    assert any(d.code == "adapter_translation_effect" for d in result.diagnostics)


@pytest.mark.parametrize("change", ["unavailable", "runtime_version", "license_unavailable", "license_unverified", "license_not_required", "macros_enabled", "missing_runtime"])
def test_unverified_runtime_license_or_macro_policy_prevents_execution(change):
    req, originals = request()
    state = req.runtimes[0]
    updates = {"unavailable": {"available": False}, "runtime_version": {"runtime_version": "other-version"},
        "license_unavailable": {"license_status": "unavailable"}, "license_unverified": {"license_status": "unverified"},
        "license_not_required": {"license_status": "not_required"}, "macros_enabled": {"macros_disabled": False}}
    req = req.validated_replace(runtimes=() if change == "missing_runtime" else (state.validated_replace(**updates[change]),))
    calls = []
    package = run(req, originals, semantic_reader=lambda call: calls.append(call))
    assert not calls and package.result.selection.status == "unavailable"
    assert package.result.semantics is None and not package.artifacts


def test_conversion_disabled_prevents_any_reader_execution():
    req, originals = request(basis="translated")
    req = req.validated_replace(allow_neutral_conversion=False)
    calls = []
    result = run(req, originals, semantic_reader=lambda call: calls.append(call)).result
    assert not calls and result.selection.status == "needs_information"


def test_unknown_content_and_version_never_select_by_extension():
    captured, data = source_samples.request({"model": b"unknown actual content"}, path="assembly.prt")
    source = intake.validate_cad_intake(captured, data)
    spec = specification()
    req = adapters.AdapterRequest(record_id="req", revision="1", intake=source.result,
        registry=adapters.AdapterRegistry(record_id="registry", revision="1", adapters=(spec,)), runtimes=(runtime(spec),))
    assert adapters.adapt_cad(req, data).result.selection.status == "needs_information"


def test_signature_only_step_requires_verified_version_before_dispatch():
    captured, data = source_samples.request({"model": source_samples.STEP})
    source = intake.validate_cad_intake(captured, data)
    req = adapters.AdapterRequest(record_id="req", revision="1", intake=source.result,
        registry=adapters.AdapterRegistry(record_id="registry", revision="1"))
    assert adapters.adapt_cad(req, data).result.selection.status == "needs_information"


@pytest.mark.parametrize("changed", ["format", "version"])
def test_reader_selection_requires_exact_verified_format_version(changed):
    req, originals = request()
    spec = req.registry.adapters[0]
    cap = spec.reader.validated_replace(**({"formats": ("different-format",)} if changed == "format" else {"versions": ("different-version",)}))
    spec = spec.validated_replace(reader=cap)
    req = req.validated_replace(registry=req.registry.validated_replace(adapters=(spec,)), runtimes=(runtime(spec),))
    assert adapters.adapt_cad(req, originals).result.selection.status == "unsupported"


def test_registry_ambiguity_requires_explicit_preference():
    req, originals = request()
    first = req.registry.adapters[0]
    second = first.validated_replace(record_id="second-adapter", reader=first.reader.validated_replace(reader=source_samples.ref("second-reader")))
    req = req.validated_replace(registry=req.registry.validated_replace(adapters=(first, second)), runtimes=(runtime(first), runtime(second)))
    assert adapters.adapt_cad(req, originals).result.selection.status == "ambiguous"
    assert run(req.validated_replace(preferred_adapter=first.as_reference()), originals).result.selection.status == "selected"


@pytest.mark.parametrize("kind", ["adapter", "reader"])
def test_duplicate_registry_bindings_rejected(kind):
    first = specification()
    second = first if kind == "adapter" else first.validated_replace(record_id="different-adapter")
    with pytest.raises(ValueError):
        adapters.AdapterRegistry(record_id="registry", revision="1", adapters=(first, second))


def test_missing_driver_is_explicit_and_has_no_geometry():
    req, originals = request()
    result = adapters.adapt_cad(req, originals).result
    assert result.failure.phase == "binding" and result.geometry is None
    assert result.outcome == "failed"


@pytest.mark.parametrize("phase", ["semantics", "geometry"])
def test_reader_failure_stops_later_work_and_preserves_prior_evidence(phase):
    req, originals = request(basis="translated")
    calls = []
    def broken(call):
        calls.append(phase)
        raise RuntimeError("Synthetic failure")
    def should_not_convert(call):
        calls.append("unexpected conversion")
        return geometry(call)
    package = run(req, originals, semantic_reader=broken if phase == "semantics" else semantics,
        geometry_reader=should_not_convert if phase == "semantics" else broken)
    assert calls == [phase] and package.result.failure.phase == phase
    assert (package.result.semantics is not None) == (phase == "geometry")
    assert package.result.geometry is None and package.originals == originals
    assert adapters.reload_adapted_package(package.result.model_dump_json(), req, originals, {}).result == package.result


def test_missing_dependency_survives_successful_reader_output():
    req, originals = request(missing_dependency=True)
    result = run(req, originals).result
    assert result.outcome == "partial" and result.assembly_coverage == "incomplete"
    assert any(d.code == "cad_dependency_gap" for d in result.diagnostics)


@pytest.mark.parametrize("change", ["scope", "source", "configuration", "identity_basis", "unsupported_data", "recognized_empty", "missing_outcome"])
def test_bad_semantic_scope_or_unsupported_claim_cannot_reach_geometry(change):
    req, originals = request()
    calls = []
    def invalid(call):
        report = semantics(call)
        if change == "scope":
            return report.validated_replace(scope=report.scope.validated_replace(request=source_samples.ref("stale")))
        if change in {"source", "configuration", "identity_basis"}:
            unused = entity(call, "additional", "geometry")
            updates = {"source": {"source": unused.source.validated_replace(revision="stale")},
                "configuration": {"configuration": "wrong configuration"}, "identity_basis": {"identity_basis": "source_neutral_id"}}
            return report.validated_replace(entities=(*report.entities, unused.validated_replace(**updates[change])))
        if change == "unsupported_data":
            prop = report.properties[0].validated_replace(property_id="unsupported-property", field="semantic_pmi")
            return report.validated_replace(properties=(*report.properties, prop))
        if change == "recognized_empty":
            return report.validated_replace(properties=())
        return report.validated_replace(fields=report.fields[:-1])
    with pytest.raises(ValueError):
        run(req, originals, semantic_reader=invalid, geometry_reader=lambda call: calls.append(call))
    assert not calls


@pytest.mark.parametrize("change", ["scope", "semantics", "basis", "entity", "byte_hash", "byte_inventory", "byte_mutability", "unit"])
def test_bad_geometry_handoff_is_rejected(change):
    req, originals = request()
    def invalid(call):
        output = geometry(call)
        report, contents = output.report, dict(output.contents)
        if change == "scope":
            report = report.validated_replace(scope=report.scope.validated_replace(request=source_samples.ref("stale")))
        elif change == "semantics":
            report = report.validated_replace(semantics=source_samples.ref("different-semantics"))
        elif change == "basis":
            report = report.model_copy(update={"basis": "translated"})
        elif change == "entity":
            asset = report.assets[0]
            report = report.validated_replace(assets=(asset.validated_replace(subject=asset.subject.validated_replace(entity_id="invented")),))
        elif change == "byte_hash":
            contents["normalized-geometry"] = b"changed"
        elif change == "byte_inventory":
            contents["extra"] = b"unreported"
        elif change == "byte_mutability":
            contents["normalized-geometry"] = bytearray(GEOMETRY)
        else:
            report = report.model_copy(update={"assets": (report.assets[0].model_copy(update={"length_unit": "inch"}),)})
        return adapters.GeometryOutput(report, contents)
    with pytest.raises((ValueError, TypeError)):
        run(req, originals, geometry_reader=invalid)


@pytest.mark.parametrize("change", ["missing_effect", "claim_unknown_preserved"])
def test_translation_must_preserve_explicit_loss_and_unknown_status(change):
    req, originals = request(basis="translated")
    def invalid(call):
        output = geometry(call)
        effects = output.report.translation_effects
        if change == "missing_effect":
            effects = effects[:-1]
        else:
            effects = tuple(e.validated_replace(status="preserved") if e.field == "feature_history" else e for e in effects)
        return adapters.GeometryOutput(output.report.model_copy(update={"translation_effects": effects}), output.contents)
    with pytest.raises(ValueError):
        run(req, originals, geometry_reader=invalid)


@pytest.mark.parametrize("change", ["max_entities", "max_output_bytes"])
def test_output_budgets_reject_overclaiming(change):
    req, originals = request()
    req = req.validated_replace(**{change: 1})
    with pytest.raises(ValueError, match="budget"):
        run(req, originals)


@pytest.mark.parametrize("change", ["runtime", "conversion_policy", "registry"])
def test_current_handoff_rejects_changed_runtime_settings_or_registry(change):
    req, originals = request()
    package = run(req, originals)
    if change == "runtime":
        current = req.validated_replace(runtimes=(req.runtimes[0].validated_replace(license_status="unavailable"),))
    elif change == "conversion_policy":
        current = req.validated_replace(allow_neutral_conversion=True)
    else:
        current = req.validated_replace(registry=req.registry.validated_replace(revision="2"))
    with pytest.raises(ValueError, match="Stale"):
        package.assert_current(current)


@pytest.mark.parametrize("change", ["fields", "diagnostics", "coverage", "outcome", "artifact_bytes", "source_bytes"])
def test_snapshot_tampering_cannot_pass_handoff(change):
    req, originals = request(missing_dependency=True)
    package = run(req, originals)
    payload = package.result.model_dump(mode="json")
    artifacts = dict(package.artifacts)
    if change == "fields":
        payload["fields"][-1]["status"] = "recognized"
    elif change == "diagnostics":
        payload["diagnostics"] = []
    elif change == "coverage":
        payload["assembly_coverage"] = "not_established"
    elif change == "outcome":
        payload["outcome"] = "reported"
    elif change == "artifact_bytes":
        artifacts["normalized-geometry"] = b"changed"
    else:
        originals = {"model": b"changed"}
    with pytest.raises(ValueError):
        adapters.reload_adapted_package(json.dumps(payload), req, originals, artifacts)


def test_intake_bridge_does_not_invoke_macros_enabled_runtime():
    req, originals = request()
    spec = req.registry.adapters[0]
    state = req.runtimes[0].validated_replace(macros_disabled=False)
    calls = []
    driver = adapters.BoundAdapter(spec, inspect=lambda call: calls.append(call))
    callbacks = adapters.intake_inspectors(req.intake.request, req.registry, (state,), {spec.record_id: driver})
    result = intake.validate_cad_intake(req.intake.request, originals, inspectors=callbacks).result
    assert not calls and result.files[0].inspection is None
    assert "Assigned reader is unavailable" in result.files[0].issues


@pytest.mark.parametrize("change", ["source", "reader", "capability", "request"])
def test_intake_bridge_rejects_misrouted_invocation_before_provider_call(change):
    req, originals = request()
    spec = req.registry.adapters[0]
    calls = []
    driver = adapters.BoundAdapter(spec, inspect=lambda call: calls.append(call))
    callbacks = adapters.intake_inspectors(req.intake.request, req.registry, req.runtimes, {spec.record_id: driver})
    scope = req.intake.files[0].inspection.scope
    capability, captured = spec.reader, req.intake.request
    if change == "source":
        scope = scope.validated_replace(source=scope.source.validated_replace(revision="stale"))
    elif change == "reader":
        scope = scope.validated_replace(reader=source_samples.ref("wrong-reader"))
    elif change == "capability":
        capability = capability.validated_replace(versions=("wrong-version",))
    else:
        captured = captured.validated_replace(selected_configuration="wrong-configuration")
    call = intake.InspectionInput(captured, scope, capability, originals)
    with pytest.raises(ValueError):
        callbacks[spec.reader.reader.record_id](call)
    assert not calls


def test_stale_driver_specification_is_rejected():
    req, originals = request()
    spec = req.registry.adapters[0]
    with pytest.raises(ValueError, match="Driver binding"):
        adapters.adapt_cad(req, originals, drivers={spec.record_id: adapters.BoundAdapter(spec.validated_replace(revision="stale"))})


def test_supported_but_unassessed_mates_remain_unknown():
    req, originals = request()
    def incomplete(call):
        report = semantics(call)
        fields = tuple(f.validated_replace(status="not_assessed", detail="Mate access unavailable for this source")
            if f.field == "declared_mates" else f for f in report.fields)
        return report.validated_replace(mates=(), fields=fields)
    result = run(req, originals, semantic_reader=incomplete).result
    assert not result.semantics.mates
    assert next(f for f in result.fields if f.field == "declared_mates").status == "not_assessed"
    assert result.outcome == "partial"


def test_reported_absence_requires_supported_field_and_empty_data():
    req, originals = request()
    def absent(call):
        report = semantics(call)
        fields = tuple(f.validated_replace(status="not_present", detail="Source field inspected; no mates found")
            if f.field == "declared_mates" else f for f in report.fields)
        return report.validated_replace(mates=(), fields=fields,
            entities=tuple(e for e in report.entities if e.kind != "mate"))
    result = run(req, originals, semantic_reader=absent).result
    assert next(f for f in result.fields if f.field == "declared_mates").status == "not_present"
    assert result.outcome == "reported" and not result.semantics.mates


@pytest.mark.parametrize("change", ["cycle", "parent_frame", "duplicate_occurrence"])
def test_inconsistent_source_assembly_graph_is_rejected(change):
    req, originals = request()
    def inconsistent(call):
        report = semantics(call)
        first, second = report.instances
        if change == "cycle":
            first = first.model_copy(update={"parent": second.occurrence})
        elif change == "parent_frame":
            second = second.model_copy(update={"local_transform": pose("wrong-parent", "frame-2")})
        else:
            second = first
        return report.model_copy(update={"instances": (first, second)})
    with pytest.raises(ValueError):
        run(req, originals, semantic_reader=inconsistent)


def test_optional_license_policy_requires_explicit_current_state():
    req, originals = request()
    spec = req.registry.adapters[0].validated_replace(license_required=False)
    req = req.validated_replace(registry=req.registry.validated_replace(adapters=(spec,)),
        runtimes=(runtime(spec).validated_replace(license_status="not_required"),))
    assert run(req, originals).result.outcome == "reported"


def test_schema_index_and_example():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root / "docs/NATIVE_CAD_FORMAT_ADAPTERS_INDEX.json").read_text(encoding="utf-8"))
    for item in index["schemas"]:
        assert json.loads((root / item["path"]).read_text(encoding="utf-8")) == getattr(adapters, item["class_name"]).model_json_schema()
    example = index["examples"][0]
    req = adapters.AdapterRequest.model_validate_json((root / example["path"]).read_text(encoding="utf-8"))
    data = (root / example["original"]).read_bytes()
    package = adapters.adapt_cad(req, {"model": data})
    assert package.result.outcome == "unavailable" and package.originals["model"] == data
