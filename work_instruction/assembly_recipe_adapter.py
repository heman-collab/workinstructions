"""Program 27: exact selected-plan conversion into the shared canonical recipe."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from collections import OrderedDict
from threading import RLock
from typing import Literal
from pydantic import field_validator, model_validator
from . import cad_instruction_output as content
from .assembly_contracts import (ActionStepMapping, CanonicalRecipe, InstructionStep,
    RecipeHandoff, RecipeConditionEvidence, RecordReference, StepActionUse, VersionedRecord)
from .contract_core import ContractModel, Identifier, Sha256, Text, canonical_json_bytes, unique

OWNER_ID = 'wi_adapter'
_RESULTS = OrderedDict()
_LOCK = RLock()


def _key(value):
    return sha256(canonical_json_bytes(value.model_dump(mode='json') if hasattr(value,'model_dump') else value)).hexdigest()


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class PresentationStep(ContractModel):
    step_id: Identifier
    actions: tuple[StepActionUse, ...]

    @model_validator(mode='after')
    def nonempty(self):
        if not self.actions: raise ValueError('Presentation step requires an action')
        unique((a.action_id for a in self.actions), 'presentation step actions')
        return self


class RecipeRequest(VersionedRecord):
    content: content.ContentResult
    presentation: tuple[PresentationStep, ...] = ()
    owner_sha256: Sha256

    @field_validator('content', mode='wrap')
    @classmethod
    def exact_content(cls, value, handler):
        return content.verified_content(value)

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale recipe adapter owner')
        unique((s.step_id for s in self.presentation), 'presentation step IDs')
        return self


class StepContent(ContractModel):
    step_id: Identifier
    actions: tuple[content.ActionContent, ...]
    # Canonical action data is retained once in the recipe. Repeated split
    # appearances reference the same occurrence, never another consumed part.


class RecipeResult(VersionedRecord):
    request: RecipeRequest
    handoff: RecipeHandoff | None
    step_content: tuple[StepContent, ...]
    initially_completed_actions: tuple[Identifier, ...]
    status: Literal['ready_for_rendering', 'blocked']
    blockers: tuple[Text, ...]
    requested_profile: Literal['validated_planning_draft'] = 'validated_planning_draft'
    produced_profile: Literal['validated_planning_draft', 'diagnostic']
    review_status: Literal['pending'] = 'pending'
    release_authorized: Literal[False] = False


def convert_recipe(request):
    request = RecipeRequest.model_validate(request)
    package = request.content
    covered = package.request.coverage
    candidate = covered.request.candidate
    cat = covered.request.journal.plan.catalogue
    blockers = list(package.findings)
    if covered.assessment.result.outcome != 'complete_draft':
        blockers.append('Automatic conversion requires current complete planning coverage')
    if not package.actions: blockers.append('No new candidate actions to convert')
    ordered = [c.action.record_id for c in package.actions]
    by_id = {c.action.record_id: c for c in package.actions}
    presentation = request.presentation or tuple(PresentationStep(step_id='step-'+str(i+1),
        actions=(StepActionUse(action_id=key, segment=1),)) for i,key in enumerate(ordered))
    flattened = [a.action_id for s in presentation for a in s.actions]
    collapsed = [key for i,key in enumerate(flattened) if i == 0 or flattened[i-1] != key]
    if collapsed != ordered:
        blockers.append('Presentation omits, adds, reorders or interleaves selected actions')
    introduced = [o.occurrence_id for c in package.actions for o in c.action.occurrences if o.role == 'introduced']
    if len(introduced) != len(set(introduced)):
        blockers.append('Selected actions double-consume an introduced physical occurrence')
    handoff, step_content = None, ()
    if not blockers:
        steps = tuple(InstructionStep(step_id=s.step_id, title=' / '.join(by_id[a.action_id].action.kind.replace('_',' ') for a in s.actions),
            text='\n'.join(by_id[a.action_id].text for a in s.actions), wording_provenance='template', actions=s.actions) for s in presentation)
        mappings = tuple(ActionStepMapping(action=by_id[key].action.as_reference(),
            step_ids=tuple(s.step_id for s in presentation if any(a.action_id == key for a in s.actions))) for key in ordered)
        try:
            recipe = CanonicalRecipe(record_id=request.record_id+':recipe', revision=request.fingerprint(), context=cat.context,
                catalogue=cat.as_reference(), origin='validated_plan', origin_record=candidate.as_reference(), physical_scope='declared_model',
                actions=tuple(c.action for c in package.actions), steps=steps, action_to_steps=mappings, status='ready_for_rendering')
            condition_receipts = tuple(RecipeConditionEvidence(action=r.action,condition_id=r.condition_id,
                before_state=r.before_state,after_state=r.proposed_state,requirements=r.requirements,
                receipt=r.as_reference(),evidence=r.evidence) for event in covered.request.journal.events
                if event.outcome.outcome=='accepted' and event.outcome.as_reference() in {s.transition for s in candidate.steps}
                for r in event.packet.conditions if r.status=='passed'
                and r.condition_id in {c.condition_id for a in cat.actions if a.as_reference()==r.action for c in (*a.preconditions,*a.completion_conditions)})
            handoff = RecipeHandoff(catalogue=cat, recipe=recipe, candidate=candidate, coverage=covered.assessment,
                planning_condition_evidence=condition_receipts)
            step_content = tuple(StepContent(step_id=s.step_id, actions=tuple(by_id[a.action_id] for a in s.actions)) for s in presentation)
        except ValueError as error:
            blockers.append('Recipe consistency: '+str(error))
    result = RecipeResult(record_id=request.record_id+':result', revision=request.fingerprint(), request=request,
        handoff=handoff, step_content=step_content, initially_completed_actions=candidate.initially_completed_actions,
        status='blocked' if blockers else 'ready_for_rendering', blockers=tuple(blockers),
        produced_profile='diagnostic' if blockers else 'validated_planning_draft')
    with _LOCK:
        _RESULTS[_key(result)] = result
        while len(_RESULTS)>128: _RESULTS.popitem(last=False)
    return result


def verified_recipe(value):
    with _LOCK: result = _RESULTS.get(_key(value))
    if result is None or result.request.owner_sha256 != owner_stamp():
        raise ValueError('Altered recipe conversion result or cold cache; explicitly reload with its owner')
    content.verified_content(result.request.content)
    return result


def reload_recipe(serialized, current_request):
    saved = RecipeResult.model_validate_json(serialized)
    if saved.request != current_request or saved != convert_recipe(current_request):
        raise ValueError('Changed inputs or altered saved recipe')
    return verified_recipe(saved)
