"""Synthetic registry facts only: no real legal rules or compliance conclusions."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import safety_rule_registry as sr
import test_wi_complete_contracts as shared
import test_wi_operation_context as workflow_samples
from work_instruction.plan import RunControl

NOW = datetime(2026, 11, 26, tzinfo=timezone.utc)
CHECKS = {
    "source_review": ["identity", "version", "classification", "scope", "effective_dates"],
    "rule_review": ["citations", "structured_rule", "scope", "authority", "effective_dates"],
    "lifecycle_review": ["identity", "scope", "effective_dates", "supersession"],
    "policy_adoption_review": ["authority", "scope", "effective_dates", "adoption"],
}
AUTHORITIES = [
    ("binding_requirement", "binding_requirement"), ("advisory_guidance", "advisory"),
    ("manufacturer_instruction", "manufacturer_instruction"), ("safety_data_sheet", "product_information"),
    ("internal_document", "internal_reference"), ("company_policy", "company_policy"),
]


def scope(**updates):
    return sr.DeclaredScope(jurisdictions=[dict(country="US", subdivision="SYNTHETIC", coverage="state_plan",
        authority="Synthetic test authority; not a real regulation", basis="Explicit test scope only")],
        industries=["synthetic-assembly"], industry_coverage="listed", site_ids=["test-site"],
        description="Synthetic site scope; not a legal applicability determination", evidence=[shared.ref("scope")]).validated_replace(**updates)


def review(subject, reviewer, purpose, **updates):
    return sr.Review(record_id="review:" + subject.record_id, revision=subject.revision, subject=subject.as_reference(),
        purpose=purpose, reviewer=reviewer.as_reference(), scope=subject.scope, outcome="approved",
        reviewed_at=NOW-timedelta(days=1), valid_until=NOW+timedelta(days=30), checks=CHECKS[purpose],
        evidence=[shared.ref("review-evidence")], rationale="Explicit synthetic review of this exact record").validated_replace(**updates)


def request(*, source_class="binding_requirement", authority="binding_requirement", context=None):
    ctx = context or shared.context()
    declared = scope()
    document = sr.SourceDocument(record_id="document", revision="1", document_id="synthetic-document-family",
        title="SYNTHETIC TEST DOCUMENT", source_class=source_class, edition="test-edition-1",
        captured_record=shared.ref("document-bytes"), location="synthetic://test-document", retrieved_at=NOW-timedelta(days=4),
        retrieved_by=shared.ref("provider"), retrieval_method="Supplied captured test bytes", scope=declared,
        effective_from=NOW-timedelta(days=10))
    rule = sr.RuleCandidate(record_id="rule", revision="1", rule_id="synthetic-rule-family", structured_rule_version="1",
        source=document.as_reference(), authority=authority, scope=declared, statement="Synthetic conditional test instruction",
        effective_from=NOW-timedelta(days=10), citations=[dict(citation_id="citation", document=document.as_reference(),
            section="TEST section 1", page=1, quoted_text="Synthetic test content")],
        extraction=dict(method="authored", producer="test-source-owner", implementation_version="test-1", extracted_at=NOW-timedelta(days=3)),
        required_facts=[dict(fact_id="test-condition", description="Supplied synthetic task condition", provider_role="test-site-owner",
            subject_kind="task", value_kind="boolean")],
        applicability=sr.Predicate(fact_id="test-condition", operator="equals", expected=True),
        controls=[dict(control_id="test-control", description="Synthetic control definition", phase="test phase",
            required_evidence_ids=["test-evidence"], citation_ids=["citation"])],
        evidence_definitions=[dict(evidence_id="test-evidence", description="Synthetic evidence definition",
            provider_role="test-evidence-owner", acceptance_criteria="Supplied test acceptance criteria", validity_requirement="Supplied test validity scope")])
    reviewer = sr.Reviewer(record_id="reviewer", revision="1", identity=shared.ref("provider"), role="Synthetic responsible reviewer",
        organization="Synthetic organization", purposes=list(CHECKS), scope=declared)
    return sr.RegistryRequest(record_id="registry-request", revision="1", context=ctx, as_of=NOW, declared_scope=declared,
        inputs=[sr.RegistryInput(record=shared.ref(name), sources=ctx.sources) for name in
            ("scope", "document-bytes", "provider", "review-evidence", "adoption", "change", "conflict")],
        sources=[document], rules=[rule], reviewers=[reviewer],
        reviews=[review(document, reviewer, "source_review"), review(rule, reviewer, "rule_review")])


def replace_rule(req, rule, *, reviewed=True):
    reviews = [r for r in req.reviews if r.subject != req.rules[0].as_reference()]
    if reviewed:
        reviews.append(review(rule, req.reviewers[0], "rule_review"))
    return req.validated_replace(rules=[rule], reviews=reviews)


def replace_source(req, source):
    rule = req.rules[0].validated_replace(source=source.as_reference(),
        citations=[c.validated_replace(document=source.as_reference()) for c in req.rules[0].citations])
    return req.validated_replace(sources=[source], rules=[rule],
        reviews=[review(source, req.reviewers[0], "source_review"), review(rule, req.reviewers[0], "rule_review")])


def add_adoption(req, **changes):
    adoption = sr.PolicyAdoption(record_id="adoption-record", revision="1", policy=req.rules[0].as_reference(),
        scope=req.declared_scope, adopting_authority=shared.ref("provider"), adopted_at=NOW-timedelta(days=3),
        effective_from=NOW-timedelta(days=2), evidence=[shared.ref("adoption")]).validated_replace(**changes)
    return req.validated_replace(adoptions=[adoption],
        reviews=[*req.reviews, review(adoption, req.reviewers[0], "policy_adoption_review")])


def add_change(req, subject, action, replacement=None, **changes):
    change = sr.LifecycleChange(record_id="change:" + subject.record_id + ":" + subject.revision, revision="1", subject=subject.as_reference(),
        action=action, replacement=replacement.as_reference() if replacement else None, effective_at=NOW-timedelta(hours=1),
        scope=subject.scope, evidence=[shared.ref("change")], rationale="Explicit synthetic lifecycle decision").validated_replace(**changes)
    return req.validated_replace(lifecycle=[*req.lifecycle, change],
        reviews=[*req.reviews, review(change, req.reviewers[0], "lifecycle_review")])


def two_versions(req, *, source=False, reviewed=True):
    old = req.sources[0] if source else req.rules[0]
    new = old.validated_replace(revision="2", **({"edition": "test-edition-2"} if source else {"structured_rule_version": "2", "statement": "Revised synthetic test statement"}))
    reviews = [*req.reviews]
    if reviewed:
        reviews.append(review(new, req.reviewers[0], "source_review" if source else "rule_review"))
    return req.validated_replace(**{"sources" if source else "rules": [old, new], "reviews": reviews}), new


def codes(snapshot):
    return {i.code for i in snapshot.issues}


def test_reviewed_snapshot_is_lossless_deterministic_and_not_safety_approval():
    req = request()
    result = sr.resolve_rule_registry(req)
    assert result.status == "reviewed_snapshot" and result.candidates == (req.rules[0].as_reference(),)
    assert result.request == req
    assert result.rules[0].review_status == "reviewed"
    assert result.applicability_owner == "cad_osha" and result.applicability_evaluation == "not_performed"
    assert result.hazard_coverage == "not_established" and result.compliance == "not_assessed"
    assert result.source_authentication == "not_performed"
    assert sr.RegistrySnapshot.model_validate_json(result.model_dump_json()) == result
    assert sr.resolve_rule_registry(req).fingerprint() == result.fingerprint()


@pytest.mark.parametrize("source_class,authority", AUTHORITIES)
def test_authority_classes_are_preserved_without_promotion(source_class, authority):
    req = request(source_class=source_class, authority=authority)
    if authority == "company_policy":
        req = add_adoption(req)
    result = sr.resolve_rule_registry(req)
    assert result.status == "reviewed_snapshot"
    assert result.request.sources[0].source_class == source_class and result.request.rules[0].authority == authority
    if authority != "binding_requirement":
        with pytest.raises(ValueError, match="authority"):
            replace_rule(req.validated_replace(adoptions=[], reviews=[r for r in req.reviews if r.purpose != "policy_adoption_review"]),
                req.rules[0].validated_replace(authority="binding_requirement"))


@pytest.mark.parametrize("method", ["authored", "parser", "model_assisted"])
def test_all_extraction_methods_remain_draft_without_exact_rule_review(method):
    req = request()
    rule = req.rules[0].validated_replace(extraction=req.rules[0].extraction.validated_replace(method=method,
        model_identifier="synthetic-model-version" if method=="model_assisted" else None))
    result = sr.resolve_rule_registry(replace_rule(req, rule, reviewed=False))
    assert result.rules[0].status == result.rules[0].review_status == "draft"
    assert not result.candidates and result.status == "needs_information"
    assert result.review_requests and result.hazard_coverage == "not_established"


@pytest.mark.parametrize("fault", ["missing", "expired", "future", "before_extraction", "generic_checks", "limited", "scope", "reviewer_scope", "reviewer_role"])
def test_generic_stale_unscoped_or_incomplete_reviews_cannot_approve_rules(fault):
    req = request()
    old = req.reviews[1]
    changes = {
        "expired": dict(valid_until=NOW), "future": dict(reviewed_at=NOW+timedelta(days=1)),
        "before_extraction": dict(reviewed_at=NOW-timedelta(days=5)), "generic_checks": dict(checks=["identity"]),
        "limited": dict(limitations=["Applicability interpretation not reviewed"]),
        "scope": dict(scope=scope(site_ids=["another-site"])),
    }
    if fault == "missing":
        req = req.validated_replace(reviews=[req.reviews[0]])
    elif fault in changes:
        req = req.validated_replace(reviews=[req.reviews[0], old.validated_replace(**changes[fault])])
    else:
        reviewer = req.reviewers[0].validated_replace(**({"scope": scope(site_ids=["another-site"])} if fault=="reviewer_scope" else {"purposes": ["source_review"]}))
        req = req.validated_replace(reviewers=[reviewer], reviews=[r.validated_replace(reviewer=reviewer.as_reference()) for r in req.reviews])
    result = sr.resolve_rule_registry(req)
    assert result.rules[0].review_status == "draft" and not result.candidates


@pytest.mark.parametrize("fault", ["rule_content", "source_content", "reviewer", "input_hash", "citation_source", "purpose"])
def test_exact_version_bindings_reject_stale_or_relabelled_references(fault):
    req = request()
    with pytest.raises(ValueError):
        if fault=="rule_content": req.validated_replace(rules=[req.rules[0].validated_replace(statement="Changed after review")])
        elif fault=="source_content": req.validated_replace(sources=[req.sources[0].validated_replace(edition="other")])
        elif fault=="reviewer": req.validated_replace(reviewers=[req.reviewers[0].validated_replace(revision="2")])
        elif fault=="input_hash":
            row=req.inputs[0]
            req.validated_replace(inputs=[row.validated_replace(sources=[row.sources[0].validated_replace(content_sha256="f"*64)]), *req.inputs[1:]])
        elif fault=="citation_source":
            req.rules[0].validated_replace(citations=[req.rules[0].citations[0].validated_replace(document=shared.ref("other-document"))])
        else:
            req.validated_replace(reviews=[req.reviews[0], req.reviews[1].validated_replace(purpose="source_review")])


@pytest.mark.parametrize("change", [dict(coverage="unresolved"), dict(authority=None), dict(basis=None), dict(coverage="national")])
def test_unknown_us_coverage_is_reported_instead_of_assuming_federal_rules(change):
    req = request()
    jur = req.declared_scope.jurisdictions[0].validated_replace(**change)
    result = sr.resolve_rule_registry(req.validated_replace(declared_scope=req.declared_scope.validated_replace(jurisdictions=[jur])))
    assert "unresolved_declared_scope" in codes(result) and result.status == "needs_information"


@pytest.mark.parametrize("coverage", ["federal", "state_plan", "mixed"])
def test_declared_federal_and_state_plan_context_is_preserved_not_evaluated(coverage):
    req = request()
    jur = req.declared_scope.jurisdictions[0].validated_replace(coverage=coverage)
    result = sr.resolve_rule_registry(req.validated_replace(declared_scope=req.declared_scope.validated_replace(jurisdictions=[jur])))
    assert result.request.declared_scope.jurisdictions[0].coverage == coverage
    assert result.applicability_evaluation == "not_performed"
    # The registry preserves candidate scopes; it does not choose legal applicability.
    assert result.candidates == (req.rules[0].as_reference(),)


@pytest.mark.parametrize("field", ["effective_from", "effective_until", "retrieved_at"])
def test_source_effective_and_retrieval_dates_control_current_candidates(field):
    req = request()
    value = NOW if field=="effective_until" else NOW+timedelta(days=1)
    result = sr.resolve_rule_registry(replace_source(req, req.sources[0].validated_replace(**{field:value})))
    assert not result.candidates and result.status == "needs_information"


def test_timezone_is_required_and_equivalent_instants_have_same_identity():
    req = request()
    with pytest.raises(ValidationError): req.validated_replace(as_of=NOW.replace(tzinfo=None))
    assert req.validated_replace(as_of=NOW.astimezone(timezone(timedelta(hours=-5)))).fingerprint() == req.fingerprint()


@pytest.mark.parametrize("field", ["citation", "fact", "operand", "evidence", "control_citation", "not_arity"])
def test_structured_rule_references_and_predicate_meanings_are_checked(field):
    rule = request().rules[0]
    with pytest.raises(ValidationError):
        if field=="citation": rule.citations[0].validated_replace(section=None,page=None)
        elif field=="fact": rule.validated_replace(applicability=sr.Predicate(fact_id="invented",operator="exists"))
        elif field=="operand": rule.validated_replace(applicability=sr.Predicate(fact_id="test-condition",operator="at_least",expected=1.))
        elif field=="evidence": rule.validated_replace(controls=[rule.controls[0].validated_replace(required_evidence_ids=["missing"])])
        elif field=="control_citation": rule.validated_replace(controls=[rule.controls[0].validated_replace(citation_ids=["missing"])])
        else: sr.PredicateGroup(operator="not",children=[rule.applicability,rule.applicability])


def test_predicate_tree_is_retained_for_next_owner_without_evaluation():
    req = request()
    tree = sr.PredicateGroup(operator="all", children=[req.rules[0].applicability,
        sr.PredicateGroup(operator="not", children=[sr.Predicate(fact_id="test-condition",operator="equals",expected=False)])])
    req = replace_rule(req, req.rules[0].validated_replace(applicability=tree))
    result = sr.resolve_rule_registry(req)
    assert result.status=="reviewed_snapshot" and result.request.rules[0].applicability==tree
    assert result.applicability_evaluation=="not_performed"


def test_reviewed_advisory_section_is_not_promoted_by_its_binding_document_class():
    req=request()
    result=sr.resolve_rule_registry(replace_rule(req,req.rules[0].validated_replace(authority="advisory")))
    assert result.status=="reviewed_snapshot"
    assert result.request.sources[0].source_class=="binding_requirement"
    assert result.request.rules[0].authority=="advisory"


def test_quantity_predicate_preserves_units_but_rejects_incompatible_meaning():
    req=request()
    rule=req.rules[0]
    facts=[sr.FactDefinition(fact_id="load",description="Synthetic source load limit",provider_role="source-owner",
        subject_kind="task",value_kind="quantity",quantity_kind="mass")]
    rule=rule.validated_replace(required_facts=facts,applicability=sr.Predicate(fact_id="load",operator="at_least",
        expected=sr.Quantity(value=2.,unit="kg",quantity_kind="mass")))
    result=sr.resolve_rule_registry(replace_rule(req,rule))
    assert result.request.rules[0].applicability.expected.unit=="kg"
    with pytest.raises(ValueError):
        rule.validated_replace(applicability=sr.Predicate(fact_id="load",operator="at_least",
            expected=sr.Quantity(value=2.,unit="N",quantity_kind="mass")))


@pytest.mark.parametrize("fault", ["missing", "unreviewed", "future", "expired", "wrong_site", "withdrawn"])
def test_company_adoption_is_exact_scoped_dated_and_separate_from_rule_review(fault):
    req = request(source_class="company_policy", authority="company_policy")
    if fault != "missing":
        req = add_adoption(req, **({"effective_from":NOW+timedelta(days=1)} if fault=="future" else
            {"effective_until":NOW} if fault=="expired" else {"scope":scope(site_ids=["other-site"])} if fault=="wrong_site" else {}))
        if fault=="unreviewed":
            req=req.validated_replace(reviews=[r for r in req.reviews if r.purpose!="policy_adoption_review"])
        elif fault=="withdrawn":
            req=add_change(req,req.adoptions[0],"withdraw")
    result=sr.resolve_rule_registry(req)
    assert result.rules[0].status=="unadopted_policy" and not result.candidates
    assert any(r.responsible_role=="source_and_site_reviewers" for r in result.review_requests)


@pytest.mark.parametrize("source", [False, True])
def test_concurrent_versions_require_explicit_supersession_and_do_not_choose_latest(source):
    req,new=two_versions(request(),source=source)
    result=sr.resolve_rule_registry(req)
    assert not result.candidates
    assert ("concurrent_source_versions" if source else "concurrent_rule_versions") in codes(result)
    assert len(result.request.sources if source else result.request.rules)==2


def test_reviewed_supersession_preserves_old_rule_and_uses_only_reviewed_replacement():
    req,new=two_versions(request())
    req=add_change(req,req.rules[0],"supersede",new)
    result=sr.resolve_rule_registry(req)
    assert result.status=="reviewed_snapshot" and result.candidates==(new.as_reference(),)
    assert result.rules[0].status=="superseded" and result.request.rules[0].revision=="1"
    req=req.validated_replace(reviews=[r for r in req.reviews if r.subject!=new.as_reference()])
    result=sr.resolve_rule_registry(req)
    assert not result.candidates and result.rules[0].status=="superseded"
    assert result.rules[1].review_status=="draft"  # No fallback to the old requirement.


@pytest.mark.parametrize("action", ["archive", "withdraw"])
@pytest.mark.parametrize("source", [False, True])
def test_retired_sources_and_rules_are_kept_as_history(action, source):
    req=request()
    req=add_change(req,req.sources[0] if source else req.rules[0],action)
    result=sr.resolve_rule_registry(req)
    assert not result.candidates and result.rules[0].status==("archived" if action=="archive" else "withdrawn")
    assert result.request.rules[0]==req.rules[0]


def test_expired_lifecycle_review_does_not_reactivate_a_retired_rule():
    req=request()
    req=add_change(req,req.rules[0],"archive")
    lifecycle_review=req.reviews[-1].validated_replace(valid_until=NOW-timedelta(hours=2))
    req=req.validated_replace(reviews=[*req.reviews[:-1],lifecycle_review])
    assert sr.resolve_rule_registry(req).rules[0].status=="archived"


def test_future_and_unreviewed_lifecycle_changes_do_not_silently_remove_current_rules():
    req=request()
    req=add_change(req,req.rules[0],"archive",effective_at=NOW+timedelta(days=1))
    assert sr.resolve_rule_registry(req).rules[0].status=="reviewed_candidate"
    change=req.lifecycle[0].validated_replace(effective_at=NOW-timedelta(hours=1))
    req=req.validated_replace(lifecycle=[change],reviews=req.reviews[:-1])
    result=sr.resolve_rule_registry(req)
    assert "unreviewed_lifecycle_change" in codes(result) and result.status=="needs_information"


def test_supersession_cycles_and_unrelated_replacements_are_rejected():
    req,new=two_versions(request())
    req=add_change(req,req.rules[0],"supersede",new)
    with pytest.raises(ValueError,match="Cyclic"):
        add_change(req,new,"supersede",req.rules[0])
    other=new.validated_replace(rule_id="another-family")
    req=request().validated_replace(rules=[request().rules[0],other])
    with pytest.raises(ValueError,match="family"):
        add_change(req,req.rules[0],"supersede",other)


@pytest.mark.parametrize("kind", ["authority", "applicability", "source_version", "rule_version"])
def test_reported_conflicts_remain_explicit_despite_generic_approvals(kind):
    req=request()
    conflict=sr.ReportedConflict(record_id="reported-conflict",revision="1",kind=kind,
        subjects=[req.sources[0].as_reference(),req.rules[0].as_reference()],scope=req.declared_scope,
        description="Synthetic unresolved conflict; no weaker rule may be selected",evidence=[shared.ref("conflict")],
        reported_at=NOW,responsible_role="source_and_site_reviewers")
    result=sr.resolve_rule_registry(req.validated_replace(conflicts=[conflict]))
    assert not result.candidates and result.status=="needs_information"
    assert result.request.conflicts[0].status=="unresolved" and result.review_requests
    with pytest.raises(ValidationError): req.reviews[0].validated_replace(waiver="granted")


def test_contradictory_current_review_decisions_are_not_arbitrarily_ranked():
    req=request()
    opposite=req.reviews[1].validated_replace(record_id="other-review",outcome="rejected")
    result=sr.resolve_rule_registry(req.validated_replace(reviews=[*req.reviews,opposite]))
    assert result.rules[0].review_status=="conflicted" and not result.candidates


def test_empty_registry_and_missing_predicates_never_establish_safety():
    empty=request().validated_replace(sources=[],rules=[],reviews=[])
    result=sr.resolve_rule_registry(empty)
    assert "no_reviewed_rule_candidates" in codes(result) and result.hazard_coverage=="not_established"
    req=request()
    assert not sr.resolve_rule_registry(replace_rule(req,req.rules[0].validated_replace(applicability=None))).candidates


@pytest.mark.parametrize("field", ["status", "candidates", "issues", "rules", "hazard_coverage"])
def test_serialized_results_cannot_promote_drafts_or_certify_coverage(field):
    req=request().validated_replace(reviews=[])
    result=sr.resolve_rule_registry(req)
    data=result.model_dump(mode="json")
    if field=="status": data[field]="reviewed_snapshot"
    elif field=="candidates": data[field]=[req.rules[0].as_reference().model_dump(mode="json")]
    elif field=="hazard_coverage": data[field]="complete"
    else: data[field]=[]
    with pytest.raises(ValidationError): sr.RegistrySnapshot.model_validate(data)


@pytest.mark.parametrize("kind", ["finding", "control_requirement", "instruction"])
def test_rule_changes_invalidate_registered_dependencies_without_rewriting_history(kind):
    req=request()
    previous=sr.resolve_rule_registry(req)
    new=req.rules[0].validated_replace(revision="2",structured_rule_version="2",statement="Revised synthetic requirement")
    current=sr.resolve_rule_registry(replace_rule(req,new))
    dep=sr.DependentArtifact(record=shared.ref("dependent"),kind=kind,registry_snapshot=previous.as_reference())
    invalidation=sr.registry_invalidation(previous,current,(dep,))
    assert invalidation.invalidated==(dep,) and invalidation.history=="preserved"
    assert previous.request.rules[0].revision=="1"
    assert not sr.registry_invalidation(previous,previous,(dep,)).invalidated
    with pytest.raises(ValueError,match="stale"): previous.assert_current(current.request)
    event=sr.registry_event(current,event_id="event",run_id="run",attempt_id="attempt",timestamp=NOW,
        clock_session_id="clock",elapsed_ns=1,invalidation=invalidation)
    assert event.owner_id=="safety_sources" and "safety_registry_changed" in {d.code for d in event.diagnostics}


def workflow_case(tmp_path, operation="early_context", control=None):
    inv=workflow_samples.invocation(tmp_path,operation=operation,control=control)
    inv=replace(inv,call=inv.call.validated_replace(owner_id="safety_sources"))
    req=request(context=inv.call.context).validated_replace(invocation=inv.call.as_reference())
    return inv,req


@pytest.mark.parametrize("operation", ["early_context","state_context"])
def test_existing_workflow_binding_returns_real_registry_payloads(tmp_path,operation):
    inv,req=workflow_case(tmp_path,operation)
    result=sr.bind_safety_rule_registry(lambda _:req,projection_revision="synthetic-projection").run(inv).result
    assert result.outcome=="succeeded" and result.context_ready
    snapshot=sr.RegistrySnapshot.model_validate_json(result.payloads[0].data_json)
    assert snapshot.request==req and snapshot.applicability_evaluation=="not_performed"
    req=req.validated_replace(reviews=[])
    result=sr.bind_safety_rule_registry(lambda _:req,projection_revision="draft-projection").run(inv).result
    assert result.outcome=="needs_information" and not result.context_ready and result.payloads


@pytest.mark.parametrize("mismatch", ["call", "context", "owner"])
def test_workflow_rejects_stale_or_misrouted_projections(tmp_path,mismatch):
    inv,req=workflow_case(tmp_path)
    if mismatch=="call": req=req.validated_replace(invocation=shared.ref("old-call"))
    elif mismatch=="context": req=req.validated_replace(context=req.context.validated_replace(assembly_revision="old"))
    else: inv=replace(inv,call=inv.call.validated_replace(owner_id="handling_context"))
    with pytest.raises(ValueError): sr.bind_safety_rule_registry(lambda _:req,projection_revision="test").run(inv)


@pytest.mark.parametrize("stop", ["cancelled","budget_limited"])
@pytest.mark.parametrize("after", [False,True])
def test_stops_preserve_completed_snapshots_without_readiness(tmp_path,stop,after):
    calls=[]
    def tick():
        calls.append(1)
        return len(calls)
    control=RunControl(cancelled=lambda:tick()>(1 if after else 0)) if stop=="cancelled" else RunControl(clock=tick,deadline=2. if after else 1.)
    inv,req=workflow_case(tmp_path,control=control)
    result=sr.bind_safety_rule_registry(lambda _:req,projection_revision="test").run(inv).result
    assert result.outcome==stop and not result.context_ready
    assert bool(result.payloads)==after


def test_exported_schema_and_synthetic_example_match_runtime():
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/"docs/SAFETY_SOURCES_AND_RULE_REGISTRY_INDEX.json").read_text())
    assert index["name"]==sr.BUBBLE_NAME
    for spec in index["schemas"]:
        assert json.loads((root/spec["path"]).read_text())==getattr(sr,spec["class_name"]).model_json_schema()
    for spec in index["examples"]:
        example=getattr(sr,spec["class_name"]).model_validate_json((root/spec["path"]).read_text())
        assert sr.resolve_rule_registry(example).status=="reviewed_snapshot"
