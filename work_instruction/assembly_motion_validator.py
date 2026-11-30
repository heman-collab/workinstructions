"""Program 23: continuous straight-translation clearance for qualified box geometry.

Exact boxes can establish collision. Conservative envelopes can prove separation;
their overlap is unresolved. Rotation, deformation and human ergonomics stay open.
"""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from itertools import chain, combinations, product
from pydantic import Field, model_validator
from .assembly_contracts import MotionRequest, RecordReference, RigidPose, ValidationRequest, ValidationReceipt, VersionedRecord
from .state_motion_bridge import EngineAssessment, InstallationPaths
from .state_execution_checks import EnvironmentManifest
from .contract_core import ContractModel, FiniteNumber, Identifier, PositiveInteger, Sha256, Text, unique

OWNER_ID = 'wi_motion'
Nonnegative = Annotated[FiniteNumber, Field(ge=0)]
Vector = tuple[FiniteNumber, FiniteNumber, FiniteNumber]


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def engine_revision():
    return VersionedRecord(record_id=OWNER_ID+':engine', revision=owner_stamp()).as_reference()


class BoxGeometry(VersionedRecord):
    object_id: Identifier
    source: RecordReference
    geometry: RecordReference
    representation: Literal['exact_box', 'conservative_box']
    lower_mm: Vector
    upper_mm: Vector
    placement: RigidPose
    accuracy_mm: Nonnegative | None
    manufacturing_mm: Nonnegative | None
    pose_uncertainty_mm: Nonnegative | None
    qualification: Annotated[tuple[RecordReference, ...], Field(min_length=1)]

    @model_validator(mode='after')
    def bounds(self):
        if any(a >= b for a, b in zip(self.lower_mm, self.upper_mm)): raise ValueError('Box must have positive extents')
        return self


class ToolSweep(ContractModel):
    tool: RecordReference
    object_id: Identifier
    segment_id: Identifier
    phase: Literal['engagement', 'working', 'withdrawal']
    start: RigidPose
    end: RigidPose
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class ContactAllowance(VersionedRecord):
    moving_id: Identifier
    obstacle_id: Identifier
    segment_id: Identifier
    policy: Literal['terminal_boundary_only'] = 'terminal_boundary_only'
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class ClearancePolicy(VersionedRecord):
    clearance_mm: Nonnegative
    numerical_tolerance_mm: Nonnegative
    basis: Literal['nominal_only', 'tolerance_assessed']
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class PhasePlan(VersionedRecord):
    segment_phases: tuple[tuple[Identifier, Identifier], ...]
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class EngineRequest(VersionedRecord):
    motion: MotionRequest
    validation: ValidationRequest
    environment: EnvironmentManifest
    paths: InstallationPaths
    check_id: Identifier
    geometry: tuple[BoxGeometry, ...]
    obstacle_bindings: tuple[RecordReference, ...]
    tool_sweeps: tuple[ToolSweep, ...] = ()
    contacts: tuple[ContactAllowance, ...] = ()
    policy: ClearancePolicy
    phase_plan: PhasePlan
    max_pairs: PositiveInteger
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale motion engine')
        m, v = self.motion, self.validation
        env = self.environment
        m.context.assert_current(v.context)
        if m.before_state != v.before_state or m.action_id != v.action.record_id: raise ValueError('Motion and validation proposal differ')
        check = next((c for c in v.checks if c.check_id == self.check_id), None)
        if check is None: raise ValueError('Unknown engine check')
        if check.owner_id not in {'wi_motion','wi_state_motion','wi_attach'} or check.required_basis != 'native_check':
            raise ValueError('Geometry engine cannot issue another specialist owner/basis approval')
        if (env.action, env.before_state, env.proposed_state, env.path) != (v.action, v.before_state, v.proposed_state, v.path) or env.as_reference() not in v.environment:
            raise ValueError('Engine environment does not bind the exact proposal/path')
        if (self.paths.action,self.paths.before_state,self.paths.proposed_state) != (v.action,v.before_state,v.proposed_state) or self.paths.as_reference() != v.path:
            raise ValueError('Engine paths differ from exact validation path binding')
        if not any(p.segments == m.segments for p in self.paths.candidates):
            raise ValueError('Motion segments are not an original bound path candidate')
        if set(m.obstacles) != {o.as_reference() for o in env.objects if o.disposition == 'included'}:
            raise ValueError('Motion drops or adds current environment obstacles')
        for g in self.geometry:
            matches = [o for o in env.objects if o.object_id == g.object_id]
            if len(matches) != 1 or matches[0].geometry != g.geometry or matches[0].as_reference() != g.source or matches[0].placement != g.placement:
                raise ValueError('Engine geometry differs from original environment source/pose')
        if self.policy.as_reference() not in m.clearance_requirements or engine_revision() not in v.environment:
            raise ValueError('Engine/clearance policy revision is not bound')
        if not {self.phase_plan.as_reference(), self.policy.as_reference(), *(g.as_reference() for g in self.geometry), *(c.as_reference() for c in self.contacts)} <= set(v.environment):
            raise ValueError('Geometry/uncertainty/contact records must bind exact validation dependencies')
        unique((g.object_id for g in self.geometry), 'engine objects')
        unique(((s.tool, s.segment_id, s.phase, s.object_id) for s in self.tool_sweeps), 'tool sweep components')
        if set(self.obstacle_bindings) != set(m.obstacles): raise ValueError('Engine obstacle manifest differs from motion request')
        unique((r.record_id for r in self.obstacle_bindings), 'obstacle bindings')
        return self


