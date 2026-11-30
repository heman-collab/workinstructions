"""Translate an existing selection into canonical requirements, without dispatch."""
from hashlib import sha256
from pathlib import Path
from typing import Literal
from pydantic import field_validator, model_validator
from . import base_selection as selection, assembly_action_plan as catalogue
from .assembly_contracts import RecordReference, VersionedRecord
from .contract_core import ContractModel, Identifier, Sha256, Text, unique

BUBBLE_NAME='Base-to-prerequisite handoff'
OWNER_ID='wi_prereq_bridge'
def owner_stamp(): return sha256(Path(__file__).read_bytes()).hexdigest()

class BaseActionMapping(ContractModel):
    candidate: RecordReference
    positioning: tuple[RecordReference,...]
    completion: tuple[RecordReference,...]
    dependent_actions: tuple[RecordReference,...]
    evidence: tuple[RecordReference,...]

class HandoffRequest(VersionedRecord):
    selection: selection.SelectionResult
    plan: catalogue.CanonicalPlan
    mappings: tuple[BaseActionMapping,...]
    evidence: tuple[RecordReference,...]
    owner_sha256: Sha256

    @field_validator('selection',mode='wrap')
    @classmethod
    def verified_selection(cls,value,handler): return selection.verified_result(value)

    @field_validator('plan',mode='wrap')
    @classmethod
    def verified_plan(cls,value,handler): return catalogue.verified_plan(value)

    @model_validator(mode='after')
    def bindings(self):
        if self.owner_sha256!=owner_stamp(): raise ValueError('Stale prerequisite bridge')
        inputs=self.selection.request.support.request.inventory.request.inputs.request
        if inputs.scene.as_reference()!=self.plan.scene or inputs.joining.validation.as_reference()!=self.plan.joining_validation: raise ValueError('Base/catalogue sources differ')
        if self.plan.selection is not None and self.plan.selection!=self.selection.as_reference(): raise ValueError('Catalogue targets another selected-base result')
        candidates={c.as_reference():c for c in self.selection.request.support.request.inventory.candidates}
        if self.selection.selected_candidate:
            orientation=candidates[self.selection.selected_candidate].orientation
            if (orientation.parent_frame_id,orientation.matrix)!=(self.plan.orientation.parent_frame_id,self.plan.orientation.matrix): raise ValueError('Catalogue orientation/frame differs from selected base')
        unique((m.candidate.record_id for m in self.mappings),'base mappings')
        refs={r.record_id:r for r in self.evidence}
        unique((r.record_id for r in self.evidence),'handoff evidence')
        for m in self.mappings:
            if m.candidate not in candidates: raise ValueError('Unknown/stale base candidate mapping')
            for values in (m.positioning,m.completion,m.dependent_actions): unique((r.record_id for r in values),'base action mappings')
            if not m.evidence or any(refs.get(r.record_id)!=r for r in m.evidence): raise ValueError('Missing/stale base mapping evidence')
        return self

class BaseRequirement(VersionedRecord):
    candidate: RecordReference
    before: RecordReference | None
    after: RecordReference | None
    status: Literal['active','conditional','unresolved']
    phase: Literal['planning']='planning'
    reason: Text
    evidence: tuple[RecordReference,...]
    affected_actions: tuple[RecordReference,...] = ()

def _derive(request):
    output=[]
    actions={a.as_reference():a for a in request.plan.catalogue.actions}
    candidates=request.selection.request.support.request.inventory.candidates
    mount_actions=tuple(a.as_reference() for a in actions.values() if a.kind=='group_mount' or a.original_action_kind=='group_mount')
    for candidate in candidates:
        mapping=next((m for m in request.mappings if m.candidate==candidate.as_reference()),None)
        selected=candidate.as_reference()==request.selection.selected_candidate
        status='active' if selected and request.selection.status=='selected_under_stated_conditions' else 'unresolved' if selected else 'conditional'
        evidence=(request.selection.as_reference(),request.selection.request.support.as_reference(),candidate.as_reference(),request.plan.catalogue.as_reference())
        def emit(before,after,reason,override=None):
            output.append(BaseRequirement(record_id=request.record_id+':requirement:'+str(len(output)),revision=request.revision,
                candidate=candidate.as_reference(),before=before,after=after,status=override or status,reason=reason,evidence=evidence,
                affected_actions=mapping.dependent_actions if mapping and mapping.dependent_actions else mount_actions))
        if not mapping:
            emit(None,None,'Canonical base positioning/completion/consumer action mappings missing','unresolved' if selected else 'conditional'); continue
        evidence=(*evidence,*mapping.evidence)
        stale=[r for r in (*mapping.positioning,*mapping.completion,*mapping.dependent_actions) if r not in actions]
        if stale:
            for ref in stale: emit(None,ref,'Unknown/stale canonical action mapping','unresolved')
            continue
        covered={o.occurrence_id for ref in mapping.positioning for o in actions[ref].occurrences}
        valid_position=all(actions[r].kind in {'position','insert','group_mount'} for r in mapping.positioning)
        if not set(candidate.occurrence_ids)<=covered or not valid_position:
            emit(None,None,'Positioning mappings do not cover the selected base with supported placement actions','unresolved'); continue
        internal=[j for j in request.plan.catalogue.model.joints if set(j.occurrence_ids)<=set(candidate.occurrence_ids)]
        completed_joints={j for ref in mapping.completion for j in actions[ref].joint_ids if actions[ref].kind in {'join','tighten'}}
        if not {j.joint_id for j in internal}<=completed_joints:
            emit(None,None,'Starting subassembly canonical joining completion mapping missing','unresolved')
        if not mapping.dependent_actions:
            emit(None,None,'No supplied applicable receiver/use actions; no global base gate inferred','unresolved'); continue
        for after in mapping.dependent_actions:
            for before in (*mapping.positioning,*mapping.completion):
                if before==after:
                    emit(before,after,'Base mapping creates a self dependency','unresolved')
                else: emit(before,after,'Supplied base positioning/starting assembly requirement')
    if request.selection.selected_candidate is None:
        # No invented action is created for an empty base inventory.
        output.append(BaseRequirement(record_id=request.record_id+':missing',revision=request.revision,candidate=request.selection.as_reference(),
            before=None,after=None,status='unresolved',reason='No selected base; explicit receiver mapping/selection required',evidence=(request.selection.as_reference(),),
            affected_actions=tuple(dict.fromkeys((*mount_actions,*(a for m in request.mappings for a in m.dependent_actions))))))
    return tuple(output)

class HandoffResult(VersionedRecord):
    request: HandoffRequest
    requirements: tuple[BaseRequirement,...]
    @model_validator(mode='after')
    def exact(self):
        if self.requirements!=_derive(self.request): raise ValueError('Altered base prerequisites')
        if (self.record_id,self.revision)!=(self.request.record_id+':requirements',self.request.revision): raise ValueError('Handoff identity mismatch')
        return self

def handoff_prerequisites(request):
    request=HandoffRequest.model_validate(request)
    return HandoffResult(record_id=request.record_id+':requirements',revision=request.revision,request=request,requirements=_derive(request))
