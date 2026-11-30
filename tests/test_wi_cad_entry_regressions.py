"""Regression coverage for the four CAD coordinator review findings."""
from dataclasses import replace

import pytest

import test_wi_cad_entry as t
from work_instruction import cad_entry as cad, plan
from run_records import CheckpointReference


def assessment(requirement, outcome="satisfied", **changes):
    return plan.RequirementAssessment(
        requirement=plan.record_reference(requirement, requirement.requirement_id, requirement.revision),
        owner_id=requirement.owner_id, outcome=outcome,
        report=t.samples.ref(f"owner-verdict-{outcome}")).validated_replace(**changes)


def install_resume(case):
    checkpoint = CheckpointReference(kind="search", owner_id="wi_sequence",
        checkpoint=t.samples.ref("saved-checkpoint"),
        owner_validation=t.samples.ref("saved-check"), context=case.context)
    for owner in ("wi_search_bridge", "wi_sequence"):
        case.leaves.bindings[owner] = replace(case.leaves.bindings[owner],
            validate_resume=lambda saved, call: saved)
    return checkpoint


def test_due_unsatisfied_requirement_blocks_its_dependents(tmp_path, monkeypatch):
    required = t.workflow_tests.requirement("planning", "supplied").validated_replace(
        owner_id="wi_base", due_stage="base")
    case = t.Case(tmp_path, monkeypatch, t.config("geometry_actions", "independent"), requirements=[required])
    case.leaves.changes["base"] = lambda inv, response: cad.CadOwnerResponse(
        response.result.validated_replace(requirement_assessments=[assessment(required, "unsatisfied")]))
    response = case.run()
    saved = t.report(response)
    assert response.result.outcome == "needs_information"
    assert saved.unresolved_planning_requirements == (required.requirement_id,)
    assert "geometry_actions" not in [inv.call.stage_id for inv in case.leaves.calls]
    assert "independent" in [inv.call.stage_id for inv in case.leaves.calls]
    base = next(stage for stage in saved.stages if stage.stage_id == "base")
    assert base.result.outcome == "succeeded"  # Preserve the owner's invocation status.
    assert base.outcome == "needs_information"


def test_incomplete_search_rejects_unrelated_initial_state(tmp_path, monkeypatch):
    case = t.Case(tmp_path, monkeypatch)
    prepared = case.run()
    def unrelated(inv, response):
        checkpoint = response.result.search.checkpoint.validated_replace(
            incumbent=None, initial_state=t.samples.ref("unrelated-initial-state"))
        search = response.result.search.validated_replace(
            checkpoint=checkpoint, quality="no_complete_candidate", termination="exhausted")
        return cad.CadOwnerResponse(response.result.validated_replace(
            search=search, candidate=None, validation_bundles=[]))
    case.leaves.changes["search"] = unrelated
    response = case.run("plan", prepared)
    assert response.result.outcome == "failed"
    assert response.result.search is None
    assert any("initial" in issue.message.lower() for issue in t.report(response).findings)


def test_resume_without_owner_confirmation_is_not_consumed(tmp_path, monkeypatch):
    case = t.Case(tmp_path, monkeypatch)
    checkpoint = install_resume(case)
    def not_loaded(inv, response):
        return cad.CadOwnerResponse(response.result.validated_replace(
            outcome="needs_information", search=None, candidate=None, validation_bundles=[],
            findings=[plan.WorkflowIssue(code="checkpoint_not_loaded", owner_id="wi_sequence",
                stage="search", message="Owner has not loaded or executed the checkpoint", blocking=True)]))
    case.leaves.changes["search"] = not_loaded
    prepared = case.run(resume=checkpoint)
    response = case.run("plan", prepared)
    assert response.result.outcome == "needs_information"
    assert t.report(response).resume_consumed is False


@pytest.mark.parametrize("state", ["supplied", "verified"])
@pytest.mark.parametrize("verdict", [None, "unresolved", "unsatisfied", "satisfied"])
def test_due_readiness_uses_current_owner_verdict(tmp_path, monkeypatch, state, verdict):
    required = t.workflow_tests.requirement("planning", state).validated_replace(owner_id="wi_base", due_stage="wi_base")
    case = t.Case(tmp_path, monkeypatch, t.config("base"), requirements=[required])
    if verdict:
        case.leaves.changes["base"] = lambda inv, r: cad.CadOwnerResponse(
            r.result.validated_replace(requirement_assessments=[assessment(required, verdict)]))
    response = case.run()
    assert response.result.outcome == ("succeeded" if verdict == "satisfied" else "needs_information")
    assert bool(t.report(response).unresolved_planning_requirements) == (verdict != "satisfied")
    events = case.store.read_report(case.request.instruction.run_id).events
    finished = next(e.event for e in events if e.event.stage_id == "cad:base" and e.event.kind == "stage_finished")
    assert finished.outcome == response.result.outcome


