"""Immutable planning transitions with exact receipts and atomic local journals.

This is a planning simulation. It does not ingest authenticated factory events.
The file journal is a bounded local persistence implementation, not a database.
"""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Literal
from contextlib import contextmanager
from threading import RLock
import json
import os
import tempfile
from pydantic import field_validator, model_validator
from . import assembly_action_plan as actions, assembly_precedence as prerequisites
from .assembly_contracts import (AssemblyState, ActionProgress, OccurrenceState, JointState, RecordReference,
    TransitionRequest, TransitionRecord, ValidationBundle, VersionedRecord)
from .contract_core import ContractModel, FiniteNumber, Identifier, Sha256, Text, unique, canonical_json_bytes

BUBBLE_NAME='Assembly state and transitions'
OWNER_ID='wi_state'
def owner_stamp(): return sha256(Path(__file__).read_bytes()).hexdigest()

class Milestone(ContractModel):
    unit_id: Identifier
    stage: Literal['candidate','internally_assembled','ready_for_transfer','ready_to_mount','mounted_and_joined','released']
    definition: RecordReference
    evidence: tuple[RecordReference,...]
    status: Literal['active','invalidated']='active'
    authority: Literal['simulated_planning_readiness_not_physical_completion']='simulated_planning_readiness_not_physical_completion'

class PlanningState(AssemblyState):
    constraints: RecordReference
    milestones: tuple[Milestone,...] = ()
    future_obligations: tuple[RecordReference,...] = ()
    invalidated_actions: tuple[RecordReference,...] = ()
    @model_validator(mode='after')
    def distinct_milestones(self):
        unique((m.unit_id for m in self.milestones),'state unit milestones')
        return self

class TransitionIntent(VersionedRecord):
    request: TransitionRequest
    progress: Literal['in_progress','completed','blocked','failed','interrupted'] = 'completed'
    reason: Text | None = None
    @model_validator(mode='after')
    def reason_required(self):
        if self.progress in {'blocked','failed','interrupted'} and not self.reason: raise ValueError('Partial/failure progress needs a reason')
        return self

class ConditionEvidence(VersionedRecord):
    condition_id: Identifier
    owner_id: Identifier
    action: RecordReference
    before_state: RecordReference
    proposed_state: RecordReference
    requirements: tuple[RecordReference,...]
    evidence: tuple[RecordReference,...]
    status: Literal['passed','failed','unresolved']
    elapsed_seconds: FiniteNumber | None = None
    clock_basis: Text | None = None
    authority: Literal['supplied_owner_planning_evidence_not_authenticated_execution']='supplied_owner_planning_evidence_not_authenticated_execution'
    @model_validator(mode='after')
    def qualified(self):
        if self.status=='passed' and not self.evidence: raise ValueError('Condition pass needs evidence')
        if self.elapsed_seconds is not None and (self.elapsed_seconds<0 or not self.clock_basis): raise ValueError('Elapsed evidence needs nonnegative duration and explicit clock basis')
        return self

class TransitionPacket(VersionedRecord):
    intent: TransitionIntent
    validation: ValidationBundle | None = None
    conditions: tuple[ConditionEvidence,...] = ()
    @model_validator(mode='after')
    def distinct(self):
        unique((r.condition_id for r in self.conditions),'condition receipts')
        return self

class Event(VersionedRecord):
    packet: TransitionPacket
    outcome: TransitionRecord
    candidate: PlanningState | None
    # A candidate is always separately marked. Only an accepted outcome may
    # advance the journal's accepted state.

def initial_state(plan,constraints):
    plan=actions.verified_plan(plan); cat=plan.catalogue
    constraints=prerequisites.ConstraintResult.model_validate(constraints)
    if constraints.request.catalogue!=cat: raise ValueError('Initial prerequisite catalogue mismatch')
    return PlanningState(record_id=cat.record_id+':state',revision='0',context=cat.context,catalogue=cat.as_reference(),constraints=constraints.as_reference(),
        occurrences=tuple(OccurrenceState(occurrence_id=o,installation='positioned' if o in plan.initial_availability else 'uninstalled',
            attachment='unattached') for o in sorted(cat.model.occurrence_ids())),
        joints=tuple(JointState(joint_id=j.joint_id,connection='open',inspection='unassessed') for j in cat.model.joints),
        groups=cat.model.groups,progress=tuple(ActionProgress(action_id=a.record_id,status='pending') for a in cat.actions))

