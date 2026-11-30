"""Program 20: bounded straight-translation start hypotheses, never clearance proof."""
from __future__ import annotations
from hashlib import sha256
from itertools import product
from math import sqrt
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field, model_validator
from .assembly_contracts import BoundRecord, MotionSegment, OccurrencePose, RecordReference, RigidPose, VersionedRecord
from .contract_core import ContractModel, FiniteNumber, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, unique
from .state_execution_checks import EnvironmentManifest

Vector=Annotated[tuple[FiniteNumber, ...],Field(min_length=3,max_length=3)]
Evidence=Annotated[tuple[RecordReference, ...],Field(min_length=1)]
Nonnegative=Annotated[FiniteNumber,Field(ge=0)]
OWNER_ID='wi_start'
SPACE_KINDS={'workspace','staging','fixture_travel','handling_space'}


def owner_stamp(): return sha256(Path(__file__).read_bytes()).hexdigest()


class Approach(VersionedRecord):
    source_hypothesis: RecordReference
    frame_id: Identifier
    direction: Vector
    evidence: Evidence

    @model_validator(mode='after')
    def unit_direction(self):
        if abs(sqrt(sum(x*x for x in self.direction))-1.)>1e-9:
            raise ValueError('Approach must retain a supplied unit direction in the declared world frame')
        return self


class Envelope(VersionedRecord):
    object_id: Identifier
    geometry: RecordReference
    placement: RigidPose
    minimum_local_mm: Vector
    maximum_local_mm: Vector
    evidence: Evidence

    @model_validator(mode='after')
    def ordered(self):
        if any(a>b for a,b in zip(self.minimum_local_mm,self.maximum_local_mm)): raise ValueError('Envelope minimum exceeds maximum')
        return self


class SpaceLimit(VersionedRecord):
    frame_id: Identifier
    minimum_mm: Vector
    maximum_mm: Vector
    kind: Literal['workspace','staging','fixture_travel','handling_space']
    evidence: Evidence

    @model_validator(mode='after')
    def ordered(self):
        if any(a>b for a,b in zip(self.minimum_mm,self.maximum_mm)): raise ValueError('Space minimum exceeds maximum')
        return self


class SpaceNonrequirement(ContractModel):
    kind: Literal['workspace','staging','fixture_travel','handling_space']
    reason: Text
    evidence: Evidence


class StartPolicy(VersionedRecord):
    clearance_mm: Nonnegative | None
    minimum_travel_mm: Nonnegative | None
    maximum_travel_mm: Nonnegative | None
    additional_travel_mm: Annotated[tuple[Nonnegative, ...],Field(min_length=1)]
    max_attempts: PositiveInteger
    supported_motion_types: tuple[Literal['translation'], ...]
    evidence: Evidence

    @model_validator(mode='after')
    def ordered(self):
        if self.minimum_travel_mm is not None and self.maximum_travel_mm is not None and self.minimum_travel_mm>self.maximum_travel_mm:
            raise ValueError('Minimum travel exceeds maximum travel')
        return self