@pytest.mark.parametrize("defect", ["wrong_owner", "stale_requirement", "duplicate"])
def test_readiness_rejects_unbound_or_duplicate_verdicts(tmp_path, monkeypatch, defect):
    required = t.workflow_tests.requirement("planning", "supplied").validated_replace(owner_id="wi_base", due_stage="base")
    case = t.Case(tmp_path, monkeypatch, t.config("base"), requirements=[required])
    verdict = assessment(required)
    if defect == "wrong_owner": verdict = verdict.validated_replace(owner_id="wi_interfaces")
    if defect == "stale_requirement": verdict = verdict.validated_replace(requirement=t.samples.ref("old-requirement"))
    case.leaves.changes["base"] = lambda inv, r: cad.CadOwnerResponse(
        r.result.validated_replace(requirement_assessments=[verdict, verdict] if defect == "duplicate" else [verdict]))
    result = case.run()
    assert result.result.outcome == "failed"
    assert any("assessment" in issue.message.lower() for issue in t.report(result).findings)


@pytest.mark.parametrize("phase", ["execution", "both"])
def test_execution_obligations_remain_open_after_current_planning_verdict(tmp_path, monkeypatch, phase):
    required = t.workflow_tests.requirement(phase, "supplied").validated_replace(owner_id="wi_base", due_stage="base")
    case = t.Case(tmp_path, monkeypatch, t.config("base"), requirements=[required])
    case.leaves.changes["base"] = lambda inv, r: cad.CadOwnerResponse(
        r.result.validated_replace(requirement_assessments=[assessment(required, "satisfied" if phase == "both" else "unsatisfied")]))
    result = case.run()
    assert result.result.outcome == "succeeded"
    assert t.report(result).open_execution_requirements == (required.requirement_id,)


def update_model(call, model, **changes):
    update = cad.CadModelUpdate(record_id=f"update:{call.stage_id}", revision="1",
        base_model=call.planning_model.as_reference(),
        model=model.validated_replace(record_id=f"model:{call.stage_id}", revision="2"),
        evidence=[t.samples.ref(f"owner-evidence:{call.owner_id}")])
    return update.validated_replace(**changes)


def connection_update(call):
    base = call.planning_model
    joint = base.joints[0].validated_replace(joint_id="J2",
        connection_evidence=[t.samples.ref("new-connection-observation")],
        specification=None, unresolved_reason="Awaiting Joining specification handoff")
    return update_model(call, base.validated_replace(joints=(*base.joints, joint)))


def install_enrichment(case):
    case.leaves.changes["connections"] = lambda inv, response: cad.CadOwnerResponse(
        response.result.validated_replace(model_update=connection_update(inv.call)))
    def join(inv, response):
        c = inv.call
        joints = tuple(j.validated_replace(specification=t.samples.ref("reviewed-J2-specification"), unresolved_reason=None)
                       if j.joint_id == "J2" else j for j in c.planning_model.joints)
        return cad.CadOwnerResponse(response.result.validated_replace(
            model_update=update_model(c, c.planning_model.validated_replace(joints=joints))))
    case.leaves.changes["joining"] = join
    def group(inv, response):
        c = inv.call
        group = c.planning_model.groups[0].validated_replace(group_id="new-unit", occurrence_ids=["motor"],
            evidence=[t.samples.ref("independent-group-evidence")])
        return cad.CadOwnerResponse(response.result.validated_replace(
            model_update=update_model(c, c.planning_model.validated_replace(groups=(*c.planning_model.groups, group)))))
    case.leaves.changes["independent"] = group
    def catalogue(inv, response):
        current = inv.call.planning_model
        previous = response.result.catalogue
        actions = [a.validated_replace(joint_ids=(*a.joint_ids, "J2"), group_ids=(*a.group_ids, "new-unit"))
                   for a in previous.actions]
        return cad.CadOwnerResponse(response.result.validated_replace(
            catalogue=previous.validated_replace(model=current, actions=actions)))
    case.leaves.changes["catalogue_proposal"] = catalogue
    case.leaves.changes["catalogue"] = catalogue


