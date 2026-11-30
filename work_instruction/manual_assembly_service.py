"""Manual worksheet edit service (wi_manual_service).

Stateless request boundary and atomic in-memory edits. Graph semantics, recipe
conversion, instruction runs and worksheet persistence retain their own owners.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import importlib
import json
from pathlib import Path
import sys
from time import monotonic_ns
from typing import Annotated, Callable, Literal, Self
from uuid import uuid4

from pydantic import Field, StrictBool, StrictInt, StrictStr, model_validator

from run_records import ArtifactCandidate, PublicationReceipt, PublicationRequest, RunDiagnostic, RunEvent, RunManifest, RunStore, StorageID
from . import plan
from .assembly_contracts import (ContractContext, InputSnapshot, OutputScope, RecipeHandoff,
    RecordReference, SettingsDependency, SourceBinding, VersionedRecord)
from .contract_core import ContractModel, Identifier, Text, canonical_json_bytes
from .planning_settings import ConsumerRequirements, SettingsRequest, SettingsSnapshot, resolve_settings

VERSION = "manual-worksheet-service/1"
IMPLEMENTATION = "wi-manual-service-2"
NAMES = {"wi_manual_graph": "Manual assembly graph validator", "wi_manual_adapter": "Manual worksheet to recipe"}
Outcome = Literal["succeeded", "needs_information", "invalid_input", "conflict", "failed", "cancelled", "budget_limited"]
EXIT_CODES = {"succeeded": 0, "failed": 1, "invalid_input": 2, "needs_information": 3, "budget_limited": 4, "conflict": 6, "cancelled": 130}


class CommandRunError(RuntimeError):
    """Reporting storage failed after preflight; never an invalid request."""


def _json(value):
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = item
        return result
    def invalid(value):
        raise ValueError(f"Non-finite JSON value: {value}")
    return json.loads(value, object_pairs_hook=pairs, parse_constant=invalid)


class ServiceRecord(VersionedRecord):
    schema_version: Literal["manual-worksheet-service/1"] = VERSION


class WorksheetSnapshot(ServiceRecord):
    """Versioned envelope around the graph owner's format, not a new graph schema."""
    assembly_id: Identifier
    assembly_revision: Text
    inputs: InputSnapshot
    graph_schema: Text
    graph_json: Text
    authored_by: Identifier
    previous_snapshot: RecordReference | None = None
    edit_request: RecordReference | None = None
    validation_scope: Literal["unassessed"] = "unassessed"
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def document(self) -> Self:
        parsed = _json(self.graph_json)
        if not isinstance(parsed, dict) or canonical_json_bytes(parsed).decode() != self.graph_json:
            raise ValueError("Worksheet graph must be a canonical JSON object in its declared owner schema")
        if (self.previous_snapshot is None) != (self.edit_request is None):
            raise ValueError("An edited snapshot must retain both its parent and exact edit request")
        if self.previous_snapshot and (self.previous_snapshot.record_id != self.record_id or self.previous_snapshot.revision == self.revision):
            raise ValueError("Edited snapshots keep worksheet identity and require a new revision")
        return self


class WorksheetEdit(ContractModel):
    operation: Literal["add", "replace", "remove"]
    path: Annotated[tuple[StrictStr | StrictInt, ...], Field(min_length=1)]
    value_json: Text | None = None

    @model_validator(mode="after")
    def value(self) -> Self:
        if self.operation == "remove":
            if self.value_json is not None:
                raise ValueError("Remove has no value")
        elif self.value_json is None:
            raise ValueError("Add/replace require an explicit JSON value, including null")
        else:
            parsed = _json(self.value_json)
            if canonical_json_bytes(parsed).decode() != self.value_json:
                raise ValueError("Edit value must use canonical JSON")
        if any(isinstance(p, int) and p < 0 for p in self.path):
            raise ValueError("Negative list indices are not supported")
        return self


