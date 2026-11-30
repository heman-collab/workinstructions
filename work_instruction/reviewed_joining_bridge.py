"""Version-bound joining evidence for the target planning request.

The validator owns all declaration rules. Reviews remain supplied provenance;
ranked tools are never promoted to reviewed selections by this handoff.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import field_validator, model_validator

from . import assembly_joint_rules as validator
from .assembly_contracts import ContractContext, RecordReference, VersionedRecord
from .contract_core import ContractModel, Identifier, Sha256, Text, unique

BUBBLE_NAME = "Joining specification handoff"
OWNER_ID = "wi_reviewed_joining"
Consumer = Literal["Base planning input handoff", "Independent subassembly planning", "Subassembly action compiler", "Assembly action catalogue"]


class HandoffRecord(VersionedRecord):
    schema_version: Literal["reviewed-joining-handoff/1"] = "reviewed-joining-handoff/1"


class ReviewProvenance(HandoffRecord):
    specification: RecordReference
    reviewer_reference: Text
    decision: Literal["accepted", "needs_revision", "rejected", "comment_only"]
    rationale: Text
    evidence: tuple[RecordReference, ...]
    authority: Literal["caller_supplied_review_metadata_not_authenticated_approval"] = "caller_supplied_review_metadata_not_authenticated_approval"


class HandoffEngine(ContractModel):
    owner_sha256: Sha256
    validator: validator.ValidationEngine


def engine_stamp():
    return HandoffEngine(owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), validator=validator.engine_stamp())


class JoiningHandoffRequest(HandoffRecord):
    planning_request: RecordReference
    context: ContractContext
    validation_request: validator.ValidationRequest
    reviews: tuple[ReviewProvenance, ...] = ()
    consumer: Consumer
    engine: HandoffEngine

    @model_validator(mode="after")
    def bindings(self):
        if self.planning_request != self.context.request:
            raise ValueError("Joining handoff targets another planning request revision")
        parent = self.validation_request.context
        validator.connection_owner._same_context_inputs(parent, self.context)
        refs = {r.record_id: r for r in self.context.dependencies}
        for ref in parent.dependencies:
            if refs.get(ref.record_id) != ref:
                raise ValueError("Joining handoff omits/stales validation evidence")
        bindings = {s.consumer_id: s for s in self.context.settings}
        if any(bindings.get(s.consumer_id) != s for s in parent.settings):
            raise ValueError("Joining handoff has stale/missing validation settings")
        if self.engine.validator != self.validation_request.engine:
            raise ValueError("Joining handoff validator implementation differs")
        specs = {s.record_id: s.as_reference() for s in self.validation_request.specifications}
        unique((r.record_id for r in self.reviews), "review provenance IDs")
        for review in self.reviews:
            if specs.get(review.specification.record_id) != review.specification:
                raise ValueError("Review metadata targets an unknown/stale specification")
            if not review.evidence:
                raise ValueError("Review provenance needs original evidence references")
            for ref in review.evidence:
                if refs.get(ref.record_id) != ref:
                    raise ValueError("Review source evidence is absent/stale")
            if review.record_id in refs and refs[review.record_id] != review.as_reference():
                raise ValueError("Review metadata differs from its context fingerprint")
        return self


class HardwareAssignment(ContractModel):
    occurrence_id: Identifier
    joint_id: Identifier
    specification: RecordReference
    authority: Literal["eligible_declared_allocation_not_installed_state_or_load_transfer"] = "eligible_declared_allocation_not_installed_state_or_load_transfer"


class JointHandoff(ContractModel):
    joint_id: Identifier
    specification: RecordReference
    validation_status: Literal["complete", "incomplete", "conflicting", "not_evaluated"]
    review_status: Literal["not_supplied", "accepted_provenance", "comment_only", "revision_requested", "conflicting_reviews"]
    reviews: tuple[ReviewProvenance, ...]
    tooling_job: RecordReference | None
    unresolved: tuple[Text, ...]


def _derive(request, result):
    rows, allocations = [], []
    for assessment in result.specifications:
        spec = assessment.original
        reviews = tuple(r for r in request.reviews if r.specification == spec.as_reference())
        decisions = {r.decision for r in reviews}
        withheld = bool(decisions & {"needs_revision", "rejected"})
        if withheld and "accepted" in decisions:
            status = "conflicting_reviews"
        elif withheld:
            status = "revision_requested"
        elif "accepted" in decisions:
            status = "accepted_provenance"
        else:
            status = "comment_only" if reviews else "not_supplied"
        unresolved = [f.message for f in assessment.findings]
        if withheld:
            unresolved.append("Supplied review requests rejection/revision; eligible allocation is withheld pending resolution")
        rows.append(JointHandoff(joint_id=spec.joint_id, specification=spec.as_reference(), validation_status=assessment.status,
            review_status=status, reviews=reviews, tooling_job=assessment.tooling_job, unresolved=tuple(unresolved)))
        if assessment.status == "complete" and not withheld:
            allocations.extend(HardwareAssignment(occurrence_id=o, joint_id=spec.joint_id, specification=spec.as_reference()) for o in assessment.eligible_hardware)
    return tuple(rows), tuple(allocations)


class JoiningHandoff(HandoffRecord):
    request: JoiningHandoffRequest
    validation: validator.ValidationResult
    planning_request: RecordReference
    joints: tuple[JointHandoff, ...]
    eligible_hardware: tuple[HardwareAssignment, ...]
    tooling: RecordReference | None
    authority: Literal["validated_declarations_and_separate_review_provenance_not_blanket_approval"] = "validated_declarations_and_separate_review_provenance_not_blanket_approval"

    @field_validator("validation", mode="wrap")
    @classmethod
    def verified_validation(cls, value, handler):
        with validator.verified_result_only():
            return handler(value)

    @model_validator(mode="after")
    def exact(self):
        if self.validation.request.as_reference() != self.request.validation_request.as_reference():
            raise ValueError("Joining validation does not belong to the target request")
        if self.planning_request != self.request.planning_request:
            raise ValueError("Joining handoff targets another planning revision")
        if (self.joints, self.eligible_hardware) != _derive(self.request, self.validation):
            raise ValueError("Joining handoff altered validation findings, review provenance or hardware eligibility")
        tools = self.validation.request.tooling
        if self.tooling != (tools.as_reference() if tools else None):
            raise ValueError("Joining handoff changed linked tooling requirements/rankings/selection")
        if (self.record_id, self.revision) != (self.request.record_id+":joining-handoff", self.request.revision):
            raise ValueError("Joining handoff identity mismatch")
        return self


def _package(request, result):
    joints, hardware = _derive(request, result)
    return JoiningHandoff(record_id=request.record_id+":joining-handoff", revision=request.revision, request=request,
        validation=result, planning_request=request.planning_request, joints=joints, eligible_hardware=hardware,
        tooling=result.request.tooling.as_reference() if result.request.tooling else None)


def prepare_joining_handoff(request: JoiningHandoffRequest) -> JoiningHandoff:
    request = JoiningHandoffRequest.model_validate(request)
    if request.engine != engine_stamp():
        raise ValueError("Stale joining handoff/validation implementation")
    # This is the only owner invocation. All specification rules stay there.
    result = validator.validate_joining(request.validation_request)
    return _package(request, result)


def reload_joining_handoff(serialized: str | bytes, current_request: JoiningHandoffRequest, consumer: Consumer) -> JoiningHandoff:
    handoff = JoiningHandoff.model_validate_json(serialized)
    current_request = JoiningHandoffRequest.model_validate(current_request)
    if current_request.consumer != consumer or handoff.request.consumer != consumer:
        raise ValueError("Joining handoff belongs to another consumer")
    if handoff.request.as_reference() != current_request.as_reference() or current_request.engine != engine_stamp():
        raise ValueError("Stale joining handoff source/request/review/tooling/implementation")
    # Parsing already verifies the saved owner's immutable evidence contract.
    # Reuse it; do not dispatch validation/calculation/recognition again.
    expected = _package(current_request, handoff.validation)
    if expected.as_reference() != handoff.as_reference():
        raise ValueError("Joining handoff differs from verified saved evidence")
    return expected