def test_owner_enrichment_reaches_catalogue_and_survives_geometry_restore(tmp_path, monkeypatch):
    case = t.Case(tmp_path, monkeypatch, t.config("catalogue", "independent"))
    install_enrichment(case)
    prepared = case.run()
    assert prepared.result.outcome == "succeeded", t.report(prepared).findings
    original = next(s.result.scene for s in t.report(prepared).stages if s.stage_id == "scene")
    enriched = prepared.result.catalogue.model
    assert [j.joint_id for j in original.joints] == ["J1"]
    assert {j.joint_id for j in enriched.joints} == {"J1", "J2"}
    assert enriched.joints[-1].specification == t.samples.ref("reviewed-J2-specification")
    assert {g.group_id for g in enriched.groups} == {"unit", "new-unit"}
    assert enriched.inputs == original.inputs and enriched.frames == original.frames
    assert all("J2" in a.joint_ids and "new-unit" in a.group_ids for a in prepared.result.catalogue.actions)
    case.coordinator.clear_geometry()
    result = case.run("plan", prepared)
    assert result.result.outcome == "succeeded", t.report(result).findings
    assert result.result.catalogue.model == enriched
    restored = next(inv for inv in case.leaves.calls if inv.call.operation == "restore_geometry")
    assert restored.previous.scene == original
    assert {id(handle) for handle in case.coordinator._geometry.values()} == {id(handle) for handle in case.leaves.handles.values()}


@pytest.mark.parametrize("defect", [
    "stale_base", "same_identity", "geometry", "frames", "drop_joint",
    "rewrite_joint", "rewrite_groups", "premature_specification",
])
def test_enrichment_rejects_stale_or_unauthorized_changes(tmp_path, monkeypatch, defect):
    case = t.Case(tmp_path, monkeypatch, t.config("connections"))
    def change(inv, response):
        c = inv.call
        update = connection_update(c)
        model = update.model
        if defect == "stale_base": update = update.validated_replace(base_model=t.samples.ref("old-model"))
        elif defect == "same_identity": model = model.validated_replace(record_id=c.planning_model.record_id, revision=c.planning_model.revision)
        elif defect == "geometry":
            occurrences = list(model.inputs.occurrences)
            occurrences[0] = occurrences[0].validated_replace(geometry_reference="different-solid")
            model = model.validated_replace(inputs=model.inputs.validated_replace(occurrences=occurrences))
        elif defect == "frames": model = model.validated_replace(frames=(*model.frames, dict(frame_id="different-world")))
        elif defect == "drop_joint": model = model.validated_replace(joints=model.joints[1:])
        elif defect == "rewrite_joint":
            model = model.validated_replace(joints=(model.joints[0].validated_replace(specification=t.samples.ref("unapproved-spec")), *model.joints[1:]))
        elif defect == "rewrite_groups": model = model.validated_replace(groups=())
        elif defect == "premature_specification":
            model = model.validated_replace(joints=(model.joints[0], model.joints[1].validated_replace(specification=t.samples.ref("unapproved-spec"))))
        update = update.validated_replace(model=model)
        return cad.CadOwnerResponse(response.result.validated_replace(model_update=update))
    case.leaves.changes["connections"] = change
    response = case.run()
    assert response.result.outcome == "failed"
    assert next(s for s in t.report(response).stages if s.stage_id == "connections").result is None


def test_catalogue_cannot_bypass_original_owner_enrichment(tmp_path, monkeypatch):
    case = t.Case(tmp_path, monkeypatch, t.config("catalogue"))
    def bypass(inv, response):
        cat = response.result.catalogue
        extra = cat.model.joints[0].validated_replace(joint_id="undeclared-joint")
        return cad.CadOwnerResponse(response.result.validated_replace(
            catalogue=cat.validated_replace(model=cat.model.validated_replace(joints=(*cat.model.joints, extra)))))
    case.leaves.changes["catalogue_proposal"] = bypass
    result = case.run()
    assert result.result.outcome == "failed"
    assert any("enrichment handoff" in issue.message for issue in t.report(result).findings)


