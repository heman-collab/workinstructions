"""Shared data contracts for the frozen work-instruction architecture.

These records validate structure, references and internal consistency. They do
not read CAD/BOM files, authenticate evidence, plan actions, execute a workflow,
or approve engineering/production work. All collections are immutable tuples.
"""
from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, StrictInt, StrictStr, model_validator

from .contract_core import (
    ContractModel, FiniteNumber, Identifier, NonnegativeInteger,
    PositiveInteger, Sha256, Text, canonical_json_bytes, unique,
)

Version = Literal["work-instruction-contracts/1"]
OutputProfile = Literal["diagnostic", "authored_manual_draft", "validated_planning_draft"]
RequirementPhase = Literal["planning", "execution", "both", "unresolved"]
QuantityKind = Literal[
    "length", "area", "volume", "mass", "force", "pressure", "torque", "energy",
    "duration", "temperature", "temperature_difference", "friction", "ratio",
    "count", "angle", "density", "speed", "acceleration",
]


class RecordReference(ContractModel):
    record_id: Identifier
    revision: Text
    record_sha256: Sha256
    fingerprint_version: Literal["wi-canonical-json/1"] = "wi-canonical-json/1"


class SourceBinding(ContractModel):
    source_id: Identifier
    revision: Text
    content_sha256: Sha256


class SourceRecord(ContractModel):
    source_id: Identifier
    revision: Text
    kind: Literal["bom", "cad", "prepared_input", "manual_recipe", "manual_worksheet", "engineering", "settings"]
    declared_format: Text
    location: Text
    availability: Literal["available", "unavailable", "unsupported", "unresolved"]
    content_sha256: Sha256 | None = None
    issue: Text | None = None
    dependency_source_ids: tuple[Identifier, ...] = ()
    declared_unit: Text | None = None

    @model_validator(mode="after")
    def source_status(self) -> Self:
        unique(self.dependency_source_ids, "source dependency IDs")
        if self.source_id in self.dependency_source_ids:
            raise ValueError("A source cannot depend on itself")
        if self.availability == "available" and self.content_sha256 is None:
            raise ValueError("Available source bytes require their supplied content hash")
        if self.availability != "available" and self.issue is None:
            raise ValueError("Unavailable/unsupported/unresolved sources require an issue")
        return self


class Quantity(ContractModel):
    value: FiniteNumber
    unit: Text
    quantity_kind: QuantityKind


class NormalizedQuantity(ContractModel):
    original: Quantity
    normalized: Quantity
    conversion_schema: Text
    validation_scope: Literal["units_only"] = "units_only"

    @model_validator(mode="after")
    def meaning_preserved(self) -> Self:
        if self.original.quantity_kind != self.normalized.quantity_kind:
            raise ValueError("Conversion cannot change quantity meaning")
        return self


def normalize_quantity(quantity: Quantity, target_unit: str | None = None) -> NormalizedQuantity:
    """Reuse the upstream unit owner; friction is explicitly mapped to ratio.

    This conversion performs no suitability/feasibility assessment and supplies
    no engineering defaults. Missing or incompatible units raise the owner's
    validation error. Import is lazy so schema-only use needs no CAD kernel.
    """
    from backend.app.core.measurements import normalize_measurement

    kind = "ratio" if quantity.quantity_kind == "friction" else quantity.quantity_kind
    result = normalize_measurement({"value": quantity.value, "unit": quantity.unit,
                                    "quantity_kind": kind}, target_unit)
    return NormalizedQuantity(
        original=quantity,
        normalized=Quantity(value=result["value"], unit=result["unit"],
                            quantity_kind=quantity.quantity_kind),
        conversion_schema=result["schema_version"],
    )


class BomQuantity(ContractModel):
    value: Annotated[FiniteNumber, Field(ge=0)] | None
    unit: Text | None
    basis: Literal["per_parent", "per_assembly", "run_total", "unresolved"]
    issue: Text | None = None

    @model_validator(mode="after")
    def preserve_unknowns(self) -> Self:
        if (self.value is None or self.unit is None or self.basis == "unresolved") and self.issue is None:
            raise ValueError("Missing quantity/unit/basis requires an explicit issue")
        return self


class BomRow(ContractModel):
    row_id: Identifier
    source_id: Identifier
    source_row_id: Text
    part_id: Identifier
    quantity: BomQuantity
    parent_part_id: Identifier | None = None
    description: Text | None = None

    @model_validator(mode="after")
    def parent_basis(self) -> Self:
        if self.quantity.basis == "per_parent" and self.parent_part_id is None:
            raise ValueError("Per-parent quantities need an explicit parent reference")
        return self


class RigidPose(ContractModel):
    """Row-major stored 4x4 matrix acting on column vectors; translation in mm."""
    parent_frame_id: Identifier
    child_frame_id: Identifier
    translation_unit: Literal["mm"] = "mm"
    convention: Literal["right_handed_column_vectors"] = "right_handed_column_vectors"
    matrix: Annotated[tuple[FiniteNumber, ...], Field(min_length=16, max_length=16)]

    @model_validator(mode="after")
    def rigid_right_handed(self) -> Self:
        if self.parent_frame_id == self.child_frame_id:
            raise ValueError("Parent and child frames must differ")
        # Numerical serialization roundoff only; not a manufacturing tolerance.
        tolerance = 1e-9
        m = self.matrix
        if any(abs(a-b) > tolerance for a,b in zip(m[12:], (0,0,0,1))):
            raise ValueError("A rigid pose requires the homogeneous last row [0,0,0,1]")
        rotation = tuple(tuple(m[4*i+j] for j in range(3)) for i in range(3))
        for i in range(3):
            for j in range(3):
                dot = sum(rotation[i][k]*rotation[j][k] for k in range(3))
                if abs(dot-(1 if i == j else 0)) > tolerance:
                    raise ValueError("Rotation must be orthonormal; scale/shear is unsupported")
        a,b,c = rotation
        determinant = a[0]*(b[1]*c[2]-b[2]*c[1])-a[1]*(b[0]*c[2]-b[2]*c[0])+a[2]*(b[0]*c[1]-b[1]*c[0])
        if abs(determinant-1) > tolerance:
            raise ValueError("Rotation must be right handed; reflected frames are unsupported")
        return self


class Occurrence(ContractModel):
    occurrence_id: Identifier
    definition_id: Identifier
    source_id: Identifier
    parent_occurrence_id: Identifier | None = None
    geometry_reference: Text | None = None
    placement: RigidPose | None = None
    issues: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def missing_geometry_explicit(self) -> Self:
        if (self.geometry_reference is None or self.placement is None) and not self.issues:
            raise ValueError("Missing geometry/placement requires an explicit issue")
        return self


class OccurrenceMapping(ContractModel):
    mapping_id: Identifier
    status: Literal["matched", "cad_only", "bom_only", "ambiguous", "conflicting"]
    occurrence_id: Identifier | None
    bom_row_ids: tuple[Identifier, ...]
    source_bindings: Annotated[tuple[SourceBinding, ...], Field(min_length=1)]
    evidence_references: tuple[RecordReference, ...] = ()
    issue: Text | None = None

    @model_validator(mode="after")
    def mapping_shape(self) -> Self:
        unique(self.bom_row_ids, "mapping row IDs")
        unique((x.source_id for x in self.source_bindings), "mapping source IDs")
        if self.status == "matched" and (self.occurrence_id is None or len(self.bom_row_ids) != 1):
            raise ValueError("A matched occurrence must reference exactly one BOM row")
        if self.status == "cad_only" and (self.occurrence_id is None or self.bom_row_ids):
            raise ValueError("CAD-only mapping requires an occurrence and no BOM row")
        if self.status == "bom_only" and (self.occurrence_id is not None or not self.bom_row_ids):
            raise ValueError("BOM-only mapping requires BOM rows and no occurrence")
        if self.status in {"ambiguous", "conflicting"} and not self.bom_row_ids and self.occurrence_id is None:
            raise ValueError("An unresolved mapping must identify its affected records")
        if self.status != "matched" and self.issue is None:
            raise ValueError("Non-matched associations require an explicit issue")
        return self


class InputSnapshot(ContractModel):
    schema_version: Version = "work-instruction-contracts/1"
    sources: Annotated[tuple[SourceRecord, ...], Field(min_length=1)]
    bom_rows: tuple[BomRow, ...] = ()
    occurrences: tuple[Occurrence, ...] = ()
    mappings: tuple[OccurrenceMapping, ...] = ()

    @model_validator(mode="after")
    def reference_integrity(self) -> Self:
        source_ids = unique((x.source_id for x in self.sources), "source IDs")
        rows = unique((x.row_id for x in self.bom_rows), "BOM row IDs")
        occurrences = unique((x.occurrence_id for x in self.occurrences), "occurrence IDs")
        unique((x.mapping_id for x in self.mappings), "mapping IDs")
        sources = {x.source_id:x for x in self.sources}
        for source in self.sources:
            if not set(source.dependency_source_ids) <= source_ids:
                raise ValueError("Source dependency references an unknown source")
        for row in self.bom_rows:
            if row.source_id not in source_ids or sources[row.source_id].kind != "bom":
                raise ValueError("BOM row must reference a BOM source")
        parents = {x.occurrence_id:x.parent_occurrence_id for x in self.occurrences}
        occurrence_records = {x.occurrence_id:x for x in self.occurrences}
        row_records = {x.row_id:x for x in self.bom_rows}
        for occurrence in self.occurrences:
            if occurrence.source_id not in source_ids or sources[occurrence.source_id].kind != "cad":
                raise ValueError("Occurrence must reference a CAD source")
            seen: set[str] = set()
            current: str | None = occurrence.occurrence_id
            while current is not None:
                if current in seen:
                    raise ValueError("Occurrence hierarchy contains a cycle")
                if current not in parents:
                    raise ValueError("Occurrence parent is missing from the snapshot")
                seen.add(current)
                current = parents[current]
        mapped: set[str] = set()
        for mapping in self.mappings:
            if mapping.occurrence_id is not None and mapping.occurrence_id not in occurrences:
                raise ValueError("Mapping references an unknown occurrence")
            if not set(mapping.bom_row_ids) <= rows:
                raise ValueError("Mapping references an unknown BOM row")
            if mapping.occurrence_id is not None:
                if mapping.occurrence_id in mapped:
                    raise ValueError("Represent ambiguous/conflicting associations in one occurrence mapping")
                mapped.add(mapping.occurrence_id)
            for binding in mapping.source_bindings:
                source = sources.get(binding.source_id)
                if source is None or source.revision != binding.revision or source.content_sha256 != binding.content_sha256:
                    raise ValueError("Mapping is bound to a stale or unknown source")
            required_sources = {row_records[row_id].source_id for row_id in mapping.bom_row_ids}
            if mapping.occurrence_id is not None:
                required_sources.add(occurrence_records[mapping.occurrence_id].source_id)
            if not required_sources <= {x.source_id for x in mapping.source_bindings}:
                raise ValueError("Mapping must bind every referenced CAD/BOM source")
        return self


