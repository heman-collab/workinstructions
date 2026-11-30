"""2. Mating surfaces and constraints: declared constraints and bounded geometric candidates.

Numerical proximity/plane/cylinder checks are adapted from the frozen architecture's
legacy work_instruction/assembly_interfaces.py; its obsolete planner contracts are
not restored. This is the single mating inference owner, not a joint authorizer.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
from math import acos, asin, degrees
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

import cad_assembly_structure as structure
import cad_feature_recognition as features
import cad_format_adapters as adapters
import cad_metadata_pmi as metadata
import universal_cad_interpreter as interpreter
from work_instruction.assembly_contracts import ContractContext, Quantity, RecordReference, RigidPose, VersionedRecord
from work_instruction.contract_core import ContractModel, FiniteNumber, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "2. Mating surfaces and constraints"
OWNER_ID = "cad_task_mates"
IMPLEMENTATION_REVISION = "wi-cad-mating-analysis-1"
Refs = Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class MatingRecord(VersionedRecord):
    schema_version: Literal["cad-mating-analysis/1"] = "cad-mating-analysis/1"


class MatingEngine(ContractModel):
    feature_engine: features.EngineStamp
    owner_sha256: Sha256


def engine_stamp() -> MatingEngine:
    return MatingEngine(feature_engine=features.engine_stamp(), owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest())


class MatingSettings(ContractModel):
    contact_tolerance_mm: Annotated[FiniteNumber, Field(gt=0)]
    proximity_mm: Annotated[FiniteNumber, Field(gt=0)]
    angular_tolerance_deg: Annotated[FiniteNumber, Field(gt=0, lt=10)]
    axis_tolerance_mm: Annotated[FiniteNumber, Field(gt=0)]
    radial_clearance_max_mm: Annotated[FiniteNumber, Field(ge=0)]
    penetration_volume_tolerance_mm3: Annotated[FiniteNumber, Field(ge=0)]
    minimum_overlap_mm: Annotated[FiniteNumber, Field(gt=0)]
    max_instance_pairs: NonnegativeInteger
    max_face_pairs: NonnegativeInteger
    max_records: PositiveInteger = 100000

    @model_validator(mode="after")
    def window(self) -> Self:
        if self.proximity_mm < self.contact_tolerance_mm:
            raise ValueError("Proximity window must include contact tolerance")
        return self


class NativeParticipantBinding(ContractModel):
    declaration: adapters.SourceEntity
    participant: adapters.SourceEntity
    occurrence_id: Identifier
    face_ids: tuple[Identifier, ...] = ()
    evidence: Refs


class NativeQuantity(ContractModel):
    name: Text
    quantity: Quantity


class NativeConstraintDetails(ContractModel):
    declaration: adapters.DeclaredMate
    suppression: Literal["active", "suppressed", "unknown"] = "unknown"
    health: Literal["constrained", "underconstrained", "broken", "unknown"] = "unknown"
    quantities: tuple[NativeQuantity, ...] = ()
    allowed_motion: tuple[Text, ...] | None = None
    restricted_motion: tuple[Text, ...] | None = None
    evidence: Refs
    statement: Text
    basis: Literal["supplied_source_declaration"] = "supplied_source_declaration"


class MatingRequest(MatingRecord):
    features: features.FeatureResult
    metadata: metadata.MetadataResult
    engine: MatingEngine
    settings: MatingSettings
    # None selects the full preserved occurrence inventory; explicit () selects none.
    occurrence_ids: tuple[Identifier, ...] | None = None
    context: ContractContext | None = None
    participant_bindings: tuple[NativeParticipantBinding, ...] = ()
    native_details: tuple[NativeConstraintDetails, ...] = ()

    @model_validator(mode="after")
    def current(self) -> Self:
        adapter = self.features.request.catalog.request.structure.request.adapter
        if self.metadata.request.adapter.as_reference() != adapter.as_reference():
            raise ValueError("Mating metadata must bind the exact feature source adapter")
        retained = self.features.request.catalog.request.metadata
        if retained is not None and retained.as_reference() != self.metadata.as_reference():
            raise ValueError("Mating metadata contradicts the current catalogue metadata")
        if self.engine.feature_engine != self.features.request.engine:
            raise ValueError("Mating engine differs from the feature execution engine")
        occurrences = {o.occurrence.occurrence_id: o.occurrence for o in self.features.request.catalog.catalog.occurrences}
        definitions = {d.definition_id: d for d in self.features.request.catalog.request.structure.structure.definitions}
        geometry = {d.definition_id: d for d in self.features.features.definitions}
        if self.occurrence_ids is not None:
            unique(self.occurrence_ids, "mating occurrence scope")
            if not set(self.occurrence_ids) <= occurrences.keys():
                raise ValueError("Unknown occurrence in mating scope")
        mates = {m.subject.identity(): m for m in self.metadata.metadata.declared_constraints}
        unique((d.declaration.subject.identity() for d in self.native_details), "native detail subjects")
        unique(((b.declaration.identity(), b.participant.identity()) for b in self.participant_bindings), "native participant bindings")
        if (self.participant_bindings or self.native_details) and self.context is None:
            raise ValueError("Supplemental native evidence needs a current context")
        references = {r.record_id: r for r in self.context.dependencies} if self.context else {}
        if self.context:
            required = [self.features.as_reference(), self.metadata.as_reference()]
            if any(references.get(r.record_id) != r for r in required):
                raise ValueError("Current native context lacks exact feature/metadata results")
            sources = {s.source_id: s for s in self.context.sources}
            for source in adapter.request.intake.request.context.sources:
                if sources.get(source.source_id) != source:
                    raise ValueError("Native context source is missing or stale")
            for context in (self.features.request.catalog.request.current_context, self.metadata.request.current_context):
                if context:
                    for source in context.sources:
                        if source.source_id in sources and sources[source.source_id] != source:
                            raise ValueError("Contradictory current native source")
                    for reference in context.dependencies:
                        if reference.record_id in references and references[reference.record_id] != reference:
                            raise ValueError("Contradictory current native evidence")
        for record in (*self.participant_bindings, *self.native_details):
            unique((e.record_id for e in record.evidence), "native evidence references")
            if any(references.get(e.record_id) != e for e in record.evidence):
                raise ValueError("Missing or stale supplemental native evidence")
        for detail in self.native_details:
            if mates.get(detail.declaration.subject.identity()) != detail.declaration:
                raise ValueError("Native details must retain the exact declaration and participants")
        geometry_faces = {}
        for binding in self.participant_bindings:
            mate = mates.get(binding.declaration.identity())
            occurrence = occurrences.get(binding.occurrence_id)
            if mate is None or mate.subject != binding.declaration or binding.participant not in mate.participants or occurrence is None:
                raise ValueError("Native participant binding requires the exact declaration, participant and occurrence")
            participant = binding.participant
            if (participant.source, participant.document_id, participant.configuration) != (occurrence.source.source, occurrence.source.document_id, occurrence.source.configuration):
                raise ValueError("Native participant mapping crosses source/document/configuration")
            if participant.kind == "occurrence" and participant != occurrence.source:
                raise ValueError("Native occurrence cannot map to another physical occurrence")
            if participant.kind == "definition" and (occurrence.definition_id not in definitions or definitions[occurrence.definition_id].source != participant):
                raise ValueError("Native definition is not the selected occurrence's definition")
            unique(binding.face_ids, "native converted-face bindings")
            observed = geometry.get(occurrence.definition_id)
            if occurrence.definition_id not in geometry_faces:
                geometry_faces[occurrence.definition_id] = {f["id"] for f in features._json(observed.geometry_json).get("faces", [])} if observed and observed.geometry_json else set()
            faces = geometry_faces[occurrence.definition_id]
            if not set(binding.face_ids) <= faces:
                raise ValueError("Native face mapping references absent converted topology")
        return self


class OccurrenceLoad(ContractModel):
    occurrence_id: Identifier
    definition_id: Identifier | None
    status: Literal["loaded_solid", "suppressed", "configuration_unresolved", "unavailable", "non_solid", "failed"]
    world_geometry_pose: RigidPose | None
    face_ids: tuple[Identifier, ...]
    issue: Text | None


class FaceObservation(ContractModel):
    face_ids: Annotated[tuple[Identifier, ...], Field(min_length=2, max_length=2)]
    surface_types: Annotated[tuple[Text, ...], Field(min_length=2, max_length=2)]
    relations: tuple[Identifier, ...]
    measurements: tuple[features.Dimension, ...]
    analytic_status: Literal["supported", "unsupported"]
    detail: Text


class PairAssessment(ContractModel):
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=2, max_length=2)]
    status: Literal["assessed", "partial", "screened_out", "unavailable", "intersecting", "failed"]
    total_face_pairs: NonnegativeInteger
    evaluated_face_pairs: NonnegativeInteger
    observations: tuple[FaceObservation, ...]
    intersection_volume_mm3: Annotated[FiniteNumber, Field(ge=0)] | None
    issues: tuple[Text, ...]


class KernelReport(ContractModel):
    loads: tuple[OccurrenceLoad, ...]
    input_imports: NonnegativeInteger
    definition_registries_checked: NonnegativeInteger
    pairs: tuple[PairAssessment, ...]


class GeometricConnection(MatingRecord):
    basis: Literal["geometry_inferred"] = "geometry_inferred"
    request: RecordReference
    feature_result: RecordReference
    occurrence_ids: tuple[Identifier, ...]
    face_ids: tuple[Identifier, ...]
    supporting_feature_ids: tuple[Identifier, ...]
    world_geometry_poses: tuple[RigidPose, ...]
    observation: FaceObservation
    pair_status: Text
    motion: Literal["unknown_not_inferred"] = "unknown_not_inferred"
    joint_type: Literal["not_established"] = "not_established"
    authority: Literal["geometric_candidate_only"] = "geometric_candidate_only"


class ParticipantResolution(ContractModel):
    original: adapters.SourceEntity
    occurrence_id: Identifier | None
    face_ids: tuple[Identifier, ...]
    evidence: tuple[RecordReference, ...]
    basis: Literal["exact_source_occurrence", "explicit_source_mapping", "unresolved"]


class DeclaredConnection(MatingRecord):
    basis: Literal["source_declared"] = "source_declared"
    request: RecordReference
    original: adapters.DeclaredMate
    participants: tuple[ParticipantResolution, ...]
    details: NativeConstraintDetails | None
    suppression: Literal["active", "suppressed", "unknown"]
    health: Literal["constrained", "underconstrained", "broken", "unknown"]
    issues: tuple[Text, ...]
    authority: Literal["retained_source_declaration_not_physical_validation"] = "retained_source_declaration_not_physical_validation"


class MatingCoverage(ContractModel):
    occurrence_scope: tuple[Identifier, ...]
    total_instance_pairs: NonnegativeInteger
    visited_instance_pairs: NonnegativeInteger
    unvisited_instance_pairs: NonnegativeInteger
    evaluated_face_pairs: NonnegativeInteger
    unvisited_face_pairs_in_visited_instances: NonnegativeInteger
    partial_instance_pairs: NonnegativeInteger
    input_imports: NonnegativeInteger
    definition_registries_checked: NonnegativeInteger
    budget_exhausted: bool
    declared_constraints: NonnegativeInteger
    complete_mate_recovery: Literal[False] = False


LIMITATIONS = (
    "One bounded mating pass; geometric candidates and native declarations are separate evidence classes with no chosen winner.",
    "Proximity window, occurrence scope and pair/face budgets bound discovery. No candidate means none in checked scope, not no connection.",
    "Analytic supporting-plane/axis relations do not establish contact of trimmed faces; actual surface distance is recorded separately.",
    "Plane/cylinder analytic relations and plane-cylinder tangency are supported; arbitrary freeform/toroidal/spherical tangencies and complete mate recovery are unassessed.",
    "Contact does not establish a fixed/sliding/rotating joint, allowable motion, fit class, fastener, joining process or physical feasibility.",
    "Native suppression/health/offset/motion are unknown unless exact source-evidenced details are supplied. Geometry does not reconstruct missing exported native mates.",
    "Topology identities are current input/engine-local. No engineering approval, instruction or execution authorization is emitted.",
)


class MatingData(ContractModel):
    geometric_connections: tuple[GeometricConnection, ...]
    declared_connections: tuple[DeclaredConnection, ...]
    metadata_coverage: metadata.MetadataCoverage
    translation_effects: tuple[adapters.TranslationEffect, ...]
    coverage: MatingCoverage
    limitations: tuple[Text, ...] = LIMITATIONS


def _scope(request):
    return tuple(sorted(request.occurrence_ids if request.occurrence_ids is not None else
        (o.occurrence.occurrence_id for o in request.features.request.catalog.catalog.occurrences)))


def _identity(prefix, request_ref, value):
    return prefix + sha256(canonical_json_bytes([request_ref.model_dump(mode="json"), value])).hexdigest()


def _derive(request, kernel):
    scope = _scope(request)
    if tuple(load.occurrence_id for load in kernel.loads) != scope:
        raise ValueError("Loaded occurrence inventory differs from requested scope")
    loads = {load.occurrence_id: load for load in kernel.loads}
    occurrences = {o.occurrence.occurrence_id: o.occurrence for o in request.features.request.catalog.catalog.occurrences}
    definitions = {d.definition_id: d for d in request.features.features.definitions}
    geometry_faces = {d.definition_id: tuple(f["id"] for f in features._json(d.geometry_json).get("faces", [])) if d.geometry_json else () for d in definitions.values()}
    feature_faces = {}
    for d in definitions.values():
        for f in d.features:
            for face in f.face_ids:
                feature_faces.setdefault((d.definition_id,face),set()).add(f.feature_id)
    placements = {p.occurrence_id: p for p in request.features.request.placements}
    for load in kernel.loads:
        occurrence = occurrences[load.occurrence_id]
        if load.definition_id != occurrence.definition_id:
            raise ValueError("Loaded occurrence definition drift")
        face_ids = geometry_faces.get(load.definition_id,())
        if load.face_ids and load.face_ids != face_ids:
            raise ValueError("Loaded face registry differs from current feature topology")
        if load.status == "loaded_solid":
            if occurrence.effective_configuration_state != "active" or not occurrence.world_transform or load.occurrence_id not in placements or load.face_ids != face_ids:
                raise ValueError("Loaded solid lacks active state or explicit geometry placement")
        if load.world_geometry_pose is not None:
            if load.occurrence_id not in placements or not occurrence.world_transform:
                raise ValueError("World geometry requires explicit placement")
            mapping = placements[load.occurrence_id].occurrence_from_geometry
            expected = RigidPose(parent_frame_id=occurrence.world_transform.parent_frame_id, child_frame_id=mapping.child_frame_id,
                matrix=structure._product(occurrence.world_transform.matrix, mapping.matrix))
            if expected != load.world_geometry_pose:
                raise ValueError("World geometry pose differs from source frame composition")
    ordered_pairs = combinations(scope, 2)
    ref = request.as_reference()
    fref = request.features.as_reference()
    connections = []
    visited_faces = 0
    unvisited_faces = 0
    partial = 0
    for pair in kernel.pairs:
        if tuple(pair.occurrence_ids) != next(ordered_pairs, None):
            raise ValueError("Pair assessment inventory is not the exact deterministic visited prefix")
        a, b = (loads[i] for i in pair.occurrence_ids)
        total = len(a.face_ids) * len(b.face_ids) if a.status == b.status == "loaded_solid" else 0
        if pair.total_face_pairs != total or pair.evaluated_face_pairs > total:
            raise ValueError("Face-pair coverage differs from current face registry")
        if pair.status == "assessed" and (pair.evaluated_face_pairs != total or pair.issues):
            raise ValueError("A partial/failed/unsupported face pass cannot claim fully assessed")
        if pair.status in {"unavailable", "screened_out", "intersecting"} and (pair.evaluated_face_pairs or pair.observations):
            raise ValueError("Unexamined/screened pair cannot carry face observations")
        if a.status != "loaded_solid" or b.status != "loaded_solid":
            if pair.status != "unavailable":
                raise ValueError("Unavailable geometry cannot carry pair evaluation")
        if len(pair.observations) > pair.evaluated_face_pairs:
            raise ValueError("More face observations than checked pairs")
        unique((o.face_ids for o in pair.observations), "observed face pairs")
        visited_faces += pair.evaluated_face_pairs
        unvisited_faces += total - pair.evaluated_face_pairs
        partial += pair.status in {"partial", "failed", "unavailable", "intersecting"}
        for observation in pair.observations:
            if observation.face_ids[0] not in a.face_ids or observation.face_ids[1] not in b.face_ids:
                raise ValueError("Mating face belongs to a different occurrence/definition")
            support = tuple(sorted({identity for load, face in zip((a,b), observation.face_ids)
                for identity in feature_faces.get((load.definition_id,face),())}))
            connections.append(GeometricConnection(record_id=_identity("cad-connection-", ref, [list(pair.occurrence_ids), list(observation.face_ids)]),
                revision=request.revision, request=ref, feature_result=fref, occurrence_ids=pair.occurrence_ids,
                face_ids=observation.face_ids, supporting_feature_ids=support, world_geometry_poses=(a.world_geometry_pose,b.world_geometry_pose),
                observation=observation, pair_status=pair.status))
    if len(kernel.pairs) > request.settings.max_instance_pairs or visited_faces > request.settings.max_face_pairs:
        raise ValueError("Kernel report exceeds explicit work budgets")
    bindings = {(b.declaration.identity(),b.participant.identity()): b for b in request.participant_bindings}
    details = {d.declaration.subject.identity(): d for d in request.native_details}
    source_occurrences = {o.source.identity(): o for o in occurrences.values()}
    declarations = []
    for declaration in request.metadata.metadata.declared_constraints:
        participants = []
        issues = []
        for participant in declaration.participants:
            binding = bindings.get((declaration.subject.identity(), participant.identity()))
            exact = source_occurrences.get(participant.identity()) if participant.kind == "occurrence" else None
            if binding:
                resolution = ParticipantResolution(original=participant, occurrence_id=binding.occurrence_id,
                    face_ids=binding.face_ids, evidence=binding.evidence, basis="explicit_source_mapping")
            elif exact is not None and exact.source == participant:
                resolution = ParticipantResolution(original=participant, occurrence_id=exact.occurrence_id, face_ids=(), evidence=(), basis="exact_source_occurrence")
            else:
                resolution = ParticipantResolution(original=participant, occurrence_id=None, face_ids=(), evidence=(), basis="unresolved")
                issues.append("Native participant remains unmapped: " + participant.entity_id)
            participants.append(resolution)
        detail = details.get(declaration.subject.identity())
        if detail is None:
            issues.append("Structured native suppression, health, offsets and allowed/restricted motion unavailable")
        declarations.append(DeclaredConnection(record_id=_identity("cad-declared-connection-", ref, declaration.model_dump(mode="json")),
            revision=request.revision, request=ref, original=declaration, participants=tuple(participants), details=detail,
            suppression=detail.suppression if detail else "unknown", health=detail.health if detail else "unknown", issues=tuple(issues)))
    if len(connections) + len(declarations) + len(kernel.loads) + len(kernel.pairs) > request.settings.max_records:
        raise ValueError("Mating result record limit exceeded; no silent truncation")
    total_pairs = len(scope) * (len(scope)-1) // 2
    coverage = MatingCoverage(occurrence_scope=scope, total_instance_pairs=total_pairs, visited_instance_pairs=len(kernel.pairs),
        unvisited_instance_pairs=total_pairs-len(kernel.pairs), evaluated_face_pairs=visited_faces,
        unvisited_face_pairs_in_visited_instances=unvisited_faces, partial_instance_pairs=partial,
        input_imports=kernel.input_imports, definition_registries_checked=kernel.definition_registries_checked,
        budget_exhausted=(len(kernel.pairs)<total_pairs or any("Face-pair budget exhausted" in p.issues for p in kernel.pairs)),
        declared_constraints=len(declarations))
    return MatingData(geometric_connections=tuple(connections), declared_connections=tuple(declarations),
        metadata_coverage=request.metadata.metadata.coverage, translation_effects=request.metadata.metadata.translation_effects, coverage=coverage)


class MatingResult(MatingRecord):
    implementation_revision: Literal["wi-cad-mating-analysis-1"] = IMPLEMENTATION_REVISION
    request: MatingRequest
    kernel: KernelReport
    mating: MatingData

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id != self.request.record_id + ":mating" or self.revision != self.request.revision:
            raise ValueError("Mating result identity differs from its request")
        if canonical_json_bytes(self.mating.model_dump(mode="json")) != canonical_json_bytes(_derive(self.request,self.kernel).model_dump(mode="json")):
            raise ValueError("Mating snapshot differs from geometry, declarations, ownership or coverage")
        return self

    def assert_current(self, request: MatingRequest) -> None:
        if self.request.as_reference() != MatingRequest.model_validate(request).as_reference():
            raise ValueError("Stale mating source/features/metadata/settings/engine/native evidence")


@dataclass(frozen=True)
class MatingPackage:
    result: MatingResult
    features: features.FeaturePackage
    metadata: metadata.MetadataPackage

    def assert_current(self, request: MatingRequest) -> None:
        reload_mating_analysis(self.result.model_dump_json(), request, self.features, self.metadata)


def _read_step_shapes(content):
    """Mirror the interpreter's kernel-identity traversal, retaining local definitions.

    Numeric shape similarity never supplies identity. Each selected definition is
    subsequently verified against the current interpreter registry before use.
    """
    import cadquery as cq
    digest = sha256(content).hexdigest()
    with TemporaryDirectory(prefix="wi-mating-") as temporary:
        path = Path(temporary) / "geometry.step"
        path.write_bytes(content)
        try:
            assembly = cq.Assembly.load(str(path), importType="STEP", unit="MM")
        except Exception as exc:
            if str(exc) != "Step file does not contain an assembly":
                raise
            assembly = cq.Assembly(name="geometry")
            for i, shape in enumerate(cq.importers.importStep(str(path), unit="MM").vals(),1):
                assembly.add(shape, name=f"geometry_{i}")
        known = []
        def visit(node):
            for shape in node.shapes:
                if shape.Faces() or shape.Edges() or shape.Vertices():
                    if not any(shape.isSame(old) for old in known):
                        known.append(shape)
            for child in node.children:
                visit(child)
        visit(assembly)
    return {f"{digest}:part:{i}":shape for i,shape in enumerate(known,1)}


def _location(pose):
    import cadquery as cq
    from OCP.gp import gp_Trsf
    transform = gp_Trsf()
    transform.SetValues(*pose.matrix[:12])
    return cq.Location(transform)


def _load(request, package):
    scope = _scope(request)
    occurrences = {o.occurrence.occurrence_id:o.occurrence for o in package.catalog.result.catalog.occurrences}
    definitions = {d.definition_id:d for d in package.result.features.definitions}
    placements = {p.occurrence_id:p for p in package.result.request.placements}
    reports = {r.record_id:r for r in package.result.request.catalog.request.interpreter_reports}
    source = package.catalog.structure.source
    imported, verified, raw_geometry = {}, {}, {}
    imports = checks = 0
    shapes, loads = {}, []
    for occurrence_id in scope:
        occurrence = occurrences[occurrence_id]
        base = dict(occurrence_id=occurrence_id, definition_id=occurrence.definition_id, world_geometry_pose=None, face_ids=())
        if occurrence.effective_configuration_state != "active":
            status = "suppressed" if occurrence.effective_configuration_state == "suppressed" else "configuration_unresolved"
            loads.append(OccurrenceLoad(**base, status=status, issue="Occurrence is not in an active resolved configuration")); continue
        definition = definitions.get(occurrence.definition_id)
        if definition is None or definition.status == "unavailable" or not definition.geometry_json or occurrence_id not in placements:
            loads.append(OccurrenceLoad(**base, status="unavailable", issue="Current geometry or explicit geometry-to-occurrence placement is missing")); continue
        mapping = placements[occurrence_id].occurrence_from_geometry
        try:
            pose = RigidPose(parent_frame_id=occurrence.world_transform.parent_frame_id, child_frame_id=mapping.child_frame_id,
                matrix=structure._product(occurrence.world_transform.matrix,mapping.matrix))
        except (ValueError, OverflowError) as exc:
            loads.append(OccurrenceLoad(**base,status="failed",issue="World frame composition failed: " + str(exc))); continue
        base["world_geometry_pose"] = pose
        if definition.definition_id not in raw_geometry:
            raw_geometry[definition.definition_id] = features._json(definition.geometry_json)
        raw = raw_geometry[definition.definition_id]
        base["face_ids"] = tuple(f["id"] for f in raw.get("faces",[]))
        if raw.get("geometry_class") != "solid" or not raw.get("valid") or raw.get("net_volume_mm3") is None:
            loads.append(OccurrenceLoad(**base, status="non_solid", issue="Invalid/open/mixed/non-solid geometry cannot support solid mating analysis")); continue
        report = reports[definition.report.record_id]
        key = (report.source.content_sha256, report.input_artifact.content_sha256 if report.input_artifact else None)
        if key not in imported:
            imports += 1
            try:
                content = source.artifacts[report.input_artifact.artifact_id] if report.input_artifact else source.originals[report.source.source_id]
                imported[key] = _read_step_shapes(content)
            except Exception as exc:
                imported[key] = "STEP materialization failed: " + type(exc).__name__ + ": " + str(exc)
        if definition.definition_id not in verified:
            try:
                if isinstance(imported[key], str):
                    raise ValueError(imported[key])
                shape = imported[key].get(definition.interpreter_part_id)
                if shape is None:
                    raise ValueError("Interpreter definition ID absent from live shape registry")
                checks += 1
                current = interpreter.interpret_geometry(shape, definition.interpreter_part_id)
                if features._encoded(current) != features._encoded(raw):
                    raise ValueError("Live definition/face registry differs from current feature execution")
                verified[definition.definition_id] = shape
            except Exception as exc:
                verified[definition.definition_id] = "Geometry registry validation failed: " + type(exc).__name__ + ": " + str(exc)
        shape = verified[definition.definition_id]
        if isinstance(shape,str):
            loads.append(OccurrenceLoad(**base,status="failed",issue=shape)); continue
        try:
            world_shape = shape.moved(_location(pose))
            # Transform each registered face independently; never re-enumerate moved topology for identity.
            faces = tuple(face.moved(_location(pose)) for face in shape.Faces())
            shapes[occurrence_id] = (world_shape,faces)
            loads.append(OccurrenceLoad(**base,status="loaded_solid",issue=None))
        except Exception as exc:
            loads.append(OccurrenceLoad(**base,status="failed",issue="World geometry transformation failed: " + str(exc)))
    return tuple(loads), shapes, imports, checks


def _gap(a,b):
    # Adapted unchanged in meaning from the bounded legacy interface screen.
    return sum(max(getattr(a,f"{c}min")-getattr(b,f"{c}max"), getattr(b,f"{c}min")-getattr(a,f"{c}max"),0.)**2 for c in "xyz")**0.5


def _angle(dot):
    return degrees(acos(min(1.,max(-1.,dot))))


def _cylinder(face):
    import cadquery as cq
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    adaptor = BRepAdaptor_Surface(face.wrapped)
    cylinder = adaptor.Cylinder()
    origin, axis = cq.Vector(cylinder.Location()), cq.Vector(cylinder.Axis().Direction())
    point = cq.Vector(adaptor.Value((adaptor.FirstUParameter()+adaptor.LastUParameter())/2, (adaptor.FirstVParameter()+adaptor.LastVParameter())/2))
    radial = point-origin-axis.multiply((point-origin).dot(axis))
    return origin,axis,cylinder.Radius(),face.normalAt(point).dot(radial),adaptor.FirstVParameter(),adaptor.LastVParameter()


def _plane(face):
    import cadquery as cq
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    return cq.Vector(BRepAdaptor_Surface(face.wrapped).Plane().Location()),face.normalAt()


def _measurement(name,value,unit="mm"):
    return features.Dimension(path=name,value=float(value),unit=unit)


def _observe(fa,fb,face_ids,p):
    distance = fa.distance(fb)
    if distance > p.proximity_mm:
        return None
    ka,kb = fa.geomType(),fb.geomType()
    values = [_measurement("surface_distance",distance)]
    relations = ["surface_distance"]
    supported = ka in {"PLANE","CYLINDER"} and kb in {"PLANE","CYLINDER"}
    if distance <= p.contact_tolerance_mm:
        relations.append("boundary_proximity")
    if ka == kb == "PLANE":
        oa,na = _plane(fa); ob,nb = _plane(fb)
        angle = _angle(abs(na.dot(nb)))
        values += [_measurement("supporting_plane_acute_angle",angle,"deg"),_measurement("oriented_normal_angle",_angle(na.dot(nb)),"deg")]
        relations.append("plane_angular")
        if angle <= p.angular_tolerance_deg:
            offset = abs((ob-oa).dot(na))
            values.append(_measurement("supporting_plane_offset",offset))
            relations.extend(("parallel_planes","plane_offset"))
            if offset <= p.contact_tolerance_mm:
                relations.append("coincident_supporting_planes")
            if distance <= p.contact_tolerance_mm and _angle(-na.dot(nb)) <= p.angular_tolerance_deg:
                relations.append("opposed_planar_candidate")
        if abs(angle-90.) <= p.angular_tolerance_deg:
            relations.append("perpendicular_planes")
    elif ka == kb == "CYLINDER":
        oa,da,ra,signa,va0,va1 = _cylinder(fa)
        ob,db,rb,signb,vb0,vb1 = _cylinder(fb)
        angle = _angle(abs(da.dot(db)))
        offset = (ob-oa).cross(da).Length
        values += [_measurement("axis_acute_angle",angle,"deg"),_measurement("origin_offset_to_first_axis",offset)]
        relations.append("axis_angular")
        if abs(angle-90.) <= p.angular_tolerance_deg:
            relations.append("perpendicular_axes")
        if angle <= p.angular_tolerance_deg:
            relations.append("parallel_axes")
            if offset <= p.axis_tolerance_mm:
                relations.append("coaxial_axes")
            ends = sorted((ob+db.multiply(v)-oa).dot(da) for v in (vb0,vb1))
            overlap = min(va1,ends[1])-max(va0,ends[0])
            values.append(_measurement("axial_interval_overlap",overlap))
            if signa*signb < 0:
                inner,outer = (ra,rb) if signa<0 else (rb,ra)
                clearance = inner-outer
                values.append(_measurement("radial_clearance",clearance))
                if offset <= p.axis_tolerance_mm and overlap >= p.minimum_overlap_mm and 0 <= clearance <= p.radial_clearance_max_mm:
                    relations.append("opposed_coaxial_candidate")
    elif {ka,kb} == {"PLANE","CYLINDER"}:
        plane,cylinder = (fa,fb) if ka == "PLANE" else (fb,fa)
        origin,normal = _plane(plane)
        axis_origin,axis,radius,sign,v0,v1 = _cylinder(cylinder)
        dot = abs(axis.dot(normal))
        axis_plane_angle = degrees(asin(min(1.,max(0.,dot))))
        offset = abs((axis_origin-origin).dot(normal))
        values += [_measurement("axis_to_plane_angle",axis_plane_angle,"deg"),_measurement("axis_origin_to_plane_distance",offset),_measurement("cylinder_radius",radius)]
        relations.append("axis_plane_angular")
        if axis_plane_angle <= p.angular_tolerance_deg:
            relations.append("axis_parallel_to_plane")
            if abs(offset-radius) <= p.contact_tolerance_mm and distance <= p.contact_tolerance_mm:
                relations.append("plane_cylinder_tangent_candidate")
        if abs(axis_plane_angle-90.) <= p.angular_tolerance_deg:
            relations.append("axis_perpendicular_to_plane")
    return FaceObservation(face_ids=face_ids,surface_types=(ka,kb),relations=tuple(relations),measurements=tuple(values),
        analytic_status="supported" if supported else "unsupported",
        detail="Supporting analytic relations and actual trimmed-surface distance; neither establishes a joint or contact area" if supported else
               "Measured nearby boundaries; analytic mating/tangency for these surfaces is unsupported")


def _analyze_pairs(loads,shapes,p):
    pairs = []; evaluated = 0
    for a,b in combinations(loads,2):
        if len(pairs) >= p.max_instance_pairs:
            break
        base = dict(occurrence_ids=(a.occurrence_id,b.occurrence_id),total_face_pairs=0,evaluated_face_pairs=0,observations=(),intersection_volume_mm3=None)
        if a.status != "loaded_solid" or b.status != "loaded_solid":
            pairs.append(PairAssessment(**base,status="unavailable",issues=("Source occurrence geometry/configuration unavailable",))); continue
        sa,fa = shapes[a.occurrence_id]; sb,fb = shapes[b.occurrence_id]
        base["total_face_pairs"] = len(fa)*len(fb)
        observations,issues = [],[]
        try:
            if _gap(sa.BoundingBox(),sb.BoundingBox()) > p.proximity_mm:
                pairs.append(PairAssessment(**base,status="screened_out",issues=("Outside explicit proximity window",))); continue
            volume = sa.intersect(sb).Volume()
            base["intersection_volume_mm3"] = volume
            if volume > p.penetration_volume_tolerance_mm3:
                pairs.append(PairAssessment(**base,status="intersecting",issues=("Intersecting solids; mating intent unresolved",))); continue
            for i,face_a in enumerate(fa):
                for j,face_b in enumerate(fb):
                    if evaluated >= p.max_face_pairs:
                        issues.append("Face-pair budget exhausted"); break
                    evaluated += 1
                    base["evaluated_face_pairs"] += 1
                    if _gap(face_a.BoundingBox(),face_b.BoundingBox()) > p.proximity_mm:
                        continue
                    observation = _observe(face_a,face_b,(a.face_ids[i],b.face_ids[j]),p)
                    if observation is not None:
                        observations.append(observation)
                        if observation.analytic_status == "unsupported":
                            issues.append("Unsupported nearby analytic surface pair: " + ", ".join(observation.face_ids))
                if "Face-pair budget exhausted" in issues:
                    break
            base["observations"] = tuple(observations)
            pairs.append(PairAssessment(**base,status="partial" if issues else "assessed",issues=tuple(issues)))
        except Exception as exc:
            base["observations"] = tuple(observations)
            pairs.append(PairAssessment(**base,status="failed",issues=(*issues,"Kernel pair evaluation failed: " + type(exc).__name__ + ": " + str(exc))))
        if "Face-pair budget exhausted" in issues:
            break
    return tuple(pairs)


def _parents(request,feature_package,metadata_package):
    current = features.reload_part_features(feature_package.result.model_dump_json(),request.features.request,feature_package.catalog)
    if current.result.as_reference() != request.features.as_reference():
        raise ValueError("Mating feature package differs from requested result")
    properties = metadata.reload_cad_metadata(metadata_package.result.model_dump_json(),request.metadata.request,current.catalog.structure.source)
    if properties.result.as_reference() != request.metadata.as_reference():
        raise ValueError("Mating metadata package differs from requested result")
    if engine_stamp() != request.engine:
        raise ValueError("Mating runtime/code differs from requested engine")
    return current,properties


def build_mating_analysis(request: MatingRequest, feature_package: features.FeaturePackage, metadata_package: metadata.MetadataPackage) -> MatingPackage:
    request = MatingRequest.model_validate(request)
    current,properties = _parents(request,feature_package,metadata_package)
    loads,shapes,imports,checks = _load(request,current)
    kernel = KernelReport(loads=loads,input_imports=imports,definition_registries_checked=checks,pairs=_analyze_pairs(loads,shapes,request.settings))
    return MatingPackage(MatingResult(record_id=request.record_id+":mating",revision=request.revision,request=request,kernel=kernel,mating=_derive(request,kernel)),current,properties)


def reload_mating_analysis(serialized: str | bytes, current_request: MatingRequest, feature_package: features.FeaturePackage, metadata_package: metadata.MetadataPackage) -> MatingPackage:
    result = MatingResult.model_validate_json(serialized)
    result.assert_current(current_request)
    rebuilt = build_mating_analysis(current_request,feature_package,metadata_package)
    if canonical_json_bytes(result.model_dump(mode="json")) != canonical_json_bytes(rebuilt.result.model_dump(mode="json")):
        raise ValueError("Mating snapshot differs from actual current source/kernel execution")
    return rebuilt
