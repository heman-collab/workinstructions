"""Assembly connection query: bounded retrieval of existing CAD evidence.

No geometry import, recognition, mate discovery, joining generation or physical
acceptance occurs here. Original evidence retains its own scope and authority.
"""
from __future__ import annotations

from hashlib import sha256
import json
from math import fsum
from pathlib import Path
from typing import Annotated, Callable, Literal, Self

from pydantic import Field, model_validator

import cad_fastener_recognition as identification_owner
import cad_fastener_locations as location_owner
import cad_mating_analysis as mating_owner
import cad_metadata_pmi as metadata_owner
from . import assembly_scene_adapter as scene_owner, cad_entry, plan
from .assembly_contracts import ContractContext, EvidenceRecord, RecordReference, ReviewDecision, RigidPose, VersionedRecord
from .contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique
from .planning_settings import SettingsSnapshot, SetValue

BUBBLE_NAME = "Assembly connection query"
OWNER_ID = "wi_interfaces"
IMPLEMENTATION_REVISION = "wi-assembly-connection-query-1"
FieldName = Literal["geometry", "native", "fasteners", "locations", "joining"]


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def _encoded(value):
    if isinstance(value, ContractModel): value = value.model_dump(mode="json")
    return canonical_json_bytes(value).decode("utf-8")


def _bind(table, key, value, label):
    if key in table and table[key] != value: raise ValueError("Conflicting " + label + ": " + str(key))
    table[key] = value


class ConnectionRecord(VersionedRecord):
    schema_version: Literal["assembly-connection-query/1"] = "assembly-connection-query/1"


class ConnectionQuery(ContractModel):
    query_id: Identifier
    occurrence_a: Identifier
    occurrence_b: Identifier
    frame_id: Identifier
    fields: Annotated[tuple[FieldName, ...], Field(min_length=1)] = ("geometry", "native", "fasteners", "locations")

    @model_validator(mode="after")
    def pair(self) -> Self:
        if self.occurrence_a == self.occurrence_b: raise ValueError("Connection query needs two distinct physical occurrences")
        unique(self.fields,"requested connection fields")
        return self


class ReviewedJoiningOverlay(ConnectionRecord):
    """Transport existing owner evidence and an exact-target recorded review.

    This is not a new joining decision or proof of physical feasibility. Future
    joining-owner output can supply these existing shared contracts directly.
    """
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=2)]
    declaration: EvidenceRecord
    review: ReviewDecision
    authority: Literal["separately_recorded_review_not_physical_validation"] = "separately_recorded_review_not_physical_validation"

    @model_validator(mode="after")
    def current_review(self) -> Self:
        unique(self.occurrence_ids,"reviewed joining occurrences")
        if self.declaration.owner_id != "wi_reviewed_joining" or self.declaration.handoff_status not in {"declared","verified"}:
            raise ValueError("Joining overlay requires a separately supplied joining-owner declaration")
        if {t.target_id for t in self.declaration.targets if t.kind == "occurrence"} != set(self.occurrence_ids):
            raise ValueError("Joining overlay occurrence scope differs from its original declaration")
        self.review.assert_current(self.declaration.context,(self.declaration.as_reference(),),"engineering")
        if self.review.outcome != "accepted": raise ValueError("Joining overlay requires an accepted exact-target recorded review")
        return self


def _same_context_inputs(left, right):
    if (left.assembly_id,left.assembly_revision,left.request) != (right.assembly_id,right.assembly_revision,right.request):
        raise ValueError("Connection evidence belongs to another assembly/instruction context")
    sources = {s.source_id:s for s in right.sources}
    if any(sources.get(s.source_id) != s for s in left.sources): raise ValueError("Connection evidence source binding is absent/stale")
    refs = {r.record_id:r for r in right.dependencies}
    for ref in left.dependencies:
        if ref.record_id in refs and refs[ref.record_id] != ref: raise ValueError("Connection evidence reference is stale")
    settings = {s.consumer_id:s for s in right.settings}
    for setting in left.settings:
        if setting.consumer_id in settings and settings[setting.consumer_id] != setting: raise ValueError("Connection evidence settings binding is stale")


