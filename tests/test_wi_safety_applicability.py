"""Synthetic safety records only; no real legal thresholds or physical approval."""
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import osha_safety_bridge as safety
import handling_fixture_context as hc
import workplace_context as wp
import safety_rule_registry as sr
import test_wi_handling_fixture_context as handling_samples
import test_wi_safety_rule_registry as registry_samples
import test_wi_complete_contracts as shared
import test_wi_operation_context as workflow_samples
import test_wi_operation_context_regressions as operation_regressions
from work_instruction.contract_core import canonical_json_bytes
from work_instruction.plan import OwnerPayload, OwnerResult, RunControl

NOW = registry_samples.NOW


def validity(**changes):
    return wp.ValidityWindow(assessed_at=NOW-timedelta(days=1), basis="Synthetic supplied validity",
        expires_at=NOW+timedelta(days=7)).validated_replace(**changes)


def request(cat=None, *, phase="planning", verified=True):
    h = handling_samples.request(cat)
    ctx = h.context
    w = h.workplace.request
    added = [wp.WorkplaceInput(record=shared.ref(name), kind="assessment", sources=ctx.sources)
             for name in ("hazard-review", "hazard-report")]
    assessment = w.records[0].validated_replace(record_id="hazard-assessment", details=wp.AssessmentDetails(
        assessment_type="hazard", declared_status="assessed", covered_scope=["synthetic-handling"],
        evidence=[shared.ref("hazard-report")], review=shared.ref("hazard-review"),
        review_scope="This synthetic task/state/station and configuration only"))
    workplace = wp.normalize_workplace_context(w.validated_replace(inputs=[*w.inputs, *added], records=[*w.records, assessment]))
    h = handling_samples.rebind(h, task=h.task.validated_replace(workplace=workplace.as_reference()), workplace=workplace)
    handling = hc.normalize_handling_context(h)
    registry = registry_samples.request(context=ctx)
    scope = registry.declared_scope.validated_replace(site_ids=["site-1"])
    document = registry.sources[0].validated_replace(scope=scope)
    rule = registry.rules[0].validated_replace(scope=scope, source=document.as_reference(),
        citations=[c.validated_replace(document=document.as_reference()) for c in registry.rules[0].citations])
    reviewer = registry.reviewers[0].validated_replace(scope=scope)
    registry = registry.validated_replace(declared_scope=scope, sources=[document], rules=[rule], reviewers=[reviewer],
        reviews=[registry_samples.review(document, reviewer, "source_review"), registry_samples.review(rule, reviewer, "rule_review")])
    result = safety.SafetyRequest(record_id="request", revision="1", context=ctx, as_of=NOW,
        operations=h.operations, operation=h.task.operation, workplace=workplace, registry=sr.resolve_rule_registry(registry),
        catalogue=h.catalogue, state=h.task.before_state, handling=handling, handling_applicability="applicable",
        inputs=[safety.SafetyInput(record=shared.ref(name), sources=ctx.sources)
                for name in ("safety-provider", "classification", "classification-review", "control-receipt")],
        required_hazard_topics=["synthetic-handling"], output_profile="validated_planning_draft")
    key = safety.ControlKey(source=rule.as_reference(), control_id="test-control")
    fact = safety.SafetyFact(record_id="trigger-fact", revision="1", rule=rule.as_reference(), fact_id="test-condition",
        subject=safety.Subject(kind="task", target_id=h.task.scope.task.target_id, owner=h.task.scope.task.owner),
        value=True, status="known", condition_basis="declared", scope=result.evidence_scope(),
        provider=safety.Provider(record=shared.ref("safety-provider"), role="test-site-owner"),
        evidence=[h.task.operation], validity=validity(), explanation="Explicit synthetic trigger, not inferred from CAD")
    timing = safety.ControlTiming(record_id="timing", revision="1", control=key, scope=result.evidence_scope(),
        responsible_owner="wi_execution", required_for=phase, due_stage="physical_validation", due_action_id="position",
        acceptance_basis="Synthetic acceptance basis for this exact control and task",
        classification_evidence=[shared.ref("classification")], review=shared.ref("classification-review"), validity=validity())
    receipt = safety.ControlEvidence(record_id="receipt", revision="1", control=key, evidence_id="test-evidence",
        scope=result.evidence_scope(), provider=safety.Provider(record=shared.ref("safety-provider"), role="test-evidence-owner"),
        acceptance_basis=timing.acceptance_basis, outcome="verified", evidence=[shared.ref("control-receipt")], validity=validity(),
        assessed_phases=["planning", "execution"] if phase == "both" else [] if phase == "unresolved" else [phase])
    submission = safety.ControlSubmission(record_id="submission", revision="1", control=key,
        declared_state="verified" if verified else "required", solution="Supplied synthetic control",
        receipts=[receipt] if verified else [])
    return result.validated_replace(facts=[fact], timings=[timing], submissions=[submission])


