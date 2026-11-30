"""Source-tree-first independent-unit proposals and scoped validation handoffs.

This owner never searches sequences, changes joining ownership, tracks physical
completion or performs CAD recognition. Model-tree membership remains immutable.
"""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from pydantic_core import to_jsonable_python
from collections import OrderedDict
from threading import RLock
from typing import Annotated, Literal
from pydantic import Field, model_validator

from . import assembly_scene_adapter as scenes, assembly_interfaces as connections, reviewed_joining_bridge as joining
from . import base_selection as bases, structural_base_planner as structural
from .assembly_contracts import RecordReference, RigidPose, ValidationBundle, VersionedRecord
from .contract_core import ContractModel, Identifier, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Independent subassembly planning"
OWNER_ID = "wi_independent"
Evidence = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
Role = Literal["in_unit", "loose", "deferred_hardware", "receiver_first"]
Phase = Literal["internal_build", "intermediate_support", "tool_access", "complete_unit_handling", "transfer", "mount"]
OWNERS = {"internal_build":"wi_sequence", "intermediate_support":"wi_state_support", "tool_access":"wi_state_motion",
          "complete_unit_handling":"wi_state_support", "transfer":"wi_motion", "mount":"wi_state_mount"}


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class UnitRecord(VersionedRecord):
    schema_version: Literal["independent-subassembly/1"] = "independent-subassembly/1"


class UnitPolicy(UnitRecord):
    max_units: PositiveInteger
    max_members: PositiveInteger
    max_alternatives: PositiveInteger
    evidence: Evidence


class MemberRole(ContractModel):
    occurrence_id: Identifier
    role: Role


class Alternative(UnitRecord):
    original_root: Identifier | None
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    rationale: Text
    evidence: Evidence


class UnitIntent(UnitRecord):
    scope_id: Identifier
    roles: tuple[MemberRole, ...]
    build_pose: RigidPose | None = None
    transfer_pose: RigidPose | None = None
    mount_pose: RigidPose | None = None
    receiving_state: RecordReference | None = None
    evidence: Evidence

    @model_validator(mode="after")
    def distinct(self):
        unique((r.occurrence_id for r in self.roles), "proposed occurrence roles")
        frames = {p.child_frame_id for p in (self.build_pose,self.transfer_pose,self.mount_pose) if p is not None}
        if len(frames) > 1: raise ValueError("Build/transfer/mount poses require the same explicit unit frame")
        return self


class CompletionCriterion(UnitRecord):
    scope_id: Identifier
    kind: Literal["joining", "inspection", "cure", "handling", "support"]
    owner_id: Identifier
    requirement: RecordReference
    evidence: Evidence
    readiness: Literal["required_not_physically_completed"] = "required_not_physically_completed"

    @model_validator(mode="after")
    def owning_program(self):
        expected = {"joining":"wi_reviewed_joining", "inspection":"wi_reviewed_joining", "cure":"wi_reviewed_joining",
                    "handling":"handling_context", "support":"wi_base"}
        if self.owner_id != expected[self.kind]: raise ValueError("Completion criterion is not from its responsible owner")
        return self


class UnitTarget(UnitRecord):
    scope_id: Identifier
    scene: RecordReference
    joining: RecordReference
    source_members: tuple[Identifier, ...]
    proposed_roles: tuple[MemberRole, ...]
    build_pose: RigidPose | None
    transfer_pose: RigidPose | None
    mount_pose: RigidPose | None
    receiving_state: RecordReference | None
    completion_requirements: tuple[RecordReference, ...] = ()


class UnitFeedback(UnitRecord):
    target: RecordReference
    phase: Phase
    validation: ValidationBundle


class PriorityEvidence(UnitRecord):
    scope_id: Identifier
    target: RecordReference
    receiving_operation: RecordReference
    receiving_state: RecordReference
    # Each explicitly tested alternative has its own full native access report.
    alternatives: Annotated[tuple[ValidationBundle, ...], Field(min_length=1)]
    evidence: Evidence


