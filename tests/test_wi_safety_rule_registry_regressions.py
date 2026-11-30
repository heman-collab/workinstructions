"""Focused review/lifecycle regressions; all source records are synthetic."""
from datetime import timedelta

import pytest
from pydantic import ValidationError

import safety_rule_registry as sr
import test_wi_safety_rule_registry as samples


def review_subject(kind):
    req = samples.request()
    if kind == "source":
        return req, req.sources[0], "source_review"
    if kind == "rule":
        return req, req.rules[0], "rule_review"
    if kind == "adoption":
        req = samples.add_adoption(samples.request(source_class="company_policy", authority="company_policy"))
        return req, req.adoptions[0], "policy_adoption_review"
    req = samples.add_change(req, req.rules[0], "archive")
    return req, req.lifecycle[0], "lifecycle_review"


def adverse_review(req, subject, purpose, outcome="rejected", **updates):
    return samples.review(subject, req.reviewers[0], purpose,
        record_id="adverse-review", outcome=outcome,
        reviewed_at=samples.NOW-timedelta(minutes=30), **updates)


@pytest.mark.parametrize("kind", ["source", "rule", "adoption", "lifecycle"])
@pytest.mark.parametrize("outcome", ["rejected", "changes_requested"])
@pytest.mark.parametrize("annotation", ["limitations", "incomplete_checks"])
def test_scoped_adverse_decision_cannot_disappear_behind_approval(kind, outcome, annotation):
    req, subject, purpose = review_subject(kind)
    fields = ({"limitations": ["Interpretation disputed; correction required"]}
              if annotation == "limitations" else {"checks": []})
    adverse = adverse_review(req, subject, purpose, outcome, **fields)
    req = req.validated_replace(reviews=[*req.reviews, adverse])
    result = sr.resolve_rule_registry(req)
    assert result.status == "needs_information" and result.review_requests
    assert adverse in result.request.reviews
    if kind in {"source", "rule"}:
        row = result.sources[0] if kind == "source" else result.rules[0]
        assert row.review_status == "conflicted" and adverse.as_reference() in row.reviews
        assert not result.candidates
    elif kind == "adoption":
        assert result.rules[0].status == "unadopted_policy" and not result.candidates
    else:
        assert "unreviewed_lifecycle_change" in samples.codes(result)
        assert result.rules[0].status == "reviewed_candidate"  # Contested retirement is not applied.
    assert sr.RegistrySnapshot.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("outcome,expected", [("rejected", "rejected"), ("changes_requested", "draft")])
def test_adverse_decision_without_approval_preserves_its_meaning(outcome, expected):
    req = samples.request()
    adverse = adverse_review(req, req.rules[0], "rule_review", outcome,
        checks=[], limitations=["Review stopped when a defect was found"])
    result = sr.resolve_rule_registry(req.validated_replace(reviews=[req.reviews[0], adverse]))
    assert result.rules[0].review_status == expected
    assert result.rules[0].status == expected and not result.candidates
    assert result.status == "needs_information" and result.review_requests


@pytest.mark.parametrize("fault", ["expired", "future", "before_capture", "scope", "reviewer_role"])
def test_ineligible_adverse_decision_does_not_override_current_scoped_approval(fault):
    req = samples.request()
    adverse = adverse_review(req, req.rules[0], "rule_review", limitations=["Disputed"])
    if fault == "expired":
        adverse = adverse.validated_replace(valid_until=samples.NOW)
    elif fault == "future":
        adverse = adverse.validated_replace(reviewed_at=samples.NOW+timedelta(days=1))
    elif fault == "before_capture":
        adverse = adverse.validated_replace(reviewed_at=samples.NOW-timedelta(days=5))
    elif fault == "scope":
        adverse = adverse.validated_replace(scope=samples.scope(site_ids=["other-site"]))
    else:
        other = req.reviewers[0].validated_replace(record_id="other-reviewer", purposes=["source_review"])
        req = req.validated_replace(reviewers=[*req.reviewers, other])
        adverse = adverse.validated_replace(reviewer=other.as_reference())
    result = sr.resolve_rule_registry(req.validated_replace(reviews=[*req.reviews, adverse]))
    assert result.status == "reviewed_snapshot" and result.candidates == (req.rules[0].as_reference(),)
    assert adverse.as_reference() in result.rules[0].reviews


def superseded_then_archived(req, *, source=False):
    req, new = samples.two_versions(req, source=source)
    old = req.sources[0] if source else req.rules[0]
    if source:
        rule = req.rules[0].validated_replace(revision="2", structured_rule_version="2",
            source=new.as_reference(),
            citations=[c.validated_replace(document=new.as_reference()) for c in req.rules[0].citations])
        req = req.validated_replace(rules=[*req.rules, rule],
            reviews=[*req.reviews, samples.review(rule, req.reviewers[0], "rule_review")])
    req = samples.add_change(req, old, "supersede", new, effective_at=samples.NOW-timedelta(hours=2))
    return samples.add_change(req, old, "archive", record_id="archive-old",
        effective_at=samples.NOW-timedelta(hours=1))


