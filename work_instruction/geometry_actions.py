"""Placement and approach hypotheses from published scene/query evidence only."""
from __future__ import annotations
from hashlib import sha256
from math import sqrt
from pathlib import Path
from pydantic_core import to_jsonable_python
from collections import OrderedDict
from threading import RLock
from typing import Annotated, Literal
from pydantic import Field, model_validator

from . import assembly_interfaces as queries, structural_base_planner as bases
from .assembly_contracts import RecordReference, RigidPose, VersionedRecord
from .contract_core import ContractModel, FiniteNumber, Identifier, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Geometry-based action candidates"
OWNER_ID = "wi_geometry_actions"
Vector = Annotated[tuple[FiniteNumber, ...], Field(min_length=3,max_length=3)]
Evidence = Annotated[tuple[RecordReference, ...], Field(min_length=1)]


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class GeometryRecord(VersionedRecord):
    schema_version: Literal["geometry-action-candidates/1"] = "geometry-action-candidates/1"


class OrientationInput(GeometryRecord):
    scene: RecordReference
    pose: RigidPose
    evidence: Evidence
    interpretation: Literal["caller_selected_active_transform_of_source_world_once"] = "caller_selected_active_transform_of_source_world_once"


class ActionScope(GeometryRecord):
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    query_ids: tuple[Identifier, ...]
    evidence: Evidence

    @model_validator(mode="after")
    def distinct(self):
        unique(self.occurrence_ids,"action scope occurrences")
        unique(self.query_ids,"action scope query IDs")
        return self


class IntermediatePose(GeometryRecord):
    scope_id: Identifier
    occurrence_id: Identifier
    phase: Literal["build", "transfer"]
    coordinate_basis: Literal["source_world", "already_oriented_world"]
    pose: RigidPose
    evidence: Evidence


class GeometryPolicy(GeometryRecord):
    max_scopes: PositiveInteger
    max_directions: PositiveInteger
    evidence: Evidence


class GeometryRequest(GeometryRecord):
    connections: queries.ConnectionResult
    orientation: OrientationInput
    scopes: tuple[ActionScope, ...]
    intermediate: tuple[IntermediatePose, ...] = ()
    policy: GeometryPolicy
    evidence: tuple[RecordReference, ...]
    owner_sha256: Sha256
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def bindings(self):
        scene = self.connections.request.scene
        if self.owner_sha256 != owner_stamp() or self.connections.request.owner_sha256 != queries.owner_stamp():
            raise ValueError("Stale geometry-action/connection owner")
        if scene.request.engine != queries.scene_owner.engine_stamp(): raise ValueError("Stale scene owner")
        if self.orientation.scene != scene.as_reference(): raise ValueError("Orientation belongs to another scene revision")
        world = scene.request.catalog.request.structure.request.world_frame_id
        if self.orientation.pose.parent_frame_id != world: raise ValueError("Selected orientation is not in source world")
        known = {o.original.occurrence_id:o for o in scene.occurrences}
        answers = {a.query.query_id:a for a in self.connections.answers}
        unique((s.record_id for s in self.scopes),"action scopes")
        unique((p.scope_id+":"+p.occurrence_id+":"+p.phase for p in self.intermediate),"intermediate pose phases")
        scopes = {s.record_id:s for s in self.scopes}
        for scope in self.scopes:
            if not set(scope.occurrence_ids) <= set(known): raise ValueError("Unknown scoped source occurrence")
            for qid in scope.query_ids:
                if qid not in answers: raise ValueError("Unknown scoped connection query")
                a = answers[qid]
                linked = {a.query.occurrence_a,a.query.occurrence_b,*(f.occurrence_id for f in a.associated_fasteners)}
                if not linked.intersection(scope.occurrence_ids): raise ValueError("Connection query is unrelated to action scope")
        for pose in self.intermediate:
            scope = scopes.get(pose.scope_id)
            if scope is None or pose.occurrence_id not in scope.occurrence_ids: raise ValueError("Intermediate pose outside action scope")
            original = known[pose.occurrence_id].world_geometry_pose
            if original is None or (pose.pose.parent_frame_id,pose.pose.child_frame_id) != (world,original.child_frame_id):
                raise ValueError("Intermediate pose changes source occurrence/frame identity")
        refs = {r.record_id:r for r in self.connections.request.context.dependencies}
        for r in self.evidence:
            if r.record_id in refs and refs[r.record_id] != r: raise ValueError("Geometry evidence overrides inherited revision")
            refs[r.record_id] = r
        unique((r.record_id for r in self.evidence),"geometry action evidence")
        records = (self.policy,self.orientation,*self.scopes,*self.intermediate)
        seen = {}
        for record in records:
            if any(refs.get(r.record_id) != r for r in record.evidence): raise ValueError("Missing/stale action policy/scope/orientation/pose evidence")
            reference = record.as_reference()
            if record.record_id in seen and seen[record.record_id] != reference: raise ValueError("Conflicting local geometry record identity")
            if record.record_id in refs and refs[record.record_id] != reference: raise ValueError("Geometry record contradicts its current evidence reference")
            seen[record.record_id] = reference
        if sum(len(s.occurrence_ids)+len(s.query_ids) for s in self.scopes)+len(records) > self.max_records:
            raise ValueError("Geometry action record budget exceeded")
        return self