class ManualRequest(ServiceRecord):
    operation: Literal["validate", "edit", "compile", "generate"]
    snapshot: WorksheetSnapshot
    expected_snapshot: RecordReference
    settings: SettingsRequest = Field(default_factory=lambda: SettingsRequest(consumers=[
        ConsumerRequirements(consumer_id="wi_plan"), ConsumerRequirements(consumer_id="wi_run_records")]))
    edits: tuple[WorksheetEdit, ...] = ()
    new_revision: Text | None = None
    authored_by: Identifier | None = None
    bom: plan.BomPreparation | None = None
    generation: plan.WorkflowRequest | None = None

    @model_validator(mode="after")
    def operation_fields(self) -> Self:
        if self.operation == "edit":
            if not self.edits or self.new_revision is None or self.authored_by is None:
                raise ValueError("Edit requires an explicit batch, new revision and author")
            if self.new_revision == self.snapshot.revision:
                raise ValueError("An edit requires a new snapshot revision")
        elif self.edits or self.new_revision is not None or self.authored_by is not None:
            raise ValueError("Only edit accepts edit fields")
        if (self.operation == "generate") != (self.generation is not None):
            raise ValueError("Generate requires an explicit Work-instruction workflow request")
        if self.bom:
            sources = {s.source_id: s for s in self.snapshot.inputs.sources}
            source = sources.get(self.bom.source.source_id)
            if source is None or self.bom != plan.adapt_prepared_bom(_json(self.bom.original_json), source, self.bom.bases):
                raise ValueError("Prepared BOM differs from its original source/quantity declarations")
        if "wi_run_records" not in {c.consumer_id for c in self.settings.consumers}:
            raise ValueError("Declare settings consumer wi_run_records")
        return self


def _edited(request):
    """Apply only document addressing rules; graph validation belongs to its owner."""
    document = _json(request.snapshot.graph_json)
    for edit in request.edits:
        parent = document
        for segment in edit.path[:-1]:
            if isinstance(parent, dict) and isinstance(segment, str) and segment in parent:
                parent = parent[segment]
            elif isinstance(parent, list) and type(segment) is int and segment < len(parent):
                parent = parent[segment]
            else:
                raise ValueError(f"Edit path does not exist: {edit.path}")
        key = edit.path[-1]
        value = _json(edit.value_json) if edit.value_json is not None else None
        if isinstance(parent, dict) and isinstance(key, str):
            if (edit.operation == "add") == (key in parent):
                raise ValueError("Add requires a new member; replace/remove require an existing member")
            if edit.operation == "remove": del parent[key]
            else: parent[key] = value
        elif isinstance(parent, list) and type(key) is int:
            if key > len(parent) or (key == len(parent) and edit.operation != "add"):
                raise ValueError("List edit index is outside the current list")
            if edit.operation == "add": parent.insert(key, value)
            elif edit.operation == "remove": parent.pop(key)
            else: parent[key] = value
        else:
            raise ValueError("Edit path requires an object key or list index of the matching type")
    return request.snapshot.validated_replace(revision=request.new_revision, authored_by=request.authored_by,
        graph_json=canonical_json_bytes(document).decode(), previous_snapshot=request.snapshot.as_reference(), edit_request=request.as_reference())


def _context(request, settings):
    snapshot = request.snapshot
    return ContractContext(assembly_id=snapshot.assembly_id, assembly_revision=snapshot.assembly_revision,
        request=request.as_reference(), sources=[SourceBinding(source_id=s.source_id, revision=s.revision, content_sha256=s.content_sha256)
            for s in snapshot.inputs.sources if s.content_sha256 is not None],
        settings=[SettingsDependency(consumer_id=c.consumer_id, snapshot_sha256=settings.fingerprint(),
            relevant_settings_sha256=settings.for_consumer(c.consumer_id).relevant_fingerprint()) for c in request.settings.consumers],
        dependencies=[snapshot.as_reference()])


