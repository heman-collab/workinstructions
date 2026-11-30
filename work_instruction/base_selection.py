"""Bounded base ranking, distinct physical eligibility and downstream coverage."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from pydantic_core import to_jsonable_python
from collections import OrderedDict
from threading import RLock
from typing import Annotated, Literal
from pydantic import Field, model_validator

from . import base_support_planner as physics
from .assembly_contracts import RecordReference, ValidationBundle, VersionedRecord
from .contract_core import ContractModel, Identifier, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Base selection"
OWNER_ID = "wi_selection"
Phase = Literal["starting_group_build", "intermediate_support", "sequence"]
PHASES = ("starting_group_build", "intermediate_support", "sequence")


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class SelectionRecord(VersionedRecord):
    schema_version: Literal["base-selection/1"] = "base-selection/1"


class RankingPolicy(SelectionRecord):
    preferences: Annotated[tuple[Literal["fewer_members", "fewer_fixtures", "larger_support_margin"], ...], Field(min_length=1)]
    max_attempts: PositiveInteger
    evidence: physics.Evidence

    @model_validator(mode="after")
    def distinct(self):
        unique(self.preferences, "ranking criteria")
        return self


class CandidateState(ContractModel):
    candidate: RecordReference
    phase: Phase
    before_state: RecordReference
    proposed_state: RecordReference


class DownstreamFeedback(SelectionRecord):
    candidate: RecordReference
    support: RecordReference
    phase: Phase
    validation: ValidationBundle


class PreviousSelection(ContractModel):
    selection: RecordReference
    candidate: RecordReference | None
    support: RecordReference
    dependent_prerequisites_and_actions: tuple[RecordReference, ...]


class SelectionRequest(SelectionRecord):
    support: physics.SupportResult
    policy: RankingPolicy
    states: tuple[CandidateState, ...] = ()
    feedback: tuple[DownstreamFeedback, ...] = ()
    attempted_fingerprints: tuple[Sha256, ...] = ()
    previous: PreviousSelection | None = None
    evidence: tuple[RecordReference, ...]
    owner_sha256: Sha256

    @model_validator(mode="after")
    def bindings(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError("Stale base-selection owner")
        inventory = self.support.request.inventory
        current = {c.record_id:c for c in inventory.candidates}
        unique(self.attempted_fingerprints, "attempt fingerprints")
        unique((s.candidate.record_id+":"+s.phase for s in self.states), "candidate phase states")
        unique((f.candidate.record_id+":"+f.phase for f in self.feedback), "candidate phase feedback")
        states = {(s.candidate.record_id,s.phase):s for s in self.states}
        for state in self.states:
            if state.candidate.record_id not in current or state.candidate != current[state.candidate.record_id].as_reference():
                raise ValueError("Unknown/stale candidate state")
        for feedback in self.feedback:
            candidate = current.get(feedback.candidate.record_id)
            state = states.get((feedback.candidate.record_id,feedback.phase))
            if candidate is None or candidate.as_reference() != feedback.candidate or feedback.support != self.support.as_reference():
                raise ValueError("Unknown/stale feedback candidate or support evidence")
            if state is None or (state.before_state,state.proposed_state) != (feedback.validation.request.before_state,feedback.validation.request.proposed_state):
                raise ValueError("Feedback refers to another current state")
            if feedback.validation.request.action != feedback.candidate:
                raise ValueError("Feedback does not target the exact candidate")
            physics.candidates.inputs.joining_owner.validator.connection_owner._same_context_inputs(
                inventory.request.inputs.request.context,feedback.validation.context)
            inherited = inventory.request.inputs.request.context
            dependencies = {r.record_id:r for r in feedback.validation.context.dependencies}
            settings = {s.consumer_id:s for s in feedback.validation.context.settings}
            required = (*inherited.dependencies,self.support.as_reference(),candidate.as_reference())
            if any(dependencies.get(r.record_id) != r for r in required) or any(settings.get(s.consumer_id) != s for s in inherited.settings):
                raise ValueError("Feedback omits/stales inherited context, support or candidate binding")
            for check in feedback.validation.request.checks:
                targets = {t.target_id for t in check.scope.targets if t.kind == "occurrence"}
                if not set(candidate.occurrence_ids) <= targets: raise ValueError("Feedback omits candidate members")
            expected_owner = {"starting_group_build":"wi_sequence", "intermediate_support":"wi_state_support", "sequence":"wi_sequence"}[feedback.phase]
            if any(c.owner_id != expected_owner or c.required_basis != "native_check" for c in feedback.validation.request.checks):
                raise ValueError("Feedback requires the responsible native-check owner")
            if any(feedback.phase not in c.scope.phases for c in feedback.validation.request.checks):
                raise ValueError("Feedback check does not cover the declared planning phase")
        refs = {r.record_id:r for r in self.evidence}
        unique((r.record_id for r in self.evidence), "selection evidence")
        if any(refs.get(r.record_id) != r for r in self.policy.evidence):
            raise ValueError("Missing/stale ranking policy evidence")
        if self.policy.record_id in refs and refs[self.policy.record_id] != self.policy.as_reference():
            raise ValueError("Ranking policy contradicts its current evidence reference")
        return self


class RankedCandidate(ContractModel):
    candidate: RecordReference
    physics_status: physics.Status
    downstream_status: Literal["passed_under_stated_conditions", "blocked", "unresolved"]
    eligibility: Literal["eligible", "provisional", "blocked"]
    preference_values: tuple[float | None, ...]
    rank: PositiveInteger
    tie: bool
    issues: tuple[Text, ...]


def native_failure(receipt):
    """A proposal or unsupported/partial report cannot prove infeasibility."""
    return (receipt.outcome == "failed" and receipt.basis == "native_check"
            and receipt.coverage == "full_requested_scope" and receipt.scope.geometry_basis != "unresolved"
            and bool(receipt.evidence or receipt.original_artifacts))


def feedback_status(feedback):
    if any(native_failure(r) for r in feedback.validation.receipts): return "blocked"
    return "passed_under_stated_conditions" if feedback.validation.status == "complete" else "unresolved"


def rank_candidates(inventory, support_rows, analyses, feedback, policy):
    """Rank a checked inventory; IDs break display ties, never engineering ties."""
    rows = []
    for candidate, support in zip(inventory, support_rows, strict=True):
        if support.candidate != candidate.as_reference(): raise ValueError("Physics inventory order/binding differs")
        returned = {f.phase:feedback_status(f) for f in feedback if f.candidate == candidate.as_reference()}
        downstream = "blocked" if "blocked" in returned.values() else (
            "passed_under_stated_conditions" if all(returned.get(p) == "passed_under_stated_conditions" for p in PHASES) else "unresolved")
        eligibility = "blocked" if support.status == "failed" or downstream == "blocked" else (
            "eligible" if support.status == downstream == "passed_under_stated_conditions" else "provisional")
        analysis = next((a for a in analyses if a.candidate == candidate.as_reference()),None)
        margins = [c.value for case in support.cases for c in case.checks if c.kind == "tipping_overturning" and c.value is not None]
        available = {"fewer_members":float(len(candidate.occurrence_ids)),
            "fewer_fixtures":float(max((len(c.fixtures) for c in analysis.cases),default=0)) if analysis else None,
            "larger_support_margin":-min(margins) if margins else None}
        values = tuple(available[p] for p in policy.preferences)
        issues = list(support.issues)
        if downstream == "unresolved": issues.append("Starting-group build, intermediate support or sequence coverage is missing/partial")
        if None in values: issues.append("One or more ranking preferences lack evidence")
        priority = (0 if eligibility == "eligible" else 1 if eligibility == "provisional" and support.status == "passed_under_stated_conditions" else 2 if eligibility == "provisional" else 3,
                    tuple((v is None, v if v is not None else 0.) for v in values))
        rows.append((priority,candidate,support,downstream,eligibility,values,tuple(issues)))
    rows.sort(key=lambda r:(r[0],r[1].record_id))
    output = []
    for index, row in enumerate(rows):
        key,candidate,support,downstream,eligibility,values,issues = row
        rank = next(i+1 for i,r in enumerate(rows) if r[0] == key)
        output.append(RankedCandidate(candidate=candidate.as_reference(),physics_status=support.status,
            downstream_status=downstream,eligibility=eligibility,preference_values=values,rank=rank,
            tie=sum(r[0] == key for r in rows)>1,issues=issues))
    return tuple(output)


class Reevaluation(ContractModel):
    candidate: RecordReference
    attempt_sha256: Sha256
    missing_phases: tuple[Phase, ...]
    failed_states: tuple[RecordReference, ...]
    reason: Text


def _derive(request):
    inventory = request.support.request.inventory
    ranked = rank_candidates(inventory.candidates,request.support.candidates,request.support.request.analyses,request.feedback,request.policy)
    viable = [r for r in ranked if r.eligibility != "blocked"]
    selected = viable[0].candidate if viable else None
    status = "selected_under_stated_conditions" if viable and viable[0].eligibility == "eligible" else "provisional" if viable else "blocked" if ranked else "unresolved"
    attempts, reevaluate = list(request.attempted_fingerprints), []
    for row in viable:
        if row.eligibility == "eligible": continue
        feedback = tuple(f for f in request.feedback if f.candidate == row.candidate)
        states = tuple(s for s in request.states if s.candidate == row.candidate)
        fingerprint = sha256(canonical_json_bytes(dict(candidate=row.candidate.model_dump(mode="json"),
            support=request.support.as_reference().model_dump(mode="json"), policy=request.policy.model_dump(mode="json"),
            states=[s.model_dump(mode="json") for s in states],feedback=[f.model_dump(mode="json") for f in feedback]))).hexdigest()
        if fingerprint in attempts or len(attempts) >= request.policy.max_attempts: continue
        attempts.append(fingerprint)
        phases = {f.phase for f in feedback if feedback_status(f) == "passed_under_stated_conditions"}
        failed = tuple(f.validation.request.before_state for f in request.feedback if feedback_status(f) == "blocked")
        reevaluate.append(Reevaluation(candidate=row.candidate,attempt_sha256=fingerprint,
            missing_phases=tuple(p for p in PHASES if p not in phases),failed_states=failed,
            reason="Request missing physical/build/state evidence; alternative remains a proposal"))
    invalidated = ()
    if request.previous and (request.previous.candidate != selected or request.previous.support != request.support.as_reference()):
        invalidated = request.previous.dependent_prerequisites_and_actions
    return ranked, selected, status, tuple(reevaluate), tuple(attempts), invalidated


_VERIFIED_RESULTS = OrderedDict()
_RESULT_LOCK = RLock()

def _result_key(value):
    data = value.model_dump(mode="json") if hasattr(value,"model_dump") else value
    return sha256(canonical_json_bytes(to_jsonable_python(data))).hexdigest()

def _remember_result(result):
    with _RESULT_LOCK:
        key = _result_key(result)
        _VERIFIED_RESULTS[key] = result
        _VERIFIED_RESULTS.move_to_end(key)
        while len(_VERIFIED_RESULTS) > 128: _VERIFIED_RESULTS.popitem(last=False)

def verified_result(value):
    """Reuse exact owner-verified content; cold/evicted loads need owner reload."""
    with _RESULT_LOCK:
        result = _VERIFIED_RESULTS.get(_result_key(value))
    if result is None: raise ValueError("Unverified/altered owner result; explicitly reload with its owner first")
    if result.request.owner_sha256 != owner_stamp(): raise ValueError("Stale owner result implementation")
    support = result.request.support
    if support.request.owner_sha256 != physics.owner_stamp() or support.request.inventory.request.engine != physics.candidates.engine_stamp(): raise ValueError("Stale upstream support/candidate owner")
    return result


class SelectionResult(SelectionRecord):
    request: SelectionRequest
    ranked: tuple[RankedCandidate, ...]
    selected_candidate: RecordReference | None
    status: Literal["selected_under_stated_conditions", "provisional", "blocked", "unresolved"]
    reevaluation: tuple[Reevaluation, ...]
    attempted_fingerprints: tuple[Sha256, ...]
    invalidated_dependencies: tuple[RecordReference, ...]
    coverage: Literal["bounded_inventory_not_global_optimum_or_production_release"] = "bounded_inventory_not_global_optimum_or_production_release"

    @model_validator(mode="after")
    def exact(self):
        actual = (self.ranked,self.selected_candidate,self.status,self.reevaluation,self.attempted_fingerprints,self.invalidated_dependencies)
        if actual != _derive(self.request): raise ValueError("Altered base ranking/selection/feedback")
        if (self.record_id,self.revision) != (self.request.record_id+":selection",self.request.revision): raise ValueError("Selection identity mismatch")
        _remember_result(self)
        return self


def select_base(request: SelectionRequest) -> SelectionResult:
    request = SelectionRequest.model_validate(request)
    ranked, selected, status, reevaluation, attempted, invalidated = _derive(request)
    return SelectionResult(record_id=request.record_id+":selection",revision=request.revision,request=request,
        ranked=ranked,selected_candidate=selected,status=status,reevaluation=reevaluation,
        attempted_fingerprints=attempted,invalidated_dependencies=invalidated)


def reload_selection(serialized: str | bytes, current_request: SelectionRequest) -> SelectionResult:
    result = SelectionResult.model_validate_json(serialized)
    current_request = SelectionRequest.model_validate(current_request)
    if result.request.as_reference() != current_request.as_reference(): raise ValueError("Stale selection inputs/feedback")
    return result
