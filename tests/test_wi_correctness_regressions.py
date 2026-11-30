"""Focused regressions for the three reviewed correctness gaps."""
from dataclasses import replace

import pytest

import test_wi_complete_contracts as samples
import test_wi_workflow as fixtures
from run_records import CheckpointReference
from work_instruction import plan


@pytest.mark.parametrize("due_stage", ["content", "execution"])
def test_blocked_owner_requirement_survives_final_gate(tmp_path, monkeypatch, due_stage):
    owners = fixtures.Owners(monkeypatch)
    required = fixtures.requirement("execution", "required").validated_replace(
        owner_id="ops_context", due_stage=due_stage, requirement_id="owner-condition")
    owners.changes["ops_context"] = lambda call, response: plan.OwnerResponse(
        response.result.validated_replace(outcome="needs_information", context_ready=False, requirements=[required]))
    result = plan.plan_instructions(fixtures.request(tmp_path, "manual_worksheet", publish=False), services=owners.services)
    assert plan.record_reference(required, required.requirement_id, required.revision) in result.gate_report.requirements
    assert result.output_scope.open_execution_requirement_ids == (required.requirement_id,)
    assert result.output_scope.requested_completion == ("blocked" if due_stage == "content" else "complete")


@pytest.mark.parametrize("kind", ["joint", "occurrence", "group", "action"])
def test_candidate_rejects_unknown_canonical_goal(kind):
    catalogue = samples.catalogue()
    goal = samples.target(kind, "missing-canonical-id")
    candidate = samples.candidate(catalogue).validated_replace(required_goals=[goal], achieved_goals=[goal])
    with pytest.raises(ValueError, match="goal"):
        candidate.assert_catalogue(catalogue)


def test_candidate_accepts_known_goals_and_preserves_external_owner_scope():
    catalogue = samples.catalogue()
    goals = [samples.target(kind, identity) for kind, identity in (
        ("joint", "J1"), ("occurrence", "motor"), ("group", "unit"), ("action", "inspect"), ("tool", "owner-tool"))]
    samples.candidate(catalogue).validated_replace(required_goals=goals, achieved_goals=goals).assert_catalogue(catalogue)


def test_partial_candidate_also_rejects_unknown_required_goal():
    catalogue = samples.catalogue()
    candidate = samples.candidate(catalogue).validated_replace(completion="partial",
        required_goals=[samples.target("joint", "missing-joint")], achieved_goals=[])
    with pytest.raises(ValueError, match="goal"):
        candidate.assert_catalogue(catalogue)


def search_continuation(tmp_path, monkeypatch):
    owners = fixtures.Owners(monkeypatch)
    def save(call, response):
        checkpoint = CheckpointReference(kind="search", owner_id="wi_sequence",
            checkpoint=response.result.search.checkpoint.as_reference(),
            owner_validation=samples.ref("checkpoint-validation"), context=call.context)
        return plan.OwnerResponse(response.result.validated_replace(checkpoint=checkpoint))
    owners.changes["wi_sequence"] = save
    request = fixtures.request(tmp_path, "prepared_search", publish=False)
    first = plan.plan_instructions(request, services=owners.services)
    checkpoint = next(s.result.checkpoint for s in first.stages if s.owner_id == "wi_sequence" and s.result)
    owners.changes.pop("wi_sequence")
    owners.bindings["wi_sequence"] = replace(owners.bindings["wi_sequence"], validate_resume=lambda saved, call: saved)
    return owners, request, plan.Continuation(previous=first, resume=checkpoint)


