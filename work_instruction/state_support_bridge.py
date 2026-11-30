"""Program 22: state/phase adaptation to the sole base-support statics kernel."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field, model_validator
from . import base_support_planner as physics, state_execution_checks as execution
from .assembly_contracts import MotionRequest, OccurrencePose, RecordReference, ValidationReceipt, VersionedRecord
from .state_motion_bridge import InstallationPaths
from .contract_core import Identifier, PositiveInteger, Sha256, Text, unique

OWNER_ID = 'wi_state_support'


def owner_stamp():
    return sha256(Path(__file__).read_bytes()+physics.owner_stamp().encode()).hexdigest()


class SupportPhase(VersionedRecord):
    phase_id: Identifier
    segment_id: Identifier | None
    location: Literal['before', 'after', 'intermediate', 'continuous_segment']
    group_id: Identifier
    members: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    poses: tuple[OccurrencePose, ...]
    condition: Literal['resting', 'held', 'clamped', 'loosely_joined', 'joined', 'released', 'unresolved']
    contact: physics.ContactModel
    case: physics.LoadCase
    mass_com_evidence: tuple[RecordReference, ...]
    gravity_evidence: tuple[RecordReference, ...]
    load_transfer_evidence: tuple[RecordReference, ...]
    geometry_evidence: tuple[RecordReference, ...]
    uncertainty_evidence: tuple[RecordReference, ...]
    assumptions: Annotated[tuple[Text, ...], Field(min_length=1)]
    limitations: tuple[Text, ...] = ()

    @model_validator(mode='after')
    def distinct(self):
        unique(self.members, 'support members')
        unique((p.occurrence_id for p in self.poses), 'support poses')
        if {p.occurrence_id for p in self.poses} != set(self.members): raise ValueError('Support phase must preserve every group member pose')
        if any(p.placement.parent_frame_id != self.contact.frame_id for p in self.poses): raise ValueError('Support pose/contact frame mismatch')
        if self.location in {'intermediate', 'continuous_segment'} and self.segment_id is None: raise ValueError('Intermediate support needs a path segment')
        return self


class SupportRequest(VersionedRecord):
    execution: execution.CheckExecutionRequest
    check_id: Identifier
    motion: MotionRequest | None = None
    paths: InstallationPaths | None = None
    phases: tuple[SupportPhase, ...]
    policy: physics.AcceptancePolicy
    max_cases: PositiveInteger
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale state-support owner/physics')
        req = self.execution
        checks = execution.validation_request(req).checks
        if not any(c.check_id == self.check_id and c.owner_id == OWNER_ID for c in checks): raise ValueError('State-support check owner mismatch')
        if not {self.policy.as_reference(), *(p.as_reference() for p in self.phases)} <= set(req.dependencies): raise ValueError('Support cases and policy must bind exact validation dependencies')
        unique(((p.group_id, p.phase_id, p.segment_id) for p in self.phases), 'group support phases')
        groups = {g.group_id: set(g.occurrence_ids) for g in req.journal.accepted.groups}
        before = {o.occurrence_id: o.placement for o in req.journal.accepted.occurrences}
        after = {o.occurrence_id: o.placement for o in req.proposed.occurrences}
        if self.motion:
            self.motion.assert_catalogue(req.journal.plan.catalogue)
            if self.motion.before_state != req.journal.accepted.as_reference() or self.motion.action_id != execution.canonical_action(req).record_id:
                raise ValueError('Support motion targets another proposal')
            env = req.environment
            if not self.paths or self.paths.as_reference() != env.path or (self.paths.action,self.paths.before_state,self.paths.proposed_state) != (env.action,env.before_state,env.proposed_state):
                raise ValueError('Support paths do not bind the exact proposal')
            if not any(c.segments == self.motion.segments for c in self.paths.candidates): raise ValueError('Support motion differs from original bound path candidates')
            moving = execution.moving_occurrences(req)
            if any(set(s.moving_occurrence_ids) != moving for s in self.motion.segments): raise ValueError('Support motion changes moving inventory')
            target = {o.occurrence_id:o.placement for o in req.proposed.occurrences if o.occurrence_id in moving}
            if {p.occurrence_id:p.placement for p in self.motion.segments[-1].end_poses} != target: raise ValueError('Support motion changes final proposal poses')
        segments = {s.segment_id: s for s in self.motion.segments} if self.motion else {}
        for p in self.phases:
            if p.group_id not in groups or set(p.members) != groups[p.group_id]: raise ValueError('Support phase changes group membership')
            if p.location in {'before', 'after'}:
                expected = before if p.location == 'before' else after
                if any(expected[x.occurrence_id] != x.placement for x in p.poses): raise ValueError('Support poses differ from exact state')
            if p.segment_id is not None and p.segment_id not in segments: raise ValueError('Unknown support path segment')
            if p.location == 'continuous_segment':
                s = segments[p.segment_id]
                if {x.occurrence_id: x.placement for x in p.poses} != {x.occurrence_id: x.placement for x in s.start_poses}:
                    raise ValueError('Continuous support must bind exact segment poses')
        return self


class PhaseResult(VersionedRecord):
    phase: SupportPhase
    calculations: physics.StaticResult | None
    outcome: Literal['passed', 'failed', 'unresolved']
    limitations: tuple[Text, ...]


class SupportResult(VersionedRecord):
    request: RecordReference
    receipt: ValidationReceipt
    phases: tuple[PhaseResult, ...]
    omitted: tuple[RecordReference, ...]
    limitations: tuple[Text, ...]
    authority: Literal['conditional_support_only_not_state_acceptance'] = 'conditional_support_only_not_state_acceptance'


def check_support(request):
    request = SupportRequest.model_validate(request)
    vreq = execution.validation_request(request.execution)
    check = next(c for c in vreq.checks if c.check_id == request.check_id)
    from .validation_source_bridge import support_findings
    results, gaps = [], [*execution.environment_gaps(request.execution),*support_findings(request)]
    if request.paths: gaps.extend(request.paths.limitations)
    if request.motion: gaps.extend(request.motion.limitations)
    for p in request.phases[:request.max_cases]:
        limits = list(p.limitations)
        for label, value in (('mass/centre-of-mass', p.mass_com_evidence), ('gravity', p.gravity_evidence),
                ('load transfer', p.load_transfer_evidence), ('support geometry', p.geometry_evidence), ('uncertainty', p.uncertainty_evidence)):
            if not value: limits.append('Missing '+label+' evidence')
        if p.contact.geometry not in p.geometry_evidence: limits.append('Contact geometry is not represented in support geometry evidence')
        if p.condition in {'held', 'clamped', 'loosely_joined', 'released', 'unresolved'}:
            limits.append('Grip/clamp/joint/release load-path qualification is not implemented by the static contact kernel')
        if p.case.fixtures: limits.append('Fixture reactions require qualified state-specific capacity/load-path assessment')
        if p.location == 'intermediate': limits.append('A discrete intermediate sample does not establish continuous segment support')
        if p.location == 'continuous_segment':
            s = next(s for s in request.motion.segments if s.segment_id == p.segment_id)
            if s.kind != 'translation' or s.start_poses != s.end_poses:
                limits.append('Moving continuous support is unsupported; endpoint statics cannot certify load transfer')
        calculations = physics.evaluate_static(p.contact, request.policy, p.case.loads, p.case.regime)
        outcome = {'passed_under_stated_conditions': 'passed', 'failed': 'failed', 'unresolved': 'unresolved'}[calculations.status]
        if limits: outcome = 'unresolved'
        results.append(PhaseResult(record_id=p.record_id+':result', revision=request.fingerprint(), phase=p,
            calculations=calculations, outcome=outcome, limitations=tuple(limits)))
    omitted = tuple(p.as_reference() for p in request.phases[request.max_cases:])
    if omitted: gaps.append('Support case budget exhausted')
    required_groups = {t.target_id for t in check.scope.targets if t.kind == 'group'}
    assessed_groups = {r.phase.group_id for r in results}
    if not required_groups or required_groups != assessed_groups: gaps.append('Required independent-group support scope is missing or mismatched')
    for group in required_groups:
        scoped = [r for r in results if r.phase.group_id == group]
        if {r.phase.phase_id for r in scoped} != set(check.scope.phases): gaps.append('Support phases incomplete for group '+group)
        if {r.phase.segment_id for r in scoped if r.phase.location == 'continuous_segment'} != set(check.scope.path_segments):
            gaps.append('Continuous path support incomplete for group '+group)
    if check.scope.limitations: gaps.extend(check.scope.limitations)
    full = bool(results) and not gaps and all(r.outcome == 'passed' for r in results)
    outcome = 'passed' if full else 'failed' if not gaps and any(r.outcome == 'failed' for r in results) else 'unresolved'
    evidence = (request.as_reference(), *(r.as_reference() for r in results))
    if request.motion: evidence += (request.motion.as_reference(),)
    receipt = ValidationReceipt(record_id=request.record_id+':receipt', revision=request.fingerprint(), context=vreq.context,
        validation_request=vreq.as_reference(), check_id=check.check_id, owner_id=OWNER_ID, basis=check.required_basis,
        outcome=outcome, coverage='full_requested_scope' if full else 'partial', scope=check.scope,
        original_artifacts=(), evidence=evidence, explanation='Conditional static support; original per-phase calculations and limits retained')
    return SupportResult(record_id=request.record_id+':result', revision=request.fingerprint(), request=request.as_reference(),
        receipt=receipt, phases=tuple(results), omitted=omitted, limitations=tuple(dict.fromkeys(gaps)))