def propose(plan,state,intent):
    plan=actions.verified_plan(plan); state=PlanningState.model_validate(state); intent=TransitionIntent.model_validate(intent)
    state.assert_catalogue(plan.catalogue); req=intent.request
    req.context.assert_current(state.context)
    if req.catalogue!=plan.catalogue.as_reference() or req.expected_state!=state.as_reference(): raise ValueError('Stale proposed state/catalogue')
    action=next((a for a in plan.catalogue.actions if a.record_id==req.action_id),None)
    if action is None: raise ValueError('Unknown transition action')
    if any(p.action_id==action.record_id and p.status=='completed' for p in state.progress): raise ValueError('Action already completed; intentional rework needs a distinct action')
    semantics=next(s for s in plan.semantics if s.action==action.as_reference())
    occ={o.occurrence_id:o for o in state.occurrences}; joints={j.joint_id:j for j in state.joints}; milestones={m.unit_id:m for m in state.milestones}
    obligations=list(state.future_obligations); invalidated=list(state.invalidated_actions)
    if intent.progress=='completed' and semantics.effects:
        for o in semantics.effects.occurrences: occ[o.occurrence_id]=o
        for j in semantics.effects.joints: joints[j.joint_id]=j
        for m in semantics.effects.milestones:
            milestones[m.unit_id]=Milestone(unit_id=m.unit_id,stage=m.stage,definition=m.as_reference(),evidence=(intent.as_reference(),))
        for key in semantics.effects.invalidates_action_keys:
            invalidated.append(next(m.action for m in plan.mappings if m.semantic_key==key))
        for unit_id in semantics.effects.invalidated_unit_ids:
            if unit_id in milestones: milestones[unit_id]=milestones[unit_id].validated_replace(status='invalidated',evidence=(*milestones[unit_id].evidence,intent.as_reference()))
    conditions=(*action.preconditions,*action.completion_conditions,*(c for m in semantics.effects.milestones for c in m.conditions)) if semantics.effects else (*action.preconditions,*action.completion_conditions)
    if intent.progress=='completed':
        for c in conditions:
            if c.required_for in {'execution','both'}: obligations.extend(c.evidence)
    progress=tuple(p if p.action_id!=action.record_id else ActionProgress(action_id=p.action_id,status=intent.progress,
        completion_record=intent.as_reference() if intent.progress=='completed' else None,reason=intent.reason) for p in state.progress)
    candidate=PlanningState(record_id=state.record_id,revision=intent.fingerprint(),context=state.context,catalogue=state.catalogue,
        constraints=state.constraints,
        occurrences=tuple(occ.values()),joints=tuple(joints.values()),groups=state.groups,progress=progress,milestones=tuple(milestones.values()),
        future_obligations=tuple(dict.fromkeys(obligations)),invalidated_actions=tuple(dict.fromkeys(invalidated)))
    candidate.assert_catalogue(plan.catalogue)
    return candidate

