"""Focused phase-evidence and actual-site regressions; synthetic records only."""
from dataclasses import replace

import pytest
from pydantic import ValidationError

import osha_safety_bridge as safety
import safety_rule_registry as registry
import workplace_context as workplace
import test_wi_safety_applicability as samples
import test_wi_safety_rule_registry as registry_samples
import test_wi_complete_contracts as shared


@pytest.mark.parametrize("original,expanded", [
    ("planning", "both"), ("execution", "both"),
    ("planning", "execution"), ("execution", "planning"),
])
def test_unchanged_receipt_cannot_verify_a_new_phase(original, expanded):
    req = samples.request(phase=original)
    previous = safety.evaluate_safety(req)
    current = req.validated_replace(timings=[req.timings[0].validated_replace(required_for=expanded)],
        prior_requirements=[previous.controls[0].requirement] if expanded == "both" else [])
    result = safety.evaluate_safety(current)
    assert current.submissions[0].receipts == req.submissions[0].receipts
    assert result.controls[0].declared_state == "verified"
    assert result.controls[0].evidence_state == "unresolved"
    assert result.controls[0].missing_evidence == ("test-evidence",)
    assert bool(result.open_execution) == (expanded in {"execution", "both"})
    assert result.status == ("evaluated" if expanded == "execution" else "needs_information")
    assert safety.SafetyResult.model_validate_json(result.model_dump_json()) == result


def registry_sites(req, *, source_sites=(), rule_sites=(), declared_sites=("site-1", "site-2")):
    old = req.registry.request
    actual = old.declared_scope.validated_replace(site_ids=declared_sites)
    document = old.sources[0].validated_replace(scope=old.sources[0].scope.validated_replace(site_ids=source_sites))
    rule = old.rules[0].validated_replace(scope=old.rules[0].scope.validated_replace(site_ids=rule_sites),
        source=document.as_reference(),
        citations=[c.validated_replace(document=document.as_reference()) for c in old.rules[0].citations])
    source_reviewer = old.reviewers[0].validated_replace(record_id="source-reviewer", scope=document.scope)
    rule_reviewer = old.reviewers[0].validated_replace(record_id="rule-reviewer", scope=rule.scope)
    updated = old.validated_replace(declared_scope=actual, sources=[document], rules=[rule],
        reviewers=[source_reviewer, rule_reviewer],
        reviews=[registry_samples.review(document, source_reviewer, "source_review"),
                 registry_samples.review(rule, rule_reviewer, "rule_review")])
    snapshot = registry.resolve_rule_registry(updated)
    scope = req.evidence_scope().validated_replace(registry=snapshot.as_reference())
    key = safety.ControlKey(source=rule.as_reference(), control_id="test-control")
    return req.validated_replace(registry=snapshot,
        facts=[f.validated_replace(rule=rule.as_reference(), scope=scope) for f in req.facts],
        timings=[t.validated_replace(control=key, scope=scope) for t in req.timings],
        submissions=[s.validated_replace(control=key,
            receipts=[r.validated_replace(control=key, scope=scope) for r in s.receipts]) for s in req.submissions])


@pytest.mark.parametrize("source_sites,rule_sites,expected", [
    ([], ["site-2"], "not_applicable"),
    (["site-2"], [], "not_applicable"),
    (["site-2"], ["site-1"], "not_applicable"),
    (["site-1"], ["site-2"], "not_applicable"),
    ([], ["site-1"], "applicable"),
    (["site-1"], [], "applicable"),
    (["site-1", "site-2"], ["site-1", "site-2"], "applicable"),
    ([], [], "applicable"),
])
def test_source_and_rule_sites_are_matched_to_the_actual_task(source_sites, rule_sites, expected):
    req = registry_sites(samples.request(), source_sites=source_sites, rule_sites=rule_sites)
    result = safety.evaluate_safety(req)
    assert req.workplace.request.scope.site.target_id == "site-1"
    assert req.registry.request.declared_scope.site_ids == ("site-1", "site-2")
    assert req.registry.status == "reviewed_snapshot"
    assert result.findings[0].applicability == expected
    assert bool(result.controls) == (expected == "applicable")
    assert result.status == "evaluated"
    assert result.request.registry == req.registry


