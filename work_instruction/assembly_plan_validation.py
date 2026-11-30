"""Program 25: reusable exact-candidate coverage using state-owner history."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field, model_validator
from . import assembly_state as state, native_validation_evidence as native
from .cad_sequence_bridge import SearchGoal
from .assembly_precedence import NormalizedConstraint
from .assembly_contracts import (CandidatePlan, CandidateStep, CoverageAssessment, CoverageRequest,
    CoverageResult, CoverageItem, ContractFinding, RecordReference, RequirementRecord, ScopeTarget, VersionedRecord)
from .contract_core import Sha256, Text, unique
from .contract_core import canonical_json_bytes
from collections import OrderedDict
from threading import RLock

OWNER_ID = 'wi_review'
_VERIFIED_RESULTS = OrderedDict()
_RESULT_LOCK = RLock()


def _result_key(value):
    return sha256(canonical_json_bytes(value.model_dump(mode='json') if hasattr(value, 'model_dump') else value)).hexdigest()


def verified_result(value):
    """Reuse exact owner-evaluated coverage without downstream validation replay.

    Cold/evicted artifacts need explicit reload_coverage by this owner first.
    Fingerprints are integrity identities, not evidence authentication.
    """
    with _RESULT_LOCK:
        result = _VERIFIED_RESULTS.get(_result_key(value))
    if result is None or result.request.owner_sha256 != owner_stamp():
        raise ValueError('Unverified/altered/stale coverage; explicitly reload with its owner')
    state.actions.verified_plan(result.request.journal.plan)
    if result.request.journal.constraints.request.owner_sha256 != state.prerequisites.owner_stamp():
        raise ValueError('Stale prerequisite owner; reload coverage with current inputs')
    return result


def _remember(result):
    with _RESULT_LOCK:
        _VERIFIED_RESULTS[_result_key(result)] = result
        while len(_VERIFIED_RESULTS) > 128:
            _VERIFIED_RESULTS.popitem(last=False)
    return result


def owner_stamp():
    return sha256(Path(__file__).read_bytes()+native.owner_stamp().encode()+state.owner_stamp().encode()).hexdigest()


def requirement_ref(value):
    return RecordReference(record_id=value.requirement_id, revision=value.revision, record_sha256=value.fingerprint())


class PlanCoverageRequest(VersionedRecord):
    journal: state.StateJournal
    candidate: CandidatePlan
    goals: Annotated[tuple[SearchGoal, ...], Field(min_length=1)]
    requirements: tuple[RequirementRecord, ...]
    evidence: tuple[native.VerificationResult, ...]
    inventory_basis: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    output_profile: Literal['validated_planning_draft'] = 'validated_planning_draft'
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale plan coverage owner')
        cat = self.journal.plan.catalogue
        self.candidate.assert_catalogue(cat)
        if self.candidate.final_state != self.journal.accepted.as_reference(): raise ValueError('Coverage candidate final state differs from journal')
        accepted = [e for e in self.journal.events if e.outcome.outcome == 'accepted']
        states = [self.journal.initial, *(e.candidate for e in accepted)]
        start = next((i for i,s in enumerate(states) if s.as_reference() == self.candidate.initial_state), None)
        if start is None: raise ValueError('Candidate initial state absent from state-owner history')
        actions = {a.record_id: a for a in cat.actions}
        expected = tuple(CandidateStep(action=actions[e.packet.intent.request.action_id].as_reference(),
            before_state=e.packet.intent.request.expected_state, after_state=e.candidate.as_reference(),
            transition=e.outcome.as_reference(), validation=e.packet.validation.as_reference()) for e in accepted[start:])
        if expected != self.candidate.steps: raise ValueError('Candidate steps omit or alter accepted state-owner history')
        if set(self.candidate.initially_completed_actions) != {p.action_id for p in states[start].progress if p.status == 'completed'}:
            raise ValueError('Initially completed actions differ from state-owner history')
        goal_targets = {ScopeTarget(kind={'action':'action','unit_stage':'group','joint_connection':'joint','joint_inspection':'joint'}[g.kind], target_id=g.target_id) for g in self.goals}
        if goal_targets != set(self.candidate.required_goals): raise ValueError('Detailed goal definitions differ from candidate targets')
        unique(((g.kind,g.target_id) for g in self.goals), 'coverage goal definitions')
        unique((r.requirement_id for r in self.requirements), 'coverage requirements')
        unique((e.bundle.request.as_reference() for e in self.evidence), 'verified proposal evidence')
        return self


class PlanCoverageResult(VersionedRecord):
    request: PlanCoverageRequest
    assessment: CoverageAssessment
    future_obligations: tuple[RequirementRecord, ...]
    canonical_future_conditions: tuple[RecordReference, ...]
    future_constraints: tuple[NormalizedConstraint, ...]
    limitations: tuple[Text, ...]
    release_authorized: Literal[False] = False


def validate_plan(request):
    request = PlanCoverageRequest.model_validate(request)
    journal, candidate = request.journal, request.candidate
    cat, final = journal.plan.catalogue, journal.accepted
    findings, items, future = [], [], []
    def gap(code, message, target=None):
        findings.append(ContractFinding(code=code, severity='blocker', message=message,
            affected=(target or ScopeTarget(kind='assembly', target_id=cat.record_id),), evidence=(request.as_reference(),)))
    accepted = [e for e in journal.events if e.outcome.outcome == 'accepted']
    verified = {}
    for e in request.evidence:
        fresh = native.verify_evidence(e.request)
        if e != fresh: raise ValueError('Altered/stale evidence verification result')
        verified[e.bundle.request.as_reference()] = e
    # Include earlier accepted history supplying initial-state completion evidence.
    for event in accepted:
        bundle = event.packet.validation
        evidence = verified.get(bundle.request.as_reference())
        if evidence is None or evidence.status != 'verified' or evidence.bundle.receipts != bundle.receipts:
            gap('native_evidence', 'Accepted planning history lacks complete original specialist verification')
    if candidate.completion != 'complete_candidate': gap('partial_candidate', 'Candidate is not complete')
    if journal.plan.issues: gap('catalogue_gaps', 'Canonical catalogue retains unresolved issues: '+'; '.join(journal.plan.issues))
    if final.invalidated_actions: gap('invalidated_work', 'Completed work has outstanding engineering revision invalidations')
    expected = list(dict.fromkeys((*(ScopeTarget(kind='occurrence', target_id=o) for o in sorted(cat.model.occurrence_ids())),
        *(ScopeTarget(kind='joint', target_id=j.joint_id) for j in cat.model.joints), *candidate.required_goals)))
    completed = {p.action_id for p in final.progress if p.status == 'completed'}
    for target in expected:
        if target.kind == 'occurrence':
            o = next(o for o in final.occurrences if o.occurrence_id == target.target_id)
            covered = o.installation in {'positioned','installed'} and o.placement is not None
        elif target.kind == 'joint':
            j = next(j for j in final.joints if j.joint_id == target.target_id)
            covered = j.connection in {'tightened','joined'} and j.inspection != 'failed'
        elif target.kind == 'action': covered = target.target_id in completed
        elif target.kind == 'group': covered = any(m.unit_id == target.target_id and m.status == 'active' for m in final.milestones)
        else: covered = False
        for goal in (g for g in request.goals if g.target_id == target.target_id):
            if goal.kind == 'action': covered &= goal.target_id in completed and goal.value == 'completed'
            elif goal.kind == 'unit_stage': covered &= any(m.unit_id == goal.target_id and m.stage == goal.value and m.status == 'active' for m in final.milestones)
            elif goal.kind == 'joint_connection': covered &= any(j.joint_id == goal.target_id and j.connection == goal.value for j in final.joints)
            elif goal.kind == 'joint_inspection': covered &= any(j.joint_id == goal.target_id and j.inspection == goal.value for j in final.joints)
        items.append(CoverageItem(target=target, outcome='covered' if covered else 'missing',
            evidence=(final.as_reference(),request.as_reference()) if covered else (), explanation='Exact state-owner inventory and goal coverage'))
    canonical_future = []
    future_constraints = []
    order = {e.packet.intent.request.action_id:i for i,e in enumerate(accepted)}
    for constraint in journal.constraints.constraints:
        if constraint.kind != 'mandatory' or constraint.status == 'inactive': continue
        if constraint.phase == 'unresolved':
            gap('constraint_phase', 'Required prerequisite phase remains unknown')
        if constraint.phase not in {'execution','both'}: continue
        # Preserve the actual normalized rule, source identities, predicate,
        # elapsed criterion and due action; never require future observations.
        future_constraints.append(constraint)
        if constraint.status == 'unresolved' or not constraint.evidence or not constraint.sources:
            gap('future_constraint_source', 'Future prerequisite applicability/acceptance source is unresolved')
        due = constraint.due_action or constraint.after
        if due is None or due.record_id not in completed or constraint.before is None or constraint.before.record_id not in completed:
            gap('future_constraint_step', 'Future prerequisite lacks its required before/due candidate steps')
        elif order[constraint.before.record_id] >= order[due.record_id]:
            gap('future_constraint_order', 'Future prerequisite is represented after its due step')
        if constraint.after is not None and constraint.after.record_id in order and constraint.before is not None and constraint.before.record_id in order:
            if order[constraint.before.record_id] >= order[constraint.after.record_id]:
                gap('future_constraint_order', 'Future prerequisite ordering conflicts with the candidate')
    for action in cat.actions:
        if action.record_id not in completed: continue
        if action.kind == 'unsupported': gap('unsupported_action', 'Unsupported completed action '+action.record_id)
        semantics = next(s for s in journal.plan.semantics if s.action == action.as_reference())
        conditions = (*action.preconditions,*action.completion_conditions,*(c for m in semantics.effects.milestones for c in m.conditions)) if semantics.effects else (*action.preconditions,*action.completion_conditions)
        for condition in conditions:
            if condition.required_for == 'unresolved': gap('unknown_phase', 'Required-for classification is unknown')
            if condition.required_for in {'execution','both'}:
                if not condition.evidence or not set(condition.evidence) <= set(final.future_obligations): gap('future_condition', 'Future execution criterion lacks sourced representation at its canonical step')
                canonical_future.extend(condition.evidence)
    for requirement in request.requirements:
        if requirement.required_for == 'unresolved' or requirement.applicability == 'insufficient_information':
            gap('requirement_classification', 'Unknown requirement phase/applicability: '+requirement.requirement_id); continue
        if requirement.due_action_id not in completed:
            gap('requirement_due_step', 'Requirement is not represented at a completed candidate action: '+requirement.requirement_id)
        if requirement.applicability == 'not_applicable':
            if not requirement.evidence_references: gap('requirement_applicability', 'Not-applicable requirement lacks sourced justification')
            continue
        evidence_refs = {r for e in request.evidence if e.status == 'verified' and e.bundle.request.action.record_id == requirement.due_action_id
            and requirement_ref(requirement) in e.bundle.request.environment
            for p in e.originals if p.receipt.owner_id == requirement.owner_id and requirement_ref(requirement) in p.dependencies for r in p.receipt.evidence}
        if requirement.owner_id=='cad_osha':
            from .instruction_source_bridge import safety_evidence
            for verification in request.evidence:evidence_refs.update(safety_evidence(verification,requirement))
        if requirement.required_for in {'planning','both'} and (requirement.evidence_state != 'verified' or not set(requirement.evidence_references) <= evidence_refs):
            gap('requirement_evidence', 'Planning requirement lacks linked original owner evidence: '+requirement.requirement_id)
        if requirement.required_for in {'execution','both'}:
            if not requirement.evidence_references: gap('future_requirement', 'Future acceptance criterion lacks source evidence')
            future.append(requirement)
    shared = CoverageRequest(record_id=request.record_id+':coverage', revision=request.fingerprint(), context=cat.context,
        candidate=candidate.as_reference(), catalogue=cat.as_reference(), requirements=(request.as_reference(),),
        validation_bundles=tuple(e.bundle.as_reference() for e in request.evidence), expected=tuple(expected))
    outcome = 'blocked' if findings else 'incomplete' if any(i.outcome != 'covered' for i in items) else 'complete_draft'
    result = CoverageResult(record_id=request.record_id+':coverage-result', revision=request.fingerprint(), context=cat.context,
        coverage_request=shared.as_reference(), outcome=outcome, items=tuple(items), findings=tuple(findings))
    return _remember(PlanCoverageResult(record_id=request.record_id+':result', revision=request.fingerprint(), request=request,
        assessment=CoverageAssessment(request=shared,result=result), future_obligations=tuple(future),
        canonical_future_conditions=tuple(dict.fromkeys(canonical_future)), future_constraints=tuple(future_constraints),
        limitations=('Planning completeness is not physical execution readiness or production release',)))


def reload_coverage(serialized, current_request):
    saved = PlanCoverageResult.model_validate_json(serialized)
    if saved.request != current_request: raise ValueError('Coverage cannot be reused for changed engineering inputs')
    if saved != validate_plan(current_request): raise ValueError('Altered coverage result')
    return saved