class ManualOwnerCall(ServiceRecord):
    owner_id: Literal["wi_manual_graph", "wi_manual_adapter"]
    implementation_revision: Text
    request: RecordReference
    context: ContractContext
    settings: SettingsSnapshot
    snapshot: WorksheetSnapshot
    bom: plan.BomPreparation | None
    structural_report: RecordReference | None = None


class ManualOwnerReport(ServiceRecord):
    owner_id: Literal["wi_manual_graph", "wi_manual_adapter"]
    call: RecordReference
    context: ContractContext
    snapshot: RecordReference
    status: Literal["valid", "incomplete", "invalid"]
    recipe: RecipeHandoff | None = None
    issues: tuple[plan.WorkflowIssue, ...] = ()
    validation_scope: Literal["unassessed"] = "unassessed"
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def owner_scope(self) -> Self:
        if self.status != "valid" and not self.issues:
            raise ValueError("Incomplete/invalid reports require owner diagnostics")
        if self.status == "valid" and any(i.blocking for i in self.issues):
            raise ValueError("A valid report cannot conceal blocking findings")
        if any(i.owner_id != self.owner_id for i in self.issues):
            raise ValueError("Retain original diagnostic ownership")
        if self.owner_id == "wi_manual_graph" and self.recipe is not None:
            raise ValueError("Graph validation does not own recipe conversion")
        if self.owner_id == "wi_manual_adapter" and self.status == "valid" and self.recipe is None:
            raise ValueError("Successful conversion requires the canonical recipe handoff")
        if self.recipe:
            recipe = self.recipe.recipe
            recipe.context.assert_current(self.context)
            if recipe.origin != "manual_worksheet" or recipe.origin_record != self.snapshot:
                raise ValueError("Recipe must retain exact manual worksheet authorship")
            if self.status == "valid" and recipe.status != "ready_for_rendering":
                raise ValueError("Blocked recipe cannot be reported as valid conversion")
        return self


@dataclass(frozen=True)
class ManualOwnerBinding:
    implementation_revision: str
    invoke: Callable[[ManualOwnerCall], ManualOwnerReport]


@dataclass(frozen=True)
class ManualServices:
    graph: ManualOwnerBinding | None = None
    compiler: ManualOwnerBinding | None = None
    workflow: plan.WorkflowServices = field(default_factory=plan.WorkflowServices)


def checked_workflow_request(snapshot, request):
    """Check the exact saved worksheet before the single workflow reads it."""
    request = plan.WorkflowRequest.model_validate(request)
    instruction = request.instruction
    mode = instruction.mode_inputs
    if (mode.mode != "manual_worksheet" or mode.authored_record != snapshot.as_reference()
            or instruction.assembly_id != snapshot.assembly_id or instruction.assembly_revision != snapshot.assembly_revision):
        raise ValueError("Generation must refer to this exact manual worksheet and assembly")
    sources = {s.source_id: s for s in instruction.inputs.sources}
    if any(sources.get(s.source_id) != s for s in snapshot.inputs.sources):
        raise ValueError("Generation changed worksheet source provenance")
    if (instruction.inputs.bom_rows != snapshot.inputs.bom_rows or instruction.inputs.occurrences != snapshot.inputs.occurrences
            or instruction.inputs.mappings != snapshot.inputs.mappings):
        raise ValueError("Generation changed the source occurrence/quantity/mapping registry")
    source = sources[mode.authored_source_id]
    if not Path(source.location).is_absolute():
        raise ValueError("Generation requires an absolute saved worksheet path")
    data = Path(source.location).read_bytes()
    if (source.availability != "available" or hashlib.sha256(data).hexdigest() != source.content_sha256
            or WorksheetSnapshot.model_validate(_json(data)) != snapshot):
        raise ValueError("Generation requires the exact saved worksheet bytes and declared source hash")
    return request