class CadBomInputs(ContractModel):
    mode: Literal["cad_bom"]
    bom_source_id: Identifier
    cad_source_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]


class PreparedInputs(ContractModel):
    mode: Literal["prepared_search", "prepared_candidate"]
    prepared_source_id: Identifier
    prepared_record: RecordReference


class ManualInputs(ContractModel):
    mode: Literal["manual_recipe", "manual_worksheet"]
    authored_source_id: Identifier
    authored_record: RecordReference


ModeInputs = Annotated[CadBomInputs | PreparedInputs | ManualInputs, Field(discriminator="mode")]


class OutputPolicy(ContractModel):
    profile: OutputProfile
    destination: Text
    collision_policy: Literal["fail_if_exists", "new_run_directory"]


class RunLimits(ContractModel):
    """None means not supplied; the settings/preflight owner must resolve it."""
    elapsed_seconds: Annotated[FiniteNumber, Field(gt=0)] | None = None
    search_attempts: PositiveInteger | None = None


class InstructionRequest(ContractModel):
    schema_version: Version = "work-instruction-contracts/1"
    request_id: Identifier
    revision: Text
    run_id: Identifier
    attempt: NonnegativeInteger
    assembly_id: Identifier
    assembly_revision: Text
    build_quantity: PositiveInteger
    scope: Text
    inputs: InputSnapshot
    mode_inputs: ModeInputs
    output: OutputPolicy
    limits: RunLimits
    settings_input: RecordReference | None = None
    parent_request: RecordReference | None = None

    @model_validator(mode="after")
    def mode_references(self) -> Self:
        sources = {x.source_id:x for x in self.inputs.sources}
        mode = self.mode_inputs
        if isinstance(mode, CadBomInputs):
            unique(mode.cad_source_ids, "selected CAD sources")
            required = [(mode.bom_source_id,"bom"), *((x,"cad") for x in mode.cad_source_ids)]
        elif isinstance(mode, PreparedInputs):
            required = [(mode.prepared_source_id,"prepared_input")]
        else:
            required = [(mode.authored_source_id,mode.mode)]
        for source_id,kind in required:
            if source_id not in sources or sources[source_id].kind != kind:
                raise ValueError(f"Mode requires a declared {kind} source: {source_id}")
        if isinstance(mode, ManualInputs) and self.output.profile == "validated_planning_draft":
            raise ValueError("Authored input cannot directly request validated planning without the prepared validation pathway")
        if self.parent_request is not None and self.parent_request.record_id == self.request_id and self.parent_request.revision == self.revision:
            raise ValueError("A revised request cannot be its own parent revision")
        return self


class AffectedObject(ContractModel):
    kind: Literal["source", "part", "occurrence", "joint", "action", "step", "input_field"]
    object_id: Identifier
    field: Text | None = None


class InformationRequest(ContractModel):
    schema_version: Version = "work-instruction-contracts/1"
    question_id: Identifier
    revision: Text
    request: RecordReference
    settings: RecordReference | None = None
    source_bindings: tuple[SourceBinding, ...]
    requesting_owner: Identifier
    stage: Identifier
    affected: Annotated[tuple[AffectedObject, ...], Field(min_length=1)]
    question: Text
    expected_type: Literal["text", "number", "integer", "boolean", "choice"]
    expected_unit: Text | None = None
    alternatives: tuple[Text, ...] = ()
    acceptance_basis: Text
    blocking_scope: Text

    @model_validator(mode="after")
    def question_shape(self) -> Self:
        unique((x.source_id for x in self.source_bindings), "question source bindings")
        unique(self.alternatives, "answer alternatives")
        if self.expected_type == "choice" and not self.alternatives:
            raise ValueError("A choice question must supply its alternatives")
        if self.expected_type != "choice" and self.alternatives:
            raise ValueError("Alternatives belong to a choice question")
        if self.expected_unit is not None and self.expected_type not in {"integer", "number"}:
            raise ValueError("Only numeric questions may require units")
        return self


class InformationAnswer(ContractModel):
    answer_id: Identifier
    question_id: Identifier
    question_revision: Text
    request: RecordReference
    source_bindings: tuple[SourceBinding, ...]
    value: StrictStr | StrictBool | StrictInt | FiniteNumber
    unit: Text | None = None
    provider_id: Identifier
    evidence_references: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    supersedes_answer_id: Identifier | None = None


def check_answer_binding(question: InformationRequest, answer: InformationAnswer) -> None:
    """Check correlation and supplied shape; the specialist still validates truth."""
    if (question.question_id, question.revision, question.request) != (answer.question_id, answer.question_revision, answer.request):
        raise ValueError("Answer references a stale or different question/request")
    unique((x.source_id for x in answer.source_bindings), "answer source bindings")
    if {x.source_id:x for x in question.source_bindings} != {x.source_id:x for x in answer.source_bindings}:
        raise ValueError("Answer source revisions/hashes differ from the question")
    value = answer.value
    expected = question.expected_type
    matches = ((expected in {"text","choice"} and isinstance(value,str) and bool(value.strip()))
               or (expected == "boolean" and type(value) is bool)
               or (expected == "integer" and type(value) is int)
               or (expected == "number" and type(value) in {int,float}))
    if not matches:
        raise ValueError("Answer does not match the requested value type")
    if expected == "choice" and value not in question.alternatives:
        raise ValueError("Answer is not one of the declared alternatives")
    if question.expected_unit is not None and answer.unit is None:
        raise ValueError("Numeric answer requires its supplied unit")
    if question.expected_unit is not None and answer.unit is not None:
        from backend.app.core.measurements import normalize_measurement
        normalize_measurement({"value":value,"unit":answer.unit}, question.expected_unit)
    if expected not in {"number","integer"} and answer.unit is not None:
        raise ValueError("A nonnumeric answer cannot carry a physical unit")


class OwnerVerdict(ContractModel):
    owner_id: Identifier
    outcome: Literal["accepted", "rejected"]
    reason: Text
    evidence_references: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    revised_request: RecordReference | None = None


class InformationExchange(ContractModel):
    schema_version: Version = "work-instruction-contracts/1"
    question: InformationRequest
    state: Literal["open", "answered_pending_validation", "accepted", "rejected", "superseded"]
    answer: InformationAnswer | None = None
    verdict: OwnerVerdict | None = None
    superseding_question: RecordReference | None = None

    @model_validator(mode="after")
    def lifecycle_consistency(self) -> Self:
        if self.answer is not None:
            try:
                check_answer_binding(self.question,self.answer)
            except ValueError:
                # Preserve rejected stale/type/unit attempts in the audit record.
                # The rejection still requires the responsible owner's verdict.
                if self.state != "rejected":
                    raise
        if self.state == "open" and (self.answer is not None or self.verdict is not None):
            raise ValueError("An open question has no submitted answer or verdict")
        if self.state == "answered_pending_validation" and (self.answer is None or self.verdict is not None):
            raise ValueError("A submitted answer stays pending until an owner verdict")
        if self.state in {"accepted","rejected"}:
            if self.answer is None or self.verdict is None or self.verdict.outcome != self.state:
                raise ValueError("Resolved questions require the answer and matching owner verdict")
        if self.verdict is not None:
            if self.answer is None:
                raise ValueError("An owner verdict must retain the answer it evaluated")
            if self.verdict.owner_id != self.question.requesting_owner:
                raise ValueError("Only the original responsible owner supplies this verdict")
            if self.verdict.outcome == "accepted":
                revised = self.verdict.revised_request
                original = self.question.request
                if (revised is None or revised.record_id != original.record_id
                    or revised.revision == original.revision or revised.record_sha256 == original.record_sha256):
                    raise ValueError("Accepted answers require a new immutable request revision/fingerprint")
            elif self.verdict.revised_request is not None:
                raise ValueError("Rejected answers cannot supply an accepted revised request")
        if (self.state == "superseded") != (self.superseding_question is not None):
            raise ValueError("Superseded questions require an explicit successor reference")
        if (self.superseding_question is not None and self.superseding_question.record_id == self.question.question_id
            and self.superseding_question.revision == self.question.revision):
            raise ValueError("A question cannot supersede itself at the same revision")
        return self


class RequirementRecord(ContractModel):
    schema_version: Version = "work-instruction-contracts/1"
    requirement_id: Identifier
    revision: Text
    owner_id: Identifier
    affected: Annotated[tuple[AffectedObject, ...], Field(min_length=1)]
    applicability: Literal["applicable", "not_applicable", "insufficient_information"]
    applicability_basis: Text
    required_for: RequirementPhase
    due_stage: Identifier
    due_action_id: Identifier | None = None
    acceptance_basis: Text
    evidence_state: Literal["required", "proposed", "supplied", "verified", "failed", "unresolved"]
    evidence_references: tuple[RecordReference, ...] = ()
    blocking_scope: Text
    unresolved_reason: Text | None = None

    @model_validator(mode="after")
    def evidence_shape(self) -> Self:
        if self.evidence_state == "verified" and not self.evidence_references:
            raise ValueError("A supplied verified label requires owner evidence references")
        if (self.required_for == "unresolved" or self.applicability == "insufficient_information" or self.evidence_state == "unresolved") and self.unresolved_reason is None:
            raise ValueError("Unresolved phase/applicability/evidence requires a reason")
        return self