def _evaluate(plan,constraints,state,packet):
    if state.constraints!=constraints.as_reference(): raise ValueError('State prerequisite revision mismatch')
    req=packet.intent.request
    action=next((a for a in plan.catalogue.actions if a.record_id==req.action_id),None)
    if req.catalogue!=plan.catalogue.as_reference() or req.expected_state!=state.as_reference(): return 'conflict',None,'Expected accepted state/catalogue is stale'
    req.context.assert_current(state.context)
    if action is None: return 'rejected',None,'Unknown canonical action'
    if any(p.action_id==action.record_id and p.status=='completed' for p in state.progress): return 'rejected',None,'Duplicate completion; distinct recovery/repeat-inspection action required'
    candidate=propose(plan,state,packet.intent)
    if packet.intent.progress in {'failed','blocked','interrupted'}: return 'rejected',candidate,'Recorded '+packet.intent.progress+' without committing completion effects'
    if action.kind=='unsupported': return 'unresolved',candidate,action.unsupported_reason
    semantics=next(s for s in plan.semantics if s.action==action.as_reference())
    if packet.validation is not None:
        bundle=packet.validation
        bundle.context.assert_current(state.context)
        if (bundle.request.action,bundle.request.before_state,bundle.request.proposed_state)!=(action.as_reference(),state.as_reference(),candidate.as_reference()): return 'rejected',candidate,'Validation receipts target another action/before/proposed state'
        if bundle.request.checks!=semantics.checks or bundle.request.tools!=action.tools: return 'rejected',candidate,'Required specialist checks/tools changed or omitted'
        from .base_selection import native_failure
        if any(native_failure(r) for r in bundle.receipts): return 'rejected',candidate,'Specialist validation failed'
    completed={p.action_id for p in state.progress if p.status=='completed' and next(a.as_reference() for a in plan.catalogue.actions if a.record_id==p.action_id) not in state.invalidated_actions}
    predicate_evidence=[]
    for constraint in constraints.constraints:
        if constraint.predicate is None: continue
        report=next((r for r in packet.conditions if r.condition_id=='predicate:'+constraint.predicate.record_id),None)
        if report and report.status=='passed' and (report.action,report.before_state,report.proposed_state)==(action.as_reference(),state.as_reference(),candidate.as_reference()) and report.requirements==(constraint.predicate,) and report.owner_id in {c.owner_id for c in semantics.checks}:
            predicate_evidence.append(constraint.predicate)
    if action.record_id not in prerequisites.ready_frontier(constraints,completed,predicate_evidence): return 'unresolved',candidate,'Prerequisites unresolved, cyclic, conditional or incomplete'
    for use in action.occurrences:
        old=next(o for o in state.occurrences if o.occurrence_id==use.occurrence_id)
        if use.role in {'introduced','replacement'} and old.installation not in {'uninstalled','removed'}: return 'rejected',candidate,'Occurrence already allocated/introduced'
        if use.role in {'reference','removed'} and old.installation in {'uninstalled','removed'}: return 'unresolved',candidate,'Required occurrence unavailable'
    if not semantics.effects or not semantics.checks: return 'unresolved',candidate,'Explicit action semantics/checks missing'
    # Inspection cannot secretly alter the current connection; recovery keeps
    # completed progress historical and marks affected evidence invalid.
    if action.kind=='inspect' and any(j.connection!=next(s.connection for s in state.joints if s.joint_id==j.joint_id) for j in semantics.effects.joints): return 'rejected',candidate,'Inspection changes current connection'
    for m in semantics.effects.milestones:
        previous=next((v.stage for v in state.milestones if v.unit_id==m.unit_id and v.status=='active'),'candidate')
        if m.previous_stage and m.previous_stage!=previous: return 'unresolved',candidate,'Unit milestone precondition not satisfied'
        group=next(g for g in plan.catalogue.model.groups if g.group_id==m.unit_id)
        relevant=[j for j in plan.catalogue.model.joints if set(j.occurrence_ids)<=set(group.occurrence_ids)]
        if m.stage in {'mounted_and_joined','released'}: relevant=[j for j in plan.catalogue.model.joints if set(j.occurrence_ids)&set(group.occurrence_ids)]
        if m.stage!='candidate' and any(next(v.connection for v in candidate.joints if v.joint_id==j.joint_id) not in {'joined','tightened'} for j in relevant): return 'unresolved',candidate,'Unit readiness requires applicable joining completion'
    reports={r.condition_id:r for r in packet.conditions}
    required=list(action.preconditions)
    if packet.intent.progress=='completed': required.extend((*action.completion_conditions,*(c for m in semantics.effects.milestones for c in m.conditions)))
    for condition in required:
        if condition.required_for=='execution': continue
        if condition.required_for=='unresolved': return 'unresolved',candidate,'Requirement phase unresolved'
        report=reports.get(condition.condition_id)
        if report is None: return 'unresolved',candidate,'Completion/precondition owner evidence missing: '+condition.condition_id
        if (report.action,report.before_state,report.proposed_state)!=(action.as_reference(),state.as_reference(),candidate.as_reference()): return 'rejected',candidate,'Condition receipt targets another action/state'
        if set(report.requirements)!=set(condition.evidence) or not condition.evidence: return 'rejected',candidate,'Condition receipt omits/changes owner requirements'
        if report.owner_id not in {c.owner_id for c in semantics.checks}: return 'rejected',candidate,'Condition report not from a required specialist owner'
        if report.status=='failed': return 'rejected',candidate,'Condition failed'
        if report.status!='passed': return 'unresolved',candidate,'Condition unresolved'
    for constraint in constraints.constraints:
        if constraint.kind!='mandatory' or (constraint.due_action or constraint.after)!=action.as_reference() or constraint.elapsed_seconds is None or constraint.phase=='execution' or constraint.status=='inactive': continue
        if constraint.status=='conditional' and constraint.predicate_mode=='applicability' and constraint.predicate not in predicate_evidence: continue
        report=reports.get('elapsed:'+constraint.sources[0].record_id)
        if report is None or report.status!='passed' or report.elapsed_seconds is None or report.elapsed_seconds<constraint.elapsed_seconds:
            return 'unresolved',candidate,'Elapsed requirement lacks explicit sufficient clock evidence'
        if (report.action,report.before_state,report.proposed_state)!=(action.as_reference(),state.as_reference(),candidate.as_reference()) or set(report.requirements)!=set(constraint.evidence): return 'rejected',candidate,'Stale elapsed evidence'
        if report.owner_id not in {c.owner_id for c in semantics.checks}: return 'rejected',candidate,'Elapsed evidence not from a required specialist owner'
    if semantics.elapsed_seconds is not None and packet.intent.progress=='completed':
        report=reports.get('elapsed:'+action.record_id)
        if report is None or report.status!='passed' or report.elapsed_seconds is None or report.elapsed_seconds<semantics.elapsed_seconds: return 'unresolved',candidate,'Timed action lacks explicit sufficient clock evidence'
        if (report.action,report.before_state,report.proposed_state)!=(action.as_reference(),state.as_reference(),candidate.as_reference()) or report.requirements!=(semantics.clock_requirement,) or report.owner_id not in {c.owner_id for c in semantics.checks}: return 'rejected',candidate,'Timed action evidence scope/owner mismatch'
    bundle=packet.validation
    if bundle is None: return 'unresolved',candidate,'Specialist validation bundle missing'
    bundle.context.assert_current(state.context)
    expected=(action.as_reference(),state.as_reference(),candidate.as_reference())
    if (bundle.request.action,bundle.request.before_state,bundle.request.proposed_state)!=expected: return 'rejected',candidate,'Validation receipts target another action/before/proposed state'
    if bundle.request.checks!=semantics.checks or bundle.request.tools!=action.tools: return 'rejected',candidate,'Required specialist checks/tools changed or omitted'
    from .base_selection import native_failure
    if any(native_failure(r) for r in bundle.receipts): return 'rejected',candidate,'Specialist validation failed'
    if bundle.status=='blocked':
        return 'unresolved',candidate,'Blocked bundle lacks qualified failure evidence'
    if bundle.status!='complete': return 'unresolved',candidate,'Specialist checks missing or incomplete'
    return 'accepted',candidate,'Accepted simulated planning progress; future physical obligations remain outstanding'