def _owners(request):
    mating, identification = request.mating, request.identification
    if request.locations:
        parent = request.locations.request
        if mating is not None and mating.as_reference() != parent.mating.as_reference(): raise ValueError("Location and supplied mating results differ")
        if identification is not None and identification.as_reference() != parent.identification.as_reference(): raise ValueError("Location and supplied identification results differ")
        mating, identification = parent.mating, parent.identification
    return mating,identification,request.locations


def _frames(scene):
    world = scene.request.catalog.request.structure.request.world_frame_id
    frames = {world:None}
    for item in scene.occurrences:
        pose = item.original.world_transform
        if pose: _bind(frames,pose.child_frame_id,pose,"scene coordinate frame")
    return frames


def _query_limit(settings):
    subset = settings.for_consumer(OWNER_ID)
    if subset.issues: raise ValueError("Connection query settings contain unresolved requirements")
    selection = next(s.selection for s in subset.settings if s.key == "query.max_evaluations")
    if not isinstance(selection,SetValue) or type(selection.value) is not int or selection.value < 1:
        raise ValueError("Connection query requires an explicitly resolved positive evaluation budget")
    return selection.value


class ConnectionRequest(ConnectionRecord):
    context: ContractContext
    scene: scene_owner.SceneResult
    settings: SettingsSnapshot
    owner_sha256: Sha256
    queries: Annotated[tuple[ConnectionQuery, ...], Field(min_length=1)]
    mating: mating_owner.MatingResult | None = None
    identification: identification_owner.FastenerResult | None = None
    locations: location_owner.LocationResult | None = None
    reviewed_joining: tuple[ReviewedJoiningOverlay, ...] = ()
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def current(self) -> Self:
        _same_context_inputs(self.scene.request.context,self.context)
        binding = next((s for s in self.context.settings if s.consumer_id == OWNER_ID),None)
        subset = self.settings.for_consumer(OWNER_ID)
        if binding is None or binding.snapshot_sha256 != self.settings.fingerprint() or binding.relevant_settings_sha256 != subset.relevant_fingerprint():
            raise ValueError("Connection query needs its current resolved settings binding")
        for setting in self.context.settings:
            current = self.settings.for_consumer(setting.consumer_id)
            if setting.snapshot_sha256 != self.settings.fingerprint() or setting.relevant_settings_sha256 != current.relevant_fingerprint():
                raise ValueError("Connection query mixes settings snapshots")
        _query_limit(self.settings)
        unique((q.query_id for q in self.queries),"connection query IDs")
        known = {o.original.occurrence_id for o in self.scene.occurrences}
        frames = _frames(self.scene)
        for query in self.queries:
            if not {query.occurrence_a,query.occurrence_b} <= known: raise ValueError("Connection query contains an unknown physical occurrence")
            if query.frame_id not in frames: raise ValueError("Requested frame is not an unambiguous current scene world/occurrence frame")
        placements = {p.occurrence_id:p for p in self.scene.request.placements}
        sources = {s.source_id:s for s in self.context.sources}
        references = {r.record_id:r for r in self.context.dependencies}
        records = {self.scene.record_id:self.scene.as_reference()}
        mating, identification, locations = _owners(self)
        for result in (mating,identification):
            if result is None: continue
            _bind(records,result.record_id,result.as_reference(),"connection owner result")
            feature = result.request.features
            if feature.request.catalog.as_reference() != self.scene.request.catalog.as_reference():
                raise ValueError("Connection owner geometry refers to another scene catalogue")
            if feature.request.engine != self.scene.request.engine.geometry:
                raise ValueError("Connection geometry engine differs from the scene's stored topology/feature engine")
            for placement in feature.request.placements:
                if placements.get(placement.occurrence_id) != placement: raise ValueError("Connection geometry placement is absent/stale in scene")
            for context in (result.request.context, result.request.metadata.request.current_context, feature.request.catalog.request.current_context):
                if context:
                    for source in context.sources:
                        if sources.get(source.source_id) != source: raise ValueError("Connection owner uses a stale source")
                    for ref in context.dependencies:
                        _bind(references,ref.record_id,ref,"connection owner evidence")
        if mating and identification and (mating.request.features.as_reference() != identification.request.features.as_reference() or
                mating.request.metadata.as_reference() != identification.request.metadata.as_reference()):
            raise ValueError("Connection owners require the same current feature and metadata snapshots")
        if locations: _bind(records,locations.record_id,locations.as_reference(),"connection owner result")
        for ref in self.context.dependencies:
            if ref.record_id in records and records[ref.record_id] != ref: raise ValueError("Current connection owner reference is stale")
        unique((o.record_id for o in self.reviewed_joining),"reviewed joining overlays")
        for overlay in self.reviewed_joining:
            if not set(overlay.occurrence_ids) <= known: raise ValueError("Joining overlay refers to unknown occurrences")
            _same_context_inputs(overlay.declaration.context,self.context)
            for ref in (*overlay.declaration.original_records,*overlay.review.evidence):
                if references.get(ref.record_id) != ref: raise ValueError("Reviewed joining source evidence is absent/stale")
            if overlay.declaration.verification_report and references.get(overlay.declaration.verification_report.record_id) != overlay.declaration.verification_report:
                raise ValueError("Joining verification report is absent/stale")
        if len(self.queries)+len(self.reviewed_joining)>self.max_records: raise ValueError("Connection request record budget exceeded")
        return self


