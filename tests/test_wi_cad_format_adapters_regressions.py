"""Focused regressions for source absence and capability-driven geometry phases."""
import pytest

import cad_format_adapters as adapters
import test_wi_cad_format_adapters as samples


def without_extraction(call, field, status):
    report = samples.semantics(call)
    outcomes = {field: status}
    changes = {"mates": ()} if field == "declared_mates" else {"instances": ()}
    if field == "assembly_tree":
        outcomes["transforms"] = "not_assessed"
    fields = tuple(f.validated_replace(status=outcomes[f.field],
        scope="All retained source entities in the selected configuration", detail="Test field extraction state")
        if f.field in outcomes else f for f in report.fields)
    return report.validated_replace(fields=fields, **changes)


def semantics_only_request(*, family="drawing", basis="original", missing_dependency=False):
    request, originals = samples.request(family=family, basis=basis, missing_dependency=missing_dependency)
    spec = request.registry.adapters[0]
    spec = spec.validated_replace(fields=tuple(f.validated_replace(supported=False)
        if f.field == "geometry" else f for f in spec.fields))
    request = request.validated_replace(registry=request.registry.validated_replace(adapters=(spec,)),
        runtimes=(samples.runtime(spec),))
    return request, originals


@pytest.mark.parametrize("field", ["declared_mates", "assembly_tree"])
def test_known_source_identities_cannot_be_claimed_absent(field):
    request, originals = samples.request()
    geometry_calls = []
    def invalid(call):
        return without_extraction(call, field, "not_present")
    def geometry(call):
        geometry_calls.append(call)
        return samples.geometry(call)
    with pytest.raises(ValueError, match="not_present.*source"):
        samples.run(request, originals, semantic_reader=invalid,
                    geometry_reader=geometry)
    assert not geometry_calls


@pytest.mark.parametrize("field", ["declared_mates", "assembly_tree"])
@pytest.mark.parametrize("status", ["partial", "not_assessed"])
def test_unextracted_known_entities_remain_explicitly_unresolved(field, status):
    request, originals = samples.request()
    result = samples.run(request, originals,
        semantic_reader=lambda call: without_extraction(call, field, status)).result
    expected_kind = "mate" if field == "declared_mates" else "occurrence"
    assert any(e.kind == expected_kind for e in result.semantics.entities)
    assert next(f.status for f in result.fields if f.field == field) == status
    assert any(d.code == "adapter_field_gap" and d.message.startswith(field + ":") for d in result.diagnostics)
    assert result.outcome == "partial"


@pytest.mark.parametrize("field", ["declared_mates", "assembly_tree"])
def test_true_absence_remains_available_when_no_contradicting_source_entities_exist(field):
    request, originals = samples.request()
    def absent(call):
        report = samples.semantics(call)
        if field == "declared_mates":
            changes = {"mates": (), "entities": tuple(e for e in report.entities if e.kind != "mate")}
            absent_fields = {"declared_mates"}
        else:
            changes = {"instances": (), "mates": (),
                       "entities": tuple(e for e in report.entities if e.kind not in {"mate", "occurrence"})}
            absent_fields = {"assembly_tree", "transforms", "declared_mates"}
        changes["fields"] = tuple(f.validated_replace(status="not_present", detail="Source inspected; no corresponding entities exist")
            if f.field in absent_fields else f for f in report.fields)
        return report.validated_replace(**changes)
    result = samples.run(request, originals, semantic_reader=absent).result
    assert next(f.status for f in result.fields if f.field == field) == "not_present"
    assert result.outcome == "reported"


@pytest.mark.parametrize("family", ["native", "neutral", "mesh", "drawing", "analysis"])
def test_semantics_only_capability_executes_without_geometry_callback(family):
    request, originals = semantics_only_request(family=family)
    calls = []
    def read(call):
        calls.append("semantics")
        return samples.semantics(call)
    package = samples.run(request, originals, semantic_reader=read, geometry_reader=None)
    result = package.result
    assert calls == ["semantics"]
    assert result.outcome == "reported" and result.failure is None
    assert result.semantics.properties[0].value == "Original declared value"
    assert result.semantics.instances and result.semantics.mates
    assert result.geometry is None and not package.artifacts
    assert next(f.status for f in result.fields if f.field == "geometry") == "unsupported"
    assert package.originals == originals
    assert result.assembly_coverage == "not_established"
    restored = adapters.reload_adapted_package(result.model_dump_json(), request, originals, {})
    assert restored.result == result
    restored.assert_current(request)


def test_unsupported_geometry_callback_is_never_invoked_even_when_supplied():
    request, originals = semantics_only_request()
    calls = []
    def unsupported(call):
        calls.append(call)
        return samples.geometry(call)
    package = samples.run(request, originals, geometry_reader=unsupported)
    assert not calls and package.result.geometry is None
    assert package.result.semantics is not None and package.result.failure is None


