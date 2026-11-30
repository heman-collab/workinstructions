"""Synthetic documented-tool cases over stored, source-versioned CAD evidence."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from functools import lru_cache
from tempfile import TemporaryDirectory

import pytest

import joining_tooling_requirements as tooling
import joining_engineering_calculations as calc
import handling_fixture_context as inventory
import workplace_context as workplace
from work_instruction.assembly_contracts import RecordReference, RigidPose
from work_instruction.assembly_measurements import MeasurementObservation, QuantityTarget

NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def ref(name):
    return RecordReference(record_id=name, revision="1", record_sha256=sha256(name.encode()).hexdigest())


def measurement(identity, subject, value, *, role="torque", unit="N*m", kind="torque", purpose="physical_value", **changes):
    return MeasurementObservation(record_id=identity, revision="1", value=value, unit=unit, quantity_kind=kind,
        attribution=dict(subject_id=subject, role=role, purpose=purpose,
            basis="Explicit synthetic supplier/engineering evidence", sources=(ref("engineering-record"),), evidence_status="declared"), **changes)


def dated(status="confirmed", **changes):
    return tooling.DatedStatus(status=status, valid_from=NOW-timedelta(days=1), valid_until=NOW+timedelta(days=1),
        evidence=(ref("status-record"),), basis="Supplied validity for the complete combination").validated_replace(**changes)


def device(name, kind="tool", *, geometry=True):
    return inventory.Device(record_id=name, revision="1", asset=workplace.EntityReference(
        kind="equipment", target_id=name, owner=ref("inventory-source")), kind=kind,
        sources=(ref("inventory-source"),), geometry=(ref(name+":geometry"),) if geometry else ())


def combination(name="combination-a", *, adapter=False, low=10., high=40., error=.5, interface="hex-10-mm", availability="confirmed", geometry=True):
    tool = device(name+":tool", geometry=geometry)
    adapters = (device(name+":adapter", "adapter", geometry=geometry),) if adapter else ()
    ports = (tooling.DevicePort(device=tool.as_reference(), input_interface=None,
        output_interface="square-drive-1/2-in" if adapter else interface, evidence=(ref("ports"),)),)
    if adapter:
        ports += (tooling.DevicePort(device=adapters[0].as_reference(), input_interface="square-drive-1/2-in",
            output_interface=interface, evidence=(ref("ports"),)),)
    rating = tooling.CompositeRating(role="torque", minimum=measurement(name+":min", name, low),
        maximum=measurement(name+":max", name, high), maximum_absolute_error=measurement(name+":error", name, error, purpose="uncertainty"), evidence=(ref("composite-rating"),))
    return tooling.ToolCombination(record_id=name, revision="1", tool=tool, adapters=adapters, ports=ports,
        functions=("tightening",), functions_complete=True, ratings=(rating,), evidence=(ref("composite-rating"),),
        availability=dated(availability), calibration=dated())


def context_for(parent, *objects):
    refs = {r.record_id: r for r in parent.dependencies}
    for value in objects:
        for item in tooling.evidence_references(value): refs[item.record_id] = item
        if hasattr(value, "as_reference"): refs[value.record_id] = value.as_reference()
        for item in tooling._records(value):
            if item.record_id in refs: refs[item.record_id] = item.as_reference()
    return parent.validated_replace(dependencies=tuple(refs.values()))


@lru_cache(maxsize=1)
def current_calculation_fixture():
    root = Path(__file__).resolve().parents[1]
    previous = calc.CalculationRequest.model_validate_json((root/"examples/work_instruction/joining-engineering-calculations-request.v1.json").read_text())
    from work_instruction import assembly_scene_adapter as scene
    if previous.connections.request.scene.request.engine != scene.engine_stamp():
        # Do not relabel a version-pinned export as current. Rebuild the small
        # synthetic source through the actual scene/connection owners instead.
        import test_wi_assembly_joining_proposals as joining_samples
        import test_wi_joining_engineering_calculations as arithmetic
        with TemporaryDirectory(prefix='wi-current-joining-fixture-') as directory:
            request, _ = joining_samples.prepared(Path(directory),
                specs=[dict(number='P1',name='Bolt M6',quantity=2.,unit='each',basis='per_assembly')])
            previous = arithmetic.prepared_request(joining_request=request)
    return previous


def request(*, combos=None, access=True, calculations=False, **changes):
    previous = current_calculation_fixture()
    connected = previous.connections
    query = connected.answers[0].query
    setting = measurement("required-torque", query.occurrence_a, 24.)
    requirement = tooling.OperatingRequirement(role="torque", setting=setting,
        target=QuantityTarget(unit="N*m", quantity_kind="torque"),
        maximum_absolute_error=measurement("required-accuracy", query.occurrence_a, 1., purpose="manufacturing_tolerance"),
        accuracy_basis="Supplied absolute tolerance for this joint", accuracy_evidence=(ref("engineering-record"),))
    scope = tooling.AccessScope(action=ref("action"), state=ref("state"), frame_id=query.frame_id,
        joint_pose=RigidPose(parent_frame_id=query.frame_id, child_frame_id="joint-frame",
            matrix=(1.,0.,0.,0., 0.,1.,0.,0., 0.,0.,1.,0., 0.,0.,0.,1.)), constraints=(ref("workplace-constraints"),)) if access else None
    job = tooling.ToolingJob(record_id="job", revision="1", joint_id="joint", query_ids=(query.query_id,),
        occurrence_ids=(query.occurrence_a, query.occurrence_b), specification=ref("joining-specification"), method="mechanical_fastening",
        method_status="declared", evidence=(ref("engineering-record"),), required_interface="hex-10-mm", interface_evidence=(ref("ports"),),
        operating_requirements=(requirement,), settings_basis="Explicit required torque", settings_evidence=(ref("engineering-record"),),
        calibration_required=True, calibration_basis=(ref("engineering-record"),), access_scope=scope)
    policy = tooling.RankingPolicy(record_id="policy", revision="1", criteria=("available", "clear_access", "fewer_adapters"),
        max_evaluations=100, max_access_attempts=10, evidence=(ref("ranking-policy"),))
    combos = (combination(),) if combos is None else combos
    handoff = calc.calculation_handoff(calc.calculate_joining(previous), previous, tooling.BUBBLE_NAME) if calculations else None
    context = context_for(previous.context, connected, job, policy, combos, handoff)
    return tooling.ToolingRequest(record_id="tooling-request", revision="1", context=context, connections=connected,
        calculations=handoff, jobs=(job,), combinations=combos, policy=policy, as_of=NOW, engine=tooling.engine_stamp(), **changes)


def update(req, **changes):
    data = {**req.model_dump(mode="python"), **changes}
    data["context"] = context_for(req.context, data["jobs"], data["combinations"], data["policy"], data["feedback"], data["selections"])
    return tooling.ToolingRequest.model_validate(data)


def assessment(req):
    return tooling.suggest_tools(req).jobs[0]


def test_eligible_capability_is_only_a_suggestion_with_unresolved_access():
    req = request()
    result = tooling.suggest_tools(req)
    job = result.jobs[0]
    candidate = job.candidates[0]
    assert candidate.capability == "eligible"
    assert candidate.rank == 1 and candidate.access == "unknown"
    assert candidate.access_request.scope == req.jobs[0].access_scope
    assert candidate.conversions and job.reviewed_selection is None
    assert result.request.jobs[0].operating_requirements[0].setting.value == 24.
    assert result.coverage == "all_supplied_combinations_evaluated"
    assert "not_selected_tool" in result.authority


@pytest.mark.parametrize("kwargs,reason", [
    ({"low":25.}, "outside"), ({"high":23.}, "outside"),
    ({"error":1.1}, "accuracy"), ({"interface":"hex-12-mm"}, "interface"),
])
def test_hard_requirements_exclude_before_ranking(kwargs, reason):
    result = assessment(request(combos=(combination(**kwargs),)))
    assert result.candidates[0].capability == "excluded"
    assert result.candidates[0].rank is None and not result.suggested
    assert any(reason in r for r in result.candidates[0].reasons)


@pytest.mark.parametrize("mutation", [
    lambda c: c.validated_replace(ratings=()),
    lambda c: c.validated_replace(evidence=()),
    lambda c: c.validated_replace(functions=(), functions_complete=False),
    lambda c: c.validated_replace(ratings=(c.ratings[0].validated_replace(maximum_absolute_error=None),)),
    lambda c: c.validated_replace(ratings=(c.ratings[0].validated_replace(minimum=c.ratings[0].minimum.validated_replace(value=50.)),)),
])
def test_missing_and_conflicting_capability_data_stay_unknown(mutation):
    row = assessment(request(combos=(mutation(combination()),))).candidates[0]
    assert row.capability == "unknown" and row.rank is None


def test_explicit_adapter_chain_and_combined_accuracy_are_required():
    combo = combination(adapter=True)
    assert assessment(request(combos=(combo,))).candidates[0].capability == "eligible"
    incompatible = combo.validated_replace(ports=(combo.ports[0], combo.ports[1].validated_replace(input_interface="square-drive-3/8-in")))
    assert assessment(request(combos=(incompatible,))).candidates[0].capability == "excluded"
    with pytest.raises(ValueError): combo.validated_replace(ports=tuple(reversed(combo.ports)))


def test_units_accuracy_and_original_observations_are_preserved():
    req = request()
    rating = req.combinations[0].ratings[0]
    rating = rating.validated_replace(maximum=rating.maximum.validated_replace(value=40000., unit="N*mm"))
    req = update(req, combinations=(req.combinations[0].validated_replace(ratings=(rating,)),))
    row = assessment(req).candidates[0]
    assert row.capability == "eligible"
    assert any(c.quantity.original.unit == "N*mm" and c.quantity.normalized.value == 40. for c in row.conversions)


def test_deterministic_policy_ties_and_alternatives_without_fabricated_scores():
    req = request(combos=(combination("b"), combination("a"), combination("c", adapter=True)))
    job = assessment(req)
    assert [c.rank for c in job.candidates] == [1, 1, 2]
    assert [r.record_id for r in job.suggested] == ["a", "b"]
    assert all(c.criteria[2].reason.startswith("Documented adapter count") for c in job.candidates)
    assert assessment(update(req, combinations=tuple(reversed(req.combinations)))) == job


def test_catalogue_listing_does_not_prove_availability_or_calibration():
    combo = combination(availability="unknown")
    combo = combo.validated_replace(calibration=dated(valid_until=NOW-timedelta(hours=1)))
    row = assessment(request(combos=(combo,))).candidates[0]
    assert row.capability == "eligible"
    assert row.availability == row.calibration == "unknown"
    assert row.access == "unknown"


def test_missing_geometry_or_state_never_produces_a_physical_access_request():
    for req in (request(access=False), request(combos=(combination(geometry=False),))):
        row = assessment(req).candidates[0]
        assert row.capability == "eligible" and row.access == "unknown"
        assert row.access_request is None


def feedback(req, index=0, status="blocked", coverage="complete"):
    access = assessment(req).candidates[index].access_request
    return tooling.AccessFeedback(record_id="feedback:"+access.combination.record_id, revision="1", request=access,
        status=status, coverage=coverage, evidence=(ref("external-access-result"),), reason="Supplied access owner result")


def test_obstruction_reranks_without_overwriting_reviewed_selection():
    req = request(combos=(combination("a"), combination("b", adapter=True)))
    selection = tooling.ReviewedSelection(record_id="selection", revision="1", job=req.jobs[0].as_reference(),
        combination=req.combinations[0].as_reference(), reviewer_reference="Supplied reviewer metadata",
        evidence=(ref("review-record"),))
    blocked = feedback(req)
    job = assessment(update(req, feedback=(blocked,), selections=(selection,)))
    assert job.candidates[0].capability == "eligible" and job.candidates[0].access == "blocked"
    assert job.candidates[0].rank is None and job.suggested == (req.combinations[1].as_reference(),)
    assert job.reviewed_selection == selection
    assert any("no automatic substitution" in reason for reason in job.selection_conflicts)


def test_partial_clearance_is_unknown_and_unchanged_attempt_is_not_repeated():
    req = request()
    current = update(req, feedback=(feedback(req, status="clear", coverage="partial"),))
    row = assessment(current).candidates[0]
    assert row.access == "unknown" and row.access_request is None


def test_current_complete_clearance_remains_distinct_from_selection():
    req = request()
    job = assessment(update(req, feedback=(feedback(req, status="clear"),)))
    assert job.candidates[0].access == "clear"
    assert job.reviewed_selection is None


def test_access_and_evaluation_budgets_preserve_unassessed_combinations():
    req = request(combos=(combination("a"), combination("b")))
    req = update(req, policy=req.policy.validated_replace(max_evaluations=1, max_access_attempts=0))
    result = tooling.suggest_tools(req)
    assert result.coverage == "evaluation_budget_exhausted" and result.evaluations == 1
    assert result.jobs[0].candidates[1].capability == "not_evaluated"
    assert result.jobs[0].candidates[0].access_request is None


def test_empty_inventory_reports_required_tool_type_and_missing_data():
    job = assessment(request(combos=()))
    assert not job.suggested and not job.candidates
    assert any("tightening tool/adapter" in q for q in job.information_requests)


@pytest.mark.parametrize("field", ["method_status", "required_interface", "settings_basis", "calibration_required"])
def test_missing_joint_requirements_never_promote_a_candidate(field):
    req = request()
    job = req.jobs[0].validated_replace(**{field: "proposed" if field == "method_status" else None})
    result = assessment(update(req, jobs=(job,)))
    assert result.candidates[0].capability == "unknown" and result.information_requests


def test_current_calculation_values_can_be_reused_but_conflicts_are_retained():
    req = request(calculations=True)
    calculation = next(r for r in req.calculations.result.results if r.original.case.method == "nut_factor_torque/1")
    requirement = req.jobs[0].operating_requirements[0].validated_replace(
        calculation_job=calculation.original.as_reference(), calculation_role="effective_torque")
    req = update(req, jobs=(req.jobs[0].validated_replace(operating_requirements=(requirement,)),))
    assert assessment(req).candidates[0].capability == "eligible"
    requirement = requirement.validated_replace(setting=requirement.setting.validated_replace(value=25.))
    changed = update(req, jobs=(req.jobs[0].validated_replace(operating_requirements=(requirement,)),))
    row = assessment(changed).candidates[0]
    assert row.capability == "unknown" and any("calculated settings differ" in r for r in row.reasons)
    assert changed.jobs[0].operating_requirements[0].setting.value == 25.


def test_stale_feedback_state_and_geometry_are_rejected():
    req = request()
    response = feedback(req)
    changed = req.jobs[0].validated_replace(access_scope=req.jobs[0].access_scope.validated_replace(state=ref("new-state")))
    with pytest.raises(ValueError): update(req, jobs=(changed,), feedback=(response,))
    combo = req.combinations[0]
    tool = combo.tool.validated_replace(geometry=(ref("changed-geometry"),))
    combo = combo.validated_replace(tool=tool, ports=(combo.ports[0].validated_replace(device=tool.as_reference()),))
    with pytest.raises(ValueError): update(req, combinations=(combo,), feedback=(response,))


def test_unknown_physical_occurrences_and_missing_dependencies_are_rejected():
    req = request()
    with pytest.raises(ValueError): req.validated_replace(context=req.context.validated_replace(dependencies=()))
    with pytest.raises(ValueError): req.validated_replace(context=req.context.validated_replace(settings=()))
    with pytest.raises(ValueError): update(req, jobs=(req.jobs[0].validated_replace(occurrence_ids=("missing", "different")),))
    with pytest.raises(ValueError): update(req, jobs=(req.jobs[0].validated_replace(query_ids=("missing",)),))


def test_replay_rejects_tampering_staleness_and_cross_consumer_handoff():
    req = request()
    result = tooling.suggest_tools(req)
    assert tooling.reload_tooling(result.model_dump_json(), req) == result
    forged = result.model_dump(mode="json")
    forged["jobs"][0]["candidates"][0]["access"] = "clear"
    with pytest.raises(ValueError): tooling.reload_tooling(json.dumps(forged), req)
    with pytest.raises(ValueError): tooling.reload_tooling(result.model_dump_json(), req.validated_replace(as_of=NOW+timedelta(days=2)))
    handoff = tooling.tooling_handoff(result, req, "Joining specification validator")
    assert tooling.reload_handoff(handoff.model_dump_json(), req, "Joining specification validator") == handoff
    with pytest.raises(ValueError): tooling.reload_handoff(handoff.model_dump_json(), req, "Joining specification handoff")


def test_tooling_never_calls_recognition_calculation_or_access_owners(monkeypatch):
    req = request()
    def forbidden(*args, **kwargs): raise AssertionError("Unexpected owner execution")
    monkeypatch.setattr(calc, "calculate_joining", forbidden)
    monkeypatch.setattr(tooling.connections, "query_connections", forbidden)
    assert assessment(req).candidates[0].capability == "eligible"