def codes(result):
    return {i.code for i in result.issues}


def change_fact(req, **changes):
    return req.validated_replace(facts=[req.facts[0].validated_replace(**changes)])


def change_receipt(req, **changes):
    submission = req.submissions[0]
    return req.validated_replace(submissions=[submission.validated_replace(
        receipts=[submission.receipts[0].validated_replace(**changes)])])


def rebind_rule(req, rule, *, reviewed=True):
    old = req.registry.request
    registry_request = registry_samples.replace_rule(old, rule, reviewed=reviewed)
    if reviewed and rule.scope != old.reviewers[0].scope:
        reviewer = old.reviewers[0].validated_replace(record_id="scoped-rule-reviewer", scope=rule.scope)
        registry_request = registry_request.validated_replace(reviewers=[*old.reviewers, reviewer],
            reviews=[r for r in registry_request.reviews if r.subject != rule.as_reference()] +
                    [registry_samples.review(rule, reviewer, "rule_review")])
    registry = sr.resolve_rule_registry(registry_request)
    new_scope = req.evidence_scope().validated_replace(registry=registry.as_reference())
    key = safety.ControlKey(source=rule.as_reference(), control_id="test-control")
    return req.validated_replace(registry=registry,
        facts=[f.validated_replace(rule=rule.as_reference(), scope=new_scope) for f in req.facts],
        timings=[t.validated_replace(control=key, scope=new_scope) for t in req.timings],
        submissions=[s.validated_replace(control=key, receipts=[r.validated_replace(control=key, scope=new_scope) for r in s.receipts])
                     for s in req.submissions])


def test_reviewed_rule_evaluation_preserves_original_scope_and_is_not_execution_approval():
    req = request()
    result = safety.evaluate_safety(req)
    assert result.status == "evaluated", result.issues
    assert result.findings[0].applicability == "applicable"
    assert result.controls[0].evidence_state == "verified"
    assert result.controls[0].requirement.evidence_references == (req.submissions[0].receipts[0].as_reference(),)
    assert result.coverage.assessed == ("synthetic-handling",) and result.coverage.exhaustive == "not_established"
    assert result.compliance == "not_assessed" and result.physical_verification == "not_performed"
    assert result.live_execution_authorization == "not_granted"
    assert result.request == req and not result.check_requests
    assert safety.SafetyResult.model_validate_json(result.model_dump_json()) == result
    assert safety.evaluate_safety(req).fingerprint() == result.fingerprint()


@pytest.mark.parametrize("value,expected", [(True, "applicable"), (False, "not_applicable")])
def test_boolean_predicate_reports_trigger_and_citations(value, expected):
    req = change_fact(request(), value=value)
    result = safety.evaluate_safety(req)
    assert result.findings[0].applicability == expected
    assert result.findings[0].trigger_facts == (req.facts[0].as_reference(),)
    assert result.findings[0].citations == req.registry.request.rules[0].citations
    assert bool(result.controls) == value


@pytest.mark.parametrize("fault", ["missing", "unknown", "unsupported", "conflicted", "wrong_type", "wrong_provider",
    "stale_scope", "expired", "future", "limitations", "bad_unit"])