@pytest.mark.parametrize("source", [False, True])
def test_supersession_then_archive_preserves_history_without_false_conflict(source):
    req = superseded_then_archived(samples.request(), source=source)
    for supplied in (req, req.validated_replace(lifecycle=list(reversed(req.lifecycle)))):
        result = sr.resolve_rule_registry(supplied)
        assert result.status == "reviewed_snapshot"
        assert result.candidates == (req.rules[1].as_reference(),)
        old = result.sources[0] if source else result.rules[0]
        assert old.status == "archived"
        assert set(old.lifecycle) == {c.as_reference() for c in req.lifecycle}
        assert result.request.lifecycle == supplied.lifecycle
        assert result.request.lifecycle[0].replacement == supplied.lifecycle[0].replacement
        assert sr.RegistrySnapshot.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("source", [False, True])
def test_withdrawn_record_can_later_be_archived_without_reactivation(source):
    req = samples.request()
    old = req.sources[0] if source else req.rules[0]
    req = samples.add_change(req, old, "withdraw", effective_at=samples.NOW-timedelta(hours=2))
    req = samples.add_change(req, old, "archive", record_id="archive-withdrawn")
    result = sr.resolve_rule_registry(req)
    assert result.rules[0].status == "archived" and not result.candidates
    assert "rule_conflicted" not in samples.codes(result)
    assert "source_conflicted" not in samples.codes(result)


def test_archive_effective_boundary_and_expired_review_preserve_retirement_history():
    req = superseded_then_archived(samples.request())
    before = sr.resolve_rule_registry(req.validated_replace(as_of=samples.NOW-timedelta(hours=1, microseconds=1)))
    assert before.rules[0].status == "superseded" and len(before.rules[0].lifecycle) == 1
    at = sr.resolve_rule_registry(req.validated_replace(as_of=samples.NOW-timedelta(hours=1)))
    assert at.rules[0].status == "archived" and len(at.rules[0].lifecycle) == 2
    req = req.validated_replace(reviews=[
        r.validated_replace(valid_until=samples.NOW-timedelta(minutes=1))
        if r.purpose == "lifecycle_review" else r for r in req.reviews])
    assert sr.resolve_rule_registry(req).status == "reviewed_snapshot"


@pytest.mark.parametrize("archive_offset", [2, 3])
def test_simultaneous_or_backwards_archive_does_not_hide_incompatible_decisions(archive_offset):
    req, new = samples.two_versions(samples.request())
    old = req.rules[0]
    req = samples.add_change(req, old, "supersede", new, effective_at=samples.NOW-timedelta(hours=2))
    req = samples.add_change(req, old, "archive", record_id="archive-old",
        effective_at=samples.NOW-timedelta(hours=archive_offset))
    result = sr.resolve_rule_registry(req)
    assert result.rules[0].status == "conflicted" and result.status == "needs_information"
    assert result.review_requests


def test_later_archive_cannot_clear_competing_supersession_targets():
    req, second = samples.two_versions(samples.request())
    third = second.validated_replace(revision="3", structured_rule_version="3")
    req = req.validated_replace(rules=[*req.rules, third],
        reviews=[*req.reviews, samples.review(third, req.reviewers[0], "rule_review")])
    old = req.rules[0]
    req = samples.add_change(req, old, "supersede", second, effective_at=samples.NOW-timedelta(hours=3))
    req = samples.add_change(req, old, "supersede", third, record_id="competing-replacement",
        effective_at=samples.NOW-timedelta(hours=2))
    req = samples.add_change(req, old, "archive", record_id="archive-old")
    result = sr.resolve_rule_registry(req)
    assert result.rules[0].status == "conflicted" and result.status == "needs_information"
    assert set(result.rules[0].lifecycle) == {c.as_reference() for c in req.lifecycle}
    assert result.review_requests


@pytest.mark.parametrize("case", ["adverse_review", "ordered_archive"])
def test_workflow_receives_corrected_registry_status(tmp_path, case):
    inv, req = samples.workflow_case(tmp_path)
    if case == "adverse_review":
        adverse = adverse_review(req, req.rules[0], "rule_review", limitations=["Correction required"])
        req = req.validated_replace(reviews=[*req.reviews, adverse])
    else:
        req = superseded_then_archived(req)
    result = sr.bind_safety_rule_registry(lambda _: req, projection_revision="test").run(inv).result
    expected = "needs_information" if case == "adverse_review" else "succeeded"
    assert result.outcome == expected and result.context_ready == (case == "ordered_archive")
    snapshot = sr.RegistrySnapshot.model_validate_json(result.payloads[0].data_json)
    assert snapshot.request == req


def test_previous_implementation_snapshot_requires_recomputation():
    result = sr.resolve_rule_registry(samples.request())
    assert result.implementation_revision == "wi-safety-rule-registry-2"
    data = result.model_dump(mode="json")
    data["implementation_revision"] = "wi-safety-rule-registry-1"
    with pytest.raises(ValidationError):
        sr.RegistrySnapshot.model_validate(data)