def test_resume_cannot_be_satisfied_by_reusing_previous_success(tmp_path, monkeypatch):
    owners, request, continuation = search_continuation(tmp_path, monkeypatch)
    reused = []
    def reuse(old, call):
        reused.append(call)
        return plan.OwnerResponse(old.validated_replace(call=call.as_reference(), context=call.context))
    owners.bindings["wi_sequence"] = replace(owners.bindings["wi_sequence"], approve_reuse=reuse)
    before = sum(c.owner_id == "wi_sequence" for c in owners.calls)
    result = plan.plan_instructions(request, services=owners.services, continuation=continuation)
    assert not reused
    assert sum(c.owner_id == "wi_sequence" for c in owners.calls) == before + 1
    # Merely calling the owner is also insufficient without consumption confirmation.
    assert result.output_scope.requested_completion == "blocked"
    assert any(i.code == "resume_not_consumed" for i in result.issues)
    assert not any(s.owner_id == "wi_review" and s.result for s in result.stages)


@pytest.mark.parametrize("outcome", ["succeeded", "budget_limited"])
def test_resume_callback_without_consumption_blocks_downstream(tmp_path, monkeypatch, outcome):
    owners, request, continuation = search_continuation(tmp_path, monkeypatch)
    if outcome == "budget_limited":
        owners.changes["wi_sequence"] = lambda call, response: plan.OwnerResponse(response.result.validated_replace(
            outcome=outcome, search=response.result.search.validated_replace(termination=outcome)))
    result = plan.plan_instructions(request, services=owners.services, continuation=continuation)
    assert result.output_scope.requested_completion == "blocked"
    assert any(i.code == "resume_not_consumed" for i in result.issues)
    stage = next(s for s in result.stages if s.owner_id == "wi_sequence")
    assert stage.result.outcome == outcome  # Preserve the owner's native outcome.
    assert stage.outcome == ("needs_information" if outcome == "succeeded" else outcome)
    assert not any(s.owner_id == "wi_review" and s.result for s in result.stages)


def test_resume_can_refresh_context_before_confirming_consumption(tmp_path, monkeypatch):
    owners, request, continuation = search_continuation(tmp_path, monkeypatch)
    attempts = []
    def refresh_then_consume(call, response):
        attempts.append(call)
        if len(attempts) == 1:
            return plan.OwnerResponse(response.result.validated_replace(context_needs=[dict(owner_id="handling_context",
                reason="Refresh fixture context before restoring checkpoint", dependencies=[response.result.catalogue.as_reference()])]))
        assert any(d.operation == "state_context" for d in call.dependencies)
        return plan.OwnerResponse(response.result.validated_replace(consumed_resume=call.resume))
    owners.changes["wi_sequence"] = refresh_then_consume
    result = plan.plan_instructions(request, services=owners.services, continuation=continuation)
    assert result.output_scope.requested_completion == "complete", result.issues
    assert len(attempts) == 2 and all(c.resume for c in attempts)
    assert not any(i.code == "resume_not_approved" for i in result.issues)


@pytest.mark.parametrize("outcome", ["succeeded", "cancelled", "budget_limited"])
def test_confirmed_resume_preserves_owner_execution_outcome(tmp_path, monkeypatch, outcome):
    owners, request, continuation = search_continuation(tmp_path, monkeypatch)
    def consumed(call, response):
        search = response.result.search
        if outcome != "succeeded":
            search = search.validated_replace(termination=outcome)
        return plan.OwnerResponse(response.result.validated_replace(consumed_resume=call.resume, outcome=outcome, search=search))
    owners.changes["wi_sequence"] = consumed
    result = plan.plan_instructions(request, services=owners.services, continuation=continuation)
    assert not any(i.code in {"resume_not_consumed", "resume_not_approved"} for i in result.issues)
    assert result.output_scope.command_outcome == outcome
    assert result.output_scope.requested_completion == ("complete" if outcome == "succeeded" else "blocked")
    assert result.best_candidate.completion == "complete_candidate"
    stage = next(s for s in result.stages if s.owner_id == "wi_sequence")
    assert stage.result.consumed_resume == continuation.resume