def test_missing_actual_site_cannot_be_inferred_from_the_registry():
    req = samples.request()
    original = req.workplace.request
    result = workplace.normalize_workplace_context(original.validated_replace(scope=original.scope.validated_replace(site=None)))
    scope = req.evidence_scope().validated_replace(workplace=result.as_reference(), handling=None)
    req = req.validated_replace(workplace=result, handling=None, handling_applicability="not_applicable",
        handling_basis=[shared.ref("classification")],
        facts=[f.validated_replace(scope=scope) for f in req.facts],
        timings=[t.validated_replace(scope=scope) for t in req.timings],
        submissions=[s.validated_replace(receipts=[r.validated_replace(scope=scope) for r in s.receipts]) for s in req.submissions])
    result = safety.evaluate_safety(req)
    assert result.findings[0].applicability == "insufficient_information"
    assert result.status == "needs_information"


def test_phase_expansion_stays_open_in_the_actual_workflow_handoff(tmp_path):
    inv, req = samples.workflow_case(tmp_path)
    previous = safety.evaluate_safety(req)
    prior = previous.controls[0].requirement
    call = inv.call.validated_replace(requirements=[prior])
    inv = replace(inv, call=call)
    req = req.validated_replace(invocation=call.as_reference(), prior_requirements=[prior],
        timings=[req.timings[0].validated_replace(required_for="both")])
    result = safety.bind_safety_applicability(lambda _: req, projection_revision="regression").run(inv).result
    assert result.outcome == "needs_information" and not result.context_ready
    assert result.requirements[0].evidence_state == "unresolved"
    assert result.requirement_assessments[0].outcome == "unresolved"
    snapshot = safety.SafetyResult.model_validate_json(result.payloads[0].data_json)
    assert snapshot.open_execution == (snapshot.controls[0].requirement.requirement_id,)


@pytest.mark.parametrize("split", [False, True])
def test_original_current_evidence_can_explicitly_cover_both_phases(split):
    req = samples.request(phase="both")
    if split:
        receipt = req.submissions[0].receipts[0]
        execution = receipt.validated_replace(record_id="execution-receipt", assessed_phases=["execution"],
            evidence=[shared.ref("execution-report")])
        req = req.validated_replace(inputs=[*req.inputs, safety.SafetyInput(record=shared.ref("execution-report"), sources=req.context.sources)],
            submissions=[req.submissions[0].validated_replace(receipts=[
                receipt.validated_replace(assessed_phases=["planning"]), execution])])
    result = safety.evaluate_safety(req)
    assert result.status == "evaluated" and result.controls[0].evidence_state == "verified"
    assert not result.open_execution and not result.controls[0].missing_evidence
    assert [o.assessed_phases for o in result.controls[0].evidence] == [
        r.assessed_phases for r in req.submissions[0].receipts]
    assert result.controls[0].requirement.evidence_references == tuple(r.as_reference() for r in req.submissions[0].receipts)


def test_phase_coverage_is_required_for_each_evidence_definition():
    req = samples.request(phase="both")
    rule = req.registry.request.rules[0]
    definition = rule.evidence_definitions[0].validated_replace(evidence_id="second-proof")
    rule = rule.validated_replace(evidence_definitions=[*rule.evidence_definitions, definition],
        controls=[rule.controls[0].validated_replace(required_evidence_ids=["test-evidence", "second-proof"])])
    req = samples.rebind_rule(req, rule)
    original = req.submissions[0].receipts[0]
    planning = original.validated_replace(assessed_phases=["planning"])
    execution = original.validated_replace(record_id="second-receipt", evidence_id="second-proof", assessed_phases=["execution"])
    result = safety.evaluate_safety(req.validated_replace(submissions=[
        req.submissions[0].validated_replace(receipts=[planning, execution])]))
    assert result.controls[0].missing_evidence == ("test-evidence", "second-proof")
    assert result.controls[0].evidence_state == "unresolved" and result.open_execution


