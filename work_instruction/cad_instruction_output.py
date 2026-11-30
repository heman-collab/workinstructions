"""Program 26: source-bound content preparation, never sequence or physics work."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from collections import OrderedDict
from threading import RLock
from typing import Annotated, Literal
from pydantic import Field, field_validator, model_validator
from . import assembly_plan_validation as coverage
from .assembly_contracts import (AssemblyAction, CandidateStep, InputSnapshot,
    RecordReference, RequirementRecord, VersionedRecord)
from .assembly_precedence import NormalizedConstraint
from .assembly_action_plan import ActionSemantics
from .cad_sequence_bridge import ToolSelection
from handling_fixture_context import Device
from .assembly_sequence_planner import Attempt
from .contract_core import ContractModel, Sha256, Text, canonical_json_bytes, unique
from .validation_source_bridge import OriginalSource

OWNER_ID = 'wi_output'
CATEGORIES = ('method', 'tools', 'settings', 'safety', 'acceptance', 'readiness')
_RESULTS = OrderedDict()
_LOCK = RLock()


def _key(value):
    return sha256(canonical_json_bytes(value.model_dump(mode='json') if hasattr(value,'model_dump') else value)).hexdigest()


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class ContentDeclaration(VersionedRecord):
    action: RecordReference
    category: Literal['method', 'tools', 'settings', 'safety', 'acceptance', 'readiness']
    disposition: Literal['supplied', 'not_required', 'missing']
    text: Text
    evidence: tuple[RecordReference, ...]
    author: Text
    # Supplied text is not authenticated approval, even if its author is named.
    review_required: Literal[True] = True

    @model_validator(mode='after')
    def sourced(self):
        if self.disposition != 'missing' and not self.evidence:
            raise ValueError('Content/applicability declarations require source evidence')
        return self


class ContentRequest(VersionedRecord):
    coverage: coverage.PlanCoverageResult
    inputs: InputSnapshot
    declarations: tuple[ContentDeclaration, ...] = ()
    attempts: tuple[Attempt, ...] = ()
    source_context: tuple[OriginalSource, ...] = ()
    owner_sha256: Sha256

    @field_validator('coverage', mode='wrap')
    @classmethod
    def owned_coverage(cls, value, handler):
        return coverage.verified_result(value)

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp():
            raise ValueError('Stale instruction content owner')
        cat = self.coverage.request.journal.plan.catalogue
        if self.inputs != cat.model.inputs:
            raise ValueError('Content BOM/CAD source revisions differ from covered inputs')
        actions = {s.action for s in self.coverage.request.candidate.steps}
        unique((d.record_id for d in self.declarations), 'content declaration identities')
        unique(((d.action, d.category) for d in self.declarations), 'action content categories')
        if any(d.action not in actions for d in self.declarations):
            raise ValueError('Content targets a stale or unselected action')
        unique((a.record_id for a in self.attempts), 'search attempts')
        canonical = {a.as_reference() for a in cat.actions}
        if any(a.action not in canonical for a in self.attempts):
            raise ValueError('Search attempt references another catalogue')
        return self


class IllustrationIntent(ContractModel):
    action: RecordReference
    before_state: RecordReference
    after_state: RecordReference
    occurrence_ids: tuple[Text, ...]
    depiction: Literal['static'] = 'static'
    # Endpoints alone never establish a validated trajectory.


class ActionContent(ContractModel):
    action: AssemblyAction
    semantics: ActionSemantics
    step: CandidateStep
    declarations: tuple[ContentDeclaration, ...]
    original_evidence: tuple[RecordReference, ...]
    tool_selections: tuple[ToolSelection, ...]
    selected_devices: tuple[Device, ...]
    requirements: tuple[RequirementRecord, ...]
    future_obligations: tuple[RequirementRecord, ...]
    future_constraints: tuple[NormalizedConstraint, ...]
    text: Text
    wording_provenance: Literal['template'] = 'template'
    review_required: Literal[True] = True
    missing: tuple[Text, ...]


class ContentResult(VersionedRecord):
    request: ContentRequest
    actions: tuple[ActionContent, ...]
    illustration_requests: tuple[IllustrationIntent, ...]
    status: Literal['prepared_draft', 'diagnostic']
    findings: tuple[Text, ...]
    release_authorized: Literal[False] = False


def prepare_content(request):
    request = ContentRequest.model_validate(request)
    covered = request.coverage
    cat = covered.request.journal.plan.catalogue
    canonical = {a.record_id: a for a in cat.actions}
    from .instruction_source_bridge import describe, requirements
    describe(request.source_context,cat)
    if any(r not in covered.request.requirements for r in requirements(request.source_context)):
        raise ValueError('Safety content requirements are absent from current coverage')
    content, illustrations, findings = [], [], []
    if covered.assessment.result.outcome != 'complete_draft':
        findings.append('Whole-plan coverage is '+covered.assessment.result.outcome)
    for step in covered.request.candidate.steps:
        action = canonical[step.action.record_id]
        semantics = next(s for s in covered.request.journal.plan.semantics if s.action == step.action)
        declarations = tuple(d for d in request.declarations if d.action == step.action)
        by_category = {d.category: d for d in declarations}
        missing = tuple(c for c in CATEGORIES if c not in by_category or by_category[c].disposition == 'missing')
        # Preserve canonical facts alongside authored statements; contradictions
        # cannot be hidden by a not-required applicability declaration.
        present = {'method': bool(action.method), 'tools': bool(action.tools),
            'settings': bool(action.parameters), 'safety': bool(action.safety_requirements),
            'acceptance': bool(action.completion_conditions), 'readiness': bool(action.preconditions)}
        conflicts = tuple(c+' contradicts canonical content' for c,d in by_category.items()
            if d.disposition == 'not_required' and present[c])
        gaps = (*missing, *conflicts)
        findings.extend(action.record_id+': '+g for g in gaps)
        wording = action.kind.replace('_', ' ').capitalize()+'; canonical action '+action.record_id+'.'
        wording+='\n'+'\n'.join(describe(request.source_context,cat,action)) if request.source_context else ''
        content.append(ActionContent(action=action, semantics=semantics, step=step, declarations=declarations,
            original_evidence=tuple(e.as_reference() for e in covered.request.evidence if e.bundle.request.action == step.action),
            tool_selections=tuple(e.request.execution.tool_selection for e in covered.request.evidence
                if e.bundle.request.action==step.action and e.request.execution.tool_selection is not None),
            selected_devices=tuple(d for e in covered.request.evidence if e.bundle.request.action==step.action for d in e.request.execution.selected_devices),
            requirements=tuple(r for r in covered.request.requirements if r.due_action_id==action.record_id),
            future_obligations=tuple(r for r in covered.future_obligations if r.due_action_id == action.record_id),
            future_constraints=tuple(c for c in covered.future_constraints if (c.due_action or c.after) == step.action),
            text=wording, missing=gaps))
        illustrations.append(IllustrationIntent(action=step.action, before_state=step.before_state,
            after_state=step.after_state, occurrence_ids=tuple(o.occurrence_id for o in action.occurrences)))
    result = ContentResult(record_id=request.record_id+':result', revision=request.fingerprint(), request=request,
        actions=tuple(content), illustration_requests=tuple(illustrations), findings=tuple(findings),
        status='diagnostic' if findings else 'prepared_draft')
    with _LOCK:
        _RESULTS[_key(result)] = result
        while len(_RESULTS)>128: _RESULTS.popitem(last=False)
    return result


def verified_content(value):
    with _LOCK: result = _RESULTS.get(_key(value))
    if result is None or result.request.owner_sha256 != owner_stamp():
        raise ValueError('Altered instruction content result or cold cache; explicitly reload with its owner')
    coverage.verified_result(result.request.coverage)
    return result


def reload_content(serialized, current_request):
    saved = ContentResult.model_validate_json(serialized)
    if saved.request != current_request or saved != prepare_content(current_request):
        raise ValueError('Changed inputs or altered saved content')
    return verified_content(saved)