class PairFinding(ContractModel):
    segment_id: Identifier
    first: Identifier
    second: Identifier
    outcome: Literal['separated', 'collision', 'unresolved', 'intended_terminal_contact']
    interval: tuple[FiniteNumber, FiniteNumber] | None
    explanation: Text


class EngineResult(VersionedRecord):
    request: RecordReference
    assessment: EngineAssessment
    findings: tuple[PairFinding, ...]
    evaluated_pairs: int
    unassessed_segments: tuple[Identifier, ...]
    geometry_basis: Literal['nominal_only', 'tolerance_assessed']
    limitations: tuple[Text, ...]


def _world_box(geometry, pose, inflate):
    # Signed axis permutations preserve boxes. General oriented envelopes need
    # a different geometry kernel; never treat their AABB overlap as collision.
    r = pose.matrix
    rows = [r[i:i+3] for i in (0, 4, 8)]
    if any(sum(abs(x) == 1. for x in row) != 1 or any(x not in {-1., 0., 1.} for x in row) for row in rows):
        raise NotImplementedError('Non-axis-aligned box orientation is unsupported')
    corners = [tuple(sum(rows[i][j]*p[j] for j in range(3))+r[4*i+3] for i in range(3))
        for p in product(*zip(geometry.lower_mm, geometry.upper_mm))]
    return tuple(min(p[i] for p in corners)-inflate for i in range(3)), tuple(max(p[i] for p in corners)+inflate for i in range(3))


def swept_interval(a, b, velocity, clearance):
    """Closed time interval where translating AABBs violate axis clearance."""
    enter, leave = 0., 1.
    for i in range(3):
        lo, hi = b[0][i]-a[1][i]-clearance, b[1][i]-a[0][i]+clearance
        if velocity[i] == 0.:
            if lo > 0. or hi < 0.: return None
        else:
            t0, t1 = sorted((lo/velocity[i], hi/velocity[i]))
            enter, leave = max(enter, t0), min(leave, t1)
            if enter > leave: return None
    return enter, leave