class StartRequest(BoundRecord):
    action: RecordReference
    before_state: RecordReference
    proposed_state: RecordReference
    environment: EnvironmentManifest
    targets: Annotated[tuple[OccurrencePose, ...],Field(min_length=1)]
    approaches: tuple[Approach, ...]
    envelopes: tuple[Envelope, ...]
    space_limits: tuple[SpaceLimit, ...]
    space_nonrequirements: tuple[SpaceNonrequirement, ...] = ()
    policy: StartPolicy
    holding_conditions: tuple[RecordReference, ...]
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256!=owner_stamp(): raise ValueError('Stale start-position owner')
        self.environment.context.assert_current(self.context)
        if (self.environment.action,self.environment.before_state,self.environment.proposed_state)!=(self.action,self.before_state,self.proposed_state):
            raise ValueError('Start request environment targets another proposal')
        unique((p.occurrence_id for p in self.targets),'start target occurrences')
        unique((a.record_id for a in self.approaches),'approach hypotheses')
        unique((e.object_id for e in self.envelopes),'object envelopes')
        unique((s.kind for s in self.space_nonrequirements),'space nonrequirements')
        if {s.kind for s in self.space_nonrequirements}&{s.kind for s in self.space_limits}:
            raise ValueError('A space kind cannot be both constrained and declared unnecessary')
        frame=self.targets[0].placement.parent_frame_id
        if any(p.placement.parent_frame_id!=frame for p in self.targets) or any(a.frame_id!=frame for a in self.approaches) or any(s.frame_id!=frame for s in self.space_limits):
            raise ValueError('Targets, approaches and space limits must share one explicit frame')
        objects={o.object_id:o for o in self.environment.objects}
        if {p.occurrence_id for p in self.targets}!={o.object_id for o in self.environment.objects if o.disposition=='moving'}:
            raise ValueError('Start targets do not preserve every manifest moving member')
        for target in self.targets:
            if objects[target.occurrence_id].placement!=target.placement: raise ValueError('Start target differs from proposal-bound moving placement')
        for envelope in self.envelopes:
            original=objects.get(envelope.object_id)
            if original is None or original.disposition not in {'included','moving'} or (original.geometry,original.placement)!=(envelope.geometry,envelope.placement):
                raise ValueError('Envelope does not bind exact included/moving geometry and placement')
            if envelope.placement.parent_frame_id!=frame: raise ValueError('Envelope requires explicit transform to target frame')
        return self


class StartCandidate(VersionedRecord):
    approaches: tuple[RecordReference, ...]
    travel_mm: Nonnegative
    segment: MotionSegment
    rationale: Text
    evidence: Evidence
    authority: Literal['unvalidated_translation_hypothesis']='unvalidated_translation_hypothesis'


class StartResult(VersionedRecord):
    request: StartRequest
    candidates: tuple[StartCandidate, ...]
    attempts: NonnegativeInteger
    omissions: tuple[Text, ...]
    limitations: tuple[Text, ...]
    status: Literal['candidates','bounded_exhausted','missing_inputs','unsupported']
    collision_approval: Literal[False]=False


def world_corners(envelope):
    m=envelope.placement.matrix
    return tuple(tuple(sum(m[4*i+j]*p[j] for j in range(3))+m[4*i+3] for i in range(3))
        for p in product(*zip(envelope.minimum_local_mm,envelope.maximum_local_mm)))