@pytest.mark.parametrize("phase", ["planning", "both"])
def test_legacy_receipt_does_not_inherit_the_current_obligation_phase(phase):
    data = samples.request(phase=phase).model_dump(mode="json")
    del data["submissions"][0]["receipts"][0]["assessed_phases"]
    req = safety.SafetyRequest.model_validate(data)
    assert req.submissions[0].receipts[0].outcome == "verified"
    assert req.submissions[0].receipts[0].assessed_phases == ()
    result = safety.evaluate_safety(req)
    assert result.controls[0].evidence_state == "unresolved" and result.status == "needs_information"
    assert result.controls[0].evidence[0].state == "unresolved"
    assert bool(result.open_execution) == (phase == "both")


@pytest.mark.parametrize("fault", ["expired", "wrong_scope", "failed"])
def test_new_execution_receipt_must_still_pass_original_validity_checks(fault):
    req = samples.request(phase="planning")
    planning = req.submissions[0].receipts[0]
    execution = planning.validated_replace(record_id="execution-receipt", assessed_phases=["execution"])
    if fault == "expired": execution = execution.validated_replace(validity=samples.validity(expires_at=samples.NOW))
    elif fault == "wrong_scope": execution = execution.validated_replace(scope=execution.scope.validated_replace(state=shared.ref("old-state")))
    else: execution = execution.validated_replace(outcome="failed")
    req = req.validated_replace(timings=[req.timings[0].validated_replace(required_for="both")],
        submissions=[req.submissions[0].validated_replace(receipts=[planning, execution])])
    result = safety.evaluate_safety(req)
    assert result.controls[0].evidence[0].state == "verified"
    assert result.controls[0].evidence[0].assessed_phases == ("planning",)
    assert result.controls[0].evidence_state == ("failed" if fault == "failed" else "unresolved")
    assert result.status == "needs_information" and result.open_execution


@pytest.mark.parametrize("rule_sites,expected", [(["site-1"], "applicable"), (["site-2"], "not_applicable")])
def test_actual_site_is_usable_when_registry_scope_has_no_site_restriction(rule_sites, expected):
    req = registry_sites(samples.request(), rule_sites=rule_sites, declared_sites=[])
    assert safety.evaluate_safety(req).findings[0].applicability == expected
    assert req.registry.request.declared_scope.site_ids == ()


def test_registry_that_explicitly_excludes_the_actual_site_is_still_rejected():
    with pytest.raises(ValueError, match="declared site differs"):
        registry_sites(samples.request(), declared_sites=["site-2"])


def test_other_site_rule_does_not_create_workflow_requirements(tmp_path):
    inv, req = samples.workflow_case(tmp_path)
    req = registry_sites(req, rule_sites=["site-2"])
    dependencies = []
    for dep in inv.call.dependencies:
        if dep.owner_id == "safety_sources":
            payload = dep.payloads[0].validated_replace(
                data_json=safety.canonical_json_bytes(req.registry.model_dump(mode="json")).decode(),
                evidence=[req.registry.as_reference()])
            dep = dep.validated_replace(payloads=[payload])
        dependencies.append(dep)
    call = inv.call.validated_replace(dependencies=dependencies)
    inv = replace(inv, call=call)
    req = req.validated_replace(invocation=call.as_reference())
    result = safety.bind_safety_applicability(lambda _: req, projection_revision="regression").run(inv).result
    assert result.outcome == "succeeded" and not result.requirements and not result.requirement_assessments
    snapshot = safety.SafetyResult.model_validate_json(result.payloads[0].data_json)
    assert snapshot.findings[0].applicability == "not_applicable"


def test_revision_one_snapshots_require_recomputation():
    result = safety.evaluate_safety(samples.request())
    assert result.implementation_revision == "wi-safety-applicability-2"
    data = result.model_dump(mode="json")
    data["implementation_revision"] = "wi-safety-applicability-1"
    with pytest.raises(ValidationError):
        safety.SafetyResult.model_validate(data)