def _worksheet_workflow_services(snapshot, services):
    """Guard the converter handoff before the existing workflow can consume it."""
    binding = services.owners.get("wi_manual_adapter")
    if binding is None:
        return services
    expected = snapshot.as_reference()
    def checked(response):
        if response is not None and response.result.recipe is not None:
            recipe = response.result.recipe.recipe
            if recipe.origin != "manual_worksheet" or recipe.origin_record != expected:
                raise ValueError("Generated recipe must retain exact manual worksheet authorship")
        return response
    def run(invocation):
        return checked(binding.run(invocation))
    def reuse(previous, call):
        return checked(binding.approve_reuse(previous, call))
    owners = dict(services.owners)
    owners["wi_manual_adapter"] = replace(binding,
        implementation_revision=f"{binding.implementation_revision}|{IMPLEMENTATION}:worksheet-origin",
        run=run, approve_reuse=reuse if binding.approve_reuse is not None else None)
    return plan.WorkflowServices(owners)


class ManualResult(ServiceRecord):
    request: ManualRequest
    context: ContractContext
    settings: SettingsSnapshot
    outcome: Outcome
    proposed_snapshot: WorksheetSnapshot | None = None
    edit_accepted: StrictBool = False
    calls: tuple[ManualOwnerCall, ...] = ()
    reports: tuple[ManualOwnerReport, ...] = ()
    workflow: plan.WorkflowResult | None = None
    issues: tuple[plan.WorkflowIssue, ...] = ()
    persistence: Literal["not_committed_to_worksheet_store"] = "not_committed_to_worksheet_store"
    validation_scope: Literal["unassessed"] = "unassessed"
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def bindings(self) -> Self:
        if self.settings != resolve_settings(self.request.settings):
            raise ValueError("Manual result settings differ from request")
        self.context.assert_current(_context(self.request, self.settings))
        if self.proposed_snapshot is not None and (self.request.operation != "edit" or self.proposed_snapshot != _edited(self.request)):
            raise ValueError("Proposed snapshot differs from the exact atomic edit batch")
        if len(self.reports) > len(self.calls) or len(self.calls) > 2:
            raise ValueError("Invalid owner call/report sequence")
        for index, call in enumerate(self.calls):
            call.context.assert_current(self.context)
            if (call.request != self.request.as_reference() or call.settings != self.settings or call.bom != self.request.bom
                    or call.snapshot != (self.proposed_snapshot or self.request.snapshot)
                    or call.owner_id != ("wi_manual_graph" if index == 0 else "wi_manual_adapter")):
                raise ValueError("Owner call changed its exact request/settings/worksheet/BOM inputs")
            if index == 0 and call.structural_report is not None:
                raise ValueError("Graph validation cannot reuse an unrelated structural report")
            if index == 1 and (self.request.operation != "compile" or not self.reports or self.reports[0].status != "valid"
                    or call.structural_report != self.reports[0].as_reference()):
                raise ValueError("Conversion requires the current valid graph report")
        for call, report in zip(self.calls, self.reports):
            report.context.assert_current(self.context)
            if report.call != call.as_reference() or report.snapshot != call.snapshot.as_reference() or report.owner_id != call.owner_id:
                raise ValueError("Owner report is stale or belongs to another worksheet/call")
        if self.edit_accepted and (self.proposed_snapshot is None or len(self.reports) != 1 or self.reports[0].status == "invalid"
                or self.outcome not in {"succeeded", "needs_information"}):
            raise ValueError("Atomic edits require an accepting current graph report")
        if self.request.expected_snapshot != self.request.snapshot.as_reference():
            if self.outcome != "conflict" or self.proposed_snapshot or self.calls or self.workflow or self.edit_accepted:
                raise ValueError("A version conflict must stop before edits or owner execution")
        elif self.outcome == "conflict":
            raise ValueError("No supplied snapshot conflict exists")
        if self.workflow:
            if self.request.operation != "generate" or self.workflow.request != self.request.generation or self.calls:
                raise ValueError("Generation must retain the exact single-workflow result")
            if self.outcome not in {"failed", "cancelled"} and self.outcome != self.workflow.output_scope.command_outcome:
                raise ValueError("Generation outcome differs from the workflow owner")
        if self.reports and self.outcome not in {"failed", "cancelled"}:
            expected = {"valid": "succeeded", "incomplete": "needs_information", "invalid": "invalid_input"}[self.reports[-1].status]
            if self.request.operation == "compile" and len(self.reports) == 1 and expected == "succeeded":
                expected = "needs_information"
            if self.outcome != expected:
                raise ValueError("Service outcome differs from the actual owner assessment")
            if self.request.operation == "edit" and self.edit_accepted != (self.reports[0].status != "invalid"):
                raise ValueError("Edit acceptance differs from its graph assessment")
        if self.outcome == "succeeded" and not self.workflow:
            required = 2 if self.request.operation == "compile" else 1
            if len(self.reports) != required or any(r.status != "valid" for r in self.reports):
                raise ValueError("Success requires all actual owner reports")
            if self.request.operation == "edit" and not self.edit_accepted:
                raise ValueError("Successful edit must return the accepted snapshot")
        return self

    @property
    def snapshot(self):
        return self.proposed_snapshot if self.edit_accepted else self.request.snapshot

    @property
    def recipe(self):
        return next((r.recipe for r in reversed(self.reports) if r.recipe is not None), None)


