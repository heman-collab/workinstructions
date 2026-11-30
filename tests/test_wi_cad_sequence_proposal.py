"""Diagnostic geometry tests; native solid callbacks are explicit owner doubles."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import test_wi_complete_contracts as samples
from work_instruction import cad_sequence_proposal as proposal
from work_instruction.assembly_contracts import SettingsDependency
from work_instruction.planning_settings import resolve_settings
from work_instruction.plan import RunControl


def settings(**overrides):
    values = {"search.max_candidates": dict(state="set", value=1),
              "search.travel_bound": dict(state="set", value=dict(value=25, unit="mm", quantity_kind="length")),
              "search.time_budget": dict(state="disabled")}
    values.update({k: dict(state="set", value=v) for k, v in overrides.items()})
    return resolve_settings(dict(project_source=samples.ref("proposal-policy"),
        overrides=[dict(key=k, selection=v) for k, v in values.items()], consumers=[dict(consumer_id="wi_auto")]))


def request(snapshot=None, **changes):
    snapshot = snapshot or settings()
    subset = snapshot.for_consumer("wi_auto")
    context = samples.context().validated_replace(settings=[SettingsDependency(consumer_id="wi_auto",
        snapshot_sha256=snapshot.fingerprint(), relevant_settings_sha256=subset.relevant_fingerprint())])
    model = samples.model().validated_replace(context=context)
    return proposal.ProposalRequest(record_id="diagnostic-request", revision="1", context=context, model=model,
        frame_id="world", settings=snapshot, directions=["+z"],
        envelopes=[dict(occurrence_id=o, bounds=dict(minimum=(0, 0, z), maximum=(10, 10, z+10)),
                        evidence=samples.ref(f"bounds-{o}")) for o, z in (("base", 0), ("motor", 10))],
        units=[dict(unit_id=o, occurrence_ids=[o], evidence=[model.as_reference()], assumption="Treat this occurrence as one removable unit")
               for o in ("base", "motor")], interfaces=[samples.ref("interfaces")], fixed_base_units=["base"],
        base_evidence=[samples.ref("base-hypothesis")]).validated_replace(**changes)


def solids(req, callback=None):
    source = next(s for s in req.context.sources if s.source_id == "cad")
    geometry = [dict(resource_id=o.occurrence_id, source=source, geometry_reference=o.geometry_reference,
                     kernel_version="owner-test-kernel", owner_validation=samples.ref(f"geometry-{o.occurrence_id}"))
                for o in req.model.inputs.occurrences]
    req = req.validated_replace(motion_policy="require_scoped_solids", motion_implementation="test-motion-1", geometry=geometry,
        occurrence_solids=[dict(occurrence_id=g["resource_id"], resource_id=g["resource_id"]) for g in geometry])
    def clear(query, handles, control):
        assert set(handles) == {g.resource_id for g in query.geometry}
        return receipt(query)
    return req, proposal.MotionCapability("test-motion-1", {g["resource_id"]: object() for g in geometry}, callback or clear)


def receipt(query, **changes):
    return proposal.SolidMotionReceipt(record_id="motion-receipt", revision="1", query=query.as_reference(), outcome="clear",
        coverage="full_requested_scope", evaluations=1, evidence=[samples.ref("scoped-motion-report")],
        explanation="Explicit owner double for this hypothetical query").validated_replace(**changes)


def test_removal_reversal_preserves_fixed_base_and_diagnostic_labels():
    result = proposal.propose_sequence(request())
    assert result.removal_order == result.proposed_order == ("motor",)
    assert result.unresolved_core == () and result.termination == "completed"
    assert result.usage.envelope_pairs == 1 and result.usage.motion_calls == 0
    assert result.trials[0].motion_receipt is None
    assert result.classification == "diagnostic_proposal" and not result.release_authorized
    assert result.physical_validation == "not_assessed"
    assert result.request.model.inputs.occurrences == request().model.inputs.occurrences
    assert proposal.ProposalResult.model_validate_json(result.model_dump_json()) == result


def test_reverse_multiple_removals_without_claiming_a_base_or_independence():
    result = proposal.propose_sequence(request(fixed_base_units=[], base_evidence=[]))
    assert result.removal_order == ("motor", "base")
    assert result.proposed_order == ("base", "motor")
    assert not result.independent_build_hypotheses


@pytest.mark.parametrize("direction", proposal.DIRECTIONS)
def test_all_six_directions_have_explicit_geometric_scope(direction):
    req = request(directions=[direction])
    axis = "xyz".index(direction[1])
    positive = direction[0] == "+"
    lo = [0, 0, 0]; hi = [10, 10, 10]
    lo[axis], hi[axis] = (10, 20) if positive else (-10, 0)
    req = req.validated_replace(envelopes=[req.envelopes[0], req.envelopes[1].validated_replace(
        bounds=proposal.Bounds(minimum=lo, maximum=hi))])
    result = proposal.propose_sequence(req)
    assert result.termination == "completed" and result.trials[0].direction == direction


def test_blocked_envelope_is_unresolved_not_a_feasibility_verdict():
    req = request(directions=["-z"])
    result = proposal.propose_sequence(req)
    assert result.termination == "unresolved_core" and result.unresolved_core == ("motor",)
    assert result.trials[0].blocked_envelopes == ("base",)
    assert not result.proposed_order
    assert "not a proof" in result.termination_reason


def test_missing_obstacle_bounds_prevents_false_clearance():
    req = request()
    req = req.validated_replace(envelopes=[req.envelopes[0].validated_replace(bounds=None, unresolved_reason="No bounds supplied"), req.envelopes[1]])
    result = proposal.propose_sequence(req)
    assert result.termination == "needs_information" and not result.trials
    assert result.unresolved_core == ("motor",)


@pytest.mark.parametrize("change", ["missing_occurrence", "overlapping_units", "unknown_unit", "missing_base_evidence", "frame", "settings", "direction", "missing_bound_reason"])
def test_invalid_or_stale_inputs_are_explicitly_rejected(change):
    req = request()
    changes = {
        "missing_occurrence": dict(envelopes=req.envelopes[:1]),
        "overlapping_units": dict(units=[req.units[0], req.units[1].validated_replace(occurrence_ids=["base", "motor"])]),
        "unknown_unit": dict(fixed_base_units=["ghost"]),
        "missing_base_evidence": dict(base_evidence=[]),
        "frame": dict(frame_id="unknown-frame"),
        "settings": dict(settings=settings(**{"search.max_expansions": 1})),
        "direction": dict(directions=["+z", "+z"]),
        "missing_bound_reason": dict(envelopes=[dict(occurrence_id="base", bounds=None, evidence=samples.ref("bounds")), req.envelopes[1]]),
    }
    with pytest.raises(ValueError): req.validated_replace(**changes[change])


def test_travel_and_time_must_be_resolved_instead_of_invented():
    snapshot = resolve_settings(dict(consumers=[dict(consumer_id="wi_auto")]))
    with pytest.raises(ValueError, match="explicit diagnostic setting"):
        request(snapshot)


def test_bounds_use_shared_unit_conversion_and_reject_invalid_dimensions():
    assert proposal.Bounds.from_coordinates((0, 0, 0), (1, 2, 3), unit="m").maximum == (1000, 2000, 3000)
    with pytest.raises(ValueError): proposal.Bounds.from_coordinates((0, 0, 0), (1, 2, 3), unit="kg")
    with pytest.raises(ValueError): proposal.Bounds(minimum=(1, 0, 0), maximum=(0, 0, 0))
    with pytest.raises(ValueError): proposal.Bounds(minimum=(float("nan"), 0, 0), maximum=(1, 1, 1))


def test_finite_input_that_overflows_translation_is_rejected():
    req = request(settings(**{"search.travel_bound": dict(value=1e305, unit="m", quantity_kind="length")}))
    huge = proposal.Bounds(minimum=(1e308, 0, 0), maximum=(1.1e308, 1, 1))
    with pytest.raises(ValueError, match="finite numerical"):
        req.validated_replace(envelopes=[req.envelopes[0], req.envelopes[1].validated_replace(bounds=huge)])


@pytest.mark.parametrize("travel", [0, 1])
def test_insufficient_travel_cannot_pretend_a_unit_left_the_scene(travel):
    req = request(settings(**{"search.travel_bound": dict(value=travel, unit="mm", quantity_kind="length")}),
                  directions=["+x"])
    result = proposal.propose_sequence(req)
    assert result.termination == "unresolved_core" and not result.removal_order
    assert result.trials[0].envelope_outcome == "travel_limited"


def test_trial_budget_retains_actual_partial_work():
    req = request(settings(**{"search.max_expansions": 1}), directions=["-z", "+z"])
    result = proposal.propose_sequence(req)
    assert result.termination == "budget_limited" and result.usage.trials == 1
    assert result.unresolved_core == ("motor",)


def test_pair_budget_preserves_checked_and_unchecked_scope():
    req = request(settings(**{"query.max_evaluations": 1}), directions=["-z", "+z"])
    result = proposal.propose_sequence(req)
    assert result.termination == "budget_limited"
    assert result.usage.envelope_pairs == 1
    assert result.trials[-1].envelope_outcome == "incomplete"
    assert not result.proposed_order and result.unresolved_core == ("motor",)


def test_budget_stop_preserves_a_partial_order_and_unresolved_core():
    req = request(settings(**{"search.max_expansions": 1}), fixed_base_units=[], base_evidence=[], directions=["-z"])
    result = proposal.propose_sequence(req)
    assert result.termination == "budget_limited"
    assert result.removal_order == result.proposed_order == ("base",)
    assert result.unresolved_core == ("motor",)


def test_cancellation_and_zero_time_budget_do_no_geometric_work():
    result = proposal.propose_sequence(request(), control=RunControl(cancelled=lambda: True))
    assert result.termination == "cancelled" and not result.trials
    req = request(settings(**{"search.time_budget": dict(value=0, unit="s", quantity_kind="duration")}))
    result = proposal.propose_sequence(req)
    assert result.termination == "budget_limited" and not result.trials


def test_elapsed_time_budget_stops_between_geometric_checks():
    ticks = iter(range(100))
    req = request(settings(**{"search.time_budget": dict(value=3, unit="s", quantity_kind="duration")}))
    result = proposal.propose_sequence(req, control=RunControl(clock=lambda: float(next(ticks))))
    assert result.termination == "budget_limited" and not result.proposed_order
    assert result.usage.envelope_pairs == 0


def test_supplied_group_is_only_an_independent_build_hypothesis():
    req = request(fixed_base_units=[], base_evidence=[], units=[dict(unit_id="motor-module", occurrence_ids=["base", "motor"],
        evidence=[samples.ref("unit-hypothesis")], assumption="Explore this group as rigid; unverified")])
    result = proposal.propose_sequence(req)
    assert result.proposed_order == ("motor-module",)
    assert result.independent_build_hypotheses == req.units
    assert result.independent_build_hypotheses[0].status == "hypothesis"


def test_required_solid_checks_cannot_fall_back_to_envelopes():
    req, capability = solids(request())
    result = proposal.propose_sequence(req)
    assert result.termination == "needs_information" and not result.proposed_order
    empty = proposal.MotionCapability(capability.implementation_revision, {}, capability.check)
    assert proposal.propose_sequence(req, motion=empty).termination == "needs_information"
    wrong_revision = proposal.MotionCapability("different-motion-policy", capability.geometry, capability.check)
    assert proposal.propose_sequence(req, motion=wrong_revision).termination == "needs_information"


@pytest.mark.parametrize("fault", ["source", "geometry", "identity"])
def test_solid_records_must_bind_current_occurrence_sources(fault):
    req, capability = solids(request())
    geometry = req.geometry[0]
    if fault == "source": geometry = geometry.validated_replace(source=geometry.source.validated_replace(revision="old"))
    if fault == "geometry": geometry = geometry.validated_replace(geometry_reference="other-solid")
    if fault == "identity": geometry = geometry.validated_replace(resource_id="unknown-occurrence")
    with pytest.raises(ValueError):
        req.validated_replace(geometry=[geometry, req.geometry[1]])


def test_native_resources_can_be_shared_without_confusing_occurrence_identity():
    req, capability = solids(request())
    model = req.model.validated_replace(inputs=req.model.inputs.validated_replace(occurrences=[
        o.validated_replace(geometry_reference="solid:shared") for o in req.model.inputs.occurrences]))
    geometry = req.geometry[0].validated_replace(resource_id="native-shared-resource", geometry_reference="solid:shared")
    req = req.validated_replace(model=model, geometry=[geometry], occurrence_solids=[
        dict(occurrence_id=o, resource_id=geometry.resource_id) for o in ("base", "motor")])
    def check(query, handles, control):
        assert query.model == model
        assert len(query.occurrence_solids) == 2 and len(handles) == len(query.geometry) == 1
        assert query.moving_occurrences == ("motor",) and query.obstacle_occurrences == ("base",)
        return receipt(query)
    capability = proposal.MotionCapability("test-motion-1", {geometry.resource_id: object()}, check)
    result = proposal.propose_sequence(req, motion=capability)
    assert result.termination == "completed"


@pytest.mark.parametrize("outcome,coverage,expected", [("clear", "full_requested_scope", True), ("clear", "partial", False),
    ("collision", "full_requested_scope", False), ("unresolved", "partial", False)])
def test_solid_findings_keep_their_exact_scope(outcome, coverage, expected):
    req, capability = solids(request(), lambda query, handles, control: receipt(query, outcome=outcome, coverage=coverage))
    result = proposal.propose_sequence(req, motion=capability)
    assert bool(result.proposed_order) == expected
    assert result.trials[0].motion_receipt.coverage == coverage
    assert result.usage.motion_calls == result.usage.solid_evaluations_reported == 1
    assert result.trials[0].motion_query.state == result.trials[0].state.as_reference()


def test_scoped_solids_can_resolve_an_overlapping_envelope_hypothesis():
    req = request()
    req = req.validated_replace(envelopes=[req.envelopes[0], req.envelopes[1].validated_replace(bounds=proposal.Bounds(minimum=(5, 0, 5), maximum=(15, 10, 15)))])
    req, capability = solids(req)
    result = proposal.propose_sequence(req, motion=capability)
    assert result.trials[0].envelope_outcome == "blocked"
    assert result.proposed_order == ("motor",) and result.physical_validation == "not_assessed"


@pytest.mark.parametrize("fault", ["query", "budget", "exception", "evidence", "failed"])
def test_bad_or_failed_motion_receipts_never_promote_a_proposal(fault):
    def check(query, handles, control):
        if fault == "exception": raise RuntimeError("Native owner unavailable")
        changes = {"query": dict(query=samples.ref("other-state-query")), "budget": dict(evaluations=query.max_evaluations+1),
            "evidence": dict(evidence=[]), "failed": dict(outcome="failed")}
        return receipt(query, **changes[fault])
    req, capability = solids(request(), check)
    result = proposal.propose_sequence(req, motion=capability)
    assert result.termination == "failed" and not result.proposed_order
    assert result.usage.motion_calls == 1


def test_solid_budget_is_a_total_not_reset_per_trial():
    req = request(settings(**{"solver.max_evaluations": 1}), directions=["-z", "+z"])
    req, capability = solids(req, lambda query, handles, control: receipt(query, outcome="collision"))
    result = proposal.propose_sequence(req, motion=capability)
    assert result.termination == "budget_limited"
    assert result.usage.solid_evaluations_reported == result.usage.motion_calls == 1
    assert result.trials[-1].motion_receipt is None


def test_stop_after_motion_preserves_checked_work_and_native_scope():
    cancelled = []
    def check(query, handles, control):
        cancelled.append(True)
        return receipt(query)
    req, capability = solids(request(), check)
    result = proposal.propose_sequence(req, motion=capability, control=RunControl(cancelled=lambda: bool(cancelled)))
    assert result.termination == "cancelled" and result.proposed_order == ("motor",)
    assert result.trials[0].motion_receipt.outcome == "clear"


@pytest.mark.parametrize("change", ["order", "usage", "limit", "receipt", "claim"])
def test_serialized_results_reject_fabricated_scope(change):
    req, capability = solids(request())
    result = proposal.propose_sequence(req, motion=capability)
    updates = {"order": dict(proposed_order=["ghost"]), "usage": dict(usage=result.usage.validated_replace(envelope_pairs=0)),
        "limit": dict(limitations=[]), "receipt": dict(trials=[result.trials[0].validated_replace(
            motion_receipt=result.trials[0].motion_receipt.validated_replace(query=samples.ref("another-query")))]),
        "claim": dict(physical_validation="passed")}
    with pytest.raises(ValueError): result.validated_replace(**updates[change])


def mapping_case(monkeypatch):
    req = request()
    monkeypatch.setattr(samples, "model", lambda: req.model)
    monkeypatch.setattr(samples, "context", lambda: req.context)
    catalogue = samples.catalogue()
    result = proposal.propose_sequence(req)
    mapping = proposal.CanonicalProposalMapping(record_id="catalogue-owner-mapping", revision="1", proposal=result.as_reference(),
        catalogue=catalogue.as_reference(), owner_validation=samples.ref("mapping-owner-report"),
        units=[dict(unit_id="motor", occurrences=["motor"], actions=[catalogue.actions[0].as_reference()])])
    return req, catalogue, result, mapping


def test_explicit_mapping_preserves_all_remaining_planning_gates(monkeypatch):
    req, catalogue, result, mapping = mapping_case(monkeypatch)
    handoff = proposal.map_to_catalogue(result, req, catalogue, mapping)
    assert handoff.classification == "unvalidated_action_candidates"
    assert handoff.required_gates == ("wi_state", "wi_execution", "wi_sequence", "wi_review")
    assert not handoff.release_authorized
    with pytest.raises(ValueError, match="planning gates"):
        handoff.validated_replace(required_gates=[])
    with pytest.raises(ValueError, match="references differ"):
        handoff.validated_replace(proposal=samples.ref("substituted-proposal"))


@pytest.mark.parametrize("fault", ["missing", "stale_proposal", "stale_catalogue", "occurrences", "action", "current_request"])
def test_missing_stale_or_incorrect_canonical_mappings_are_rejected(monkeypatch, fault):
    req, catalogue, result, mapping = mapping_case(monkeypatch)
    if fault == "missing": mapping = mapping.validated_replace(units=[])
    if fault == "stale_proposal": mapping = mapping.validated_replace(proposal=samples.ref("stale-proposal"))
    if fault == "stale_catalogue": mapping = mapping.validated_replace(catalogue=samples.ref("stale-catalogue"))
    if fault == "occurrences": mapping = mapping.validated_replace(units=[mapping.units[0].validated_replace(occurrences=["base"])])
    if fault == "action": mapping = mapping.validated_replace(units=[mapping.units[0].validated_replace(actions=[samples.ref("unknown-action")])])
    if fault == "current_request": req = req.validated_replace(revision="2")
    with pytest.raises(ValueError): proposal.map_to_catalogue(result, req, catalogue, mapping)


def test_progress_reports_actual_trials_and_final_result():
    events = []
    result = proposal.propose_sequence(request(), emit=lambda *args: events.append(args))
    assert [e[0] for e in events] == ["started", "progress", "finished"]
    assert events[1][1] == result.trials[0].as_reference()
    assert events[-1][1] == result.as_reference()


def cad_request(invocation):
    call = invocation.call
    model = call.planning_model
    connections = next(d for d in call.dependencies if d.owner_id == "wi_interfaces")
    return proposal.ProposalRequest(record_id="cad-proposal-request", revision="1", context=call.context, model=model,
        frame_id="world", settings=call.settings, directions=["+z"],
        envelopes=[dict(occurrence_id=o, bounds=dict(minimum=(0, 0, z), maximum=(10, 10, z+10)), evidence=model.as_reference())
                   for o, z in (("base", 0), ("motor", 10))],
        units=[dict(unit_id=o, occurrence_ids=[o], evidence=[model.as_reference()], assumption="Unverified single-occurrence unit") for o in ("base", "motor")],
        interfaces=[connections.as_reference()])


@pytest.mark.parametrize("fault", [None, "interfaces", "unit_evidence", "base_evidence", "model", "native_handles"])
def test_cad_binding_uses_existing_coordinator_and_run_journal(tmp_path, monkeypatch, fault):
    import test_wi_cad_entry as cad_tests
    from work_instruction import cad_entry as cad
    case = cad_tests.Case(tmp_path, monkeypatch, cad_tests.config("diagnostic_proposal"))
    # The source adapter explicitly supplies common-frame bounds; no CAD parser is fabricated.
    snapshots = settings().request
    updated = case.request.settings
    case.request = case.request.validated_replace(settings=updated.validated_replace(
        project_source=snapshots.project_source, overrides=snapshots.overrides))
    # Rebuild the fixture with the resolved policy through its public parent objects.
    case.settings = resolve_settings(case.request.settings)
    case.context = cad_tests.plan._context(case.request, case.settings)
    case.bom_result = case.bom_result.validated_replace(context=case.context)
    case.shared = tuple(r.validated_replace(context=case.context) for r in case.shared)
    case.leaves.request = case.request
    # A fresh parent run is required when the effective settings change.
    from datetime import datetime, timezone
    from run_records import RunManifest, RunStore
    case.request = case.request.validated_replace(instruction=case.request.instruction.validated_replace(run_id="proposal-run"))
    case.context = cad_tests.plan._context(case.request, case.settings)
    case.bom_result = case.bom_result.validated_replace(context=case.context)
    case.shared = tuple(r.validated_replace(context=case.context) for r in case.shared)
    case.leaves.request = case.request
    case.store = RunStore(case.request.instruction.output.destination)
    case.store.create_run(RunManifest(run_id="proposal-run", invocation_id="proposal-test", created_at=datetime.now(timezone.utc),
        context=case.context, effective_settings=cad_tests.plan.record_reference(case.settings, "effective-settings", case.settings.schema_version),
        code_revision="test", schema_versions=[dict(component="proposal", version=proposal.VERSION)], requested_profile="diagnostic"))
    def build(invocation):
        call = invocation.call
        model = call.planning_model
        request = cad_request(invocation)
        if fault == "interfaces": request = request.validated_replace(interfaces=[samples.ref("stale-interfaces")])
        if fault == "unit_evidence": request = request.validated_replace(units=[request.units[0].validated_replace(evidence=[samples.ref("stale-unit-report")]), request.units[1]])
        if fault == "base_evidence": request = request.validated_replace(fixed_base_units=["base"], base_evidence=[samples.ref("stale-base-report")])
        if fault == "model": request = request.validated_replace(model=model.validated_replace(revision="different"))
        if fault == "native_handles":
            scene = next(d for d in call.dependencies if d.owner_id == "wi_scene")
            request = request.validated_replace(motion_policy="require_scoped_solids", motion_implementation="test-motion-1", geometry=scene.geometry,
                occurrence_solids=[dict(occurrence_id=o, resource_id=o) for o in ("base", "motor")])
        return request
    capability = proposal.MotionCapability("test-motion-1", {o: object() for o in ("base", "motor")},
        lambda query, handles, control: receipt(query)) if fault == "native_handles" else None
    case.leaves.bindings["wi_auto"] = proposal.bind_cad_proposals(build, input_adapter_revision="source-bounds-adapter-1", motion=capability)
    prepared = case.run()
    response = case.run("plan", prepared)
    if fault:
        assert response.result.outcome == "failed"
        stage = next(s for s in cad_tests.report(response).stages if s.stage_id == "diagnostic_proposal")
        assert stage.result is None and stage.issues
        return
    assert response.result.outcome == "succeeded", cad_tests.report(response).findings
    assert response.result.candidate is None and response.result.search is None
    stage = next(s for s in cad_tests.report(response).stages if s.stage_id == "diagnostic_proposal")
    result = proposal.ProposalResult.model_validate_json(stage.result.payloads[0].data_json)
    assert result.proposed_order == ("base", "motor")
    events = [e.event for e in case.store.read_report("proposal-run").events if e.event.stage_id == "cad:diagnostic_proposal:engine"]
    assert events[0].kind == "stage_started" and events[-1].kind == "stage_finished"
    assert events[-1].outcome == "succeeded" and result.as_reference() in events[-1].related_records


def test_partial_mapping_retains_unresolved_core_for_later_planning(monkeypatch):
    req = request(settings(**{"search.max_expansions": 1}), fixed_base_units=[], base_evidence=[], directions=["-z"])
    monkeypatch.setattr(samples, "model", lambda: req.model)
    monkeypatch.setattr(samples, "context", lambda: req.context)
    action = samples.action("base-placement", kind="position").validated_replace(
        occurrences=[dict(occurrence_id="base", role="introduced")], joint_ids=[])
    catalogue = samples.catalogue().validated_replace(actions=[action])
    result = proposal.propose_sequence(req)
    mapping = proposal.CanonicalProposalMapping(record_id="partial-mapping", revision="1", proposal=result.as_reference(),
        catalogue=catalogue.as_reference(), owner_validation=samples.ref("mapping-owner-report"),
        units=[dict(unit_id="base", occurrences=["base"], actions=[action.as_reference()])])
    handoff = proposal.map_to_catalogue(result, req, catalogue, mapping)
    assert handoff.unresolved_core == ("motor",) and not handoff.release_authorized


def test_real_workflow_cannot_promote_diagnostic_order_to_instructions(tmp_path, monkeypatch):
    import test_wi_cad_entry as cad_tests
    from work_instruction import cad_entry as cad, plan
    config = cad_tests.config("diagnostic_proposal")
    request = cad_tests.workflow_tests.request(tmp_path, "cad_bom", profile="diagnostic", publish=False)
    policy = settings().request
    request = request.validated_replace(evidence=[config.as_reference()], settings=request.settings.validated_replace(
        project_source=policy.project_source, overrides=policy.overrides,
        consumers=[dict(consumer_id=c) for c in cad_tests.get_args(cad_tests.ConsumerId)]))
    parents = cad_tests.workflow_tests.Owners(monkeypatch)
    leaves = cad_tests.LeafOwners(monkeypatch, request, config)
    leaves.bindings["wi_auto"] = proposal.bind_cad_proposals(cad_request, input_adapter_revision="source-bounds-adapter-1")
    parents.bindings["wi_cad_entry"] = cad.AssemblyPlanningCoordinator(config, leaves.services).bind()
    result = plan.plan_instructions(request, services=parents.services)
    assert result.output_scope.command_outcome == "succeeded", result.issues
    assert result.output_scope.produced_profile == "diagnostic"
    assert result.output_scope.engineering_completeness == "incomplete"
    assert result.best_candidate is None and result.package is None
    assert not any(c.owner_id in {"wi_review", "wi_output", "wi_adapter"} for c in parents.calls)
    stage = next(s for s in result.stages if s.owner_id == "wi_cad_entry" and s.operation == "plan")
    report = cad.CadReport.model_validate_json(next(p.data_json for p in stage.result.payloads if p.owner_schema == cad.VERSION))
    assert next(s for s in report.stages if s.stage_id == "diagnostic_proposal").result.payloads[0].owner_schema == proposal.VERSION


def test_exported_diagnostic_schemas_and_example_match_the_program():
    root = Path(proposal.__file__).resolve().parents[1]
    index = json.loads((root / "docs/DIAGNOSTIC_CAD_SEQUENCE_PROPOSALS_INDEX.json").read_text(encoding="utf-8"))
    assert index["name"] == "Diagnostic CAD sequence proposals"
    for item in index["schemas"]:
        assert json.loads((root / item["path"]).read_text(encoding="utf-8")) == getattr(proposal, item["class_name"]).model_json_schema()
    for item in index["examples"]:
        obj = getattr(proposal, item["class_name"]).model_validate_json((root / item["path"]).read_bytes())
        if isinstance(obj, proposal.ProposalRequest):
            result = proposal.propose_sequence(obj)
            assert result.termination == "completed" and not result.release_authorized
