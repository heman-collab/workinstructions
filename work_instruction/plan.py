"""Work-instruction workflow (wi_plan): the single instruction-run coordinator.

Domain algorithms are supplied by their named owners. An absent owner is an
explicit blocker. This module never invokes the main manufacturing workflow.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import MappingProxyType
from typing import Annotated, Callable, Literal, Mapping, Self, get_args
from uuid import uuid4

from pydantic import Field, StrictBool, TypeAdapter, model_validator

from run_records import (
    ArtifactCandidate, CheckpointReference, PublicationReceipt,
    PublicationRequest, RequestLineage, RunEvent, RunManifest,
    RunRecordError, RunStore, StorageID, VersionBinding,
)
from .assembly_contracts import (
    ActionCatalogue, ArtifactReference, BomQuantity, BomRow,
    CandidatePlan, ContractContext, CoverageAssessment,
    InformationAnswer, InformationExchange, InformationRequest, InstructionPackage,
    InstructionRequest, IllustrationManifest, OutputScope, OwnerVerdict,
    RecipeHandoff, RecordReference, RequirementRecord, ReviewDecision, ReviewScope,
    SearchResult, SettingsDependency, SourceBinding, SourceRecord, ValidationBundle,
    VersionedRecord, check_answer_binding,
)
from .assembly_requirements import RequirementsRequest, RequirementsResult, reconcile_requirements
from .contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique
from .planning_settings import ConsumerId, ConsumerRequirements, SettingsRequest, SettingsSnapshot, resolve_settings

VERSION = "work-instruction-workflow/1"
IMPLEMENTATION = "wi-plan-2"
StorageIDValidator = TypeAdapter(StorageID)
OWNER_NAMES = MappingProxyType({
    "wi_plan": "Work-instruction workflow", "parse": "bom_parser.py",
    "plan_contract": "Part requirements and evidence reconciliation", "plan_intent": "Engineering specifications and constraints",
    "wi_cad_entry": "Assembly planning coordinator", "ops_context": "Operation context normalizer",
    "workplace_context": "Workplace and exposure context", "handling_context": "Handling, tooling and fixture context",
    "safety_sources": "Safety sources and rule registry", "cad_osha": "Safety applicability and controls",
    "wi_search_bridge": "Search and validation adapter", "wi_sequence": "Assembly sequence search",
    "wi_execution": "Action validation coordinator", "wi_review": "Whole-plan coverage validation",
    "wi_output": "CAD instruction content and evidence", "wi_adapter": "Validated plan to instruction recipe",
    "wi_manual_graph": "Manual assembly graph validator", "wi_manual_adapter": "Manual worksheet to recipe",
    "wi_illustrations": "CAD instruction illustrations", "wi_generate": "Instruction page renderer",
    "wi_decisions": "Review decisions and revisions", "wi_run_records": "Run records and diagnostic reporting",
    "wi_settings": "Planning settings resolver",
})
CONTEXT_OWNERS = ("ops_context", "workplace_context", "handling_context", "safety_sources", "cad_osha")


def record_reference(record: ContractModel, identity: str, revision: str = "1") -> RecordReference:
    return RecordReference(record_id=identity, revision=revision, record_sha256=record.fingerprint())


def instruction_reference(request: InstructionRequest) -> RecordReference:
    return record_reference(request, request.request_id, request.revision)


class WorkflowRecord(VersionedRecord):
    schema_version: Literal["work-instruction-workflow/1"] = VERSION


class WorkflowIssue(ContractModel):
    code: Identifier
    owner_id: Identifier
    stage: Identifier
    message: Text
    blocking: StrictBool = True


class QuantityBasis(ContractModel):
    source_row_id: Text
    basis: Literal["per_parent", "per_assembly", "run_total", "unresolved"]
    evidence: RecordReference
    explanation: Text


class BomPreparation(ContractModel):
    schema_version: Literal["work-instruction-bom-handoff/1"] = "work-instruction-bom-handoff/1"
    source: SourceBinding
    rows: tuple[BomRow, ...]
    bases: tuple[QuantityBasis, ...]
    original_json: Text
    issues: tuple[WorkflowIssue, ...]


def adapt_prepared_bom(parsed: dict, source: SourceRecord, bases: tuple[QuantityBasis, ...] = ()) -> BomPreparation:
    """Explicit bom-parser rows mapping, retaining quantities without expansion.

    This accepts the parser's source_sha256/rows/measurements shape, including
    that shape retained by prepared inputs. Unknown legacy shapes fail; no
    manufacturing route, machine or cost data is required or manufactured.
    """
    source = SourceRecord.model_validate(source)
    if source.kind != "bom" or source.content_sha256 is None or parsed.get("source_sha256") != source.content_sha256:
        raise ValueError("Prepared BOM must bind the selected BOM source hash")
    if not isinstance(parsed.get("rows"), list):
        raise ValueError("Supported prepared BOM mapping requires parser rows; unmapped legacy shapes are unsupported")
    bases = tuple(QuantityBasis.model_validate(b) for b in bases)
    unique((b.source_row_id for b in bases), "quantity basis source rows")
    declared = {b.source_row_id: b for b in bases}
    rows, issues = [], []
    prefix = f"sha256:{source.content_sha256}:"
    for row in parsed["rows"]:
        if not isinstance(row, dict) or not isinstance(row.get("evidence_reference"), str) or not row["evidence_reference"].startswith(prefix):
            raise ValueError("Every prepared row needs its original source-bound row locator")
        locator = row["evidence_reference"][len(prefix):]
        part = row.get("component_id")
        if not isinstance(part, str) or not part.strip():
            raise ValueError("Prepared row is missing its source-owned part identity")
        fields = row.get("fields", {})
        quantity = row.get("measurements", {}).get("normalized", {}).get("quantity")
        value = quantity.get("value") if isinstance(quantity, dict) else None
        unit = quantity.get("unit") if isinstance(quantity, dict) else None
        header_basis = row.get("quantity_basis", {})
        if header_basis.get("basis") in {"per_assembly", "per_parent"}:
            if locator in declared and declared[locator].basis != header_basis["basis"]:
                raise ValueError("Quantity basis declaration conflicts with the source column at " + locator)
            if locator not in declared:
                evidence_data = {"source": source.content_sha256, "locator": locator, "declaration": header_basis,
                                 "raw_fields": row.get("raw_fields", {})}
                declared[locator] = QuantityBasis(source_row_id=locator, basis=header_basis["basis"],
                    evidence=RecordReference(record_id="bom-quantity-basis:"+source.source_id+":"+locator,
                        revision=source.revision, record_sha256=hashlib.sha256(canonical_json_bytes(evidence_data)).hexdigest()),
                    explanation="Quantity basis explicitly declared by source column(s): " + ", ".join(header_basis["columns"]))
        basis = declared[locator].basis if locator in declared else "unresolved"
        issue = None
        if value is None or unit is None or basis == "unresolved":
            issue = "Supply the quantity, explicit unit and source-backed quantity basis; none is inferred"
            issues.append(WorkflowIssue(code="missing_quantity_basis_or_value", owner_id="parse", stage="bom_preparation", message=f"{locator}: {issue}"))
        parent = row.get("parent_id") or None
        if basis == "per_parent" and parent is None:
            issue = "Per-parent quantity has no supplied parent identity"
            issues.append(WorkflowIssue(code="missing_parent", owner_id="parse", stage="bom_preparation", message=f"{locator}: {issue}"))
            basis = "unresolved"
        rows.append(BomRow(row_id=f"{source.source_id}:{locator}", source_id=source.source_id, source_row_id=locator,
            part_id=part, parent_part_id=parent, description=str(fields["description"]) if fields.get("description") else None,
            quantity=BomQuantity(value=value, unit=unit, basis=basis, issue=issue)))
    unique((r.row_id for r in rows), "prepared source rows")
    if set(declared) - {r.source_row_id for r in rows}:
        raise ValueError("Quantity basis declaration references an unknown source row")
    return BomPreparation(source=SourceBinding(source_id=source.source_id, revision=source.revision, content_sha256=source.content_sha256),
        rows=tuple(rows), bases=tuple(declared.values()), original_json=canonical_json_bytes(parsed).decode("utf-8"), issues=tuple(issues))


class WorkflowRequest(WorkflowRecord):
    instruction: InstructionRequest
    settings: SettingsRequest = Field(default_factory=lambda: SettingsRequest(consumers=[
        ConsumerRequirements(consumer_id="wi_plan"), ConsumerRequirements(consumer_id="wi_run_records")]))
    evidence: tuple[RecordReference, ...] = ()
    requirements: tuple[RequirementRecord, ...] = ()
    declarations: tuple[InformationExchange, ...] = ()
    quantity_bases: tuple[QuantityBasis, ...] = ()
    required_reviews: tuple[ReviewScope, ...] = ()
    max_dispatches: PositiveInteger = 64
    max_context_rounds: NonnegativeInteger = 4
    max_revisions: NonnegativeInteger = 4
    publish: StrictBool = True

    @model_validator(mode="after")
    def envelope(self) -> Self:
        if not Path(self.instruction.output.destination).is_absolute():
            raise ValueError("Output destination must be an absolute directory")
        StorageIDValidator.validate_python(self.instruction.run_id)
        if self.instruction.output.profile == "authored_manual_draft" and not self.instruction.mode_inputs.mode.startswith("manual_"):
            raise ValueError("Authored manual output requires an explicit manual input mode")
        unique((e.record_id for e in self.evidence), "workflow evidence IDs")
        unique((r.requirement_id for r in self.requirements), "workflow requirements")
        unique(self.required_reviews, "required review scopes")
        if not {"wi_plan", "wi_run_records"} <= {c.consumer_id for c in self.settings.consumers}:
            raise ValueError("Declare Planning settings resolver consumers wi_plan and wi_run_records")
        expected = record_reference(self.settings, "planning-settings-input", self.settings.schema_version)
        if self.instruction.settings_input is not None and self.instruction.settings_input != expected:
            raise ValueError("Instruction settings reference differs from its supplied settings document")
        return self


class ContextNeed(ContractModel):
    owner_id: Literal["ops_context", "workplace_context", "handling_context", "safety_sources", "cad_osha"]
    reason: Text
    dependencies: tuple[RecordReference, ...]


class RequirementAssessment(ContractModel):
    requirement: RecordReference
    owner_id: Identifier
    outcome: Literal["satisfied", "unsatisfied", "unresolved", "not_applicable"]
    report: RecordReference


class OwnerPayload(WorkflowRecord):
    """Lossless owner-schema data: context facts/content stay with that owner.

    The coordinator verifies canonical encoding and fingerprints; the named
    producer and consumer validate the specialist schema and engineering meaning.
    A JSON string avoids mutable dictionaries inside the frozen run snapshot.
    """
    owner_schema: Text
    data_json: Text
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def canonical_data(self) -> Self:
        parsed = json.loads(self.data_json)
        if not isinstance(parsed, dict) or canonical_json_bytes(parsed).decode("utf-8") != self.data_json:
            raise ValueError("Owner payload must be a canonically encoded JSON object")
        return self


class OwnerResult(WorkflowRecord):
    owner_id: Identifier
    operation: Identifier
    call: RecordReference
    context: ContractContext
    outcome: Literal["succeeded", "needs_information", "failed", "cancelled", "budget_limited", "not_checked"]
    findings: tuple[WorkflowIssue, ...] = ()
    questions: tuple[InformationRequest, ...] = ()
    requirements: tuple[RequirementRecord, ...] = ()
    context_needs: tuple[ContextNeed, ...] = ()
    checkpoint: CheckpointReference | None = None
    # Explicit execution acknowledgement; compatibility approval is insufficient.
    consumed_resume: CheckpointReference | None = None
    bom: BomPreparation | None = None
    reconciliation_requests: tuple[RequirementsRequest, ...] = ()
    reconciliations: tuple[RequirementsResult, ...] = ()
    catalogue: ActionCatalogue | None = None
    candidate: CandidatePlan | None = None
    search: SearchResult | None = None
    validation_bundles: tuple[ValidationBundle, ...] = ()
    coverage: CoverageAssessment | None = None
    recipe: RecipeHandoff | None = None
    illustrations: IllustrationManifest | None = None
    package: InstructionPackage | None = None
    reviews: tuple[ReviewDecision, ...] = ()
    artifacts: tuple[ArtifactReference, ...] = ()
    content_ready: StrictBool = False
    context_ready: StrictBool = False
    structure_ready: StrictBool = False
    requirements_complete: StrictBool = False
    requirement_assessments: tuple[RequirementAssessment, ...] = ()
    payloads: tuple[OwnerPayload, ...] = ()

    @model_validator(mode="after")
    def bindings(self) -> Self:
        if self.owner_id not in OWNER_NAMES:
            raise ValueError("Owner must identify a mindmap bubble")
        unique((q.question_id for q in self.questions), "owner question IDs")
        unique((a.artifact_id for a in self.artifacts), "owner artifacts")
        unique((p.record_id for p in self.payloads), "owner payloads")
        if (self.content_ready or self.context_ready) and not self.payloads:
            raise ValueError("Ready context/content requires its actual owner-schema payload and evidence")
        for record in (self.catalogue, self.candidate, self.search, self.package, self.illustrations, *self.validation_bundles, *self.reviews):
            if record is not None:
                record.context.assert_extension_of(self.context)
        if self.coverage is not None:
            self.coverage.request.context.assert_extension_of(self.context)
        if self.recipe is not None:
            self.recipe.recipe.context.assert_extension_of(self.context)
        for q in self.questions:
            if q.request != self.context.request or {s.source_id:s for s in q.source_bindings} != {s.source_id:s for s in self.context.sources}:
                raise ValueError("Questions must retain current request/source bindings")
            if self.owner_id != "wi_cad_entry" and q.requesting_owner != self.owner_id:
                raise ValueError("Question owner cannot be reassigned")
        if self.search and self.candidate and self.search.checkpoint.incumbent != self.candidate:
            raise ValueError("Search result and supplied best candidate disagree")
        if self.search and self.search.termination in {"budget_limited","cancelled"} and self.outcome != self.search.termination:
            raise ValueError("Owner outcome must preserve search cancellation/budget termination")
        if self.consumed_resume:
            self.consumed_resume.context.assert_current(self.context)
            if self.owner_id not in {self.consumed_resume.owner_id, "wi_cad_entry"}:
                raise ValueError("Only the checkpoint owner or its CAD delegate can confirm resume consumption")
        return self


class StageCall(WorkflowRecord):
    instruction: InstructionRequest
    context: ContractContext
    settings: SettingsSnapshot
    owner_id: Identifier
    operation: Identifier
    dependencies: tuple[OwnerResult, ...]
    requirements: tuple[RequirementRecord, ...]
    quantity_bases: tuple[QuantityBasis, ...] = ()
    accepted_declarations: tuple[InformationExchange, ...] = ()
    submitted_answers: tuple[InformationAnswer, ...] = ()
    resume: CheckpointReference | None = None


@dataclass(frozen=True)
class Invocation:
    call: StageCall
    source_bytes: Mapping[str, bytes]
    control: RunControl


@dataclass(frozen=True)
class OwnerResponse:
    result: OwnerResult
    artifact_bytes: Mapping[str, bytes] = field(default_factory=dict)


class AnswerDecision(ContractModel):
    owner_id: Identifier
    accepted: StrictBool
    reason: Text
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    affected_owners: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    requirements: tuple[RequirementRecord, ...] = ()

    @model_validator(mode="after")
    def owners(self) -> Self:
        unique(self.affected_owners, "affected owners")
        if set(self.affected_owners) - OWNER_NAMES.keys():
            raise ValueError("Answer invalidation must identify registered mindmap owners")
        if any(r.owner_id != self.owner_id for r in self.requirements):
            raise ValueError("An answer owner cannot rewrite another owner's requirements")
        return self


@dataclass(frozen=True)
class OwnerBinding:
    implementation_revision: str
    run: Callable[[Invocation], OwnerResponse]
    validate_answer: Callable[[InformationRequest, InformationAnswer, ContractContext], AnswerDecision] | None = None
    approve_reuse: Callable[[OwnerResult, StageCall], OwnerResponse | None] | None = None
    validate_resume: Callable[[CheckpointReference, StageCall], CheckpointReference | None] | None = None


@dataclass(frozen=True)
class WorkflowServices:
    owners: Mapping[str, OwnerBinding] = field(default_factory=dict)

    def __post_init__(self):
        if set(self.owners) - OWNER_NAMES.keys():
            raise ValueError("Register services using exact mindmap bubble IDs")
        if any(not b.implementation_revision.strip() for b in self.owners.values()):
            raise ValueError("Owner implementations need explicit revision identities")
        object.__setattr__(self, "owners", MappingProxyType(dict(self.owners)))


def bind_bom_parser(parser: Callable[[Path], dict], *, implementation_revision: str) -> OwnerBinding:
    """Adapt an explicitly configured existing BOM parser without changing it.

    The caller owns parser/model policy. No parser/model is silently selected.
    The source owner reads a temporary snapshot of the verified captured bytes;
    its fields are mapped through the same adapter as --processes input.
    """
    def run(invocation: Invocation) -> OwnerResponse:
        call = invocation.call
        mode = call.instruction.mode_inputs
        if mode.mode != "cad_bom": raise ValueError("Raw BOM parser requires cad_bom mode")
        source = next(s for s in call.instruction.inputs.sources if s.source_id == mode.bom_source_id)
        with TemporaryDirectory(prefix="wi-bom-") as folder:
            snapshot = Path(folder)/Path(source.location).name
            snapshot.write_bytes(invocation.source_bytes[source.source_id])
            parsed = parser(snapshot)
        adapted = adapt_prepared_bom(parsed, source, call.quantity_bases)
        return OwnerResponse(OwnerResult(record_id=f"parsed:{call.record_id}",revision="1",owner_id="parse",
            operation=call.operation,call=call.as_reference(),context=call.context,
            outcome="needs_information" if adapted.issues else "succeeded",bom=adapted,findings=adapted.issues))
    return OwnerBinding(implementation_revision,run)


@dataclass
class RunControl:
    cancelled: Callable[[], bool] = lambda: False
    clock: Callable[[], float] = monotonic
    deadline: float | None = None

    def stop_reason(self) -> str | None:
        if self.cancelled():
            return "cancelled"
        if self.deadline is not None and self.clock() >= self.deadline:
            return "budget_limited"
        return None


class StageOutcome(ContractModel):
    owner_id: Identifier
    bubble_name: Text
    operation: Identifier
    attempt_id: Identifier
    outcome: Literal["succeeded", "needs_information", "failed", "cancelled", "budget_limited", "not_checked", "skipped", "reused"]
    result: OwnerResult | None = None
    issues: tuple[WorkflowIssue, ...] = ()
    dependencies: tuple[RecordReference, ...] = ()

    @model_validator(mode="after")
    def exact_name(self) -> Self:
        if OWNER_NAMES.get(self.owner_id) != self.bubble_name:
            raise ValueError("Stage uses a renamed or unknown mindmap bubble")
        return self


class GateReport(WorkflowRecord):
    context: ContractContext
    requested_profile: Literal["diagnostic", "authored_manual_draft", "validated_planning_draft"]
    owner_results: tuple[RecordReference, ...]
    requirements: tuple[RecordReference, ...]
    physical_ready: StrictBool
    content_ready: StrictBool
    integrity_ready: StrictBool
    review_ready: StrictBool
    artifact_entry_ready: StrictBool
    instruction_profile_ready: StrictBool
    issues: tuple[WorkflowIssue, ...]


class WorkflowResult(WorkflowRecord):
    request: WorkflowRequest
    settings: SettingsSnapshot
    context: ContractContext
    stages: tuple[StageOutcome, ...]
    issues: tuple[WorkflowIssue, ...]
    information: tuple[InformationExchange, ...]
    output_scope: OutputScope
    termination: Literal["completed", "needs_information", "failed", "cancelled", "budget_limited", "publication_failed"]
    best_candidate: CandidatePlan | None
    package: InstructionPackage | None
    publication: PublicationReceipt | None
    invalidated_owners: tuple[Identifier, ...] = ()
    previous_result: RecordReference | None = None
    revision_count: NonnegativeInteger = 0
    evaluation: NonnegativeInteger = 0
    invocation_sha256: Sha256
    submitted_answers: tuple[InformationAnswer, ...] = ()
    gate_report: GateReport
    revision_record: RevisionRecord | None = None

    @model_validator(mode="after")
    def result_binding(self) -> Self:
        if self.context.request != instruction_reference(self.request.instruction) or self.output_scope.request != self.context.request:
            raise ValueError("Workflow result is bound to a different instruction revision")
        if self.settings.fingerprint() != resolve_settings(self.request.settings).fingerprint():
            raise ValueError("Workflow mixes settings snapshots")
        self.gate_report.context.assert_current(self.context)
        if self.output_scope.gate_report != self.gate_report.as_reference():
            raise ValueError("Workflow outcome must bind its actual aggregate gate report")
        for stage in self.stages:
            if stage.result:
                stage.result.context.assert_current(self.context)
        if self.best_candidate:
            self.best_candidate.context.assert_extension_of(self.context)
        if self.package:
            self.package.context.assert_extension_of(self.context)
        if self.publication:
            if self.output_scope.publication != "complete" or self.publication.requested_completion != self.output_scope.requested_completion:
                raise ValueError("Workflow publication status differs from its receipt")
        elif self.output_scope.publication == "complete":
            raise ValueError("Complete publication needs its reporter receipt")
        if self.output_scope.requested_completion == "complete" and self.output_scope.produced_profile != "diagnostic" and self.package is None:
            raise ValueError("Complete instructions require their exact typed package")
        return self


class Continuation(ContractModel):
    previous: WorkflowResult
    answers: tuple[InformationAnswer, ...] = ()
    resume: CheckpointReference | None = None
    revised_request: WorkflowRequest | None = None
    changed_owners: tuple[Identifier, ...] = ()
    change_classification: Literal["editorial", "engineering", "ambiguous"] = "engineering"

    @model_validator(mode="after")
    def distinct_routes(self) -> Self:
        if self.answers and self.revised_request:
            raise ValueError("Submit answers or an explicit revised request in one continuation, not both")
        if self.resume and (self.answers or self.revised_request):
            raise ValueError("Resume must be requested against an already committed current revision")
        unique((a.answer_id for a in self.answers), "submitted answer IDs")
        unique(self.changed_owners, "changed owners")
        if set(self.changed_owners) - OWNER_NAMES.keys():
            raise ValueError("Invalidation must identify mindmap owners")
        return self


class RevisionRecord(WorkflowRecord):
    previous: RecordReference
    revised: RecordReference
    classification: Literal["editorial", "engineering", "ambiguous"]
    invalidated_owners: tuple[Identifier, ...]
    decisions: tuple[AnswerDecision, ...] = ()
    evidence: tuple[RecordReference, ...] = ()


def _context(request: WorkflowRequest, settings: SettingsSnapshot) -> ContractContext:
    i = request.instruction
    return ContractContext(assembly_id=i.assembly_id, assembly_revision=i.assembly_revision, request=instruction_reference(i),
        sources=tuple(SourceBinding(source_id=s.source_id, revision=s.revision, content_sha256=s.content_sha256)
                      for s in i.inputs.sources if s.content_sha256 is not None),
        settings=tuple(SettingsDependency(consumer_id=c.consumer_id, snapshot_sha256=settings.fingerprint(),
            relevant_settings_sha256=settings.for_consumer(c.consumer_id).relevant_fingerprint()) for c in settings.request.consumers),
        dependencies=request.evidence)


def _issue(code: str, owner: str, operation: str, message: str, blocking: bool = True) -> WorkflowIssue:
    return WorkflowIssue(code=code, owner_id=owner, stage=operation, message=message, blocking=blocking)


def _default_requirements(invocation: Invocation) -> OwnerResponse:
    from .requirement_questions import questions_for_reconciliations
    call = invocation.call
    results = tuple(reconcile_requirements(r) for dependency in call.dependencies for r in dependency.reconciliation_requests)
    issues = tuple(_issue("unresolved_requirement_evidence", "plan_contract", call.operation,
        f"{r.owner_id}.{r.property}: {r.status}") for result in results for r in result.requirements if r.status != "resolved")
    return OwnerResponse(OwnerResult(record_id=f"requirements:{call.record_id}", revision="1", owner_id="plan_contract",
        operation=call.operation, call=call.as_reference(), context=call.context,
        outcome="needs_information" if issues else "succeeded", findings=issues, reconciliations=results,
        questions=questions_for_reconciliations(results,call.context,call.operation)))


def _source_data(request: WorkflowRequest) -> tuple[dict[str, bytes], tuple[WorkflowIssue, ...]]:
    contents, issues = {}, []
    mode = request.instruction.mode_inputs
    selected = ({mode.bom_source_id, *mode.cad_source_ids} if mode.mode == "cad_bom" else
                {mode.prepared_source_id} if mode.mode.startswith("prepared_") else {mode.authored_source_id})
    for source in request.instruction.inputs.sources:
        if source.availability != "available":
            issues.append(_issue("source_unavailable", "wi_plan", "preflight", f"{source.source_id}: {source.issue}", source.source_id in selected))
            continue
        try:
            path = Path(source.location)
            if not path.is_absolute() or not path.is_file():
                raise ValueError("Source location must identify an existing absolute file")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != source.content_sha256:
                raise ValueError("Source bytes differ from the declared hash")
            contents[source.source_id] = data
        except (OSError, ValueError) as exc:
            issues.append(_issue("source_integrity", "wi_plan", "preflight", f"{source.source_id}: {exc}", source.source_id in selected))
    return contents, tuple(issues)


def _requirements(results: tuple[OwnerResult, ...], original: tuple[RequirementRecord, ...]) -> tuple[RequirementRecord, ...]:
    records = {r.requirement_id:r for r in original}
    for result in results:
        for record in result.requirements:
            old = records.get(record.requirement_id)
            if old is not None and old.fingerprint() != record.fingerprint():
                raise ValueError("Conflicting requirement revisions need explicit owner resolution before re-entry")
            records[record.requirement_id] = record
    return tuple(records.values())


def _last(results: tuple[OwnerResult, ...] | list[OwnerResult], field: str):
    return next((getattr(r, field) for r in reversed(results) if getattr(r, field) is not None), None)


def _ready(result: OwnerResult | None) -> bool:
    return result is not None and result.outcome in {"succeeded", "budget_limited"} and not result.questions and not result.context_needs and not any(i.blocking for i in result.findings)


class _Workflow:
    def __init__(self, request: WorkflowRequest, services: WorkflowServices, control: RunControl,
                 continuation: Continuation | None, invocation_hash: str):
        self.request, self.services, self.control = request, services, control
        self.continuation, self.invocation_hash = continuation, invocation_hash
        self.settings = resolve_settings(request.settings)
        self.context = _context(request, self.settings)
        self.sources, source_issues = _source_data(request)
        self.issues = list(source_issues)
        self.issues.extend(_issue("settings_unresolved", "wi_plan", "preflight", issue.message)
            for issue in self.settings.issues if set(issue.consumers) & {"wi_plan","wi_run_records"})
        self.stages: list[StageOutcome] = []
        self.results: list[OwnerResult] = []
        self.artifact_bytes: dict[str, bytes] = {}
        self.information = list(request.declarations)
        self.submissions = list(continuation.answers if continuation else ())
        self.invalidated: set[str] = set()
        self.revision_count = continuation.previous.revision_count if continuation else 0
        self.evaluation = continuation.previous.evaluation + 1 if continuation else 0
        self.count = 0
        self.started = control.clock()
        self.session = uuid4().hex
        self.event_count = 0
        self.stopped: str | None = None
        self.resume_used = False
        self.search_calls = 0
        self.revision_record = None
        self.force_blocked = False
        self.store = RunStore(Path(request.instruction.output.destination))
        self.manifest: RunManifest | None = None
        if request.instruction.limits.elapsed_seconds is not None:
            deadline = self.started + request.instruction.limits.elapsed_seconds
            control.deadline = min(control.deadline, deadline) if control.deadline is not None else deadline

    def _event(self, owner: str, operation: str, kind: str, *, attempt: str = "workflow", **values) -> None:
        self.event_count += 1
        event = RunEvent(event_id=f"eval-{self.evaluation}:{self.session}:{self.event_count}", run_id=self.request.instruction.run_id,
            owner_id=owner, stage_id=operation, attempt_id=attempt, timestamp=datetime.now(timezone.utc),
            clock_session_id=self.session, elapsed_ns=max(0, int((self.control.clock()-self.started)*1e9)),
            context=self.context, kind=kind, message=OWNER_NAMES.get(owner, owner), **values)
        self.store.append_event(event, expected_manifest=self.manifest.as_reference())

    def start(self) -> None:
        i = self.request.instruction
        run_path = Path(i.output.destination) / "runs" / i.run_id
        if self.continuation and run_path.exists():
            report = self.store.read_report(i.run_id)
            report.current_context.assert_current(self.continuation.previous.context)
            if report.manifest.effective_settings.record_sha256 != self.settings.fingerprint():
                raise ValueError("Changed settings require a new run identity; a run has one immutable settings snapshot")
            if report.manifest.requested_profile != i.output.profile:
                raise ValueError("Changed output profile requires a new run identity")
            self.manifest = report.manifest
        else:
            if i.output.collision_policy == "fail_if_exists" and Path(i.output.destination).exists():
                raise ValueError("Output destination already exists under fail_if_exists policy")
            if run_path.exists():
                raise ValueError("Interrupted/existing run requires an explicit continuation with owner-approved reuse/resume")
            parent = None
            if self.continuation:
                old = self.continuation.previous
                parent_report = RunStore(old.request.instruction.output.destination).read_report(old.request.instruction.run_id)
                parent_report.current_context.assert_current(old.context)
                parent = parent_report.manifest.as_reference()
            self.manifest = RunManifest(run_id=i.run_id, invocation_id=self.invocation_hash, parent_run=parent,
                created_at=datetime.now(timezone.utc), context=self.context,
                effective_settings=record_reference(self.settings, "effective-settings", self.settings.schema_version),
                code_revision=IMPLEMENTATION, schema_versions=[VersionBinding(component="workflow", version=VERSION),
                    VersionBinding(component="contracts", version=i.schema_version)],
                runtime_versions=[VersionBinding(component=owner, version=b.implementation_revision) for owner,b in sorted(self.services.owners.items())],
                input_paths=tuple(str(Path(s.location).absolute()) for s in i.inputs.sources), requested_profile=i.output.profile)
            self.store.create_run(self.manifest)
        if not self.continuation:
            self._event("wi_plan", "preflight", "progress", related_records=[self.request.as_reference()])

    def _invalidate(self, owners) -> set[str]:
        affected = set(owners)
        if self.continuation:
            changed = True
            while changed:
                previous = set(affected)
                refs = {s.result.as_reference() for s in self.continuation.previous.stages if s.owner_id in affected and s.result}
                affected.update(s.owner_id for s in self.continuation.previous.stages if set(s.dependencies) & refs)
                changed = affected != previous
        # These gates consume the aggregate engineering meaning even when an
        # earlier blocked run never reached them and recorded no dynamic edge.
        if affected - {"wi_output", "wi_adapter", "wi_illustrations", "wi_generate", "wi_decisions"}:
            affected.update({"wi_review", "wi_output", "wi_adapter", "wi_illustrations", "wi_generate", "wi_decisions"})
        if affected & {"wi_output", "wi_adapter"}:
            affected.update({"wi_illustrations", "wi_generate", "wi_decisions"})
        if "wi_illustrations" in affected: affected.update({"wi_generate", "wi_decisions"})
        if "wi_generate" in affected: affected.add("wi_decisions")
        return affected

    @staticmethod
    def _check_requirement_revision(old, new) -> None:
        originals = {r.requirement_id:r for r in old}
        for requirement in new:
            prior = originals.get(requirement.requirement_id)
            if prior and (prior.owner_id != requirement.owner_id or (
                    prior.required_for in {"planning", "both"} and requirement.required_for not in {"planning", "both"})):
                raise ValueError("A revision cannot reassign a requirement or defer planning/both evidence to execution")
            if prior and prior != requirement and prior.revision == requirement.revision:
                raise ValueError("Changed requirement contents require a new revision")

    def continue_request(self) -> bool:
        continuation = self.continuation
        if continuation is None:
            return True
        previous = continuation.previous
        self.information = list(previous.information)
        if continuation.revised_request:
            revised = continuation.revised_request
            old = previous.request.instruction
            new = revised.instruction
            if (new.parent_request != previous.context.request or new.request_id != old.request_id
                    or new.revision == old.revision or new.attempt <= old.attempt):
                raise ValueError("Revisions need the exact parent, same request identity, new revision and increasing attempt")
            old_requirements = _requirements(tuple(s.result for s in previous.stages if s.result), previous.request.requirements)
            if not {r.requirement_id for r in old_requirements} <= {r.requirement_id for r in revised.requirements}:
                raise ValueError("A revision must retain previously established requirements and explicit owner resolutions")
            self._check_requirement_revision(old_requirements, revised.requirements)
            engineering_changed = (old.inputs != new.inputs or old.mode_inputs != new.mode_inputs or old.build_quantity != new.build_quantity
                or old.assembly_id != new.assembly_id or old.assembly_revision != new.assembly_revision
                or old.scope != new.scope or previous.request.settings != revised.settings
                or previous.request.requirements != revised.requirements or previous.request.declarations != revised.declarations
                or previous.request.evidence != revised.evidence or previous.request.quantity_bases != revised.quantity_bases)
            if continuation.change_classification == "editorial" and engineering_changed:
                raise ValueError("Changed source/engineering evidence cannot be cleared as an editorial revision")
            seeds = set(continuation.changed_owners)
            if not seeds: raise ValueError("Explicit revisions require affected mindmap owners")
            if engineering_changed or continuation.change_classification == "ambiguous":
                seeds.update(OWNER_NAMES.keys() - {"wi_plan", "wi_settings", "wi_run_records"})
            self._commit_revision(revised, seeds, (), continuation.change_classification)
            return True
        if not continuation.answers:
            if continuation.resume is not None:
                continuation.resume.context.assert_current(previous.context)
            return True
        if self.revision_count >= self.request.max_revisions:
            self.stopped = "budget_limited"
            self.issues.append(_issue("revision_limit", "wi_plan", "answers", "Accepted-answer revision limit reached"))
            return False
        if any(i.blocking for i in self.issues):
            return False
        routed = self.invoke("plan_intent", "declarations", answers=continuation.answers)
        if not _ready(routed): return False
        accepted = []
        current_questions = {e.question.question_id:e.question for e in previous.information
            if e.state == "open" and e.question.request == previous.context.request}
        for answer in continuation.answers:
            question = current_questions.get(answer.question_id)
            try:
                if question is None: raise ValueError("No current open question matches this answer")
                if sum(a.question_id == answer.question_id for a in continuation.answers) != 1:
                    raise ValueError("Conflicting answers to one question require an explicit single resolution")
                check_answer_binding(question, answer)
                binding = self._binding(question.requesting_owner)
                if binding is None:
                    forwarded = any(s.owner_id == "wi_cad_entry" and s.result and question in s.result.questions for s in previous.stages)
                    binding = self._binding("wi_cad_entry") if forwarded else None
                if binding is None or binding.validate_answer is None:
                    raise ValueError("Original question owner has no answer validator")
                decision = AnswerDecision.model_validate(binding.validate_answer(question, answer, previous.context))
                if decision.owner_id != question.requesting_owner:
                    raise ValueError("Answer verdict belongs to a different specialist")
                self._check_requirement_revision(_requirements(tuple(s.result for s in previous.stages if s.result), previous.request.requirements), decision.requirements)
                if decision.accepted:
                    accepted.append((question, answer, decision))
                else:
                    rejected = InformationExchange(question=question, answer=answer, state="rejected", verdict=OwnerVerdict(
                        owner_id=decision.owner_id, outcome="rejected", reason=decision.reason, evidence_references=decision.evidence))
                    self.information.append(rejected)
                    self._event(question.requesting_owner, "answers", "information", information=rejected)
                    self.issues.append(_issue("answer_rejected", question.requesting_owner, "answers", decision.reason))
            except (ValueError, TypeError) as exc:
                # Correlation failures are workflow diagnostics, never fabricated
                # specialist verdicts. The submitted answer and open question stay.
                self.issues.append(_issue("answer_not_accepted", "wi_plan", "answers", f"{answer.answer_id}: {exc}"))
        if not accepted:
            self.force_blocked = True
            self.results.extend(s.result for s in previous.stages if s.result)
            self.stages.extend(previous.stages)
            return False
        instruction = self.request.instruction.validated_replace(revision=f"{self.request.instruction.revision}.{self.revision_count+1}",
            attempt=self.request.instruction.attempt+1, parent_request=self.context.request)
        exchanges = tuple(InformationExchange(question=q, answer=a, state="accepted", verdict=OwnerVerdict(
            owner_id=d.owner_id, outcome="accepted", reason=d.reason, evidence_references=d.evidence,
            revised_request=instruction_reference(instruction))) for q,a,d in accepted)
        requirements = {r.requirement_id:r for r in _requirements(tuple(s.result for s in previous.stages if s.result), self.request.requirements)}
        for _,_,decision in accepted:
            requirements.update({r.requirement_id:r for r in decision.requirements})
        revised = self.request.validated_replace(revision=instruction.revision, instruction=instruction,
            requirements=tuple(requirements.values()), declarations=(*self.request.declarations,*exchanges),
            evidence=(*self.request.evidence, *(record_reference(a,a.answer_id) for _,a,_ in accepted)))
        seeds = {owner for _,_,d in accepted for owner in (*d.affected_owners,d.owner_id)}
        # Questions internal to CAD planning re-enter through its coordinating owner.
        if any(any(s.owner_id == "wi_cad_entry" and s.result and q in s.result.questions for s in previous.stages) for q,_,_ in accepted):
            seeds.add("wi_cad_entry")
        self._commit_revision(revised, seeds, tuple(d for _,_,d in accepted), "engineering")
        for exchange in exchanges:
            self.information = [e for e in self.information if not(e.state == "open" and e.question == exchange.question)]
            self.information.append(exchange)
            self._event(exchange.question.requesting_owner, "answers", "information", information=exchange)
        return True

    def _commit_revision(self, revised, seeds, decisions, classification):
        if self.revision_count >= self.request.max_revisions:
            raise ValueError("Request revision limit reached")
        previous_context = self.continuation.previous.context
        self.invalidated = self._invalidate(seeds)
        self.request = revised
        self.settings = resolve_settings(revised.settings)
        self.context = _context(revised,self.settings)
        self.sources, issues = _source_data(revised)
        self.issues.extend(issues)
        self.revision_count += 1
        self.revision_record = RevisionRecord(record_id=f"revision:{revised.instruction.request_id}", revision=revised.instruction.revision,
            previous=previous_context.request, revised=self.context.request, classification=classification,
            invalidated_owners=tuple(sorted(self.invalidated)), decisions=decisions, evidence=revised.evidence)
        if self.manifest.context.request != self.context.request:
            self._event("wi_plan", "revision", "request_revised", lineage=RequestLineage(previous=previous_context.request,
                revised=self.context.request, owner_verdicts=[record_reference(d,f"answer-decision:{i}") for i,d in enumerate(decisions)] or [revised.as_reference()],
                invalidation_record=self.revision_record.as_reference()), related_records=[self.revision_record.as_reference()])
        else:
            self._event("wi_plan", "revision", "progress", related_records=[self.revision_record.as_reference()])
        # Old-context dispatch records remain immutable in the reporter/previous
        # result. Current artifacts must be rerun or explicitly rebound by owners.
        self.results.clear()
        self.stages.clear()
        self.artifact_bytes.clear()

    def _binding(self, owner: str) -> OwnerBinding | None:
        if owner == "plan_contract" and owner not in self.services.owners:
            return OwnerBinding("assembly-requirements-1", _default_requirements)
        return self.services.owners.get(owner)

    def _call(self, owner: str, operation: str, dependencies: tuple[OwnerResult, ...], *, answers=()) -> StageCall:
        return StageCall(record_id=f"call:{self.request.instruction.run_id}:{self.evaluation}:{self.count}:{owner}:{operation}",
            revision=str(self.request.instruction.attempt), instruction=self.request.instruction, context=self.context,
            settings=self.settings, owner_id=owner, operation=operation, dependencies=dependencies,
            requirements=_requirements(tuple(self.results), self.request.requirements), accepted_declarations=self.request.declarations,
            submitted_answers=answers, quantity_bases=self.request.quantity_bases)

    def _validate_owner(self, response: OwnerResponse, call: StageCall) -> OwnerResponse:
        if not isinstance(response, OwnerResponse):
            raise ValueError("Owner must return OwnerResponse with typed results and separate artifact bytes")
        r = OwnerResult.model_validate(response.result)
        if r.owner_id != call.owner_id or r.operation != call.operation or r.call != call.as_reference():
            raise ValueError("Owner response belongs to a different owner, operation or call fingerprint")
        r.context.assert_current(self.context)
        if r.consumed_resume is not None and r.consumed_resume != call.resume:
            raise ValueError("Resume consumption must bind the exact approved checkpoint in this call")
        allowed = {"bom":{"parse"}, "reconciliations":{"plan_contract"},
            "candidate":{"wi_cad_entry","wi_sequence","wi_execution"}, "search":{"wi_cad_entry","wi_sequence"},
            "coverage":{"wi_review"}, "recipe":{"wi_adapter","wi_manual_adapter","wi_generate"},
            "package":{"wi_generate"}, "illustrations":{"wi_illustrations"}, "reviews":{"wi_decisions"},
            "content_ready":{"wi_output"}, "context_ready":set(CONTEXT_OWNERS),
            "structure_ready":{"wi_manual_graph","wi_generate"}, "requirements_complete":{"wi_review"}}
        for field, owners in allowed.items():
            if getattr(r, field) and call.owner_id not in owners:
                raise ValueError(f"{OWNER_NAMES[call.owner_id]} cannot supply another owner's {field}")
        for q in r.questions:
            if q.settings is not None and q.settings != self.manifest.effective_settings:
                raise ValueError("Question is bound to different effective settings")
            if any(e.question.question_id == q.question_id and e.question.revision == q.revision and e.question != q for e in self.information):
                raise ValueError("Question identity was reused with changed contents")
        if r.checkpoint:
            r.checkpoint.context.assert_current(self.context)
        if r.bom:
            source = next((s for s in self.request.instruction.inputs.sources if s.source_id == r.bom.source.source_id), None)
            if source is None or adapt_prepared_bom(json.loads(r.bom.original_json), source, self.request.quantity_bases).fingerprint() != r.bom.fingerprint():
                raise ValueError("BOM handoff differs from its original rows or declared quantity basis")
        for requirements in r.reconciliation_requests:
            requirements.context.assert_current(self.context)
        for reconciliation in r.reconciliations:
            reconciliation.request.context.assert_current(self.context)
        candidate = r.candidate or (r.search.checkpoint.incumbent if r.search else None)
        catalogue = r.catalogue or (r.recipe.catalogue if r.recipe else None) or _last(call.dependencies, "catalogue")
        if catalogue:
            for source in catalogue.model.inputs.sources:
                bound = next((s for s in self.context.sources if s.source_id == source.source_id), None)
                if (bound is None or (bound.revision, bound.content_sha256) != (source.revision, source.content_sha256)
                        or source.source_id not in self.sources):
                    raise ValueError("Catalogue contains stale or unreadable source bindings")
        if candidate:
            if catalogue is None: raise ValueError("Candidate needs its exact current canonical action catalogue")
            candidate.assert_catalogue(catalogue)
        if r.coverage:
            candidate = _last(call.dependencies, "candidate")
            if candidate is None:
                search = _last(call.dependencies, "search")
                candidate = search.checkpoint.incumbent if search else None
            if candidate is None or r.coverage.request.candidate != candidate.as_reference() or r.coverage.request.catalogue != candidate.catalogue:
                raise ValueError("Whole-plan coverage must identify the exact selected candidate/catalogue")
            required = {record_reference(q, q.requirement_id, q.revision) for q in call.requirements}
            if not required <= set(r.coverage.request.requirements):
                raise ValueError("Whole-plan coverage omitted current requirement records")
        if r.recipe and r.recipe.recipe.origin == "validated_plan":
            coverage = _last(call.dependencies, "coverage")
            if coverage is None or r.recipe.coverage != coverage:
                raise ValueError("Recipe conversion cannot substitute different whole-plan coverage")
        if r.illustrations:
            handoff = _last(call.dependencies, "recipe")
            if handoff is None:
                raise ValueError("Illustrations require a current canonical recipe")
            r.illustrations.assert_recipe(handoff.recipe)
        if r.package:
            handoff = _last(call.dependencies, "recipe")
            illustrations = _last(call.dependencies, "illustrations")
            if r.package.recipe != handoff or r.package.illustrations != illustrations:
                raise ValueError("Renderer changed the accepted recipe or source-bound illustration manifest")
            required_artifacts = [p.artifact for p in r.package.pages] + [a.artifact for a in r.package.illustrations.assets]
            supplied = {a.artifact_id:a for a in (*r.artifacts, *(a for d in call.dependencies for a in d.artifacts))}
            if any(supplied.get(a.artifact_id) != a for a in required_artifacts):
                raise ValueError("Rendered package lacks exact page/asset artifact metadata")
        if r.reviews:
            package = _last(call.dependencies, "package")
            if package is None:
                raise ValueError("Review decisions need the exact delivered package")
            for review in r.reviews:
                review.assert_current(package.context, (package.as_reference(),), review.scope)
        if set(response.artifact_bytes) != {a.artifact_id for a in r.artifacts}:
            raise ValueError("Owner must supply bytes for exactly its declared artifacts")
        for artifact in r.artifacts:
            if artifact.artifact_id in {"workflow-result","instructions-json","instructions-html"} or artifact.location in {"09_assembly_planning.json","09_work_instructions.json"}:
                raise ValueError("Owner artifact collides with reserved workflow publication records")
            data = response.artifact_bytes[artifact.artifact_id]
            artifact.assert_bytes(data)
            old = self.artifact_bytes.get(artifact.artifact_id)
            if old is not None and old != data:
                raise ValueError("Artifact ID has conflicting bytes")
        return OwnerResponse(r, dict(response.artifact_bytes))

    def invoke(self, owner: str, operation: str, dependencies=(), *, required=True, answers=(), context_round=0) -> OwnerResult | None:
        dependencies = tuple(d for d in dependencies if d is not None)
        self.count += 1
        attempt = f"eval-{self.evaluation}-stage-{self.count}"
        stop = self.stopped or self.control.stop_reason()
        if self.count > self.request.max_dispatches:
            stop = "budget_limited"
        if (owner, operation) in {("wi_sequence","search"),("wi_cad_entry","plan")}:
            self.search_calls += 1
            if self.request.instruction.limits.search_attempts is not None and self.search_calls > self.request.instruction.limits.search_attempts:
                stop = "budget_limited"
        if stop:
            self.stopped = stop
            issue = _issue(stop, owner, operation, "Workflow stopped before further owner dispatch")
            self.issues.append(issue)
            self.stages.append(StageOutcome(owner_id=owner,bubble_name=OWNER_NAMES[owner],operation=operation,attempt_id=attempt,outcome=stop,issues=[issue]))
            return None
        binding = self._binding(owner)
        if binding is None:
            issue = _issue("owner_unavailable", owner, operation, f"{OWNER_NAMES[owner]} has no configured implementation", required)
            self.issues.append(issue)
            self.stages.append(StageOutcome(owner_id=owner,bubble_name=OWNER_NAMES[owner],operation=operation,attempt_id=attempt,
                outcome="not_checked",issues=[issue],dependencies=[d.as_reference() for d in dependencies]))
            self._event(owner, operation, "stage_finished", attempt=attempt, outcome="not_checked")
            return None
        call = self._call(owner, operation, dependencies, answers=answers)
        self._event(owner, operation, "stage_started", attempt=attempt, related_records=[call.as_reference()])
        reused = False
        try:
            if owner in get_args(ConsumerId):
                declared = owner in {c.consumer_id for c in self.settings.request.consumers}
                if not declared or self.settings.for_consumer(owner).issues:
                    issue = _issue("settings_unresolved",owner,operation,
                        f"Declare settings consumer {owner} and resolve its required settings/evidence before dispatch")
                    self.issues.append(issue)
                    self.stages.append(StageOutcome(owner_id=owner,bubble_name=OWNER_NAMES[owner],operation=operation,
                        attempt_id=attempt,outcome="needs_information",issues=[issue],dependencies=[d.as_reference() for d in dependencies]))
                    self._event(owner,operation,"stage_finished",attempt=attempt,outcome="needs_information")
                    return None
            if self.continuation and self.continuation.resume is not None and not self.resume_used:
                resume = self.continuation.resume
                if owner == resume.owner_id or (owner == "wi_cad_entry" and operation == "plan"):
                    if binding.validate_resume is None:
                        raise ValueError("Checkpoint resume requires the existing owner's compatibility validation")
                    approved = binding.validate_resume(resume, call)
                    if not isinstance(approved, CheckpointReference) or approved.checkpoint != resume.checkpoint or approved.owner_id != resume.owner_id:
                        raise ValueError("Owner did not approve this exact checkpoint for resume")
                    approved.context.assert_current(self.context)
                    call = call.validated_replace(resume=approved)
                    self._event(owner, operation, "progress", attempt=attempt, related_records=[call.as_reference(),approved.owner_validation])
            response = None
            if self.continuation and owner not in self.invalidated and binding.approve_reuse and call.resume is None:
                old = next((s.result for s in reversed(self.continuation.previous.stages)
                    if s.owner_id == owner and s.operation == operation and _ready(s.result)), None)
                if old:
                    response = binding.approve_reuse(old, call)
                    reused = response is not None
            if response is None:
                response = binding.run(Invocation(call, MappingProxyType(self.sources), self.control))
            response = self._validate_owner(response, call)
            result = response.result
            resume_missing = call.resume is not None and result.consumed_resume is None
            resume_issues = ()
            if call.resume is not None:
                self.resume_used = not resume_missing
                if resume_missing:
                    resume_issues = (_issue("resume_not_consumed", owner, operation,
                        "Owner did not confirm execution of the approved checkpoint"),)
                    self.issues.extend(resume_issues)
            self.artifact_bytes.update(response.artifact_bytes)
            self.results.append(result)
            self.issues.extend(result.findings)
            stage_outcome = "needs_information" if resume_missing and result.outcome == "succeeded" else "reused" if reused else result.outcome
            self.stages.append(StageOutcome(owner_id=owner,bubble_name=OWNER_NAMES[owner],operation=operation,attempt_id=attempt,
                outcome=stage_outcome,result=result,issues=resume_issues,dependencies=[d.as_reference() for d in dependencies]))
            self._event(owner, operation, "stage_finished", attempt=attempt,
                outcome="needs_information" if resume_missing and result.outcome == "succeeded" else result.outcome, related_records=[result.as_reference()])
            for q in result.questions:
                exchange = InformationExchange(question=q, state="open")
                if any(e.question.question_id == q.question_id and e.question.revision == q.revision and e.question != q for e in self.information):
                    raise ValueError("Question identity was reused with changed contents")
                if exchange not in self.information:
                    for index, old in enumerate(self.information):
                        if old.state == "open" and old.question.question_id == q.question_id and old.question.request != q.request:
                            self.information[index] = old.validated_replace(state="superseded", superseding_question=record_reference(q,q.question_id,q.revision))
                    self.information.append(exchange)
                    self._event(q.requesting_owner, operation, "information", information=exchange)
            if result.checkpoint:
                self._event(result.checkpoint.owner_id, operation, "checkpoint", checkpoint=result.checkpoint)
            if self.control.stop_reason():
                self.stopped = self.control.stop_reason()
            if result.outcome in {"cancelled", "budget_limited"}:
                self.stopped = result.outcome
            if result.context_needs:
                if context_round >= self.request.max_context_rounds:
                    self.stopped = "budget_limited"
                    self.issues.append(_issue("context_round_limit", owner, operation, "Context-dependent continuation exceeded its bound"))
                    return result
                resolved = [self.invoke(need.owner_id, "state_context", (*dependencies,result), context_round=context_round+1) for need in result.context_needs]
                if all(_ready(r) and r.context_ready for r in resolved):
                    refreshed_owners = {r.owner_id for r in resolved}
                    refreshed = tuple(d for d in dependencies if d.owner_id not in refreshed_owners)
                    return self.invoke(owner, operation, (*refreshed,result,*resolved), required=required, context_round=context_round+1)
            if resume_missing:
                return None
            return result
        except (Exception, KeyboardInterrupt) as exc:
            outcome = "cancelled" if isinstance(exc, KeyboardInterrupt) else "failed"
            if outcome == "cancelled": self.stopped = outcome
            issue = _issue("owner_contract_or_runtime_failure", owner, operation, f"{type(exc).__name__}: {exc}")
            self.issues.append(issue)
            self.stages.append(StageOutcome(owner_id=owner,bubble_name=OWNER_NAMES[owner],operation=operation,attempt_id=attempt,
                outcome=outcome,issues=[issue],dependencies=[d.as_reference() for d in dependencies]))
            # Do not duplicate a terminal event if reporting a later malformed question/checkpoint failed.
            report = self.store.read_report(self.request.instruction.run_id)
            if not any(e.event.attempt_id == attempt and e.event.kind == "stage_finished" for e in report.events):
                self._event(owner, operation, "stage_finished", attempt=attempt, outcome=outcome)
            return None

    def pipeline(self) -> None:
        if any(i.blocking and i.code in {"source_integrity","source_unavailable","settings_unresolved"} for i in self.issues):
            return
        early = []
        for owner in CONTEXT_OWNERS:
            early.append(self.invoke(owner, "early_context", tuple(early), required=self.request.instruction.output.profile == "validated_planning_draft"))
        mode = self.request.instruction.mode_inputs.mode
        planning = None
        handoff_result = None
        if mode == "cad_bom":
            bom = self.invoke("parse", "prepare_bom")
            if not _ready(bom) or bom.bom is None:
                return
            if bom.bom.issues:
                self.issues.extend(bom.bom.issues)
                return
            prepared = self.invoke("wi_cad_entry", "prepare", (bom, *self.current_context_results()))
            if prepared and (prepared.reconciliation_requests or bom.reconciliation_requests):
                reconciled = self.invoke("plan_contract", "reconcile", (bom, prepared))
                if not _ready(reconciled): return
            else:
                reconciled = None
            if _ready(prepared):
                if not self.context_ready(): return
                planning = self.invoke("wi_cad_entry", "plan", (bom, prepared, reconciled, *self.current_context_results()))
        elif mode in {"prepared_search", "prepared_candidate"}:
            prepared = self.invoke("wi_search_bridge", "prepare", self.current_context_results())
            if prepared and prepared.reconciliation_requests:
                reconciled = self.invoke("plan_contract", "reconcile", (prepared,))
                if not _ready(reconciled): return
            else: reconciled = None
            if _ready(prepared):
                if not self.context_ready(): return
                planning = self.invoke("wi_sequence" if mode == "prepared_search" else "wi_execution",
                    "search" if mode == "prepared_search" else "validate_candidate", (prepared, reconciled, *self.current_context_results()))
        elif mode == "manual_worksheet":
            structure = self.invoke("wi_manual_graph", "validate_worksheet", self.current_context_results())
            if _ready(structure) and structure.structure_ready:
                handoff_result = self.invoke("wi_manual_adapter", "compile_recipe", (structure, *self.current_context_results()))
        else:
            handoff_result = self.invoke("wi_generate", "validate_authored_recipe", self.current_context_results())
        if mode in {"cad_bom", "prepared_search", "prepared_candidate"}:
            if not _ready(planning): return
            candidate = planning.candidate or (planning.search.checkpoint.incumbent if planning.search else None)
            if candidate is None or candidate.completion != "complete_candidate":
                self.issues.append(_issue("no_complete_candidate", planning.owner_id, planning.operation, "No owner-established complete candidate; partial progress is retained"))
                return
            coverage = self.invoke("wi_review", "coverage", (prepared, planning, *self.current_context_results()))
            if not _ready(coverage) or coverage.coverage is None or coverage.coverage.result.outcome != "complete_draft": return
            content = self.invoke("wi_output", "content", (prepared, planning, coverage, *self.current_context_results()))
            if _ready(content) and content.content_ready:
                handoff_result = self.invoke("wi_adapter", "canonical_recipe", (prepared, planning, coverage, content, *self.current_context_results()))
        else:
            if not _ready(handoff_result) or handoff_result.recipe is None: return
            content = self.invoke("wi_output", "content", (handoff_result, *self.current_context_results()))
            if not _ready(content) or not content.content_ready: return
        if not _ready(handoff_result) or handoff_result.recipe is None: return
        images = self.invoke("wi_illustrations", "illustrations", (handoff_result,))
        if not _ready(images) or images.illustrations is None or images.illustrations.status != "ready": return
        rendered = self.invoke("wi_generate", "render", (handoff_result, images))
        if _ready(rendered) and rendered.package:
            self.invoke("wi_decisions", "review", (rendered,), required=bool(self.request.required_reviews))

    def current_context_results(self) -> tuple[OwnerResult, ...]:
        latest = {r.owner_id:r for r in self.results if r.owner_id in CONTEXT_OWNERS}
        return tuple(latest[owner] for owner in CONTEXT_OWNERS if owner in latest)

    def context_ready(self) -> bool:
        latest = {r.owner_id:r for r in self.results}
        ready = all(owner in latest and _ready(latest[owner]) and latest[owner].context_ready for owner in CONTEXT_OWNERS)
        if not ready:
            self.issues.append(_issue("context_not_ready", "wi_plan", "planning", "Responsible context owners have not established current applicability/controls"))
        return ready

    def gate(self) -> tuple[OutputScope, CandidatePlan | None, InstructionPackage | None]:
        usable = tuple(r for r in self.results if _ready(r))
        # Stopping does not erase a valid owner's incumbent or partial progress.
        choices = [(r, r.search.checkpoint.incumbent if r.search and r.search.checkpoint.incumbent else r.candidate)
            for r in self.results if r.candidate or (r.search and r.search.checkpoint.incumbent)]
        selected = next(((r,c) for r,c in reversed(choices) if c.completion == "complete_candidate"), choices[-1] if choices else (None,None))
        candidate = selected[1]
        search = selected[0].search if selected[0] and selected[0].search else _last(tuple(self.results), "search")
        package = _last(usable, "package")
        coverage = _last(usable, "coverage")
        automatic = self.request.instruction.mode_inputs.mode in {"cad_bom", "prepared_search", "prepared_candidate"}
        # A blocked owner's established requirements still constrain the output.
        requirements = _requirements(tuple(self.results), self.request.requirements)
        open_execution = tuple(r.requirement_id for r in requirements if r.applicability != "not_applicable" and r.required_for in {"execution","both"})
        assessments = {a.requirement:a for result in usable for a in result.requirement_assessments}
        phase_ready = True
        for requirement in requirements:
            if requirement.applicability == "not_applicable": continue
            required = record_reference(requirement, requirement.requirement_id, requirement.revision)
            assessment = assessments.get(required)
            if (requirement.required_for == "unresolved" or requirement.applicability == "insufficient_information"
                    or (requirement.required_for in {"planning","both"} and (
                        requirement.evidence_state in {"failed","unresolved","required","proposed"}
                        or assessment is None or assessment.owner_id != requirement.owner_id or assessment.outcome != "satisfied"))):
                phase_ready = False
                self.issues.append(_issue("planning_requirement_unresolved", requirement.owner_id, requirement.due_stage,
                    f"{requirement.requirement_id}: current owner assessment is insufficient for the declared phase"))
        physical = bool(candidate and candidate.completion == "complete_candidate" and coverage and coverage.result.outcome == "complete_draft")
        if physical:
            bundles = {b.as_reference():b for r in usable for b in r.validation_bundles}
            for step in candidate.steps:
                bundle = bundles.get(step.validation)
                if (bundle is None or bundle.status != "complete" or bundle.request.action != step.action
                        or bundle.request.before_state != step.before_state or bundle.request.proposed_state != step.after_state
                        or step.validation not in coverage.request.validation_bundles):
                    physical = False
            coverage_owner = next((r for r in reversed(usable) if r.coverage == coverage), None)
            physical = physical and bool(coverage_owner and coverage_owner.requirements_complete)
            physical = physical and phase_ready and self.context_ready()
            if not physical:
                self.issues.append(_issue("validation_or_coverage_incomplete", "wi_review", "gate", "Exact transition evidence, requirement inventory or context/phase coverage is incomplete"))
        content = any(r.content_ready for r in usable)
        integrity = bool(package and package.status == "delivery_ready_draft")
        content_requirements_ready = all(r.evidence_state not in {"required","unresolved","failed"} for r in requirements
            if r.applicability != "not_applicable" and r.due_stage in {"content","canonical_recipe","illustrations","render"})
        reviews = [review for r in usable for review in r.reviews]
        accepted = {r.scope for r in reviews if r.outcome == "accepted"}
        review_blocked = any(s.owner_id == "wi_decisions" and s.outcome in {"needs_information","failed","cancelled","budget_limited"}
                             for s in self.stages)
        review_ready = not review_blocked and set(self.request.required_reviews) <= accepted and all(r.outcome == "accepted" for r in reviews)
        review_status = "current" if reviews and review_ready else "stale" if reviews else "pending"
        current_mode = self.request.instruction.mode_inputs.mode
        correct_origin = bool(package and (package.recipe.recipe.origin == "validated_plan" if automatic else package.recipe.recipe.origin == current_mode))
        artifact_ready = bool(package and any(p.artifact.location == "09_work_instructions.html" and p.artifact.media_type == "text/html" for p in package.pages))
        ready = integrity and content and content_requirements_ready and review_ready and correct_origin and artifact_ready
        if automatic: ready = ready and physical
        current_open = any(e.state == "open" for e in self.information)
        if any(e.state == "open" and e.question.request != self.context.request for e in self.information):
            self.issues.append(_issue("question_requires_reissue", "plan_intent", "output_gate", "Outstanding questions require original-owner reissue against the current revision"))
        if self.stopped or self.force_blocked or current_open or any(s.outcome == "failed" for s in self.stages): ready = False
        wanted = self.request.instruction.output.profile
        produced = wanted if ready and wanted != "diagnostic" else "diagnostic"
        complete = ready if wanted != "diagnostic" else self.stopped is None
        if not complete:
            self.issues.append(_issue("requested_profile_blocked", "wi_plan", "output_gate", f"{wanted} cannot complete with current owner results; produced output is explicitly diagnostic"))
        failed = any(s.outcome == "failed" for s in self.stages)
        cancelled = any(s.outcome == "cancelled" for s in self.stages)
        bounded = any(s.outcome == "budget_limited" for s in self.stages)
        command = self.stopped or ("cancelled" if cancelled else "budget_limited" if bounded else
            "failed" if failed else "succeeded" if complete else "needs_information")
        if command in {"failed","cancelled","needs_information"}: complete = False
        if wanted == "diagnostic" and not self.stopped and not cancelled and not failed:
            command, complete = ("budget_limited" if bounded else "succeeded"), True
        quality = search.quality if search else "supplied_candidate" if candidate else "not_run"
        self.gate_report = GateReport(record_id=f"gate:{self.request.instruction.request_id}", revision=str(self.evaluation),
            context=self.context, requested_profile=wanted, owner_results=[r.as_reference() for r in usable],
            requirements=[record_reference(r,r.requirement_id,r.revision) for r in requirements], physical_ready=bool(physical),
            content_ready=bool(content and content_requirements_ready), integrity_ready=integrity, review_ready=review_ready,
            artifact_entry_ready=artifact_ready, instruction_profile_ready=bool(ready), issues=tuple(self.issues))
        outcome = OutputScope(request=self.context.request, requested_profile=wanted, produced_profile=produced,
            requested_completion="complete" if complete else "blocked", command_outcome=command,
            engineering_completeness="complete" if physical else "incomplete" if automatic else "unassessed",
            validation_scope="declared_model" if physical else "partial" if automatic and candidate else "unassessed",
            search_quality=quality, optimality_evidence=search.optimality_evidence if search else None,
            coverage=coverage.result.outcome if coverage else "not_checked", document_integrity="passed" if produced == "diagnostic" or integrity else "incomplete",
            review=review_status, publication="pending" if self.request.publish else "not_requested",
            gate_report=self.gate_report.as_reference(),
            open_execution_requirement_ids=open_execution)
        return outcome, candidate, package

    def finish(self) -> WorkflowResult:
        mode = self.request.instruction.mode_inputs.mode
        expected = [(o,"early_context") for o in CONTEXT_OWNERS]
        if mode == "cad_bom": expected += [("parse","prepare_bom"),("wi_cad_entry","prepare"),("wi_cad_entry","plan")]
        elif mode.startswith("prepared_"):
            expected += [("wi_search_bridge","prepare"),("wi_sequence","search") if mode=="prepared_search" else ("wi_execution","validate_candidate")]
        elif mode == "manual_worksheet": expected += [("wi_manual_graph","validate_worksheet"),("wi_manual_adapter","compile_recipe")]
        else: expected += [("wi_generate","validate_authored_recipe")]
        if not mode.startswith("manual_"): expected += [("wi_review","coverage"),("wi_output","content"),("wi_adapter","canonical_recipe")]
        else: expected += [("wi_output","content")]
        expected += [("wi_illustrations","illustrations"),("wi_generate","render"),("wi_decisions","review")]
        for owner,operation in expected:
            if not any(s.owner_id==owner and s.operation==operation for s in self.stages):
                attempt=f"eval-{self.evaluation}-skipped-{len(self.stages)}"
                issue=_issue("dependency_not_ready",owner,operation,"Not dispatched because upstream prerequisites or run limits prevented this stage",False)
                self.stages.append(StageOutcome(owner_id=owner,bubble_name=OWNER_NAMES[owner],operation=operation,attempt_id=attempt,outcome="skipped",issues=[issue]))
                self._event(owner,operation,"stage_finished",attempt=attempt,outcome="skipped")
        # Recheck readable source bytes before publishing; do not reuse artifacts
        # after files changed during owner execution. Owners receive captured bytes.
        current, issues = _source_data(self.request)
        if any(current.get(k) != v for k,v in self.sources.items()):
            self.issues.append(_issue("source_changed_during_run", "wi_plan", "publication", "Source bytes changed during this run; instructions cannot be committed as current"))
            self.stopped = "failed"
        self.issues.extend(i for i in issues if i not in self.issues)
        if self.continuation and self.continuation.resume is not None and not self.resume_used:
            self.force_blocked = True
            self.issues.append(_issue("resume_not_approved", "wi_plan", "resume", "The requested checkpoint was not consumed through its compatible owner"))
        outcome, candidate, package = self.gate()
        termination = self.stopped or ("completed" if outcome.requested_completion == "complete" else outcome.command_outcome)
        if termination == "succeeded": termination = "needs_information"
        result = WorkflowResult(record_id=f"workflow:{self.request.instruction.request_id}", revision=f"{self.request.instruction.revision}:{self.evaluation}",
            request=self.request, settings=self.settings, context=self.context, stages=tuple(self.stages), issues=tuple(self.issues),
            information=tuple(self.information), output_scope=outcome, termination=termination,
            best_candidate=candidate, package=package, publication=None, invalidated_owners=tuple(sorted(self.invalidated)),
            previous_result=self.continuation.previous.as_reference() if self.continuation else None,
            revision_count=self.revision_count, evaluation=self.evaluation, invocation_sha256=self.invocation_hash, submitted_answers=tuple(self.submissions),
            gate_report=self.gate_report, revision_record=self.revision_record)
        decision = result.as_reference()
        # The gate report is an aggregate decision over exact owner records.
        self._event("wi_plan", "output_gate", "run_outcome", output_scope=outcome, related_records=[decision])
        if not self.request.publish:
            return result
        payloads = {"workflow-result": result.model_dump_json(indent=2).encode("utf-8")}
        metadata = [("workflow-result", "09_assembly_planning.json", "application/json", decision)]
        if outcome.produced_profile == "diagnostic":
            diagnostic = {"schema_version":VERSION,"profile":"diagnostic","output_scope":outcome.model_dump(mode="json"),
                "issues":[i.model_dump(mode="json") for i in self.issues],"information":[i.model_dump(mode="json") for i in self.information]}
            payloads["instructions-json"] = canonical_json_bytes(diagnostic)
            payloads["instructions-html"] = ("<!doctype html><html><head><meta charset='utf-8'><title>Work-instruction workflow diagnostics</title></head>"
                "<body><h1>Work-instruction workflow — diagnostic output</h1><p>Engineering and instruction completeness are assessed separately below.</p><pre>"
                + html.escape(json.dumps(diagnostic, indent=2, ensure_ascii=False)) + "</pre></body></html>").encode("utf-8")
            metadata.extend((identity,path,media,RecordReference(record_id=identity,revision=result.revision,
                record_sha256=hashlib.sha256(payloads[identity]).hexdigest())) for identity,path,media in (
                ("instructions-json","09_work_instructions.json","application/json"),
                ("instructions-html","09_work_instructions.html","text/html")))
        else:
            payloads["instructions-json"] = package.model_dump_json(indent=2).encode("utf-8")
            metadata.append(("instructions-json","09_work_instructions.json","application/json",package.as_reference()))
            for artifact in [*(p.artifact for p in package.pages), *(a.artifact for a in package.illustrations.assets)]:
                if artifact.artifact_id in payloads:
                    raise ValueError("Owner artifact ID collides with workflow diagnostic records")
                payloads[artifact.artifact_id] = self.artifact_bytes[artifact.artifact_id]
                metadata.append((artifact.artifact_id,artifact.location,artifact.media_type,
                    RecordReference(record_id=artifact.artifact_id,revision=package.revision,record_sha256=artifact.fingerprint())))
        try:
            artifacts = [ArtifactCandidate(artifact_id=identity, relative_path=path, record=reference, media_type=media,
                content_sha256=hashlib.sha256(payloads[identity]).hexdigest(), byte_count=len(payloads[identity]),
                profile=outcome.produced_profile, context=self.context) for identity,path,media,reference in metadata]
            report = self.store.read_report(self.request.instruction.run_id)
            publication = PublicationRequest(publication_id=f"attempt-{self.request.instruction.attempt}-evaluation-{self.evaluation}",
                run=self.manifest.as_reference(), context=self.context, event_head_sha256=report.event_head_sha256,
                owner_id="wi_plan", owner_publication_decision=decision, output_scope=outcome, artifacts=artifacts)
            receipt = self.store.publish(publication,payloads)
            return result.validated_replace(output_scope=outcome.validated_replace(publication="complete"), publication=receipt)
        except (OSError, ValueError) as exc:
            issue = _issue("publication_failed", "wi_run_records", "publication", str(exc))
            failed = outcome.validated_replace(publication="failed", requested_completion="incomplete", command_outcome="failed")
            result = result.validated_replace(output_scope=failed, issues=(*result.issues,issue), termination="publication_failed")
            self._event("wi_plan", "publication", "run_outcome", output_scope=failed, related_records=[result.as_reference()])
            return result


def _restore_publication(request: WorkflowRequest, continuation: Continuation | None, invocation: str) -> WorkflowResult | None:
    """An exact completed invocation is read, never dispatched a second time."""
    evaluation = continuation.previous.evaluation + 1 if continuation else 0
    root = Path(request.instruction.output.destination)
    publications = root / "runs" / request.instruction.run_id / "publications"
    if not publications.exists(): return None
    for directory in sorted(publications.glob(f"attempt-*-evaluation-{evaluation}")):
        store = RunStore(root)
        receipt = store.read_publication(request.instruction.run_id, directory.name)
        saved = WorkflowResult.model_validate_json((directory / "artifacts" / "09_assembly_planning.json").read_bytes())
        if saved.invocation_sha256 != invocation:
            raise ValueError("Run/evaluation identity already belongs to a different invocation")
        store.read_report(request.instruction.run_id).current_context.assert_current(saved.context)
        _, issues = _source_data(saved.request)
        if any(i.blocking for i in issues):
            raise ValueError("Published result is historical; changed/unavailable sources require an explicit revision")
        return saved.validated_replace(output_scope=saved.output_scope.validated_replace(publication="complete"), publication=receipt)
    return None


def plan_instructions(
    reconstructed: WorkflowRequest | dict | None = None,
    planning_input: WorkflowRequest | dict | None = None,
    transition_validator=None,
    *, services: WorkflowServices | None = None, control: RunControl | None = None,
    continuation: Continuation | dict | None = None,
) -> WorkflowResult:
    """Run the exact **Work-instruction workflow** bubble.

    Preferred: ``plan_instructions(WorkflowRequest(...), services=...)``.
    Compatibility: ``plan_instructions(parser_rows, WorkflowRequest(...))``
    explicitly maps prepared BOM data in cad_bom mode. Unversioned planning
    configurations are rejected instead of guessing their meaning. Register
    supplied-candidate validation under wi_execution; a legacy bare callback
    cannot substitute for the complete evidence-producing owner contract.
    """
    if transition_validator is not None:
        raise ValueError("Register transition validation with Action validation coordinator (wi_execution) in WorkflowServices")
    if planning_input is None:
        request = WorkflowRequest.model_validate(reconstructed)
        prepared = None
    else:
        request = WorkflowRequest.model_validate(planning_input)
        prepared = reconstructed
        if prepared is not None and not isinstance(prepared, dict):
            raise ValueError("Prepared BOM input must be the explicit source_sha256/rows mapping")
    continuation = Continuation.model_validate(continuation) if continuation is not None else None
    if continuation:
        expected = continuation.revised_request or continuation.previous.request
        if request != expected:
            raise ValueError("Continuation request differs from its declared current/revised request")
        if continuation.revised_request is None and not continuation.answers and continuation.resume is None:
            raise ValueError("Continuation requires answers, an explicit revision or an owner checkpoint")
        if continuation.revised_request and continuation.previous.revision_count >= request.max_revisions:
            raise ValueError("Request revision limit reached")
        previous = continuation.previous
        old_store = RunStore(previous.request.instruction.output.destination)
        old_report = old_store.read_report(previous.request.instruction.run_id)
        if previous.publication:
            receipt = old_store.read_publication(previous.request.instruction.run_id,previous.publication.publication_id)
            path = Path(previous.request.instruction.output.destination)/"runs"/previous.request.instruction.run_id/"publications"/receipt.publication_id/"artifacts"/"09_assembly_planning.json"
            saved = WorkflowResult.model_validate_json(path.read_bytes())
            saved = saved.validated_replace(output_scope=saved.output_scope.validated_replace(publication="complete"),publication=receipt)
            if previous.fingerprint() != saved.fingerprint():
                raise ValueError("Continuation previous result differs from its committed record")
        elif not any(previous.as_reference() in e.event.related_records and e.event.kind=="run_outcome" for e in old_report.events):
            raise ValueError("Continuation previous result is not a recorded workflow outcome")
    services = services or WorkflowServices()
    if prepared is not None:
        if request.instruction.mode_inputs.mode != "cad_bom":
            raise ValueError("The legacy prepared BOM bridge requires explicit cad_bom mode")
        if "parse" in services.owners:
            raise ValueError("Choose prepared BOM adaptation or a raw BOM parser owner, not both")
        source = next(s for s in request.instruction.inputs.sources if s.source_id == request.instruction.mode_inputs.bom_source_id)
        adapted = adapt_prepared_bom(prepared, source, request.quantity_bases)
        def prepared_owner(invocation):
            call = invocation.call
            return OwnerResponse(OwnerResult(record_id=f"prepared:{call.record_id}", revision="1", owner_id="parse",
                operation=call.operation, call=call.as_reference(), context=call.context,
                outcome="needs_information" if adapted.issues else "succeeded", bom=adapted, findings=adapted.issues))
        services = WorkflowServices({**services.owners,"parse":OwnerBinding("prepared-bom-adapter-1",prepared_owner)})
    invocation = hashlib.sha256(canonical_json_bytes({"implementation":IMPLEMENTATION,"request":request.model_dump(mode="json"),
        "prepared":prepared, "continuation":continuation.model_dump(mode="json") if continuation else None,
        "owners":{k:v.implementation_revision for k,v in sorted(services.owners.items())}})).hexdigest()
    if request.publish:
        restored = _restore_publication(request,continuation,invocation)
        if restored: return restored
    engine = _Workflow(request, services, control or RunControl(), continuation, invocation)
    engine.start()
    if engine.continue_request():
        engine.pipeline()
    return engine.finish()


EXIT_CODES = {"succeeded":0,"invalid_input":2,"needs_information":3,"failed":4,"budget_limited":5,"cancelled":130}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Work-instruction workflow — single instruction-run entry point")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--request", help="Versioned WorkflowRequest JSON")
    source.add_argument("--planning-inputs", help="Versioned WorkflowRequest JSON for the prepared BOM bridge")
    parser.add_argument("--processes", help="Prepared BOM source_sha256/rows JSON; no manufacturing workflow is invoked")
    parser.add_argument("--output", help="Override the output directory before request fingerprinting")
    args = parser.parse_args(argv)
    try:
        if args.processes and not args.planning_inputs:
            raise ValueError("--processes requires --planning-inputs")
        data = json.loads(Path(args.request or args.planning_inputs).read_text(encoding="utf-8-sig"))
        if args.output:
            data["instruction"]["output"]["destination"] = str(Path(args.output).absolute())
        request = WorkflowRequest.model_validate(data)
        prepared = json.loads(Path(args.processes).read_text(encoding="utf-8-sig")) if args.processes else None
        result = plan_instructions(prepared,request) if args.planning_inputs else plan_instructions(request)
    except (OSError, RunRecordError) as exc:
        print(json.dumps({"schema_version":VERSION,"bubble":"Work-instruction workflow","command_outcome":"failed",
            "error":str(exc)},ensure_ascii=False))
        return 4
    except (ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"schema_version":VERSION,"bubble":"Work-instruction workflow","command_outcome":"invalid_input",
            "error":str(exc)},ensure_ascii=False))
        return 2
    print(json.dumps({"bubble":"Work-instruction workflow","run_id":result.request.instruction.run_id,
        "output_scope":result.output_scope.model_dump(mode="json"),"termination":result.termination,
        "issues":[i.model_dump(mode="json") for i in result.issues]},ensure_ascii=False))
    return EXIT_CODES[result.output_scope.command_outcome]


WorkflowResult.model_rebuild()

if __name__ == "__main__":
    raise SystemExit(main())