class TargetPose(ContractModel):
    occurrence_id: Identifier
    source_final_pose: RigidPose | None
    oriented_final_pose: RigidPose | None
    build_pose: RigidPose | None
    transfer_pose: RigidPose | None
    intermediate_sources: tuple[RecordReference, ...]
    issues: tuple[Text, ...]


class AxisProvenance(ContractModel):
    query_id: Identifier
    connection_result: RecordReference
    original: queries.ProjectedAxis
    query_to_world: tuple[FiniteNumber, ...]
    oriented_origin_mm: Vector
    sign: Literal[-1,1]


class ApproachHypothesis(GeometryRecord):
    scope: RecordReference
    direction: Vector
    frame_id: Identifier
    sources: tuple[AxisProvenance, ...]
    authority: Literal["approach_direction_hypothesis_not_validated_motion"] = "approach_direction_hypothesis_not_validated_motion"


class ScopeHypotheses(ContractModel):
    scope: RecordReference
    targets: tuple[TargetPose, ...]
    approaches: tuple[ApproachHypothesis, ...]
    issues: tuple[Text, ...]
    required_checks: tuple[Text, ...] = ("starting_position", "state_specific_installation", "motion_collision_and_tool_clearance", "state_specific_support")


def oriented_axis(axis, query_to_world, orientation):
    """Transform a published vector once, without rotating its translation."""
    origin = queries._point(orientation,queries._point(query_to_world,axis.origin_mm))
    direction = queries._point(orientation,queries._point(query_to_world,axis.direction,True),True)
    length = sqrt(sum(v*v for v in direction))
    if length == 0: raise ValueError("Published axis has zero direction")
    return origin,tuple(v/length for v in direction)


