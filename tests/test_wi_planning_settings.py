"""Behavioral acceptance checks for the frozen wi_settings boundary."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from work_instruction.assembly_contracts import Quantity, RecordReference
from work_instruction.planning_settings import (
    ConsumerSettings, Disabled, SetValue, SettingsRequest, SettingsResolutionError, SettingsSnapshot,
    Unset, affected_consumers, bind_result, can_reuse_result, catalog_document, resolve_settings,
)


def reference(name="project-settings", revision="1", digest="a"):
    return dict(record_id=name, revision=revision, record_sha256=digest * 64)


def selection(value):
    return dict(state="set", value=value)


def quantity(value, unit="m", kind="length"):
    return dict(value=value, unit=unit, quantity_kind=kind)


def request(overrides=(), consumers=None, engineering_inputs=(), source=None):
    return dict(project_source=source or reference(), overrides=list(overrides),
                consumers=consumers if consumers is not None else [dict(consumer_id="wi_sequence")],
                engineering_inputs=list(engineering_inputs))


def override(key, value):
    return dict(key=key, selection=selection(value))


def effective(snapshot, key):
    return next(s for s in snapshot.settings if s.key == key)


def policy_consumer(name="wi_motion", required=(), engineering=()):
    return dict(consumer_id=name, required_settings=list(required),
                engineering_requirements=[dict(requirement_id=r, description=f"Source-backed {r}") for r in engineering])


def binding(snapshot, consumer="wi_sequence", dependency=None):
    return bind_result(snapshot, consumer, implementation_revision="owner/1",
                       dependencies=(RecordReference.model_validate(dependency or reference("cad-state")),))


def reuse(bound, snapshot, dependency=None, revision="owner/1"):
    return can_reuse_result(bound, snapshot, implementation_revision=revision,
                           dependencies=(RecordReference.model_validate(dependency or reference("cad-state")),))


def test_documented_defaults_and_source_chain():
    snapshot = resolve_settings(dict(consumers=[dict(consumer_id="wi_sequence")]))
    assert not snapshot.issues
    assert effective(snapshot, "search.max_expansions").selection.value == 10000
    field = effective(snapshot, "numerical.length_roundoff")
    assert field.selection.value == Quantity(value=1e-9, unit="meter", quantity_kind="length")
    assert field.provenance[0].layer == "defaults"
    assert field.provenance[0].source.revision == "work-instruction-settings-catalog/1"
    assert isinstance(effective(snapshot, "search.time_budget").selection, Unset)


def test_project_override_wins_with_original_units_and_both_sources():
    snapshot = resolve_settings(request([override("numerical.length_roundoff", quantity(0.001, "mm"))]))
    field = effective(snapshot, "numerical.length_roundoff")
    assert field.selection.value.value == pytest.approx(1e-6)
    assert field.selection.value.unit == "meter"
    assert [p.layer for p in field.provenance] == ["defaults", "project_override"]
    assert field.provenance[-1].selection.value.unit == "mm"
    assert field.provenance[-1].source.record_sha256 == "a" * 64
    assert field.conversion_schema == "stonair-measurements-2"


@pytest.mark.parametrize("field,a,b", [
    ("numerical.length_roundoff", quantity(1, "in"), quantity(25.4, "mm")),
    ("numerical.angular_roundoff", quantity(180, "degree", "angle"), quantity(3.141592653589793, "radian", "angle")),
    ("search.time_budget", quantity(1, "minute", "duration"), quantity(60, "s", "duration")),
])
def test_equivalent_units_preserve_meaning_and_cache_identity(field, a, b):
    first = resolve_settings(request([override(field, a)]))
    second = resolve_settings(request([override(field, b)]))
    assert effective(first, field).selection == effective(second, field).selection
    assert first.fingerprint() != second.fingerprint()  # Original observations remain auditable.
    assert first.for_consumer("wi_sequence").relevant_fingerprint() == second.for_consumer("wi_sequence").relevant_fingerprint()


@pytest.mark.parametrize("key,value,code", [
    ("numerical.length_roundoff", quantity(1, "kg"), "incompatible_units"),
    ("numerical.length_roundoff", quantity(1, "not-a-unit"), "incompatible_units"),
    ("numerical.length_roundoff", quantity(1, "J", "energy"), "incompatible_units"),
    ("numerical.relative_roundoff", quantity(1, "dimensionless", "count"), "incompatible_units"),
    ("numerical.relative_roundoff", quantity(0.1, "dimensionless", "friction"), "incompatible_units"),
    ("numerical.length_roundoff", 0.01, "incompatible_units"),
    ("search.max_expansions", 1.5, "invalid_value"),
    ("search.max_expansions", "10000", "invalid_value"),
    ("search.max_expansions", 0, "invalid_range"),
    ("search.max_refinements", -1, "invalid_range"),
    ("numerical.length_roundoff", quantity(-1, "m"), "invalid_range"),
    ("numerical.relative_roundoff", quantity(100, "%", "ratio"), "invalid_range"),
    ("display.length_unit", "yards", "invalid_value"),
    ("search.objective_policy", "fastest", "invalid_value"),
])
def test_invalid_settings_fail_without_a_snapshot(key, value, code):
    with pytest.raises(SettingsResolutionError) as failure:
        resolve_settings(request([override(key, value)]))
    assert failure.value.issues[0].code == code


@pytest.mark.parametrize("key", ["joining.torque", "friction", "manufacturing.clearance",
                                "safe_handling_limit", "acceptance_criteria", "fixture_approval", "search.typo"])
def test_engineering_values_and_unknown_keys_cannot_enter_override_precedence(key):
    with pytest.raises(SettingsResolutionError, match="Unsupported setting key"):
        resolve_settings(request([override(key, 1)]))


def test_collects_multiple_invalid_fields():
    with pytest.raises(SettingsResolutionError) as failure:
        resolve_settings(request([override("wrong", 1), override("search.max_refinements", -1)]))
    assert {i.code for i in failure.value.issues} == {"unknown_key", "invalid_range"}


def test_cross_field_constraint_is_checked_after_override_precedence():
    with pytest.raises(SettingsResolutionError) as failure:
        resolve_settings(request([override("search.max_expansions", 10)]))
    assert failure.value.issues[0].code == "cross_field"
    valid = resolve_settings(request([override("search.max_expansions", 10), override("search.max_candidates", 10)]))
    assert not valid.issues


def test_unset_zero_and_disabled_remain_distinct_and_unset_masks_default():
    unset = resolve_settings(request([dict(key="search.time_budget", selection=dict(state="unset"))]))
    zero = resolve_settings(request([override("search.time_budget", quantity(0, "s", "duration"))]))
    disabled = resolve_settings(request([dict(key="search.time_budget", selection=dict(state="disabled"))]))
    assert isinstance(effective(unset, "search.time_budget").selection, Unset)
    assert effective(zero, "search.time_budget").selection.value.value == 0
    assert isinstance(effective(disabled, "search.time_budget").selection, Disabled)
    assert len({s.for_consumer("wi_sequence").relevant_fingerprint() for s in (unset, zero, disabled)}) == 3
    masked = resolve_settings(request([dict(key="search.max_candidates", selection=dict(state="unset"))],
                                     consumers=[policy_consumer("wi_sequence", ["search.max_candidates"])]))
    assert isinstance(effective(masked, "search.max_candidates").selection, Unset)
    assert masked.issues[0].code == "missing_setting"
    assert masked.settings != unset.settings


def test_zero_refinements_is_valid_but_mandatory_budget_cannot_be_disabled():
    assert effective(resolve_settings(request([override("search.max_refinements", 0)])), "search.max_refinements").selection.value == 0
    with pytest.raises(SettingsResolutionError, match="cannot be disabled"):
        resolve_settings(request([dict(key="search.max_expansions", selection=dict(state="disabled"))]))


@pytest.mark.parametrize("state,code", [("unset", "missing_setting"), ("disabled", "disabled_setting")])
def test_required_unset_or_disabled_setting_blocks_only_declared_consumer(state, code):
    snapshot = resolve_settings(request([dict(key="search.time_budget", selection=dict(state=state))],
        consumers=[policy_consumer("wi_motion", ["search.time_budget"]), policy_consumer("wi_interfaces")]))
    assert snapshot.issues[0].code == code
    with pytest.raises(SettingsResolutionError):
        binding(snapshot, "wi_motion")
    assert binding(snapshot, "wi_interfaces")


@pytest.mark.parametrize("requirement", ["torque", "friction", "clearance", "safe_handling_limit", "acceptance_criteria", "fixture_approval"])
def test_missing_engineering_is_reported_without_a_default(requirement):
    snapshot = resolve_settings(request(consumers=[policy_consumer(engineering=[requirement])]))
    subset = snapshot.for_consumer("wi_motion")
    assert subset.engineering[0].status == "missing"
    assert not subset.engineering[0].references
    assert subset.issues[0].code == "missing_engineering"
    with pytest.raises(SettingsResolutionError):
        binding(snapshot, "wi_motion")


@pytest.mark.parametrize("status", ["unresolved", "invalid"])
def test_unresolved_or_invalid_owner_input_is_not_promoted(status):
    snapshot = resolve_settings(request(consumers=[policy_consumer(engineering=["clearance"])], engineering_inputs=[
        dict(consumer_id="wi_motion", requirement_id="clearance", status=status,
             references=[reference("spec")], reason="Owner has not accepted the conflicting sources")]))
    assert snapshot.issues[0].code == f"{status}_engineering"
    assert snapshot.for_consumer("wi_motion").engineering[0].status == status


def test_supplied_engineering_is_only_reference_presence_and_changes_invalidate():
    data = request(consumers=[policy_consumer(engineering=["clearance"])], engineering_inputs=[
        dict(consumer_id="wi_motion", requirement_id="clearance", status="supplied", references=[reference("spec")])])
    original = resolve_settings(data)
    assert not original.issues
    assert original.for_consumer("wi_motion").engineering[0].validation_scope == "reference_presence_only"
    bound = binding(original, "wi_motion")
    data["engineering_inputs"][0]["references"][0] = reference("spec", revision="2", digest="b")
    changed = resolve_settings(data)
    assert not reuse(bound, changed)
    assert affected_consumers(original, changed) == ("wi_motion",)


@pytest.mark.parametrize("change", ["version", "catalog", "extra_layer", "boolean", "nonfinite", "null", "duplicate", "no_source", "empty_consumers"])
def test_invalid_structure_and_unsupported_versions_fail_explicitly(change):
    data = request()
    if change == "version": data["schema_version"] = "work-instruction-settings/2"
    if change == "catalog": data["catalog_version"] = "unknown"
    if change == "extra_layer": data["environment_overrides"] = {"search.max_expansions": 1}
    if change == "boolean": data["overrides"] = [override("search.max_expansions", True)]
    if change == "nonfinite": data["overrides"] = [override("numerical.length_roundoff", quantity(float("nan")))]
    if change == "null": data["overrides"] = [dict(key="search.time_budget", selection=None)]
    if change == "duplicate": data["overrides"] = [override("search.max_expansions", 2000)] * 2
    if change == "no_source": data.update(project_source=None, overrides=[override("search.max_expansions", 2000)])
    if change == "empty_consumers": data["consumers"] = []
    with pytest.raises(ValidationError):
        resolve_settings(data)


def test_policy_reference_and_explicit_unit_kind_are_preserved():
    snapshot = resolve_settings(request([override("search.objective_policy", reference("objective"))],
        consumers=[policy_consumer("wi_sequence", ["search.objective_policy"])]))
    assert effective(snapshot, "search.objective_policy").selection.value.record_id == "objective"
    assert not snapshot.issues


def test_undeclared_engineering_and_wrong_consumer_settings_are_rejected():
    with pytest.raises(SettingsResolutionError, match="no declared consumer"):
        resolve_settings(request(engineering_inputs=[dict(consumer_id="wi_motion", requirement_id="clearance",
            status="supplied", references=[reference("spec")])]))
    with pytest.raises(SettingsResolutionError, match="consumer's supported"):
        resolve_settings(request(consumers=[policy_consumer("wi_interfaces", ["search.max_expansions"])]))
    with pytest.raises(ValidationError):
        resolve_settings(request(consumers=[dict(consumer_id="unknown-owner")]))


def test_duplicate_or_empty_supplied_evidence_is_rejected():
    for references in ([], [reference("spec"), reference("spec", digest="b")]):
        with pytest.raises(ValidationError):
            resolve_settings(request(consumers=[policy_consumer(engineering=["clearance"])], engineering_inputs=[
                dict(consumer_id="wi_motion", requirement_id="clearance", status="supplied", references=references)]))


def test_all_mindmap_settings_consumers_have_coherent_subsets():
    consumers = catalog_document()["consumers"]
    assert set(consumers) == {"wi_plan", "wi_cad_entry", "wi_start", "wi_search_bridge", "wi_interfaces",
        "wi_base", "wi_motion", "wi_state_motion", "wi_state_support", "wi_execution", "wi_sequence",
        "wi_joint_rules", "joining_calculations", "wi_auto", "wi_run_records"}
    snapshot = resolve_settings(request(consumers=[dict(consumer_id=c) for c in consumers]))
    subsets = [snapshot.for_consumer(c) for c in consumers]
    snapshot.assert_coherent(*subsets)
    assert {s.snapshot_sha256 for s in subsets} == {snapshot.fingerprint()}
    assert all("display.length_unit" not in {s.key for s in subset.settings}
               for subset in subsets if subset.consumer_id not in {"wi_plan", "wi_run_records"})


def test_display_and_source_revision_changes_do_not_invalidate_unchanged_physics():
    consumers = [policy_consumer(c) for c in ("wi_motion", "wi_sequence", "wi_run_records")]
    original = resolve_settings(request([override("display.length_unit", "mm")], consumers=consumers))
    changed = resolve_settings(request([override("display.length_unit", "in")], consumers=consumers,
                                       source=reference(revision="2", digest="b")))
    assert original.fingerprint() != changed.fingerprint()
    assert affected_consumers(original, changed) == ("wi_run_records",)
    assert reuse(binding(original), changed)
    with pytest.raises(ValueError, match="Stale"):
        changed.assert_coherent(original.for_consumer("wi_motion"))


def test_search_changes_invalidate_search_but_not_support():
    consumers = [policy_consumer("wi_sequence"), policy_consumer("wi_base")]
    original = resolve_settings(request(consumers=consumers))
    changed = resolve_settings(request([override("search.max_expansions", 20000)], consumers=consumers))
    assert affected_consumers(original, changed) == ("wi_sequence",)
    assert not reuse(binding(original), changed)
    assert reuse(binding(original, "wi_base"), changed)


def test_source_only_revision_updates_reporting_but_not_physics():
    consumers = [policy_consumer("wi_sequence"), policy_consumer("wi_run_records")]
    original = resolve_settings(request(consumers=consumers))
    revised = resolve_settings(request(consumers=consumers, source=reference(revision="2", digest="b")))
    assert affected_consumers(original, revised) == ("wi_run_records",)
    assert reuse(binding(original), revised)
    assert not reuse(binding(original, "wi_run_records"), revised)


def test_baseline_bounded_search_requirement_cannot_be_removed():
    snapshot = resolve_settings(request([dict(key="search.max_expansions", selection=dict(state="unset"))]))
    assert snapshot.issues[0].code == "missing_setting"
    assert "search.max_expansions" in snapshot.for_consumer("wi_sequence").required_settings
    with pytest.raises(SettingsResolutionError):
        binding(snapshot)


def test_conflicting_engineering_revisions_survive_as_unresolved():
    sources = [reference("spec", revision="2", digest="b"), reference("spec", revision="1")]
    data = request(consumers=[policy_consumer(engineering=["clearance"])], engineering_inputs=[
        dict(consumer_id="wi_motion", requirement_id="clearance", status="unresolved",
             references=sources, reason="Owner must resolve conflicting specification revisions")])
    snapshot = resolve_settings(data)
    assert len(snapshot.for_consumer("wi_motion").engineering[0].references) == 2
    assert snapshot.issues[0].code == "unresolved_engineering"
    data["engineering_inputs"][0]["references"].reverse()
    assert resolve_settings(data).fingerprint() == snapshot.fingerprint()
    data["engineering_inputs"][0]["status"] = "supplied"
    with pytest.raises(ValidationError, match="Duplicate engineering"):
        resolve_settings(data)


def test_result_cache_checks_sources_state_and_owner_implementation():
    snapshot = resolve_settings(request())
    result = binding(snapshot)
    assert reuse(result, snapshot)
    assert not reuse(result, snapshot, revision="owner/2")
    assert not reuse(result, snapshot, reference("cad-state", revision="2"))
    assert not reuse(result, snapshot, reference("cad-state", digest="b"))
    assert not reuse(result, snapshot, reference("different-state"))


def test_removed_or_blocked_consumers_cannot_reuse_results():
    original = resolve_settings(request())
    removed = resolve_settings(request(consumers=[policy_consumer("wi_base")]))
    blocked = resolve_settings(request(consumers=[policy_consumer("wi_sequence", ["search.objective_policy"])]))
    assert not reuse(binding(original), removed)
    assert not reuse(binding(original), blocked)
    assert affected_consumers(original, removed) == ("wi_base", "wi_sequence")
    with pytest.raises(ValueError, match="not declared"):
        original.for_consumer("wi_motion")


def test_snapshot_is_deeply_immutable_and_detached_from_input():
    data = request([override("search.max_expansions", 20000)])
    snapshot = resolve_settings(data)
    digest = snapshot.fingerprint()
    data["overrides"][0]["selection"]["value"] = 999
    with pytest.raises(ValidationError):
        snapshot.request.project_source.revision = "2"
    with pytest.raises(ValidationError):
        snapshot.settings[0].selection.state = "disabled"
    with pytest.raises(TypeError):
        snapshot.settings[0] = snapshot.settings[1]
    assert snapshot.fingerprint() == digest
    catalog = catalog_document()
    catalog["fields"]["search.max_expansions"]["default"]["value"] = 1
    assert effective(resolve_settings(request()), "search.max_expansions").selection.value == 10000


def test_serialization_revalidates_snapshot_and_detects_tampering():
    snapshot = resolve_settings(request())
    restored = SettingsSnapshot.model_validate_json(snapshot.model_dump_json())
    assert restored == snapshot
    assert restored.fingerprint() == snapshot.fingerprint()
    tampered = snapshot.model_dump(mode="json")
    next(s for s in tampered["settings"] if s["key"] == "search.max_expansions")["selection"]["value"] = 1
    with pytest.raises(ValidationError, match="does not match"):
        SettingsSnapshot.model_validate(tampered)
    forged = snapshot.for_consumer("wi_sequence").validated_replace(settings=())
    with pytest.raises(ValueError, match="inconsistent"):
        snapshot.assert_coherent(forged)


def _decimal_budget(payload, location):
    field = next(s for s in payload["settings"] if s["key"] == "search.max_expansions")
    if location == "effective":
        selected = field["selection"]
    else:
        selected = next(p for p in field["provenance"] if p["layer"] == location)["selection"]
    selected["value"] = float(selected["value"])


@pytest.mark.parametrize("location", ["effective", "defaults", "project_override"])
@pytest.mark.parametrize("transport", ["python", "json"])
def test_snapshot_rejects_decimal_integer_budget_in_values_or_provenance(location, transport):
    snapshot = resolve_settings(request([override("search.max_expansions", 20000)]))
    payload = snapshot.model_dump(mode="json")
    _decimal_budget(payload, location)
    # Equal numerical magnitude must not bypass the catalog's strict integer type.
    with pytest.raises(ValidationError, match="does not match"):
        if transport == "json":
            SettingsSnapshot.model_validate_json(json.dumps(payload))
        else:
            SettingsSnapshot.model_validate(payload)


@pytest.mark.parametrize("location", ["effective", "defaults", "project_override"])
@pytest.mark.parametrize("transport", ["python", "json"])
def test_handoff_rejects_decimal_integer_budget_in_values_or_provenance(location, transport):
    snapshot = resolve_settings(request([override("search.max_expansions", 20000)]))
    subset = snapshot.for_consumer("wi_sequence")
    payload = subset.model_dump(mode="json")
    _decimal_budget(payload, location)
    altered = (ConsumerSettings.model_validate_json(json.dumps(payload)) if transport == "json"
               else ConsumerSettings.model_validate(payload))
    assert altered.snapshot_sha256 == subset.snapshot_sha256
    # Check complete handoff identity; the relevant hash intentionally omits provenance.
    with pytest.raises(ValueError, match="Stale or inconsistent"):
        snapshot.assert_coherent(altered)


def test_canonical_zero_and_valid_handoff_roundtrip_remain_supported():
    snapshot = resolve_settings(request([override("numerical.length_roundoff", quantity(0))]))
    payload = snapshot.model_dump(mode="json")
    next(s for s in payload["settings"] if s["key"] == "numerical.length_roundoff")["selection"]["value"]["value"] = -0.0
    restored = SettingsSnapshot.model_validate_json(json.dumps(payload))
    assert restored.fingerprint() == snapshot.fingerprint()
    handoff = ConsumerSettings.model_validate_json(restored.for_consumer("wi_sequence").model_dump_json())
    snapshot.assert_coherent(handoff)
    assert handoff.relevant_fingerprint() == snapshot.for_consumer("wi_sequence").relevant_fingerprint()


def test_input_set_order_is_irrelevant_to_snapshot_hash():
    data = request([override("search.max_expansions", 20000), override("display.length_unit", "mm")],
        consumers=[policy_consumer("wi_sequence", ["search.max_expansions", "search.max_candidates"]), policy_consumer("wi_base")])
    first = resolve_settings(data)
    data["overrides"].reverse()
    data["consumers"][0]["required_settings"].reverse()
    data["consumers"].reverse()
    assert resolve_settings(data).fingerprint() == first.fingerprint()


def test_resolver_does_not_read_ambient_overrides(monkeypatch):
    original = resolve_settings(request())
    monkeypatch.setenv("WI_SEARCH_MAX_EXPANSIONS", "1")
    assert resolve_settings(request()) == original


def test_shipped_request_example_and_schemas_match_models():
    root = Path(__file__).resolve().parents[1]
    example = json.loads((root / "examples/work_instruction/planning-settings-request.json").read_text())
    snapshot = resolve_settings(example)
    assert {i.code for i in snapshot.issues} == {"missing_engineering"}
    assert effective(snapshot, "search.max_refinements").selection.value == 0
    for filename, model in [("planning-settings-request.v1.schema.json", SettingsRequest),
                            ("planning-settings-snapshot.v1.schema.json", SettingsSnapshot)]:
        assert json.loads((root / "schemas/work_instruction" / filename).read_text()) == model.model_json_schema()
