"""Bounded source-tree-first base hypotheses; no rigidity or stability claims."""
from __future__ import annotations

from hashlib import sha256
from itertools import permutations, product
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from . import joining_support_bridge as inputs
from .assembly_contracts import RecordReference, RigidPose, VersionedRecord
from .contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Structural base candidates"
OWNER_ID = "wi_structural"
IDENTITY = (1.,0.,0.,0., 0.,1.,0.,0., 0.,0.,1.,0., 0.,0.,0.,1.)


class CandidateRecord(VersionedRecord):
    schema_version: Literal["structural-base-candidates/1"] = "structural-base-candidates/1"


class CandidatePolicy(CandidateRecord):
    max_scopes: PositiveInteger
    max_members_per_scope: PositiveInteger
    max_candidates: PositiveInteger
    max_axis_orientations: Annotated[int, Field(strict=True, ge=0, le=24)]
    include_connection_alternatives: StrictBool
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class AlternativeGroup(CandidateRecord):
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    rationale: Text
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def distinct(self):
        unique(self.occurrence_ids, "alternative group physical members")
        return self


class UserOrientation(CandidateRecord):
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    pose: RigidPose
    rationale: Text
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def distinct(self):
        unique(self.occurrence_ids, "orientation physical members")
        return self


class CandidateEngine(ContractModel):
    owner_sha256: Sha256
    inputs: inputs.BaseInputEngine


def engine_stamp():
    return CandidateEngine(owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), inputs=inputs.engine_stamp())


class CandidateRequest(CandidateRecord):
    inputs: inputs.BaseInputResult
    policy: CandidatePolicy
    alternatives: tuple[AlternativeGroup, ...] = ()
    orientations: tuple[UserOrientation, ...] = ()
    evidence: tuple[RecordReference, ...]
    engine: CandidateEngine
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def current(self):
        if self.engine.inputs != self.inputs.request.engine:
            raise ValueError("Candidate input owner implementation differs")
        refs = {r.record_id:r for r in (*self.inputs.request.context.dependencies, *self.evidence)}
        # Overrides of an inherited reference are forbidden.
        for ref in self.inputs.request.context.dependencies:
            if refs[ref.record_id] != ref:
                raise ValueError("Candidate evidence overrides an inherited source revision")
        unique((r.record_id for r in self.evidence), "candidate source references")
        unique((r.record_id for r in self.alternatives), "alternative group IDs")
        unique((r.record_id for r in self.orientations), "user orientation IDs")
        known = {r.original.original.occurrence_id for r in self.inputs.occurrences}
        records = (self.policy, *self.alternatives, *self.orientations)
        unique((r.record_id for r in records), "candidate policy/declaration identities")
        if len(records)+sum(len(r.occurrence_ids) for r in (*self.alternatives, *self.orientations)) > self.max_records:
            raise ValueError("Candidate declaration record budget exceeded")
        for record in records:
            for ref in record.evidence:
                if refs.get(ref.record_id) != ref:
                    raise ValueError("Missing/stale candidate policy or declaration evidence")
            if record.record_id in refs and refs[record.record_id] != record.as_reference():
                raise ValueError("Candidate declaration differs from its context reference")
        for declared in (*self.alternatives, *self.orientations):
            if not set(declared.occurrence_ids) <= known:
                raise ValueError("Candidate contains an unknown physical occurrence")
        for orientation in self.orientations:
            if orientation.pose.parent_frame_id != self.inputs.request.analysis_frame_id:
                raise ValueError("User base orientation is in another analysis frame")
        return self


class ScopeOrigin(ContractModel):
    kind: Literal["source_part", "source_model_tree", "connection_alternative", "declared_alternative"]
    identity: Identifier
    rationale: Text
    evidence: tuple[RecordReference, ...]


class BaseCandidate(CandidateRecord):
    occurrence_ids: tuple[Identifier, ...]
    origins: tuple[ScopeOrigin, ...]
    orientation: RigidPose
    orientation_origins: tuple[RecordReference, ...]
    orientation_basis: tuple[Text, ...]
    alternative_group: StrictBool
    input_issues: tuple[Text, ...]
    authority: Literal["starting_scope_orientation_hypothesis_not_rigidity_stability_or_buildability"] = "starting_scope_orientation_hypothesis_not_rigidity_stability_or_buildability"


class Omission(ContractModel):
    identity: Identifier
    reason: Text


