"""1. Part list and descriptions: source-preserving catalogue, not a BOM matcher."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isclose, isfinite
from types import MappingProxyType
from typing import Annotated, Literal, Mapping, Self

from pydantic import Field, model_validator

import cad_assembly_structure as structure_owner
import cad_metadata_pmi as metadata_owner
from run_records import RunDiagnostic
from work_instruction.assembly_contracts import ArtifactReference, BomRow, ContractContext, OccurrenceMapping, RecordReference, ScopeTarget, SourceBinding, VersionedRecord
from work_instruction.contract_core import ContractModel, FiniteNumber, Identifier, NonnegativeInteger, PositiveInteger, Text, canonical_json_bytes, unique

BUBBLE_NAME = "1. Part list and descriptions"
OWNER_ID = "cad_task_parts"
SCHEMA = "cad-part-catalog/1"
IMPLEMENTATION_REVISION = "wi-cad-part-catalog-1"
Evidence = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
Vector = Annotated[tuple[FiniteNumber, ...], Field(min_length=3, max_length=3)]


class CatalogRecord(VersionedRecord):
    schema_version: Literal["cad-part-catalog/1"] = SCHEMA


class LocalBounds(ContractModel):
    min: Vector
    max: Vector
    size: Vector

    @model_validator(mode="after")
    def consistent(self) -> Self:
        for lower, upper, size in zip(self.min, self.max, self.size):
            span = upper - lower
            if upper < lower or size < 0 or not isfinite(span) or not isclose(size, span, rel_tol=1e-9, abs_tol=1e-9):
                raise ValueError("Local bounds require finite consistent min/max/size")
        return self


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate interpreter JSON key")
        result[key] = value
    return result


def _nonfinite(value):
    raise ValueError("Nonfinite interpreter JSON")


def _float(value):
    number = float(value)
    if not isfinite(number):
        raise ValueError("Nonfinite interpreter JSON")
    return number


def _identifier(value):
    # Reuse the shared identifier validator without accepting coerced numbers.
    return SourceIdentifier(value=value).value


class SourceIdentifier(ContractModel):
    value: Identifier


def _document(serialized: str) -> dict:
    doc = json.loads(serialized, object_pairs_hook=_object, parse_constant=_nonfinite, parse_float=_float)
    if not isinstance(doc, dict) or doc.get("schema_version") != "stonair-universal-cad-interpretation-7":
        raise ValueError("Unsupported universal interpreter report schema")
    if not isinstance(doc.get("units"), dict) or doc["units"].get("length") != "mm":
        raise ValueError("Interpreter local bounds must explicitly use mm")
    source = doc.get("source")
    if not isinstance(source, dict) or not isinstance(source.get("import_mode"), str):
        raise ValueError("Interpreter source and import mode are required")
    parts, instances = doc.get("parts"), doc.get("instances")
    if not isinstance(parts, list) or not isinstance(instances, list):
        raise ValueError("Interpreter parts/instances must be explicit lists")
    if any(not isinstance(p, dict) or "id" not in p for p in (*parts, *instances)):
        raise ValueError("Interpreter parts/instances require object records with IDs")
    identities = unique((_identifier(p["id"]) for p in parts), "interpreter part IDs")
    unique((_identifier(i["id"]) for i in instances), "interpreter occurrence IDs")
    for part in parts:
        if part.get("name") is not None and not isinstance(part["name"], str):
            raise ValueError("Interpreter names must be source strings")
        geometry = part.get("geometry")
        if not isinstance(geometry, dict):
            raise ValueError("Interpreter part requires its geometry report")
        if geometry.get("status") not in {"measured", "requires_geometry_review"} or geometry.get("interpretation_status") not in {
                "complete_geometry_observations", "partial_geometry_observations", "failed"}:
            raise ValueError("Interpreter geometry requires explicit supported extraction statuses")
        if geometry.get("bounds_local_mm") is not None:
            LocalBounds.model_validate(geometry["bounds_local_mm"])
    if any(i.get("part_id") not in identities for i in instances):
        raise ValueError("Interpreter instance references an unknown part")
    return doc


class InterpreterEvidence(CatalogRecord):
    source: SourceBinding
    input_artifact: ArtifactReference | None = None
    report_json: Annotated[Text, Field(max_length=16777216)]

    @model_validator(mode="after")
    def source_report(self) -> Self:
        doc = _document(self.report_json)
        expected = self.input_artifact.content_sha256 if self.input_artifact else self.source.content_sha256
        if doc["source"].get("sha256") != expected:
            raise ValueError("Interpreter input hash differs from its source/artifact binding")
        return self


class DefinitionGeometryLink(ContractModel):
    definition_id: Identifier
    report: RecordReference
    interpreter_part_id: Identifier
    local_frame_id: Identifier
    evidence: Evidence

    @model_validator(mode="after")
    def distinct_evidence(self) -> Self:
        unique((r.record_id for r in self.evidence), "geometry mapping evidence")
        return self


class BomEvidence(CatalogRecord):
    sources: Annotated[tuple[SourceBinding, ...], Field(min_length=1)]
    rows: tuple[BomRow, ...]
    mappings: tuple[OccurrenceMapping, ...] = ()

    @model_validator(mode="after")
    def source_rows(self) -> Self:
        sources = unique((s.source_id for s in self.sources), "BOM sources")
        unique((r.row_id for r in self.rows), "BOM rows")
        unique((m.mapping_id for m in self.mappings), "BOM mappings")
        unique((m.occurrence_id for m in self.mappings if m.occurrence_id is not None), "mapped occurrences")
        if any(row.source_id not in sources for row in self.rows):
            raise ValueError("BOM row requires a retained BOM source binding")
        return self


class CatalogRequest(CatalogRecord):
    structure: structure_owner.StructureResult
    metadata: metadata_owner.MetadataResult | None = None
    bom: BomEvidence | None = None
    interpreter_reports: tuple[InterpreterEvidence, ...] = ()
    geometry_links: tuple[DefinitionGeometryLink, ...] = ()
    current_context: ContractContext | None = None
    max_records: PositiveInteger = 100000

    @model_validator(mode="after")
    def current_bindings(self) -> Self:
        data = self.structure.structure
        definitions = {d.definition_id: d for d in data.definitions}
        occurrences = {o.occurrence_id: o for o in data.occurrences}
        adapter = self.structure.request.adapter
        cad_ids = {m.file.source.source_id for m in adapter.request.intake.manifest}
        cad_sources = {s.source_id: s for s in adapter.request.intake.request.context.sources if s.source_id in cad_ids}
        if self.metadata and self.metadata.request.adapter.as_reference() != adapter.as_reference():
            raise ValueError("Metadata belongs to a different adapter report")
        if len(definitions) + len(occurrences) + (len(self.bom.rows) if self.bom else 0) + len(self.geometry_links) > self.max_records:
            raise ValueError("Catalogue record budget exceeded; no silent truncation")
        unique((r.record_id for r in self.interpreter_reports), "interpreter report IDs")
        unique((link.definition_id for link in self.geometry_links), "geometry-linked definitions")
        unique(((link.report.record_id, link.interpreter_part_id) for link in self.geometry_links), "mapped interpreter parts")
        if (self.bom or self.interpreter_reports or self.geometry_links) and self.current_context is None:
            raise ValueError("BOM/interpreter evidence requires a current context")
        context = self.current_context
        dependencies = {r.record_id: r for r in context.dependencies} if context else {}
        current_sources = {s.source_id: s for s in context.sources} if context else {}

        def current(reference):
            if dependencies.get(reference.record_id) != reference:
                raise ValueError("Missing or stale current evidence reference")

        if context:
            current(self.structure.as_reference())
            if self.metadata:
                current(self.metadata.as_reference())
            if any(current_sources.get(key) != value for key, value in cad_sources.items()):
                raise ValueError("Current CAD source binding differs from structure")
            metadata_context = self.metadata.request.current_context if self.metadata else None
            if metadata_context:
                for source in metadata_context.sources:
                    if source.source_id in current_sources and current_sources[source.source_id] != source:
                        raise ValueError("Current source contradicts retained metadata source evidence")
                for reference in metadata_context.dependencies:
                    if reference.record_id in dependencies and dependencies[reference.record_id] != reference:
                        raise ValueError("Current reference contradicts retained metadata reference evidence")
        reports = {r.record_id: r for r in self.interpreter_reports}
        report_references = {}
        projected = {}
        assets = adapter.geometry.assets if adapter.geometry else ()
        assets_by_id = {a.artifact.artifact_id: a for a in assets}
        for report in self.interpreter_reports:
            report_references[report.record_id] = report.as_reference()
            current(report_references[report.record_id])
            if cad_sources.get(report.source.source_id) != report.source:
                raise ValueError("Interpreter report uses an absent/stale CAD source")
            if report.input_artifact:
                asset = assets_by_id.get(report.input_artifact.artifact_id)
                if asset is None or asset.artifact != report.input_artifact or asset.subject.source != report.source:
                    raise ValueError("Interpreter artifact is not a current source-linked adapter output")
            projected[report.record_id] = {p["id"]: p for p in _document(report.report_json)["parts"]}
        if sum(len(parts) for parts in projected.values()) > self.max_records:
            raise ValueError("Interpreter part budget exceeded")
        for link in self.geometry_links:
            definition = definitions.get(link.definition_id)
            report = reports.get(link.report.record_id)
            if definition is None or report is None or report_references[report.record_id] != link.report:
                raise ValueError("Geometry link uses an unknown/stale definition or report")
            if report.source != definition.source.source or link.interpreter_part_id not in projected[report.record_id]:
                raise ValueError("Geometry link does not identify a current part from the definition's source")
            if report.input_artifact:
                subject = assets_by_id[report.input_artifact.artifact_id].subject
                occurrence = occurrences.get(structure_owner.canonical_id(subject)) if subject.kind == "occurrence" else None
                supported_scope = (subject == definition.source
                    or (occurrence is not None and occurrence.source == subject and occurrence.definition_id == definition.definition_id)
                    or (subject.kind == "document" and subject.source == definition.source.source
                        and subject.document_id == definition.source.document_id and subject.configuration == definition.source.configuration))
                if not supported_scope:
                    raise ValueError("Interpreter artifact entity scope does not contain this definition")
            for reference in link.evidence:
                current(reference)
        if self.bom:
            current(self.bom.as_reference())
            if set(cad_sources) & {s.source_id for s in self.bom.sources}:
                raise ValueError("CAD and BOM sources require distinct identities")
            sources = dict(cad_sources)
            for source in self.bom.sources:
                if current_sources.get(source.source_id) != source:
                    raise ValueError("Current BOM source binding is missing or stale")
                sources[source.source_id] = source
            rows = {r.row_id: r for r in self.bom.rows}
            for mapping in self.bom.mappings:
                if mapping.occurrence_id is not None and mapping.occurrence_id not in occurrences:
                    raise ValueError("BOM mapping references an unknown occurrence")
                if not set(mapping.bom_row_ids) <= rows.keys():
                    raise ValueError("BOM mapping references an unknown row")
                bindings = {s.source_id: s for s in mapping.source_bindings}
                required = {rows[key].source_id for key in mapping.bom_row_ids}
                if mapping.occurrence_id:
                    required.add(occurrences[mapping.occurrence_id].source.source.source_id)
                if not required <= bindings.keys() or any(sources.get(key) != value for key, value in bindings.items()):
                    raise ValueError("BOM mapping must bind every current CAD/BOM source")
                if not mapping.evidence_references:
                    raise ValueError("BOM association requires supplied matching evidence")
                for reference in mapping.evidence_references:
                    current(reference)
        return self


class ObservedQuantity(ContractModel):
    total: NonnegativeInteger
    active: NonnegativeInteger
    suppressed: NonnegativeInteger
    unresolved: NonnegativeInteger
    basis: Literal["observed_source_occurrences"] = "observed_source_occurrences"


class GeometryDescription(ContractModel):
    definition_id: Identifier
    report: RecordReference
    interpreter_part_id: Identifier
    local_frame_id: Identifier
    interpreter_name: str | None
    naming_basis: Literal["filename_derived", "interpreter_label_unspecified"]
    bounds: LocalBounds | None
    text: Text | None
    geometry_status: Text
    interpretation_status: Text
    description_basis: Literal["supplied_geometry_observations"] = "supplied_geometry_observations"
    issues: tuple[Text, ...]


class DefinitionEntry(ContractModel):
    definition: structure_owner.PartDefinition
    original_name: Text | None
    name_basis: Literal["source_display_label_provenance_unspecified"] = "source_display_label_provenance_unspecified"
    occurrence_ids: tuple[Identifier, ...]
    quantity: ObservedQuantity
    metadata_fact_ids: tuple[Identifier, ...]
    geometry: GeometryDescription | None


class BomDescription(ContractModel):
    row_id: Identifier
    source_id: Identifier
    source_row_id: Text
    text: Text
    association_status: Literal["matched", "ambiguous", "conflicting"]
    basis: Literal["supplied_bom_description"] = "supplied_bom_description"


class OccurrenceEntry(ContractModel):
    occurrence: structure_owner.PartOccurrence
    original_name: Text | None
    name_basis: Literal["source_display_label_provenance_unspecified"] = "source_display_label_provenance_unspecified"
    tree_role: Literal["source_parent", "source_leaf", "unresolved"]
    metadata_fact_ids: tuple[Identifier, ...]
    bom_mapping: OccurrenceMapping | None
    bom_descriptions: tuple[BomDescription, ...]


class CatalogCoverage(ContractModel):
    source_structure: structure_owner.StructureCoverage
    metadata_status: Literal["not_supplied", "available", "partial", "unavailable"]
    bom_association_status: Literal["not_supplied", "associated", "partial"]
    bom_quantity_reconciliation: Literal["not_assessed"] = "not_assessed"
    unassociated_occurrence_ids: tuple[Identifier, ...]
    unassociated_bom_row_ids: tuple[Identifier, ...]
    undescribed_definition_ids: tuple[Identifier, ...]
    unlinked_interpreter_parts: tuple[tuple[Identifier, Identifier], ...]
    status: Literal["available", "partial", "unavailable"]


class CatalogData(ContractModel):
    definitions: tuple[DefinitionEntry, ...]
    occurrences: tuple[OccurrenceEntry, ...]
    root_occurrence_ids: tuple[Identifier, ...]
    groups: tuple[structure_owner.HierarchyGroup, ...]
    unresolved_references: tuple[structure_owner.UnresolvedReference, ...]
    bom_rows: tuple[BomRow, ...]
    bom_mappings: tuple[OccurrenceMapping, ...]
    metadata: metadata_owner.MetadataData | None
    coverage: CatalogCoverage
    diagnostics: tuple[RunDiagnostic, ...]
    limitations: tuple[Text, ...]


def _geometry(link: DefinitionGeometryLink, report: InterpreterEvidence, part: dict, import_mode: str) -> GeometryDescription:
    geometry = part["geometry"]
    status = geometry.get("status", "not_assessed")
    interpretation = geometry.get("interpretation_status", "not_assessed")
    bounds = LocalBounds.model_validate(geometry["bounds_local_mm"]) if geometry.get("bounds_local_mm") is not None else None
    issues = []
    if status != "measured" or interpretation != "complete_geometry_observations":
        issues.append("Source geometry requires review; descriptions are observations only")
    if bounds is None:
        issues.append("Local bounding envelope is unavailable")
    text = None
    if bounds is not None and interpretation != "failed":
        sizes = " x ".join(format(size, ".17g") for size in bounds.size)
        text = f"Local axis-aligned bounding envelope: {sizes} mm (frame {link.local_frame_id}); not stock dimensions or a functional name."
    return GeometryDescription(definition_id=link.definition_id, report=link.report,
        interpreter_part_id=link.interpreter_part_id, local_frame_id=link.local_frame_id,
        interpreter_name=part.get("name"), naming_basis="filename_derived" if import_mode == "single_part_geometry; names derived from filename" else "interpreter_label_unspecified",
        bounds=bounds, text=text, geometry_status=status, interpretation_status=interpretation, issues=tuple(issues))


def _derive(request: CatalogRequest) -> CatalogData:
    source = request.structure.structure
    metadata_data = request.metadata.metadata if request.metadata else None
    facts = defaultdict(list)
    if metadata_data:
        for fact in metadata_data.facts:
            facts[fact.original.subject.identity()].append(fact.fact_id)
    geometry = {}
    projected = {r.record_id: _document(r.report_json) for r in request.interpreter_reports}
    reports = {r.record_id: r for r in request.interpreter_reports}
    parts = {key: {p["id"]: p for p in doc["parts"]} for key, doc in projected.items()}
    linked_parts = set()
    for link in request.geometry_links:
        geometry[link.definition_id] = _geometry(link, reports[link.report.record_id], parts[link.report.record_id][link.interpreter_part_id],
            projected[link.report.record_id]["source"]["import_mode"])
        linked_parts.add((link.report.record_id, link.interpreter_part_id))
    uses = defaultdict(list)
    for occurrence in source.occurrences:
        if occurrence.definition_id:
            uses[occurrence.definition_id].append(occurrence)
    definitions = []
    for definition in source.definitions:
        rows = uses[definition.definition_id]
        states = Counter(o.effective_configuration_state for o in rows)
        definitions.append(DefinitionEntry(definition=definition, original_name=definition.source.display_name,
            occurrence_ids=tuple(sorted(o.occurrence_id for o in rows)),
            quantity=ObservedQuantity(total=len(rows), active=states["active"], suppressed=states["suppressed"], unresolved=states["unresolved"]),
            metadata_fact_ids=tuple(sorted(facts[definition.source.identity()])), geometry=geometry.get(definition.definition_id)))
    bom_rows = {r.row_id: r for r in request.bom.rows} if request.bom else {}
    mappings = request.bom.mappings if request.bom else ()
    by_occurrence = {m.occurrence_id: m for m in mappings if m.occurrence_id}
    occurrences = []
    for occurrence in source.occurrences:
        mapping = by_occurrence.get(occurrence.occurrence_id)
        descriptions = tuple(BomDescription(row_id=row.row_id, source_id=row.source_id,
            source_row_id=row.source_row_id, text=row.description, association_status=mapping.status)
            for row in (bom_rows[key] for key in mapping.bom_row_ids) if row.description is not None) if mapping else ()
        occurrences.append(OccurrenceEntry(occurrence=occurrence, original_name=occurrence.source.display_name,
            tree_role="source_parent" if occurrence.child_occurrence_ids else "unresolved" if occurrence.parent_status == "unresolved" else "source_leaf",
            metadata_fact_ids=tuple(sorted(facts[occurrence.source.identity()])), bom_mapping=mapping, bom_descriptions=descriptions))
    unassociated_occurrences = tuple(sorted(o.occurrence_id for o in source.occurrences if o.occurrence_id not in by_occurrence)) if request.bom else ()
    mapped_rows = {key for mapping in mappings for key in mapping.bom_row_ids}
    unassociated_rows = tuple(sorted(bom_rows.keys() - mapped_rows))
    unlinked = tuple(sorted((report_id, part_id) for report_id, definitions_in_report in parts.items()
        for part_id in definitions_in_report if (report_id, part_id) not in linked_parts))
    undescribed = tuple(d.definition.definition_id for d in definitions if d.geometry is None or d.geometry.text is None)
    bom_status = "not_supplied" if request.bom is None else "partial" if (unassociated_occurrences or unassociated_rows
        or any(m.status != "matched" for m in mappings)) else "associated"
    metadata_status = metadata_data.coverage.status if metadata_data else "not_supplied"
    status = "unavailable" if source.coverage.status == "unavailable" else "partial" if (
        source.coverage.status != "available" or bom_status == "partial" or metadata_status in {"partial", "unavailable"}
        or unlinked or any(d.issues for d in geometry.values())) else "available"
    coverage = CatalogCoverage(source_structure=source.coverage, metadata_status=metadata_status,
        bom_association_status=bom_status, unassociated_occurrence_ids=unassociated_occurrences,
        unassociated_bom_row_ids=unassociated_rows, undescribed_definition_ids=undescribed,
        unlinked_interpreter_parts=unlinked, status=status)
    diagnostics = list(source.diagnostics)
    if metadata_data:
        known = {d.fingerprint() for d in diagnostics}
        diagnostics.extend(d for d in metadata_data.diagnostics if d.fingerprint() not in known)
    reference = request.as_reference()
    if bom_status == "partial" or unlinked:
        diagnostics.append(RunDiagnostic(code="cad_catalog_association_gap", severity="warning",
            message="Unassociated or unresolved BOM/interpreter records remain in the catalogue",
            affected=(ScopeTarget(kind="source", target_id=request.structure.request.adapter.request.intake.request.root_source_id),),
            sources=(reference,), scope="Catalogue associations only; no matching or quantity reconciliation",
            recovery="Supply current explicit mappings from the owning source/matching program"))
    limitations = (
        "Counts are observed source occurrences, including assembly parents and suppressed/unknown configurations; not a flattened physical-parts total",
        "BOM quantities retain their supplied basis and never create, multiply or merge CAD occurrences",
        "Original CAD labels, scoped BOM descriptions and geometry observations are separate; no functional name is inferred from shape",
        "Interpreter geometry and mapping evidence are source claims; this catalogue does not re-run native parsing or geometry recognition",
    ) + source.limitations
    return CatalogData(definitions=tuple(definitions), occurrences=tuple(occurrences), root_occurrence_ids=source.root_occurrence_ids,
        groups=source.groups, unresolved_references=source.unresolved_references,
        bom_rows=tuple(bom_rows[key] for key in sorted(bom_rows)), bom_mappings=tuple(sorted(mappings, key=lambda m: m.mapping_id)),
        metadata=metadata_data, coverage=coverage, diagnostics=tuple(diagnostics), limitations=limitations)


class CatalogResult(CatalogRecord):
    implementation_revision: Literal["wi-cad-part-catalog-1"] = IMPLEMENTATION_REVISION
    request: CatalogRequest
    catalog: CatalogData

    @model_validator(mode="after")
    def derived(self) -> Self:
        if canonical_json_bytes(self.catalog.model_dump(mode="json")) != canonical_json_bytes(_derive(self.request).model_dump(mode="json")):
            raise ValueError("Catalogue snapshot differs from its source inventory, descriptions, quantities or coverage")
        if self.record_id != self.request.record_id + ":catalog" or self.revision != self.request.revision:
            raise ValueError("Catalogue identity must bind its request revision")
        return self

    def assert_current(self, request: CatalogRequest) -> None:
        request = CatalogRequest.model_validate(request)
        if self.request.as_reference() != request.as_reference():
            raise ValueError("Stale catalogue: structure, metadata, BOM or interpreter evidence changed")


@dataclass(frozen=True)
class CatalogPackage:
    result: CatalogResult
    structure: structure_owner.StructuredAssembly
    metadata: metadata_owner.MetadataPackage | None
    bom_originals: Mapping[str, bytes]

    def assert_current(self, request: CatalogRequest) -> None:
        reload_part_catalog(self.result.model_dump_json(), request, self.structure, self.metadata, self.bom_originals)


def _parents(request, structured, properties, bom_originals):
    preserved = structure_owner.reload_assembly_structure(structured.result.model_dump_json(), request.structure.request, structured.source)
    if preserved.result.as_reference() != request.structure.as_reference():
        raise ValueError("Catalogue structure differs from the supplied report")
    if (request.metadata is None) != (properties is None):
        raise ValueError("Metadata request and runtime package must both be supplied or absent")
    property_package = None
    if properties is not None:
        property_package = metadata_owner.reload_cad_metadata(properties.result.model_dump_json(), request.metadata.request, preserved.source)
        if property_package.result.as_reference() != request.metadata.as_reference():
            raise ValueError("Catalogue metadata differs from the supplied report")
    originals = dict(bom_originals or {})
    sources = {s.source_id: s for s in request.bom.sources} if request.bom else {}
    if set(originals) != set(sources):
        raise ValueError("BOM byte inventory differs from supplied source bindings")
    for key, content in originals.items():
        if not isinstance(content, bytes) or sha256(content).hexdigest() != sources[key].content_sha256:
            raise ValueError("BOM source bytes differ from the current binding")
    return preserved, property_package, MappingProxyType(originals)


def build_part_catalog(request: CatalogRequest, structured: structure_owner.StructuredAssembly,
                       properties: metadata_owner.MetadataPackage | None = None,
                       bom_originals: Mapping[str, bytes] | None = None) -> CatalogPackage:
    request = CatalogRequest.model_validate(request)
    parents = _parents(request, structured, properties, bom_originals)
    return CatalogPackage(CatalogResult(record_id=request.record_id + ":catalog", revision=request.revision,
        request=request, catalog=_derive(request)), *parents)


def reload_part_catalog(serialized: str | bytes, current_request: CatalogRequest,
                        structured: structure_owner.StructuredAssembly, properties: metadata_owner.MetadataPackage | None = None,
                        bom_originals: Mapping[str, bytes] | None = None) -> CatalogPackage:
    result = CatalogResult.model_validate_json(serialized)
    result.assert_current(current_request)
    return CatalogPackage(result, *_parents(result.request, structured, properties, bom_originals))