@pytest.mark.parametrize("allow_conversion", [False, True])
def test_unsupported_geometry_never_converts_or_requires_conversion_permission(allow_conversion):
    request, originals = semantics_only_request(basis="translated")
    request = request.validated_replace(allow_neutral_conversion=allow_conversion)
    package = samples.run(request, originals, geometry_reader=None)
    assert package.result.selection.status == "selected"
    assert package.result.semantics is not None and package.result.geometry is None
    assert package.result.failure is None and not package.artifacts
    assert not any(d.code == "adapter_translation_effect" for d in package.result.diagnostics)


@pytest.mark.parametrize("basis", ["original", "translated"])
def test_missing_supported_geometry_callback_retains_successful_semantics(basis):
    request, originals = samples.request(basis=basis)
    package = samples.run(request, originals, geometry_reader=None)
    result = package.result
    assert result.semantics is not None
    assert result.semantics.properties[0].value == "Original declared value"
    assert result.failure.phase == "geometry" and result.outcome == "failed"
    assert result.geometry is None and not package.artifacts
    assert next(f.status for f in result.fields if f.field == "geometry") == "not_assessed"
    assert package.originals == originals
    assert adapters.reload_adapted_package(result.model_dump_json(), request, originals, {}).result == result


@pytest.mark.parametrize("supports_geometry", [False, True])
def test_missing_semantics_reader_still_prevents_geometry_execution(supports_geometry):
    request, originals = samples.request() if supports_geometry else semantics_only_request()
    calls = []
    package = samples.run(request, originals, semantic_reader=None, geometry_reader=lambda call: calls.append(call))
    assert not calls and package.result.failure.phase == "binding"
    assert package.result.semantics is None and package.result.geometry is None


@pytest.mark.parametrize("change", [{"available": False}, {"license_status": "unverified"}, {"macros_disabled": False}])
def test_semantics_only_adapter_still_requires_verified_runtime_gates(change):
    request, originals = semantics_only_request()
    request = request.validated_replace(runtimes=(request.runtimes[0].validated_replace(**change),))
    calls = []
    package = samples.run(request, originals, semantic_reader=lambda call: calls.append(call), geometry_reader=None)
    assert not calls and package.result.selection.status == "unavailable"
    assert package.result.semantics is None


def test_semantics_only_handoff_retains_missing_reference_gap():
    request, originals = semantics_only_request(missing_dependency=True)
    package = samples.run(request, originals, geometry_reader=None)
    assert package.result.semantics is not None
    assert package.result.assembly_coverage == "incomplete" and package.result.outcome == "partial"
    assert any(d.code == "cad_dependency_gap" for d in package.result.diagnostics)


@pytest.mark.parametrize("field", ["declared_mates", "assembly_tree"])
def test_snapshot_validation_also_rejects_absence_contradicting_retained_entities(field):
    request, originals = samples.request()
    package = samples.run(request, originals,
        semantic_reader=lambda call: without_extraction(call, field, "not_assessed"))
    payload = package.result.model_dump(mode="json")
    for outcome in payload["semantics"]["fields"]:
        if outcome["field"] == field:
            outcome["status"] = "not_present"
    # The original report's known IDs must reject the claim before any geometry
    # reference or aggregate-summary check can obscure this contradiction.
    with pytest.raises(ValueError, match="not_present.*source"):
        adapters.AdapterResult.model_validate(payload)


def test_supported_geometry_still_requires_its_report_or_explicit_failure():
    request, originals = samples.request()
    result = samples.run(request, originals).result
    with pytest.raises(ValueError, match="supported phase reports"):
        result.validated_replace(geometry=None)


@pytest.mark.parametrize("claim", ["report", "failure"])
def test_unsupported_geometry_cannot_invent_phase_execution_in_a_snapshot(claim):
    request, originals = semantics_only_request()
    result = samples.run(request, originals, geometry_reader=None).result
    if claim == "failure":
        changes = {"failure": adapters.AdapterFailure(phase="geometry", detail="Unsupported phase was invoked")}
    else:
        changes = {"geometry": adapters.GeometryReport(record_id="unsupported-report", revision="1",
            scope=result.semantics.scope, semantics=result.semantics.as_reference(), basis="original",
            field=adapters.FieldOutcome(field="geometry", status="unsupported", scope="Unsupported",
                detail="No geometry capability"), limitations=("Unsupported geometry",))}
    with pytest.raises(ValueError, match="[Uu]nsupported|supported capability"):
        result.validated_replace(**changes)


def test_semantics_only_snapshot_cannot_carry_unreported_geometry_bytes():
    request, originals = semantics_only_request()
    package = samples.run(request, originals, geometry_reader=None)
    with pytest.raises(ValueError, match="artifact byte inventory"):
        adapters.reload_adapted_package(package.result.model_dump_json(), request, originals, {"unreported": b"bytes"})


def test_old_implementation_snapshot_requires_recomputation():
    request, originals = samples.request()
    result = samples.run(request, originals).result
    assert result.implementation_revision == "wi-cad-format-adapters-2"
    payload = result.model_dump(mode="json")
    payload["implementation_revision"] = "wi-cad-format-adapters-1"
    with pytest.raises(ValueError, match="implementation_revision"):
        adapters.AdapterResult.model_validate(payload)