def test_unusable_trigger_facts_stay_insufficient_information(fault):
    req = request()
    f = req.facts[0]
    if fault == "missing": req = req.validated_replace(facts=[])
    elif fault in {"unknown", "unsupported", "conflicted"}: req = change_fact(req, status=fault)
    elif fault == "wrong_type": req = change_fact(req, value="true")
    elif fault == "wrong_provider": req = change_fact(req, provider=f.provider.validated_replace(role="other"))
    elif fault == "stale_scope": req = change_fact(req, scope=f.scope.validated_replace(state=shared.ref("old-state")))
    elif fault == "expired": req = change_fact(req, validity=validity(expires_at=NOW))
    elif fault == "future": req = change_fact(req, validity=validity(assessed_at=NOW+timedelta(hours=1)))
    elif fault == "limitations":
        req = change_fact(req, validity=validity(conditions=[dict(name="configuration", description="Current arrangement",
            status="unknown")]))
    else: req = change_fact(req, value=safety.Quantity(value=1., unit="not-a-unit", quantity_kind="mass"))
    result = safety.evaluate_safety(req)
    assert result.findings[0].applicability == "insufficient_information"
    assert result.status == "needs_information" and "unresolved_applicability" in codes(result)


def test_conflicting_observations_are_not_silently_ranked():
    req = request()
    contrary = req.facts[0].validated_replace(record_id="opposite-fact", value=False)
    result = safety.evaluate_safety(req.validated_replace(facts=[*req.facts, contrary]))
    assert result.findings[0].applicability == "insufficient_information"
    assert len(result.findings[0].trigger_facts) == 2


@pytest.mark.parametrize("operator,value,expected", [
    ("greater_than", 12., False), ("at_least", 12., True), ("less_than", 11., True),
    ("at_most", 13., False), ("equals", 12., True), ("not_equals", 11., True)])
def test_reviewed_numeric_comparisons(operator, value, expected):
    req = request()
    rule = req.registry.request.rules[0]
    rule = rule.validated_replace(required_facts=[rule.required_facts[0].validated_replace(value_kind="number")],
        applicability=sr.Predicate(fact_id="test-condition", operator=operator, expected=12.))
    req = change_fact(rebind_rule(req, rule), value=value)
    assert safety.evaluate_safety(req).findings[0].applicability == ("applicable" if expected else "not_applicable")


@pytest.mark.parametrize("unit,value,expected", [("g", 12000., "applicable"), ("kg", 11., "not_applicable"),
    ("kg", 12.0000000001, "applicable")])
def test_quantity_comparison_reuses_units_without_changing_original_values(unit, value, expected):
    req = request()
    rule = req.registry.request.rules[0]
    rule = rule.validated_replace(required_facts=[rule.required_facts[0].validated_replace(value_kind="quantity", quantity_kind="mass")],
        applicability=sr.Predicate(fact_id="test-condition", operator="at_least",
            expected=safety.Quantity(value=12., unit="kg", quantity_kind="mass")))
    req = change_fact(rebind_rule(req, rule), value=safety.Quantity(value=value, unit=unit, quantity_kind="mass"))
    result = safety.evaluate_safety(req)
    assert result.findings[0].applicability == expected
    assert result.request.facts[0].value == req.facts[0].value


@pytest.mark.parametrize("operator,children,expected", [
    ("all", [True, False], "not_applicable"), ("all", [True, None], "insufficient_information"),
    ("any", [True, None], "applicable"), ("any", [False, None], "insufficient_information"),
    ("not", [None], "insufficient_information"), ("not", [False], "applicable")])
def test_three_valued_predicate_groups(operator, children, expected):
    req = request()
    rule = req.registry.request.rules[0]
    definitions = [rule.required_facts[0].validated_replace(fact_id="fact-"+str(i)) for i in range(len(children))]
    predicates = [sr.Predicate(fact_id=d.fact_id, operator="equals", expected=True) for d in definitions]
    rule = rule.validated_replace(required_facts=definitions, applicability=sr.PredicateGroup(operator=operator, children=predicates))
    # Update fact IDs before rebuilding the request with its new rule.
    old_fact = req.facts[0]
    req = rebind_rule(req.validated_replace(facts=[]), rule)
    req = req.validated_replace(facts=[old_fact.validated_replace(record_id="fact-"+str(i), fact_id=d.fact_id,
        rule=rule.as_reference(), scope=req.evidence_scope(), value=value) for i, (d, value) in enumerate(zip(definitions, children)) if value is not None])
    assert safety.evaluate_safety(req).findings[0].applicability == expected