class NativeMatch(ContractModel):
    original: mating_owner.DeclaredConnection
    relevance: Literal["contains_both", "partially_resolved"]
    authority: Literal["source_declared_membership_not_confirmed_pair_joint"] = "source_declared_membership_not_confirmed_pair_joint"


class FrameProjection(ContractModel):
    occurrence_id: Identifier
    definition_id: Identifier | None
    requested_frame_id: Identifier
    requested_geometry_pose: RigidPose | None
    original_world_geometry_pose: RigidPose | None
    issues: tuple[Text, ...]


class ProjectedAxis(ContractModel):
    fastener_occurrence_id: Identifier
    feature_id: Identifier
    frame_id: Identifier
    origin_mm: location_owner.Vector
    direction: location_owner.Vector
    original: location_owner.AxisAlternative
    authority: Literal["coordinate_projection_not_selected_insertion_axis"] = "coordinate_projection_not_selected_insertion_axis"


class FieldAvailability(ContractModel):
    field: FieldName
    status: Literal["reported","partial","unavailable","not_supplied","not_requested","not_evaluated"]
    issues: tuple[Text, ...]


class ConnectionFinding(ContractModel):
    kind: Literal["conflict", "uncertainty", "coverage"]
    occurrence_ids: tuple[Identifier, ...]
    evidence: tuple[RecordReference, ...]
    detail: Text
    disposition: Literal["retained_without_resolution"] = "retained_without_resolution"


class ConnectionAnswer(ContractModel):
    query: ConnectionQuery
    status: Literal["answered","budget_exhausted"]
    pair_assessment: mating_owner.PairAssessment | None
    geometric_connections: tuple[mating_owner.GeometricConnection, ...]
    native_connections: tuple[NativeMatch, ...]
    endpoint_fasteners: tuple[identification_owner.OccurrenceFasteners, ...]
    endpoint_locations: tuple[location_owner.FastenerLocation, ...]
    associated_fasteners: tuple[location_owner.FastenerLocation, ...]
    joining_overlays: tuple[ReviewedJoiningOverlay, ...]
    frames: tuple[FrameProjection, ...]
    axes: tuple[ProjectedAxis, ...]
    fields: tuple[FieldAvailability, ...]
    findings: tuple[ConnectionFinding, ...]
    issues: tuple[Text, ...]
    authority: Literal["retrieved_evidence_not_confirmed_connection_or_feasibility"] = "retrieved_evidence_not_confirmed_connection_or_feasibility"


class OwnerCoverage(ContractModel):
    owner: Literal["mating","identification","locations"]
    result: RecordReference | None
    coverage_json: Text | None
    limitations: tuple[Text, ...]


