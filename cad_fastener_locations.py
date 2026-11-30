"""5. Fastener locations and associations: placements and evidenced candidate membership.

Consumes the existing identification and mating owners; never discovers a second
set of mates or promotes location/contact into installed fastening or ownership.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

import cad_assembly_structure as structure
import cad_fastener_recognition as identification
import cad_feature_recognition as features
import cad_mating_analysis as mating
from work_instruction.assembly_contracts import RecordReference, RigidPose, VersionedRecord
from work_instruction.contract_core import ContractModel, FiniteNumber, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "5. Fastener locations and associations"
OWNER_ID = "cad_task_fastener_locations"
IMPLEMENTATION_REVISION = "wi-cad-fastener-locations-1"
Vector = Annotated[tuple[FiniteNumber, ...], Field(min_length=3, max_length=3)]


class LocationRecord(VersionedRecord):
    schema_version: Literal["cad-fastener-locations/1"] = "cad-fastener-locations/1"


class LocationSettings(ContractModel):
    policy: Literal["current-mating-membership/1"] = "current-mating-membership/1"
    max_occurrences_evaluated: NonnegativeInteger = 100000
    max_records: PositiveInteger = 200000


def owner_stamp() -> str:
    return sha256(Path(__file__).read_bytes()).hexdigest()


class LocationRequest(LocationRecord):
    identification: identification.FastenerResult
    mating: mating.MatingResult
    owner_sha256: Sha256
    settings: LocationSettings = Field(default_factory=LocationSettings)
    # None preserves the identification owner's complete selected inventory.
    occurrence_ids: tuple[Identifier, ...] | None = None

    @model_validator(mode="after")
    def parents_agree(self) -> Self:
        left, right = self.identification.request, self.mating.request
        if left.features.as_reference() != right.features.as_reference():
            raise ValueError("Location parents must bind the exact same feature/catalogue/structure result")
        if left.metadata.as_reference() != right.metadata.as_reference():
            raise ValueError("Location parents must bind the exact same metadata result")
        sources, references = {}, {}
        for context in (left.context, right.context, left.features.request.catalog.request.current_context, left.metadata.request.current_context):
            if context:
                for source in context.sources:
                    if source.source_id in sources and sources[source.source_id] != source:
                        raise ValueError("Contradictory current parent source binding")
                    sources[source.source_id] = source
                for ref in context.dependencies:
                    if ref.record_id in references and references[ref.record_id] != ref:
                        raise ValueError("Contradictory current parent evidence binding")
                    references[ref.record_id] = ref
        ids = {o.occurrence_id for o in self.identification.fasteners.occurrences}
        if self.occurrence_ids is not None:
            unique(self.occurrence_ids, "fastener location scope")
            if not set(self.occurrence_ids) <= ids:
                raise ValueError("Location scope must be retained by current identification")
        return self


class Placement(ContractModel):
    source_local_pose: RigidPose | None
    world_occurrence_pose: RigidPose | None
    geometry_mapping: features.GeometryPlacement | None
    world_geometry_pose: RigidPose | None
    interpretation: Literal["source_frame_origins_and_rotations_not_hardware_centres_or_insertion_poses"] = "source_frame_origins_and_rotations_not_hardware_centres_or_insertion_poses"


class AxisCoordinates(ContractModel):
    frame_id: Identifier
    origin_mm: Vector
    direction: Vector


class AxisAlternative(ContractModel):
    feature_id: Identifier
    feature_kind: Text
    face_ids: tuple[Identifier, ...]
    geometry_local: AxisCoordinates
    occurrence_local: AxisCoordinates | None
    world: AxisCoordinates | None
    axis_role: Literal["recognized_hole_axis", "recognized_external_cylinder_axis"]
    interpretation: Literal["feature_axis_not_selected_fastening_or_insertion_direction"] = "feature_axis_not_selected_fastening_or_insertion_direction"


class HoleCandidate(ContractModel):
    counterpart_occurrence_id: Identifier
    feature_id: Identifier
    matched_face_ids: tuple[Identifier, ...]
    supporting_connections: tuple[RecordReference, ...]
    relation: Literal["opposed_coaxial_candidate", "coaxial_alignment_only", "nearby_hole_boundary_only"]
    engagement: Literal["not_established"] = "not_established"


class CounterpartAssociation(ContractModel):
    occurrence_id: Identifier
    configuration_state: Literal["active", "suppressed", "unresolved"]
    geometric_connections: tuple[RecordReference, ...]
    declared_connections: tuple[RecordReference, ...]
    candidate_holes: tuple[HoleCandidate, ...]
    boundary_contact_connections: tuple[RecordReference, ...]
    bases: tuple[Text, ...]
    ownership: Literal["candidate_member_not_allocated_or_confirmed_retained_part"] = "candidate_member_not_allocated_or_confirmed_retained_part"


class ContactEdge(ContractModel):
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=2, max_length=2)]
    connections: tuple[RecordReference, ...]
    basis: Literal["trimmed_boundaries_within_parent_contact_tolerance"] = "trimmed_boundaries_within_parent_contact_tolerance"


class ContactStack(ContractModel):
    candidate_member_ids: tuple[Identifier, ...]
    contact_edges: tuple[ContactEdge, ...]
    # No ordering or clamping can be established by contact adjacency alone.
    ordered_member_ids: None = None
    retained_part_ids: None = None
    interpretation: Literal["candidate_membership_graph_not_confirmed_stack_or_joint"] = "candidate_membership_graph_not_confirmed_stack_or_joint"


class OccurrenceCoverage(ContractModel):
    total_other_occurrences: NonnegativeInteger
    geometry_in_scope: bool
    counterparts_in_mating_scope: NonnegativeInteger
    counterparts_outside_mating_scope: NonnegativeInteger
    visited_pairs: NonnegativeInteger
    unvisited_pairs: NonnegativeInteger
    pair_status_counts: dict[Text, NonnegativeInteger]
    evaluated_face_pairs: NonnegativeInteger
    unchecked_face_pairs_in_visited_pairs: NonnegativeInteger
    native_declarations: NonnegativeInteger
    association_evaluated: bool


class FastenerLocation(LocationRecord):
    request: RecordReference
    occurrence_id: Identifier
    identification: identification.OccurrenceFasteners
    status: Literal["associated_candidates", "no_association_in_checked_scope", "not_identified_as_hardware", "unassessed"]
    placement: Placement
    axes: tuple[AxisAlternative, ...]
    counterparts: tuple[CounterpartAssociation, ...]
    native_connections: tuple[RecordReference, ...]
    contact_stack: ContactStack
    coverage: OccurrenceCoverage
    ambiguities: tuple[Text, ...]
    issues: tuple[Text, ...]
    installed_engagement: Literal["not_established"] = "not_established"
    assembly_direction: Literal["not_inferred"] = "not_inferred"
    torque: Literal["not_inferred"] = "not_inferred"


class LocationCoverage(ContractModel):
    selected_occurrences: NonnegativeInteger
    evaluated_hardware_occurrences: NonnegativeInteger
    unassessed_occurrences: NonnegativeInteger
    not_identified_occurrences: NonnegativeInteger
    associated_occurrences: NonnegativeInteger
    budget_exhausted: bool
    identification: identification.FastenerCoverage
    mating: mating.MatingCoverage
    unassigned_native_connections: tuple[RecordReference, ...]
    complete_fastener_association: Literal[False] = False


LIMITATIONS = (
    "Original occurrence poses and explicit geometry mappings are retained separately. Frame origins are not centres, insertion points or engagement locations.",
    "Axes are recognized feature alternatives, not a selected fastening axis or assembly direction. Missing mapping/world pose leaves corresponding coordinates unknown.",
    "Only the current mating owner's bounded observations and declarations are associated; no second mate-discovery algorithm or unchecked negative conclusion.",
    "Coaxial supporting surfaces, nearby holes and boundary proximity remain distinct. Contact-tolerance membership does not establish contact area, thread engagement or installed hardware.",
    "Contact stack is a candidate membership graph with directly evidenced edges. Order, clamped/retained parts, joint ownership and exclusive hardware allocation remain unknown.",
    "Native multi-part constraints, suppression, broken/unmapped participants and missing semantics remain source declarations, not physical fastening proof.",
    "No torque, tightening, assembly direction, insertion depth, joining method, fit approval or manufacturing/execution authorization is inferred.",
)


class LocationData(ContractModel):
    occurrences: tuple[FastenerLocation, ...]
    coverage: LocationCoverage
    limitations: tuple[Text, ...] = LIMITATIONS


def _placement(occurrence, mapping):
    world = occurrence.world_transform
    geometry = None
    if world is not None and mapping is not None:
        local = mapping.occurrence_from_geometry
        geometry = RigidPose(parent_frame_id=world.parent_frame_id, child_frame_id=local.child_frame_id,
            matrix=structure._product(world.matrix, local.matrix))
    return Placement(source_local_pose=occurrence.source_local_transform, world_occurrence_pose=world,
        geometry_mapping=mapping, world_geometry_pose=geometry)


def _axis_coordinates(axis, pose):
    if pose is None:
        return None
    return AxisCoordinates(frame_id=pose.parent_frame_id, origin_mm=features._point(pose.matrix, axis.origin_mm),
        direction=features._point(pose.matrix, axis.direction, direction=True))


def _axis_templates(definition):
    # Resolve each recognized feature explicitly; do not choose a first cylinder.
    result = []
    if definition is None:
        return ()
    for feature in definition.features:
        if feature.status != "recognized" or not (feature.family == "hole" or feature.kind == "external_cylinder"):
            continue
        raw = features._json(feature.observations_json)
        origin, direction = raw.get("axis_origin_mm"), raw.get("axis_direction")
        # A hex-head direction without a supported origin is not an axis record.
        if origin is None or direction is None:
            continue
        result.append((feature, AxisCoordinates(frame_id=feature.local_frame_id, origin_mm=tuple(origin), direction=tuple(direction))))
    return tuple(result)


def _axes(templates, placement):
    mapping = placement.geometry_mapping
    return tuple(AxisAlternative(feature_id=f.feature_id, feature_kind=f.kind, face_ids=f.face_ids,
        geometry_local=a, occurrence_local=_axis_coordinates(a, mapping.occurrence_from_geometry if mapping else None),
        world=_axis_coordinates(a, placement.world_geometry_pose),
        axis_role="recognized_hole_axis" if f.family == "hole" else "recognized_external_cylinder_axis") for f,a in templates)


def _derive(request):
    fasteners = {o.occurrence_id:o for o in request.identification.fasteners.occurrences}
    scope = tuple(sorted(request.occurrence_ids if request.occurrence_ids is not None else fasteners))
    feature_result = request.identification.request.features
    occurrences = {o.occurrence.occurrence_id:o.occurrence for o in feature_result.request.catalog.catalog.occurrences}
    definitions = {d.definition_id:d for d in feature_result.features.definitions}
    placements = {p.occurrence_id:p for p in feature_result.request.placements}
    templates = {d:_axis_templates(definitions.get(d)) for d in {occurrences[i].definition_id for i in scope}}
    holes = defaultdict(list)
    for definition in definitions.values():
        for feature in definition.features:
            if feature.family == "hole" and feature.status == "recognized":
                for face in feature.face_ids:
                    holes[(definition.definition_id, face)].append(feature)
    geometric, native, pairs = defaultdict(list), defaultdict(list), defaultdict(list)
    contact_pairs = defaultdict(list)
    for c in request.mating.mating.geometric_connections:
        for oid in c.occurrence_ids:
            geometric[oid].append(c)
        # Use actual trimmed-boundary measurement, not supporting-plane or axis proximity.
        distance = next((m.value for m in c.observation.measurements if m.path == "surface_distance" and m.unit == "mm"), None)
        if "boundary_proximity" in c.observation.relations and distance is not None and distance <= request.mating.request.settings.contact_tolerance_mm:
            contact_pairs[tuple(c.occurrence_ids)].append(c)
    for c in request.mating.mating.declared_connections:
        for oid in sorted({p.occurrence_id for p in c.participants if p.occurrence_id is not None}):
            native[oid].append(c)
    for pair in request.mating.kernel.pairs:
        for oid in pair.occurrence_ids:
            pairs[oid].append(pair)
    mating_scope = set(request.mating.mating.coverage.occurrence_scope)
    ref = request.as_reference()
    rows, evaluated, budget_exhausted, assigned_native = [], 0, False, set()
    for oid in scope:
        occurrence, identified = occurrences[oid], fasteners[oid]
        placement = _placement(occurrence, placements.get(oid))
        ambiguities = list(identified.ambiguities)
        issues = list(identified.issues)
        active = identified.configuration_state == "active"
        has_candidates = bool(identified.candidates)
        eligible = active and identified.status != "unassessed" and has_candidates
        assess = eligible and evaluated < request.settings.max_occurrences_evaluated
        if eligible and not assess:
            budget_exhausted = True
            issues.append("Fastener association occurrence budget exhausted")
        if not eligible:
            issues.append("Identification/configuration does not authorize hardware association")
        axes = _axes(templates.get(occurrence.definition_id, ()), placement) if assess else ()
        if assess:
            evaluated += 1
            if not axes:
                issues.append("No recognized feature axis; supplied occurrence pose remains separate")
            if not placement.world_geometry_pose:
                issues.append("World geometry coordinates unavailable without both explicit mapping and world occurrence pose")
        own_connections = geometric[oid] if assess else ()
        own_native = native[oid] if assess else ()
        counterpart_geo, counterpart_native = defaultdict(list), defaultdict(list)
        for c in own_connections:
            counterpart_geo[next(i for i in c.occurrence_ids if i != oid)].append(c)
        for c in own_native:
            assigned_native.add(c.record_id)
            for other in sorted({p.occurrence_id for p in c.participants if p.occurrence_id is not None and p.occurrence_id != oid}):
                counterpart_native[other].append(c)
            if any(p.occurrence_id is None for p in c.participants):
                ambiguities.append("Native declaration retains unmapped participants: " + c.record_id)
            if c.suppression != "active" or c.health != "constrained":
                ambiguities.append("Native suppression/health is unresolved or non-active: " + c.record_id)
        counterparts = []
        for other in sorted(set(counterpart_geo) | set(counterpart_native)):
            connections = counterpart_geo[other]
            other_occurrence = occurrences[other]
            hole_groups = defaultdict(list)
            for c in connections:
                own_index = c.occurrence_ids.index(oid)
                other_index = 1-own_index
                # A plane near a hole rim is not an axis-aligned mating-hole finding.
                for feature in holes.get((other_occurrence.definition_id, c.face_ids[other_index]), ()):
                    hole_groups[feature.feature_id].append((feature,c,own_index,other_index))
            candidates = []
            for feature_id, group in sorted(hole_groups.items()):
                strength = "nearby_hole_boundary_only"
                if any(c.observation.surface_types == ("CYLINDER", "CYLINDER") and "opposed_coaxial_candidate" in c.observation.relations for _,c,_,_ in group):
                    strength = "opposed_coaxial_candidate"
                elif any(c.observation.surface_types == ("CYLINDER", "CYLINDER") and "coaxial_axes" in c.observation.relations for _,c,_,_ in group):
                    strength = "coaxial_alignment_only"
                candidates.append(HoleCandidate(counterpart_occurrence_id=other, feature_id=feature_id,
                    matched_face_ids=tuple(sorted({c.face_ids[j] for _,c,_,j in group})),
                    supporting_connections=tuple(c.as_reference() for _,c,_,_ in group), relation=strength))
            contacts = tuple(c.as_reference() for c in contact_pairs.get(tuple(sorted((oid,other))), ()))
            bases = []
            if connections: bases.append("observed_nearby_boundaries")
            if candidates: bases.append("recognized_hole_boundary_candidate")
            if contacts: bases.append("boundary_contact_within_parent_tolerance")
            if counterpart_native[other]: bases.append("retained_native_participant_association")
            counterparts.append(CounterpartAssociation(occurrence_id=other, configuration_state=other_occurrence.effective_configuration_state,
                geometric_connections=tuple(c.as_reference() for c in connections),
                declared_connections=tuple(c.as_reference() for c in counterpart_native[other]),
                candidate_holes=tuple(candidates), boundary_contact_connections=contacts, bases=tuple(bases)))
        members = {oid, *(c.occurrence_id for c in counterparts)} if assess else set()
        edges = tuple(ContactEdge(occurrence_ids=pair, connections=tuple(c.as_reference() for c in connections))
            for pair,connections in sorted(contact_pairs.items()) if set(pair) <= members)
        if counterparts:
            ambiguities.append("Candidate membership does not establish installed engagement, retained parts or joint ownership")
        if len(counterparts) > 1:
            ambiguities.append("Multiple counterpart associations preserved; no exclusive allocation or stack order selected")
        if len(axes) > 1:
            ambiguities.append("Multiple feature axes retained; no unique fastening axis selected")
        in_scope = oid in mating_scope
        other_count = len(mating_scope)-1 if in_scope else 0
        visited = pairs[oid]
        coverage = OccurrenceCoverage(total_other_occurrences=len(occurrences)-1, geometry_in_scope=in_scope,
            counterparts_in_mating_scope=other_count, counterparts_outside_mating_scope=len(occurrences)-1-other_count,
            visited_pairs=len(visited), unvisited_pairs=other_count-len(visited), pair_status_counts=dict(sorted(Counter(p.status for p in visited).items())),
            evaluated_face_pairs=sum(p.evaluated_face_pairs for p in visited),
            unchecked_face_pairs_in_visited_pairs=sum(p.total_face_pairs-p.evaluated_face_pairs for p in visited),
            native_declarations=len(native[oid]), association_evaluated=assess)
        if not in_scope or coverage.unvisited_pairs or coverage.counterparts_outside_mating_scope or any(p.status != "assessed" for p in visited):
            issues.append("Mating evidence is scoped, partial, unavailable or screened; absent associations are not negative connection evidence")
        if not active or identified.status == "unassessed" or (eligible and not assess):
            status = "unassessed"
        elif not has_candidates:
            status = "not_identified_as_hardware"
        else:
            status = "associated_candidates" if counterparts or own_native else "no_association_in_checked_scope"
        rows.append(FastenerLocation(record_id="cad-fastener-location-"+sha256(canonical_json_bytes([ref.model_dump(mode="json"),oid])).hexdigest(),
            revision=request.revision, request=ref, occurrence_id=oid, identification=identified, status=status,
            placement=placement, axes=axes, counterparts=tuple(counterparts), native_connections=tuple(c.as_reference() for c in own_native),
            contact_stack=ContactStack(candidate_member_ids=tuple(sorted(members)),contact_edges=edges),coverage=coverage,
            ambiguities=tuple(dict.fromkeys(ambiguities)),issues=tuple(dict.fromkeys(issues))))
    count = len(rows)+sum(len(r.axes)+len(r.counterparts)+len(r.contact_stack.contact_edges)+sum(len(c.candidate_holes) for c in r.counterparts) for r in rows)
    if count > request.settings.max_records:
        raise ValueError("Fastener location record limit exceeded; no silent truncation")
    coverage = LocationCoverage(selected_occurrences=len(rows), evaluated_hardware_occurrences=evaluated,
        unassessed_occurrences=sum(r.status == "unassessed" for r in rows), not_identified_occurrences=sum(r.status == "not_identified_as_hardware" for r in rows),
        associated_occurrences=sum(r.status == "associated_candidates" for r in rows),budget_exhausted=budget_exhausted,
        identification=request.identification.fasteners.coverage,mating=request.mating.mating.coverage,
        unassigned_native_connections=tuple(c.as_reference() for c in request.mating.mating.declared_connections if c.record_id not in assigned_native))
    return LocationData(occurrences=tuple(rows),coverage=coverage)


class LocationResult(LocationRecord):
    implementation_revision: Literal["wi-cad-fastener-locations-1"] = IMPLEMENTATION_REVISION
    request: LocationRequest
    locations: LocationData

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id != self.request.record_id+":locations" or self.revision != self.request.revision:
            raise ValueError("Location result identity differs from request")
        if canonical_json_bytes(self.locations.model_dump(mode="json")) != canonical_json_bytes(_derive(self.request).model_dump(mode="json")):
            raise ValueError("Location snapshot differs from exact parents, placement, association or coverage")
        return self

    def assert_current(self, request: LocationRequest) -> None:
        if self.request.as_reference() != LocationRequest.model_validate(request).as_reference():
            raise ValueError("Stale location identification/mating/frames/scope/settings/owner")


@dataclass(frozen=True)
class LocationPackage:
    result: LocationResult
    identification: identification.FastenerPackage
    mating: mating.MatingPackage

    def assert_current(self, request: LocationRequest) -> None:
        reload_fastener_locations(self.result.model_dump_json(), request, self.identification, self.mating)


def _parents(request, identification_package, mating_package):
    if owner_stamp() != request.owner_sha256:
        raise ValueError("Fastener location owner code differs from requested version")
    recognized = identification.reload_fastener_identification(identification_package.result.model_dump_json(),
        request.identification.request, identification_package.features, identification_package.metadata)
    if recognized.result.as_reference() != request.identification.as_reference():
        raise ValueError("Location identification package differs from requested result")
    connections = mating.reload_mating_analysis(mating_package.result.model_dump_json(), request.mating.request,
        mating_package.features, mating_package.metadata)
    if connections.result.as_reference() != request.mating.as_reference():
        raise ValueError("Location mating package differs from requested result")
    return recognized, connections


def locate_fasteners(request: LocationRequest, identification_package: identification.FastenerPackage,
                     mating_package: mating.MatingPackage) -> LocationPackage:
    request = LocationRequest.model_validate(request)
    recognized, connections = _parents(request, identification_package, mating_package)
    return LocationPackage(LocationResult(record_id=request.record_id+":locations", revision=request.revision,
        request=request,locations=_derive(request)),recognized,connections)


def reload_fastener_locations(serialized: str | bytes, current_request: LocationRequest,
                             identification_package: identification.FastenerPackage, mating_package: mating.MatingPackage) -> LocationPackage:
    result = LocationResult.model_validate_json(serialized)
    result.assert_current(current_request)
    rebuilt = locate_fasteners(current_request, identification_package, mating_package)
    if rebuilt.result.as_reference() != result.as_reference():
        raise ValueError("Location snapshot differs from current source/kernel parent replay")
    return rebuilt
