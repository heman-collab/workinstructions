"""Planning scene adapter: source-bound scene evidence and reusable local geometry.

Matching, extraction, feature recognition and engineering acceptance stay with
their owners. A scene contains the retained source population, not an installed
assembly state. Runtime shapes are definition-local in mm; consumers use the
explicit world_geometry_pose exactly once.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Callable, Literal, Mapping, Self
from weakref import WeakKeyDictionary

from pydantic import Field, model_validator

import cad_assembly_structure as structure
import cad_feature_recognition as features
import cad_interpretation_coverage as coverage_owner
import cad_mating_analysis as geometry_owner
import cad_part_catalog as catalogue
import universal_cad_interpreter as interpreter
from . import cad_bom_matcher as matching_owner, cad_entry, plan
from .assembly_contracts import (
    AssemblyModel, ContractContext, FrameDefinition, InputSnapshot, Occurrence,
    RecordReference, RigidPose, SourceBinding, SourceRecord, VersionedRecord,
)
from .contract_core import ContractModel, Identifier, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Planning scene adapter"
OWNER_ID = "wi_scene"
IMPLEMENTATION_REVISION = "wi-planning-scene-1"


def _encoded(value):
    if isinstance(value, ContractModel): value = value.model_dump(mode="json")
    return canonical_json_bytes(value).decode("utf-8")


def _bind(table, key, value, label):
    if key in table and table[key] != value: raise ValueError("Conflicting " + label + ": " + str(key))
    table[key] = value


class SceneRecord(VersionedRecord):
    schema_version: Literal["planning-scene/1"] = "planning-scene/1"


class SceneEngine(ContractModel):
    owner_sha256: Sha256
    materializer_sha256: Sha256
    geometry: features.EngineStamp

    @property
    def kernel_version(self):
        return self.geometry.ocp_version or "unavailable"


def engine_stamp() -> SceneEngine:
    return SceneEngine(owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        materializer_sha256=sha256(Path(geometry_owner.__file__).read_bytes()).hexdigest(),
        geometry=features.engine_stamp())


class SceneConsumer(ContractModel):
    consumer_id: Identifier
    occurrence_ids: tuple[Identifier, ...] | None = None
    inputs: Annotated[tuple[Literal["geometry", "mapping", "quantity"], ...], Field(min_length=1)] = ("geometry", "mapping", "quantity")

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique(self.inputs, "scene consumer inputs")
        if self.occurrence_ids is not None: unique(self.occurrence_ids, "scene consumer occurrences")
        return self


class SceneRequest(SceneRecord):
    context: ContractContext
    catalog: catalogue.CatalogResult
    matching: matching_owner.MatchingResult
    coverage: coverage_owner.CoverageResult
    sources: tuple[SourceRecord, ...]
    placements: tuple[features.GeometryPlacement, ...] = ()
    engine: SceneEngine
    consumers: tuple[SceneConsumer, ...] = (SceneConsumer(consumer_id="planning"),)
    max_records: PositiveInteger = 100000

    @model_validator(mode="after")
    def bindings(self) -> Self:
        sr = self.catalog.request.structure
        if self.matching.request.structure.as_reference() != sr.as_reference():
            raise ValueError("Scene matcher and catalogue refer to different structure snapshots")
        owners = {o.owner:o.result for o in self.coverage.coverage.owners}
        if owners.get("structure") != sr.as_reference() or owners.get("catalogue") != self.catalog.as_reference():
            raise ValueError("Scene requires coverage of this exact structure and catalogue")
        refs = {r.record_id:r for r in self.context.dependencies}
        sources = {s.source_id:s for s in self.context.sources}
        for result in (self.catalog, self.matching, self.coverage):
            if refs.get(result.record_id) != result.as_reference(): raise ValueError("Missing/stale scene parent evidence")
        for context in (self.catalog.request.current_context, self.matching.request.context):
            if context:
                for source in context.sources:
                    if sources.get(source.source_id) != source: raise ValueError("Scene source differs from parent evidence")
                for ref in context.dependencies:
                    if refs.get(ref.record_id) != ref: raise ValueError("Missing/stale inherited scene evidence")
        for source in self.coverage.coverage.sources:
            if sources.get(source.source_id) != source: raise ValueError("Coverage source is absent/stale in current scene")
        source_records = {s.source_id:s for s in self.sources}
        unique((s.source_id for s in self.sources), "scene source records")
        required = {f.file.source.source_id:f.file.source for f in sr.request.adapter.request.intake.manifest}
        for key, original in required.items():
            if source_records.get(key) != original: raise ValueError("Scene must preserve intake source records")
        bom = self.matching.request.bom
        if bom.source.source_id not in source_records or source_records[bom.source.source_id].kind != "bom":
            raise ValueError("Scene requires its prepared BOM source record")
        for source in self.sources:
            if source.availability == "available" and sources.get(source.source_id) != SourceBinding(
                    source_id=source.source_id, revision=source.revision, content_sha256=source.content_sha256):
                raise ValueError("Scene source record differs from its current source binding")
        if sources.get(bom.source.source_id) != bom.source: raise ValueError("Scene BOM source differs from matching")
        occurrences = {o.occurrence_id:o for o in sr.structure.occurrences}
        links = {l.definition_id:l for l in self.catalog.request.geometry_links}
        unique((p.occurrence_id for p in self.placements), "scene placements")
        for placement in self.placements:
            occurrence = occurrences.get(placement.occurrence_id)
            link = links.get(occurrence.definition_id) if occurrence else None
            pose = occurrence.world_transform if occurrence else None
            if not link or not pose: raise ValueError("Scene placement requires an existing definition and resolved world pose")
            mapping = placement.occurrence_from_geometry
            if (mapping.parent_frame_id, mapping.child_frame_id) != (pose.child_frame_id, link.local_frame_id):
                raise ValueError("Scene mapping must connect the exact occurrence and geometry frames")
            if any(refs.get(r.record_id) != r for r in placement.evidence): raise ValueError("Stale geometry mapping evidence")
        unique((c.consumer_id for c in self.consumers), "scene consumers")
        for consumer in self.consumers:
            if consumer.occurrence_ids is not None and not set(consumer.occurrence_ids) <= occurrences.keys():
                raise ValueError("Scene consumer contains unknown physical occurrence IDs")
        if len(occurrences) + len(links) + len(bom.rows) + len(self.placements) > self.max_records:
            raise ValueError("Scene record budget exceeded; no silent truncation")
        return self


class GeometryRecord(ContractModel):
    definition_id: Identifier
    source: SourceBinding
    report: RecordReference
    input_artifact: RecordReference | None = None
    input_sha256: Sha256
    interpreter_part_id: Identifier
    local_frame_id: Identifier
    geometry_reference: Text
    resource_id: Identifier
    kernel_version: Text
    basis: Literal["geometry_local"] = "geometry_local"
    length_unit: Literal["mm"] = "mm"
    normalization_basis: Text
    registry_sha256: Sha256
    status: Literal["loaded", "unavailable"]
    issue: Text | None = None

    @model_validator(mode="after")
    def availability(self) -> Self:
        if (self.status == "loaded") != (self.issue is None): raise ValueError("Missing geometry requires its explicit reason")
        return self


class GeometryReceipt(SceneRecord):
    catalog: RecordReference
    engine: SceneEngine
    geometry: tuple[GeometryRecord, ...]


@dataclass(frozen=True, eq=False)
class LiveGeometryCache:
    """Process-local source verification; only the materializer mints a usable cache.

    Serialized reports are not live handles or proof that a supplied shape came
    from particular source bytes. The process registry binds this cache object,
    its receipt and its original shape identities; content is checked on reuse.
    """
    receipt: GeometryReceipt
    handles: Mapping[str, object]


_LIVE: WeakKeyDictionary = WeakKeyDictionary()


@dataclass(frozen=True)
class SceneRuntime:
    catalog: catalogue.CatalogPackage
    matching: matching_owner.MatchingPackage
    loaded: LiveGeometryCache | None = None


def _parents(request, runtime):
    if request.engine != engine_stamp(): raise ValueError("Scene/kernel/materializer implementation is stale")
    if request.coverage.request.owner_sha256 != coverage_owner.owner_stamp(): raise ValueError("Coverage owner implementation is stale")
    if not isinstance(runtime, SceneRuntime): raise ValueError("Scene requires typed current runtime packages")
    if not isinstance(runtime.catalog, catalogue.CatalogPackage) or not isinstance(runtime.matching, matching_owner.MatchingPackage):
        raise ValueError("Scene runtime requires current catalogue and matcher packages")
    cp = catalogue.reload_part_catalog(runtime.catalog.result.model_dump_json(), request.catalog.request,
        runtime.catalog.structure, runtime.catalog.metadata, runtime.catalog.bom_originals)
    mp = matching_owner.reload_matching(runtime.matching.result.model_dump_json(), request.matching.request,
        runtime.matching.structure, runtime.matching.metadata, runtime.matching.bom_originals)
    if cp.result.as_reference() != request.catalog.as_reference() or mp.result.as_reference() != request.matching.as_reference():
        raise ValueError("Runtime scene parents differ from requested artifacts")
    # Coverage is an immutable source-owner evidence summary, not a request to
    # repeat every recognition/physical analysis. Its own model verifies exact
    # derivation and parent closure; live geometry is independently checked below.
    coverage_owner.CoverageResult.model_validate_json(request.coverage.model_dump_json())
    return cp, mp


def _geometry_specs(request):
    reports = {r.record_id:r for r in request.catalog.request.interpreter_reports}
    assets = {a.artifact.artifact_id:a for a in request.catalog.request.structure.request.adapter.geometry.assets} if request.catalog.request.structure.request.adapter.geometry else {}
    specs = []
    for link in request.catalog.request.geometry_links:
        report = reports[link.report.record_id]
        doc = json.loads(report.report_json)
        raw = next(p["geometry"] for p in doc["parts"] if p["id"] == link.interpreter_part_id)
        digest = report.input_artifact.content_sha256 if report.input_artifact else report.source.content_sha256
        artifact_ref = plan.record_reference(report.input_artifact, report.input_artifact.artifact_id, report.revision) if report.input_artifact else None
        identity = sha256(canonical_json_bytes(dict(definition=link.definition_id, source=report.source.model_dump(mode="json"),
            report=report.as_reference().model_dump(mode="json"), artifact=artifact_ref.model_dump(mode="json") if artifact_ref else None,
            part=link.interpreter_part_id, frame=link.local_frame_id, engine=request.engine.model_dump(mode="json")))).hexdigest()
        asset = assets.get(report.input_artifact.artifact_id) if report.input_artifact else None
        base = dict(definition_id=link.definition_id, source=report.source, report=report.as_reference(), input_artifact=artifact_ref,
            input_sha256=digest, interpreter_part_id=link.interpreter_part_id, local_frame_id=link.local_frame_id,
            geometry_reference="scene-geometry:"+identity, resource_id="scene-resource:"+identity,
            kernel_version=request.engine.kernel_version, normalization_basis=asset.normalization_basis if asset else "Original STEP interpreted and materialized with explicit MM output normalization",
            registry_sha256=sha256(canonical_json_bytes(raw)).hexdigest())
        specs.append((base, report, raw))
    return specs


def _registry_comparison(value):
    """Side openings are an inventory, emitted by set-based wall traversal.

    Preserve every entry (including multiplicity), face identity and exact
    measurement. Only the order of that specific inventory is immaterial.
    The original report and its source fingerprint remain unchanged.
    """
    result = dict(value)
    if 'surface_features' in value:
        result['surface_features'] = [dict(feature,
            side_openings=sorted(feature['side_openings'], key=canonical_json_bytes))
            if 'side_openings' in feature else feature for feature in value['surface_features']]
    return canonical_json_bytes(result)


def _registry_check(shape, record, original=None):
    current = interpreter.interpret_geometry(shape, record.interpreter_part_id)
    if sha256(canonical_json_bytes(current)).hexdigest() != record.registry_sha256:
        if (original is not None
                and sha256(canonical_json_bytes(original)).hexdigest() == record.registry_sha256
                and _registry_comparison(current) == _registry_comparison(original)):
            return
        raise ValueError("Live geometry differs from the source-bound interpreter registry")


def materialize_scene_geometry(request: SceneRequest, runtime: SceneRuntime) -> LiveGeometryCache:
    """Import each verified STEP input once, keeping definition-local shapes.

    Uses the existing interpreter traversal/materializer; no CAD identity,
    extraction, matching or physical acceptance algorithm is replaced here.
    """
    request = SceneRequest.model_validate(request)
    cp, _ = _parents(request, runtime)
    imported = {}; handles = {}; records = []
    source = cp.structure.source
    for base, report, raw in _geometry_specs(request):
        issue = None
        if not request.engine.geometry.available: issue = request.engine.geometry.issue or "CAD runtime unavailable"
        asset = next((a for a in source.result.geometry.assets if report.input_artifact and a.artifact == report.input_artifact), None) if source.result.geometry else None
        assessment = next(f for f in source.result.request.intake.files if f.source_id == report.source.source_id)
        fmt = asset.format if asset else assessment.detection.format
        if fmt not in {"step", "stp", "step_part21"}: issue = "No scene materializer for verified geometry format: " + str(fmt)
        if raw.get("interpretation_status") == "failed": issue = "Source interpreter geometry execution failed"
        if issue is None:
            key = (report.source, base["input_sha256"])
            if key not in imported:
                try:
                    content = source.artifacts[report.input_artifact.artifact_id] if report.input_artifact else source.originals[report.source.source_id]
                    if sha256(content).hexdigest() != base["input_sha256"]: raise ValueError("Geometry byte hash differs from report")
                    imported[key] = geometry_owner._read_step_shapes(content)
                except Exception as exc:
                    imported[key] = type(exc).__name__ + ": " + str(exc)
            try:
                if isinstance(imported[key], str): raise ValueError(imported[key])
                shape = imported[key].get(base["interpreter_part_id"])
                if shape is None: raise ValueError("Mapped part ID absent from materialized source registry")
                record = GeometryRecord(**base, status="loaded")
                _registry_check(shape, record, raw)
                handles[record.resource_id] = shape
            except Exception as exc:
                issue = "Geometry materialization/registry validation failed: " + type(exc).__name__ + ": " + str(exc)
        records.append(GeometryRecord(**base, status="unavailable" if issue else "loaded", issue=issue))
    receipt = GeometryReceipt(record_id=request.catalog.record_id+":scene-geometry", revision=request.catalog.revision,
        catalog=request.catalog.as_reference(), engine=request.engine, geometry=tuple(records))
    cache = LiveGeometryCache(receipt, MappingProxyType(handles))
    _LIVE[cache] = (receipt.as_reference(), tuple((key, id(value)) for key,value in handles.items()))
    return cache


def _checked_cache(request, cache):
    if not isinstance(cache, LiveGeometryCache) or cache not in _LIVE:
        raise ValueError("Geometry cache lacks process-local source verification; materialize verified bytes")
    manifest = (cache.receipt.as_reference(), tuple((key,id(value)) for key,value in cache.handles.items()))
    if _LIVE[cache] != manifest: raise ValueError("Live geometry receipt/handle identity was changed")
    if cache.receipt.catalog != request.catalog.as_reference() or cache.receipt.engine != request.engine:
        raise ValueError("Stale live geometry catalogue/kernel binding")
    specs = _geometry_specs(request)
    if len(specs) != len(cache.receipt.geometry): raise ValueError("Live geometry definition inventory differs")
    for (base, _, raw), record in zip(specs, cache.receipt.geometry, strict=True):
        if GeometryRecord(**base, status=record.status, issue=record.issue) != record: raise ValueError("Live geometry frame/source/report binding differs")
        if record.status == "loaded": _registry_check(cache.handles[record.resource_id], record, raw)
    return cache


class SceneOccurrence(ContractModel):
    original: structure.PartOccurrence
    geometry_reference: Text | None
    world_geometry_pose: RigidPose | None
    issues: tuple[Text, ...]


class SceneAvailability(ContractModel):
    query: SceneConsumer
    status: Literal["inputs_available", "missing_inputs"]
    blocking_occurrence_ids: tuple[Identifier, ...]
    issues: tuple[Text, ...]
    authority: Literal["consumer_input_availability_only"] = "consumer_input_availability_only"


def _occurrences(request, geometry):
    by_definition = {g.definition_id:g for g in geometry}
    placements = {p.occurrence_id:p for p in request.placements}
    output = []
    # These channels are source-owned. The scene can resolve geometry placement
    # with its new explicit mapping, but cannot resolve unknown source units or
    # hierarchy merely because a shape happened to load.
    source_availability = coverage_owner._consumer(coverage_owner.ConsumerQuery(
        consumer_id="scene-source-inputs",inputs=("inventory","hierarchy","units","placement")),
        request.catalog.request.structure.structure.occurrences,request.coverage.coverage.rows)
    for original in request.catalog.request.structure.structure.occurrences:
        issues = []
        record = by_definition.get(original.definition_id)
        mapping = placements.get(original.occurrence_id)
        pose = None
        if original.definition_id is None: issues.append("Physical occurrence definition unresolved")
        if original.parent_status == "unresolved": issues.append("Source hierarchy parent unresolved")
        if original.world_transform is None: issues.append("Occurrence world frame unresolved")
        if original.effective_configuration_state != "active": issues.append("Occurrence configuration is " + original.effective_configuration_state)
        for available in source_availability.inputs:
            if available.occurrence_id == original.occurrence_id and available.status in {"unavailable","not_assessed","outside_scope"}:
                issues.append("Source "+available.input+" input is "+available.status)
        if record is None or record.status != "loaded": issues.append(record.issue if record else "No explicit current geometry link for this definition")
        if mapping is None: issues.append("Explicit geometry-to-occurrence frame mapping missing")
        elif original.world_transform:
            try:
                pose = RigidPose(parent_frame_id=original.world_transform.parent_frame_id, child_frame_id=mapping.occurrence_from_geometry.child_frame_id,
                    matrix=structure._product(original.world_transform.matrix, mapping.occurrence_from_geometry.matrix))
            except (ValueError, OverflowError) as exc: issues.append("World geometry frame composition failed: " + str(exc))
        output.append(SceneOccurrence(original=original, geometry_reference=record.geometry_reference if record and record.status == "loaded" else None,
            world_geometry_pose=pose, issues=tuple(issues)))
    return tuple(output)


def _availability(request, occurrences):
    matches = {m.occurrence_id:m for m in request.matching.matching.occurrences}
    out = []
    for query in request.consumers:
        selected = tuple(o for o in occurrences if query.occurrence_ids is None or o.original.occurrence_id in query.occurrence_ids)
        whole_population = query.occurrence_ids is None or set(query.occurrence_ids) == {o.original.occurrence_id for o in occurrences}
        blocked = set(); issues = []
        if not selected: issues.append("No retained occurrences in requested consumer scope")
        for occurrence in selected:
            key = occurrence.original.occurrence_id
            if "geometry" in query.inputs and occurrence.issues:
                blocked.add(key); issues.extend(key+": "+s for s in occurrence.issues)
            if "mapping" in query.inputs and matches[key].status != "matched":
                blocked.add(key); issues.append(key+": CAD/BOM association is "+matches[key].status)
            if "mapping" in query.inputs:
                for comparison in request.matching.matching.property_comparisons:
                    if comparison.occurrence_id == key and comparison.status in {"conflict","unresolved"}:
                        blocked.add(key); issues.append(key+": linked CAD/BOM property comparison is "+comparison.status+" ("+comparison.record_id+")")
        if "mapping" in query.inputs and whole_population and request.matching.matching.unmatched_bom_row_ids:
            issues.append("Supplied BOM rows have no resolved CAD association")
        if "quantity" in query.inputs:
            population = {o.original.occurrence_id for o in selected}
            quantities = {q.bom_row_id:q for q in request.matching.matching.quantities}
            for key in sorted(population):
                match = matches[key]
                quantity = quantities.get(match.bom_row_id)
                if match.status != "matched" or quantity is None:
                    blocked.add(key); issues.append(key+": no resolved BOM row quantity applies to this occurrence")
                elif quantity.scope is None or key not in quantity.scope.occurrence_ids:
                    blocked.add(key); issues.append(key+": outside the declared quantity reconciliation population")
                elif quantity.status != "balanced_in_declared_scope":
                    blocked.add(key); issues.append(key+": quantity reconciliation is "+quantity.status)
            if whole_population:
                for row in request.matching.request.bom.rows:
                    quantity = quantities.get(row.row_id)
                    if quantity is None or quantity.status != "balanced_in_declared_scope":
                        issues.append(row.row_id+": supplied BOM row quantity is unresolved or mismatched")
        out.append(SceneAvailability(query=query,status="missing_inputs" if issues else "inputs_available",
            blocking_occurrence_ids=tuple(o.original.occurrence_id for o in selected if o.original.occurrence_id in blocked),issues=tuple(dict.fromkeys(issues))))
    return tuple(out)


def _model(request, occurrences):
    # Preserve the full inventory in the result regardless of representability.
    # Shared Occurrence requires a real definition and the coordinator requires
    # a live binding for every returned occurrence. No placeholder/dropped part.
    if not occurrences or any(o.original.definition_id is None or o.original.parent_status == "unresolved" or
            o.original.world_transform is None or o.geometry_reference is None or o.world_geometry_pose is None for o in occurrences): return None
    world = request.catalog.request.structure.request.world_frame_id
    frames = {world:FrameDefinition(frame_id=world)}
    records = []
    for item in occurrences:
        original = item.original
        pose = original.world_transform
        frame = FrameDefinition(frame_id=pose.child_frame_id, parent_frame_id=world, placement=pose)
        _bind(frames, frame.frame_id, frame, "physical occurrence frame")
        records.append(Occurrence(occurrence_id=original.occurrence_id, definition_id=original.definition_id,
            source_id=original.source.source.source_id, parent_occurrence_id=original.parent_occurrence_id,
            geometry_reference=item.geometry_reference, placement=pose, issues=(*original.issues,*item.issues)))
    return AssemblyModel(record_id=request.record_id+":model",revision=request.revision,context=request.context,
        inputs=InputSnapshot(sources=request.sources,bom_rows=request.matching.request.bom.rows,occurrences=tuple(records),mappings=request.matching.matching.mappings),
        frames=tuple(frames.values()))


class SceneResult(SceneRecord):
    implementation_revision: Literal["wi-planning-scene-1"] = IMPLEMENTATION_REVISION
    request: SceneRequest
    geometry_receipt: GeometryReceipt
    geometry: tuple[GeometryRecord, ...]
    occurrences: tuple[SceneOccurrence, ...]
    availability: tuple[SceneAvailability, ...]
    model: AssemblyModel | None
    limitations: tuple[Text, ...]
    authority: Literal["source_scene_not_installed_state_or_engineering_acceptance"] = "source_scene_not_installed_state_or_engineering_acceptance"

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id != self.request.record_id+":scene" or self.revision != self.request.revision: raise ValueError("Scene identity differs from request")
        if self.geometry != self.geometry_receipt.geometry or self.geometry_receipt.catalog != self.request.catalog.as_reference() or self.geometry_receipt.engine != self.request.engine:
            raise ValueError("Scene geometry receipt differs from its source/kernel/records")
        expected = _occurrences(self.request,self.geometry)
        # Legacy reports iterated a set of quantity IDs, so their diagnostic
        # messages may have a different order in another Python process.
        # Retain the original bytes/fingerprint; compare the same full messages,
        # not their incidental iteration order. All other fields remain exact.
        expected_availability=_availability(self.request,expected)
        def ordered(rows):
            return tuple(row.validated_replace(issues=tuple(sorted(row.issues))) for row in rows)
        if self.occurrences != expected or ordered(self.availability) != ordered(expected_availability) or self.model != _model(self.request,expected):
            raise ValueError("Scene snapshot differs from source occurrences, mappings, availability or frames")
        return self


@dataclass(frozen=True)
class ScenePackage:
    result: SceneResult
    runtime: SceneRuntime
    geometry: Mapping[str, object] = field(default_factory=dict)

    def assert_current(self, request):
        reload_scene(self.result.model_dump_json(),request,self.runtime)


def build_scene(request: SceneRequest, runtime: SceneRuntime) -> ScenePackage:
    request = SceneRequest.model_validate(request)
    cp, mp = _parents(request,runtime)
    checked = SceneRuntime(cp,mp,runtime.loaded)
    cache = _checked_cache(request,runtime.loaded) if runtime.loaded is not None else materialize_scene_geometry(request,checked)
    occurrences = _occurrences(request,cache.receipt.geometry)
    limitations = tuple(dict.fromkeys((*request.catalog.catalog.limitations,*request.matching.matching.limitations,
        *request.coverage.coverage.limitations,"Retained source population and consumer input readiness do not establish assembly completeness, joining, installed state or manufacturing feasibility",
        "Geometry handles are definition-local in mm; use world_geometry_pose once; source occurrence placements and geometry mappings remain separate",
        "Coverage preserves supplied owner evidence and uncertainty; scene preparation does not rerun their feature/physical analyses")))
    result = SceneResult(record_id=request.record_id+":scene",revision=request.revision,request=request,geometry_receipt=cache.receipt,
        geometry=cache.receipt.geometry,occurrences=occurrences,availability=_availability(request,occurrences),model=_model(request,occurrences),limitations=limitations)
    return ScenePackage(result,SceneRuntime(cp,mp,cache),cache.handles)


def reload_scene(serialized: str | bytes, current_request: SceneRequest, runtime: SceneRuntime) -> ScenePackage:
    result = SceneResult.model_validate_json(serialized)
    if result.request.as_reference() != current_request.as_reference(): raise ValueError("Stale scene request/context/source/settings/mapping")
    rebuilt = build_scene(current_request,runtime)
    if result.as_reference() != rebuilt.result.as_reference(): raise ValueError("Scene snapshot differs from current geometry/evidence replay")
    return rebuilt


class SceneHandoff(SceneRecord):
    scene: RecordReference
    request: RecordReference
    context: ContractContext
    matching: matching_owner.MatchingResult
    prepared_bom: plan.BomPreparation
    coverage: RecordReference
    consumer: SceneConsumer
    availability: SceneAvailability
    occurrences: tuple[SceneOccurrence, ...]
    geometry: tuple[GeometryRecord, ...]
    model: RecordReference | None
    limitations: tuple[Text, ...]
    authority: Literal["source_scene_input_only"] = "source_scene_input_only"


def scene_handoff(package: ScenePackage, current_request: SceneRequest, consumer_id: str) -> SceneHandoff:
    result = reload_scene(package.result.model_dump_json(),current_request,package.runtime).result
    available = next((a for a in result.availability if a.query.consumer_id == consumer_id),None)
    if available is None: raise ValueError("Scene consumer must have an explicit current input query")
    selected = tuple(o for o in result.occurrences if available.query.occurrence_ids is None or o.original.occurrence_id in available.query.occurrence_ids)
    definitions = {o.original.definition_id for o in selected}
    return SceneHandoff(record_id=result.record_id+":consumer:"+consumer_id,revision=result.revision,scene=result.as_reference(),request=current_request.as_reference(),
        context=current_request.context,matching=current_request.matching,prepared_bom=current_request.matching.request.bom,coverage=current_request.coverage.as_reference(),
        consumer=available.query,availability=available,occurrences=selected,geometry=tuple(g for g in result.geometry if g.definition_id in definitions),
        model=result.model.as_reference() if result.model else None,limitations=result.limitations)


def _invocation_inputs(invocation, request, runtime):
    call = invocation.call
    if (call.owner_id,call.stage_id) != (OWNER_ID,"scene") or call.operation not in {"prepare","restore_geometry"}:
        raise ValueError("Planning scene binding only owns scene prepare/restore_geometry")
    request.context.assert_current(call.context)
    if request.matching.request.bom != call.bom: raise ValueError("Scene provider changed the coordinator prepared BOM")
    if request.sources != call.instruction.inputs.sources: raise ValueError("Scene provider changed instruction source records")
    versions = {v.component:v.version for v in call.configuration.runtime_versions}
    if versions.get("kernel") != request.engine.kernel_version: raise ValueError("Coordinator and scene kernel versions differ")
    originals = {**runtime.catalog.structure.source.originals,**runtime.matching.bom_originals}
    for source in call.context.sources:
        if source.source_id in originals and (invocation.source_bytes.get(source.source_id) != originals[source.source_id] or sha256(originals[source.source_id]).hexdigest() != source.content_sha256):
            raise ValueError("Scene source bytes differ from captured coordinator source")
    payloads = [d.interpretation for d in call.dependencies if d.interpretation is not None]
    if len(payloads) != 1: raise ValueError("Scene requires the current coordinator interpretation")
    document = json.loads(payloads[0].data_json)
    observations = document.get("observations")
    if not isinstance(observations,list): raise ValueError("Scene provider requires source-bound interpreter observations")
    reports = request.catalog.request.interpreter_reports
    for report in reports:
        expected = json.loads(report.report_json)
        # A converted input has a different byte identity; an original-source
        # observation must never be passed off as its converted report.
        artifact = report.input_artifact.model_dump(mode="json") if report.input_artifact else None
        found = [o for o in observations if o.get("source") == report.source.model_dump(mode="json") and o.get("observation") == expected and o.get("input_artifact") == artifact]
        if len(found) != 1: raise ValueError("Scene interpreter report absent/stale in coordinator interpretation")


def bind_scene(provider: Callable[[cad_entry.CadInvocation], tuple[SceneRequest, SceneRuntime]]) -> cad_entry.CadOwnerBinding:
    """Use explicitly prepared owner packages; never reconstruct matching here."""
    def run(invocation):
        request,runtime = provider(invocation)
        _invocation_inputs(invocation,request,runtime)
        package = build_scene(request,runtime)
        result = package.result
        bindings = tuple(cad_entry.GeometryBinding(resource_id=g.resource_id,source=g.source,geometry_reference=g.geometry_reference,
            kernel_version=g.kernel_version,owner_validation=result.geometry_receipt.as_reference()) for g in result.geometry if g.status == "loaded")
        if invocation.call.operation == "restore_geometry":
            previous = invocation.previous
            if previous is None or previous.scene != result.model or previous.geometry != bindings:
                raise ValueError("Restored scene/model/geometry bindings differ from prepared source scene")
        population = {o.original.occurrence_id for o in result.occurrences}
        planning = [a for a in result.availability if {"geometry","mapping","quantity"} <= set(a.query.inputs) and
            (a.query.occurrence_ids is None or set(a.query.occurrence_ids) == population)]
        ready = result.model is not None and bool(planning) and all(a.status == "inputs_available" for a in planning)
        findings = () if ready else (plan.WorkflowIssue(code="scene_inputs_unresolved",owner_id=OWNER_ID,stage="scene",
            message="Planning scene retains unresolved source, geometry, mapping or quantity inputs; see affected records and consumer availability",blocking=True),)
        payload = plan.OwnerPayload(record_id=result.record_id+":payload",revision=result.revision,owner_schema=result.schema_version,
            data_json=_encoded(result),evidence=(result.as_reference(),request.catalog.as_reference(),request.matching.as_reference(),request.coverage.as_reference()))
        response = cad_entry.CadOwnerResult(record_id="scene-owner:"+invocation.call.record_id,revision=IMPLEMENTATION_REVISION,
            stage_id="scene",owner_id=OWNER_ID,call=invocation.call.as_reference(),context=invocation.call.context,
            outcome="succeeded" if ready else "needs_information",payloads=(payload,),scene=result.model,geometry=bindings,findings=findings)
        return cad_entry.CadOwnerResponse(response,package.geometry)
    stamp = engine_stamp()
    interpreter_hash = next(c.sha256 for c in stamp.geometry.code if c.module == "universal_cad_interpreter")
    versions = (cad_entry.VersionBinding(component="interpreter",version="sha256:"+interpreter_hash),
        cad_entry.VersionBinding(component="kernel",version=stamp.kernel_version))
    return cad_entry.CadOwnerBinding(IMPLEMENTATION_REVISION,run,runtime_versions=versions)