class QueryCoverage(ContractModel):
    requested_queries: PositiveInteger
    evaluated_queries: NonnegativeInteger
    unvisited_query_ids: tuple[Identifier, ...]
    max_evaluations: PositiveInteger
    budget_exhausted: bool
    complete_connection_recovery: Literal[False] = False


IDENTITY = (1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.)


def _inverse(matrix):
    rotation = [matrix[4*j+i] for i in range(3) for j in range(3)]
    translation = [-fsum(rotation[3*i+j]*matrix[4*j+3] for j in range(3)) for i in range(3)]
    return tuple(x for i in range(3) for x in (*rotation[3*i:3*i+3],translation[i]))+(0.,0.,0.,1.)


def _product(a,b):
    return tuple(fsum(a[4*r+k]*b[4*k+c] for k in range(4)) for r in range(4) for c in range(4))


def _point(matrix,values,direction=False):
    return tuple(fsum([matrix[4*i+k]*values[k] for k in range(3)]+([] if direction else [matrix[4*i+3]])) for i in range(3))


def _frame_projection(query,occurrences,frame):
    result=[]
    for key in (query.occurrence_a,query.occurrence_b):
        item=occurrences[key];world=item.world_geometry_pose;projected=None;issues=[]
        if world:
            try: projected=RigidPose(parent_frame_id=query.frame_id,child_frame_id=world.child_frame_id,matrix=_product(frame,world.matrix))
            except (ValueError,OverflowError) as exc: issues.append("Requested-frame geometry projection unavailable: "+str(exc))
        else: issues.append("Source geometry-to-world frame unresolved")
        result.append(FrameProjection(occurrence_id=key,definition_id=item.original.definition_id,requested_frame_id=query.frame_id,
            requested_geometry_pose=projected,original_world_geometry_pose=world,issues=tuple(issues)))
    return tuple(result)


