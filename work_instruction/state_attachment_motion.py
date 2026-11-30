"""Program 21: exact unit mounting/transfer adaptation; no physical solver."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field, model_validator
from . import state_execution_checks as execution
from . import state_motion_bridge as installation
from .assembly_contracts import MotionRequest, OccurrencePose, RecordReference, ValidationBundle, ValidationReceipt, VersionedRecord
from .contract_core import Identifier, PositiveInteger, Sha256, Text, unique

OWNER_ID = 'wi_attach'


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class UnitCondition(VersionedRecord):
    unit_id: Identifier
    before_state: RecordReference
    members: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    build_poses: tuple[OccurrencePose, ...]
    construction: Literal['complete', 'partial']
    rigidity: Literal['qualified_rigid', 'unresolved', 'flexible']
    rigidity_evidence: tuple[RecordReference, ...]
    load_transfer_evidence: tuple[RecordReference, ...]
    limitations: tuple[Text, ...] = ()

    @model_validator(mode='after')
    def exact(self):
        unique(self.members, 'unit members')
        unique((p.occurrence_id for p in self.build_poses), 'unit poses')
        if {p.occurrence_id for p in self.build_poses} != set(self.members):
            raise ValueError('Unit build poses must preserve every member')
        if self.rigidity == 'qualified_rigid' and not self.rigidity_evidence:
            raise ValueError('Grouping alone cannot qualify rigidity')
        return self


class MountingRequest(VersionedRecord):
    execution: execution.CheckExecutionRequest
    check_id: Identifier
    support_check_id: Identifier
    unit: UnitCondition
    paths: installation.InstallationPaths
    clearance_policy: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    engine_revision: RecordReference
    max_attempts: PositiveInteger
    attempted: tuple[Sha256, ...] = ()
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp():
            raise ValueError('Stale mounting adapter')
        req = self.execution
        action = execution.canonical_action(req)
        if action.kind not in {'group_mount', 'transfer', 'reorient'}:
            raise ValueError('Mounting owner requires a unit mount, transfer or reorientation')
        group = next((g for g in req.journal.accepted.groups if g.group_id == self.unit.unit_id), None)
        if group is None or self.unit.unit_id not in action.group_ids:
            raise ValueError('Unit is outside canonical action scope')
        if not set(self.unit.members) <= set(group.occurrence_ids):
            raise ValueError('Unit members differ from current source group')
        if self.unit.construction == 'complete' and set(self.unit.members) != set(group.occurrence_ids):
            raise ValueError('Complete unit omits source members')
        if self.unit.before_state != req.journal.accepted.as_reference():
            raise ValueError('Unit condition belongs to another state')
        before = {o.occurrence_id: o.placement for o in req.journal.accepted.occurrences}
        if any(before[p.occurrence_id] != p.placement for p in self.unit.build_poses):
            raise ValueError('Build poses differ from exact current state')
        env = req.environment
        if (self.paths.action, self.paths.before_state, self.paths.proposed_state) != (env.action, env.before_state, env.proposed_state) or env.path != self.paths.as_reference():
            raise ValueError('Mounting paths belong to another exact proposal')
        checks = {c.check_id: c for c in execution.validation_request(req).checks}
        if self.check_id not in checks or checks[self.check_id].owner_id != OWNER_ID:
            raise ValueError('Mounting check owner mismatch')
        if self.support_check_id not in checks or checks[self.support_check_id].owner_id != 'wi_state_support':
            raise ValueError('Mounting requires a distinct canonical support check')
        if not {self.unit.as_reference(), self.engine_revision, *self.clearance_policy} <= set(req.dependencies):
            raise ValueError('Unit condition, engine and clearance revisions must bind validation')
        unique(self.attempted, 'mounting attempt fingerprints')
        return self


class MountingResult(VersionedRecord):
    request: RecordReference
    receipt: ValidationReceipt
    attempts: tuple[installation.MotionAttempt, ...]
    support_receipts: tuple[ValidationReceipt, ...]
    selected_path: RecordReference | None
    omitted_paths: tuple[RecordReference, ...]
    limitations: tuple[Text, ...]
    authority: Literal['planning_mounting_only_not_safe_handling_or_state_completion'] = 'planning_mounting_only_not_safe_handling_or_state_completion'


def build_motion(request, path):
    req = request.execution
    members = set(request.unit.members)
    if any(s.kind == 'unsupported' for s in path.segments):
        raise NotImplementedError('Mounting path contains an explicitly unsupported movement representation')
    if any(set(s.moving_occurrence_ids) != members for s in path.segments):
        raise ValueError('Mounting path drops or adds unit members')
    if {p.occurrence_id: p.placement for p in path.segments[0].start_poses} != {p.occurrence_id: p.placement for p in request.unit.build_poses}:
        raise ValueError('Transfer must start at exact unit build poses')
    target = {o.occurrence_id: o.placement for o in req.proposed.occurrences if o.occurrence_id in members}
    if {p.occurrence_id: p.placement for p in path.segments[-1].end_poses} != target:
        raise ValueError('Mounting target differs from exact proposed poses')
    if execution.moving_occurrences(req) - members:
        raise ValueError('Moving members outside unit cannot disappear from mounting scope')
    # A qualified rigid unit cannot be silently pulled apart by member paths.
    from math import isclose
    def relative(poses):
        ordered = sorted(poses, key=lambda p: p.occurrence_id)
        anchor = ordered[0].placement.matrix
        values = []
        for p in ordered[1:]:
            b = p.placement.matrix
            values.extend(sum(anchor[4*k+i]*b[4*k+j] for k in range(3)) for i in range(3) for j in range(3))
            values.extend(sum(anchor[4*k+i]*(b[4*k+3]-anchor[4*k+3]) for k in range(3)) for i in range(3))
        return values
    baseline = relative(request.unit.build_poses)
    if any(not all(isclose(a,b,rel_tol=0.,abs_tol=1e-9) for a,b in zip(baseline,relative(poses)))
            for s in path.segments for poses in (s.start_poses,s.end_poses)):
        raise ValueError('Mounting path changes rigid-unit member relationships')
    gaps = execution.environment_gaps(req)
    result = MotionRequest(record_id=path.record_id+':mounting-motion', revision=request.fingerprint(),
        context=req.journal.accepted.context, action_id=execution.canonical_action(req).record_id,
        catalogue=req.journal.plan.catalogue.as_reference(), before_state=req.journal.accepted.as_reference(), segments=path.segments,
        obstacles=tuple(o.as_reference() for o in req.environment.objects if o.disposition == 'included'),
        tools=tuple(d.as_reference() for d in req.selected_devices),
        fixtures=tuple(o.as_reference() for o in req.environment.objects if o.category == 'fixture' and o.disposition == 'included'),
        handling_equipment=tuple(o.as_reference() for o in req.environment.objects if o.category == 'handling' and o.disposition == 'included'),
        environment_completeness='limited' if gaps else 'owner_declared_complete', limitations=gaps,
        clearance_requirements=request.clearance_policy)
    result.assert_catalogue(req.journal.plan.catalogue)
    return result


def check_mounting(request, engine=None, support=None):
    request = MountingRequest.model_validate(request)
    vreq = execution.validation_request(request.execution)
    check = next(c for c in vreq.checks if c.check_id == request.check_id)
    support_check = next(c for c in vreq.checks if c.check_id == request.support_check_id)
    gaps = list(execution.environment_gaps(request.execution)) + list(request.paths.limitations) + list(request.unit.limitations)
    if request.unit.rigidity != 'qualified_rigid': gaps.append('Rigid unit behavior is unqualified or unsupported')
    if not request.unit.load_transfer_evidence: gaps.append('Unit load-transfer basis missing')
    attempts, reports, omitted = [], [], []
    selected = receipt = None
    seen = set(request.attempted)
    for path in request.paths.candidates:
        key = sha256((vreq.fingerprint()+path.fingerprint()).encode()).hexdigest()
        if key in seen or len(attempts) >= request.max_attempts or selected:
            omitted.append(path.as_reference()); continue
        seen.add(key)
        motion = assessment = None
        status, reason = 'unresolved', 'Motion or state-support capability missing'
        try:
            motion = build_motion(request, path)
            original_support = None
            if support is not None:
                original_support = ValidationReceipt.model_validate(support(motion, vreq, support_check))
                ValidationBundle(record_id=path.record_id+':support-binding', revision='1', context=vreq.context,
                    request=vreq, receipts=(original_support,), status='partial')
                if original_support.check_id != support_check.check_id: raise ValueError('Wrong support check')
                reports.append(original_support)
            if engine is not None:
                assessment = installation.EngineAssessment.model_validate(engine(motion, vreq, check))
                if assessment.motion != motion.as_reference() or assessment.engine_revision != request.engine_revision:
                    raise ValueError('Stale mounting engine report')
                native = assessment.receipt
                ValidationBundle(record_id=path.record_id+':motion-binding', revision='1', context=vreq.context,
                    request=vreq, receipts=(native,), status='partial')
                if native.check_id != check.check_id: raise ValueError('Wrong mounting check')
                status = native.outcome if native.outcome in {'failed', 'unsupported'} else 'unresolved'
                reason = native.explanation
                segments = {s.segment_id for s in motion.segments}
                # Support must explicitly cover this entire path, not just endpoint stability.
                complete_support = original_support is not None and original_support.outcome == 'passed' and original_support.coverage == 'full_requested_scope' and set(original_support.scope.path_segments) == segments and not original_support.scope.limitations and motion.as_reference() in original_support.evidence
                full = native.outcome == 'passed' and native.coverage == 'full_requested_scope' and set(assessment.assessed_segments) == segments and set(assessment.assessed_phases) == set(check.scope.phases)
                unsupported = any(s.kind == 'unsupported' for s in motion.segments)
                if full and complete_support and not gaps and not assessment.limitations and not native.scope.limitations and not unsupported:
                    selected, receipt, status = path.as_reference(), native, 'passed'
        except NotImplementedError as exc:
            status, reason = 'unsupported', str(exc)
        except (ValueError, TimeoutError) as exc:
            status, reason = 'invalid', str(exc)
        attempts.append(installation.MotionAttempt(record_id=path.record_id+':attempt', revision=key, attempt_sha256=key,
            candidate=path.as_reference(), motion=motion, assessment=assessment, status=status, explanation=reason))
    if omitted: gaps.append('Unassessed alternatives retained; bounded failure is not universal impossibility')
    if receipt is None: receipt = execution._missing(vreq, check, 'No complete unit transfer/mounting path with exact motion and support evidence')
    return MountingResult(record_id=request.record_id+':result', revision=request.fingerprint(), request=request.as_reference(),
        receipt=receipt, attempts=tuple(attempts), support_receipts=tuple(reports), selected_path=selected,
        omitted_paths=tuple(omitted), limitations=tuple(dict.fromkeys(gaps)))