def _event(plan,constraints,state,packet):
    verdict,candidate,reason=_evaluate(plan,constraints,state,packet)
    outcome=TransitionRecord(record_id=packet.intent.request.record_id+':outcome',revision=packet.fingerprint(),context=packet.intent.request.context,
        request=packet.intent.request,outcome=verdict,resulting_state=candidate.as_reference() if verdict=='accepted' else None,
        validation_receipts=tuple(r.as_reference() for r in packet.validation.receipts) if packet.validation else (),reason=reason)
    return Event(record_id=packet.intent.request.record_id+':event',revision=packet.fingerprint(),packet=packet,outcome=outcome,candidate=candidate)

class StateJournal(VersionedRecord):
    plan: actions.CanonicalPlan
    constraints: prerequisites.ConstraintResult
    initial: PlanningState
    accepted: PlanningState
    events: tuple[Event,...] = ()
    pending: tuple[TransitionIntent,...] = ()
    invalidated_pending: tuple[TransitionIntent,...] = ()
    owner_sha256: Sha256

    @field_validator('plan',mode='wrap')
    @classmethod
    def verified_plan(cls,value,handler): return actions.verified_plan(value)

    @model_validator(mode='after')
    def integrity(self):
        if self.owner_sha256!=owner_stamp(): raise ValueError('Stale state owner checkpoint; explicit migration/revalidation required')
        if self.constraints.request.catalogue!=self.plan.catalogue: raise ValueError('Checkpoint prerequisites/catalogue differ')
        if self.initial!=initial_state(self.plan,self.constraints): raise ValueError('Checkpoint initial state differs from inventory/constraints')
        unique((e.packet.intent.request.idempotency_key for e in self.events),'journal request deduplication keys')
        unique((e.packet.intent.request.record_id for e in self.events),'journal request identities')
        state=self.initial
        for event in self.events:
            expected=_event(self.plan,self.constraints,state,event.packet)
            if event!=expected: raise ValueError('Checkpoint event/effects/receipt integrity mismatch')
            if event.outcome.outcome=='accepted': state=event.candidate
        if state!=self.accepted: raise ValueError('Checkpoint accepted state disagrees with atomic event history')
        unique((p.request.idempotency_key for p in self.pending),'pending request keys')
        unique((p.request.record_id for p in self.pending),'pending request identities')
        unique((p.request.idempotency_key for p in self.invalidated_pending),'invalidated pending keys')
        for reserved in self.invalidated_pending:
            if any(p.request.idempotency_key==reserved.request.idempotency_key and p!=reserved for p in self.pending): raise ValueError('Invalidated pending identity reused')
            if any(e.packet.intent.request.idempotency_key==reserved.request.idempotency_key and e.packet.intent!=reserved for e in self.events): raise ValueError('Historical pending identity reused')
        for pending in self.pending:
            if pending.request.idempotency_key in {e.packet.intent.request.idempotency_key for e in self.events}: raise ValueError('Pending proposal is already resolved')
            propose(self.plan,state,pending)
        return self