def evaluate_motion(request):
    request = EngineRequest.model_validate(request)
    m, v = request.motion, request.validation
    check = next(c for c in v.checks if c.check_id == request.check_id)
    geometry = {g.object_id: g for g in request.geometry}
    limits = list(m.limitations) + list(check.scope.limitations)
    limits.extend(request.paths.limitations)
    if request.environment.limitations or any(o.disposition in {'unavailable','excluded'} for o in request.environment.objects):
        limits.append('Unavailable/excluded environment geometry limits clearance scope')
    if {c.category for c in request.environment.coverage if c.status == 'owner_declared_complete'} != {'product','workstation','fixture','tool_attachment','handling'}:
        limits.append('Environment category coverage is incomplete')
    if m.environment_completeness != 'owner_declared_complete': limits.append('Environment geometry incomplete')
    if v.tools and not m.tools: limits.append('Canonical tooling packages lack selected physical motion geometry')
    if check.scope.geometry_basis != request.policy.basis: limits.append('Requested geometry uncertainty basis is not assessed')
    phase_pairs = request.phase_plan.segment_phases
    if len(set(phase_pairs)) != len(phase_pairs) or {s for s,p in phase_pairs} != {s.segment_id for s in m.segments} or {p for s,p in phase_pairs} != set(check.scope.phases):
        limits.append('Explicit segment-to-phase coverage is missing or mismatched')
    # Each obstacle is a manifest object; its exact version is the source binding.
    obstacles = []
    for ref in m.obstacles:
        matches = [g for g in request.geometry if g.source == ref]
        if len(matches) != 1: limits.append('Missing/ambiguous obstacle geometry '+ref.record_id)
        else: obstacles.append(matches[0])
    findings, assessed, unassessed = [], [], []
    count = 0
    for segment in m.segments:
        segment_limits = []
        if segment.kind != 'translation': segment_limits.append('Rotation/combined/transfer/deformation trajectory kernel unsupported')
        starts = {p.occurrence_id: p.placement for p in segment.start_poses}
        ends = {p.occurrence_id: p.placement for p in segment.end_poses}
        moving = []
        for oid in segment.moving_occurrence_ids:
            if oid not in geometry: segment_limits.append('Missing moving geometry '+oid)
            else: moving.append((geometry[oid], starts.get(oid), ends.get(oid)))
        sweeps = [s for s in request.tool_sweeps if s.segment_id == segment.segment_id]
        for tool in m.tools:
            scoped = [s for s in sweeps if s.tool == tool]
            if {s.phase for s in scoped} != {'engagement', 'working', 'withdrawal'}:
                segment_limits.append('Tool-plus-adapter engagement/working/withdrawal coverage incomplete')
            # Sequential tool phases require distinct segments; pretending all
            # phases are simultaneous is not a qualified operating-envelope model.
            if scoped: segment_limits.append('Tool operating-envelope phase composition is unsupported')
        if any(s.tool not in m.tools for s in sweeps): segment_limits.append('Unrequested tool motion')
        if segment_limits:
            limits.extend(segment.segment_id+': '+x for x in segment_limits); unassessed.append(segment.segment_id); continue
        try:
            prepared = []
            for g, start, end in moving:
                if start.parent_frame_id != segment.frame_id or g.placement.child_frame_id != start.child_frame_id:
                    raise ValueError('Moving geometry frame mismatch')
                bounds = (g.accuracy_mm, g.manufacturing_mm, g.pose_uncertainty_mm)
                if request.policy.basis == 'tolerance_assessed' and any(x is None for x in bounds):
                    raise NotImplementedError('Missing source/manufacturing/pose uncertainty bounds')
                inflation = sum(bounds) if request.policy.basis == 'tolerance_assessed' else 0.
                prepared.append((g, _world_box(g, start, inflation), tuple(end.matrix[i]-start.matrix[i] for i in (3,7,11))))
            stationary = []
            for g in obstacles:
                if g.placement.parent_frame_id != segment.frame_id: raise ValueError('Obstacle common-world frame mismatch')
                bounds = (g.accuracy_mm, g.manufacturing_mm, g.pose_uncertainty_mm)
                if request.policy.basis == 'tolerance_assessed' and any(x is None for x in bounds): raise NotImplementedError('Missing obstacle uncertainty bounds')
                stationary.append((g, _world_box(g, g.placement, sum(bounds) if request.policy.basis == 'tolerance_assessed' else 0.), (0.,0.,0.)))
            pairs = chain(product(prepared,stationary),combinations(prepared,2))
            exhausted = False
            for (a, abox, av), (b, bbox, bv) in pairs:
                if count >= request.max_pairs:
                    exhausted = True; break
                count += 1
                velocity = tuple(x-y for x,y in zip(av,bv))
                hit = swept_interval(abox,bbox,velocity,request.policy.clearance_mm)
                near = swept_interval(abox,bbox,velocity,request.policy.clearance_mm+request.policy.numerical_tolerance_mm)
                allowance = any(c.moving_id == a.object_id and c.obstacle_id == b.object_id and c.segment_id == segment.segment_id for c in request.contacts)
                terminal = allowance and request.policy.clearance_mm == 0. and hit == (1.,1.) and segment == m.segments[-1]
                if terminal: outcome, why = 'intended_terminal_contact', 'Explicit final boundary contact only; target body remains tested'
                elif hit is None and near is None: outcome, why = 'separated', 'Continuous conservative separation over entire translation'
                elif hit is not None and a.representation == b.representation == 'exact_box' and request.policy.basis == 'nominal_only':
                    outcome, why = 'collision', 'Qualified nominal boxes intersect or violate the specified clearance'
                else: outcome, why = 'unresolved', 'Envelope/uncertainty overlap or numerical boundary requires a more precise assessment'
                findings.append(PairFinding(segment_id=segment.segment_id, first=a.object_id, second=b.object_id,
                    outcome=outcome, interval=hit, explanation=why))
            if exhausted: raise NotImplementedError('Pair evaluation budget exhausted')
            assessed.append(segment.segment_id)
        except (ValueError, NotImplementedError) as exc:
            limits.append(segment.segment_id+': '+str(exc)); unassessed.append(segment.segment_id)
    if check.scope.path_segments and set(check.scope.path_segments) != {s.segment_id for s in m.segments}: limits.append('Requested path segments differ')
    if any(f.outcome == 'unresolved' for f in findings): limits.append('Unresolved geometric pair findings')
    passed = not limits and not unassessed and len(assessed) == len(m.segments)
    outcome = 'failed' if any(f.outcome == 'collision' for f in findings) else 'passed' if passed else 'unresolved'
    receipt = ValidationReceipt(record_id=request.record_id+':receipt', revision=request.fingerprint(), context=v.context,
        validation_request=v.as_reference(), check_id=check.check_id, owner_id=check.owner_id, basis=check.required_basis,
        outcome=outcome, coverage='full_requested_scope' if passed else 'partial', scope=check.scope,
        original_artifacts=(), evidence=(request.as_reference(),m.as_reference()), explanation='Continuous qualified-box translation clearance; no support, ergonomics or release approval')
    assessment = EngineAssessment(record_id=request.record_id+':assessment', revision=request.fingerprint(), motion=m.as_reference(),
        engine_revision=engine_revision(), receipt=receipt, assessed_segments=tuple(assessed),
        assessed_phases=check.scope.phases if passed else (), limitations=tuple(dict.fromkeys(limits)))
    return EngineResult(record_id=request.record_id+':result', revision=request.fingerprint(), request=request.as_reference(),
        assessment=assessment, findings=tuple(findings), evaluated_pairs=count, unassessed_segments=tuple(unassessed),
        geometry_basis=request.policy.basis, limitations=assessment.limitations)


class EngineAdapter:
    """Use explicitly prepared exact-path inputs with Programs 19/21 callbacks."""
    def __init__(self, requests):
        self.requests = tuple(EngineRequest.model_validate(r) for r in requests)
        self.results = []

    def __call__(self, motion, validation, check):
        matches = [r for r in self.requests if r.motion == motion and r.validation == validation and r.check_id == check.check_id]
        if len(matches) != 1 or check not in validation.checks:
            raise ValueError('No unique exact motion/validation/check engine input')
        result = evaluate_motion(matches[0])
        self.results.append(result)
        return result.assessment
