"""Regressions for bounds-evidence freshness and interrupted motion checks."""
from datetime import datetime, timezone

import pytest

import test_wi_cad_entry as cad_tests
import test_wi_cad_sequence_proposal as fixtures
from run_records import RunManifest
from work_instruction import cad_entry as cad, cad_sequence_proposal as proposal, plan
from work_instruction.planning_settings import resolve_settings


def case_with_policy(tmp_path, monkeypatch):
    case = cad_tests.Case(tmp_path, monkeypatch, cad_tests.config("diagnostic_proposal"))
    policy = fixtures.settings().request
    case.request = case.request.validated_replace(
        instruction=case.request.instruction.validated_replace(run_id="proposal-regression"),
        settings=case.request.settings.validated_replace(project_source=policy.project_source, overrides=policy.overrides))
    case.settings = resolve_settings(case.request.settings)
    case.context = plan._context(case.request, case.settings)
    case.bom_result = case.bom_result.validated_replace(context=case.context)
    case.shared = tuple(r.validated_replace(context=case.context) for r in case.shared)
    case.leaves.request = case.request
    case.store.create_run(RunManifest(run_id=case.request.instruction.run_id, invocation_id="proposal-regression",
        created_at=datetime.now(timezone.utc), context=case.context,
        effective_settings=plan.record_reference(case.settings, "effective-settings", case.settings.schema_version),
        code_revision="test", schema_versions=[dict(component="proposal", version=proposal.VERSION)], requested_profile="diagnostic"))
    return case


def engine_events(case):
    return [e.event for e in case.store.read_report(case.request.instruction.run_id).events
            if e.event.stage_id == "cad:diagnostic_proposal:engine"]


@pytest.mark.parametrize("fault", ["unrelated", "revision", "hash", "other_owner", "policy"])
def test_bounds_evidence_must_match_current_scene_owner_records(tmp_path, monkeypatch, fault):
    case = case_with_policy(tmp_path, monkeypatch)
    def build(invocation):
        req = fixtures.cad_request(invocation)
        current = req.envelopes[0].evidence
        evidence = {
            "unrelated": fixtures.samples.ref("unrelated-bounds-report"),
            "revision": current.validated_replace(revision="obsolete"),
            "hash": current.validated_replace(record_sha256="f" * 64),
            "other_owner": req.interfaces[0],
            "policy": invocation.call.configuration.as_reference(),
        }[fault]
        return req.validated_replace(envelopes=[req.envelopes[0].validated_replace(evidence=evidence), req.envelopes[1]])
    case.leaves.bindings["wi_auto"] = proposal.bind_cad_proposals(build, input_adapter_revision="bounds-regression-1")
    prepared = case.run()
    response = case.run("plan", prepared)
    stage = next(s for s in cad_tests.report(response).stages if s.stage_id == "diagnostic_proposal")
    assert stage.outcome == "failed" and stage.result is None
    assert any("bounds evidence" in issue.message.lower() for issue in stage.issues)
    assert not engine_events(case)  # Reject stale provenance before geometric work.


@pytest.mark.parametrize("source", ["model", "scene_result", "scene_payload"])
def test_current_scene_bounds_evidence_remains_accepted(tmp_path, monkeypatch, source):
    case = case_with_policy(tmp_path, monkeypatch)
    case.leaves.changes["scene"] = lambda inv, response: cad.CadOwnerResponse(
        response.result.validated_replace(payloads=[cad_tests.payload("current-bounds-report", "test-bounds/1")]), response.geometry)
    def build(invocation):
        req = fixtures.cad_request(invocation)
        scene = next(d for d in invocation.call.dependencies if d.owner_id == "wi_scene")
        reference = {"model": req.model.as_reference(), "scene_result": scene.as_reference(),
                     "scene_payload": scene.payloads[0].as_reference()}[source]
        return req.validated_replace(envelopes=[e.validated_replace(evidence=reference) for e in req.envelopes])
    case.leaves.bindings["wi_auto"] = proposal.bind_cad_proposals(build, input_adapter_revision="bounds-regression-1")
    prepared = case.run()
    response = case.run("plan", prepared)
    assert response.result.outcome == "succeeded", cad_tests.report(response).findings
    assert engine_events(case)[-1].outcome == "succeeded"


@pytest.mark.parametrize("interrupt_call", [1, 2])
def test_native_interrupt_returns_partial_result_and_finished_event(interrupt_call):
    calls, events = [], []
    def check(query, handles, control):
        calls.append(query)
        if len(calls) == interrupt_call:
            raise KeyboardInterrupt("Interrupt from the native motion owner")
        return fixtures.receipt(query)
    req, capability = fixtures.solids(fixtures.request(fixed_base_units=[], base_evidence=[], directions=["-z"]), check)
    try:
        result = proposal.propose_sequence(req, motion=capability, emit=lambda *args: events.append(args))
    except KeyboardInterrupt:
        pytest.fail("Motion interruption must return cancelled scope instead of losing the partial result")
    assert result.termination == "cancelled"
    assert result.proposed_order == (() if interrupt_call == 1 else ("base",))
    assert result.unresolved_core == (("base", "motor") if interrupt_call == 1 else ("motor",))
    assert len(result.trials) == result.usage.motion_calls == interrupt_call
    assert result.usage.solid_evaluations_reported == interrupt_call - 1
    assert result.trials[-1].motion_query is not None and result.trials[-1].motion_receipt is None
    assert "unknown" in result.termination_reason.lower()
    assert "no receipt" in events[-2][2]
    assert events[-1] == ("finished", result.as_reference(), "cancelled")
    assert proposal.ProposalResult.model_validate_json(result.model_dump_json()) == result


def test_cad_handoff_retains_interrupted_proposal_and_terminal_run_event(tmp_path, monkeypatch):
    case = case_with_policy(tmp_path, monkeypatch)
    calls = []
    def check(query, handles, control):
        calls.append(query)
        if len(calls) == 2: raise KeyboardInterrupt("Native check interrupted")
        return fixtures.receipt(query)
    def build(invocation):
        req = fixtures.cad_request(invocation)
        scene = next(d for d in invocation.call.dependencies if d.owner_id == "wi_scene")
        return req.validated_replace(directions=["-z"], motion_policy="require_scoped_solids",
            motion_implementation="interrupt-test-motion-1", geometry=scene.geometry,
            occurrence_solids=[dict(occurrence_id=o, resource_id=o) for o in ("base", "motor")])
    capability = proposal.MotionCapability("interrupt-test-motion-1", case.leaves.handles, check)
    case.leaves.bindings["wi_auto"] = proposal.bind_cad_proposals(build, input_adapter_revision="interrupt-adapter-1", motion=capability)
    prepared = case.run()
    response = case.run("plan", prepared)
    assert response.result.outcome == "cancelled"
    stage = next(s for s in cad_tests.report(response).stages if s.stage_id == "diagnostic_proposal")
    assert stage.result is not None, "Interruption discarded the diagnostic owner's partial output"
    result = proposal.ProposalResult.model_validate_json(stage.result.payloads[0].data_json)
    assert result.termination == "cancelled" and result.proposed_order == ("base",)
    assert result.unresolved_core == ("motor",) and result.usage.solid_evaluations_reported == 1
    assert stage.result.candidate is None and stage.result.validation_bundles == ()
    events = engine_events(case)
    assert len([e for e in events if e.kind == "stage_finished"]) == 1
    assert events[-1].outcome == "cancelled" and result.as_reference() in events[-1].related_records
