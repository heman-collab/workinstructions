"""3. Part and assembly features: bounded geometry observations, never design intent."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from importlib import metadata
from itertools import product
import json
from math import fsum, hypot, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

import cad_part_catalog as catalog
import cad_assembly_structure as structure
import universal_cad_interpreter as interpreter
from work_instruction.assembly_contracts import RecordReference, RigidPose, VersionedRecord
from work_instruction.contract_core import ContractModel, FiniteNumber, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "3. Part and assembly features"
OWNER_ID = "cad_task_features"
IMPLEMENTATION_REVISION = "wi-cad-feature-recognition-1"
MODULES = ("universal_cad_interpreter", "cad_hole_recognition", "cad_surface_features", "cad_external_forms", "cad_feature_recognition")
Vector = Annotated[tuple[FiniteNumber, ...], Field(min_length=3, max_length=3)]


class FeatureRecord(VersionedRecord):
    schema_version: Literal["cad-feature-recognition/1"] = "cad-feature-recognition/1"


class CodeBinding(ContractModel):
    module: Identifier
    sha256: Sha256


class EngineStamp(ContractModel):
    available: bool
    cadquery_version: Text | None
    ocp_version: Text | None
    code: tuple[CodeBinding, ...]
    issue: Text | None


def engine_stamp() -> EngineStamp:
    """Probe this process, including the actual code used by the fixed recognizers."""
    versions = {}
    issue = None
    try:
        import cadquery  # noqa: F401 - verify native imports, not only distribution metadata
        import OCP  # noqa: F401
        versions = {name: metadata.version(name) for name in ("cadquery", "cadquery-ocp")}
    except (ImportError, OSError, metadata.PackageNotFoundError) as exc:
        issue = type(exc).__name__ + ": " + str(exc)
    directory = Path(__file__).parent
    code = tuple(CodeBinding(module=name, sha256=sha256((directory / (name + ".py")).read_bytes()).hexdigest()) for name in MODULES)
    return EngineStamp(available=issue is None, cadquery_version=versions.get("cadquery"),
        ocp_version=versions.get("cadquery-ocp"), code=code, issue=issue)


class FeatureSettings(ContractModel):
    # Existing recognizers do not accept a user tolerance. These document their real policy.
    recognizer_linear_tolerance_mm: Literal[0.00001] = 0.00001
    recognizer_policy: Literal["fixed_upstream_rules_including_embedded_angular_checks"] = "fixed_upstream_rules_including_embedded_angular_checks"
    max_input_executions: NonnegativeInteger = 64
    max_relation_evaluations: NonnegativeInteger = 1000
    relation_distance_tolerance_mm: Annotated[FiniteNumber, Field(gt=0)] = 0.00001
    relation_direction_tolerance: Annotated[FiniteNumber, Field(gt=0, lt=1)] = 0.0000001
    max_records: PositiveInteger = 100000


class GeometryPlacement(ContractModel):
    occurrence_id: Identifier
    # Explicit mapping of interpreter local geometry into this occurrence's local frame.
    occurrence_from_geometry: RigidPose
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class RelationQuery(ContractModel):
    query_id: Identifier
    kind: Literal["coaxiality", "regular_translation_pattern", "world_envelope_separation"]
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=2)]
    # Native IDs are scoped by the corresponding occurrence's current definition execution.
    feature_native_ids: tuple[Identifier, ...] = ()

    @model_validator(mode="after")
    def participants(self) -> Self:
        unique(self.occurrence_ids, "relation participants")
        if self.kind == "regular_translation_pattern":
            if len(self.occurrence_ids) < 3 or self.feature_native_ids:
                raise ValueError("Translation pattern needs ordered >=3 occurrences and no axis selectors")
        elif len(self.occurrence_ids) != 2:
            raise ValueError("Pair relation needs exactly two occurrences")
        if len(self.feature_native_ids) != (2 if self.kind == "coaxiality" else 0):
            raise ValueError("Coaxiality needs exactly two scoped feature selectors")
        return self


class FeatureRequest(FeatureRecord):
    catalog: catalog.CatalogResult
    engine: EngineStamp
    settings: FeatureSettings = Field(default_factory=FeatureSettings)
    placements: tuple[GeometryPlacement, ...] = ()
    relations: tuple[RelationQuery, ...] = ()

    @model_validator(mode="after")
    def bindings(self) -> Self:
        occurrences = {o.occurrence.occurrence_id: o.occurrence for o in self.catalog.catalog.occurrences}
        links = {l.definition_id: l for l in self.catalog.request.geometry_links}
        context = self.catalog.request.current_context
        refs = {r.record_id: r for r in context.dependencies} if context else {}
        unique((p.occurrence_id for p in self.placements), "geometry placements")
        unique((q.query_id for q in self.relations), "relation queries")
        if len(self.relations) + len(self.placements) + len(self.catalog.catalog.definitions) > self.settings.max_records:
            raise ValueError("Feature request record budget exceeded")
        for placement in self.placements:
            occurrence = occurrences.get(placement.occurrence_id)
            link = links.get(occurrence.definition_id) if occurrence else None
            pose = occurrence.world_transform if occurrence else None
            if not link or not pose:
                raise ValueError("Geometry placement needs current mapped definition and resolved occurrence world pose")
            frame = placement.occurrence_from_geometry
            if frame.parent_frame_id != pose.child_frame_id or frame.child_frame_id != link.local_frame_id:
                raise ValueError("Geometry placement must connect exact occurrence-local and interpreter-local frames")
            unique((r.record_id for r in placement.evidence), "geometry placement evidence")
            if any(refs.get(r.record_id) != r for r in placement.evidence):
                raise ValueError("Missing/stale geometry frame mapping evidence")
        if any(not set(q.occurrence_ids) <= occurrences.keys() for q in self.relations):
            raise ValueError("Relation references an unknown occurrence")
        return self


def _json(text: str):
    return json.loads(text, object_pairs_hook=catalog._object, parse_constant=catalog._nonfinite, parse_float=catalog._float)


def _encoded(value) -> str:
    return canonical_json_bytes(value).decode("utf-8")


class InputExecution(ContractModel):
    report: RecordReference
    status: Literal["executed", "unsupported_input", "runtime_unavailable", "budget_exhausted", "failed"]
    parts_json: Text | None = None
    issue: Text | None = None

    @model_validator(mode="after")
    def result(self) -> Self:
        if self.status == "executed":
            if self.parts_json is None or self.issue is not None:
                raise ValueError("Executed input needs geometry parts and no execution failure")
            parts = _json(self.parts_json)
            if not isinstance(parts, list) or any(not isinstance(p, dict) or not isinstance(p.get("geometry"), dict) for p in parts):
                raise ValueError("Execution needs explicit geometry parts")
            unique((catalog._identifier(p["id"]) for p in parts), "executed part IDs")
        elif self.parts_json is not None or not self.issue:
            raise ValueError("Unexecuted input requires a reason and cannot carry geometry")
        return self


class Dimension(ContractModel):
    path: Text
    value: FiniteNumber
    unit: Literal["mm", "mm2", "mm3", "deg"]


class OwnedFeature(ContractModel):
    feature_id: Identifier
    native_id: Identifier
    definition_id: Identifier
    local_frame_id: Identifier
    family: Literal["hole", "surface", "exterior"]
    kind: Identifier
    status: Literal["recognized", "unresolved", "geometry_description_only"]
    face_ids: tuple[Identifier, ...]
    edge_ids: tuple[Identifier, ...]
    dimensions: tuple[Dimension, ...]
    observations_json: Text


class DefinitionFeatures(ContractModel):
    definition_id: Identifier
    report: RecordReference | None
    interpreter_part_id: Identifier | None
    local_frame_id: Identifier | None
    status: Literal["reported", "partial", "unavailable"]
    features: tuple[OwnedFeature, ...]
    geometry_json: Text | None
    face_count: NonnegativeInteger
    recognized_faces: NonnegativeInteger
    unresolved_faces: NonnegativeInteger
    description_only_faces: NonnegativeInteger
    boundary_labeled_faces: NonnegativeInteger
    unclassified_faces: NonnegativeInteger
    issues: tuple[Text, ...]
    complete_feature_recovery: Literal[False] = False


class RelationObservation(ContractModel):
    query: RelationQuery
    status: Literal["observed", "not_observed", "unassessed", "budget_exhausted"]
    occurrence_ids: tuple[Identifier, ...]
    feature_ids: tuple[Identifier, ...] = ()
    world_frame_id: Identifier
    world_geometry_poses: tuple[RigidPose, ...] = ()
    measurements: tuple[Dimension, ...] = ()
    detail: Text
    authority: Literal["geometric_observation_only"] = "geometric_observation_only"


class FeatureCoverage(ContractModel):
    definition_count: NonnegativeInteger
    reported_definitions: NonnegativeInteger
    partial_definitions: NonnegativeInteger
    unavailable_definitions: NonnegativeInteger
    input_executions: NonnegativeInteger
    relation_queries: NonnegativeInteger
    evaluated_relations: NonnegativeInteger
    unassessed_relations: NonnegativeInteger
    budget_exhausted_relations: NonnegativeInteger
    feature_recovery: Literal["not_established"] = "not_established"
    assembly_relation_scope: Literal["explicit_queries_only"] = "explicit_queries_only"


LIMITATIONS = (
    "Scoped hole, surface and exterior recognizers only; zero detections do not establish absence or complete design-feature recovery.",
    "Unsupported intersections, incomplete boundaries, drafted/island pockets, freeform blends, arbitrary bosses and profiles remain unresolved or unclassified.",
    "Part observations are definition-local; assembly observations require explicit evidenced geometry frame bindings and active resolved occurrences.",
    "Regular translations and coaxiality describe geometry; they do not establish design intent, mates, fastener identity, manufacturing method or physical feasibility.",
    "Clearance is only a conservative world AABB separation lower bound at the recorded poses. Overlap does not establish collision/contact; no exact solid or motion clearance is claimed.",
    "Face/edge IDs belong to this input revision and execution. No inferred sharpness, exposure, safe use, instruction or release approval.",
    "The STEP reader runs a whole input per execution; input-count and relation-count budgets are not kernel timeouts. Other/native formats require their own actual adapters.",
)


class FeatureData(ContractModel):
    definitions: tuple[DefinitionFeatures, ...]
    relations: tuple[RelationObservation, ...]
    coverage: FeatureCoverage
    limitations: tuple[Text, ...] = LIMITATIONS


def _references(value, faces, edges):
    """Validate all explicitly named face/edge references, including nested feature segments."""
    if isinstance(value, dict):
        for key, item in value.items():
            universe = faces if key.endswith("face_id") or key.endswith("face_ids") or key == "adjacent_faces" else edges if key.endswith("edge_id") or key.endswith("edge_ids") else None
            if universe is not None:
                if item is None and (key.endswith("face_id") or key.endswith("edge_id")):
                    continue  # Explicit absence, e.g. a through channel has no floor face.
                def leaves(v):
                    if isinstance(v, list):
                        for x in v:
                            yield from leaves(x)
                    else:
                        yield v
                if any(not isinstance(i, str) or i not in universe for i in leaves(item)):
                    raise ValueError("Feature/topology reference is absent from its definition: " + key)
            _references(item, faces, edges)
    elif isinstance(value, list):
        for item in value:
            _references(item, faces, edges)


def _geometry_valid(geometry, part_id):
    collections = ("faces", "edges", "hole_features", "surface_features", "external_forms", "face_labels")
    if any(not isinstance(geometry.get(key), list) for key in collections):
        raise ValueError("Incomplete geometry/topology/recognizer collections")
    faces, edges = geometry["faces"], geometry["edges"]
    face_ids = unique((catalog._identifier(f["id"]) for f in faces), "geometry faces")
    edge_ids = unique((catalog._identifier(e["id"]) for e in edges), "geometry edges")
    rows = geometry["hole_features"] + geometry["surface_features"] + geometry["external_forms"]
    feature_ids = unique((catalog._identifier(f["id"]) for f in rows), "native feature IDs")
    if any(not i.startswith(part_id + ":") for i in face_ids | edge_ids | feature_ids):
        raise ValueError("Topology/feature identity differs from its executed part")
    _references(geometry, face_ids, edge_ids)
    unique((r["face_id"] for r in geometry["face_labels"]), "boundary labeled faces")
    if any(not set(r["supporting_feature_ids"]) <= feature_ids for r in geometry["face_labels"]):
        raise ValueError("Boundary label uses an unknown feature")
    expected = interpreter._feature_coverage(faces, geometry["hole_features"], geometry["surface_features"], geometry["external_forms"], geometry["face_labels"])
    if _encoded(expected) != _encoded(geometry.get("feature_coverage")):
        raise ValueError("Per-face recognition coverage does not match topology/features")
    if geometry.get("bounds_local_mm") is not None:
        catalog.LocalBounds.model_validate(geometry["bounds_local_mm"])


def _dimensions(value, path="", unit=None):
    if isinstance(value, dict):
        for key, item in value.items():
            declared = next((u for u in ("mm3", "mm2", "mm", "deg") if key.endswith("_" + u)), None)
            yield from _dimensions(item, path + ("." if path else "") + key, declared)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _dimensions(item, f"{path}[{i}]", unit)
    elif unit and isinstance(value, (int, float)) and not isinstance(value, bool):
        yield Dimension(path=path, value=float(value), unit=unit)


def _definition(definition_id, link, execution, part):
    base = dict(definition_id=definition_id, report=link.report if link else None,
        interpreter_part_id=link.interpreter_part_id if link else None, local_frame_id=link.local_frame_id if link else None,
        features=(), geometry_json=None, face_count=0, recognized_faces=0, unresolved_faces=0,
        description_only_faces=0, boundary_labeled_faces=0, unclassified_faces=0)
    if link is None or execution.status != "executed":
        return DefinitionFeatures(**base, status="unavailable", issues=(execution.issue if execution else "No current definition geometry mapping",))
    if part is None:
        return DefinitionFeatures(**base, status="unavailable", issues=("Mapped part was not returned by actual input execution",))
    geometry = part["geometry"]
    base["geometry_json"] = _encoded(geometry)
    if geometry.get("interpretation_status") == "failed":
        return DefinitionFeatures(**base, status="unavailable", issues=("Definition geometry execution failed: " + _encoded(geometry.get("issues", [])),))
    _geometry_valid(geometry, link.interpreter_part_id)
    features = []
    for family, key in (("hole", "hole_features"), ("surface", "surface_features"), ("exterior", "external_forms")):
        for feature in geometry[key]:
            if family == "hole":
                if feature["classification"] not in {"through", "blind", "unresolved"}:
                    raise ValueError("Unsupported hole classification")
                status = "unresolved" if feature["classification"] == "unresolved" else "recognized"
            else:
                if feature["status"] not in {"recognized", "unresolved"}:
                    raise ValueError("Unsupported recognizer status")
                status = "geometry_description_only" if feature["status"] == "recognized" and feature.get("interpretation_level") == "geometry_description" else feature["status"]
            members = tuple(feature["face_ids"])
            related_edges = tuple(e["id"] for e in geometry["edges"] if set(e["face_ids"]) & set(members))
            identity = sha256(_encoded([definition_id, link.report.model_dump(mode="json"), feature["id"], feature]).encode()).hexdigest()
            features.append(OwnedFeature(feature_id="cad-feature-" + identity, native_id=feature["id"], definition_id=definition_id,
                local_frame_id=link.local_frame_id, family=family, kind=feature.get("kind", "hole"), status=status,
                face_ids=members, edge_ids=related_edges, dimensions=tuple(_dimensions(feature)), observations_json=_encoded(feature)))
    counts = geometry["feature_coverage"]["counts"]
    base.update(features=tuple(features), face_count=len(geometry["faces"]), recognized_faces=counts.get("recognized_feature", 0),
        unresolved_faces=counts.get("unresolved_candidate", 0), description_only_faces=counts.get("geometry_description_only", 0),
        boundary_labeled_faces=counts.get("boundary_labeled", 0), unclassified_faces=counts.get("unclassified_feature_role", 0))
    issues = tuple(_encoded(x) for x in geometry.get("issues", []))
    partial = geometry.get("interpretation_status") != "complete_geometry_observations" or bool(issues) or any(f.status == "unresolved" for f in features)
    return DefinitionFeatures(**base, status="partial" if partial else "reported", issues=issues)


def _point(matrix, vector, direction=False):
    return tuple(fsum([matrix[4*r+k] * vector[k] for k in range(3)] + ([] if direction else [matrix[4*r+3]])) for r in range(3))


def _sub(a, b):
    return tuple(x-y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _relation(query, request, definitions, placements, occurrences):
    world = request.catalog.request.structure.request.world_frame_id
    base = dict(query=query, occurrence_ids=query.occurrence_ids, world_frame_id=world)
    entries = [occurrences[i] for i in query.occurrence_ids]
    if any(o.effective_configuration_state != "active" for o in entries):
        return RelationObservation(**base, status="unassessed", detail="Suppressed or configuration-unresolved participant")
    if any(o.occurrence_id not in placements or o.definition_id not in definitions or definitions[o.definition_id].geometry_json is None or definitions[o.definition_id].status == "unavailable" for o in entries):
        return RelationObservation(**base, status="unassessed", detail="Missing geometry, world placement or explicit geometry-to-occurrence frame binding")
    poses = tuple(RigidPose(parent_frame_id=world, child_frame_id=placements[o.occurrence_id].occurrence_from_geometry.child_frame_id,
        matrix=structure._product(o.world_transform.matrix, placements[o.occurrence_id].occurrence_from_geometry.matrix)) for o in entries)
    base["world_geometry_poses"] = poses
    tolerance = request.settings.relation_distance_tolerance_mm
    angular = request.settings.relation_direction_tolerance
    if query.kind == "world_envelope_separation":
        envelopes = []
        for o, pose in zip(entries, poses):
            bounds = _json(definitions[o.definition_id].geometry_json).get("bounds_local_mm")
            if bounds is None:
                return RelationObservation(**base, status="unassessed", detail="A participant has no finite local envelope")
            corners = [_point(pose.matrix, p) for p in product(*zip(bounds["min"], bounds["max"]))]
            envelopes.append((tuple(min(p[i] for p in corners) for i in range(3)), tuple(max(p[i] for p in corners) for i in range(3))))
        a, b = envelopes
        lower = hypot(*(max(0., a[0][i]-b[1][i], b[0][i]-a[1][i]) for i in range(3)))
        return RelationObservation(**base, status="observed", measurements=(Dimension(path="world_aabb_separation_lower_bound", value=lower, unit="mm"),),
            detail="Conservative envelope separation at these poses; zero means actual solid clearance undetermined, not collision/contact")
    if query.kind == "regular_translation_pattern":
        if len({o.definition_id for o in entries}) != 1:
            return RelationObservation(**base, status="not_observed", detail="Participants do not share one definition")
        rotation = tuple(poses[0].matrix[4*r+c] for r in range(3) for c in range(3))
        same = all(max(abs(p.matrix[4*r+c]-rotation[3*r+c]) for r in range(3) for c in range(3)) <= angular for p in poses)
        origins = [_point(p.matrix, (0., 0., 0.)) for p in poses]
        steps = [_sub(b, a) for a, b in zip(origins, origins[1:])]
        spacing = hypot(*steps[0])
        regular = same and spacing > tolerance and all(hypot(*_sub(s, steps[0])) <= tolerance for s in steps[1:])
        return RelationObservation(**base, status="observed" if regular else "not_observed",
            measurements=(Dimension(path="first_translation_spacing", value=spacing, unit="mm"),),
            detail="Ordered same-definition equal nonzero translations with equal orientation" if regular else "No regular translation under the requested order/tolerances")
    axes, selected = [], []
    for occurrence, pose, native_id in zip(entries, poses, query.feature_native_ids):
        feature = next((f for f in definitions[occurrence.definition_id].features if f.native_id == native_id), None)
        if feature is None or feature.status != "recognized":
            return RelationObservation(**base, status="unassessed", detail="Axis selector is absent or not a recognized feature")
        raw = _json(feature.observations_json)
        if "axis_origin_mm" not in raw or "axis_direction" not in raw:
            return RelationObservation(**base, status="unassessed", detail="Selected feature has no explicit analytic axis")
        origin = _point(pose.matrix, raw["axis_origin_mm"])
        direction = _point(pose.matrix, raw["axis_direction"], True)
        length = hypot(*direction)
        if not isfinite(length) or length == 0:
            return RelationObservation(**base, status="unassessed", detail="Invalid analytic axis")
        axes.append((origin, tuple(x/length for x in direction)))
        selected.append(feature.feature_id)
    offset = hypot(*_cross(_sub(axes[1][0], axes[0][0]), axes[0][1]))
    parallel = hypot(*_cross(axes[0][1], axes[1][1])) <= angular
    return RelationObservation(**base, status="observed" if parallel and offset <= tolerance else "not_observed", feature_ids=tuple(selected),
        measurements=(Dimension(path="axis_offset_to_first_line", value=offset, unit="mm"),), detail="Analytic axis comparison only; no inferred mate/joint")


def _derive(request, executions):
    reports = {r.record_id: r for r in request.catalog.request.interpreter_reports}
    links = {l.definition_id: l for l in request.catalog.request.geometry_links}
    expected_reports = sorted({l.report.record_id for l in links.values()})
    if [e.report.record_id for e in executions] != expected_reports or any(e.report != reports[e.report.record_id].as_reference() for e in executions):
        raise ValueError("Execution inventory does not match current mapped interpreter inputs")
    by_report = {e.report.record_id: e for e in executions}
    parts_by_report = {e.report.record_id: {p["id"]: p for p in _json(e.parts_json)}
        for e in executions if e.status == "executed"}
    definitions = tuple(_definition(d.definition.definition_id, links.get(d.definition.definition_id),
        by_report[links[d.definition.definition_id].report.record_id] if d.definition.definition_id in links else None,
        parts_by_report.get(links[d.definition.definition_id].report.record_id, {}).get(links[d.definition.definition_id].interpreter_part_id)
        if d.definition.definition_id in links else None) for d in request.catalog.catalog.definitions)
    if sum(d.face_count + len(d.features) for d in definitions) > request.settings.max_records:
        raise ValueError("Feature output record budget exceeded; no silent truncation")
    by_definition = {d.definition_id: d for d in definitions}
    placements = {p.occurrence_id: p for p in request.placements}
    occurrences = {o.occurrence.occurrence_id: o.occurrence for o in request.catalog.catalog.occurrences}
    relations = []
    for index, query in enumerate(request.relations):
        if index >= request.settings.max_relation_evaluations:
            result = RelationObservation(query=query, status="budget_exhausted", occurrence_ids=query.occurrence_ids,
                world_frame_id=request.catalog.request.structure.request.world_frame_id, detail="Relation evaluation budget exhausted; query unchecked")
        else:
            try:
                result = _relation(query, request, by_definition, placements, occurrences)
            except (ValueError, OverflowError, TypeError, KeyError, IndexError) as exc:
                result = RelationObservation(query=query, status="unassessed", occurrence_ids=query.occurrence_ids,
                    world_frame_id=request.catalog.request.structure.request.world_frame_id, detail="Relation geometry cannot be evaluated: " + str(exc))
        relations.append(result)
    dc, rc = Counter(d.status for d in definitions), Counter(r.status for r in relations)
    coverage = FeatureCoverage(definition_count=len(definitions), reported_definitions=dc["reported"], partial_definitions=dc["partial"],
        unavailable_definitions=dc["unavailable"], input_executions=sum(e.status in {"executed", "failed"} for e in executions),
        relation_queries=len(relations), evaluated_relations=rc["observed"]+rc["not_observed"], unassessed_relations=rc["unassessed"],
        budget_exhausted_relations=rc["budget_exhausted"])
    return FeatureData(definitions=definitions, relations=tuple(relations), coverage=coverage)


class FeatureResult(FeatureRecord):
    implementation_revision: Literal["wi-cad-feature-recognition-1"] = IMPLEMENTATION_REVISION
    request: FeatureRequest
    executions: tuple[InputExecution, ...]
    features: FeatureData

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id != self.request.record_id + ":features" or self.revision != self.request.revision:
            raise ValueError("Feature identity differs from request")
        if self.features != _derive(self.request, self.executions):
            raise ValueError("Feature snapshot differs from executions, ownership, coverage or relationships")
        return self

    def assert_current(self, request: FeatureRequest) -> None:
        if self.request.as_reference() != FeatureRequest.model_validate(request).as_reference():
            raise ValueError("Stale feature settings, engine, catalogue or relation scope")


@dataclass(frozen=True)
class FeaturePackage:
    result: FeatureResult
    catalog: catalog.CatalogPackage

    def assert_current(self, request: FeatureRequest) -> None:
        reload_part_features(self.result.model_dump_json(), request, self.catalog)


def _parent(request, package):
    current = catalog.reload_part_catalog(package.result.model_dump_json(), request.catalog.request,
        package.structure, package.metadata, package.bom_originals)
    if current.result.as_reference() != request.catalog.as_reference():
        raise ValueError("Feature catalogue differs from the supplied current package")
    if request.engine != engine_stamp():
        raise ValueError("Feature runtime/code differs from the requested engine stamp")
    return current


def _execute(request, package):
    source = package.structure.source
    used = {link.report.record_id for link in request.catalog.request.geometry_links}
    reports = sorted((r for r in request.catalog.request.interpreter_reports if r.record_id in used), key=lambda r: r.record_id)
    assets = {a.artifact.artifact_id: a for a in source.result.geometry.assets} if source.result.geometry else {}
    formats = {f.source_id: f.detection.format for f in source.result.request.intake.files}
    executions, attempted = [], 0
    for report in reports:
        base = dict(report=report.as_reference())
        if report.input_artifact:
            content = source.artifacts[report.input_artifact.artifact_id]
            format_name = assets[report.input_artifact.artifact_id].format
        else:
            content = source.originals[report.source.source_id]
            format_name = formats[report.source.source_id]
        if not request.engine.available:
            execution = InputExecution(**base, status="runtime_unavailable", issue=request.engine.issue or "CAD runtime unavailable")
        elif (format_name or "").lower() not in {"step", "stp", "step_part21"}:
            execution = InputExecution(**base, status="unsupported_input", issue="Current executable input adapter accepts STEP only; no format conversion assumed")
        elif attempted >= request.settings.max_input_executions:
            execution = InputExecution(**base, status="budget_exhausted", issue="Input execution budget exhausted; geometry unchecked")
        else:
            attempted += 1
            try:
                with TemporaryDirectory(prefix="wi-feature-") as temporary:
                    path = Path(temporary) / "geometry.step"
                    path.write_bytes(content)
                    doc = interpreter.interpret_cad(path)
                expected = report.input_artifact.content_sha256 if report.input_artifact else report.source.content_sha256
                if doc["source"]["sha256"] != expected:
                    raise ValueError("Executed input source hash mismatch")
                execution = InputExecution(**base, status="executed", parts_json=_encoded([{"id": p["id"], "geometry": p["geometry"]} for p in doc["parts"]]))
            except Exception as exc:
                execution = InputExecution(**base, status="failed", issue="Input execution failed: " + type(exc).__name__ + ": " + str(exc))
        executions.append(execution)
    return tuple(executions)


def build_part_features(request: FeatureRequest, package: catalog.CatalogPackage) -> FeaturePackage:
    request = FeatureRequest.model_validate(request)
    current = _parent(request, package)
    executions = _execute(request, current)
    return FeaturePackage(FeatureResult(record_id=request.record_id + ":features", revision=request.revision,
        request=request, executions=executions, features=_derive(request, executions)), current)


def reload_part_features(serialized: str | bytes, current_request: FeatureRequest, package: catalog.CatalogPackage) -> FeaturePackage:
    result = FeatureResult.model_validate_json(serialized)
    result.assert_current(current_request)
    # Re-execution establishes source/engine-bound kernel evidence; a self-consistent edited JSON result is insufficient.
    rebuilt = build_part_features(current_request, package)
    if result != rebuilt.result:
        raise ValueError("Feature snapshot differs from actual current source/kernel execution")
    return rebuilt


def safety_geometry_input(package: FeaturePackage, current_request: FeatureRequest):
    """Register current geometry evidence with the existing safety owner; create no hazard facts."""
    from osha_safety_bridge import EntityKey, SafetyInput
    current = reload_part_features(package.result.model_dump_json(), current_request, package.catalog)
    adapter = current.catalog.structure.source.result
    source_ids = {m.file.source.source_id for m in adapter.request.intake.manifest}
    sources = tuple(s for s in adapter.request.intake.request.context.sources if s.source_id in source_ids)
    return SafetyInput(record=current.result.as_reference(), sources=sources,
        entities=tuple(EntityKey(kind="occurrence", target_id=o.occurrence.occurrence_id) for o in current.catalog.result.catalog.occurrences))
