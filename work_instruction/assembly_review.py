"""Program 30: immutable decisions, actual edit diffs and scoped invalidation.

Records supplied reviewer provenance; does not authenticate people, authorize
production, modify geometry, replan, or mark revalidation as performed.
"""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field, model_validator
from . import cad_instruction_output as content
from .assembly_contracts import (BoundRecord, CanonicalRecipe, ChangedRecord, InvalidationRequest,
    RecordReference, ReviewDecision, RevisionChange, VersionedRecord)
from .contract_core import ContractModel, Identifier, Sha256, Text, unique

OWNER_ID = 'wi_decisions'


def owner_stamp(): return sha256(Path(__file__).read_bytes()).hexdigest()


class ReviewSnapshot(BoundRecord):
    recipe: CanonicalRecipe
    declarations: tuple[content.ContentDeclaration, ...]
    coverage: tuple[RecordReference, ...]
    geometry: tuple[RecordReference, ...]
    assets: tuple[RecordReference, ...]
    pages: tuple[RecordReference, ...]
    integrity: tuple[RecordReference, ...]

    @model_validator(mode='after')
    def exact(self):
        self.context.assert_current(self.recipe.context)
        unique(((d.action,d.category) for d in self.declarations),'reviewed content categories')
        actions={a.as_reference() for a in self.recipe.actions}
        if any(d.action not in actions for d in self.declarations): raise ValueError('Review content has a stale action binding')
        for refs in (self.coverage,self.geometry,self.assets,self.pages,self.integrity): unique((r.record_id for r in refs),'review dependency identities')
        return self


class MeaningPreservation(VersionedRecord):
    before: RecordReference
    after: RecordReference
    responsible_owner: Literal['wi_action_plan']
    provider: Text
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    explanation: Text
    classification: Literal['wording_preserves_engineering_meaning'] = 'wording_preserves_engineering_meaning'
    authority: Literal['supplied_classification_not_authenticated_approval'] = 'supplied_classification_not_authenticated_approval'


class EditRequest(VersionedRecord):
    before: ReviewSnapshot
    after: ReviewSnapshot
    provider: Text
    provenance: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    meaning: MeaningPreservation | None = None
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact_revision(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale review owner')
        ChangedRecord(before=self.before.as_reference(),after=self.after.as_reference())
        if self.meaning is not None and (self.meaning.before!=self.before.as_reference() or self.meaning.after!=self.after.as_reference()):
            raise ValueError('Meaning-preservation classification is stale')
        return self


class FieldDiff(ContractModel):
    path: Text
    before_json: Text
    after_json: Text


class EditResult(VersionedRecord):
    request: EditRequest
    change: RevisionChange
    diff: tuple[FieldDiff, ...]
    affected_steps: tuple[Identifier, ...]
    revalidation: Literal['required', 'not_required_for_editorial_only']
    release_authorized: Literal[False] = False


def _diff(before,after,path='$'):
    import json
    if before==after: return []
    if isinstance(before,dict) and isinstance(after,dict):
        return [change for key in sorted(before.keys()|after.keys())
            for change in _diff(before.get(key),after.get(key),path+'.'+key)]
    return [FieldDiff(path=path,before_json=json.dumps(before,sort_keys=True,ensure_ascii=False),after_json=json.dumps(after,sort_keys=True,ensure_ascii=False))]


def classify_edit(request):
    request=EditRequest.model_validate(request)
    before,after=request.before,request.after
    fields=set(); engineering=False; wording=False
    old,new=before.recipe,after.recipe
    if old.context!=new.context or before.geometry!=after.geometry:
        fields.add('geometry'); engineering=True
    if old.catalogue!=new.catalogue or old.origin!=new.origin or old.origin_record!=new.origin_record or old.physical_scope!=new.physical_scope:
        fields.add('evidence'); engineering=True
    if before.coverage!=after.coverage: fields.add('evidence'); engineering=True
    old_actions={a.record_id:a for a in old.actions}; new_actions={a.record_id:a for a in new.actions}
    if old_actions!=new_actions:
        engineering=True
        if old_actions.keys()!=new_actions.keys(): fields.add('sequence')
        names={'occurrences':'quantity','depends_on':'dependency','method':'method','tools':'tool','parameters':'setting',
            'preconditions':'acceptance','completion_conditions':'acceptance','safety_requirements':'evidence'}
        for key in old_actions.keys() & new_actions.keys():
            a,b=old_actions[key],new_actions[key]
            for name,field in names.items():
                if getattr(a,name)!=getattr(b,name): fields.add(field)
        if not fields: fields.add('evidence')
    if [(s.step_id,s.actions) for s in old.steps]!=[(s.step_id,s.actions) for s in new.steps] or old.action_to_steps!=new.action_to_steps:
        fields.add('sequence'); engineering=True
    if [(s.title,s.text,s.wording_provenance) for s in old.steps]!=[(s.title,s.text,s.wording_provenance) for s in new.steps]:
        fields.add('wording'); wording=True
    # Only exact text changes may use a meaning-preservation declaration;
    # categories, applicability, source evidence and action identities are facts.
    def without_words(declarations):
        return [{k:v for k,v in d.model_dump(mode='json').items() if k not in {'text','revision'}} for d in declarations]
    if before.declarations!=after.declarations:
        if without_words(before.declarations)!=without_words(after.declarations):
            fields.add('evidence'); engineering=True
        else: fields.add('wording'); wording=True
    if (before.assets,before.pages,before.integrity)!=(after.assets,after.pages,after.integrity): fields.add('layout')
    # Changed status/findings, identities, or unclassified recipe fields must
    # not slip through as editorial just because visible wording is unchanged.
    def other_recipe(recipe):
        return {k:v for k,v in recipe.model_dump(mode='json').items() if k not in {'revision','actions','steps','action_to_steps','context','catalogue','origin','origin_record','physical_scope'}}
    if other_recipe(old)!=other_recipe(new): fields.add('evidence'); engineering=True
    classification='engineering' if engineering else 'ambiguous' if wording and request.meaning is None else 'editorial'
    if not fields: fields.add('evidence'); classification='ambiguous'
    old_steps={s.step_id:s for s in old.steps}; new_steps={s.step_id:s for s in new.steps}
    affected={key for key in old_steps.keys()|new_steps.keys() if old_steps.get(key)!=new_steps.get(key)}
    changed_actions={k for k in old_actions.keys()|new_actions.keys() if old_actions.get(k)!=new_actions.get(k)}
    if before.declarations!=after.declarations:
        changed_actions.update(d.action.record_id for d in (*before.declarations,*after.declarations))
    affected.update(s.step_id for s in (*old.steps,*new.steps) if any(a.action_id in changed_actions for a in s.actions))
    if 'geometry' in fields or 'layout' in fields or not affected: affected.update(old_steps.keys()|new_steps.keys())
    scopes=('content','visual') if classification=='editorial' else ('engineering','content','visual')
    targets=(after.as_reference(),)
    owners=('wi_output','wi_adapter','wi_illustrations','wi_generate') if classification=='editorial' else (
        'wi_action_plan','wi_review','wi_output','wi_adapter','wi_illustrations','wi_generate')
    invalidations=tuple(InvalidationRequest(owner_id=owner,targets=targets,
        reason=('Regenerate/review affected content and visuals; preserve engineering invariants' if classification=='editorial'
        else 'Engineering classification/rebuild and refreshed evidence required before reuse')) for owner in owners)
    change=RevisionChange(record_id=request.record_id+':change',revision=request.fingerprint(),context=after.context,
        classification=classification,changed_fields=tuple(sorted(fields)),records=(ChangedRecord(before=before.as_reference(),after=after.as_reference()),),
        required_reviews=scopes,invalidations=invalidations,resolution='pending')
    return EditResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request,change=change,
        diff=tuple(_diff(before.model_dump(mode='json'),after.model_dump(mode='json'))),affected_steps=tuple(sorted(affected)),
        revalidation='not_required_for_editorial_only' if classification=='editorial' else 'required')