def _issue(code, message, owner="wi_manual_service"):
    return plan.WorkflowIssue(code=code, message=message, owner_id=owner, stage="manual_request")


def execute(request: ManualRequest | dict, *, services: ManualServices | None = None) -> ManualResult:
    request = ManualRequest.model_validate(request)
    settings = resolve_settings(request.settings)
    context = _context(request, settings)
    services = services or ManualServices()
    calls, reports, issues = [], [], []
    proposed, accepted, workflow = None, False, None
    outcome = "needs_information"
    def invoke(owner, binding, snapshot):
        if binding is None:
            issues.append(_issue("owner_unavailable", f"{NAMES[owner]} has no configured implementation", owner))
            return None
        call = ManualOwnerCall(record_id=f"{request.record_id}:{owner}", revision="1", owner_id=owner,
            implementation_revision=binding.implementation_revision, request=request.as_reference(), context=context,
            settings=settings, snapshot=snapshot, bom=request.bom,
            structural_report=reports[0].as_reference() if owner == "wi_manual_adapter" else None)
        calls.append(call)
        report = ManualOwnerReport.model_validate(binding.invoke(call))
        report.context.assert_current(context)
        if report.call != call.as_reference() or report.owner_id != owner or report.snapshot != snapshot.as_reference():
            raise ValueError("Owner report does not bind the current call and worksheet")
        reports.append(report)
        issues.extend(report.issues)
        return report
    if request.expected_snapshot != request.snapshot.as_reference():
        outcome = "conflict"
        issues.append(_issue("snapshot_conflict", "Expected identity/revision/hash differs from the supplied snapshot; no edit applied"))
    elif any(settings.for_consumer(c.consumer_id).issues for c in request.settings.consumers):
        issues.append(_issue("unresolved_settings", "Resolve declared settings requirements before invoking owners"))
    else:
        try:
            if request.operation == "generate":
                generation = checked_workflow_request(request.snapshot, request.generation)
                if generation.settings != request.settings:
                    raise ValueError("Generation must use the explicitly supplied settings request")
                workflow = plan.plan_instructions(generation, services=_worksheet_workflow_services(request.snapshot, services.workflow))
                outcome = workflow.output_scope.command_outcome
            else:
                if request.operation == "edit":
                    try:
                        proposed = _edited(request)
                    except ValueError as exc:
                        issues.append(_issue("invalid_edit", str(exc)))
                        outcome = "invalid_input"
                if request.operation != "edit" or proposed is not None:
                    report = invoke("wi_manual_graph", services.graph, proposed or request.snapshot)
                    if report:
                        outcome = {"valid": "succeeded", "incomplete": "needs_information", "invalid": "invalid_input"}[report.status]
                        accepted = request.operation == "edit" and report.status != "invalid"
                        if request.operation == "compile" and report.status == "valid":
                            report = invoke("wi_manual_adapter", services.compiler, request.snapshot)
                            outcome = {"valid": "succeeded", "incomplete": "needs_information", "invalid": "invalid_input"}[report.status] if report else "needs_information"
        except (Exception, KeyboardInterrupt) as exc:
            outcome = "cancelled" if isinstance(exc, KeyboardInterrupt) else "failed"
            accepted = False
            issues.append(_issue("owner_failure", f"{type(exc).__name__}: {exc}"))
    return ManualResult(record_id=f"{request.record_id}:result", revision="1", request=request, context=context,
        settings=settings, outcome=outcome, proposed_snapshot=proposed, edit_accepted=accepted, calls=calls, reports=reports,
        workflow=workflow, issues=issues)


