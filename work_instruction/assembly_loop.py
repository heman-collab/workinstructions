"""Compile supplied unit plans into semantic fragments, never canonical IDs."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Literal
from pydantic import field_validator, model_validator
from . import subassembly_planner as units
from .assembly_contracts import ActionCondition, ActionKind, OccurrencePose, RecordReference, VersionedRecord
from .contract_core import ContractModel, Identifier, Sha256, Text, unique

BUBBLE_NAME = "Subassembly action compiler"
OWNER_ID = "wi_loop"

def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()

class Fragment(VersionedRecord):
    """Semantic keys are catalogue inputs, not executable action identities."""
    semantic_key: Identifier
    unit_id: Identifier | None = None
    kind: ActionKind
    occurrence_ids: tuple[Identifier, ...]
    introduced_ids: tuple[Identifier, ...] = ()
    joint_ids: tuple[Identifier, ...] = ()
    poses: tuple[OccurrencePose, ...] = ()
    preconditions: tuple[ActionCondition, ...] = ()
    completion_conditions: tuple[ActionCondition, ...] = ()
    evidence: tuple[RecordReference, ...]
    issues: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def bindings(self):
        for seq in (self.occurrence_ids,self.introduced_ids,self.joint_ids): unique(seq,"fragment entities")
        if not set(self.introduced_ids) <= set(self.occurrence_ids): raise ValueError("Introduction outside fragment")
        if self.introduced_ids and self.kind not in {'position','insert','replace'}: raise ValueError('Only positioning/insertion/replacement may introduce physical inventory')
        unique((p.occurrence_id for p in self.poses),"fragment poses")
        if not {p.occurrence_id for p in self.poses} <= set(self.occurrence_ids): raise ValueError("Pose outside fragment")
        if not self.evidence: raise ValueError("Fragments require source evidence")
        return self

class RequirementMapping(ContractModel):
    unit_id: Identifier
    semantic_key: Identifier
    requirement: RecordReference
    phase: Literal["planning", "execution", "both", "unresolved"] = "unresolved"
    role: Literal["completion", "receiving_priority", "nested_unit", "readiness"]

class CompilerRequest(VersionedRecord):
    units: units.SubassemblyResult
    selected_scope_ids: tuple[Identifier, ...]
    owner_sha256: Sha256

    @field_validator("units", mode="wrap")
    @classmethod
    def verified_units(cls,value,handler):
        return units.verified_result(value)

    @model_validator(mode="after")
    def current(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError("Stale compiler owner")
        unique(self.selected_scope_ids,"compiled scopes")
        if not set(self.selected_scope_ids) <= {u.scope_id for u in self.units.candidates}: raise ValueError("Unknown compiled unit")
        return self

def _derive(request):
    selected = sorted((u for u in request.units.candidates if u.scope_id in request.selected_scope_ids),key=lambda u:u.scope_id)
    fragments,mappings,issues = [],[],list(request.units.omissions)
    # Nested scopes are retained as references. Each physical occurrence is
    # introduced by its smallest selected containing unit, exactly once.
    for a in selected:
        for b in selected:
            if a.scope_id >= b.scope_id: continue
            sa,sb=set(a.members),set(b.members)
            if sa & sb and (sa == sb or not (sa < sb or sb < sa)):
                raise ValueError("Conflicting overlapping build branches")
            if sa < sb and a.scope_id not in b.nested_scope_ids or sb < sa and b.scope_id not in a.nested_scope_ids:
                raise ValueError("Overlapping units lack supplied nested hierarchy")
    ownership = {o:min((u for u in selected if o in u.members),key=lambda u:len(u.members)).scope_id for u in selected for o in u.members}
    specs = {s.joint_id:s for s in request.units.request.joining.validation.request.specifications}
    emitted_joints=set()
    for unit in selected:
        sid=unit.scope_id
        base_evidence=(request.units.as_reference(),unit.as_reference(),unit.target.as_reference())
        local=list(unit.issues)+list(unit.ownership_conflicts)
        def add(key,kind,occurrences,joints=(),introductions=(),conditions=(),extra=()):
            fragments.append(Fragment(record_id="fragment:"+key,revision=request.revision,semantic_key=key,
                unit_id=sid,kind=kind,occurrence_ids=tuple(occurrences),introduced_ids=tuple(introductions),joint_ids=tuple(joints),
                completion_conditions=tuple(conditions),evidence=(*base_evidence,*extra),issues=unit.ownership_conflicts))
        for oid in unit.members:
            if ownership[oid] != sid: continue
            hardware=next((h for h in request.units.request.joining.eligible_hardware if h.occurrence_id==oid),None)
            add(sid+":position:"+oid,"insert" if hardware else "position",(oid,),introductions=(oid,))
        for jid in unit.internal_joint_ids:
            if jid in emitted_joints: continue
            spec=specs[jid]
            # If a nested selected build owns the complete joint, let that unit
            # emit it; never duplicate hardware consumption in its parent.
            owner=min((u for u in selected if jid in u.internal_joint_ids),key=lambda u:(len(u.members),u.scope_id))
            if owner.scope_id != sid: continue
            emitted_joints.add(jid)
            add(sid+":join:"+jid,"join",spec.occurrence_ids,(jid,),extra=(spec.as_reference(),))
        for criterion in unit.criteria:
            key=sid+":criterion:"+criterion.record_id
            condition=ActionCondition(condition_id=criterion.record_id,description="Owner supplied "+criterion.kind+" requirement",
                required_for="unresolved",evidence=(criterion.requirement,*criterion.evidence),status="unresolved",
                unresolved_reason="Domain owner must classify planning/execution phase and supply completion semantics")
            add(key,"inspect" if criterion.kind=="inspection" else "cure" if criterion.kind=="cure" else "readiness_check",unit.members,
                conditions=(condition,),extra=(criterion.as_reference(),))
            mappings.append(RequirementMapping(unit_id=sid,semantic_key=key,requirement=criterion.requirement,role="completion"))
        for phase,kind in (("finish","group_finish"),("transfer","transfer"),("mount","group_mount")):
            add(sid+":"+phase,kind,unit.members,unit.boundary_joint_ids if phase=="mount" else ())
        for child in unit.nested_scope_ids:
            if child in request.selected_scope_ids:
                nested=next(u for u in selected if u.scope_id==child)
                mappings.append(RequirementMapping(unit_id=sid,semantic_key=sid+":finish",requirement=nested.target.as_reference(),role="nested_unit"))
        for priority in unit.receiving_priorities:
            mappings.append(RequirementMapping(unit_id=sid,semantic_key=sid+":mount",requirement=priority,role="receiving_priority",phase="planning"))
        # Roles and unit-level poses remain in the exact source target. A unit
        # pose cannot be copied into every member's distinct physical frame.
        issues.extend(sid+": "+x for x in local)
        issues.append(sid+": transfer, finish and mounting require explicit per-member effects/readiness definitions; compilation proves no completion")
    unique((f.semantic_key for f in fragments),"fragment semantic keys")
    unique((o for f in fragments for o in f.introduced_ids),"compiled inventory allocation")
    return tuple(fragments),tuple(mappings),tuple(dict.fromkeys(issues))

class CompilerResult(VersionedRecord):
    request: CompilerRequest
    fragments: tuple[Fragment, ...]
    mappings: tuple[RequirementMapping, ...]
    issues: tuple[Text, ...]
    authority: Literal["candidate_fragments_no_physical_completion"] = "candidate_fragments_no_physical_completion"

    @model_validator(mode="after")
    def exact(self):
        if (self.fragments,self.mappings,self.issues) != _derive(self.request): raise ValueError("Altered compiler fragments or mappings")
        if (self.record_id,self.revision)!=(self.request.record_id+":compiled",self.request.revision): raise ValueError("Compiler identity mismatch")
        return self

def compile_subassemblies(request):
    request=CompilerRequest.model_validate(request)
    fragments,mappings,issues=_derive(request)
    return CompilerResult(record_id=request.record_id+":compiled",revision=request.revision,request=request,fragments=fragments,mappings=mappings,issues=issues)

def reload_compilation(serialized,current_request):
    result=CompilerResult.model_validate_json(serialized)
    if result.request != CompilerRequest.model_validate(current_request): raise ValueError("Stale compiler input")
    return result
