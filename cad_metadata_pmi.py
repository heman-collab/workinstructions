"""CAD metadata and PMI: preserve source declarations and their extraction scope.

No drawing-text interpretation, inferred engineering values or source-winner
selection. Native extraction belongs to adapters; reconciliation has its owner.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

import cad_format_adapters as adapters
from run_records import RunDiagnostic
from work_instruction.assembly_contracts import ContractContext, Quantity, RecordReference, ScopeTarget, VersionedRecord
from work_instruction.assembly_requirements import RequirementObservation
from work_instruction.contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Text, canonical_json_bytes, unique

BUBBLE_NAME = "CAD metadata and PMI"
OWNER_ID = "cad_metadata"
SCHEMA = "cad-metadata-pmi/1"
IMPLEMENTATION_REVISION = "wi-cad-metadata-pmi-1"
Category = Literal["material", "grade", "tolerance", "finish", "thread", "torque", "fit", "mass", "density", "units", "annotation", "unclassified"]
Evidence = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
FIELDS = ("metadata", "semantic_pmi", "graphical_annotations", "material_assignments", "feature_history", "declared_mates")
# Exact, case-sensitive source labels only. Provider-specific terminology needs
# an explicit mapping; strings inside values are never interpreted as semantics.
LABELS = {"material": "material", "material_grade": "grade", "grade": "grade",
          "tolerance": "tolerance", "surface_finish": "finish", "finish": "finish",
          "thread": "thread", "torque": "torque", "fit": "fit", "mass": "mass",
          "density": "density", "units": "units", "annotation": "annotation"}


class MetadataRecord(VersionedRecord):
    schema_version: Literal["cad-metadata-pmi/1"] = SCHEMA


class PropertyClassification(ContractModel):
    property: adapters.SourceProperty
    category: Category
    evidence: Evidence

    @model_validator(mode="after")
    def specific(self) -> Self:
        if self.category == "unclassified":
            raise ValueError("Explicit classification must name a category")
        unique((e.record_id for e in self.evidence), "classification evidence IDs")
        return self


class SuppliedDiscrepancy(ContractModel):
    discrepancy_id: Identifier
    subject: adapters.SourceEntity
    cad_properties: Annotated[tuple[adapters.SourceProperty, ...], Field(min_length=1)]
    other_observations: Annotated[tuple[RequirementObservation, ...], Field(min_length=1)]
    association_evidence: Evidence
    detail: Text
    resolution: Literal["unresolved"] = "unresolved"

    @model_validator(mode="after")
    def scoped(self) -> Self:
        if any(p.subject != self.subject for p in self.cad_properties):
            raise ValueError("Discrepancy CAD properties must belong to its exact subject")
        unique((p.property_id for p in self.cad_properties), "discrepancy CAD properties")
        unique((o.record_id for o in self.other_observations), "discrepancy observations")
        unique((r.record_id for r in self.association_evidence), "association evidence IDs")
        return self


def _property_key(prop: adapters.SourceProperty) -> tuple:
    return prop.subject.identity(), prop.property_id


class MetadataRequest(MetadataRecord):
    adapter: adapters.AdapterResult
    classifications: tuple[PropertyClassification, ...] = ()
    discrepancies: tuple[SuppliedDiscrepancy, ...] = ()
    current_context: ContractContext | None = None
    max_records: PositiveInteger = 100000

    @model_validator(mode="after")
    def exact_sources(self) -> Self:
        report = self.adapter.semantics
        properties = {_property_key(p): p for p in report.properties} if report else {}
        entities = {e.identity(): e for e in report.entities} if report else {}
        if len(properties) + (len(report.mates) if report else 0) + sum(
                len(d.cad_properties) + len(d.other_observations) for d in self.discrepancies) > self.max_records:
            raise ValueError("Metadata record budget exceeded; silent truncation is forbidden")
        unique((_property_key(c.property) for c in self.classifications), "classified properties")
        unique((d.discrepancy_id for d in self.discrepancies), "discrepancy IDs")
        if (self.classifications or self.discrepancies) and self.current_context is None:
            raise ValueError("Explicit mappings/discrepancies require a current evidence context")
        context = self.current_context
        dependencies = {r.record_id: r for r in context.dependencies} if context else {}
        sources = {s.source_id: s for s in context.sources} if context else {}

        def require_reference(reference):
            if dependencies.get(reference.record_id) != reference:
                raise ValueError("Missing or stale current evidence reference")

        if context:
            require_reference(self.adapter.as_reference())
            if any(sources.get(e.source.source_id) != e.source for e in entities.values()):
                raise ValueError("Current context differs from the CAD source revisions")
        for classification in self.classifications:
            if properties.get(_property_key(classification.property)) != classification.property:
                raise ValueError("Classification property is missing or stale")
            for reference in classification.evidence:
                require_reference(reference)
        observed = {}
        for discrepancy in self.discrepancies:
            if entities.get(discrepancy.subject.identity()) != discrepancy.subject:
                raise ValueError("Discrepancy subject is missing or stale")
            if any(properties.get(_property_key(p)) != p for p in discrepancy.cad_properties):
                raise ValueError("Discrepancy CAD property is missing or stale")
            for reference in discrepancy.association_evidence:
                require_reference(reference)
            for observation in discrepancy.other_observations:
                previous = observed.setdefault(observation.record_id, observation)
                if previous != observation:
                    raise ValueError("One external observation ID cannot describe different evidence")
                require_reference(observation.as_reference())
                for source in observation.sources:
                    if sources.get(source.binding.source_id) != source.binding:
                        raise ValueError("External observation source is missing or stale")
                    require_reference(source.record)
                if observation.verification_report:
                    require_reference(observation.verification_report)
        return self


class MetadataFact(ContractModel):
    fact_id: Identifier
    original: adapters.SourceProperty
    category: Category
    classification_basis: Literal["exact_source_label", "explicit_mapping", "unclassified"]
    representation: adapters.PropertyKind
    evidence_status: Literal["source_declared"] = "source_declared"
    engineering_suitability: Literal["not_assessed"] = "not_assessed"
    issues: tuple[Text, ...]


class AlternativeDeclarations(ContractModel):
    subject: adapters.SourceEntity
    source_field: adapters.PropertyKind
    source_name: Text
    fact_ids: Annotated[tuple[Identifier, ...], Field(min_length=2)]
    assessment: Literal["distinct_raw_values_not_reconciled"] = "distinct_raw_values_not_reconciled"


class MetadataCoverage(ContractModel):
    fields: tuple[adapters.FieldOutcome, ...]
    retained_properties: NonnegativeInteger
    classified_properties: NonnegativeInteger
    retained_constraints: NonnegativeInteger
    supplied_discrepancies: NonnegativeInteger
    status: Literal["available", "partial", "unavailable"]
    assembly_coverage: Literal["not_established", "incomplete"]
    engineering_approval: Literal["not_assessed"] = "not_assessed"


class MetadataData(ContractModel):
    facts: tuple[MetadataFact, ...]
    declared_constraints: tuple[adapters.DeclaredMate, ...]
    alternatives: tuple[AlternativeDeclarations, ...]
    discrepancies: tuple[SuppliedDiscrepancy, ...]
    coverage: MetadataCoverage
    translation_effects: tuple[adapters.TranslationEffect, ...]
    diagnostics: tuple[RunDiagnostic, ...]
    limitations: tuple[Text, ...]


def _derive(request: MetadataRequest) -> MetadataData:
    report = request.adapter.semantics
    mappings = {_property_key(c.property): c for c in request.classifications}
    facts = []
    for prop in report.properties if report else ():
        mapping = mappings.get(_property_key(prop))
        category = mapping.category if mapping else LABELS.get(prop.name, "unclassified")
        basis = "explicit_mapping" if mapping else "unclassified" if category == "unclassified" else "exact_source_label"
        issues = []
        if category == "unclassified":
            issues.append("Source property meaning is unclassified; retain the original label and value")
        if prop.field == "graphical_annotations":
            issues.append("Graphical annotation is retained without semantic PMI interpretation")
        expected_kind = {"torque": "torque", "mass": "mass", "density": "density"}.get(category)
        if expected_kind and isinstance(prop.value, Quantity) and prop.value.quantity_kind != expected_kind:
            issues.append("Declared quantity kind disagrees with the property category; owner review required")
        facts.append(MetadataFact(fact_id="cad-metadata-" + prop.fingerprint(), original=prop,
            category=category, classification_basis=basis, representation=prop.field, issues=tuple(issues)))
    facts.sort(key=lambda f: f.fact_id)
    grouped = defaultdict(list)
    for fact in facts:
        prop = fact.original
        grouped[(prop.subject.identity(), prop.field, prop.name)].append(fact)
    alternatives = []
    for rows in grouped.values():
        raw_values = {canonical_json_bytes(r.original.model_dump(mode="json")["value"]) for r in rows}
        if len(raw_values) > 1:
            prop = rows[0].original
            alternatives.append(AlternativeDeclarations(subject=prop.subject, source_field=prop.field,
                source_name=prop.name, fact_ids=tuple(r.fact_id for r in rows)))
    alternatives.sort(key=lambda a: a.fact_ids)
    fields = tuple(f for f in request.adapter.fields if f.field in FIELDS)
    constraints = tuple(sorted(report.mates, key=lambda m: m.fingerprint())) if report else ()
    discrepancies = tuple(sorted(request.discrepancies, key=lambda d: d.discrepancy_id))
    effects = request.adapter.geometry.translation_effects if request.adapter.geometry else ()
    status = "unavailable" if report is None else "partial" if (
        alternatives or discrepancies or any(f.issues for f in facts)
        or any(f.status in {"partial", "unsupported", "not_assessed"} for f in fields)
        or request.adapter.assembly_coverage == "incomplete") else "available"
    coverage = MetadataCoverage(fields=fields, retained_properties=len(facts),
        classified_properties=sum(f.category != "unclassified" for f in facts),
        retained_constraints=len(constraints), supplied_discrepancies=len(discrepancies),
        status=status, assembly_coverage=request.adapter.assembly_coverage)
    diagnostics = list(request.adapter.diagnostics)
    reference = request.as_reference()

    def diagnostic(code, message, subject):
        diagnostics.append(RunDiagnostic(code=code, severity="warning", message=message,
            affected=(ScopeTarget(kind="source", target_id=subject.source.source_id),), sources=(reference,),
            scope=f"Source entity {subject.document_id}/{subject.entity_id}; metadata only",
            recovery="Retain the original declarations and request evidence from the owning interpretation/reconciliation program"))

    for fact in facts:
        for issue in fact.issues:
            diagnostic("cad_metadata_interpretation_gap", issue, fact.original.subject)
    for alternative in alternatives:
        diagnostic("cad_metadata_alternatives", "Different raw declarations are retained without choosing a winner or asserting an engineering conflict", alternative.subject)
    for discrepancy in discrepancies:
        diagnostic("cad_metadata_discrepancy", discrepancy.detail, discrepancy.subject)
    limitations = (
        "Source-declared values and exact label classification are not engineering approval",
        "Graphical annotations, semantic PMI and feature-history declarations retain their original evidence scope",
        "Raw-value alternatives may have different units or conditions; downstream reconciliation owns comparison and resolution",
        "Supplied discrepancy associations are explicit evidence claims, not automatic CAD/BOM matching or authenticated external bytes",
        "Unknown or missing torque, fits, material and other properties receive no invented defaults",
    ) + (report.limitations if report else ("No semantic report; zero retained properties does not establish absence",))
    return MetadataData(facts=tuple(facts), declared_constraints=constraints, alternatives=tuple(alternatives),
        discrepancies=discrepancies, coverage=coverage, translation_effects=effects,
        diagnostics=tuple(diagnostics), limitations=limitations)


class MetadataResult(MetadataRecord):
    implementation_revision: Literal["wi-cad-metadata-pmi-1"] = IMPLEMENTATION_REVISION
    request: MetadataRequest
    metadata: MetadataData

    @model_validator(mode="after")
    def current_derivation(self) -> Self:
        if canonical_json_bytes(self.metadata.model_dump(mode="json")) != canonical_json_bytes(_derive(self.request).model_dump(mode="json")):
            raise ValueError("Metadata snapshot differs from its original declarations, mappings, gaps or coverage")
        if self.record_id != self.request.record_id + ":metadata" or self.revision != self.request.revision:
            raise ValueError("Metadata result identity must bind its exact request revision")
        return self

    def assert_current(self, request: MetadataRequest) -> None:
        request = MetadataRequest.model_validate(request)
        if self.request.as_reference() != request.as_reference():
            raise ValueError("Stale metadata: source/configuration/adapter/mappings/external evidence changed")


@dataclass(frozen=True)
class MetadataPackage:
    result: MetadataResult
    source: adapters.AdaptedPackage

    def assert_current(self, request: MetadataRequest) -> None:
        reload_cad_metadata(self.result.model_dump_json(), request, self.source)


def _source(request: MetadataRequest, package: adapters.AdaptedPackage) -> adapters.AdaptedPackage:
    preserved = adapters.reload_adapted_package(package.result.model_dump_json(), request.adapter.request,
        package.originals, package.artifacts)
    if preserved.result.as_reference() != request.adapter.as_reference():
        raise ValueError("Metadata request does not match the exact adapter report")
    return preserved


def build_cad_metadata(request: MetadataRequest, package: adapters.AdaptedPackage) -> MetadataPackage:
    request = MetadataRequest.model_validate(request)
    preserved = _source(request, package)
    return MetadataPackage(MetadataResult(record_id=request.record_id + ":metadata", revision=request.revision,
        request=request, metadata=_derive(request)), preserved)


def reload_cad_metadata(serialized: str | bytes, current_request: MetadataRequest,
                        package: adapters.AdaptedPackage) -> MetadataPackage:
    result = MetadataResult.model_validate_json(serialized)
    result.assert_current(current_request)
    return MetadataPackage(result, _source(result.request, package))