def _derive(request):
    scene = request.connections.request.scene
    rows = {o.original.occurrence_id:o for o in scene.occurrences}
    frames = queries._frames(scene)
    answers = {a.query.query_id:a for a in request.connections.answers}
    output,omissions,count = [],[],0
    world = scene.request.catalog.request.structure.request.world_frame_id
    rotation = request.orientation.pose.matrix
    for index,scope in enumerate(request.scopes):
        if index >= request.policy.max_scopes:
            omissions.append(scope.record_id+": scope budget exhausted; no infeasibility inferred"); continue
        targets, issues, directions = [],[],{}
        active = True
        for oid in scope.occurrence_ids:
            row = rows[oid]; original = row.world_geometry_pose
            gaps, projected = list(row.issues),None
            if row.original.effective_configuration_state != "active":
                active = False; gaps.append("Suppressed/unresolved source occurrence is not an active motion target")
            elif original is not None:
                try: projected = original.validated_replace(matrix=queries._product(rotation,original.matrix))
                except (ValueError,OverflowError) as exc: gaps.append("Oriented final pose unavailable: "+str(exc))
            else: gaps.append("Source final geometry placement unavailable")
            intermediate = {p.phase:p for p in request.intermediate if p.scope_id == scope.record_id and p.occurrence_id == oid}
            def pose_for(phase):
                p = intermediate.get(phase)
                if p is None: return None
                return p.pose if p.coordinate_basis == "already_oriented_world" else p.pose.validated_replace(matrix=queries._product(rotation,p.pose.matrix))
            targets.append(TargetPose(occurrence_id=oid,source_final_pose=original,oriented_final_pose=projected,
                build_pose=pose_for("build"),transfer_pose=pose_for("transfer"),
                intermediate_sources=tuple(p.as_reference() for p in intermediate.values()),issues=tuple(gaps)))
        for qid in scope.query_ids:
            answer = answers[qid]
            issues.extend(answer.issues)
            if answer.status != "answered": issues.append(qid+": connection query budget exhausted"); continue
            if not answer.axes:
                issues.append(qid+": no published directional axes; scalar angles/face types cannot supply a normal")
            for axis in answer.axes:
                frame = frames.get(axis.frame_id)
                if axis.frame_id not in frames: issues.append(qid+": axis frame unavailable"); continue
                matrix = frame.matrix if frame else queries.IDENTITY
                try: origin,direction = oriented_axis(axis,matrix,rotation)
                except (ValueError,OverflowError) as exc: issues.append(qid+": unusable published axis: "+str(exc)); continue
                for sign in (1,-1):
                    vector = tuple(sign*v for v in direction)
                    key = canonical_json_bytes(vector)
                    evidence = AxisProvenance(query_id=qid,connection_result=request.connections.as_reference(),original=axis,
                        query_to_world=matrix,oriented_origin_mm=origin,sign=sign)
                    if key not in directions: directions[key] = (vector,[])
                    if evidence not in directions[key][1]: directions[key][1].append(evidence)
        approaches = []
        if not active:
            issues.append("Approach generation withheld for inactive/unresolved members")
            directions = {}
        for vector,evidence in directions.values():
            aid = "geometry-approach:"+sha256(canonical_json_bytes(dict(scope=scope.fingerprint(),orientation=request.orientation.fingerprint(),direction=vector))).hexdigest()
            if count >= request.policy.max_directions:
                omissions.append(aid+": direction budget exhausted; provenance retained in input query result"); continue
            count += 1
            approaches.append(ApproachHypothesis(record_id=aid,revision=request.revision,scope=scope.as_reference(),direction=vector,
                frame_id=world,sources=tuple(evidence)))
        if not approaches: issues.append("No retained directional hypothesis; downstream capability/input remains unresolved")
        output.append(ScopeHypotheses(scope=scope.as_reference(),targets=tuple(targets),approaches=tuple(approaches),issues=tuple(dict.fromkeys(issues))))
    return tuple(output),tuple(omissions)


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
    if result.request.connections.request.owner_sha256 != queries.owner_stamp() or result.request.connections.request.scene.request.engine != queries.scene_owner.engine_stamp(): raise ValueError("Stale upstream geometry/connection owner")
    return result


class GeometryResult(GeometryRecord):
    request: GeometryRequest
    scopes: tuple[ScopeHypotheses, ...]
    omissions: tuple[Text, ...]
    coverage: Literal["bounded_published_axes_only_unpublished_normals_unresolved"] = "bounded_published_axes_only_unpublished_normals_unresolved"

    @model_validator(mode="after")
    def exact(self):
        if (self.scopes,self.omissions) != _derive(self.request): raise ValueError("Altered geometry hypotheses, transforms, coverage or provenance")
        if (self.record_id,self.revision) != (self.request.record_id+":geometry-actions",self.request.revision): raise ValueError("Geometry result identity mismatch")
        _remember_result(self)
        return self


def generate_geometry_actions(request: GeometryRequest) -> GeometryResult:
    request = GeometryRequest.model_validate(request)
    scopes,omissions = _derive(request)
    return GeometryResult(record_id=request.record_id+":geometry-actions",revision=request.revision,request=request,scopes=scopes,omissions=omissions)


def reload_geometry_actions(serialized: str | bytes, current_request: GeometryRequest) -> GeometryResult:
    result = GeometryResult.model_validate_json(serialized)
    current_request = GeometryRequest.model_validate(current_request)
    if result.request.as_reference() != current_request.as_reference(): raise ValueError("Stale geometry action source/orientation/pose/policy")
    return result