class ReviewLog(VersionedRecord):
    decisions: tuple[ReviewDecision, ...] = ()

    @model_validator(mode='after')
    def distinct(self):
        unique((d.record_id for d in self.decisions),'review decision identities')
        return self


def record_decision(log,decision):
    log=ReviewLog.model_validate(log); decision=ReviewDecision.model_validate(decision)
    existing=next((d for d in log.decisions if d.record_id==decision.record_id),None)
    if existing is not None:
        if existing!=decision: raise ValueError('A recorded decision is immutable; submit a new decision ID')
        return log
    return log.validated_replace(revision=sha256((log.fingerprint()+decision.fingerprint()).encode()).hexdigest(),decisions=(*log.decisions,decision))


def review_status(log, snapshot, scope):
    """Latest supplied decision in the scope wins; stale acceptance never revives."""
    log=ReviewLog.model_validate(log); snapshot=ReviewSnapshot.model_validate(snapshot)
    if scope not in {'engineering','content','visual'}: raise ValueError('Unknown review scope')
    decisions=[d for d in log.decisions if d.scope==scope and d.context.assembly_id==snapshot.context.assembly_id]
    if not decisions: return 'pending'
    decision=decisions[-1]
    try: decision.assert_current(snapshot.context,(snapshot.as_reference(),),scope)
    except ValueError: return 'stale'
    return decision.outcome


def apply_decisions(edit, log):
    """Record review completion only; owner rebuild requests remain outstanding."""
    edit=EditResult.model_validate(edit)
    if edit!=classify_edit(edit.request): raise ValueError('Altered edit classification')
    log=ReviewLog.model_validate(log)
    decisions=[]
    for scope in edit.change.required_reviews:
        if review_status(log,edit.request.after,scope)=='accepted':
            decisions.append(next(d for d in reversed(log.decisions) if d.scope==scope and d.context.assembly_id==edit.request.after.context.assembly_id))
    reviewed=edit.change.classification!='ambiguous' and len(decisions)==len(edit.change.required_reviews)
    return edit.change.validated_replace(decisions=tuple(decisions),resolution='reviewed' if reviewed else 'pending')