@pytest.mark.parametrize("field,value", [
    ("checkpoint", samples.ref("different-checkpoint")),
    ("owner_validation", samples.ref("different-approval")),
    ("owner_id", "wi_execution"),
])
def test_resume_confirmation_cannot_substitute_checkpoint_approval_or_owner(tmp_path, monkeypatch, field, value):
    owners, request, continuation = search_continuation(tmp_path, monkeypatch)
    owners.changes["wi_sequence"] = lambda call, response: plan.OwnerResponse(response.result.validated_replace(
        consumed_resume=call.resume.validated_replace(**{field: value})))
    result = plan.plan_instructions(request, services=owners.services, continuation=continuation)
    assert result.output_scope.requested_completion == "blocked"
    assert any(i.code == "owner_contract_or_runtime_failure" and i.owner_id == "wi_sequence" for i in result.issues)
    assert not any(s.owner_id == "wi_review" and s.result for s in result.stages)


def test_unsolicited_resume_confirmation_is_rejected(tmp_path, monkeypatch):
    owners = fixtures.Owners(monkeypatch)
    def unsolicited(call, response):
        checkpoint = CheckpointReference(kind="search", owner_id="wi_sequence",
            checkpoint=response.result.search.checkpoint.as_reference(),
            owner_validation=samples.ref("unrequested-approval"), context=call.context)
        return plan.OwnerResponse(response.result.validated_replace(consumed_resume=checkpoint))
    owners.changes["wi_sequence"] = unsolicited
    result = plan.plan_instructions(fixtures.request(tmp_path, "prepared_search", publish=False), services=owners.services)
    assert result.output_scope.requested_completion == "blocked"
    assert any("exact approved checkpoint" in i.message for i in result.issues)


@pytest.mark.parametrize("consumed", [False, True])
def test_real_cad_coordinator_forwards_consumption_only_after_planning(tmp_path, monkeypatch, consumed):
    import test_wi_cad_entry as cad_tests
    from work_instruction import cad_entry as cad

    config = cad_tests.config()
    request = fixtures.request(tmp_path, "cad_bom", publish=False)
    request = request.validated_replace(evidence=[config.as_reference()],
        settings=request.settings.validated_replace(consumers=[dict(consumer_id=c) for c in cad_tests.get_args(cad_tests.ConsumerId)]))
    parents = fixtures.Owners(monkeypatch)
    leaves = cad_tests.LeafOwners(monkeypatch, request, config)
    for owner in ("wi_search_bridge", "wi_sequence"):
        leaves.bindings[owner] = replace(leaves.bindings[owner], validate_resume=lambda saved, call: saved)
    def search(invocation, response):
        call = invocation.call
        checkpoint = CheckpointReference(kind="search", owner_id="wi_sequence",
            checkpoint=response.result.search.checkpoint.as_reference(),
            owner_validation=samples.ref("saved-search-validation"), context=call.context)
        receipt = cad.CadResumeReceipt(record_id=f"resume:{call.record_id}", revision="1", checkpoint=call.resume,
            status="consumed" if consumed else "not_consumed", reason="Original search owner execution status",
            evidence=[samples.ref("resume-evidence")]) if call.resume else None
        return cad.CadOwnerResponse(response.result.validated_replace(checkpoint=checkpoint, resume_receipt=receipt))
    leaves.changes["search"] = search
    parents.bindings["wi_cad_entry"] = cad.AssemblyPlanningCoordinator(config, leaves.services).bind()
    first = plan.plan_instructions(request, services=parents.services)
    assert first.output_scope.requested_completion == "complete", first.issues
    checkpoint = next(s.result.checkpoint for s in first.stages if s.owner_id == "wi_cad_entry" and s.operation == "plan")
    second = plan.plan_instructions(request, services=parents.services,
        continuation=plan.Continuation(previous=first, resume=checkpoint))
    assert second.output_scope.requested_completion == ("complete" if consumed else "blocked"), second.issues
    stages = {s.operation: s for s in second.stages if s.owner_id == "wi_cad_entry"}
    assert stages["prepare"].result.consumed_resume is None
    assert stages["plan"].result.consumed_resume == (checkpoint if consumed else None)
    assert any(i.code == "resume_not_consumed" for i in second.issues) == (not consumed)