def _derive(request):
    mating,identification,locations=_owners(request)
    occurrences={o.original.occurrence_id:o for o in request.scene.occurrences}
    frames=_frames(request.scene)
    assessed={frozenset(p.occurrence_ids):p for p in mating.kernel.pairs} if mating else {}
    geometric={}
    if mating:
        for record in mating.mating.geometric_connections: geometric.setdefault(frozenset(record.occurrence_ids),[]).append(record)
    fasteners={f.occurrence_id:f for f in identification.fasteners.occurrences} if identification else {}
    limit=_query_limit(request.settings);answers=[];emitted=0
    for index,query in enumerate(request.queries):
        pair=frozenset((query.occurrence_a,query.occurrence_b));fields=[];issues=[];findings=[]
        if index>=limit:
            fields=tuple(FieldAvailability(field=f,status="not_evaluated" if f in query.fields else "not_requested",issues=("Query evaluation budget exhausted",) if f in query.fields else ()) for f in ("geometry","native","fasteners","locations","joining"))
            answers.append(ConnectionAnswer(query=query,status="budget_exhausted",pair_assessment=None,geometric_connections=(),native_connections=(),endpoint_fasteners=(),
                endpoint_locations=(),associated_fasteners=(),joining_overlays=(),frames=(),axes=(),fields=fields,findings=(),issues=("Query evaluation budget exhausted; no pair analysis requested",)))
            continue
        world_from_frame=frames[query.frame_id]
        transform=_inverse(world_from_frame.matrix) if world_from_frame else IDENTITY
        projected=_frame_projection(query,occurrences,transform)
        pair_record=assessed.get(pair) if "geometry" in query.fields else None
        connections=tuple(geometric.get(pair,())) if "geometry" in query.fields else ()
        native=[]
        if mating and "native" in query.fields:
            for declaration in mating.mating.declared_connections:
                known={p.occurrence_id for p in declaration.participants if p.occurrence_id}
                unresolved=any(p.occurrence_id is None for p in declaration.participants)
                relevance="contains_both" if pair<=known else "partially_resolved" if pair & known and unresolved else None
                if relevance:
                    native.append(NativeMatch(original=declaration,relevance=relevance))
                    if declaration.health=="broken": findings.append(ConnectionFinding(kind="conflict",occurrence_ids=tuple(k for k in (query.occurrence_a,query.occurrence_b) if k in known),
                        evidence=(declaration.as_reference(),),detail="Source reports a broken native constraint; retrieval does not resolve it"))
                    for detail in declaration.issues: findings.append(ConnectionFinding(kind="uncertainty",occurrence_ids=tuple(k for k in (query.occurrence_a,query.occurrence_b) if k in known),evidence=(declaration.as_reference(),),detail=detail))
        endpoint=tuple(fasteners[key] for key in (query.occurrence_a,query.occurrence_b) if key in fasteners) if "fasteners" in query.fields else ()
        endpoint_locations=tuple(row for row in locations.locations.occurrences if row.occurrence_id in pair) if locations and "locations" in query.fields else ()
        associated=[];axes=[];axis_projection_issues=[]
        if locations and "locations" in query.fields:
            for location in locations.locations.occurrences:
                counterpart_ids={c.occurrence_id for c in location.counterparts}
                relevant=(pair-{location.occurrence_id}<=counterpart_ids) if location.occurrence_id in pair else pair<=counterpart_ids
                if relevant: associated.append(location)
                # A known endpoint's location is useful even when no association
                # was found. Keep that evidence separate from pair membership.
                if not relevant and location.occurrence_id not in pair: continue
                for axis in location.axes:
                    if axis.world:
                        try:
                            axes.append(ProjectedAxis(fastener_occurrence_id=location.occurrence_id,feature_id=axis.feature_id,frame_id=query.frame_id,
                                origin_mm=_point(transform,axis.world.origin_mm),direction=_point(transform,axis.world.direction,True),original=axis))
                        except (ValueError,OverflowError) as exc: axis_projection_issues.append("Fastener axis projection unavailable: "+str(exc))
                for detail in (*location.ambiguities,*location.issues): findings.append(ConnectionFinding(kind="uncertainty",occurrence_ids=(location.occurrence_id,),evidence=(location.as_reference(),),detail=detail))
        overlays=tuple(o for o in request.reviewed_joining if pair<=set(o.occurrence_ids)) if "joining" in query.fields else ()
        for item in endpoint:
            for detail in (*item.ambiguities,*item.issues): findings.append(ConnectionFinding(kind="uncertainty",occurrence_ids=(item.occurrence_id,),evidence=(item.as_reference(),),detail=detail))
        for name in ("geometry","native","fasteners","locations","joining"):
            detail=[];status="reported"
            if name not in query.fields: status="not_requested"
            elif name=="geometry":
                if not mating: status="not_supplied";detail.append("Mating owner result not supplied")
                elif pair_record is None:
                    scope=set(mating.mating.coverage.occurrence_scope)
                    status="unavailable";detail.append("Pair outside supplied geometric scope" if not pair<=scope else "Pair not visited within the mating owner's bounded work")
                elif pair_record.status not in {"assessed","screened_out"}:
                    status="partial";detail.extend(pair_record.issues or ("Mating pair status: "+pair_record.status,))
                if not connections: detail.append("No geometric connection records in supplied checked scope; this does not establish no connection")
                for frame in projected:
                    if frame.issues: status="partial" if status=="reported" else status;detail.extend(frame.issues)
            elif name=="native":
                if not mating: status="not_supplied";detail.append("Native mate owner result not supplied")
                elif not native: status="partial";detail.append("No resolved native declaration for this pair; absent/unmapped/export-lost declarations remain possible")
                elif any(n.relevance!="contains_both" or n.original.issues or n.original.suppression!="active" or n.original.health!="constrained" for n in native):
                    status="partial";detail.append("Native participants, suppression, health or constraint details remain unresolved")
            elif name=="fasteners":
                if not identification: status="not_supplied";detail.append("Fastener identification owner result not supplied")
                elif len(endpoint)!=2 or any(f.status!="candidate" for f in endpoint): status="partial";detail.append("Endpoint hardware identification is missing, ambiguous or unclassified in supplied scope")
            elif name=="locations":
                if not locations: status="not_supplied";detail.append("Fastener location owner result not supplied")
                elif not associated: status="partial";detail.append("No supplied candidate hardware association contains both endpoints; not proof of no fastener")
                elif any(not f.coverage.association_evaluated or f.coverage.unvisited_pairs or f.coverage.unchecked_face_pairs_in_visited_pairs or f.ambiguities for f in associated):
                    status="partial";detail.append("Candidate hardware association retains bounded/unassessed work or ambiguity")
                if any(axis.world is None for f in (*endpoint_locations,*associated) for axis in f.axes): status="partial";detail.append("Some retained axis alternatives lack world coordinates")
                if axis_projection_issues: status="partial";detail.extend(axis_projection_issues)
            elif name=="joining" and not overlays:
                status="not_supplied";detail.append("No separately reviewed joining-owner declaration supplied for this pair; generation is not invoked")
            fields.append(FieldAvailability(field=name,status=status,issues=tuple(detail)))
            issues.extend(detail)
        if pair_record and pair_record.status in {"intersecting","failed","partial","unavailable"}:
            findings.append(ConnectionFinding(kind="coverage",occurrence_ids=pair_record.occurrence_ids,evidence=(mating.as_reference(),),detail="Original bounded mating pair status: "+pair_record.status))
        answer=ConnectionAnswer(query=query,status="answered",pair_assessment=pair_record,geometric_connections=connections,native_connections=tuple(native),
            endpoint_fasteners=endpoint,endpoint_locations=endpoint_locations,associated_fasteners=tuple(associated),joining_overlays=overlays,frames=projected,axes=tuple(axes),fields=tuple(fields),findings=tuple(findings),issues=tuple(dict.fromkeys(issues)))
        emitted+=1+len(connections)+len(native)+len(endpoint)+len(endpoint_locations)+len(associated)+len(overlays)+len(axes)+len(findings)
        if emitted>request.max_records: raise ValueError("Connection result record budget exceeded; no silent evidence truncation")
        answers.append(answer)
    owner_coverage=[]
    for name,result,data in (("mating",mating,mating.mating if mating else None),("identification",identification,identification.fasteners if identification else None),("locations",locations,locations.locations if locations else None)):
        owner_coverage.append(OwnerCoverage(owner=name,result=result.as_reference() if result else None,coverage_json=_encoded(data.coverage) if data else None,
            limitations=data.limitations if data else ("Owner result not supplied",)))
    unassigned=tuple(d for d in mating.mating.declared_connections if any(p.occurrence_id is None for p in d.participants)) if mating else ()
    discrepancies={}
    for parent in (mating,identification):
        if parent:
            for d in parent.request.metadata.metadata.discrepancies: discrepancies[d.fingerprint()]=d
    coverage=QueryCoverage(requested_queries=len(request.queries),evaluated_queries=min(limit,len(request.queries)),
        unvisited_query_ids=tuple(q.query_id for q in request.queries[limit:]),max_evaluations=limit,budget_exhausted=len(request.queries)>limit)
    return tuple(answers),coverage,tuple(owner_coverage),unassigned,tuple(discrepancies.values())