@pytest.mark.parametrize("termination", ["exhausted", "cancelled", "budget_limited"])
def test_current_incomplete_search_retains_its_original_scope(tmp_path, monkeypatch, termination):
    case = t.Case(tmp_path, monkeypatch)
    prepared = case.run()
    def incomplete(inv, response):
        checkpoint = response.result.search.checkpoint.validated_replace(incumbent=None)
        search = response.result.search.validated_replace(checkpoint=checkpoint, quality="no_complete_candidate", termination=termination)
        return cad.CadOwnerResponse(response.result.validated_replace(candidate=None, search=search, validation_bundles=[],
            outcome="succeeded" if termination == "exhausted" else termination))
    case.leaves.changes["search"] = incomplete
    result = case.run("plan", prepared)
    assert result.result.outcome == ("succeeded" if termination == "exhausted" else termination)
    assert result.result.search.quality == "no_complete_candidate"
    assert result.result.search.termination == termination


def resume_receipt(call, status="consumed", **changes):
    return cad.CadResumeReceipt(record_id=f"resume:{call.record_id}", revision="1", checkpoint=call.resume,
        status=status, reason="Original owner checkpoint execution result",
        evidence=[t.samples.ref("checkpoint-execution-report")]).validated_replace(**changes)


@pytest.mark.parametrize("status", [None, "not_consumed", "consumed"])
def test_successful_invocation_does_not_imply_checkpoint_consumption(tmp_path, monkeypatch, status):
    case = t.Case(tmp_path, monkeypatch)
    checkpoint = install_resume(case)
    if status:
        case.leaves.changes["search"] = lambda inv, r: cad.CadOwnerResponse(
            r.result.validated_replace(resume_receipt=resume_receipt(inv.call, status)))
    prepared = case.run(resume=checkpoint)
    result = case.run("plan", prepared)
    assert result.result.outcome == ("succeeded" if status == "consumed" else "needs_information")
    assert t.report(result).resume_consumed == (status == "consumed")
    search = next(s for s in t.report(result).stages if s.stage_id == "search")
    assert search.result.outcome == "succeeded"


@pytest.mark.parametrize("defect", ["different_checkpoint", "different_validation", "different_owner", "missing_evidence"])
def test_resume_receipt_must_bind_the_exact_owner_approved_request(tmp_path, monkeypatch, defect):
    case = t.Case(tmp_path, monkeypatch)
    checkpoint = install_resume(case)
    def invalid(inv, response):
        saved = inv.call.resume
        if defect == "different_checkpoint": saved = saved.validated_replace(checkpoint=t.samples.ref("other-checkpoint"))
        if defect == "different_validation": saved = saved.validated_replace(owner_validation=t.samples.ref("stale-validation"))
        if defect == "different_owner": saved = saved.validated_replace(owner_id="wi_state", kind="state")
        receipt = resume_receipt(inv.call, checkpoint=saved, **({"evidence": []} if defect == "missing_evidence" else {}))
        return cad.CadOwnerResponse(response.result.validated_replace(resume_receipt=receipt))
    case.leaves.changes["search"] = invalid
    prepared = case.run(resume=checkpoint)
    result = case.run("plan", prepared)
    assert result.result.outcome == "failed"
    assert t.report(result).resume_consumed is False


def test_state_resume_without_confirmation_blocks_search(tmp_path, monkeypatch):
    case = t.Case(tmp_path, monkeypatch)
    checkpoint = CheckpointReference(kind="state", owner_id="wi_state", checkpoint=t.samples.ref("state-checkpoint"),
        owner_validation=t.samples.ref("state-check"), context=case.context)
    case.leaves.bindings["wi_state"] = replace(case.leaves.bindings["wi_state"],
        validate_resume=lambda saved, call: saved)
    prepared = case.run(resume=checkpoint)
    result = case.run("plan", prepared)
    assert result.result.outcome == "needs_information"
    assert not any(inv.call.stage_id == "search" for inv in case.leaves.calls)
    assert t.report(result).resume_consumed is False


@pytest.mark.parametrize("stage", ["joining", "independent"])
def test_enrichment_owner_cannot_rewrite_another_owners_facts(tmp_path, monkeypatch, stage):
    case = t.Case(tmp_path, monkeypatch, t.config("catalogue", "independent"))
    install_enrichment(case)
    def rewrite(inv, response):
        c = inv.call
        base = c.planning_model
        if stage == "joining":
            joint = base.joints[0].validated_replace(connection_evidence=[t.samples.ref("substituted-connection")])
            model = base.validated_replace(joints=(joint, *base.joints[1:]))
        else:
            joint = base.joints[0].validated_replace(specification=t.samples.ref("substituted-spec"))
            model = base.validated_replace(joints=(joint, *base.joints[1:]))
        return cad.CadOwnerResponse(response.result.validated_replace(model_update=update_model(c, model)))
    case.leaves.changes[stage] = rewrite
    result = case.run()
    assert result.result.outcome == "failed"
    assert next(s for s in t.report(result).stages if s.stage_id == stage).result is None