class OutputScope(ContractModel):
    """Result dimensions only. Owner gate evaluation is a later workflow task.

    No 'complete' designation or validated artifact may appear without reference
    to its owner's gate report. The referenced report is not verified here.
    """
    schema_version: Version = "work-instruction-contracts/1"
    request: RecordReference
    requested_profile: OutputProfile
    produced_profile: OutputProfile | None
    requested_completion: Literal["complete", "incomplete", "blocked"]
    command_outcome: Literal["succeeded", "invalid_input", "needs_information", "failed", "cancelled", "budget_limited"]
    engineering_completeness: Literal["unassessed", "incomplete", "complete"]
    validation_scope: Literal["unassessed", "partial", "declared_model"]
    search_quality: Literal["not_run", "supplied_candidate", "optimal_declared_model", "best_complete_unproven", "no_complete_candidate"]
    optimality_evidence: RecordReference | None = None
    coverage: Literal["not_checked", "incomplete", "blocked", "complete_draft"]
    document_integrity: Literal["not_checked", "incomplete", "failed", "passed"]
    review: Literal["pending", "current", "stale"]
    publication: Literal["not_requested", "pending", "complete", "failed"]
    gate_report: RecordReference | None = None
    open_execution_requirement_ids: tuple[Identifier, ...] = ()
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def claims_consistent(self) -> Self:
        unique(self.open_execution_requirement_ids,"open execution requirement IDs")
        if self.search_quality == "optimal_declared_model" and self.optimality_evidence is None:
            raise ValueError("An optimality claim requires the search owner's proof/scope reference")
        if self.requested_completion == "complete":
            if self.produced_profile != self.requested_profile:
                raise ValueError("Published diagnostics cannot complete a different requested profile")
            if self.gate_report is None or self.document_integrity != "passed":
                raise ValueError("Complete output requires a referenced gate report and document integrity")
            if self.publication == "failed":
                raise ValueError("Failed publication cannot claim a complete delivered result")
            if self.command_outcome not in {"succeeded","budget_limited"}:
                raise ValueError("Failed/invalid/blocked invocation cannot claim requested completion")
        if self.produced_profile == "validated_planning_draft":
            if (self.gate_report is None or self.coverage != "complete_draft"
                or self.engineering_completeness != "complete" or self.validation_scope != "declared_model"
                or self.document_integrity != "passed"
                or self.search_quality in {"not_run", "no_complete_candidate"}):
                raise ValueError("A validated planning draft needs consistent owner-supplied gate results")
        if self.produced_profile == "authored_manual_draft" and (self.gate_report is None or self.document_integrity != "passed"):
            raise ValueError("An authored manual draft requires its structural/content/integrity gate report")
        if self.produced_profile is None and self.publication == "complete":
            raise ValueError("Publication cannot complete without a produced artifact profile")
        return self


# Shared binding and identity contracts. These do not authenticate their sources.
def _same(left: ContractModel, right: ContractModel) -> bool:
    return canonical_json_bytes(left.model_dump(mode="json")) == canonical_json_bytes(right.model_dump(mode="json"))


def _distinct_refs(refs: tuple[RecordReference, ...], label: str) -> None:
    unique((r.record_id for r in refs), label)


def _dag(edges: dict[str, tuple[str, ...]], label: str) -> None:
    """Check identities/cycles only, without selecting or executing an order."""
    remaining = {key: set(values) for key, values in edges.items()}
    if any(not deps <= remaining.keys() for deps in remaining.values()):
        raise ValueError(f"{label} references an unknown dependency")
    ready = [key for key, deps in remaining.items() if not deps]
    reverse: dict[str, list[str]] = {key: [] for key in remaining}
    for key, deps in remaining.items():
        for dep in deps:
            reverse[dep].append(key)
    while ready:
        key = ready.pop()
        del remaining[key]
        for child in reverse[key]:
            if child in remaining:
                remaining[child].remove(key)
                if not remaining[child]:
                    ready.append(child)
    if remaining:
        raise ValueError(f"{label} contains a dependency cycle")


class SettingsDependency(ContractModel):
    consumer_id: Identifier
    snapshot_sha256: Sha256
    relevant_settings_sha256: Sha256
    schema_version: Literal["work-instruction-settings/1"] = "work-instruction-settings/1"
    subset_encoding: Literal["wi-settings-subset/1"] = "wi-settings-subset/1"

    @classmethod
    def from_result_binding(cls, binding: object) -> Self:
        # Lazy boundary import avoids a contracts/settings import cycle.
        from .planning_settings import ResultSettingsBinding
        value = ResultSettingsBinding.model_validate(binding)
        return cls(consumer_id=value.consumer_id, snapshot_sha256=value.producing_snapshot_sha256,
                   relevant_settings_sha256=value.relevant_settings_sha256)


class ContractContext(ContractModel):
    assembly_id: Identifier
    assembly_revision: Text
    request: RecordReference
    sources: tuple[SourceBinding, ...]
    settings: tuple[SettingsDependency, ...]
    dependencies: tuple[RecordReference, ...]

    @model_validator(mode="after")
    def distinct_bindings(self) -> Self:
        unique((s.source_id for s in self.sources), "context sources")
        unique((s.consumer_id for s in self.settings), "context settings consumers")
        _distinct_refs(self.dependencies, "context dependencies")
        if len({s.snapshot_sha256 for s in self.settings}) > 1:
            raise ValueError("One context cannot mix settings snapshots")
        return self

    def assert_current(self, current: ContractContext, *, allow_equivalent_settings: bool = False) -> None:
        """Check the declared dependency set; callers supply all relevant inputs.

        Cross-run reuse can explicitly allow a new full settings snapshot only
        when each relevant subset is identical. The producing record is retained.
        """
        def document(context: ContractContext) -> dict:
            value = context.model_dump(mode="json")
            for key, identity in (("sources", "source_id"), ("settings", "consumer_id"), ("dependencies", "record_id")):
                value[key] = sorted(value[key], key=lambda r: r[identity])
            if allow_equivalent_settings:
                for item in value["settings"]:
                    del item["snapshot_sha256"]
            return value
        if canonical_json_bytes(document(self)) != canonical_json_bytes(document(current)):
            raise ValueError("Stale or incompatible assembly/request/source/settings/evidence context")


    def assert_extension_of(self, parent: ContractContext) -> None:
        """Accept derived evidence at an orchestration boundary only.

        Native products retain their complete producing context. A coordinator
        has the run inputs before derived records exist, so its dependency set
        is a required subset, not a replacement for the owner's evidence.
        Exact currentness checks within owners and for reuse remain unchanged.
        """
        self.validated_replace(dependencies=parent.dependencies).assert_current(parent)
        actual = {ref.record_id: ref for ref in self.dependencies}
        if any(actual.get(ref.record_id) != ref for ref in parent.dependencies):
            raise ValueError("Derived context omits or changes coordinator evidence")


class VersionedRecord(ContractModel):
    schema_version: Version = "work-instruction-contracts/1"
    record_id: Identifier
    revision: Text

    def as_reference(self) -> RecordReference:
        return RecordReference(record_id=self.record_id, revision=self.revision, record_sha256=self.fingerprint())


class BoundRecord(VersionedRecord):
    context: ContractContext


class ScopeTarget(ContractModel):
    kind: Literal["assembly", "source", "occurrence", "part", "feature", "joint", "group", "action",
                  "state", "requirement", "path_segment", "step", "asset", "page", "tool", "fixture"]
    target_id: Identifier


class ContractFinding(ContractModel):
    code: Identifier
    severity: Literal["information", "warning", "blocker"]
    message: Text
    affected: Annotated[tuple[ScopeTarget, ...], Field(min_length=1)]
    evidence: tuple[RecordReference, ...] = ()


class ArtifactReference(ContractModel):
    artifact_id: Identifier
    location: Text
    media_type: Text
    content_sha256: Sha256
    byte_count: NonnegativeInteger

    def assert_bytes(self, content: bytes) -> None:
        """Optional integrity check on supplied bytes; no file/network access."""
        import hashlib
        if len(content) != self.byte_count or hashlib.sha256(content).hexdigest() != self.content_sha256:
            raise ValueError("Artifact bytes do not match their size/hash")


class UnresolvedQuantity(ContractModel):
    representation: Literal["range", "uncertainty", "unsupported"]
    quantity_kind: QuantityKind
    unit: Text
    supplied_expression: Text
    unresolved_reason: Text
    resolution: Literal["unresolved"] = "unresolved"


class SourcedQuantity(ContractModel):
    name: Identifier
    value: Quantity | UnresolvedQuantity
    sources: Annotated[tuple[RecordReference, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def explicit_quantity(self) -> Self:
        _distinct_refs(self.sources, "quantity sources")
        if isinstance(self.value, Quantity):
            normalize_quantity(self.value)  # Validate units without replacing the original observation.
        return self


class EvidenceRecord(BoundRecord):
    source_status: Literal["inferred", "proposed", "declared", "verified", "conflicting", "unresolved", "rejected"]
    handoff_status: Literal["proposed", "declared", "verified", "conflicting", "unresolved", "rejected"]
    claim: Text
    targets: Annotated[tuple[ScopeTarget, ...], Field(min_length=1)]
    original_records: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    verification_report: RecordReference | None = None
    owner_id: Identifier

    @model_validator(mode="after")
    def no_evidence_promotion(self) -> Self:
        expected = "proposed" if self.source_status == "inferred" else self.source_status
        if self.handoff_status != expected:
            raise ValueError("Assembly handoff cannot promote or erase an evidence status")
        if self.handoff_status == "verified" and self.verification_report is None:
            raise ValueError("A verified label requires a supplied owner verification report")
        return self


class FrameDefinition(ContractModel):
    frame_id: Identifier
    parent_frame_id: Identifier | None = None
    placement: RigidPose | None = None

    @model_validator(mode="after")
    def frame_binding(self) -> Self:
        if self.parent_frame_id is None:
            if self.placement is not None:
                raise ValueError("A root frame has no parent transform")
        elif self.placement is None or (self.placement.parent_frame_id, self.placement.child_frame_id) != (self.parent_frame_id, self.frame_id):
            raise ValueError("Frame placement must identify its exact parent and child")
        return self


class AssemblyGroup(ContractModel):
    group_id: Identifier
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    rigidity: Literal["declared_rigid", "verified_rigid", "flexible", "unresolved"]
    evidence: tuple[RecordReference, ...] = ()

    @model_validator(mode="after")
    def group_members(self) -> Self:
        unique(self.occurrence_ids, "group occurrence IDs")
        if self.rigidity == "verified_rigid" and not self.evidence:
            raise ValueError("Verified rigidity needs owner evidence")
        return self


class AssemblyJoint(ContractModel):
    joint_id: Identifier
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=2)]
    connection_evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    specification: RecordReference | None = None
    unresolved_reason: Text | None = None

    @model_validator(mode="after")
    def joint_members(self) -> Self:
        unique(self.occurrence_ids, "joint occurrence IDs")
        if self.specification is None and self.unresolved_reason is None:
            raise ValueError("Missing joining specification must remain explicit")
        return self


