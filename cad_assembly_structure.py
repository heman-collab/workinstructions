"""Assembly structure and part identity (frozen mindmap cad_structure).

Normalize an existing adapter graph into revision-scoped identities and world
placements. Source hierarchy is not assembly order, rigidity or build feasibility.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from hashlib import sha256
from math import fsum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

import cad_format_adapters as adapters
from run_records import RunDiagnostic
from work_instruction.assembly_contracts import RecordReference, RigidPose, ScopeTarget, SourceBinding, VersionedRecord
from work_instruction.contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Assembly structure and part identity"
OWNER_ID = "cad_structure"
SCHEMA = "cad-assembly-structure/1"
IMPLEMENTATION_REVISION = "wi-cad-assembly-structure-2"
ConfigurationState = Literal["active", "suppressed", "unresolved"]
Evidence = Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class StructureRecord(VersionedRecord):
    schema_version: Literal["cad-assembly-structure/1"] = SCHEMA


class SourceIdentity(ContractModel):
    identity_schema: Literal["cad-source-identity/1"] = "cad-source-identity/1"
    source: SourceBinding
    document_id: Identifier
    configuration: Text | None
    entity_id: Identifier
    kind: Literal["definition", "occurrence"]
    identity_basis: Literal["source_native_id", "source_neutral_id"]


def source_identity(entity: adapters.SourceEntity) -> SourceIdentity:
    entity = adapters.SourceEntity.model_validate(entity)
    return SourceIdentity(source=entity.source, document_id=entity.document_id,
        configuration=entity.configuration, entity_id=entity.entity_id, kind=entity.kind,
        identity_basis=entity.identity_basis)


def canonical_id(entity: adapters.SourceEntity) -> str:
    """Identity excludes labels, filenames, input order, run IDs and placements."""
    key = source_identity(entity)
    digest = sha256(canonical_json_bytes(key.model_dump(mode="json"))).hexdigest()
    return ("cad-def-" if key.kind == "definition" else "cad-occ-") + digest


class DefinitionBinding(ContractModel):
    occurrence: adapters.SourceEntity
    definition: adapters.SourceEntity
    evidence: Evidence

    @model_validator(mode="after")
    def roles(self) -> Self:
        if self.occurrence.kind != "occurrence" or self.definition.kind != "definition":
            raise ValueError("Definition binding needs exact occurrence and definition identities")
        unique((e.record_id for e in self.evidence), "definition binding evidence IDs")
        return self


class RootFrameBinding(ContractModel):
    root: adapters.SourceEntity
    world_to_parent: RigidPose
    evidence: Evidence

    @model_validator(mode="after")
    def roles(self) -> Self:
        if self.root.kind != "occurrence":
            raise ValueError("Root frame binding requires a source occurrence")
        unique((e.record_id for e in self.evidence), "root frame evidence IDs")
        return self


class StructureRequest(StructureRecord):
    adapter: adapters.AdapterResult
    world_frame_id: Identifier
    definition_bindings: tuple[DefinitionBinding, ...] = ()
    root_frames: tuple[RootFrameBinding, ...] = ()
    max_occurrences: PositiveInteger = 100000

    @model_validator(mode="after")
    def exact_bindings(self) -> Self:
        report = self.adapter.semantics
        entities = {e.identity(): e for e in report.entities} if report else {}
        instances = {i.occurrence.identity(): i for i in report.instances} if report else {}
        if sum(e.kind == "occurrence" for e in entities.values()) > self.max_occurrences:
            raise ValueError("Known occurrence inventory exceeds the explicit budget")
        unique((b.occurrence.identity() for b in self.definition_bindings), "definition binding occurrences")
        unique((b.root.identity() for b in self.root_frames), "root frame occurrences")
        for binding in self.definition_bindings:
            if any(entities.get(e.identity()) != e for e in (binding.occurrence, binding.definition)):
                raise ValueError("Definition binding refers to absent or stale source entities")
            instance = instances.get(binding.occurrence.identity())
            if instance and instance.definition is not None and instance.definition != binding.definition:
                raise ValueError("Explicit definition binding conflicts with the adapter's source link")
        for binding in self.root_frames:
            if entities.get(binding.root.identity()) != binding.root:
                raise ValueError("Root frame binding refers to an absent or stale occurrence")
            instance = instances.get(binding.root.identity())
            if instance is None or instance.parent is not None or instance.local_transform is None:
                raise ValueError("Root frame binding requires a reported root with a local transform")
            if (binding.world_to_parent.parent_frame_id != self.world_frame_id
                    or binding.world_to_parent.child_frame_id != instance.local_transform.parent_frame_id):
                raise ValueError("Root frame binding must connect the selected world to the root's exact parent frame")
        return self


class PartDefinition(ContractModel):
    definition_id: Identifier
    source: adapters.SourceEntity


class PartOccurrence(ContractModel):
    occurrence_id: Identifier
    source: adapters.SourceEntity
    definition_id: Identifier | None
    definition_basis: Literal["adapter", "explicit_binding", "unresolved"]
    parent_occurrence_id: Identifier | None
    parent_status: Literal["root", "resolved", "unresolved"]
    child_occurrence_ids: tuple[Identifier, ...]
    instance_path: tuple[Identifier, ...] | None
    configuration_state: ConfigurationState
    effective_configuration_state: ConfigurationState
    source_local_transform: RigidPose | None
    world_transform: RigidPose | None
    issues: tuple[Text, ...]


class HierarchyGroup(ContractModel):
    group_id: Identifier
    source_group: adapters.SourceEntity
    root_occurrence_id: Identifier
    parent_group_id: Identifier | None
    direct_member_occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    interpretation: Literal["source_hierarchy_only"] = "source_hierarchy_only"


class UnresolvedReference(ContractModel):
    kind: Literal["source_dependency", "definition", "instance_record"]
    source_id: Identifier
    reference: Text
    occurrence_id: Identifier | None
    target_source_id: Identifier | None
    status: Literal["missing", "unresolved"]
    detail: Text


class StructureCoverage(ContractModel):
    denominator_scope: Literal["retained_adapter_occurrence_identities"] = "retained_adapter_occurrence_identities"
    source_identity_status: adapters.FieldOutcome
    source_hierarchy_status: adapters.FieldOutcome
    source_transform_status: adapters.FieldOutcome
    known_definitions: NonnegativeInteger
    known_occurrences: NonnegativeInteger
    supplied_instance_records: NonnegativeInteger
    world_placed_occurrences: NonnegativeInteger
    active_occurrences: NonnegativeInteger
    suppressed_occurrences: NonnegativeInteger
    unresolved_configuration_occurrences: NonnegativeInteger
    status: Literal["available", "partial", "unavailable"]
    assembly_coverage: Literal["not_established", "incomplete"]


class StructureData(ContractModel):
    definitions: tuple[PartDefinition, ...]
    occurrences: tuple[PartOccurrence, ...]
    root_occurrence_ids: tuple[Identifier, ...]
    groups: tuple[HierarchyGroup, ...]
    unresolved_references: tuple[UnresolvedReference, ...]
    coverage: StructureCoverage
    diagnostics: tuple[RunDiagnostic, ...]
    limitations: tuple[Text, ...]


def _product(left: tuple[float, ...], right: tuple[float, ...]) -> tuple[float, ...]:
    # Shared RigidPose convention: row-major storage, column vectors, mm.
    # Both inputs have passed RigidPose validation. Its tolerated homogeneous-row
    # roundoff is not projective geometry: compose R_left R_right and R_left t_right
    # + t_left, then emit the exact affine row. Retain all source poses unchanged.
    return tuple(fsum([left[4*r+k] * right[4*k+c] for k in range(3)]
                     + ([left[4*r+3]] if c == 3 else []))
                 for r in range(3) for c in range(4)) + (0., 0., 0., 1.)


def _world_pose(request: StructureRequest, occurrence_id: str, instance: adapters.NativeInstance,
                parent: PartOccurrence | None, anchor: RootFrameBinding | None) -> tuple[RigidPose | None, str | None]:
    local = instance.local_transform
    if local is None:
        return None, "Source local transform is unavailable; no identity placement was assumed"
    if instance.parent is not None:
        if parent is None or parent.world_transform is None:
            return None, "Parent world transform is unresolved"
        # Parent/child native frame links are checked by SemanticReport. Keep
        # those native transforms intact; world output uses unique canonical frames.
        left = parent.world_transform.matrix
    elif anchor is not None:
        left = anchor.world_to_parent.matrix
    elif local.parent_frame_id == request.world_frame_id:
        left = None
    else:
        return None, "Root parent frame is not the selected world; an explicit root frame binding is required"
    try:
        matrix = (*local.matrix[:12], 0., 0., 0., 1.) if left is None else _product(left, local.matrix)
        pose = RigidPose(parent_frame_id=request.world_frame_id,
            child_frame_id=occurrence_id + ":frame", matrix=matrix)
    except (ValueError, OverflowError):
        return None, "Composed world transform is not representable as a finite shared rigid pose; no repair was applied"
    return pose, None


def _effective_state(own: ConfigurationState, parent: PartOccurrence | None) -> ConfigurationState:
    ancestor = parent.effective_configuration_state if parent else "active"
    if "suppressed" in (own, ancestor):
        return "suppressed"
    if "unresolved" in (own, ancestor):
        return "unresolved"
    return "active"


def _derive(request: StructureRequest) -> StructureData:
    report = request.adapter.semantics
    entities = report.entities if report else ()
    definitions = tuple(sorted((PartDefinition(definition_id=canonical_id(e), source=e)
                               for e in entities if e.kind == "definition"), key=lambda d: d.definition_id))
    occurrences = {canonical_id(e): e for e in entities if e.kind == "occurrence"}
    instances = {canonical_id(i.occurrence): i for i in report.instances} if report else {}
    bindings = {canonical_id(b.occurrence): b for b in request.definition_bindings}
    anchors = {canonical_id(b.root): b for b in request.root_frames}
    children = {key: [] for key in occurrences}
    roots = []
    for key, instance in instances.items():
        if instance.parent is None:
            roots.append(key)
        else:
            children[canonical_id(instance.parent)].append(key)
    for value in children.values():
        value.sort()
    roots.sort()
    # Root-first evaluation is solely for matrix composition, not assembly order.
    pending = deque(roots)
    ordered = []
    while pending:
        key = pending.popleft()
        ordered.append(key)
        pending.extend(children[key])
    if len(ordered) != len(instances):
        raise ValueError("Adapter hierarchy contains unreachable or cyclic instance records")
    ordered.extend(sorted(set(occurrences) - set(instances)))
    references = [UnresolvedReference(kind="source_dependency", source_id=d.reference.owner_source_id,
        reference=d.reference.reference, occurrence_id=None, target_source_id=d.reference.target_source_id,
        status=d.status, detail="Preserved intake dependency gap; identity binding does not supply missing source bytes")
        for d in request.adapter.request.intake.dependencies if d.status != "present"]
    normalized = {}
    for key in ordered:
        entity = occurrences[key]
        instance = instances.get(key)
        binding = bindings.get(key)
        definition = instance.definition if instance else None
        basis = "adapter" if definition is not None else "unresolved"
        if definition is None and binding is not None:
            definition, basis = binding.definition, "explicit_binding"
        issues = list(instance.issues) if instance else ["Known source occurrence has no extracted instance record"]
        if definition is None:
            references.append(UnresolvedReference(kind="definition", source_id=entity.source.source_id,
                reference=entity.entity_id, occurrence_id=key, target_source_id=None, status="unresolved",
                detail="No exact definition link; display names and filenames are not identity mappings"))
            issues.append("Definition reference is unresolved")
        parent_id = canonical_id(instance.parent) if instance and instance.parent else None
        parent = normalized.get(parent_id)
        if instance is None:
            references.append(UnresolvedReference(kind="instance_record", source_id=entity.source.source_id,
                reference=entity.entity_id, occurrence_id=key, target_source_id=None, status="unresolved",
                detail="Occurrence identity is known; hierarchy, path, configuration and placement are not extracted"))
            parent_status, state, path, local, world = "unresolved", "unresolved", None, None, None
        else:
            parent_status = "resolved" if instance.parent else "root"
            state, path, local = instance.configuration_state, instance.instance_path, instance.local_transform
            world, issue = _world_pose(request, key, instance, parent, anchors.get(key))
            if issue:
                issues.append(issue)
        effective = _effective_state(state, parent)
        if effective == "unresolved":
            issues.append("Effective configuration state is unresolved")
        normalized[key] = PartOccurrence(occurrence_id=key, source=entity,
            definition_id=canonical_id(definition) if definition else None, definition_basis=basis,
            parent_occurrence_id=parent_id, parent_status=parent_status, child_occurrence_ids=tuple(children[key]),
            instance_path=path, configuration_state=state, effective_configuration_state=effective,
            source_local_transform=local, world_transform=world, issues=tuple(issues))
    rows = tuple(normalized[key] for key in sorted(normalized))
    group_ids = {key: "cad-group-" + key.removeprefix("cad-occ-") for key, values in children.items() if values}
    groups = tuple(HierarchyGroup(group_id=group_ids[key], source_group=occurrences[key],
        root_occurrence_id=key, parent_group_id=group_ids.get(normalized[key].parent_occurrence_id),
        direct_member_occurrence_ids=tuple(children[key])) for key in sorted(group_ids))
    references = tuple(sorted(references, key=lambda r: (r.kind, r.occurrence_id or "", r.source_id, r.reference)))
    fields = {f.field: f for f in request.adapter.fields}
    if report is None:
        status = "unavailable"
    elif (references or request.adapter.assembly_coverage == "incomplete"
          or any(o.world_transform is None or o.effective_configuration_state == "unresolved" for o in rows)
          or any(fields[name].status not in {"recognized", "not_present"} for name in ("source_ids", "assembly_tree", "transforms"))):
        status = "partial"
    else:
        status = "available"
    coverage = StructureCoverage(source_identity_status=fields["source_ids"], source_hierarchy_status=fields["assembly_tree"],
        source_transform_status=fields["transforms"], known_definitions=len(definitions), known_occurrences=len(rows),
        supplied_instance_records=len(instances), world_placed_occurrences=sum(o.world_transform is not None for o in rows),
        active_occurrences=sum(o.effective_configuration_state == "active" for o in rows),
        suppressed_occurrences=sum(o.effective_configuration_state == "suppressed" for o in rows),
        unresolved_configuration_occurrences=sum(o.effective_configuration_state == "unresolved" for o in rows),
        status=status, assembly_coverage="incomplete" if references else request.adapter.assembly_coverage)
    diagnostics = list(request.adapter.diagnostics)
    request_reference = request.as_reference()
    for occurrence in rows:
        for issue in occurrence.issues:
            diagnostics.append(RunDiagnostic(code="cad_structure_gap", severity="warning", message=issue,
                affected=(ScopeTarget(kind="occurrence", target_id=occurrence.occurrence_id),),
                sources=(request_reference,), scope="Source hierarchy and coordinate reconstruction only",
                recovery="Supply current source instance data or exact identity/frame bindings; rebuild structure"))
    if status == "unavailable":
        diagnostics.append(RunDiagnostic(code="cad_structure_unavailable", severity="warning",
            message="No source semantic report; zero observed occurrences is not proof of an empty assembly",
            affected=(ScopeTarget(kind="source", target_id=request.adapter.request.intake.request.root_source_id),),
            sources=(request_reference,), scope="Adapter source evidence unavailable",
            recovery="Supply a current verified adapter semantic report"))
    limitations = (
        "Canonical identities are source-revision/configuration scoped, not permanent cross-revision product IDs",
        "Coverage denominators include retained source occurrence identities only; unobserved assembly content is not ruled out",
        "World poses include retained suppressed/unresolved source placements; configuration state must be honored by consumers",
        "Hierarchy groups preserve model-tree membership only; they do not establish rigidity, independent build feasibility or assembly order",
    ) + (report.limitations if report else ())
    return StructureData(definitions=definitions, occurrences=rows, root_occurrence_ids=tuple(roots), groups=groups,
        unresolved_references=references, coverage=coverage, diagnostics=tuple(diagnostics), limitations=limitations)


class StructureResult(StructureRecord):
    implementation_revision: Literal["wi-cad-assembly-structure-2"] = IMPLEMENTATION_REVISION
    request: StructureRequest
    structure: StructureData

    @model_validator(mode="after")
    def derived_handoff(self) -> Self:
        expected = _derive(self.request)
        if canonical_json_bytes(self.structure.model_dump(mode="json")) != canonical_json_bytes(expected.model_dump(mode="json")):
            raise ValueError("Structure snapshot differs from its source identities, hierarchy, placements or coverage")
        if self.record_id != self.request.record_id + ":structure" or self.revision != self.request.revision:
            raise ValueError("Structure result identity must bind its exact request revision")
        return self

    def assert_current(self, request: StructureRequest) -> None:
        request = StructureRequest.model_validate(request)
        if self.request.as_reference() != request.as_reference():
            raise ValueError("Stale structure: adapter sources/configuration/frames/identity bindings/settings changed")


@dataclass(frozen=True)
class StructuredAssembly:
    result: StructureResult
    source: adapters.AdaptedPackage

    def assert_current(self, request: StructureRequest) -> None:
        reload_assembly_structure(self.result.model_dump_json(), request, self.source)


def _source(request: StructureRequest, package: adapters.AdaptedPackage) -> adapters.AdaptedPackage:
    preserved = adapters.reload_adapted_package(package.result.model_dump_json(), request.adapter.request,
        package.originals, package.artifacts)
    if preserved.result.as_reference() != request.adapter.as_reference():
        raise ValueError("Structure request does not match the exact supplied adapter report")
    return preserved


def build_assembly_structure(request: StructureRequest, package: adapters.AdaptedPackage) -> StructuredAssembly:
    """Build only from validated adapter evidence and explicit sourced bindings."""
    request = StructureRequest.model_validate(request)
    preserved = _source(request, package)
    result = StructureResult(record_id=request.record_id + ":structure", revision=request.revision,
        request=request, structure=_derive(request))
    return StructuredAssembly(result, preserved)


def reload_assembly_structure(serialized: str | bytes, current_request: StructureRequest,
                              package: adapters.AdaptedPackage) -> StructuredAssembly:
    """Recompute all derived structure and validate original/artifact byte hashes."""
    result = StructureResult.model_validate_json(serialized)
    result.assert_current(current_request)
    return StructuredAssembly(result, _source(result.request, package))