LIMITATIONS=(
    "Retrieval only: no CAD import, recognition, mate discovery, joining generation, hardware allocation or physical validation.",
    "No matching record means none in supplied checked scope, never no connection or no hardware. Source and query coverage remain separate.",
    "Requested A/B order is retained separately from original participant, face, feature and evidence ordering. Face IDs require occurrence and definition context.",
    "Original evidence keeps its original coordinate frames. Projected poses/axes use the explicitly requested scene frame in mm and do not select insertion directions.",
    "Native declarations, geometry-inferred candidates and separately reviewed joining evidence retain distinct authority; no source winner or manufacturing-feasibility claim.",
    "Recorded engineering review is not physical validation, instruction approval or release authorization.",
)


class ConnectionResult(ConnectionRecord):
    implementation_revision: Literal["wi-assembly-connection-query-1"] = IMPLEMENTATION_REVISION
    request: ConnectionRequest
    answers: tuple[ConnectionAnswer, ...]
    coverage: QueryCoverage
    owner_coverage: tuple[OwnerCoverage, ...]
    unassigned_native: tuple[mating_owner.DeclaredConnection, ...]
    source_discrepancies: tuple[metadata_owner.SuppliedDiscrepancy, ...]
    limitations: tuple[Text, ...] = LIMITATIONS
    authority: Literal["retrieval_result_not_accepted_joint_or_plan"] = "retrieval_result_not_accepted_joint_or_plan"

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id!=self.request.record_id+":connections" or self.revision!=self.request.revision: raise ValueError("Connection result identity differs from request")
        actual=(self.answers,self.coverage,self.owner_coverage,self.unassigned_native,self.source_discrepancies)
        if actual!=_derive(self.request) or self.limitations!=LIMITATIONS: raise ValueError("Connection snapshot differs from supplied evidence, scope, frames or budget")
        return self