def schemas():
    return {cls.__name__: cls.model_json_schema() for cls in (WorksheetSnapshot, WorksheetEdit, ManualRequest, ManualOwnerCall, ManualOwnerReport, ManualResult)}


def handle_json(document: str, *, services=None) -> dict:
    """Transport-neutral schema/validate/edit/compile/generate request boundary."""
    try:
        value = _json(document)
        if value == {"operation": "schema"}:
            return {"schema_version": VERSION, "schemas": schemas(), "release_authorized": False}
        return execute(ManualRequest.model_validate(value), services=services).model_dump(mode="json")
    except (ValueError, TypeError) as exc:
        return {"schema_version": VERSION, "outcome": "invalid_input", "message": str(exc), "release_authorized": False}


class CommandDelivery(ContractModel):
    result: ManualResult
    manifest: RunManifest
    output_scope: OutputScope
    receipt: PublicationReceipt | None = None
    publication_error: Text | None = None

    @model_validator(mode="after")
    def bindings(self) -> Self:
        self.manifest.context.assert_current(self.result.context)
        scope = self.output_scope
        if (scope.request != self.result.context.request or scope.gate_report != self.result.as_reference()
                or scope.requested_profile != "diagnostic" or scope.produced_profile != "diagnostic"
                or scope.engineering_completeness != "unassessed" or scope.validation_scope != "unassessed"
                or scope.coverage != "not_checked" or scope.search_quality != "not_run" or scope.review != "pending"):
            raise ValueError("Service publication must preserve its diagnostic result and scope")
        if scope.publication != "failed" and scope.command_outcome != ("invalid_input" if self.result.outcome == "conflict" else self.result.outcome):
            raise ValueError("Command outcome differs from service result")
        if (scope.publication == "complete") != (self.receipt is not None):
            raise ValueError("Complete delivery requires the shared publication receipt")
        if self.receipt and (self.receipt.run != self.manifest.as_reference() or self.receipt.requested_completion != scope.requested_completion):
            raise ValueError("Publication receipt belongs to another run or outcome")
        return self

    @property
    def exit_code(self):
        if self.output_scope.publication == "failed":
            return 130 if self.output_scope.command_outcome == "cancelled" else 5
        return EXIT_CODES[self.result.outcome]