def _derive(request):
    limitations=list(request.environment.limitations)
    unmodeled=SPACE_KINDS-{s.kind for s in request.space_limits}-{s.kind for s in request.space_nonrequirements}
    if unmodeled: limitations.append('Unmodeled space kinds: '+', '.join(sorted(unmodeled)))
    limited={c.category for c in request.environment.coverage if c.status!='owner_declared_complete'}
    missing={'product','workstation','fixture','tool_attachment','handling'}-{c.category for c in request.environment.coverage}
    if limited or missing: limitations.append('Environment category coverage incomplete: '+', '.join(sorted(limited|missing)))
    expected={o.object_id for o in request.environment.objects if o.disposition in {'included','moving'}}
    envelopes={e.object_id:e for e in request.envelopes}
    absent=expected-set(envelopes)
    if absent: limitations.append('Source envelopes unavailable: '+', '.join(sorted(absent)))
    if any(o.disposition=='unavailable' for o in request.environment.objects): limitations.append('Relevant environment geometry unavailable')
    if 'translation' not in request.policy.supported_motion_types:
        return (),0,(),tuple(limitations+['No declared translation-capable motion engine']), 'unsupported'
    policy=request.policy
    if any(v is None for v in (policy.clearance_mm,policy.minimum_travel_mm,policy.maximum_travel_mm)):
        return (),0,(),tuple(limitations+['Explicit clearance and minimum/maximum travel policy required']), 'missing_inputs'
    moving={p.occurrence_id for p in request.targets}
    if moving-set(envelopes) or not request.approaches:
        return (),0,(),tuple(limitations+['Moving envelopes or existing approach hypotheses missing']), 'missing_inputs'
    corners={k:world_corners(e) for k,e in envelopes.items()}
    moving_points=tuple(p for oid in moving for p in corners[oid])
    obstacles=tuple(p for oid in set(envelopes)-moving for p in corners[oid])
    candidates=[]; omissions=[]; attempts=0; dedup={}
    for approach in request.approaches:
        d=approach.direction
        moving_max=max(sum(p[i]*d[i] for i in range(3)) for p in moving_points)
        base=policy.minimum_travel_mm
        if obstacles:
            obstacle_min=min(sum(p[i]*d[i] for i in range(3)) for p in obstacles)
            base=max(base,moving_max-obstacle_min+policy.clearance_mm)
        for offset in policy.additional_travel_mm:
            if attempts>=policy.max_attempts:
                omissions.append(approach.record_id+': bounded start attempts exhausted'); break
            attempts+=1; travel=base+offset
            if travel>policy.maximum_travel_mm:
                omissions.append(approach.record_id+': candidate exceeds declared maximum travel'); continue
            swept=(*moving_points,*(tuple(p[i]-d[i]*travel for i in range(3)) for p in moving_points))
            violated=tuple(s.record_id for s in request.space_limits if any(any(p[i]<s.minimum_mm[i] or p[i]>s.maximum_mm[i] for i in range(3)) for p in swept))
            if violated:
                omissions.append(approach.record_id+': outside declared swept-envelope space '+', '.join(violated)); continue
            starts=[]
            for target in request.targets:
                matrix=list(target.placement.matrix)
                for i in range(3): matrix[4*i+3]-=d[i]*travel
                starts.append(target.validated_replace(placement=target.placement.validated_replace(matrix=tuple(matrix))))
            key=tuple(p.fingerprint() for p in starts)
            if key in dedup:
                index=dedup[key]; old=candidates[index]
                candidates[index]=old.validated_replace(approaches=tuple(dict.fromkeys((*old.approaches,approach.as_reference()))),
                    evidence=tuple(dict.fromkeys((*old.evidence,*approach.evidence))))
                continue
            sid=request.record_id+':translation:'+str(len(candidates))
            segment=MotionSegment(segment_id=sid,kind='translation',moving_occurrence_ids=tuple(p.occurrence_id for p in request.targets),
                frame_id=approach.frame_id,start_poses=tuple(starts),end_poses=request.targets,holding_conditions=request.holding_conditions)
            dedup[key]=len(candidates)
            candidates.append(StartCandidate(record_id=sid+':start',revision=request.fingerprint(),approaches=(approach.as_reference(),),travel_mm=travel,
                segment=segment,rationale='Conservative directional envelope projection plus explicit supplied travel/clearance policy; no collision proof',
                evidence=tuple(dict.fromkeys((request.environment.as_reference(),request.policy.as_reference(),*approach.evidence,
                    *(e.as_reference() for e in request.envelopes),*(s.as_reference() for s in request.space_limits))))))
    return tuple(candidates),attempts,tuple(omissions),tuple(dict.fromkeys(limitations)), 'candidates' if candidates else 'bounded_exhausted'


def generate_starts(request):
    request=StartRequest.model_validate(request)
    candidates,attempts,omissions,limitations,status=_derive(request)
    return StartResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request,candidates=candidates,
        attempts=attempts,omissions=omissions,limitations=limitations,status=status)


def verify_result(value):
    value=StartResult.model_validate(value)
    if value!=generate_starts(value.request): raise ValueError('Altered start-position candidate result')
    return value


def from_geometry_approach(hypothesis):
    from .geometry_actions import ApproachHypothesis
    hypothesis=ApproachHypothesis.model_validate(hypothesis)
    if not hypothesis.sources: raise ValueError('Existing approach has no published axis provenance')
    return Approach(record_id=hypothesis.record_id+':start-input',revision=hypothesis.revision,source_hypothesis=hypothesis.as_reference(),
        frame_id=hypothesis.frame_id,direction=hypothesis.direction,evidence=tuple(dict.fromkeys(s.connection_result for s in hypothesis.sources)))