def new_journal(plan,constraints):
    plan=actions.verified_plan(plan); constraints=prerequisites.ConstraintResult.model_validate(constraints)
    initial=initial_state(plan,constraints)
    return StateJournal(record_id=plan.record_id+':journal',revision='0',plan=plan,constraints=constraints,initial=initial,accepted=initial,owner_sha256=owner_stamp())

def transition(journal,packet):
    journal=StateJournal.model_validate(journal); packet=TransitionPacket.model_validate(packet)
    key=packet.intent.request.idempotency_key
    pending_match=next((p for p in (*journal.pending,*journal.invalidated_pending) if p.request.idempotency_key==key or p.request.record_id==packet.intent.request.record_id),None)
    if pending_match is not None and pending_match!=packet.intent: raise ValueError('Pending transition identity reused with a different intent payload')
    existing=next((e for e in journal.events if e.packet.intent.request.idempotency_key==key),None)
    if existing:
        if existing.packet!=packet: raise ValueError('Idempotency key reused with a different payload')
        return journal,existing
    if any(e.packet.intent.request.record_id==packet.intent.request.record_id for e in journal.events): raise ValueError('Transition request identity reused')
    event=_event(journal.plan,journal.constraints,journal.accepted,packet)
    accepted=event.candidate if event.outcome.outcome=='accepted' else journal.accepted
    # Any newly accepted state invalidates all other pending proposals. Retain
    # their original intents in the caller; resubmission yields an explicit conflict.
    pending=() if event.outcome.outcome=='accepted' else tuple(p for p in journal.pending if p.request.idempotency_key!=key)
    invalidated=journal.invalidated_pending
    if event.outcome.outcome=='accepted': invalidated=(*invalidated,*(p for p in journal.pending if p.request.idempotency_key!=key))
    result=journal.validated_replace(revision=str(len(journal.events)+1),accepted=accepted,events=(*journal.events,event),pending=pending,invalidated_pending=invalidated)
    return result,event

class JournalStore:
    """Atomic replace under an exclusive process/thread lock; no silent reset.

    A crash before replace leaves the previous complete document; a crash after
    replace leaves the new complete state/event/dedup document. An orphaned lock
    requires explicit operator review, never unsafe automatic lock stealing.
    """
    def __init__(self,path): self.path=Path(path); self._lock=RLock()

    @contextmanager
    def locked(self):
        with self._lock:
            lock=Path(str(self.path)+'.lock')
            fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            try: yield
            finally:
                os.close(fd); lock.unlink()

    def _read(self):
        document=json.loads(self.path.read_text(encoding='utf-8'))
        if set(document)!={'format','sha256','journal'} or document['format']!='wi-state-journal/1': raise ValueError('Incompatible checkpoint format')
        if sha256(canonical_json_bytes(document['journal'])).hexdigest()!=document['sha256']: raise ValueError('Corrupt checkpoint checksum')
        return StateJournal.model_validate(document['journal'])

    def _write(self,journal):
        data=journal.model_dump(mode='json')
        document=dict(format='wi-state-journal/1',sha256=sha256(canonical_json_bytes(data)).hexdigest(),journal=data)
        fd,name=tempfile.mkstemp(prefix=self.path.name+'.',suffix='.pending',dir=self.path.parent)
        try:
            with os.fdopen(fd,'wb') as stream:
                stream.write(canonical_json_bytes(document)); stream.flush(); os.fsync(stream.fileno())
            os.replace(name,self.path)
        finally:
            if os.path.exists(name): os.unlink(name)

    def initialize(self,journal):
        journal=StateJournal.model_validate(journal)
        with self.locked():
            if self.path.exists(): raise FileExistsError('Existing checkpoint requires explicit load/review')
            self._write(journal)

    def load(self,plan,constraints):
        with self.locked(): journal=self._read()
        if journal.plan!=actions.verified_plan(plan) or journal.constraints!=constraints: raise ValueError('Stale checkpoint source/catalogue/requirement phase; explicit applicability/rework review required')
        return journal

    def commit(self,packet):
        with self.locked():
            journal,event=transition(self._read(),packet)
            self._write(journal)
            return journal,event

    def save_pending(self,intent):
        with self.locked():
            journal=self._read(); propose(journal.plan,journal.accepted,intent)
            updated=journal.validated_replace(pending=(*journal.pending,intent))
            self._write(updated)
            return updated