def test_blocked_joining_update_does_not_leak_into_independent_analysis(tmp_path, monkeypatch):
    case = t.Case(tmp_path, monkeypatch, t.config("catalogue", "independent"))
    install_enrichment(case)
    original_join = case.leaves.changes["joining"]
    def blocked(inv, response):
        result = original_join(inv, response).result
        return cad.CadOwnerResponse(result.validated_replace(outcome="needs_information"))
    case.leaves.changes["joining"] = blocked
    response = case.run()
    assert response.result.outcome == "needs_information"
    independent = next(inv for inv in case.leaves.calls if inv.call.stage_id == "independent")
    joint = next(j for j in independent.call.planning_model.joints if j.joint_id == "J2")
    assert joint.specification is None and joint.unresolved_reason


def test_unsolicited_resume_receipt_is_rejected(tmp_path, monkeypatch):
    case = t.Case(tmp_path, monkeypatch)
    checkpoint = install_resume(case)
    def unsolicited(inv, response):
        receipt = cad.CadResumeReceipt(record_id="unrequested-receipt", revision="1", checkpoint=checkpoint,
            status="consumed", reason="No resume was requested", evidence=[t.samples.ref("unrequested-execution")])
        return cad.CadOwnerResponse(response.result.validated_replace(resume_receipt=receipt))
    case.leaves.changes["search"] = unsolicited
    prepared = case.run()
    response = case.run("plan", prepared)
    assert response.result.outcome == "failed"
    assert t.report(response).resume_consumed is False


def test_confirmed_resume_survives_later_search_cancellation(tmp_path, monkeypatch):
    case = t.Case(tmp_path, monkeypatch)
    checkpoint = install_resume(case)
    def cancelled(inv, response):
        search = response.result.search.validated_replace(termination="cancelled")
        return cad.CadOwnerResponse(response.result.validated_replace(
            search=search, outcome="cancelled", resume_receipt=resume_receipt(inv.call)))
    case.leaves.changes["search"] = cancelled
    prepared = case.run(resume=checkpoint)
    response = case.run("plan", prepared)
    assert response.result.outcome == "cancelled"
    assert response.result.candidate.completion == "complete_candidate"
    assert response.result.search.quality == "best_complete_unproven"
    assert t.report(response).resume_consumed is True


def test_current_shared_owner_verdict_can_satisfy_a_cad_due_requirement(tmp_path, monkeypatch):
    owner = plan.CONTEXT_OWNERS[0]
    required = t.workflow_tests.requirement("planning", "supplied").validated_replace(owner_id=owner, due_stage="base")
    case = t.Case(tmp_path, monkeypatch, t.config("base"), requirements=[required])
    case.shared = tuple(c.validated_replace(requirement_assessments=[assessment(required)])
                        if c.owner_id == owner else c for c in case.shared)
    response = case.run()
    assert response.result.outcome == "succeeded"
    assert not t.report(response).unresolved_planning_requirements


@pytest.mark.parametrize("verdict", ["satisfied", "unsatisfied"])
def test_real_parent_workflow_respects_cad_owner_requirement_verdict(tmp_path, monkeypatch, verdict):
    cfg = t.config()
    required = t.workflow_tests.requirement("planning", "supplied").validated_replace(owner_id="wi_base", due_stage="base")
    request = t.workflow_tests.request(tmp_path, "cad_bom", publish=False)
    request = request.validated_replace(evidence=[cfg.as_reference()], requirements=[required],
        settings=request.settings.validated_replace(consumers=[dict(consumer_id=c) for c in t.get_args(t.ConsumerId)]))
    parents = t.workflow_tests.Owners(monkeypatch)
    leaves = t.LeafOwners(monkeypatch, request, cfg)
    leaves.changes["base"] = lambda inv, r: cad.CadOwnerResponse(
        r.result.validated_replace(requirement_assessments=[assessment(required, verdict)]))
    parents.bindings["wi_cad_entry"] = cad.AssemblyPlanningCoordinator(cfg, leaves.services).bind()
    result = plan.plan_instructions(request, services=parents.services)
    assert result.output_scope.requested_completion == ("complete" if verdict == "satisfied" else "blocked"), result.issues
    assert any(inv.call.stage_id == "search" for inv in leaves.calls) == (verdict == "satisfied")