@pytest.mark.parametrize("field", ["industry", "site", "country", "authority"])
def test_scope_is_evaluated_without_guessing_legal_coverage(field):
    req = request()
    rule = req.registry.request.rules[0]
    s = rule.scope
    if field == "industry": s = s.validated_replace(industries=["other-industry"])
    elif field == "site": s = s.validated_replace(site_ids=["other-site"])
    elif field == "country": s = s.validated_replace(jurisdictions=[s.jurisdictions[0].validated_replace(country="CA")])
    else: s = s.validated_replace(jurisdictions=[s.jurisdictions[0].validated_replace(authority="Different authority")])
    result = safety.evaluate_safety(rebind_rule(req, rule.validated_replace(scope=s)))
    assert result.findings[0].applicability == ("insufficient_information" if field == "authority" else "not_applicable")


def test_draft_rule_cannot_generate_accepted_controls():
    req = request()
    result = safety.evaluate_safety(rebind_rule(req, req.registry.request.rules[0], reviewed=False))
    assert result.status == "needs_information" and result.findings[0].availability == "draft"
    assert result.controls[0].evidence_state == "unresolved"


@pytest.mark.parametrize("state", ["required", "proposed", "supplied", "verified", "failed", "unresolved"])
def test_control_states_preserve_required_evidence_without_promoting_warnings(state):
    req = request()
    submission = req.submissions[0].validated_replace(declared_state=state, receipts=[],
        solution="Printed warning", evidence=[shared.ref("control-receipt")])
    result = safety.evaluate_safety(req.validated_replace(submissions=[submission]))
    assert result.controls[0].declared_state == state
    assert result.controls[0].evidence_state == ("unresolved" if state == "verified" else state)
    assert result.status == "needs_information" and result.check_requests


@pytest.mark.parametrize("fault", ["scope", "provider", "basis", "expiry", "future", "condition", "trigger", "limitations", "failure"])
def test_verification_needs_matching_current_original_evidence(fault):
    req = request()
    r = req.submissions[0].receipts[0]
    changes = {
        "scope": dict(scope=r.scope.validated_replace(state=shared.ref("old-state"))),
        "provider": dict(provider=r.provider.validated_replace(role="other")),
        "basis": dict(acceptance_basis="Different acceptance basis"),
        "expiry": dict(validity=validity(expires_at=NOW)),
        "future": dict(validity=validity(assessed_at=NOW+timedelta(days=1))),
        "condition": dict(validity=validity(conditions=[dict(name="scope", description="Changed scope", status="violated")])),
        "trigger": dict(validity=validity(expires_at=None, review_triggers=[dict(trigger_id="change", description="Change check", status="clear", checked_at=NOW-timedelta(seconds=1), evidence=[shared.ref("control-receipt")])])),
        "limitations": dict(limitations=["Other orientation only"]),
        "failure": dict(outcome="failed"),
    }
    result = safety.evaluate_safety(change_receipt(req, **changes[fault]))
    assert result.controls[0].evidence_state == ("failed" if fault == "failure" else "unresolved")
    assert result.status == "needs_information"


def test_passed_receipt_cannot_hide_a_reported_failure():
    req = request()
    s = req.submissions[0]
    failure = s.receipts[0].validated_replace(record_id="failed-receipt", outcome="failed")
    result = safety.evaluate_safety(req.validated_replace(submissions=[s.validated_replace(receipts=[*s.receipts, failure])]))
    assert result.controls[0].evidence_state == "failed"


@pytest.mark.parametrize("phase", ["planning", "both", "execution", "unresolved"])
def test_phase_specific_blockers_and_execution_conditions(phase):
    result = safety.evaluate_safety(request(phase=phase, verified=False))
    assert result.status == ("evaluated" if phase == "execution" else "needs_information")
    assert bool(result.open_execution) == (phase in {"execution", "both"})
    assert result.controls[0].evidence_state == "required"
    assert result.check_requests[0].via_owner == "wi_execution"


