"""Program 17: bounded uniform-cost search through the authoritative state owner.

No state equivalence pruning, physics, action generation, or scheduling occurs.
Budgets are cooperative between owner calls, not preemption of native engines.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from time import monotonic
from typing import Literal
import json
import os
import tempfile

from pydantic import model_validator
from . import assembly_state as state
from .cad_sequence_bridge import SearchInput, Nonnegative, AlternativeRequest, AlternativeResponse
from .assembly_contracts import (CandidatePlan, CandidateStep, RecordReference, ScopeTarget,
    TransitionRequest, VersionedRecord)
from .contract_core import ContractModel, NonnegativeInteger, Sha256, Text, canonical_json_bytes, unique

OWNER_ID = 'wi_sequence'


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def model_key(request):
    value = request.model_dump(mode='json')
    # Resuming with changed resource ceilings is allowed, changing evidence,
    # objectives, catalogue or initial accepted history is not.
    del value['limits']
    return sha256(canonical_json_bytes(value)).hexdigest()


class Score(ContractModel):
    handling: Nonnegative = 0.
    reorientation: Nonnegative = 0.
    tool_change: Nonnegative = 0.

    @property
    def total(self):
        return self.handling + self.reorientation + self.tool_change


class Branch(ContractModel):
    journal: state.StateJournal
    next_index: NonnegativeInteger = 0


class Attempt(VersionedRecord):
    parent: RecordReference
    action: RecordReference
    intent: state.TransitionIntent | None
    event: state.Event | None
    status: Literal['accepted', 'rejected', 'unresolved', 'missing_cost', 'validation_error']
    explanation: Text


class AlternativeExchange(ContractModel):
    attempt_sha256: Sha256
    request: AlternativeRequest
    response: AlternativeResponse

    @model_validator(mode='after')
    def exact(self):
        if self.response.request!=self.request.as_reference(): raise ValueError('Alternative response targets another request')
        return self


class SearchSnapshot(VersionedRecord):
    model_sha256: Sha256
    owner_sha256: Sha256
    state_owner_sha256: Sha256
    frontier: tuple[Branch, ...]
    deferred: tuple[Branch, ...] = ()
    complete: tuple[Branch, ...] = ()
    attempts: tuple[Attempt, ...] = ()
    # A loaded checkpoint can resume safely, but is not a proof that a caller
    # retained every original frontier entry. Never infer optimality from it.
    resumed: bool = False
    alternative_attempts: tuple[AlternativeExchange, ...] = ()
    alternative_omissions: tuple[Text, ...] = ()


class SearchOutcome(VersionedRecord):
    request: RecordReference
    snapshot: SearchSnapshot
    incumbent: CandidatePlan | None
    score: Score | None
    termination: Literal['exhausted', 'attempt_limit', 'depth_limit', 'frontier_limit', 'memory_limit', 'time_limit', 'solution_limit', 'cancelled']
    quality: Literal['optimal_declared_model', 'best_complete_unproven', 'no_complete_candidate']
    limitations: tuple[Text, ...]
    proof: RecordReference | None = None
    coverage_required: Literal[True] = True
    release_authorized: Literal[False] = False

    @model_validator(mode='after')
    def claims(self):
        if (self.incumbent is None) != (self.score is None) or (self.incumbent is None) != (self.quality == 'no_complete_candidate'):
            raise ValueError('Search quality/score/incumbent disagree')
        if self.incumbent and self.incumbent.completion != 'complete_candidate':
            raise ValueError('Partial progress is not an incumbent')
        if self.quality == 'optimal_declared_model' and (self.termination != 'exhausted' or self.limitations or self.proof is None
                or self.snapshot.frontier or self.snapshot.deferred or self.snapshot.resumed):
            raise ValueError('Optimality requires exhausted, fully assessed declared search')
        return self


def _events(request, branch):
    return branch.journal.events[len(request.journal.events):]


def _history(request, branch):
    return tuple(e.packet.intent.request.action_id for e in _events(request, branch))


def score_branch(request, branch):
    costs = {c.action.record_id: c for c in request.costs}
    inventory={d.as_reference():(d.asset.kind,d.asset.owner.record_id,d.asset.target_id) for d in request.tool_inventory}
    tools = frozenset(inventory[r] for r in request.ranking.initial_tools)
    handling = reorientation = changes = 0.
    for event in _events(request, branch):
        cost = costs[event.packet.intent.request.action_id]
        if cost.handling is None or cost.reorientations is None or cost.tools is None:
            raise ValueError('Completed branch contains unsourced scoring inputs')
        handling += cost.handling * request.ranking.handling_weight
        reorientation += cost.reorientations * request.ranking.reorientation_weight
        if cost.tools:
            current = frozenset(inventory[r] for r in cost.tools)
            changes += float(tools != current) * request.ranking.tool_change_weight
            tools = current
    score = Score(handling=handling, reorientation=reorientation, tool_change=changes)
    if not __import__('math').isfinite(score.total):
        raise ValueError('Scoring total overflow')
    return score


def _key(request, branch):
    return score_branch(request, branch).total, _history(request, branch), branch.next_index


def _pending(branch):
    completed = {p.action_id for p in branch.journal.accepted.progress if p.status == 'completed'}
    return tuple(sorted((a for a in branch.journal.plan.catalogue.actions if a.record_id not in completed), key=lambda a: a.record_id))


def goals_met(request, branch):
    current = branch.journal.accepted
    invalidated = {r.record_id for r in current.invalidated_actions}
    for g in request.goals:
        if g.kind == 'action' and not any(p.action_id == g.target_id and p.status == 'completed' and p.action_id not in invalidated for p in current.progress):
            return False
        if g.kind == 'unit_stage' and not any(m.unit_id == g.target_id and m.stage == g.value and m.status == 'active' for m in current.milestones):
            return False
        if g.kind == 'joint_connection' and not any(j.joint_id == g.target_id and j.connection == g.value for j in current.joints):
            return False
        if g.kind == 'joint_inspection' and not any(j.joint_id == g.target_id and j.inspection == g.value for j in current.joints):
            return False
    return True


def candidate(request, branch):
    cat = request.journal.plan.catalogue
    actions = {a.record_id: a for a in cat.actions}
    steps = tuple(CandidateStep(action=actions[e.packet.intent.request.action_id].as_reference(),
        before_state=e.packet.intent.request.expected_state, after_state=e.candidate.as_reference(),
        transition=e.outcome.as_reference(), validation=e.packet.validation.as_reference()) for e in _events(request, branch))
    # Preserve exact goal definitions in SearchInput; the common plan references
    # their target objects for downstream whole-plan coverage.
    goals = tuple(dict.fromkeys(ScopeTarget(kind={'action':'action','unit_stage':'group','joint_connection':'joint','joint_inspection':'joint'}[g.kind],
        target_id=g.target_id) for g in request.goals))
    result = CandidatePlan(record_id=request.record_id+':candidate:'+branch.journal.accepted.fingerprint(), revision='1', context=cat.context,
        catalogue=cat.as_reference(), initial_state=request.journal.accepted.as_reference(), final_state=branch.journal.accepted.as_reference(),
        initially_completed_actions=tuple(p.action_id for p in request.journal.accepted.progress if p.status == 'completed'), steps=steps,
        required_goals=goals, achieved_goals=goals, completion='complete_candidate')
    result.assert_catalogue(cat)
    return result


def _verify_snapshot(request, value):
    value = SearchSnapshot.model_validate(value)
    if (value.model_sha256,value.owner_sha256,value.state_owner_sha256) != (model_key(request),owner_stamp(),state.owner_stamp()):
        raise ValueError('Stale search checkpoint model/scoring/evidence/engine')
    unique((a.record_id for a in value.attempts), 'search attempts')
    unique((a.attempt_sha256 for a in value.alternative_attempts),'alternative attempt fingerprints')
    for b in (*value.frontier,*value.deferred,*value.complete):
        if b.journal.plan != request.journal.plan or b.journal.constraints != request.journal.constraints or b.journal.initial != request.journal.initial:
            raise ValueError('Checkpoint branch belongs to another planning model')
        if b.journal.events[:len(request.journal.events)] != request.journal.events:
            raise ValueError('Checkpoint branch lost initial accepted history')
        if any(e.outcome.outcome != 'accepted' or e.packet.intent.progress != 'completed' for e in _events(request,b)):
            raise ValueError('Checkpoint promotes a rejected/partial branch')
        if b.next_index > len(_pending(b)):
            raise ValueError('Checkpoint expansion cursor outside canonical alternatives')
        score_branch(request,b)
    if any(not goals_met(request,b) for b in value.complete):
        raise ValueError('Checkpoint incumbent has incomplete goals')
    return value


def search(request, validate, *, checkpoint=None, cancelled=None, clock=monotonic, alternative_handler=None):
    request = SearchInput.model_validate(request)
    start = clock()
    if checkpoint is None:
        frontier, deferred, complete, attempts, resumed = [Branch(journal=request.journal)], [], [], [], False
        alternative_attempts=[]; alternative_omissions=[]
    else:
        saved = _verify_snapshot(request,checkpoint)
        frontier, deferred, complete, attempts, resumed = list((*saved.frontier,*saved.deferred)), [], list(saved.complete), list(saved.attempts), True
        alternative_attempts=list(saved.alternative_attempts); alternative_omissions=list(saved.alternative_omissions)
    call_attempts = 0
    reason = 'exhausted'
    costs = {c.action.record_id:c for c in request.costs}
    # Already accepted complete work is an incumbent even if cancellation or a
    # zero remaining resource budget prevents any new validation attempt.
    already_complete=[b for b in frontier if goals_met(request,b)]
    complete.extend(b for b in already_complete if b not in complete)
    frontier=[b for b in frontier if b not in already_complete]
    namespace=model_key(request)[:24]
    alternative_seen={a.attempt_sha256 for a in alternative_attempts}
    def retained_size():
        return (sum(len(b.journal.model_dump_json().encode()) for b in (*frontier,*deferred,*complete))+
            sum(len(a.model_dump_json().encode()) for a in attempts)+
            sum(len(a.model_dump_json().encode()) for a in alternative_attempts)+
            sum(len(s.encode()) for s in alternative_omissions))
    def request_alternatives(attempt):
        for route in request.alternative_routes:
            stop=None
            if len(alternative_attempts)>=request.limits.max_alternative_requests: stop='alternative request budget'
            elif cancelled and cancelled(): stop='cancellation'
            elif clock()-start>=request.limits.max_seconds: stop='time budget'
            elif retained_size()>request.limits.max_checkpoint_bytes: stop='retained-record memory budget'
            if stop:
                alternative_omissions.append(attempt.record_id+': remaining owner alternatives unassessed at '+stop)
                break
            digest=sha256(canonical_json_bytes(dict(model=model_key(request),state=attempt.parent.model_dump(mode='json'),
                action=attempt.action.model_dump(mode='json'),route=route.model_dump(mode='json')))).hexdigest()
            if digest in alternative_seen: continue
            alternative_seen.add(digest)
            question=AlternativeRequest(record_id=request.record_id+':alternative:'+digest,revision='1',owner_id=route.owner_id,
                action=attempt.action,before_state=attempt.parent,kind=route.kind,reason=attempt.explanation,
                evidence=tuple(dict.fromkeys((*route.evidence,attempt.as_reference(),request.validation_policy))))
            try:
                if alternative_handler is None: raise NotImplementedError('Alternative owner capability not installed')
                answer=AlternativeResponse.model_validate(alternative_handler(question))
                if answer.request!=question.as_reference(): raise ValueError('Alternative owner changed request identity')
            except (ValueError,NotImplementedError,TimeoutError) as exc:
                answer=AlternativeResponse(record_id=question.record_id+':response',revision='1',request=question.as_reference(),
                    status='unresolved',alternatives=(),evidence=(),explanation=type(exc).__name__+': '+str(exc))
            alternative_attempts.append(AlternativeExchange(attempt_sha256=digest,request=question,response=answer))
    while frontier:
        if cancelled and cancelled(): reason='cancelled'; break
        if clock()-start >= request.limits.max_seconds: reason='time_limit'; break
        if call_attempts >= request.limits.max_attempts: reason='attempt_limit'; break
        if len(complete) >= request.limits.max_solutions: reason='solution_limit'; break
        if len(frontier) > request.limits.max_frontier: reason='frontier_limit'; break
        # Conservative retained-record budget. One synchronous owner call may
        # overshoot before the next cooperative check; incumbent is never lost.
        size = retained_size()
        if size > request.limits.max_checkpoint_bytes: reason='memory_limit'; break
        frontier.sort(key=lambda b:_key(request,b))
        branch = frontier.pop(0)
        if goals_met(request,branch):
            complete.append(branch)
            continue
        pending = _pending(branch)
        if branch.next_index >= len(pending): continue
        if len(_history(request,branch)) >= request.limits.max_depth:
            deferred.append(branch)
            continue
        action = pending[branch.next_index]
        remainder = branch.validated_replace(next_index=branch.next_index+1)
        if remainder.next_index < len(pending): frontier.append(remainder)
        cost = costs.get(action.record_id)
        key = request.record_id+':search:'+namespace+':attempt:'+str(len(attempts))
        reserved={e.packet.intent.request.idempotency_key for e in branch.journal.events}
        reserved.update(e.packet.intent.request.record_id for e in branch.journal.events)
        reserved.update(p.request.idempotency_key for p in branch.journal.invalidated_pending)
        reserved.update(p.request.record_id for p in branch.journal.invalidated_pending)
        while key in reserved: key+=':new'
        call_attempts += 1
        if cost is None or cost.handling is None or cost.reorientations is None or cost.tools is None:
            attempts.append(Attempt(record_id=key,revision='1',parent=branch.journal.accepted.as_reference(), action=action.as_reference(),
                intent=None,event=None,status='missing_cost',explanation='Exact sourced handling/reorientation/tool inputs missing'))
            request_alternatives(attempts[-1])
            continue
        intent = state.TransitionIntent(record_id=key+':intent',revision='1',request=TransitionRequest(record_id=key,revision='1',
            context=branch.journal.accepted.context,idempotency_key=key,catalogue=branch.journal.plan.catalogue.as_reference(),
            action_id=action.record_id,expected_state=branch.journal.accepted.as_reference()))
        proposed = state.propose(branch.journal.plan,branch.journal.accepted,intent)
        try:
            packet = state.TransitionPacket.model_validate(validate(branch.journal,intent,proposed))
            if packet.intent != intent: raise ValueError('Validator changed exact pending intent')
            if packet.validation and not {request.validation_policy,*request.validation_dependencies}<=set(packet.validation.request.environment):
                raise ValueError('Validator omitted/changed shared policy or evidence dependencies')
            updated,event = state.transition(branch.journal,packet)
        except (ValueError, NotImplementedError, TimeoutError) as exc:
            attempts.append(Attempt(record_id=key,revision='1',parent=branch.journal.accepted.as_reference(),action=action.as_reference(),
                intent=intent,event=None,status='validation_error',explanation=type(exc).__name__+': '+str(exc)))
            request_alternatives(attempts[-1])
            continue
        status = event.outcome.outcome if event.outcome.outcome in {'accepted','rejected'} else 'unresolved'
        attempts.append(Attempt(record_id=key,revision='1',parent=branch.journal.accepted.as_reference(),action=action.as_reference(),
            intent=intent,event=event,status=status,explanation=event.outcome.reason))
        if status == 'accepted':
            child = Branch(journal=updated)
            score_branch(request,child)
            if goals_met(request,child): complete.append(child)
            else: frontier.append(child)
        else: request_alternatives(attempts[-1])
    if reason == 'exhausted' and deferred: reason='depth_limit'
    complete.sort(key=lambda b:_key(request,b))
    snapshot = SearchSnapshot(record_id=request.record_id+':search-checkpoint',revision=str(len(attempts)),model_sha256=model_key(request),
        owner_sha256=owner_stamp(),state_owner_sha256=state.owner_stamp(),frontier=tuple(frontier),deferred=tuple(deferred),
        complete=tuple(complete),attempts=tuple(attempts),resumed=resumed,alternative_attempts=tuple(alternative_attempts),
        alternative_omissions=tuple(alternative_omissions))
    limitations = list(request.omitted_alternatives)
    if any(a.status in {'unresolved','missing_cost','validation_error'} for a in attempts): limitations.append('Unresolved or unassessed alternatives remain in attempt records')
    if resumed: limitations.append('Resumed frontier is not an authenticated exhaustive-search proof')
    if alternative_attempts: limitations.append('Owner-directed alternatives require upstream canonical revision before search adoption; original responses retained')
    if alternative_omissions: limitations.append('Some owner-directed alternatives were not requested; explicit omissions retained')
    if reason != 'exhausted': limitations.append('Search stopped at '+reason)
    best = complete[0] if complete else None
    quality = 'no_complete_candidate' if best is None else ('best_complete_unproven' if limitations else 'optimal_declared_model')
    return SearchOutcome(record_id=request.record_id+':search-result',revision=snapshot.revision,request=request.as_reference(),snapshot=snapshot,
        incumbent=candidate(request,best) if best else None,score=score_branch(request,best) if best else None,
        termination=reason,quality=quality,limitations=tuple(limitations),proof=snapshot.as_reference() if quality=='optimal_declared_model' else None)


def save_checkpoint(path, snapshot):
    snapshot = SearchSnapshot.model_validate(snapshot)
    data = snapshot.model_dump(mode='json')
    document = {'format':'wi-sequence-checkpoint/1','sha256':sha256(canonical_json_bytes(data)).hexdigest(),'snapshot':data}
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=path.name+'.',suffix='.pending',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(document,stream,ensure_ascii=False,allow_nan=False)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def load_checkpoint(path, request):
    request = SearchInput.model_validate(request)
    document = json.loads(Path(path).read_text(encoding='utf-8'))
    if set(document) != {'format','sha256','snapshot'} or document['format'] != 'wi-sequence-checkpoint/1':
        raise ValueError('Unsupported search checkpoint envelope')
    if document['sha256'] != sha256(canonical_json_bytes(document['snapshot'])).hexdigest():
        raise ValueError('Search checkpoint checksum mismatch')
    return _verify_snapshot(request,document['snapshot'])
