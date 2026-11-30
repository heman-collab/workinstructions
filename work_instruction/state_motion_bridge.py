"""Program 19: exact installation-state adaptation to the shared motion engine."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field, model_validator
from . import state_execution_checks as execution
from .assembly_contracts import MotionRequest, MotionSegment, RecordReference, ValidationBundle, ValidationReceipt, VersionedRecord
from .contract_core import Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, unique

OWNER_ID='wi_state_motion'


def owner_stamp(): return sha256(Path(__file__).read_bytes()).hexdigest()


class PathCandidate(VersionedRecord):
    segments: Annotated[tuple[MotionSegment, ...], Field(min_length=1)]
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    rationale: Text


class InstallationPaths(VersionedRecord):
    action: RecordReference
    before_state: RecordReference
    proposed_state: RecordReference
    candidates: tuple[PathCandidate, ...]
    limitations: tuple[Text, ...] = ()
    candidate_omissions: tuple[Text, ...] = ()
    generation_attempts: NonnegativeInteger = 0

    @model_validator(mode='after')
    def distinct(self):
        unique((p.record_id for p in self.candidates),'installation candidate paths')
        return self


class InstallationRequest(VersionedRecord):
    execution: execution.CheckExecutionRequest
    check_id: Identifier
    paths: InstallationPaths
    clearance_policy: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    max_attempts: PositiveInteger
    attempted: tuple[Sha256, ...] = ()
    engine_revision: RecordReference
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256!=owner_stamp(): raise ValueError('Stale installation adapter')
        env=self.execution.environment
        if (self.paths.action,self.paths.before_state,self.paths.proposed_state)!=(env.action,env.before_state,env.proposed_state):
            raise ValueError('Installation paths belong to another exact proposal')
        if env.path!=self.paths.as_reference(): raise ValueError('Manifest does not bind the exact path alternatives')
        vreq=execution.validation_request(self.execution)
        check=next((c for c in vreq.checks if c.check_id==self.check_id),None)
        if check is None or check.owner_id!=OWNER_ID: raise ValueError('Installation adapter is not the requested specialist owner')
        if not {self.engine_revision,*self.clearance_policy} <= set(self.execution.dependencies):
            raise ValueError('Motion engine and clearance revisions must bind the shared validation dependencies')
        unique(self.attempted,'attempted installation fingerprints')
        unique((p.record_id for p in self.clearance_policy),'clearance policies')
        return self


class EngineAssessment(VersionedRecord):
    motion: RecordReference
    engine_revision: RecordReference
    receipt: ValidationReceipt
    assessed_segments: tuple[Identifier, ...]
    assessed_phases: tuple[Identifier, ...]
    limitations: tuple[Text, ...]


class MotionAttempt(VersionedRecord):
    attempt_sha256: Sha256
    candidate: RecordReference
    motion: MotionRequest | None
    assessment: EngineAssessment | None
    status: Literal['passed','failed','unresolved','unsupported','invalid']
    explanation: Text


class InstallationResult(VersionedRecord):
    request: RecordReference
    receipt: ValidationReceipt
    attempts: tuple[MotionAttempt, ...]
    selected_path: RecordReference | None
    omitted_paths: tuple[RecordReference, ...]
    limitations: tuple[Text, ...]
    candidate_omissions: tuple[Text, ...] = ()
    scope: Literal['installation_motion_only_not_support_or_transition_acceptance']='installation_motion_only_not_support_or_transition_acceptance'


def build_motion(request, path):
    req=request.execution; action=execution.canonical_action(req); env=req.environment
    if action.kind not in {'position','insert'}: raise NotImplementedError('Installation bridge handles position/insert only; mounting and other motions have separate owners')
    if any(s.kind=='unsupported' for s in path.segments): raise NotImplementedError('Path contains an explicitly unsupported movement representation')
    moving={o.occurrence_id for o in action.occurrences if o.role in {'introduced','replacement'}}
    if not moving: raise ValueError('Installation action has no introduced/replacement members')
    target={o.occurrence_id:o.placement for o in req.proposed.occurrences if o.occurrence_id in moving}
    if any(p is None for p in target.values()): raise ValueError('Exact proposed target placement missing')
    if any(set(s.moving_occurrence_ids)!=moving for s in path.segments): raise ValueError('Path drops or adds moving installation members')
    if {p.occurrence_id:p.placement for p in path.segments[-1].end_poses}!=target:
        raise ValueError('Path target differs from exact proposed installation poses')
    gaps=execution.environment_gaps(req)
    motion=MotionRequest(record_id=path.record_id+':motion',revision=request.fingerprint(),context=req.journal.accepted.context,
        action_id=action.record_id,catalogue=req.journal.plan.catalogue.as_reference(),before_state=req.journal.accepted.as_reference(),segments=path.segments,
        obstacles=tuple(o.as_reference() for o in env.objects if o.disposition=='included'),tools=tuple(d.as_reference() for d in req.selected_devices),
        fixtures=tuple(o.as_reference() for o in env.objects if o.category=='fixture' and o.disposition=='included'),
        handling_equipment=tuple(o.as_reference() for o in env.objects if o.category=='handling' and o.disposition=='included'),
        environment_completeness='limited' if gaps else 'owner_declared_complete',limitations=gaps,clearance_requirements=request.clearance_policy)
    motion.assert_catalogue(req.journal.plan.catalogue)
    return motion


def check_installation(request, engine=None):
    request=InstallationRequest.model_validate(request)
    vreq=execution.validation_request(request.execution)
    check=next(c for c in vreq.checks if c.check_id==request.check_id)
    attempts=[]; omitted=[]; limitations=list(request.paths.limitations)
    gaps=execution.environment_gaps(request.execution); limitations.extend(gaps)
    selected=None; accepted=None; seen=set(request.attempted)
    for path in request.paths.candidates:
        # Fingerprints include state/path/tool/environment/policy/engine versions.
        fingerprint=sha256((vreq.fingerprint()+path.fingerprint()+request.engine_revision.fingerprint()+
            ''.join(p.fingerprint() for p in request.clearance_policy)).encode()).hexdigest()
        if fingerprint in seen or len(attempts)>=request.max_attempts or selected:
            omitted.append(path.as_reference()); continue
        seen.add(fingerprint)
        motion=None; assessment=None; status='unresolved'; explanation='Shared motion engine capability not installed'
        try:
            motion=build_motion(request,path)
            if engine is not None:
                assessment=EngineAssessment.model_validate(engine(motion,vreq,check))
                if assessment.motion!=motion.as_reference() or assessment.engine_revision!=request.engine_revision:
                    raise ValueError('Engine report targets stale motion or engine revision')
                receipt=assessment.receipt
                ValidationBundle(record_id=path.record_id+':receipt-binding',revision='1',context=vreq.context,request=vreq,receipts=(receipt,),status='partial')
                if receipt.check_id!=check.check_id: raise ValueError('Motion engine returned another check')
                full=(set(assessment.assessed_segments)=={s.segment_id for s in path.segments} and
                    set(assessment.assessed_phases)==set(check.scope.phases) and receipt.coverage=='full_requested_scope' and
                    not assessment.limitations and not gaps and not request.paths.limitations)
                status=receipt.outcome if receipt.outcome in {'failed','unsupported'} else 'unresolved'
                explanation=receipt.explanation
                if receipt.outcome=='passed' and full:
                    status='passed'; selected=path.as_reference(); accepted=receipt
                elif receipt.outcome in {'passed','not_applicable'}:
                    explanation='Native claim does not establish full exact-path/environment installation coverage'
        except NotImplementedError as exc: status='unsupported'; explanation=str(exc)
        except (ValueError,TimeoutError) as exc: status='invalid'; explanation=str(exc)
        attempts.append(MotionAttempt(record_id=path.record_id+':attempt',revision=fingerprint,attempt_sha256=fingerprint,
            candidate=path.as_reference(),motion=motion,assessment=assessment,status=status,explanation=explanation))
    if omitted: limitations.append('Bounded, already-attempted or unneeded alternatives omitted; no physical impossibility inferred')
    if not attempts: limitations.append('No fresh candidate installation path assessed')
    if accepted is None:
        # Failed individual alternatives cannot prove all possible installations
        # impossible. Preserve each original failure but aggregate unresolved.
        accepted=execution._missing(vreq,check,'No fully assessed passing installation path; see original attempts and omissions')
    return InstallationResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request.as_reference(),receipt=accepted,
        attempts=tuple(attempts),selected_path=selected,omitted_paths=tuple(omitted),limitations=tuple(dict.fromkeys(limitations)),candidate_omissions=request.paths.candidate_omissions)


def paths_from_starts(result):
    from .start_position_planner import verify_result
    result=verify_result(result); req=result.request
    candidates=tuple(PathCandidate(record_id=c.record_id+':path',revision=c.revision,segments=(c.segment,),
        evidence=(result.as_reference(),*c.evidence),rationale=c.rationale) for c in result.candidates)
    return InstallationPaths(record_id=req.record_id+':paths',revision=result.revision,action=req.action,
        before_state=req.before_state,proposed_state=req.proposed_state,candidates=candidates,limitations=result.limitations,
        candidate_omissions=result.omissions,generation_attempts=result.attempts)