@pytest.mark.parametrize("fault", ["missing", "unreviewed", "stale_scope", "due_action", "expired"])
def test_control_timing_cannot_be_invented_or_silently_defaulted(fault):
    req = request()
    t = req.timings[0]
    if fault == "missing": req = req.validated_replace(timings=[])
    else:
        changes = {"unreviewed": dict(review=None), "stale_scope": dict(scope=t.scope.validated_replace(state=None)),
            "due_action": dict(due_action_id="other-action"), "expired": dict(validity=validity(expires_at=NOW))}
        req = req.validated_replace(timings=[t.validated_replace(**changes[fault])])
    result = safety.evaluate_safety(req)
    assert "unresolved_control_phase" in codes(result) and result.status == "needs_information"


def test_prior_failed_planning_requirement_cannot_move_to_execution():
    req = request(verified=False)
    previous = safety.evaluate_safety(req)
    req = req.validated_replace(prior_requirements=[previous.controls[0].requirement],
        timings=[req.timings[0].validated_replace(required_for="execution")])
    result = safety.evaluate_safety(req)
    assert result.controls[0].requirement.required_for == "unresolved" and result.status == "needs_information"


def test_reviewed_source_planning_phase_cannot_be_weakened():
    req = request(phase="execution", verified=False)
    rule = req.registry.request.rules[0]
    req = rebind_rule(req, rule.validated_replace(controls=[rule.controls[0].validated_replace(phase="planning")]))
    assert safety.evaluate_safety(req).controls[0].requirement.required_for == "unresolved"


@pytest.mark.parametrize("phase", ["planning", "execution"])
def test_both_phase_cannot_lose_either_obligation(phase):
    req = request(phase=phase)
    rule = req.registry.request.rules[0]
    req = rebind_rule(req, rule.validated_replace(controls=[rule.controls[0].validated_replace(phase="both")]))
    assert safety.evaluate_safety(req).controls[0].requirement.required_for == "unresolved"
    previous = safety.evaluate_safety(request(phase="both"))
    req = request(phase=phase).validated_replace(prior_requirements=[previous.controls[0].requirement])
    assert safety.evaluate_safety(req).controls[0].requirement.required_for == "unresolved"


def test_manual_task_preserves_authored_step_identity_without_inventing_a_canonical_action():
    req = request()
    op = req.selected_operation()
    route = op.source
    step = safety.ops.EntityReference(kind="step", target_id="authored-step", owner=route)
    declaration = op.validated_replace(action=None, presentation_steps=[step])
    inputs = [i.validated_replace(entities=[*i.entities, dict(kind="step", target_id="authored-step")])
              if i.record == route else i for i in req.operations.request.inputs]
    operations = safety.ops.normalize_operations(req.operations.request.validated_replace(inputs=inputs, declarations=[declaration]))
    w = req.workplace.request
    scope = w.scope.validated_replace(level="station", task=None)
    workplace = wp.normalize_workplace_context(w.validated_replace(scope=scope, operation_context=operations.as_reference(),
        records=[r.validated_replace(scope=scope) for r in w.records]))
    evidence_scope = req.evidence_scope().validated_replace(operations=operations.as_reference(), operation=declaration.as_reference(),
        workplace=workplace.as_reference(), handling=None, state=None)
    req = req.validated_replace(operations=operations, operation=declaration.as_reference(), workplace=workplace,
        handling=None, handling_applicability="not_applicable", handling_basis=[shared.ref("classification")],
        catalogue=None, state=None, output_profile="authored_manual_draft",
        facts=[req.facts[0].validated_replace(scope=evidence_scope,
            subject=safety.Subject(kind="task", target_id=declaration.record_id, owner=declaration.as_reference()),
            evidence=[declaration.as_reference()])],
        timings=[req.timings[0].validated_replace(scope=evidence_scope, due_action_id=None, state_required=False)],
        submissions=[s.validated_replace(receipts=[r.validated_replace(scope=evidence_scope) for r in s.receipts]) for s in req.submissions])
    result = safety.evaluate_safety(req)
    assert result.status == "needs_information" and "unresolved_operation" in codes(result)
    assert result.request.selected_operation().authorship == "manual"
    assert result.findings[0].applicability == "applicable"
    assert any(a.kind == "step" and a.object_id == "authored-step" for a in result.controls[0].requirement.affected)
    assert all(a.kind != "action" for a in result.controls[0].requirement.affected)


