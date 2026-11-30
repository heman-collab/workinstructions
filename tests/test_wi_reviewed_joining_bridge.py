import json

import pytest
from work_instruction import reviewed_joining_bridge as bridge
import test_wi_assembly_joint_rules as joining
import test_wi_joining_tooling_requirements as samples


def request(*, decision=None, incomplete=False):
    validation = joining.request(tool=not incomplete)
    reviews = ()
    if decision:
        reviews = (bridge.ReviewProvenance(record_id="review", revision="1", specification=validation.specifications[0].as_reference(),
            reviewer_reference="Supplied engineer identity", decision=decision, rationale="Supplied decision rationale",
            evidence=(samples.ref("review-source"),)),)
    context = samples.context_for(validation.context, reviews)
    return bridge.JoiningHandoffRequest(record_id="joining-handoff-request", revision="1", planning_request=context.request,
        context=context, validation_request=validation, reviews=reviews, consumer="Base planning input handoff", engine=bridge.engine_stamp())


def test_single_validator_call_and_original_tool_alternatives_preserved(monkeypatch):
    req = request(decision="accepted")
    calls = []
    original = bridge.validator.validate_joining
    def observed(value):
        calls.append(value.as_reference())
        return original(value)
    monkeypatch.setattr(bridge.validator, "validate_joining", observed)
    result = bridge.prepare_joining_handoff(req)
    assert calls == [req.validation_request.as_reference()]
    assert result.eligible_hardware and result.joints[0].review_status == "accepted_provenance"
    assert result.validation.request.tooling == req.validation_request.tooling
    assert result.validation.request.tooling.result.jobs[0].reviewed_selection is None
    assert result.planning_request == req.planning_request


def test_incomplete_declarations_cannot_gain_allocation_through_review_metadata():
    result = bridge.prepare_joining_handoff(request(decision="accepted", incomplete=True))
    assert not result.eligible_hardware
    assert result.joints[0].validation_status == "incomplete"
    assert result.joints[0].review_status == "accepted_provenance"
    assert result.joints[0].unresolved


@pytest.mark.parametrize("decision", ["needs_revision", "rejected"])
def test_supplied_adverse_review_withholds_allocation_without_rewriting_validation(decision):
    result = bridge.prepare_joining_handoff(request(decision=decision))
    assert result.joints[0].validation_status == "complete"
    assert result.joints[0].review_status == "revision_requested"
    assert not result.eligible_hardware and result.joints[0].unresolved


def test_conflicting_reviews_remain_visible():
    req = request(decision="accepted")
    adverse = req.reviews[0].validated_replace(record_id="adverse", decision="rejected")
    req = req.validated_replace(reviews=(*req.reviews, adverse))
    result = bridge.prepare_joining_handoff(req)
    assert result.joints[0].review_status == "conflicting_reviews" and len(result.joints[0].reviews) == 2
    assert not result.eligible_hardware


def test_review_targets_and_planning_revision_are_exact():
    req = request(decision="accepted")
    with pytest.raises(ValueError): req.validated_replace(planning_request=samples.ref("different-request"))
    with pytest.raises(ValueError): req.validated_replace(reviews=(req.reviews[0].validated_replace(specification=samples.ref("different-spec")),))
    with pytest.raises(ValueError): req.validated_replace(reviews=(req.reviews[0].validated_replace(evidence=()),))


def test_reload_consumes_verified_saved_evidence_without_dispatching_owners(monkeypatch):
    req = request()
    result = bridge.prepare_joining_handoff(req)
    def forbidden(*args, **kwargs): raise AssertionError("Unexpected validation owner call")
    monkeypatch.setattr(bridge.validator, "validate_joining", forbidden)
    assert bridge.reload_joining_handoff(result.model_dump_json(), req, "Base planning input handoff") == result
    with pytest.raises(ValueError): bridge.reload_joining_handoff(result.model_dump_json(), req, "Assembly action catalogue")


def test_tampered_hardware_and_hidden_unresolved_findings_are_rejected():
    req = request(incomplete=True)
    result = bridge.prepare_joining_handoff(req)
    forged = result.model_dump(mode="json")
    forged["joints"][0]["unresolved"] = []
    with pytest.raises(ValueError): bridge.JoiningHandoff.model_validate_json(json.dumps(forged))
    forged = result.model_dump(mode="json")
    forged["joints"][0]["validation_status"] = "complete"
    with pytest.raises(ValueError): bridge.JoiningHandoff.model_validate_json(json.dumps(forged))


def test_missing_review_metadata_is_labeled_not_authenticated():
    result = bridge.prepare_joining_handoff(request())
    assert result.joints[0].review_status == "not_supplied"
    assert "not_blanket_approval" in result.authority