def run_command(request_path, output, run_id: StorageID, *, services=None):
    """Publish service diagnostics; never use the reporter as a worksheet store."""
    path = Path(request_path).resolve(strict=True)
    captured = path.read_bytes()
    request = ManualRequest.model_validate(_json(captured))
    root = Path(output).resolve()
    paths = [path, *(Path(s.location).resolve() for s in request.snapshot.inputs.sources if Path(s.location).is_absolute())]
    if request.generation:
        paths.extend(Path(s.location).resolve() for s in request.generation.instruction.inputs.sources if Path(s.location).is_absolute())
        generation_root = Path(request.generation.instruction.output.destination).resolve()
        if root == generation_root or root.is_relative_to(generation_root) or generation_root.is_relative_to(root):
            raise ValueError("Service reporting and instruction-generation output directories must be separate")
    if any(root == p or root.is_relative_to(p) or p.is_relative_to(root) for p in paths):
        raise ValueError("Service output must not overlap any request/source path")
    settings = resolve_settings(request.settings)
    context = _context(request, settings)
    manifest = RunManifest(run_id=run_id, invocation_id=uuid4().hex, created_at=datetime.now(timezone.utc), context=context,
        effective_settings=plan.record_reference(settings, "effective-settings", settings.schema_version), code_revision=IMPLEMENTATION,
        schema_versions=[dict(component="manual_service", version=VERSION)], input_paths=list(dict.fromkeys(str(p) for p in paths)), requested_profile="diagnostic")
    store = RunStore(root)
    if (root / "runs").exists() and any(p.name.casefold() == run_id.casefold() for p in (root / "runs").iterdir()):
        raise ValueError("Service run ID already exists; no overwrite or implicit replay")
    try:
        store.create_run(manifest)
    except OSError as exc:
        raise CommandRunError(f"Could not create service run: {exc}") from exc
    count = 0
    started = monotonic_ns()
    def event(kind, **fields):
        nonlocal count
        count += 1
        return store.append_event(RunEvent(event_id=f"manual:{manifest.invocation_id}:{count}", run_id=run_id, owner_id="wi_manual_service",
            stage_id="manual_request", attempt_id=manifest.invocation_id, timestamp=datetime.now(timezone.utc),
            clock_session_id=manifest.invocation_id, elapsed_ns=monotonic_ns() - started, context=context, kind=kind,
            message="Manual worksheet edit service", **fields), expected_manifest=manifest.as_reference())
    try:
        event("stage_started", related_records=[request.as_reference()])
    except (OSError, ValueError) as exc:
        raise CommandRunError(f"Could not record service run: {exc}") from exc
    try:
        configured = (services(request) if callable(services) else services) if request.expected_snapshot == request.snapshot.as_reference() else None
        if configured is not None and not isinstance(configured, ManualServices):
            raise ValueError("Service factory must return ManualServices")
        result = execute(request, services=configured)
    except (Exception, KeyboardInterrupt) as exc:
        result = ManualResult(record_id=f"{request.record_id}:result", revision="1", request=request, context=context, settings=settings,
            outcome="conflict" if request.expected_snapshot != request.snapshot.as_reference() else "cancelled" if isinstance(exc, KeyboardInterrupt) else "failed",
            issues=[_issue("service_failure", f"{type(exc).__name__}: {exc}")])
    if result.outcome != "conflict":
        try:
            unchanged = path.read_bytes() == captured
        except OSError:
            unchanged = False
        except KeyboardInterrupt:
            unchanged = None
            result = result.validated_replace(outcome="cancelled", edit_accepted=False,
                issues=(*result.issues, _issue("request_verification_cancelled",
                    "Final request verification was cancelled; retained work describes captured input and does not accept an edit")))
        if unchanged is False:
            result = result.validated_replace(outcome="failed", edit_accepted=False,
                issues=(*result.issues, _issue("request_changed", "Request file changed during execution; retained work describes captured input")))
    outcome = "invalid_input" if result.outcome == "conflict" else result.outcome
    scope = OutputScope(request=context.request, requested_profile="diagnostic", produced_profile="diagnostic",
        requested_completion="complete" if outcome == "succeeded" else "incomplete", command_outcome=outcome,
        engineering_completeness="unassessed", validation_scope="unassessed", search_quality="not_run", coverage="not_checked",
        document_integrity="passed", review="pending", publication="pending", gate_report=result.as_reference())
    publication = None
    finished = False
    try:
        payload = result.model_dump_json(indent=2).encode()
        artifacts = [ArtifactCandidate(artifact_id="manual-result", relative_path="manual_worksheet_result.json", record=result.as_reference(),
            media_type="application/json", content_sha256=hashlib.sha256(payload).hexdigest(), byte_count=len(payload), profile="diagnostic", context=context)]
        if result.issues:
            event("diagnostic", diagnostics=[RunDiagnostic(code=i.code, severity="error" if i.blocking else "information", message=i.message,
                affected=[dict(kind="assembly", target_id=context.assembly_id)], sources=[result.as_reference()], scope=i.owner_id,
                recovery="Resolve the reported owner/request issue; retry with an explicit new service run ID") for i in result.issues])
        finished = True
        event("stage_finished", outcome=outcome, related_records=[result.as_reference()])
        head = event("run_outcome", output_scope=scope, related_records=[result.as_reference()])
        publication = PublicationRequest(publication_id="manual-result", run=manifest.as_reference(), context=context,
            event_head_sha256=head.fingerprint(), owner_id="wi_manual_service", owner_publication_decision=result.as_reference(),
            output_scope=scope, artifacts=artifacts)
        receipt = store.publish(publication, {"manual-result": payload})
    except (Exception, KeyboardInterrupt) as exc:
        receipt = None
        if publication:
            try:
                committed = store.read_publication(run_id, publication.publication_id)
                if committed.request_sha256 == publication.fingerprint() and committed.run == manifest.as_reference(): receipt = committed
            except (Exception, KeyboardInterrupt):
                pass
        if receipt is None:
            scope = scope.validated_replace(publication="failed", requested_completion="incomplete",
                command_outcome="cancelled" if isinstance(exc, KeyboardInterrupt) or outcome == "cancelled" else "failed")
            error = f"{type(exc).__name__}: {exc}"
            try:
                if not finished: event("stage_finished", outcome=scope.command_outcome, related_records=[result.as_reference()])
                event("run_outcome", output_scope=scope, related_records=[result.as_reference()])
            except (Exception, KeyboardInterrupt) as journal_error:
                error += f"; final journal status not confirmed: {journal_error}"
            return CommandDelivery(result=result, manifest=manifest, output_scope=scope, publication_error=error)
    return CommandDelivery(result=result, manifest=manifest, output_scope=scope.validated_replace(publication="complete"), receipt=receipt)