@pytest.mark.parametrize("change", ["missing_topics", "extra_topic", "no_assessment", "unreviewed", "expired", "unsupported", "partial"])
def test_no_match_does_not_establish_hazard_coverage(change):
    req = change_fact(request(), value=False)
    if change == "missing_topics": req = req.validated_replace(required_hazard_topics=[])
    elif change == "extra_topic": req = req.validated_replace(required_hazard_topics=["synthetic-handling", "other-hazard"])
    else:
        w = req.workplace.request
        a = w.records[-1]
        records = list(w.records)
        if change == "no_assessment": records.pop()
        elif change == "unreviewed": records[-1] = a.validated_replace(details=a.details.validated_replace(review=None))
        elif change == "expired": records[-1] = a.validated_replace(validity=validity(expires_at=NOW))
        elif change == "unsupported": records[-1] = a.validated_replace(details=a.details.validated_replace(declared_status="unsupported"))
        else: records[-1] = a.validated_replace(details=a.details.validated_replace(unassessed_scope=["other-hazard"]))
        workplace = wp.normalize_workplace_context(w.validated_replace(records=records))
        h = handling_samples.rebind(req.handling.request, task=req.handling.request.task.validated_replace(workplace=workplace.as_reference()), workplace=workplace)
        handling = hc.normalize_handling_context(h)
        scope = req.evidence_scope().validated_replace(workplace=workplace.as_reference(), handling=handling.as_reference())
        req = req.validated_replace(workplace=workplace, handling=handling, facts=[f.validated_replace(scope=scope) for f in req.facts])
    result = safety.evaluate_safety(req)
    assert result.findings[0].applicability == "not_applicable"
    assert result.status == "needs_information" and result.coverage.exhaustive == "not_established"


def test_reviewed_assessment_control_becomes_an_obligation():
    req = request()
    record = req.workplace.request.records[-1]
    control = safety.AssessedControl(record_id="assessment-control", revision="1", assessment=record.as_reference(),
        topic="synthetic-handling", review=record.details.review, control_id="site-control", description="Synthetic assessment control",
        phase="planning", evidence_definitions=req.registry.request.rules[0].evidence_definitions, citations=record.details.evidence)
    req = req.validated_replace(assessment_controls=[control])
    result = safety.evaluate_safety(req)
    assert len(result.controls) == 2 and result.controls[1].applicability == "applicable"
    assert result.controls[1].requirement.evidence_state == "required"
    assert result.status == "needs_information"
    bad = control.validated_replace(review=shared.ref("classification-review"))
    result = safety.evaluate_safety(req.validated_replace(assessment_controls=[bad]))
    assert "unreviewed_assessment_control" in codes(result)


@pytest.mark.parametrize("fault", ["context", "date", "operation", "workplace", "catalogue", "input_hash", "subject", "receipt_id"])
def test_stale_or_invented_handoffs_are_rejected(fault):
    req = request()
    with pytest.raises(ValueError):
        if fault == "context": req.validated_replace(context=req.context.validated_replace(assembly_revision="old"))
        elif fault == "date": req.validated_replace(as_of=NOW+timedelta(days=1))
        elif fault == "operation": req.validated_replace(operation=shared.ref("other-operation"))
        elif fault == "workplace": req.validated_replace(workplace=wp.normalize_workplace_context(req.workplace.request.validated_replace(record_id="other")))
        elif fault == "catalogue": req.validated_replace(catalogue=None)
        elif fault == "input_hash":
            i = req.inputs[0]
            req.validated_replace(inputs=[i.validated_replace(sources=[i.sources[0].validated_replace(content_sha256="f"*64)]), *req.inputs[1:]])
        elif fault == "subject": change_fact(req, subject=req.facts[0].subject.validated_replace(target_id="invented"))
        else: change_receipt(req, evidence_id="other-definition")