def _rotations(size):
    """24 right-handed axis samples ordered by envelope height/footprint.

    A box is a sampling guide, never an actual support surface or exact shape.
    No candidate is ranked for physical stability here.
    """
    rotations = []
    for order in permutations(range(3)):
        parity = -1 if sum(order[i] > order[j] for i in range(3) for j in range(i+1,3)) % 2 else 1
        for signs in product((-1.,1.), repeat=3):
            if parity*signs[0]*signs[1]*signs[2] != 1: continue
            matrix = [0.]*16
            for i in range(3): matrix[4*i+order[i]] = signs[i]
            matrix[15] = 1.
            key = (size[order[2]], -(size[order[0]]*size[order[1]]), tuple(matrix))
            rotations.append((key, tuple(matrix)))
    return tuple(matrix for _, matrix in sorted(rotations))


def _connection_members(answer):
    """A query being answered is not evidence that its endpoints connect."""
    if answer.status != "answered":
        return set()
    native = any(n.relevance == "contains_both" and n.original.suppression == "active"
                 for n in answer.native_connections)
    if not (answer.geometric_connections or native or answer.associated_fasteners or answer.joining_overlays):
        return set()
    return {answer.query.occurrence_a, answer.query.occurrence_b,
            *(f.occurrence_id for f in answer.associated_fasteners)}


def _derive(request):
    package = request.inputs
    source = package.request.scene.request.catalog.request.structure
    source_reference = source.as_reference()
    originals = {r.original.original.occurrence_id:r.original.original for r in package.occurrences}
    rows = {r.original.original.occurrence_id:r for r in package.occurrences}
    scopes, omissions = {}, []
    def add(members, origin):
        members = tuple(sorted(members))
        if not members: return
        if len(members) > request.policy.max_members_per_scope:
            omissions.append(Omission(identity=origin.identity, reason="Scope exceeds explicit member budget; no truncated group substituted"))
            return
        if any(originals[o].effective_configuration_state != "active" for o in members):
            omissions.append(Omission(identity=origin.identity, reason="Source scope has suppressed/unresolved members; no different subgroup substituted"))
            return
        scopes.setdefault(members, []).append(origin)
    for oid in sorted(originals):
        original = originals[oid]
        add((oid,), ScopeOrigin(kind="source_part", identity=oid, rationale="Preserved source model occurrence", evidence=(source_reference,)))
        if original.child_occurrence_ids:
            visited, pending = {oid}, list(original.child_occurrence_ids)
            while pending and len(visited) <= request.policy.max_members_per_scope:
                child = pending.pop()
                if child in visited: continue
                visited.add(child)
                pending.extend(originals[child].child_occurrence_ids)
            if pending or len(visited) > request.policy.max_members_per_scope:
                omissions.append(Omission(identity=oid+":tree", reason="Source subtree exceeds membership budget; complete membership was not replaced by a prefix"))
            else:
                add(visited, ScopeOrigin(kind="source_model_tree", identity=oid+":tree", rationale="Preserved source subtree membership including its source root", evidence=(source_reference,)))
    if request.policy.include_connection_alternatives:
        connected = package.request.joining.validation.request.connections
        adjacency = {oid:set() for oid in originals}
        for answer in connected.answers:
            members = _connection_members(answer)
            if not members: continue
            for oid in members: adjacency[oid].update(members-{oid})
        visited = set()
        for oid in sorted(originals):
            if oid in visited: continue
            component, pending = set(), [oid]
            while pending:
                item = pending.pop()
                if item in component: continue
                component.add(item); visited.add(item)
                pending.extend(adjacency[item]-component)
            if len(component) > 1:
                add(component, ScopeOrigin(kind="connection_alternative", identity="connection-group:"+oid,
                    rationale="Cross-tree candidate from current connection association graph; contact does not establish rigidity/buildability", evidence=(connected.as_reference(),)))
    for group in request.alternatives:
        add(group.occurrence_ids, ScopeOrigin(kind="declared_alternative", identity=group.record_id, rationale=group.rationale, evidence=(group.as_reference(), *group.evidence)))
    for orientation in request.orientations:
        members = tuple(sorted(orientation.occurrence_ids))
        if members not in scopes:
            add(members, ScopeOrigin(kind="declared_alternative", identity=orientation.record_id, rationale=orientation.rationale,
                evidence=(orientation.as_reference(), *orientation.evidence)))
    # Source model scopes precede any cross-tree alternatives under a finite budget.
    ordered = sorted(scopes, key=lambda members: (not any(o.kind in {"source_part","source_model_tree"} for o in scopes[members]), members))
    candidates, orientation_count, assessed_scopes, used_user = [], 0, 0, set()
    for members in ordered:
        identity = sha256(canonical_json_bytes(members)).hexdigest()[:24]
        if assessed_scopes >= request.policy.max_scopes:
            omissions.append(Omission(identity="scope:"+identity, reason="Scope evaluation budget exhausted; membership retained in source/declarations"))
            continue
        assessed_scopes += 1
        frames = dict(parent_frame_id=package.request.analysis_frame_id, child_frame_id="base-orientation:"+identity)
        proposed = []
        for declared in request.orientations:
            if tuple(sorted(declared.occurrence_ids)) == members:
                proposed.append((declared.pose.validated_replace(**frames), declared.as_reference(), "Supplied user orientation: "+declared.rationale))
        proposed.append((RigidPose(**frames, matrix=IDENTITY), source_reference, "Retained current source orientation"))
        envelopes = [rows[oid].physical.world_envelope if rows[oid].physical else None for oid in members]
        if request.policy.max_axis_orientations:
            if all(e is not None and e.frame_id == package.request.analysis_frame_id for e in envelopes):
                size = tuple(max(e.maximum_mm[i] for e in envelopes)-min(e.minimum_mm[i] for e in envelopes) for i in range(3))
                for matrix in _rotations(size)[:request.policy.max_axis_orientations]:
                    proposed.append((RigidPose(**frames, matrix=matrix), package.request.properties.as_reference(), "Axis sample guided by supplied conservative source envelope; no support contact inferred"))
            else:
                omissions.append(Omission(identity="scope:"+identity, reason="Geometry-informed orientation samples need current positioned envelopes; only source/user orientations retained"))
        dedup = {}
        for pose, provenance, basis in proposed:
            key = canonical_json_bytes(pose.matrix)
            if key not in dedup: dedup[key] = (pose, [], [])
            if provenance not in dedup[key][1]: dedup[key][1].append(provenance)
            if basis not in dedup[key][2]: dedup[key][2].append(basis)
        orientation_count += len(dedup)
        for key, (pose, provenance, basis) in dedup.items():
            cid = "base-candidate:"+sha256(canonical_json_bytes(dict(members=members, frame=pose.parent_frame_id, matrix=pose.matrix))).hexdigest()
            if len(candidates) >= request.policy.max_candidates:
                omissions.append(Omission(identity=cid, reason="Candidate retention budget exhausted; no physical infeasibility inferred"))
                continue
            used_user.update(r.record_id for r in provenance if r.record_id in {o.record_id for o in request.orientations})
            gaps = tuple(dict.fromkeys((*(i.message for i in package.issues),
                *(message for oid in members for message in (*rows[oid].original.issues, *(i.message for i in rows[oid].issues))))))
            candidates.append(BaseCandidate(record_id=cid, revision=request.revision, occurrence_ids=members, origins=tuple(scopes[members]),
                orientation=pose, orientation_origins=tuple(provenance), orientation_basis=tuple(basis),
                alternative_group=not any(o.kind in {"source_part","source_model_tree"} for o in scopes[members]), input_issues=gaps))
    unassessed = tuple(o.as_reference() for o in request.orientations if o.record_id not in used_user)
    return tuple(candidates), tuple(omissions), len(scopes), assessed_scopes, orientation_count, unassessed