class AuthoredOccurrence(ContractModel):
    """Physical identity declared in a manual source without inventing CAD geometry."""
    occurrence_id: Identifier
    definition_id: Identifier
    source_id: Identifier
    parent_occurrence_id: Identifier | None = None
    bom_row_id: Identifier | None = None
    evidence_status: Literal["declared"] = "declared"


class AssemblyModel(BoundRecord):
    inputs: InputSnapshot
    frames: tuple[FrameDefinition, ...] = ()
    authored_occurrences: tuple[AuthoredOccurrence, ...] = ()
    groups: tuple[AssemblyGroup, ...] = ()
    joints: tuple[AssemblyJoint, ...] = ()

    def occurrence_ids(self) -> set[str]:
        return {o.occurrence_id for o in (*self.inputs.occurrences, *self.authored_occurrences)}

    @model_validator(mode="after")
    def model_references(self) -> Self:
        frames = unique((f.frame_id for f in self.frames), "frame IDs")
        _dag({f.frame_id: (f.parent_frame_id,) if f.parent_frame_id else () for f in self.frames}, "Frame hierarchy")
        occurrences = unique((o.occurrence_id for o in (*self.inputs.occurrences, *self.authored_occurrences)), "assembly occurrence IDs")
        unique((g.group_id for g in self.groups), "group IDs")
        unique((j.joint_id for j in self.joints), "joint IDs")
        sources = {s.source_id: s for s in self.context.sources}
        source_records = {s.source_id: s for s in self.inputs.sources}
        rows = {r.row_id: r for r in self.inputs.bom_rows}
        for occurrence in self.authored_occurrences:
            if occurrence.source_id not in source_records or source_records[occurrence.source_id].kind not in {"manual_recipe", "manual_worksheet"}:
                raise ValueError("Authored occurrences require a declared manual source")
            if occurrence.bom_row_id is not None and (
                occurrence.bom_row_id not in rows or rows[occurrence.bom_row_id].part_id != occurrence.definition_id
            ):
                raise ValueError("Authored occurrence has an unknown or different BOM definition")
        _dag({o.occurrence_id: (o.parent_occurrence_id,) if o.parent_occurrence_id else ()
              for o in (*self.inputs.occurrences, *self.authored_occurrences)}, "Assembly occurrence hierarchy")
        for source in self.inputs.sources:
            if source.availability == "available":
                expected = SourceBinding(source_id=source.source_id, revision=source.revision, content_sha256=source.content_sha256)
                if sources.get(source.source_id) != expected:
                    raise ValueError("Model must bind each available source revision/hash")
        unique((o.placement.child_frame_id for o in self.inputs.occurrences if o.placement), "physical occurrence coordinate frames")
        for occurrence in self.inputs.occurrences:
            if occurrence.placement and not {occurrence.placement.parent_frame_id, occurrence.placement.child_frame_id} <= frames:
                raise ValueError("Occurrence pose references an undeclared coordinate frame")
        for group in (*self.groups, *self.joints):
            if not set(group.occurrence_ids) <= occurrences:
                raise ValueError("Group/joint references an unknown physical occurrence")
        return self


class OccurrenceUse(ContractModel):
    occurrence_id: Identifier
    role: Literal["introduced", "reference", "removed", "replacement"]
    quantity: Annotated[PositiveInteger, Field(le=1)] = 1


class ActionCondition(ContractModel):
    condition_id: Identifier
    description: Text
    required_for: RequirementPhase
    evidence: tuple[RecordReference, ...]
    status: Literal["required", "proposed", "supplied", "verified", "failed", "unresolved"]
    unresolved_reason: Text | None = None

    @model_validator(mode="after")
    def condition_status(self) -> Self:
        if self.status == "verified" and not self.evidence:
            raise ValueError("Verified conditions require owner evidence")
        if (self.required_for == "unresolved" or self.status == "unresolved") and self.unresolved_reason is None:
            raise ValueError("Unknown condition phase/status needs a reason")
        return self


ActionKind = Literal["position", "insert", "fasten", "tighten", "join", "inspect", "transfer", "reorient",
                     "fixture_add", "fixture_remove", "hold", "release", "cure", "wait", "readiness_check",
                     "remove", "loosen", "replace", "group_build", "group_mount", "group_finish", "unsupported"]


class AssemblyAction(VersionedRecord):
    kind: ActionKind
    occurrences: tuple[OccurrenceUse, ...]
    joint_ids: tuple[Identifier, ...] = ()
    group_ids: tuple[Identifier, ...] = ()
    depends_on: tuple[Identifier, ...] = ()
    method: Text | None = None
    tools: tuple[RecordReference, ...] = ()
    parameters: tuple[SourcedQuantity, ...] = ()
    preconditions: tuple[ActionCondition, ...] = ()
    completion_conditions: tuple[ActionCondition, ...] = ()
    effects: tuple[RecordReference, ...] = ()
    evidence: tuple[RecordReference, ...] = ()
    safety_requirements: tuple[RecordReference, ...] = ()
    authored_by: Identifier
    provenance: Literal["authored", "generated_proposal", "owner_defined"]
    original_action_kind: Text | None = None
    unsupported_reason: Text | None = None

    @model_validator(mode="after")
    def action_shape(self) -> Self:
        unique((o.occurrence_id for o in self.occurrences), "action occurrence IDs")
        for values, label in ((self.depends_on, "action dependencies"), (self.joint_ids, "action joints"), (self.group_ids, "action groups")):
            unique(values, label)
        unique((p.name for p in self.parameters), "action parameter names")
        unique((c.condition_id for c in (*self.preconditions, *self.completion_conditions)), "action condition IDs")
        _distinct_refs(self.tools, "action tool references")
        if self.kind == "unsupported":
            if self.original_action_kind is None or self.unsupported_reason is None:
                raise ValueError("Unsupported actions must retain their original kind and reason")
        elif self.original_action_kind is not None or self.unsupported_reason is not None:
            raise ValueError("Unsupported metadata belongs to an explicit unsupported action")
        return self