class SubassemblyRequest(UnitRecord):
    scene: scenes.SceneResult
    connections: connections.ConnectionResult
    joining: joining.JoiningHandoff
    policy: UnitPolicy
    selected_base: bases.SelectionResult | None = None
    alternatives: tuple[Alternative, ...] = ()
    intents: tuple[UnitIntent, ...] = ()
    completion: tuple[CompletionCriterion, ...] = ()
    feedback: tuple[UnitFeedback, ...] = ()
    priority_evidence: tuple[PriorityEvidence, ...] = ()
    selected_scope_ids: tuple[Identifier, ...] = ()
    evidence: tuple[RecordReference, ...]
    owner_sha256: Sha256
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def bindings(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError("Stale subassembly owner")
        if self.scene.request.engine != scenes.engine_stamp(): raise ValueError("Stale subassembly scene owner")
        if self.connections.request.owner_sha256 != connections.owner_stamp() or self.joining.request.engine != joining.engine_stamp():
            raise ValueError("Stale connection/joining owner")
        if self.connections.request.scene.as_reference() != self.scene.as_reference(): raise ValueError("Connection scene mismatch")
        if self.joining.request.consumer != BUBBLE_NAME or self.joining.validation.request.connections.as_reference() != self.connections.as_reference():
            raise ValueError("Joining handoff has another consumer/source")
        if self.selected_base and self.selected_base.request.support.request.inventory.request.inputs.request.scene.as_reference() != self.scene.as_reference():
            raise ValueError("Selected receiving base belongs to another scene")
        known = {o.original.occurrence_id for o in self.scene.occurrences}
        unique((a.record_id for a in self.alternatives), "alternative scopes")
        unique((i.scope_id for i in self.intents), "scope intents")
        unique(self.selected_scope_ids, "selected independent scopes")
        unique((f.target.record_id+":"+f.phase for f in self.feedback), "unit phase feedback")
        refs = {r.record_id:r for r in self.joining.request.context.dependencies}
        for r in self.evidence:
            if r.record_id in refs and refs[r.record_id] != r: raise ValueError("Evidence overrides source revision")
            refs[r.record_id] = r
        unique((r.record_id for r in self.evidence), "subassembly evidence")
        required = list(self.policy.evidence)
        for alt in self.alternatives:
            unique(alt.occurrence_ids, "alternative members")
            if not set(alt.occurrence_ids) <= known or (alt.original_root is not None and alt.original_root not in known):
                raise ValueError("Alternative references unknown source occurrence")
            required.extend(alt.evidence)
        frame = self.scene.request.catalog.request.structure.request.world_frame_id
        for intent in self.intents:
            if not {r.occurrence_id for r in intent.roles} <= known: raise ValueError("Unknown role occurrence")
            if any(p.parent_frame_id != frame for p in (intent.build_pose,intent.transfer_pose,intent.mount_pose) if p):
                raise ValueError("Unit poses require the current explicit world frame")
            required.extend(intent.evidence)
        for criterion in self.completion: required.extend((*criterion.evidence,criterion.requirement))
        for priority in self.priority_evidence: required.extend(priority.evidence)
        if any(refs.get(r.record_id) != r for r in required): raise ValueError("Missing/stale subassembly declaration evidence")
        local = (self.policy,*self.alternatives,*self.intents,*self.completion,*self.priority_evidence,*self.feedback)
        seen = {}
        for record in local:
            reference = record.as_reference()
            if record.record_id in seen and seen[record.record_id] != reference: raise ValueError("Conflicting local unit record identity")
            if record.record_id in refs and refs[record.record_id] != reference: raise ValueError("Unit record contradicts its current evidence reference")
            seen[record.record_id] = reference
        size = len(known)+len(required)+sum(len(a.occurrence_ids) for a in self.alternatives)+sum(len(i.roles) for i in self.intents)
        if size > self.max_records: raise ValueError("Subassembly record budget exceeded; no silent truncation")
        return self


class UnitCandidate(UnitRecord):
    scope_id: Identifier
    source_root: Identifier | None
    source_members: tuple[Identifier, ...]
    members: tuple[Identifier, ...]
    added: tuple[Identifier, ...]
    removed: tuple[Identifier, ...]
    alternative: bool
    rationale: Text
    evidence: tuple[RecordReference, ...]
    nested_scope_ids: tuple[Identifier, ...]
    target: UnitTarget
    internal_joint_ids: tuple[Identifier, ...]
    boundary_joint_ids: tuple[Identifier, ...]
    receiver_candidates: tuple[Identifier, ...]
    ownership_conflicts: tuple[Text, ...]
    criteria: tuple[CompletionCriterion, ...]
    build_status: Literal["candidate", "passed_under_stated_conditions", "blocked", "unresolved"]
    transfer_status: Literal["not_assessed", "passed_under_stated_conditions", "blocked", "unresolved"]
    mount_status: Literal["not_assessed", "passed_under_stated_conditions", "blocked", "unresolved"]
    required_checks: tuple[Phase, ...]
    receiving_priorities: tuple[RecordReference, ...]
    issues: tuple[Text, ...]
    authority: Literal["planning_proposal_and_readiness_requirements_not_physical_completion"] = "planning_proposal_and_readiness_requirements_not_physical_completion"


def _scopes(request):
    source = request.scene.request.catalog.request.structure
    rows = {r.original.occurrence_id:r.original for r in request.scene.occurrences}
    scopes, omitted = [], []
    original = {}
    for oid, row in sorted(rows.items()):
        if not row.child_occurrence_ids: continue
        reached, pending = set(), [oid]
        while pending and len(reached) <= request.policy.max_members:
            item = pending.pop()
            if item not in reached: reached.add(item); pending.extend(rows[item].child_occurrence_ids)
        if pending or len(reached) > request.policy.max_members:
            omitted.append(oid+": full source subtree exceeds member budget")
            continue
        members = tuple(sorted(reached)); original[oid] = members
        scopes.append((oid,oid,members,members,False,"Preserved complete source subtree",(source.as_reference(),)))
    alternatives = list(request.alternatives)
    # Failed source units may be reconsidered without rewriting the source tree.
    # Keep proposals bounded and derive partial memberships only from actual
    # connection evidence inside that source group. Feedback itself is checked
    # against the complete target later, so stale failures cannot survive replay.
    for root, members in original.items():
        blocked = any(f.target.record_id == root+":target" and
            any(bases.native_failure(r) for r in f.validation.receipts)
            for f in request.feedback)
        if not blocked: continue
        seen = set()
        for answer in request.connections.answers:
            linked = structural._connection_members(answer)
            if not linked or not linked <= set(members): continue
            proposals = (tuple(sorted(linked)), *(tuple([o]) for o in sorted(linked)))
            for proposed in proposals:
                if set(proposed) == set(members) or proposed in seen: continue
                seen.add(proposed)
                aid = "partial-unit:"+sha256(canonical_json_bytes((root,proposed))).hexdigest()[:24]
                alternatives.append(Alternative(record_id=aid,revision=request.revision,original_root=root,occurrence_ids=proposed,
                    rationale="Bounded connection-guided partial build after blocked source unit; excluded members remain loose pending joining review",
                    evidence=(source.as_reference(),request.connections.as_reference())))
    # Flat trees have no modeled unit: connection-evidenced pairs are explicitly
    # alternative hypotheses. Never treat an answered empty query as a link.
    if not scopes:
        seen = set()
        for answer in request.connections.answers:
            members = tuple(sorted(structural._connection_members(answer)))
            if len(members) < 2 or members in seen: continue
            seen.add(members)
            aid = "connection-unit:"+sha256(canonical_json_bytes(members)).hexdigest()[:24]
            alternatives.append(Alternative(record_id=aid,revision=request.revision,original_root=None,occurrence_ids=members,
                rationale="Flat-tree connection-guided alternative; rigidity/buildability unproven",evidence=(request.connections.as_reference(),)))
    for index, alt in enumerate(alternatives):
        if index >= request.policy.max_alternatives:
            omitted.append(alt.record_id+": alternative budget exhausted"); continue
        if alt.original_root is not None and alt.original_root not in original:
            omitted.append(alt.record_id+": full source group unavailable; membership difference not guessed"); continue
        source_members = original.get(alt.original_root,())
        scopes.append((alt.record_id,alt.original_root,source_members,tuple(sorted(alt.occurrence_ids)),True,alt.rationale,(alt.as_reference(),*alt.evidence)))
    unique((s[0] for s in scopes),"source/generated/declared unit scope identities")
    retained = []
    for scope in scopes:
        if len(retained) >= request.policy.max_units: omitted.append(scope[0]+": unit budget exhausted")
        elif len(scope[3]) > request.policy.max_members: omitted.append(scope[0]+": member budget exceeded")
        elif any(rows[o].effective_configuration_state != "active" for o in scope[3]): omitted.append(scope[0]+": inactive/unresolved configuration")
        else: retained.append(scope)
    return tuple(retained),tuple(omitted)


def _phase_status(request, target, phase):
    feedback = next((f for f in request.feedback if f.target == target.as_reference() and f.phase == phase),None)
    if feedback is None: return "not_assessed"
    bundle = feedback.validation
    if bundle.request.action != target.as_reference(): raise ValueError("Unit feedback targets another boundary/pose revision")
    connections._same_context_inputs(request.joining.request.context,bundle.context)
    _feedback_context(request,bundle,target)
    expected = {r.occurrence_id for r in target.proposed_roles if r.role == "in_unit"}
    for check in bundle.request.checks:
        members = {t.target_id for t in check.scope.targets if t.kind == "occurrence"}
        if (check.owner_id != OWNERS[phase] or check.required_basis != "native_check"
                or phase not in check.scope.phases or not expected <= members):
            raise ValueError("Unit feedback lacks responsible owner, phase or complete member coverage")
    if phase == "mount" and bundle.request.before_state != target.receiving_state:
        raise ValueError("Mount feedback belongs to another receiving state")
    if any(bases.native_failure(r) for r in bundle.receipts): return "blocked"
    return "passed_under_stated_conditions" if bundle.status == "complete" else "unresolved"


def _feedback_context(request,bundle,target):
    inherited = request.joining.request.context
    refs = {r.record_id:r for r in bundle.context.dependencies}
    settings = {s.consumer_id:s for s in bundle.context.settings}
    required = (*inherited.dependencies,request.scene.as_reference(),request.joining.as_reference(),target.as_reference())
    if any(refs.get(r.record_id) != r for r in required) or any(settings.get(s.consumer_id) != s for s in inherited.settings):
        raise ValueError("Unit feedback omits/stales source, target or inherited context")


def _derive(request):
    scopes, omitted = _scopes(request)
    scope_ids = {s[0] for s in scopes}
    if not set(request.selected_scope_ids) <= scope_ids: raise ValueError("Selected scope is unknown or outside retained budget")
    if any(i.scope_id not in scope_ids for i in request.intents) or any(c.scope_id not in scope_ids for c in request.completion):
        raise ValueError("Intent/criterion refers to an unknown or omitted scope")
    intents = {i.scope_id:i for i in request.intents}
    specs = request.joining.validation.request.specifications
    accepted = {a.occurrence_id:a for a in request.joining.eligible_hardware}
    joint_status = {j.joint_id:j for j in request.joining.joints}
    output, allocation = [], {}
    for sid, root, source_members, proposed, alternative, rationale, evidence in scopes:
        intent = intents.get(sid)
        universe = set(source_members)|set(proposed)
        roles = intent.roles if intent else tuple(MemberRole(occurrence_id=o,role="in_unit") for o in proposed)
        # Removed members in a regrouping must retain explicit loose/deferred roles.
        if intent and {r.occurrence_id for r in roles} != universe:
            raise ValueError("Every source/proposed occurrence needs exactly one explicit boundary role")
        if not intent:
            roles += tuple(MemberRole(occurrence_id=o,role="loose") for o in sorted(universe-set(proposed)))
        members = tuple(sorted(r.occurrence_id for r in roles if r.role == "in_unit"))
        if not members: raise ValueError("Independent unit must contain at least one member")
        if not set(members) <= set(proposed): raise ValueError("Boundary intent silently adds members outside proposed scope")
        target = UnitTarget(record_id=sid+":target",revision=request.revision,scope_id=sid,scene=request.scene.as_reference(),
            joining=request.joining.as_reference(),source_members=source_members,proposed_roles=roles,
            build_pose=intent.build_pose if intent else None,transfer_pose=intent.transfer_pose if intent else None,
            mount_pose=intent.mount_pose if intent else None,receiving_state=intent.receiving_state if intent else None)
        target = target.validated_replace(completion_requirements=tuple(c.as_reference() for c in request.completion if c.scope_id == sid))
        internal, boundary, receivers, conflicts, issues, criteria = [],[],set(),[],[],[]
        for spec in specs:
            joint_members = set(spec.occurrence_ids)
            if not joint_members.intersection(members): continue
            is_internal = joint_members <= set(members)
            (internal if is_internal else boundary).append(spec.joint_id)
            if not is_internal: receivers.update(joint_members-set(members))
            current = joint_status[spec.joint_id]
            if current.validation_status != "complete" or current.review_status in {"revision_requested","conflicting_reviews"}:
                conflicts.append("Joining engineering must resolve declaration/review: "+spec.joint_id)
            for hardware in spec.hardware:
                role = next((r.role for r in roles if r.occurrence_id == hardware.occurrence_id),None)
                if role is None: continue
                assignment = accepted.get(hardware.occurrence_id)
                if assignment is None or assignment.joint_id != spec.joint_id:
                    conflicts.append("Joining engineering must resolve hardware ownership: "+hardware.occurrence_id)
                if (is_internal and role != "in_unit") or (not is_internal and role == "in_unit"):
                    conflicts.append("Build/mount hardware boundary conflicts with joining scope: "+hardware.occurrence_id)
            if is_internal:
                criteria.append(CompletionCriterion(record_id=sid+":"+spec.joint_id+":completion",revision=request.revision,
                    scope_id=sid,kind="joining",owner_id="wi_reviewed_joining",requirement=spec.as_reference(),evidence=(request.joining.as_reference(),)))
        criteria.extend(c for c in request.completion if c.scope_id == sid)
        if not internal and len(members)>1: issues.append("No complete internal joining scope; independent rigid unit remains unproven")
        if target.build_pose is None: issues.append("Separate-build pose missing")
        if target.transfer_pose is None: issues.append("Transfer/reorientation pose missing")
        if target.mount_pose is None: issues.append("Final mounting pose missing")
        if target.receiving_state is None: issues.append("Actual receiving state missing; independent build remains separately assessable")
        states = {p:_phase_status(request,target,p) for p in OWNERS}
        build_phases = ("internal_build","intermediate_support","tool_access","complete_unit_handling")
        build = "blocked" if any(states[p] == "blocked" for p in build_phases) else (
            "passed_under_stated_conditions" if all(states[p] == "passed_under_stated_conditions" for p in build_phases)
            and target.build_pose and not conflicts and (internal or len(members)==1) else
            "candidate" if all(states[p] == "not_assessed" for p in build_phases) and not conflicts else "unresolved")
        transfer, mount = states["transfer"],states["mount"]
        if transfer == "passed_under_stated_conditions" and not all((target.build_pose,target.transfer_pose,target.mount_pose)):
            transfer = "unresolved"
        if mount == "passed_under_stated_conditions" and (not target.mount_pose or not target.receiving_state or conflicts): mount = "unresolved"
        priorities = []
        for priority in request.priority_evidence:
            if priority.scope_id != sid: continue
            if priority.target != target.as_reference(): raise ValueError("Receiving priority targets stale unit boundary/poses")
            qualifies = priority.receiving_state == target.receiving_state
            for bundle in priority.alternatives:
                connections._same_context_inputs(request.joining.request.context,bundle.context)
                _feedback_context(request,bundle,target)
                if target.as_reference() not in bundle.request.environment:
                    raise ValueError("Receiving access request omits exact mounted-unit target")
                qualifies &= bundle.request.action == priority.receiving_operation and bundle.request.before_state == target.receiving_state
                qualifies &= bool(bundle.receipts) and len(bundle.receipts) == len(bundle.request.checks)
                qualifies &= all(c.owner_id == "wi_state_motion" and c.required_basis == "native_check"
                    and "receiving_access_after_mount" in c.scope.phases
                    and set(members) <= {t.target_id for t in c.scope.targets if t.kind == "occurrence"} for c in bundle.request.checks)
                qualifies &= all(bases.native_failure(r) for r in bundle.receipts)
            if qualifies: priorities.append(priority.receiving_operation)
            else: issues.append("Receiving priority lacks complete obstruction evidence across supplied alternatives")
        nested = tuple(s[0] for s in scopes if s[0] != sid and set(s[3]) < set(proposed) and not s[4])
        if sid in request.selected_scope_ids:
            for member in members:
                if member in allocation: raise ValueError("Selected independent builds double-allocate occurrence; choose explicit parent or leaf scope")
                allocation[member] = sid
        output.append(UnitCandidate(record_id=sid+":unit",revision=request.revision,scope_id=sid,source_root=root,
            source_members=source_members,members=members,added=tuple(sorted(set(members)-set(source_members))),
            removed=tuple(sorted(set(source_members)-set(members))),alternative=alternative,rationale=rationale,evidence=evidence,
            nested_scope_ids=nested,target=target,internal_joint_ids=tuple(internal),boundary_joint_ids=tuple(boundary),
            receiver_candidates=tuple(sorted(receivers)),ownership_conflicts=tuple(dict.fromkeys(conflicts)),criteria=tuple(criteria),
            build_status=build,transfer_status=transfer,mount_status=mount,required_checks=tuple(p for p in OWNERS
                if states[p] != "passed_under_stated_conditions" or (p == "transfer" and transfer != "passed_under_stated_conditions")
                or (p == "mount" and mount != "passed_under_stated_conditions")
                or (p in build_phases and build != "passed_under_stated_conditions")),
            receiving_priorities=tuple(dict.fromkeys(priorities)),issues=tuple(issues)))
    targets = {u.target.as_reference() for u in output}
    if any(f.target not in targets for f in request.feedback): raise ValueError("Feedback belongs to stale/omitted unit boundary or poses")
    if any(p.scope_id not in scope_ids for p in request.priority_evidence): raise ValueError("Priority references unknown unit")
    return tuple(output),omitted


_VERIFIED_RESULTS = OrderedDict()
_RESULT_LOCK = RLock()

def _result_key(value):
    data = value.model_dump(mode="json") if hasattr(value,"model_dump") else value
    return sha256(canonical_json_bytes(to_jsonable_python(data))).hexdigest()

def _remember_result(result):
    with _RESULT_LOCK:
        key = _result_key(result)
        _VERIFIED_RESULTS[key] = result
        _VERIFIED_RESULTS.move_to_end(key)
        while len(_VERIFIED_RESULTS) > 128: _VERIFIED_RESULTS.popitem(last=False)

def verified_result(value):
    """Reuse exact owner-verified content; cold/evicted loads need owner reload."""
    with _RESULT_LOCK:
        result = _VERIFIED_RESULTS.get(_result_key(value))
    if result is None: raise ValueError("Unverified/altered owner result; explicitly reload with its owner first")
    if result.request.owner_sha256 != owner_stamp(): raise ValueError("Stale owner result implementation")
    if result.request.scene.request.engine != scenes.engine_stamp() or result.request.connections.request.owner_sha256 != connections.owner_stamp() or result.request.joining.request.engine != joining.engine_stamp(): raise ValueError("Stale upstream scene/connection/joining owner")
    if result.request.selected_base is not None: bases.verified_result(result.request.selected_base)
    return result


class SubassemblyResult(UnitRecord):
    request: SubassemblyRequest
    candidates: tuple[UnitCandidate, ...]
    omissions: tuple[Text, ...]
    coverage: Literal["bounded_source_and_explicit_alternatives_not_complete_search"] = "bounded_source_and_explicit_alternatives_not_complete_search"

    @model_validator(mode="after")
    def exact(self):
        if (self.candidates,self.omissions) != _derive(self.request): raise ValueError("Altered subassembly membership, ownership, readiness or evidence")
        if (self.record_id,self.revision) != (self.request.record_id+":units",self.request.revision): raise ValueError("Unit result identity mismatch")
        _remember_result(self)
        return self


def plan_subassemblies(request: SubassemblyRequest) -> SubassemblyResult:
    request = SubassemblyRequest.model_validate(request)
    units,omissions = _derive(request)
    return SubassemblyResult(record_id=request.record_id+":units",revision=request.revision,request=request,candidates=units,omissions=omissions)


def reload_subassemblies(serialized: str | bytes, current_request: SubassemblyRequest) -> SubassemblyResult:
    result = SubassemblyResult.model_validate_json(serialized)
    current_request = SubassemblyRequest.model_validate(current_request)
    if result.request.as_reference() != current_request.as_reference(): raise ValueError("Stale subassembly inputs/feedback")
    return result