@pytest.mark.parametrize("field", ["status", "controls", "findings", "issues", "review_tasks", "open_execution", "compliance"])
def test_serialized_result_cannot_hide_gaps_or_certify_safety(field):
    result = safety.evaluate_safety(request(phase="both", verified=False))
    data = result.model_dump(mode="json")
    data[field] = "evaluated" if field == "status" else "certified" if field == "compliance" else []
    with pytest.raises(ValidationError):
        safety.SafetyResult.model_validate(data)


def test_planning_review_tasks_retain_scope_and_responsible_evidence_owner():
    req = request(verified=False)
    result = safety.evaluate_safety(req)
    task = next(t for t in result.review_tasks if t.code == "control_required")
    assert task.via_owner == "wi_decisions" and task.responsible_owner == "wi_execution"
    assert task.scope == req.evidence_scope() and task.subjects == (req.registry.request.rules[0].as_reference(),)
    assert task.status == "required"
    assert not safety.evaluate_safety(request(phase="execution", verified=False)).review_tasks


@pytest.mark.parametrize("kind", ["control", "evidence", "review", "instruction", "coverage", "prerequisite"])
def test_changed_inputs_invalidate_dependents_without_rewriting_history(kind):
    req = request()
    before = safety.evaluate_safety(req)
    after = safety.evaluate_safety(change_fact(req, value=False))
    dep = safety.DependentArtifact(record=shared.ref("dependent"), kind=kind, safety_result=before.as_reference())
    result = safety.safety_invalidation(before, after, (dep,))
    assert result.invalidated == (dep,) and result.history == "preserved"
    assert before.findings[0].applicability == "applicable" and after.findings[0].applicability == "not_applicable"
    with pytest.raises(ValueError, match="stale"): before.assert_current(after.request)
    event = safety.safety_event(after, event_id="event", run_id="run", attempt_id="attempt", timestamp=NOW,
        clock_session_id="clock", elapsed_ns=1, invalidation=result)
    assert "safety_context_changed" in {d.code for d in event.diagnostics} and event.owner_id == "cad_osha"


def workflow_case(tmp_path, *, phase="planning", verified=True, control=None, operation="early_context"):
    inv = workflow_samples.invocation(tmp_path, operation=operation, control=control)
    cat, _ = operation_regressions.catalogues(inv)
    req = request(cat, phase=phase, verified=verified)
    dependencies = []
    for owner, schema, result in (("ops_context", safety.ops.SCHEMA, req.operations),
        ("workplace_context", wp.SCHEMA, req.workplace), ("handling_context", hc.SCHEMA, req.handling),
        ("safety_sources", sr.SCHEMA, req.registry)):
        payload = OwnerPayload(record_id="payload:"+owner, revision="1", owner_schema=schema,
            data_json=canonical_json_bytes(result.model_dump(mode="json")).decode(), evidence=[result.as_reference()])
        dependencies.append(OwnerResult(record_id="owner:"+owner, revision="1", owner_id=owner, operation=operation,
            call=shared.ref("call:"+owner), context=inv.call.context, outcome="succeeded", context_ready=True, payloads=[payload]))
    dependencies.append(OwnerResult(record_id="catalogue-owner", revision="1", owner_id="wi_cad_entry", operation="prepare",
        call=shared.ref("catalogue-call"), context=inv.call.context, outcome="succeeded", catalogue=cat))
    call = inv.call.validated_replace(owner_id="cad_osha", dependencies=dependencies)
    inv = replace(inv, call=call)
    req = req.validated_replace(output_profile=call.instruction.output.profile, invocation=call.as_reference())
    return inv, req


@pytest.mark.parametrize("operation", ["early_context", "state_context"])
@pytest.mark.parametrize("phase,verified,outcome", [("planning", True, "succeeded"),
    ("planning", False, "needs_information"), ("execution", False, "succeeded")])
def test_workflow_binding_preserves_requirements_and_phase_status(tmp_path, operation, phase, verified, outcome):
    inv, req = workflow_case(tmp_path, phase=phase, verified=verified, operation=operation)
    result = safety.bind_safety_applicability(lambda _: req, projection_revision="synthetic").run(inv).result
    assert result.outcome == outcome and result.context_ready == (outcome == "succeeded")
    snapshot = safety.SafetyResult.model_validate_json(result.payloads[0].data_json)
    assert result.requirements == tuple(c.requirement for c in snapshot.controls)
    assert result.requirement_assessments[0].outcome == ("satisfied" if verified else "unresolved")
    assert bool(snapshot.open_execution) == (phase == "execution")