def query_connections(request: ConnectionRequest) -> ConnectionResult:
    request=ConnectionRequest.model_validate(request)
    if request.owner_sha256!=owner_stamp(): raise ValueError("Connection query owner implementation is stale")
    answers,coverage,owners,unassigned,discrepancies=_derive(request)
    return ConnectionResult(record_id=request.record_id+":connections",revision=request.revision,request=request,answers=answers,coverage=coverage,
        owner_coverage=owners,unassigned_native=unassigned,source_discrepancies=discrepancies)


def reload_connections(serialized: str | bytes,current_request: ConnectionRequest) -> ConnectionResult:
    result=ConnectionResult.model_validate_json(serialized)
    if result.request.as_reference()!=current_request.as_reference(): raise ValueError("Stale connection sources/owners/settings/frames/query snapshot")
    rebuilt=query_connections(current_request)
    if result.as_reference()!=rebuilt.as_reference(): raise ValueError("Connection report differs from current evidence retrieval")
    return rebuilt


def owner_payload(result: ConnectionResult,current_request: ConnectionRequest) -> plan.OwnerPayload:
    result=reload_connections(result.model_dump_json(),current_request)
    return plan.OwnerPayload(record_id=result.record_id+":payload",revision=result.revision,owner_schema=result.schema_version,data_json=_encoded(result),
        evidence=(result.as_reference(),result.request.scene.as_reference(),*(o.result for o in result.owner_coverage if o.result)))


def bind_connection_query(provider: Callable[[cad_entry.CadInvocation],ConnectionRequest]) -> cad_entry.CadOwnerBinding:
    def run(invocation):
        call=invocation.call
        if (call.owner_id,call.stage_id,call.operation)!=(OWNER_ID,"connections","prepare"):
            raise ValueError("Assembly connection query owns only connections preparation")
        request=ConnectionRequest.model_validate(provider(invocation))
        request.context.assert_current(call.context)
        if request.settings!=call.settings: raise ValueError("Connection provider substituted effective settings")
        parent=next((d for d in call.dependencies if d.owner_id=="wi_scene"),None)
        payloads=[p for p in parent.payloads if p.owner_schema=="planning-scene/1"] if parent else []
        if len(payloads)!=1 or scene_owner.SceneResult.model_validate_json(payloads[0].data_json).as_reference()!=request.scene.as_reference():
            raise ValueError("Connection request must retain the exact current scene-owner payload")
        if parent.scene!=request.scene.model or (call.planning_model is not None and call.planning_model!=request.scene.model):
            raise ValueError("Connection provider substituted the prepared source model")
        result=query_connections(request)
        outcome="budget_limited" if result.coverage.budget_exhausted else "succeeded"
        findings=() if outcome=="succeeded" else (plan.WorkflowIssue(code="connection_query_budget",owner_id=OWNER_ID,stage="connections",
            message="Connection query budget exhausted; unevaluated requests and original owner coverage retained",blocking=True),)
        return cad_entry.CadOwnerResponse(cad_entry.CadOwnerResult(record_id="connection-owner:"+call.record_id,revision=IMPLEMENTATION_REVISION,
            owner_id=OWNER_ID,stage_id="connections",call=call.as_reference(),context=call.context,outcome=outcome,payloads=(owner_payload(result,request),),findings=findings))
    return cad_entry.CadOwnerBinding(IMPLEMENTATION_REVISION,run)