def main(argv=None, *, services=None):
    parser = argparse.ArgumentParser(description="Manual worksheet edit service; diagnostic records are not worksheet persistence or physical approval.")
    parser.add_argument("--schema", action="store_true")
    parser.add_argument("--request")
    parser.add_argument("--output")
    parser.add_argument("--run-id")
    parser.add_argument("--services", help="Explicit trusted module:factory returning ManualServices(request)")
    args = parser.parse_args(argv)
    if args.schema:
        print(json.dumps(schemas()))
        return 0
    if not all((args.request, args.output, args.run_id)):
        parser.error("--request, --output and --run-id are required unless --schema is used")
    try:
        if args.services:
            module, separator, name = args.services.partition(":")
            if services is not None or not separator or not module or not name or "." in name:
                raise ValueError("Supply one explicit module:factory service binding")
            services = getattr(importlib.import_module(module), name)
            if not callable(services): raise ValueError("Service factory must be callable")
        delivery = run_command(args.request, args.output, args.run_id, services=services)
    except KeyboardInterrupt:
        print(json.dumps(dict(outcome="cancelled", release_authorized=False)), file=sys.stderr)
        return 130
    except CommandRunError as exc:
        print(json.dumps(dict(outcome="failed", message=str(exc), release_authorized=False)), file=sys.stderr)
        return 1
    except (ValueError, OSError, ImportError, AttributeError) as exc:
        print(json.dumps(dict(outcome="invalid_input", message=str(exc), release_authorized=False)), file=sys.stderr)
        return 2
    print(delivery.model_dump_json())
    return delivery.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