@pytest.mark.parametrize("fault", ["call", "owner", "payload", "catalogue", "profile", "prior"])
def test_workflow_rejects_stale_context_even_with_matching_source_hashes(tmp_path, fault):
    inv, req = workflow_case(tmp_path)
    if fault == "call": req = req.validated_replace(invocation=shared.ref("old-call"))
    elif fault == "owner": inv = replace(inv, call=inv.call.validated_replace(owner_id="handling_context"))
    elif fault == "profile": req = req.validated_replace(output_profile="authored_manual_draft" if req.output_profile != "authored_manual_draft" else "diagnostic")
    else:
        deps = list(inv.call.dependencies)
        if fault == "payload": deps[0] = deps[0].validated_replace(payloads=[], context_ready=False)
        elif fault == "catalogue": deps.pop()
        if fault == "prior":
            prior = safety.evaluate_safety(req).controls[0].requirement
            call = inv.call.validated_replace(requirements=[prior])
        else: call = inv.call.validated_replace(dependencies=deps)
        inv = replace(inv, call=call)
        req = req.validated_replace(invocation=call.as_reference())
    with pytest.raises(ValueError):
        safety.bind_safety_applicability(lambda _: req, projection_revision="synthetic").run(inv)


@pytest.mark.parametrize("stale", [False, True])
def test_candidate_state_boundary_uses_exact_current_state(tmp_path, stale):
    inv, req = workflow_case(tmp_path, operation="state_context")
    candidate = shared.candidate(req.catalogue).validated_replace(context=inv.call.context)
    first = candidate.steps[0].validated_replace(before_state=req.state.as_reference())
    candidate = candidate.validated_replace(initial_state=req.state.as_reference(), steps=[first, *candidate.steps[1:]])
    if stale:
        first = first.validated_replace(before_state=shared.ref("different-state"))
        candidate = candidate.validated_replace(initial_state=first.before_state, steps=[first, *candidate.steps[1:]])
    dependency = OwnerResult(record_id="candidate-owner", revision="1", owner_id="wi_sequence", operation="search",
        call=shared.ref("candidate-call"), context=inv.call.context, outcome="succeeded", candidate=candidate)
    call = inv.call.validated_replace(dependencies=[*inv.call.dependencies, dependency])
    inv = replace(inv, call=call)
    req = req.validated_replace(invocation=call.as_reference())
    binding = safety.bind_safety_applicability(lambda _: req, projection_revision="synthetic")
    if stale:
        with pytest.raises(ValueError, match="state differs"):
            binding.run(inv)
    else:
        assert binding.run(inv).result.context_ready


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("stop", ["cancelled", "budget_limited"])
def test_stops_preserve_completed_payloads_without_readiness(tmp_path, after, stop):
    ticks = []
    def tick():
        ticks.append(1)
        return len(ticks)
    control = RunControl(cancelled=lambda: tick() > (1 if after else 0)) if stop == "cancelled" else RunControl(
        clock=tick, deadline=2. if after else 1.)
    inv, req = workflow_case(tmp_path, control=control)
    result = safety.bind_safety_applicability(lambda _: req, projection_revision="test").run(inv).result
    assert result.outcome == stop and not result.context_ready
    assert bool(result.payloads) == after


def test_exported_schemas_and_synthetic_example_match_runtime():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root/"docs/SAFETY_APPLICABILITY_AND_CONTROLS_INDEX.json").read_text())
    assert index["name"] == safety.BUBBLE_NAME and index["implementation_revision"] == safety.IMPLEMENTATION_REVISION
    for item in index["schemas"]:
        assert json.loads((root/item["path"]).read_text()) == getattr(safety, item["class_name"]).model_json_schema()
    for item in index["examples"]:
        req = safety.SafetyRequest.model_validate_json((root/item["path"]).read_text())
        assert safety.evaluate_safety(req).status == "evaluated"