class ActionCatalogue(BoundRecord):
    model: AssemblyModel
    actions: Annotated[tuple[AssemblyAction, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def catalogue_integrity(self) -> Self:
        self.model.context.assert_current(self.context)
        unique((a.record_id for a in self.actions), "canonical action IDs")
        _dag({a.record_id: a.depends_on for a in self.actions}, "Action catalogue")
        occurrences = self.model.occurrence_ids()
        joints = {j.joint_id for j in self.model.joints}
        groups = {g.group_id for g in self.model.groups}
        for action in self.actions:
            if not {o.occurrence_id for o in action.occurrences} <= occurrences or not set(action.joint_ids) <= joints or not set(action.group_ids) <= groups:
                raise ValueError("Action references an unknown occurrence/joint/group")
        return self


class OccurrenceState(ContractModel):
    occurrence_id: Identifier
    installation: Literal["uninstalled", "positioned", "installed", "removed"]
    attachment: Literal["unattached", "resting", "held", "clamped", "loosely_fastened", "joined"]
    placement: RigidPose | None = None
    support_evidence: tuple[RecordReference, ...] = ()


class JointState(ContractModel):
    joint_id: Identifier
    connection: Literal["open", "loose", "tightened", "joined"]
    inspection: Literal["unassessed", "passed", "failed"]
    evidence: tuple[RecordReference, ...] = ()

    @model_validator(mode="after")
    def inspection_evidence(self) -> Self:
        if self.inspection != "unassessed" and not self.evidence:
            raise ValueError("Assessed joint inspection needs owner evidence")
        return self


class ActionProgress(ContractModel):
    action_id: Identifier
    status: Literal["pending", "in_progress", "completed", "blocked", "failed", "interrupted"]
    completion_record: RecordReference | None = None
    reason: Text | None = None

    @model_validator(mode="after")
    def completion_shape(self) -> Self:
        if (self.status == "completed") != (self.completion_record is not None):
            raise ValueError("Only completed actions carry a completion record, and must carry one")
        if self.status in {"blocked", "failed", "interrupted"} and self.reason is None:
            raise ValueError("Incomplete progress needs an explicit reason")
        return self


class AssemblyState(BoundRecord):
    catalogue: RecordReference
    occurrences: tuple[OccurrenceState, ...]
    joints: tuple[JointState, ...]
    groups: tuple[AssemblyGroup, ...]
    progress: tuple[ActionProgress, ...]
    execution_scope: Literal["planning_simulation"] = "planning_simulation"

    @model_validator(mode="after")
    def state_identities(self) -> Self:
        occurrence_ids = unique((o.occurrence_id for o in self.occurrences), "state occurrence IDs")
        unique((j.joint_id for j in self.joints), "state joint IDs")
        unique((g.group_id for g in self.groups), "state group IDs")
        unique((p.action_id for p in self.progress), "state action progress IDs")
        if any(not set(g.occurrence_ids) <= occurrence_ids for g in self.groups):
            raise ValueError("State group contains an unknown occurrence")
        return self

    def assert_catalogue(self, catalogue: ActionCatalogue) -> None:
        self.context.assert_current(catalogue.context)
        if self.catalogue != catalogue.as_reference():
            raise ValueError("State refers to a stale catalogue")
        if {o.occurrence_id for o in self.occurrences} != catalogue.model.occurrence_ids():
            raise ValueError("State must retain the full physical occurrence inventory, including removals")
        if {j.joint_id for j in self.joints} != {j.joint_id for j in catalogue.model.joints}:
            raise ValueError("State must retain the full joint inventory")
        if {p.action_id for p in self.progress} != {a.record_id for a in catalogue.actions}:
            raise ValueError("State must retain all catalogue action progress")
        frames = {f.frame_id for f in catalogue.model.frames}
        if any(o.placement and not {o.placement.parent_frame_id, o.placement.child_frame_id} <= frames for o in self.occurrences):
            raise ValueError("State contains an unknown placement frame")
        known_frames = {o.occurrence_id: o.placement.child_frame_id for o in catalogue.model.inputs.occurrences if o.placement}
        if any(o.placement and o.occurrence_id in known_frames and o.placement.child_frame_id != known_frames[o.occurrence_id] for o in self.occurrences):
            raise ValueError("State reassigned another occurrence's coordinate frame")


class TransitionRequest(BoundRecord):
    idempotency_key: Identifier
    catalogue: RecordReference
    action_id: Identifier
    expected_state: RecordReference


class TransitionRecord(BoundRecord):
    request: TransitionRequest
    owner_id: Literal["wi_state"] = "wi_state"
    outcome: Literal["pending", "accepted", "rejected", "unresolved", "conflict"]
    resulting_state: RecordReference | None = None
    validation_receipts: tuple[RecordReference, ...] = ()
    reason: Text
    execution_scope: Literal["planning_simulation"] = "planning_simulation"

    @model_validator(mode="after")
    def transition_shape(self) -> Self:
        self.request.context.assert_current(self.context)
        if self.outcome == "accepted":
            if self.resulting_state is None or not self.validation_receipts:
                raise ValueError("Accepted transitions need an owner state result and validation receipts")
            if self.resulting_state == self.request.expected_state:
                raise ValueError("Accepted transition must identify a new state revision")
        elif self.resulting_state is not None:
            raise ValueError("A nonaccepted transition cannot commit a resulting state")
        return self


class DeduplicationEntry(ContractModel):
    idempotency_key: Identifier
    request: RecordReference
    outcome: RecordReference


class StateCheckpoint(BoundRecord):
    catalogue: ActionCatalogue
    states: Annotated[tuple[AssemblyState, ...], Field(min_length=1)]
    initial_state: RecordReference
    accepted_state: RecordReference
    history: tuple[TransitionRecord, ...]
    pending: tuple[TransitionRequest, ...]
    deduplication: tuple[DeduplicationEntry, ...]

    @model_validator(mode="after")
    def checkpoint_integrity(self) -> Self:
        self.catalogue.context.assert_current(self.context)
        state_refs = {s.as_reference() for s in self.states}
        if len(state_refs) != len(self.states) or len({(s.record_id, s.revision) for s in self.states}) != len(self.states):
            raise ValueError("Duplicate/conflicting checkpoint state revision")
        for state in self.states:
            state.assert_catalogue(self.catalogue)
        if self.initial_state not in state_refs or self.accepted_state not in state_refs:
            raise ValueError("Checkpoint initial/current state is missing or stale")
        unique((h.record_id for h in self.history), "transition history IDs")
        unique((h.request.record_id for h in self.history), "transition request IDs")
        unique((h.request.idempotency_key for h in self.history), "committed idempotency keys")
        unique((p.idempotency_key for p in self.pending), "pending idempotency keys")
        unique((p.record_id for p in self.pending), "pending request IDs")
        unique((d.idempotency_key for d in self.deduplication), "deduplication keys")
        actions = {a.record_id for a in self.catalogue.actions}
        current = self.initial_state
        visited = {current}
        for history in self.history:
            history.context.assert_current(self.context)
            req = history.request
            if history.outcome == "pending":
                raise ValueError("Pending proposals belong in pending work, not resolved history/deduplication")
            if req.catalogue != self.catalogue.as_reference() or req.action_id not in actions:
                raise ValueError("History refers to an unknown/stale catalogue action")
            if req.expected_state != current:
                if history.outcome != "conflict":
                    raise ValueError("Only an explicit conflict can retain a stale expected-state request")
            if history.outcome == "accepted":
                if history.resulting_state not in state_refs or history.resulting_state in visited:
                    raise ValueError("Accepted history requires a new stored state")
                before = next(s for s in self.states if s.as_reference() == current)
                after = next(s for s in self.states if s.as_reference() == history.resulting_state)
                if next(p for p in before.progress if p.action_id == req.action_id).status == "completed":
                    raise ValueError("An accepted action cannot complete an already completed action again")
                if next(p for p in after.progress if p.action_id == req.action_id).status not in {"in_progress", "completed"}:
                    raise ValueError("Accepted action history disagrees with its recorded progress")
                current = history.resulting_state
                visited.add(current)
        if current != self.accepted_state or visited != state_refs:
            raise ValueError("Checkpoint accepted state/history/stored states disagree")
        expected = {h.request.idempotency_key: DeduplicationEntry(idempotency_key=h.request.idempotency_key,
                    request=h.request.as_reference(), outcome=h.as_reference()) for h in self.history}
        if {d.idempotency_key: d for d in self.deduplication} != expected:
            raise ValueError("Checkpoint must retain the exact request/outcome deduplication ledger")
        for pending in self.pending:
            pending.context.assert_current(self.context)
            if (pending.expected_state != current or pending.catalogue != self.catalogue.as_reference()
                    or pending.action_id not in actions or pending.idempotency_key in expected
                    or pending.record_id in {h.request.record_id for h in self.history}):
                raise ValueError("Pending work must be current, distinct and uncommitted")
        return self

    def assert_current(self, context: ContractContext, catalogue: RecordReference) -> None:
        self.context.assert_current(context)
        if catalogue != self.catalogue.as_reference():
            raise ValueError("Checkpoint belongs to a stale catalogue")


# Specialist validation and whole-plan coverage envelopes.
class AssessmentScope(ContractModel):
    targets: Annotated[tuple[ScopeTarget, ...], Field(min_length=1)]
    path_segments: tuple[Identifier, ...] = ()
    phases: tuple[Identifier, ...] = ()
    geometry_basis: Literal["not_geometric", "nominal_only", "tolerance_assessed", "unresolved"]
    limitations: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def scope_unique(self) -> Self:
        if len(set(self.targets)) != len(self.targets):
            raise ValueError("Duplicate assessment targets")
        unique(self.path_segments, "assessed path segments")
        unique(self.phases, "assessed phases")
        if self.geometry_basis == "unresolved" and not self.limitations:
            raise ValueError("Unresolved geometry scope needs a limitation")
        return self


class OccurrencePose(ContractModel):
    occurrence_id: Identifier
    placement: RigidPose


class MotionSegment(ContractModel):
    segment_id: Identifier
    kind: Literal["translation", "rotation", "combined", "transfer", "unsupported"]
    moving_occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    frame_id: Identifier
    start_poses: tuple[OccurrencePose, ...]
    end_poses: tuple[OccurrencePose, ...]
    trajectory: RecordReference | None = None
    holding_conditions: tuple[RecordReference, ...] = ()
    unsupported_description: Text | None = None

    @model_validator(mode="after")
    def motion_representation(self) -> Self:
        moving = unique(self.moving_occurrence_ids, "moving occurrence IDs")
        for poses in (self.start_poses, self.end_poses):
            children = unique((p.occurrence_id for p in poses), "moving pose occurrences")
            unique((p.placement.child_frame_id for p in poses), "moving pose frames")
            if any(p.placement.parent_frame_id != self.frame_id for p in poses):
                raise ValueError("Motion endpoint poses must use their declared common frame")
            if self.kind != "unsupported" and children != moving:
                raise ValueError("Motion endpoints must preserve every moving occurrence frame")
        if self.kind == "unsupported":
            if self.unsupported_description is None:
                raise ValueError("Unsupported motion must retain its intended movement and limitation")
        elif self.unsupported_description is not None:
            raise ValueError("Unsupported metadata requires unsupported motion status")
        if self.kind in {"rotation", "combined", "transfer"} and self.trajectory is None:
            raise ValueError("Non-translation motion needs an explicit trajectory reference, not an inferred straight line")
        if self.kind == "translation":
            starts = {p.occurrence_id: p.placement.matrix for p in self.start_poses}
            for end in self.end_poses:
                if any(starts[end.occurrence_id][i] != end.placement.matrix[i] for i in (0,1,2,4,5,6,8,9,10)):
                    raise ValueError("Translation cannot conceal a changed orientation; retain rotation/combined motion explicitly")
        if self.kind != "unsupported":
            if {p.occurrence_id: p.placement.child_frame_id for p in self.start_poses} != {p.occurrence_id: p.placement.child_frame_id for p in self.end_poses}:
                raise ValueError("Motion cannot change a physical occurrence's coordinate-frame identity")
        return self


class MotionRequest(BoundRecord):
    # Stable action ID/catalogue reference avoids a cyclic action/path fingerprint.
    action_id: Identifier
    catalogue: RecordReference
    before_state: RecordReference
    segments: Annotated[tuple[MotionSegment, ...], Field(min_length=1)]
    obstacles: tuple[RecordReference, ...]
    tools: tuple[RecordReference, ...]
    fixtures: tuple[RecordReference, ...]
    handling_equipment: tuple[RecordReference, ...]
    environment_completeness: Literal["owner_declared_complete", "limited", "unresolved"]
    limitations: tuple[Text, ...]
    clearance_requirements: tuple[RecordReference, ...]

    @model_validator(mode="after")
    def motion_scope(self) -> Self:
        unique((s.segment_id for s in self.segments), "motion segment IDs")
        for refs in (self.obstacles, self.tools, self.fixtures, self.handling_equipment, self.clearance_requirements):
            _distinct_refs(refs, "motion context references")
        if self.environment_completeness != "owner_declared_complete" and not self.limitations:
            raise ValueError("Missing environment scope needs explicit limitations")
        for previous, following in zip(self.segments, self.segments[1:]):
            if previous.kind != "unsupported" and following.kind != "unsupported":
                if previous.frame_id != following.frame_id or {p.occurrence_id: p for p in previous.end_poses} != {p.occurrence_id: p for p in following.start_poses}:
                    raise ValueError("Motion segments must preserve a continuous declared pose history")
        return self

    def assert_catalogue(self, catalogue: ActionCatalogue) -> None:
        self.context.assert_current(catalogue.context)
        if self.catalogue != catalogue.as_reference() or self.action_id not in {a.record_id for a in catalogue.actions}:
            raise ValueError("Motion request references a stale or unknown catalogue action")
        frames = {f.frame_id for f in catalogue.model.frames}
        action = next(a for a in catalogue.actions if a.record_id == self.action_id)
        scoped = {o.occurrence_id for o in action.occurrences}
        scoped.update(o for g in catalogue.model.groups if g.group_id in action.group_ids for o in g.occurrence_ids)
        scoped.update(o for j in catalogue.model.joints if j.joint_id in action.joint_ids for o in j.occurrence_ids)
        known_frames = {o.occurrence_id: o.placement.child_frame_id for o in catalogue.model.inputs.occurrences if o.placement}
        for segment in self.segments:
            if not set(segment.moving_occurrence_ids) <= catalogue.model.occurrence_ids() or segment.frame_id not in frames:
                raise ValueError("Motion request contains unknown physical occurrences or frames")
            if not set(segment.moving_occurrence_ids) <= scoped:
                raise ValueError("Motion request moves an occurrence outside its canonical action scope")
            if any(p.placement.child_frame_id not in frames for p in (*segment.start_poses, *segment.end_poses)):
                raise ValueError("Motion endpoints contain an undeclared occurrence frame")
            if any(p.occurrence_id in known_frames and p.placement.child_frame_id != known_frames[p.occurrence_id]
                   for p in (*segment.start_poses, *segment.end_poses)):
                raise ValueError("Motion reassigned another occurrence's coordinate frame")


class RequiredCheck(ContractModel):
    check_id: Identifier
    owner_id: Identifier
    required_basis: Literal["native_check", "declaration_review"]
    scope: AssessmentScope


class ValidationRequest(BoundRecord):
    action: RecordReference
    before_state: RecordReference
    proposed_state: RecordReference
    path: RecordReference | None = None
    tools: tuple[RecordReference, ...] = ()
    environment: tuple[RecordReference, ...] = ()
    checks: Annotated[tuple[RequiredCheck, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def request_checks(self) -> Self:
        unique((c.check_id for c in self.checks), "required checks")
        _distinct_refs(self.tools, "validation tools")
        _distinct_refs(self.environment, "validation environment records")
        return self


class ValidationReceipt(BoundRecord):
    validation_request: RecordReference
    check_id: Identifier
    owner_id: Identifier
    basis: Literal["native_check", "declaration_review", "proposal"]
    outcome: Literal["passed", "failed", "unresolved", "unsupported", "not_applicable"]
    coverage: Literal["full_requested_scope", "partial"]
    scope: AssessmentScope
    original_artifacts: tuple[ArtifactReference, ...]
    evidence: tuple[RecordReference, ...]
    explanation: Text

    @model_validator(mode="after")
    def receipt_claims(self) -> Self:
        unique((a.artifact_id for a in self.original_artifacts), "native artifact IDs")
        if self.outcome in {"passed", "not_applicable"}:
            if self.basis == "proposal" or not (self.original_artifacts or self.evidence):
                raise ValueError("A proposed/unsupported assertion cannot establish a passed or not-applicable check")
            if self.scope.geometry_basis == "unresolved":
                raise ValueError("Unresolved assessment scope cannot establish a passed check")
        return self


class ValidationBundle(BoundRecord):
    request: ValidationRequest
    receipts: tuple[ValidationReceipt, ...]
    status: Literal["complete", "partial", "blocked"]
    findings: tuple[ContractFinding, ...] = ()
    validation_scope: Literal["owner_reports_structurally_checked"] = "owner_reports_structurally_checked"

    @model_validator(mode="after")
    def receipt_bindings(self) -> Self:
        self.request.context.assert_current(self.context)
        unique((r.check_id for r in self.receipts), "validation receipt check IDs")
        unique((r.record_id for r in self.receipts), "validation receipt IDs")
        checks = {c.check_id: c for c in self.request.checks}
        for receipt in self.receipts:
            receipt.context.assert_current(self.context)
            check = checks.get(receipt.check_id)
            if receipt.validation_request != self.request.as_reference() or check is None or receipt.owner_id != check.owner_id:
                raise ValueError("Receipt belongs to a stale/different request, check or owner")
            if receipt.basis != check.required_basis and receipt.outcome in {"passed", "not_applicable"}:
                raise ValueError("Receipt does not establish the required kind of assessment")
            if receipt.coverage == "full_requested_scope":
                if not _same(receipt.scope, check.scope):
                    raise ValueError("Full receipt scope does not match requested targets/path/phases/geometry")
            elif (not set(receipt.scope.targets) <= set(check.scope.targets)
                    or not set(receipt.scope.path_segments) <= set(check.scope.path_segments)
                    or not set(receipt.scope.phases) <= set(check.scope.phases)):
                raise ValueError("Partial receipt lies outside its requested scope")
        if self.status == "complete" and (
            {r.check_id for r in self.receipts} != checks.keys()
            or any(r.outcome not in {"passed", "not_applicable"} or r.coverage != "full_requested_scope" for r in self.receipts)
            or any(f.severity == "blocker" for f in self.findings)
        ):
            raise ValueError("Complete validation requires every check and full requested coverage without blockers")
        return self


class CandidateStep(ContractModel):
    action: RecordReference
    before_state: RecordReference
    after_state: RecordReference
    transition: RecordReference
    validation: RecordReference


class CandidatePlan(BoundRecord):
    catalogue: RecordReference
    initial_state: RecordReference
    final_state: RecordReference
    initially_completed_actions: tuple[Identifier, ...]
    steps: tuple[CandidateStep, ...]
    required_goals: Annotated[tuple[ScopeTarget, ...], Field(min_length=1)]
    achieved_goals: tuple[ScopeTarget, ...]
    completion: Literal["complete_candidate", "partial", "blocked"]
    execution_scope: Literal["planning_simulation"] = "planning_simulation"
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def candidate_history(self) -> Self:
        unique(self.initially_completed_actions, "initially completed action IDs")
        unique((s.action.record_id for s in self.steps), "candidate action IDs")
        unique((s.transition.record_id for s in self.steps), "candidate transition IDs")
        if set(self.initially_completed_actions) & {s.action.record_id for s in self.steps}:
            raise ValueError("An already completed action cannot be completed twice")
        current = self.initial_state
        for step in self.steps:
            if step.before_state != current or step.after_state == current:
                raise ValueError("Candidate state history is discontinuous or unchanged")
            current = step.after_state
        if current != self.final_state:
            raise ValueError("Candidate final state differs from the action history")
        if len(set(self.required_goals)) != len(self.required_goals) or len(set(self.achieved_goals)) != len(self.achieved_goals):
            raise ValueError("Duplicate candidate goal")
        if not set(self.achieved_goals) <= set(self.required_goals):
            raise ValueError("Candidate contains an undeclared goal")
        if self.completion == "complete_candidate" and set(self.achieved_goals) != set(self.required_goals):
            raise ValueError("A complete candidate must report every declared goal achieved")
        return self

    def assert_catalogue(self, catalogue: ActionCatalogue) -> None:
        self.context.assert_current(catalogue.context)
        if self.catalogue != catalogue.as_reference():
            raise ValueError("Candidate belongs to a stale catalogue")
        actions = {a.record_id: a for a in catalogue.actions}
        known_goals = {
            "action": actions.keys(),
            "occurrence": catalogue.model.occurrence_ids(),
            "joint": {j.joint_id for j in catalogue.model.joints},
            "group": {g.group_id for g in catalogue.model.groups},
        }
        for goal in self.required_goals:
            if goal.kind in known_goals and goal.target_id not in known_goals[goal.kind]:
                raise ValueError(f"Candidate goal references an unknown {goal.kind}: {goal.target_id}")
        completed = set(self.initially_completed_actions)
        if not completed <= actions.keys():
            raise ValueError("Unknown initially completed action")
        for step in self.steps:
            action = actions.get(step.action.record_id)
            if action is None or step.action != action.as_reference():
                raise ValueError("Candidate action identity/content differs from the catalogue")
            if not set(action.depends_on) <= completed:
                raise ValueError("Candidate action precedes an unmet declared dependency")
            if action.kind == "unsupported" and self.completion == "complete_candidate":
                raise ValueError("Unsupported actions cannot silently complete a candidate")
            completed.add(action.record_id)


class SearchBranch(ContractModel):
    branch_id: Identifier
    state: RecordReference
    action_history: tuple[RecordReference, ...]
    accumulated_cost: Annotated[FiniteNumber, Field(ge=0)]
    evidence: tuple[RecordReference, ...]


class SearchCheckpoint(BoundRecord):
    catalogue: RecordReference
    initial_state: RecordReference
    objective_policy: RecordReference
    engine_revision: Text
    frontier: tuple[SearchBranch, ...]
    incumbent: CandidatePlan | None
    explored: NonnegativeInteger
    unresolved_branch_ids: tuple[Identifier, ...]
    unassessed_branch_count: NonnegativeInteger

    @model_validator(mode="after")
    def search_checkpoint_shape(self) -> Self:
        unique((b.branch_id for b in self.frontier), "frontier branch IDs")
        unique(self.unresolved_branch_ids, "unresolved branch IDs")
        for branch in self.frontier:
            _distinct_refs(branch.action_history, "branch action IDs")
        if self.incumbent:
            self.incumbent.context.assert_current(self.context)
            if (self.incumbent.catalogue != self.catalogue or self.incumbent.initial_state != self.initial_state
                    or self.incumbent.completion != "complete_candidate"):
                raise ValueError("Search incumbent must be a complete candidate for this catalogue/initial state")
        return self

    def assert_current(self, context: ContractContext, catalogue: RecordReference,
                       initial_state: RecordReference, objective_policy: RecordReference, engine_revision: str) -> None:
        self.context.assert_current(context)
        if (self.catalogue, self.initial_state, self.objective_policy, self.engine_revision) != (
                catalogue, initial_state, objective_policy, engine_revision):
            raise ValueError("Search checkpoint has stale catalogue/state/scoring/engine dependencies")


class SearchResult(BoundRecord):
    checkpoint: SearchCheckpoint
    termination: Literal["exhausted", "budget_limited", "cancelled", "found_candidate"]
    quality: Literal["optimal_declared_model", "best_complete_unproven", "no_complete_candidate"]
    optimality_evidence: RecordReference | None = None
    findings: tuple[ContractFinding, ...] = ()

    @model_validator(mode="after")
    def search_claims(self) -> Self:
        self.checkpoint.context.assert_current(self.context)
        if (self.quality == "no_complete_candidate") != (self.checkpoint.incumbent is None):
            raise ValueError("Search quality must retain and identify its best complete candidate")
        if self.quality == "optimal_declared_model" and (
            self.optimality_evidence is None or self.checkpoint.unresolved_branch_ids
            or self.checkpoint.unassessed_branch_count or self.checkpoint.frontier or self.termination != "exhausted"
        ):
            raise ValueError("Optimality requires an owner proof and exhausted, fully assessed declared search")
        return self


class CoverageRequest(BoundRecord):
    candidate: RecordReference
    catalogue: RecordReference
    requirements: tuple[RecordReference, ...]
    validation_bundles: tuple[RecordReference, ...]
    expected: Annotated[tuple[ScopeTarget, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def coverage_scope(self) -> Self:
        if len(set(self.expected)) != len(self.expected):
            raise ValueError("Duplicate coverage targets")
        _distinct_refs(self.requirements, "coverage requirements")
        _distinct_refs(self.validation_bundles, "coverage validation bundles")
        return self


class CoverageItem(ContractModel):
    target: ScopeTarget
    outcome: Literal["covered", "missing", "unresolved", "not_applicable"]
    evidence: tuple[RecordReference, ...]
    explanation: Text

    @model_validator(mode="after")
    def coverage_evidence(self) -> Self:
        if self.outcome in {"covered", "not_applicable"} and not self.evidence:
            raise ValueError("Covered/not-applicable labels require supplied owner evidence")
        return self


class CoverageResult(BoundRecord):
    coverage_request: RecordReference
    outcome: Literal["complete_draft", "incomplete", "blocked"]
    items: tuple[CoverageItem, ...]
    findings: tuple[ContractFinding, ...]
    release_authorized: Literal[False] = False


class CoverageAssessment(ContractModel):
    schema_version: Version = "work-instruction-contracts/1"
    request: CoverageRequest
    result: CoverageResult

    @model_validator(mode="after")
    def coverage_binding(self) -> Self:
        self.result.context.assert_current(self.request.context)
        if self.result.coverage_request != self.request.as_reference():
            raise ValueError("Coverage result belongs to a stale or different request")
        targets = [i.target for i in self.result.items]
        if len(set(targets)) != len(targets) or not set(targets) <= set(self.request.expected):
            raise ValueError("Coverage items duplicate targets or exceed the assessed scope")
        if self.result.outcome == "complete_draft" and (
            set(targets) != set(self.request.expected)
            or any(i.outcome not in {"covered", "not_applicable"} for i in self.result.items)
            or any(f.severity == "blocker" for f in self.result.findings)
        ):
            raise ValueError("Complete draft coverage requires every expected target without blockers")
        return self

    def assert_current(self, request: CoverageRequest) -> None:
        if not _same(self.request, request):
            raise ValueError("Coverage cannot be reused for changed candidate/requirements/settings/evidence")


# Recipe structure stores engineering meaning once, in immutable canonical actions.
# Steps reference ordered action segments rather than copying editable quantities.
class StepActionUse(ContractModel):
    action_id: Identifier
    segment: PositiveInteger


class InstructionStep(ContractModel):
    step_id: Identifier
    title: Text
    text: Text
    wording_provenance: Literal["authored", "template", "model_assisted"]
    actions: Annotated[tuple[StepActionUse, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def step_actions(self) -> Self:
        unique((a.action_id for a in self.actions), "step action IDs")
        return self


class ActionStepMapping(ContractModel):
    action: RecordReference
    step_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def mapped_steps(self) -> Self:
        unique(self.step_ids, "mapped step IDs")
        return self


class CanonicalRecipe(BoundRecord):
    catalogue: RecordReference
    origin: Literal["validated_plan", "manual_recipe", "manual_worksheet"]
    origin_record: RecordReference
    physical_scope: Literal["unassessed", "partial", "declared_model"]
    actions: Annotated[tuple[AssemblyAction, ...], Field(min_length=1)]
    steps: Annotated[tuple[InstructionStep, ...], Field(min_length=1)]
    action_to_steps: tuple[ActionStepMapping, ...]
    status: Literal["ready_for_rendering", "blocked"]
    findings: tuple[ContractFinding, ...] = ()
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def recipe_consistency(self) -> Self:
        action_ids = unique((a.record_id for a in self.actions), "recipe action IDs")
        unique((s.step_id for s in self.steps), "instruction step IDs")
        map_ids = unique((m.action.record_id for m in self.action_to_steps), "action-to-step mappings")
        if action_ids != map_ids:
            raise ValueError("Every recipe action needs exactly one bidirectional step mapping")
        actions = {a.record_id: a for a in self.actions}
        positions: dict[str, list[tuple[int, int]]] = {key: [] for key in action_ids}
        appearances: dict[str, list[str]] = {key: [] for key in action_ids}
        for index, step in enumerate(self.steps):
            for order, use in enumerate(step.actions):
                if use.action_id not in actions:
                    raise ValueError("Instruction step refers to an unknown action")
                appearances[use.action_id].append(step.step_id)
                positions[use.action_id].append((index, order))
                if use.segment != len(appearances[use.action_id]):
                    raise ValueError("Split action segments must be consecutive and ordered without duplication")
        for mapping in self.action_to_steps:
            key = mapping.action.record_id
            if mapping.action != actions[key].as_reference() or tuple(appearances[key]) != mapping.step_ids:
                raise ValueError("Action identity/engineering content and bidirectional step mapping disagree")
        for action in self.actions:
            for dependency in action.depends_on:
                if dependency in actions and positions[dependency][-1] >= positions[action.record_id][0]:
                    raise ValueError("Grouping/splitting steps cannot move an action before completion of its prerequisite")
        if self.origin != "validated_plan" and self.physical_scope == "declared_model":
            raise ValueError("Manual authorship alone cannot establish validated planning")
        if self.status == "ready_for_rendering" and (
            any(a.kind == "unsupported" or any(isinstance(p.value, UnresolvedQuantity) for p in a.parameters) for a in self.actions)
            or any(f.severity == "blocker" for f in self.findings)
        ):
            raise ValueError("Unsupported actions/unresolved engineering values/blockers cannot be omitted from ready output")
        return self


class RecipeConditionEvidence(ContractModel):
    """Exact state-owner planning receipt; canonical criteria stay immutable."""
    action: RecordReference
    condition_id: Identifier
    before_state: RecordReference
    after_state: RecordReference
    requirements: tuple[RecordReference, ...]
    receipt: RecordReference
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    outcome: Literal['passed'] = 'passed'


class RecipeHandoff(ContractModel):
    schema_version: Version = "work-instruction-contracts/1"
    catalogue: ActionCatalogue
    recipe: CanonicalRecipe
    candidate: CandidatePlan | None = None
    coverage: CoverageAssessment | None = None
    planning_condition_evidence: tuple[RecipeConditionEvidence, ...] = ()

    @model_validator(mode="after")
    def engineering_preserved(self) -> Self:
        unique(((e.action,e.condition_id) for e in self.planning_condition_evidence), 'recipe planning condition receipts')
        self.recipe.context.assert_current(self.catalogue.context)
        if self.recipe.catalogue != self.catalogue.as_reference():
            raise ValueError("Recipe catalogue reference is stale")
        canonical = {a.record_id: a for a in self.catalogue.actions}
        for action in self.recipe.actions:
            if action.record_id not in canonical or not _same(action, canonical[action.record_id]):
                raise ValueError("Recipe changed or invented canonical action quantities/settings/units/dependencies/evidence")
        if self.recipe.origin == "validated_plan":
            if self.candidate is None or self.coverage is None:
                raise ValueError("Validated-plan recipes require candidate and coverage records")
            self.candidate.assert_catalogue(self.catalogue)
            if (self.recipe.origin_record != self.candidate.as_reference()
                    or self.candidate.completion != "complete_candidate"
                    or self.coverage.result.outcome != "complete_draft"
                    or self.coverage.request.candidate != self.candidate.as_reference()
                    or self.coverage.request.catalogue != self.catalogue.as_reference()):
                raise ValueError("Recipe needs current complete candidate/coverage bindings")
            self.coverage.request.context.assert_current(self.recipe.context)
            if {a.record_id for a in self.recipe.actions} != {s.action.record_id for s in self.candidate.steps}:
                raise ValueError("Recipe cannot omit or add planned actions")
            # Preserve the actual planned order even when a dependency graph allows alternatives.
            ordered = [use.action_id for step in self.recipe.steps for use in step.actions if use.segment == 1]
            if ordered != [s.action.record_id for s in self.candidate.steps]:
                raise ValueError("Recipe changes the selected candidate sequence")
            if self.recipe.status == "ready_for_rendering":
                if self.recipe.physical_scope != "declared_model":
                    raise ValueError("Ready validated-plan recipes need explicit declared-model scope")
                for action in self.recipe.actions:
                    for condition in (*action.preconditions, *action.completion_conditions):
                        step = next(s for s in self.candidate.steps if s.action == action.as_reference())
                        receipt = next((e for e in self.planning_condition_evidence if e.action == action.as_reference() and e.condition_id == condition.condition_id), None)
                        verified = condition.status == 'verified' or (
                            receipt is not None and condition.status not in {'failed','unresolved'}
                            and receipt.before_state == step.before_state and receipt.after_state == step.after_state
                            and set(receipt.requirements) == set(condition.evidence))
                        if condition.required_for == "unresolved" or (
                            condition.required_for in {"planning", "both"} and not verified
                        ):
                            raise ValueError("Missing/failed planning requirements cannot be treated as future execution obligations")
        elif self.candidate is not None or self.coverage is not None or self.planning_condition_evidence:
            raise ValueError("Manual recipes require the explicit validated-plan pathway to claim candidate coverage")
        return self


class IllustrationRequest(BoundRecord):
    recipe: RecordReference
    step_id: Identifier
    actions: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    occurrence_ids: tuple[Identifier, ...]
    state: RecordReference
    geometry: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    frame_id: Identifier
    depiction: Literal["static", "schematic_motion", "validated_motion"]
    motion_evidence: RecordReference | None = None

    @model_validator(mode="after")
    def image_scope(self) -> Self:
        _distinct_refs(self.actions, "illustration action IDs")
        _distinct_refs(self.geometry, "illustration geometry IDs")
        unique(self.occurrence_ids, "illustration occurrence IDs")
        if self.depiction == "validated_motion" and self.motion_evidence is None:
            raise ValueError("Validated motion depiction requires its original motion evidence")
        return self


class IllustrationAsset(BoundRecord):
    illustration_request: RecordReference
    step_id: Identifier
    depiction: Literal["static", "schematic_motion", "validated_motion"]
    artifact: ArtifactReference


class IllustrationManifest(BoundRecord):
    recipe: RecordReference
    requests: tuple[IllustrationRequest, ...]
    assets: tuple[IllustrationAsset, ...]
    required_request_ids: tuple[Identifier, ...]
    status: Literal["ready", "incomplete"]

    @model_validator(mode="after")
    def manifest_binding(self) -> Self:
        unique((r.record_id for r in self.requests), "illustration request IDs")
        unique((a.record_id for a in self.assets), "illustration asset record IDs")
        unique((a.artifact.artifact_id for a in self.assets), "illustration artifact IDs")
        unique((a.illustration_request.record_id for a in self.assets), "illustration request responses")
        unique(self.required_request_ids, "required illustration request IDs")
        requests = {r.record_id: r for r in self.requests}
        if not set(self.required_request_ids) <= requests.keys():
            raise ValueError("Required illustration request is undeclared")
        for req in self.requests:
            req.context.assert_current(self.context)
            if req.recipe != self.recipe:
                raise ValueError("Illustration request belongs to a different recipe revision")
        for asset in self.assets:
            asset.context.assert_current(self.context)
            req = requests.get(asset.illustration_request.record_id)
            if (req is None or asset.illustration_request != req.as_reference()
                    or asset.step_id != req.step_id or asset.depiction != req.depiction):
                raise ValueError("Illustration asset has stale geometry/state/step bindings or changes depiction claims")
        if self.status == "ready" and not set(self.required_request_ids) <= {a.illustration_request.record_id for a in self.assets}:
            raise ValueError("Ready illustration manifest is missing required assets")
        return self

    def assert_recipe(self, recipe: CanonicalRecipe) -> None:
        self.context.assert_current(recipe.context)
        if self.recipe != recipe.as_reference():
            raise ValueError("Illustration manifest belongs to a stale recipe")
        steps = {s.step_id: s for s in recipe.steps}
        actions = {a.record_id: a for a in recipe.actions}
        for req in self.requests:
            step = steps.get(req.step_id)
            if step is None or {a.record_id for a in req.actions} != {u.action_id for u in step.actions}:
                raise ValueError("Illustration does not identify its exact step actions")
            if any(a != actions[a.record_id].as_reference() for a in req.actions):
                raise ValueError("Illustration references changed action content")
            occurrences = {o.occurrence_id for a in req.actions for o in actions[a.record_id].occurrences}
            if not set(req.occurrence_ids) <= occurrences:
                raise ValueError("Illustration identifies occurrences outside its step")


class InstructionPage(VersionedRecord):
    recipe: RecordReference
    step_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    assets: tuple[RecordReference, ...]
    artifact: ArtifactReference

    @model_validator(mode="after")
    def page_ids(self) -> Self:
        unique(self.step_ids, "page step IDs")
        _distinct_refs(self.assets, "page asset IDs")
        return self


class DocumentIntegrityCheck(ContractModel):
    check: Literal["identity", "units_and_content", "asset_links", "screen_layout", "print_layout", "callout_legibility"]
    outcome: Literal["passed", "failed", "unassessed", "not_applicable"]
    owner_report: RecordReference | None = None
    explanation: Text

    @model_validator(mode="after")
    def integrity_evidence(self) -> Self:
        if self.outcome in {"passed", "not_applicable"} and self.owner_report is None:
            raise ValueError("Document integrity claims need the responsible owner's report")
        return self


class DocumentIntegrityReport(BoundRecord):
    recipe: RecordReference
    illustration_manifest: RecordReference
    pages: tuple[RecordReference, ...]
    checks: tuple[DocumentIntegrityCheck, ...]

    @model_validator(mode="after")
    def integrity_checks(self) -> Self:
        _distinct_refs(self.pages, "integrity page references")
        unique((c.check for c in self.checks), "document integrity checks")
        return self


class InstructionPackage(BoundRecord):
    recipe: RecipeHandoff
    illustrations: IllustrationManifest
    pages: tuple[InstructionPage, ...]
    integrity: DocumentIntegrityReport | None
    status: Literal["draft", "delivery_ready_draft", "blocked"]
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def package_consistency(self) -> Self:
        recipe = self.recipe.recipe
        recipe.context.assert_current(self.context)
        self.illustrations.assert_recipe(recipe)
        unique((p.record_id for p in self.pages), "page IDs")
        unique((p.artifact.artifact_id for p in self.pages), "page artifact IDs")
        steps = {s.step_id for s in recipe.steps}
        assets = {a.record_id: a for a in self.illustrations.assets}
        for page in self.pages:
            if page.recipe != recipe.as_reference() or not set(page.step_ids) <= steps:
                raise ValueError("Page belongs to a stale recipe or unknown step")
            for ref in page.assets:
                asset = assets.get(ref.record_id)
                if asset is None or ref != asset.as_reference() or asset.step_id not in page.step_ids:
                    raise ValueError("Page references an incorrect/missing asset or its wrong step")
        if self.integrity:
            self.integrity.context.assert_current(self.context)
            if (self.integrity.recipe != recipe.as_reference()
                    or self.integrity.illustration_manifest != self.illustrations.as_reference()
                    or set(self.integrity.pages) != {p.as_reference() for p in self.pages}):
                raise ValueError("Document integrity report is stale for this recipe/assets/pages")
        if self.status == "delivery_ready_draft":
            checks = self.integrity.checks if self.integrity else ()
            required = {"identity", "units_and_content", "asset_links", "screen_layout", "print_layout", "callout_legibility"}
            referenced_assets = {r.record_id for p in self.pages for r in p.assets}
            required_assets = {a.record_id for a in self.illustrations.assets if a.illustration_request.record_id in self.illustrations.required_request_ids}
            if (recipe.status != "ready_for_rendering" or self.illustrations.status != "ready"
                    or {s for p in self.pages for s in p.step_ids} != steps
                    or not required_assets <= referenced_assets
                    or {c.check for c in checks} != required
                    or any(c.outcome not in {"passed", "not_applicable"} for c in checks)):
                raise ValueError("Delivery-ready draft requires complete pages/assets and current content/visual integrity reports")
        return self


ReviewScope = Literal["engineering", "content", "visual"]


class ReviewDecision(BoundRecord):
    reviewer_id: Identifier
    scope: ReviewScope
    outcome: Literal["accepted", "changes_requested", "rejected"]
    targets: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    explanation: Text
    authority: Literal["recorded_decision_only"] = "recorded_decision_only"
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def review_targets(self) -> Self:
        _distinct_refs(self.targets, "review targets")
        return self

    def assert_current(self, context: ContractContext, targets: tuple[RecordReference, ...], scope: ReviewScope) -> None:
        self.context.assert_current(context)
        _distinct_refs(targets, "current review targets")
        if self.scope != scope or set(self.targets) != set(targets):
            raise ValueError("Review is stale or does not cover the requested scope/revisions")


class ChangedRecord(ContractModel):
    before: RecordReference
    after: RecordReference

    @model_validator(mode="after")
    def revision_changed(self) -> Self:
        if (self.before.record_id != self.after.record_id or self.before.revision == self.after.revision
                or self.before.record_sha256 == self.after.record_sha256):
            raise ValueError("A change needs old/new revisions and content hashes of the same logical record")
        return self


class InvalidationRequest(ContractModel):
    owner_id: Identifier
    targets: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    reason: Text


class RevisionChange(BoundRecord):
    classification: Literal["editorial", "engineering", "ambiguous"]
    changed_fields: Annotated[tuple[Literal["wording", "layout", "sequence", "method", "tool", "setting",
                                                  "acceptance", "geometry", "quantity", "dependency", "evidence"], ...], Field(min_length=1)]
    records: Annotated[tuple[ChangedRecord, ...], Field(min_length=1)]
    required_reviews: tuple[ReviewScope, ...]
    invalidations: tuple[InvalidationRequest, ...]
    resolution: Literal["pending", "reviewed"]
    decisions: tuple[ReviewDecision, ...] = ()

    @model_validator(mode="after")
    def scoped_revision(self) -> Self:
        unique(self.changed_fields, "changed fields")
        unique((r.before.record_id for r in self.records), "changed record IDs")
        unique(self.required_reviews, "required review scopes")
        unique((d.scope for d in self.decisions), "change review scopes")
        fields = set(self.changed_fields)
        required = {"content", "visual"} if self.classification == "editorial" else {"engineering", "content", "visual"}
        if self.classification == "editorial" and not fields <= {"wording", "layout"}:
            raise ValueError("Editorial classification cannot hide engineering changes")
        if not required <= set(self.required_reviews):
            raise ValueError("Change classification must request all affected review scopes")
        if self.classification != "editorial" and not self.invalidations:
            raise ValueError("Engineering/ambiguous changes need explicit owner revalidation requests")
        if self.classification == "ambiguous" and self.resolution != "pending":
            raise ValueError("Ambiguous changes remain pending until classified by the owner")
        targets = tuple(r.after for r in self.records)
        for decision in self.decisions:
            decision.assert_current(self.context, targets, decision.scope)
            if decision.scope not in self.required_reviews:
                raise ValueError("Decision scope is not requested by the change")
        if self.resolution == "reviewed" and (
            {d.scope for d in self.decisions if d.outcome == "accepted"} != set(self.required_reviews)
        ):
            raise ValueError("Editorial decisions cannot replace missing engineering/visual/content review")
        return self


class DiagnosticEnvelope(BoundRecord):
    owner_id: Identifier
    stage: Identifier
    outcome: Literal["succeeded", "invalid_input", "needs_information", "failed", "cancelled", "budget_limited"]
    findings: tuple[ContractFinding, ...]
    related_records: tuple[RecordReference, ...]
    artifacts: tuple[ArtifactReference, ...]
    release_authorized: Literal[False] = False