class CandidateResult(CandidateRecord):
    request: CandidateRequest
    candidates: tuple[BaseCandidate, ...]
    omissions: tuple[Omission, ...]
    enumerated_scopes: NonnegativeInteger
    assessed_scopes: NonnegativeInteger
    enumerated_orientations: NonnegativeInteger
    unassessed_user_orientations: tuple[RecordReference, ...]
    coverage: Literal["bounded_source_and_declared_hypotheses_not_exhaustive"] = "bounded_source_and_declared_hypotheses_not_exhaustive"
    stability: Literal["not_assessed"] = "not_assessed"
    buildability: Literal["not_assessed"] = "not_assessed"

    @model_validator(mode="after")
    def exact(self):
        if (self.candidates,self.omissions,self.enumerated_scopes,self.assessed_scopes,self.enumerated_orientations,self.unassessed_user_orientations) != _derive(self.request):
            raise ValueError("Base candidates differ from source membership, orientations, provenance or budgets")
        if (self.record_id,self.revision) != (self.request.record_id+":candidates",self.request.revision):
            raise ValueError("Base candidate result identity mismatch")
        return self


def generate_base_candidates(request: CandidateRequest) -> CandidateResult:
    request = CandidateRequest.model_validate(request)
    if request.engine != engine_stamp(): raise ValueError("Stale candidate/input implementation")
    candidates, omissions, scopes, assessed, orientations, unassessed = _derive(request)
    return CandidateResult(record_id=request.record_id+":candidates",revision=request.revision,request=request,candidates=candidates,
        omissions=omissions,enumerated_scopes=scopes,assessed_scopes=assessed,enumerated_orientations=orientations,unassessed_user_orientations=unassessed)


def reload_candidates(serialized: str | bytes, current_request: CandidateRequest) -> CandidateResult:
    previous = CandidateResult.model_validate_json(serialized)
    if previous.request.as_reference() != current_request.as_reference(): raise ValueError("Stale base input/source/orientation/policy")
    current = generate_base_candidates(current_request)
    if previous.as_reference() != current.as_reference(): raise ValueError("Base candidate replay differs")
    return current
