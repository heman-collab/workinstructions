"""Native CAD format adapters: verified registry and source-preserving handoffs.

Vendor readers are explicit trusted bindings. This module does not install CAD
software, infer native formats from filenames or execute embedded macros.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Callable, Literal, Mapping, Self

from pydantic import Field, StrictBool, model_validator

import cad_intake_validation as intake
from run_records import RunDiagnostic
from work_instruction.assembly_contracts import (
    ArtifactReference, Quantity, RecordReference, RigidPose, ScopeTarget,
    SourceBinding, VersionedRecord,
)
from work_instruction.contract_core import ContractModel, Identifier, PositiveInteger, Text, unique

BUBBLE_NAME = "Native CAD format adapters"
OWNER_ID = "cad_native_adapter"
SCHEMA = "cad-format-adapters/1"
IMPLEMENTATION_REVISION = "wi-cad-format-adapters-2"
FieldName = Literal["geometry", "source_ids", "assembly_tree", "transforms", "metadata",
                    "declared_mates", "feature_history", "semantic_pmi", "graphical_annotations", "material_assignments"]
FIELDS = ("geometry", "source_ids", "assembly_tree", "transforms", "metadata", "declared_mates",
          "feature_history", "semantic_pmi", "graphical_annotations", "material_assignments")
SEMANTIC_FIELDS = FIELDS[1:]
PropertyKind = Literal["metadata", "feature_history", "semantic_pmi", "graphical_annotations", "material_assignments"]


class AdapterRecord(VersionedRecord):
    schema_version: Literal["cad-format-adapters/1"] = SCHEMA


class FieldCapability(ContractModel):
    field: FieldName
    supported: StrictBool
    scope: Text


class AdapterSpecification(AdapterRecord):
    family: Literal["native", "neutral", "mesh", "drawing", "analysis"]
    reader: intake.ReaderCapability
    runtime_version: Text
    verification: RecordReference
    license_required: StrictBool
    execution_policy: Literal["read_only_macros_disabled"] = "read_only_macros_disabled"
    fields: tuple[FieldCapability, ...]

    @model_validator(mode="after")
    def explicit_capabilities(self) -> Self:
        if len(self.reader.formats) != 1:
            raise ValueError("Register one verified format with its exact supported versions per specification")
        unique((f.field for f in self.fields), "field capabilities")
        if {f.field for f in self.fields} != set(FIELDS):
            raise ValueError("Every field needs an explicit supported/unsupported capability")
        return self


class AdapterRegistry(AdapterRecord):
    adapters: tuple[AdapterSpecification, ...] = ()

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique((a.record_id for a in self.adapters), "adapter IDs")
        unique((a.reader.reader.record_id for a in self.adapters), "reader binding IDs")
        return self


class RuntimeState(AdapterRecord):
    adapter: RecordReference
    runtime_version: Text
    available: StrictBool
    license_status: Literal["valid", "not_required", "unavailable", "unverified"]
    macros_disabled: StrictBool
    evidence: RecordReference
    detail: Text


class AdapterRequest(AdapterRecord):
    intake: intake.IntakeResult
    registry: AdapterRegistry
    runtimes: tuple[RuntimeState, ...] = ()
    preferred_adapter: RecordReference | None = None
    allow_neutral_conversion: StrictBool = False
    max_entities: PositiveInteger = 100000
    max_output_bytes: PositiveInteger = 134217728

    @model_validator(mode="after")
    def bindings(self) -> Self:
        unique((r.adapter.record_id for r in self.runtimes), "runtime adapter IDs")
        specs = {a.record_id: a.as_reference() for a in self.registry.adapters}
        if any(specs.get(r.adapter.record_id) != r.adapter for r in self.runtimes):
            raise ValueError("Runtime status must bind an exact registered adapter revision")
        if self.preferred_adapter is not None and specs.get(self.preferred_adapter.record_id) != self.preferred_adapter:
            raise ValueError("Preferred adapter is missing or stale")
        return self


class Selection(ContractModel):
    status: Literal["selected", "unsupported", "needs_information", "unavailable", "ambiguous"]
    adapter: RecordReference | None
    reason: Text


def _runtime_issue(spec: AdapterSpecification, runtime: RuntimeState | None) -> str | None:
    if runtime is None or not runtime.available:
        return "Verified reader runtime unavailable"
    if runtime.runtime_version != spec.runtime_version:
        return "Installed runtime version differs from the verified version"
    if not runtime.macros_disabled:
        return "Read-only execution with embedded macros disabled is not established"
    if spec.license_required and runtime.license_status != "valid":
        return "Required reader/translator license is unavailable or unverified"
    if not spec.license_required and runtime.license_status not in {"valid", "not_required"}:
        return "Reader licensing status is unresolved"
    return None


def _supports_geometry(spec: AdapterSpecification) -> bool:
    return next(f.supported for f in spec.fields if f.field == "geometry")


def select_adapter(request: AdapterRequest) -> Selection:
    request = AdapterRequest.model_validate(request)
    root = request.intake.request.root_source_id
    finding = next(f for f in request.intake.files if f.source_id == root)
    manifest = next(m for m in request.intake.manifest if m.file.source.source_id == root)
    if not manifest.preserved:
        return Selection(status="needs_information", adapter=None, reason="Root source bytes are unavailable")
    detection = finding.detection
    if detection.format in {None, "compound_container", "zip_container"} or detection.version is None:
        return Selection(status="needs_information", adapter=None, reason="Verified model format and version are required; declarations/extensions are insufficient")
    matches = [a for a in request.registry.adapters
               if detection.format in a.reader.formats and detection.version in a.reader.versions]
    if request.preferred_adapter is not None:
        matches = [a for a in matches if a.as_reference() == request.preferred_adapter]
    if not matches:
        return Selection(status="unsupported", adapter=None, reason="No registered verified reader supports this exact format/version")
    if len(matches) > 1:
        return Selection(status="ambiguous", adapter=None, reason="Multiple verified readers match; select an explicit adapter")
    spec = matches[0]
    runtime = next((r for r in request.runtimes if r.adapter == spec.as_reference()), None)
    problem = _runtime_issue(spec, runtime)
    if problem:
        return Selection(status="unavailable", adapter=spec.as_reference(), reason=problem)
    if _supports_geometry(spec) and spec.reader.geometry_basis == "translated" and not request.allow_neutral_conversion:
        return Selection(status="needs_information", adapter=spec.as_reference(), reason="Neutral conversion has not been enabled for this request")
    return Selection(status="selected", adapter=spec.as_reference(), reason="Exact format/version and explicit runtime/license policy matched")


class AdapterScope(ContractModel):
    request: RecordReference
    intake: RecordReference
    adapter: RecordReference
    runtime: RecordReference


class SourceEntity(ContractModel):
    """Source identity only; canonical occurrence identity belongs to structure."""
    source: SourceBinding
    document_id: Identifier
    configuration: Text | None
    entity_id: Identifier
    kind: Literal["document", "definition", "occurrence", "face", "edge", "feature", "annotation", "mate", "geometry"]
    identity_basis: Literal["source_native_id", "source_neutral_id"]
    display_name: Text | None = None

    def identity(self) -> tuple:
        return (self.source.source_id, self.document_id, self.configuration, self.entity_id)


class NativeInstance(ContractModel):
    occurrence: SourceEntity
    definition: SourceEntity | None
    parent: SourceEntity | None
    instance_path: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    configuration_state: Literal["active", "suppressed", "unresolved"]
    local_transform: RigidPose | None
    issues: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def roles(self) -> Self:
        if self.occurrence.kind != "occurrence" or (self.definition is not None and self.definition.kind != "definition"):
            raise ValueError("Instances require source occurrence/definition identities")
        if self.parent is not None and self.parent.kind != "occurrence":
            raise ValueError("Parent must be an occurrence")
        if (self.definition is None or self.local_transform is None or self.configuration_state == "unresolved") and not self.issues:
            raise ValueError("Unresolved instance information requires an explicit issue")
        return self


class SourceProperty(ContractModel):
    subject: SourceEntity
    field: PropertyKind
    property_id: Identifier
    name: Text
    value: Text | Quantity
    basis: Literal["source_declared"] = "source_declared"


class DeclaredMate(ContractModel):
    subject: SourceEntity
    participants: Annotated[tuple[SourceEntity, ...], Field(min_length=2)]
    mate_type: Text
    source_statement: Text
    basis: Literal["source_declared"] = "source_declared"

    @model_validator(mode="after")
    def mate_identity(self) -> Self:
        if self.subject.kind != "mate":
            raise ValueError("Declared mate requires a source mate identity")
        unique((p.identity() for p in self.participants), "mate participant identities")
        return self


class FieldOutcome(ContractModel):
    field: FieldName
    status: Literal["recognized", "partial", "not_present", "unsupported", "not_assessed"]
    scope: Text
    detail: Text


class SemanticReport(AdapterRecord):
    scope: AdapterScope
    entities: tuple[SourceEntity, ...] = ()
    instances: tuple[NativeInstance, ...] = ()
    properties: tuple[SourceProperty, ...] = ()
    mates: tuple[DeclaredMate, ...] = ()
    fields: tuple[FieldOutcome, ...]
    limitations: Annotated[tuple[Text, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def linked_records(self) -> Self:
        unique((e.identity() for e in self.entities), "source entity identities")
        unique((i.occurrence.identity() for i in self.instances), "instance identities")
        unique(((i.occurrence.source.source_id, i.occurrence.document_id, i.occurrence.configuration, i.instance_path)
                for i in self.instances), "source instance paths")
        unique(((p.subject.identity(), p.property_id) for p in self.properties), "source property identities")
        unique((m.subject.identity() for m in self.mates), "source mate identities")
        entities = {e.identity(): e for e in self.entities}
        referenced = [e for i in self.instances for e in (i.occurrence, i.definition, i.parent) if e is not None]
        referenced += [p.subject for p in self.properties]
        referenced += [e for m in self.mates for e in (m.subject, *m.participants)]
        if any(entities.get(e.identity()) != e for e in referenced):
            raise ValueError("Every semantic link must resolve to the exact source entity")
        parents = {i.occurrence.identity(): i.parent.identity() if i.parent else None for i in self.instances}
        transforms = {i.occurrence.identity(): i.local_transform for i in self.instances}
        unique((p.child_frame_id for p in transforms.values() if p is not None), "instance child frames")
        for instance in self.instances:
            parent = transforms.get(instance.parent.identity()) if instance.parent else None
            if parent is not None and instance.local_transform is not None:
                if instance.local_transform.parent_frame_id != parent.child_frame_id:
                    raise ValueError("Local transform does not reference its parent instance frame")
        for key in parents:
            visited = set()
            while key is not None:
                if key in visited:
                    raise ValueError("Cyclic source assembly graph")
                visited.add(key)
                if key not in parents:
                    raise ValueError("Parent occurrence is missing from the source assembly graph")
                key = parents[key]
        return self


class GeometryAsset(ContractModel):
    subject: SourceEntity
    artifact: ArtifactReference
    format: Identifier
    representation: Literal["brep", "mesh", "neutral_geometry"]
    frame_id: Identifier
    length_unit: Literal["mm"] = "mm"
    normalization_basis: Text


class TranslationEffect(ContractModel):
    field: Literal["source_ids", "assembly_tree", "transforms", "metadata", "declared_mates",
                   "feature_history", "semantic_pmi", "graphical_annotations", "material_assignments"]
    status: Literal["preserved", "lost", "not_assessed"]
    detail: Text


class GeometryReport(AdapterRecord):
    scope: AdapterScope
    semantics: RecordReference
    basis: Literal["original", "translated"]
    assets: tuple[GeometryAsset, ...] = ()
    field: FieldOutcome
    translation_effects: tuple[TranslationEffect, ...] = ()
    limitations: Annotated[tuple[Text, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def geometry_field(self) -> Self:
        if self.field.field != "geometry":
            raise ValueError("Geometry report requires its geometry field outcome")
        unique((a.artifact.artifact_id for a in self.assets), "geometry artifact IDs")
        unique((e.field for e in self.translation_effects), "translation effects")
        if self.basis == "translated":
            if {e.field for e in self.translation_effects} != set(SEMANTIC_FIELDS):
                raise ValueError("Translation requires an explicit effect for every semantic field")
        elif self.translation_effects:
            raise ValueError("Original geometry cannot claim translation effects")
        return self


@dataclass(frozen=True)
class AdapterInvocation:
    request: AdapterRequest
    scope: AdapterScope
    originals: Mapping[str, bytes]


@dataclass(frozen=True)
class GeometryInvocation:
    source: AdapterInvocation
    semantics: SemanticReport


@dataclass(frozen=True)
class GeometryOutput:
    report: GeometryReport
    contents: Mapping[str, bytes]


@dataclass(frozen=True)
class BoundAdapter:
    specification: AdapterSpecification
    inspect: intake.Inspector | None = None
    read_semantics: Callable[[AdapterInvocation], SemanticReport] | None = None
    read_geometry: Callable[[GeometryInvocation], GeometryOutput] | None = None


class AdapterFailure(ContractModel):
    phase: Literal["binding", "semantics", "geometry"]
    detail: Text


def _selected(request: AdapterRequest, selection: Selection) -> AdapterSpecification | None:
    return next((a for a in request.registry.adapters if a.as_reference() == selection.adapter), None)


def _scope(request: AdapterRequest, spec: AdapterSpecification) -> AdapterScope:
    runtime = next(r for r in request.runtimes if r.adapter == spec.as_reference())
    return AdapterScope(request=request.as_reference(), intake=request.intake.as_reference(),
                        adapter=spec.as_reference(), runtime=runtime.as_reference())


def _validate_outcome(outcome: FieldOutcome, supported: bool, count: int) -> None:
    if not supported and (outcome.status != "unsupported" or count):
        raise ValueError("Unsupported capability cannot produce data or claim field assessment")
    if count and outcome.status not in {"recognized", "partial"}:
        raise ValueError("Reported data requires recognized or partial field coverage")
    if not count and outcome.status == "recognized":
        raise ValueError("Recognized field must contain actual extracted records")


def _validate_semantics(request: AdapterRequest, spec: AdapterSpecification, report: SemanticReport) -> None:
    if report.scope != _scope(request, spec):
        raise ValueError("Stale semantic report scope")
    if len(report.entities) + len(report.instances) + len(report.properties) + len(report.mates) > request.max_entities:
        raise ValueError("Semantic record budget exceeded")
    unique((f.field for f in report.fields), "semantic field outcomes")
    if {f.field for f in report.fields} != set(SEMANTIC_FIELDS):
        raise ValueError("Every semantic field needs an explicit outcome")
    available = {s.source_id: s for s in request.intake.request.context.sources
                 if any(m.preserved and m.file.source.source_id == s.source_id for m in request.intake.manifest)}
    for entity in report.entities:
        if available.get(entity.source.source_id) != entity.source:
            raise ValueError("Semantic entity refers to absent/stale source bytes")
        if entity.source.source_id == request.intake.request.root_source_id and entity.configuration != request.intake.request.selected_configuration:
            raise ValueError("Root source entity uses a different selected configuration")
        expected = "source_native_id" if spec.family == "native" else "source_neutral_id"
        if entity.identity_basis != expected:
            raise ValueError("Entity identity basis differs from the registered source family")
    counts = {name: 0 for name in SEMANTIC_FIELDS}
    counts.update(source_ids=len(report.entities), assembly_tree=len(report.instances),
                  transforms=sum(i.local_transform is not None for i in report.instances), declared_mates=len(report.mates))
    for prop in report.properties:
        counts[prop.field] += 1
    known_kinds = {entity.kind for entity in report.entities}
    presence_kinds = {"assembly_tree": "occurrence", "declared_mates": "mate"}
    supported = {f.field: f.supported for f in spec.fields}
    for outcome in report.fields:
        _validate_outcome(outcome, supported[outcome.field], counts[outcome.field])
        if outcome.status == "not_present" and presence_kinds.get(outcome.field) in known_kinds:
            raise ValueError(f"not_present for {outcome.field} contradicts retained source identities")
        if outcome.field == "transforms" and outcome.status in {"recognized", "not_present"}:
            if any(i.local_transform is None for i in report.instances):
                raise ValueError("Missing instance transforms require partial/not_assessed coverage")
        if outcome.field == "assembly_tree" and outcome.status == "recognized":
            if any(i.definition is None or i.configuration_state == "unresolved" for i in report.instances):
                raise ValueError("Unresolved instance references require partial assembly coverage")


def _validate_geometry(request: AdapterRequest, spec: AdapterSpecification,
                       semantics: SemanticReport, geometry: GeometryReport) -> None:
    if geometry.scope != _scope(request, spec) or geometry.semantics != semantics.as_reference():
        raise ValueError("Stale geometry report or native-semantics handoff")
    if geometry.basis != spec.reader.geometry_basis:
        raise ValueError("Geometry basis differs from verified reader capability")
    entities = {e.identity(): e for e in semantics.entities}
    if any(entities.get(a.subject.identity()) != a.subject for a in geometry.assets):
        raise ValueError("Geometry must retain exact extracted source entity links")
    if not _supports_geometry(spec):
        raise ValueError("Unsupported geometry capability cannot claim a geometry phase report")
    _validate_outcome(geometry.field, True, len(geometry.assets))
    outcomes = {f.field: f for f in semantics.fields}
    for effect in geometry.translation_effects:
        if effect.status in {"preserved", "lost"} and outcomes[effect.field].status in {"unsupported", "not_assessed"}:
            raise ValueError("Unassessed/unsupported source semantics cannot claim a known translation effect")


def _summaries(request: AdapterRequest, selection: Selection, semantics: SemanticReport | None,
               geometry: GeometryReport | None) -> tuple[FieldOutcome, ...]:
    spec = _selected(request, selection)
    capabilities = {f.field: f for f in spec.fields} if spec else {}
    fields = {f.field: f for f in semantics.fields} if semantics else {}
    if geometry:
        fields["geometry"] = geometry.field
    return tuple(fields.get(name) or FieldOutcome(field=name,
        status="unsupported" if (name in capabilities and not capabilities[name].supported) or selection.status == "unsupported" else "not_assessed",
        scope=capabilities[name].scope if name in capabilities else "No verified reader scope",
        detail="No field extraction was performed") for name in FIELDS)


def _outcome(selection: Selection, failure: AdapterFailure | None, fields: tuple[FieldOutcome, ...],
             request: AdapterRequest, geometry: GeometryReport | None) -> str:
    if selection.status != "selected":
        return "unavailable"
    if failure:
        return "failed"
    if (request.intake.assembly_coverage == "incomplete" or any(f.status in {"partial", "not_assessed"} for f in fields)
            or (geometry is not None and any(e.status != "preserved" for e in geometry.translation_effects))):
        return "partial"
    return "reported"


class AdapterResult(AdapterRecord):
    implementation_revision: Literal["wi-cad-format-adapters-2"] = IMPLEMENTATION_REVISION
    request: AdapterRequest
    selection: Selection
    semantics: SemanticReport | None
    geometry: GeometryReport | None
    failure: AdapterFailure | None
    fields: tuple[FieldOutcome, ...]
    outcome: Literal["reported", "partial", "unavailable", "failed"]
    assembly_coverage: Literal["not_established", "incomplete"]
    diagnostics: tuple[RunDiagnostic, ...]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.selection != select_adapter(self.request):
            raise ValueError("Adapter selection does not match the current registry/request")
        spec = _selected(self.request, self.selection)
        if self.selection.status != "selected" and (self.semantics or self.geometry or self.failure):
            raise ValueError("Unavailable selection cannot claim reader execution")
        if self.semantics:
            _validate_semantics(self.request, spec, self.semantics)
        if self.geometry:
            if self.semantics is None:
                raise ValueError("Geometry extraction requires the preceding semantics report")
            _validate_geometry(self.request, spec, self.semantics, self.geometry)
        if self.failure:
            if self.geometry is not None or (self.failure.phase in {"binding", "semantics"} and self.semantics is not None):
                raise ValueError("Failed execution cannot claim results from later phases")
            if self.failure.phase == "geometry" and (self.semantics is None or not _supports_geometry(spec)):
                raise ValueError("Geometry execution requires supported capability and the preceding semantics report")
        elif self.selection.status == "selected":
            if self.semantics is None or (_supports_geometry(spec) and self.geometry is None):
                raise ValueError("Selected execution needs its supported phase reports or an explicit failure")
        if self.fields != _summaries(self.request, self.selection, self.semantics, self.geometry):
            raise ValueError("Field summary differs from original reader evidence")
        if self.outcome != _outcome(self.selection, self.failure, self.fields, self.request, self.geometry):
            raise ValueError("Outcome hides unassessed work or missing references")
        if self.assembly_coverage != self.request.intake.assembly_coverage:
            raise ValueError("Adapter cannot promote intake assembly coverage")
        return self

    def assert_current(self, request: AdapterRequest) -> None:
        request = AdapterRequest.model_validate(request)
        if self.request.as_reference() != request.as_reference():
            raise ValueError("Stale adapter result: sources/configuration/registry/runtime/settings changed")


@dataclass(frozen=True)
class AdaptedPackage:
    result: AdapterResult
    originals: Mapping[str, bytes]
    artifacts: Mapping[str, bytes]

    def assert_current(self, request: AdapterRequest) -> None:
        reload_adapted_package(self.result.model_dump_json(), request, self.originals, self.artifacts)


def _artifacts(request: AdapterRequest, report: GeometryReport | None, contents: Mapping[str, bytes]) -> Mapping[str, bytes]:
    assets = {a.artifact.artifact_id: a.artifact for a in report.assets} if report else {}
    copied = dict(contents)
    if set(copied) != set(assets):
        raise ValueError("Geometry artifact byte inventory differs from its report")
    if sum(len(b) for b in copied.values()) > request.max_output_bytes:
        raise ValueError("Geometry output byte budget exceeded")
    for key, content in copied.items():
        if not isinstance(content, bytes):
            raise TypeError("Geometry artifacts must be immutable bytes")
        assets[key].assert_bytes(content)
    return MappingProxyType(copied)


def _result(request: AdapterRequest, selection: Selection, semantics=None, geometry=None, failure=None) -> AdapterResult:
    fields = _summaries(request, selection, semantics, geometry)
    messages = [("adapter_selection", selection.reason)] if selection.status != "selected" else []
    if failure:
        messages.append(("adapter_failure", failure.phase + ": " + failure.detail))
    messages.extend(("adapter_field_gap", f.field + ": " + f.status + "; " + f.detail)
                    for f in fields if f.status not in {"recognized", "not_present"})
    if geometry:
        messages.extend(("adapter_translation_effect", e.field + ": " + e.status + "; " + e.detail)
                        for e in geometry.translation_effects if e.status != "preserved")
    diagnostics = tuple(RunDiagnostic(code=code, severity="warning", message=message,
        affected=(ScopeTarget(kind="source", target_id=request.intake.request.root_source_id),),
        sources=(request.as_reference(),), scope="Registered reader scope; no engineering approval",
        recovery="Supply a verified compatible reader/current runtime or preserve the reported gap") for code, message in messages)
    return AdapterResult(record_id=request.record_id + ":adapters", revision=request.revision,
        request=request, selection=selection, semantics=semantics, geometry=geometry, failure=failure,
        fields=fields, outcome=_outcome(selection, failure, fields, request, geometry),
        assembly_coverage=request.intake.assembly_coverage, diagnostics=(*request.intake.diagnostics, *diagnostics))


def adapt_cad(request: AdapterRequest, originals: Mapping[str, bytes], *,
              drivers: Mapping[str, BoundAdapter] | None = None) -> AdaptedPackage:
    """Run source semantics first, then geometry, under an exact verified binding.

    The host supplies current runtime/license evidence and read-only, macro-safe
    vendor integrations. No vendor support is implied by registering a name.
    """
    request = AdapterRequest.model_validate(request)
    preserved = intake.reload_cad_intake(request.intake.model_dump_json(), request.intake.request, originals)
    drivers = dict(drivers or {})
    registered = {a.record_id: a for a in request.registry.adapters}
    for key, driver in drivers.items():
        if key not in registered or driver.specification != registered[key]:
            raise ValueError("Driver binding differs from the exact registered specification")
    selection = select_adapter(request)
    if selection.status != "selected":
        return AdaptedPackage(_result(request, selection), preserved.originals, MappingProxyType({}))
    spec = _selected(request, selection)
    driver = drivers.get(spec.record_id)
    if driver is None or driver.read_semantics is None:
        failure = AdapterFailure(phase="binding", detail="Required verified reader bindings are unavailable")
        return AdaptedPackage(_result(request, selection, failure=failure), preserved.originals, MappingProxyType({}))
    invocation = AdapterInvocation(request, _scope(request, spec), preserved.originals)
    try:
        supplied = driver.read_semantics(invocation)
    except Exception as exc:
        failure = AdapterFailure(phase="semantics", detail="Reader failed: " + type(exc).__name__)
        return AdaptedPackage(_result(request, selection, failure=failure), preserved.originals, MappingProxyType({}))
    semantics = SemanticReport.model_validate(supplied)
    _validate_semantics(request, spec, semantics)
    if not _supports_geometry(spec):
        # No geometry work was requested by this capability. Keep the semantic
        # evidence and an explicit unsupported field, without inventing a report
        # or invoking a supplied callback for an unsupported phase.
        return AdaptedPackage(_result(request, selection, semantics=semantics), preserved.originals, MappingProxyType({}))
    if driver.read_geometry is None:
        failure = AdapterFailure(phase="geometry", detail="Required verified geometry reader binding is unavailable")
        return AdaptedPackage(_result(request, selection, semantics=semantics, failure=failure), preserved.originals, MappingProxyType({}))
    try:
        supplied_geometry = driver.read_geometry(GeometryInvocation(invocation, semantics))
    except Exception as exc:
        failure = AdapterFailure(phase="geometry", detail="Reader failed: " + type(exc).__name__)
        return AdaptedPackage(_result(request, selection, semantics=semantics, failure=failure), preserved.originals, MappingProxyType({}))
    geometry = GeometryReport.model_validate(supplied_geometry.report)
    _validate_geometry(request, spec, semantics, geometry)
    contents = _artifacts(request, geometry, supplied_geometry.contents)
    return AdaptedPackage(_result(request, selection, semantics, geometry), preserved.originals, contents)


def intake_inspectors(request: intake.IntakeRequest, registry: AdapterRegistry,
                      runtimes: tuple[RuntimeState, ...], drivers: Mapping[str, BoundAdapter]) -> Mapping[str, intake.Inspector]:
    """Bind registry inspection callbacks to intake without editing intake itself."""
    request = intake.IntakeRequest.model_validate(request)
    registry = AdapterRegistry.model_validate(registry)
    states = tuple(RuntimeState.model_validate(r) for r in runtimes)
    unique((r.adapter.record_id for r in states), "runtime adapter IDs")
    specs = {a.reader.reader.record_id: a for a in registry.adapters}
    callbacks = {}
    for assignment in request.readers:
        spec = specs.get(assignment.capability.reader.record_id)
        if spec is None or spec.reader != assignment.capability:
            raise ValueError("Intake reader capability does not match the registered verified reader")
        runtime = next((r for r in states if r.adapter == spec.as_reference()), None)
        driver = drivers.get(spec.record_id)
        if driver is not None and driver.specification != spec:
            raise ValueError("Stale intake reader binding")
        if _runtime_issue(spec, runtime) or driver is None or driver.inspect is None:
            continue  # Intake already reports unavailable assigned callbacks.
        def checked(call, bound=driver, captured=request):
            if call.request != captured or call.scope.request != captured.as_reference():
                raise ValueError("Stale intake inspection invocation")
            assignment = next((r for r in captured.readers if r.source_id == call.scope.source.source_id), None)
            source = next((s for s in captured.context.sources if s.source_id == call.scope.source.source_id), None)
            if (assignment is None or assignment.capability != bound.specification.reader
                    or call.capability != bound.specification.reader or call.scope.source != source
                    or call.scope.reader != bound.specification.reader.reader):
                raise ValueError("Intake invocation does not match its exact source/reader assignment")
            return bound.inspect(call)
        callbacks[spec.reader.reader.record_id] = checked
    return MappingProxyType(callbacks)


def reload_adapted_package(serialized: str | bytes, current_request: AdapterRequest,
                           originals: Mapping[str, bytes], artifacts: Mapping[str, bytes]) -> AdaptedPackage:
    """Validate stored evidence, derived summaries and byte hashes; no reader run."""
    result = AdapterResult.model_validate_json(serialized)
    result.assert_current(current_request)
    preserved = intake.reload_cad_intake(result.request.intake.model_dump_json(), result.request.intake.request, originals)
    contents = _artifacts(result.request, result.geometry, artifacts)
    regenerated = _result(result.request, result.selection, result.semantics, result.geometry, result.failure)
    if regenerated.fingerprint() != result.fingerprint():
        raise ValueError("Adapter snapshot differs from its source reports and derived diagnostics")
    return AdaptedPackage(result, preserved.originals, contents)
