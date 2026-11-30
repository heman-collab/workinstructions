"""CAD proposal command (wi_auto_cli): diagnostic invocation and publication."""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import importlib
import json
from pathlib import Path
import sys
from types import MappingProxyType
from typing import Callable, Literal, Self, get_args
from uuid import uuid4

from pydantic import TypeAdapter, model_validator

from run_records import (ArtifactCandidate, PublicationReceipt, PublicationRequest, RunDiagnostic,
    RunEvent, RunManifest, RunStore, StorageID, SCHEMA as RUN_SCHEMA)
from work_instruction import cad_entry as cad, cad_sequence_proposal as proposal, plan
from work_instruction.assembly_contracts import (ArtifactReference, ContractContext, InstructionRequest,
    OutputScope, RecordReference, RequirementRecord, SettingsDependency, SourceBinding, VersionedRecord)
from work_instruction.contract_core import unique
from work_instruction.planning_settings import ConsumerId, SettingsRequest, SettingsSnapshot, resolve_settings

VERSION = "cad-proposal-command/1"
IMPLEMENTATION = "wi-auto-cli-2"
Outcome = Literal["succeeded", "invalid_input", "needs_information", "failed", "cancelled", "budget_limited"]
EXIT_CODES = {"succeeded": 0, "invalid_input": 2, "needs_information": 3, "budget_limited": 4, "failed": 1, "cancelled": 130}


class CommandRunError(RuntimeError):
    """A run-storage failure after input preflight; never invalid-input success."""


class CommandRecord(VersionedRecord):
    schema_version: Literal["cad-proposal-command/1"] = VERSION


class CommandRequest(CommandRecord):
    instruction: InstructionRequest
    settings: SettingsRequest
    cad: cad.CadConfiguration
    quantity_bases: tuple[plan.QuantityBasis, ...] = ()
    evidence: tuple[RecordReference, ...] = ()
    requirements: tuple[RequirementRecord, ...] = ()

    @model_validator(mode="after")
    def diagnostic_scope(self) -> Self:
        i = self.instruction
        if i.mode_inputs.mode != "cad_bom" or i.output.profile != "diagnostic":
            raise ValueError("CAD proposal command accepts cad_bom diagnostic requests only")
        if not Path(i.output.destination).is_absolute():
            raise ValueError("Use an absolute output directory")
        TypeAdapter(StorageID).validate_python(i.run_id)
        allowed = set(cad.stage_scope("diagnostic_proposal", "base", "independent"))
        if "diagnostic_proposal" not in self.cad.stages or not set(self.cad.stages) <= allowed:
            raise ValueError("Request diagnostic_proposal and only its required/optional base and independent-unit preparation")
        consumers = {c.consumer_id for c in self.settings.consumers}
        needed = {"wi_cad_entry", "wi_auto", "wi_run_records"} | {
            cad.STAGES[s].owner for s in self.cad.stages if cad.STAGES[s].owner in get_args(ConsumerId)}
        if not needed <= consumers:
            raise ValueError(f"Declare effective-settings consumers: {sorted(needed - consumers)}")
        if i.settings_input and i.settings_input != plan.record_reference(self.settings, "planning-settings-input", self.settings.schema_version):
            raise ValueError("Instruction settings reference differs from supplied settings")
        unique((e.record_id for e in self.evidence), "command evidence")
        unique((r.requirement_id for r in self.requirements), "command requirements")
        unique((b.source_row_id for b in self.quantity_bases), "quantity basis rows")
        return self


@dataclass(frozen=True)
class CommandServices:
    """Explicit owner capabilities; no implicit kernel, model or geometry adapter."""
    cad: cad.CadServices = field(default_factory=cad.CadServices)
    build_proposal: Callable[[cad.CadInvocation], proposal.ProposalRequest] | None = None
    input_adapter_revision: str | None = None
    motion: proposal.MotionCapability | None = None

    def owners(self):
        if "wi_auto" in self.cad.owners:
            raise ValueError("Supply build_proposal; the command binds the existing diagnostic engine itself")
        if bool(self.build_proposal) != bool(self.input_adapter_revision and self.input_adapter_revision.strip()):
            raise ValueError("A proposal adapter requires its explicit implementation revision")
        bindings = dict(self.cad.owners)
        if self.build_proposal:
            bindings["wi_auto"] = proposal.bind_cad_proposals(self.build_proposal,
                input_adapter_revision=self.input_adapter_revision, motion=self.motion)
        return cad.CadServices(bindings, self.cad.caches)


class CommandDecision(CommandRecord):
    request: RecordReference
    outcome: Outcome
    reports: tuple[RecordReference, ...]
    proposal: RecordReference | None
    issues: tuple[plan.WorkflowIssue, ...]


def _proposal(reports):
    values = [proposal.ProposalResult.model_validate_json(p.data_json)
        for report in reports for stage in report.stages if stage.stage_id == "diagnostic_proposal" and stage.result
        for p in stage.result.payloads if p.owner_schema == proposal.VERSION]
    if len(values) > 1:
        raise ValueError("Ambiguous diagnostic proposal outputs")
    return values[0] if values else None


def _command_context(request, settings, inputs):
    dependencies = (request.as_reference(), request.cad.as_reference(), *request.evidence,
        *(plan.record_reference(a, a.artifact_id) for a in inputs))
    return ContractContext(assembly_id=request.instruction.assembly_id, assembly_revision=request.instruction.assembly_revision,
        request=plan.instruction_reference(request.instruction), sources=[SourceBinding(source_id=s.source_id, revision=s.revision,
            content_sha256=s.content_sha256) for s in request.instruction.inputs.sources],
        settings=[SettingsDependency(consumer_id=c.consumer_id, snapshot_sha256=settings.fingerprint(),
            relevant_settings_sha256=settings.for_consumer(c.consumer_id).relevant_fingerprint()) for c in request.settings.consumers],
        dependencies=dependencies)


class CommandResult(CommandRecord):
    request: CommandRequest
    context: ContractContext
    settings: SettingsSnapshot
    inputs: tuple[ArtifactReference, ...]
    reports: tuple[cad.CadReport, ...]
    proposal: proposal.ProposalResult | None
    decision: CommandDecision
    output_scope: OutputScope
    publication: PublicationReceipt | None = None
    publication_error: str | None = None

    @model_validator(mode="after")
    def bindings(self) -> Self:
        scope = self.output_scope
        if (scope.requested_profile != "diagnostic" or scope.produced_profile != "diagnostic"
                or scope.engineering_completeness != "unassessed" or scope.validation_scope != "unassessed"
                or scope.search_quality != "not_run" or scope.coverage != "not_checked" or scope.review != "pending"):
            raise ValueError("CAD proposal command cannot promote diagnostic output into planning/engineering approval")
        if scope.publication != "failed" and (scope.command_outcome != self.decision.outcome
                or scope.requested_completion != ("complete" if self.decision.outcome == "succeeded" else "incomplete")):
            raise ValueError("Command outcome differs from its decision")
        if self.settings != resolve_settings(self.request.settings):
            raise ValueError("Command changed effective settings")
        self.context.assert_current(_command_context(self.request, self.settings, self.inputs))
        if self.context.request != plan.instruction_reference(self.request.instruction) or self.output_scope.request != self.context.request:
            raise ValueError("Command result belongs to another instruction request")
        for report in self.reports:
            report.context.assert_current(self.context)
            if report.configuration_document != self.request.cad:
                raise ValueError("Command substituted CAD configuration")
        if self.proposal != _proposal(self.reports):
            raise ValueError("Command proposal differs from coordinator output")
        if self.proposal:
            self.proposal.request.context.assert_current(self.context)
            if self.proposal.request.settings != self.settings:
                raise ValueError("Command/proposal settings differ")
        if (self.decision.request != self.request.as_reference()
                or self.decision.reports != tuple(r.as_reference() for r in self.reports)
                or self.decision.proposal != (self.proposal.as_reference() if self.proposal else None)
                or self.output_scope.gate_report != self.decision.as_reference()):
            raise ValueError("Command decision changed its actual inputs/results")
        if self.output_scope.publication == "complete" and self.publication is None:
            raise ValueError("Publication completion requires the reporter receipt")
        if self.publication and (self.publication.run.record_id != self.request.instruction.run_id
                or self.publication.requested_completion != self.output_scope.requested_completion
                or self.output_scope.publication != "complete"):
            raise ValueError("Publication receipt differs from command scope")
        return self

    @property
    def exit_code(self):
        if self.output_scope.publication == "failed":
            return 130 if self.output_scope.command_outcome == "cancelled" else 5
        return EXIT_CODES[self.output_scope.command_outcome]


def render_text(result: CommandResult) -> str:
    p = result.proposal
    lines = ["CAD proposal command - DIAGNOSTIC ONLY", "Not validated or released; manufacturing feasibility is unassessed.",
        f"Command outcome: {result.output_scope.command_outcome}", f"Run: {result.request.instruction.run_id}",
        f"Settings fingerprint: {result.settings.fingerprint()}"]
    if p:
        lines += [f"Diagnostic termination: {p.termination}", p.termination_reason,
            "Proposed unit order: " + (", ".join(p.proposed_order) or "none"),
            "Unresolved core: " + (", ".join(p.unresolved_core) or "none"),
            "Coverage (retained trials only; not exhaustive assembly analysis):", p.coverage_summary.model_dump_json(indent=2),
            "Interface assessment: " + p.interface_assessment,
            "Owner records below are retained without interpreting or approving interface semantics."]
        if not p.request.interface_records:
            lines.append("No connection-owner assessment supplied; interface understanding remains unknown.")
        for record in p.request.interface_records:
            lines += [f"Connection record: {record.record_id} ({record.owner_schema})", record.data_json]
        for finding in p.diagnostics:
            lines += [f"{finding.severity}: {finding.code}: {finding.message}", finding.model_dump_json(indent=2)]
    else:
        lines.append("No diagnostic proposal was produced.")
    lines += [f"{i.owner_id}: {i.code}: {i.message}" for i in result.decision.issues]
    lines.append("Publication completion is established separately by the shared reporter's COMPLETE.json and receipt.")
    return "\n".join(lines) + "\n"


def _artifact_set(result, text):
    payloads = {"proposal-json": result.model_dump_json(indent=2).encode(), "proposal-text": text.encode(),
        "settings": result.settings.model_dump_json(indent=2).encode()}
    metadata = [("proposal-json", "automatic_sequence_proposal.json", "application/json", result.as_reference()),
        ("proposal-text", "automatic_sequence_proposal.txt", "text/plain", RecordReference(record_id="proposal-text", revision="1", record_sha256=hashlib.sha256(payloads["proposal-text"]).hexdigest())),
        ("settings", "effective_settings.json", "application/json", plan.record_reference(result.settings, "effective-settings", result.settings.schema_version))]
    artifacts = [ArtifactCandidate(artifact_id=identity, relative_path=path, record=ref, media_type=media,
        content_sha256=hashlib.sha256(payloads[identity]).hexdigest(), byte_count=len(payloads[identity]), profile="diagnostic", context=result.context)
        for identity, path, media, ref in metadata]
    return payloads, artifacts


def run_command(bom_path: str | Path, config_path: str | Path, *, services: CommandServices | Callable | None = None,
                output: str | Path | None = None, control: plan.RunControl | None = None) -> CommandResult:
    """Invoke only the existing CAD coordinator; publish one immutable diagnostic set.

    Preflight errors raise before creating a run. The CLI reports them as structured
    invalid_input. Configured owner failures/partial results retain their run journal.
    """
    captured = {}
    def capture(location):
        path = Path(location).resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"Expected input file: {path}")
        content = path.read_bytes()
        if path in captured and captured[path] != content:
            raise ValueError("Input changed during preflight")
        captured[path] = content
        return content
    config_bytes, bom_bytes = capture(config_path), capture(bom_path)
    request = CommandRequest.model_validate_json(config_bytes)
    if output is not None:
        request = request.validated_replace(instruction=request.instruction.validated_replace(
            output=request.instruction.output.validated_replace(destination=str(Path(output).resolve()))))
    settings = resolve_settings(request.settings)
    if any(settings.for_consumer(c.consumer_id).issues for c in request.settings.consumers):
        raise ValueError("Resolve required settings/evidence before invoking the command")
    proposal.resolved_policy(settings)  # No invented travel limit or time policy.
    sources = {}
    for source in request.instruction.inputs.sources:
        if source.availability != "available" or not Path(source.location).is_absolute():
            raise ValueError(f"Source {source.source_id} requires available bytes at an absolute path")
        data = capture(source.location)
        if hashlib.sha256(data).hexdigest() != source.content_sha256:
            raise ValueError(f"Source {source.source_id} differs from its declared hash")
        sources[source.source_id] = data
    selected = next(s for s in request.instruction.inputs.sources if s.source_id == request.instruction.mode_inputs.bom_source_id)
    raw = json.loads(bom_bytes)
    if not isinstance(raw, dict):
        raise ValueError("Prepared/reconstructed BOM JSON must be an explicitly supported object")
    if raw.get("schema_version") == "work-instruction-bom-handoff/1":
        bom = plan.BomPreparation.model_validate(raw)
        if bom != plan.adapt_prepared_bom(json.loads(bom.original_json), selected, request.quantity_bases):
            raise ValueError("Prepared BOM handoff differs from selected source/quantity basis")
    else:
        if "schema_version" in raw:
            raise ValueError("Unsupported BOM artifact schema; supply an explicit shared BOM handoff")
        bom = plan.adapt_prepared_bom(raw, selected, request.quantity_bases)
    root = Path(request.instruction.output.destination).resolve()
    if any(root == p or root.is_relative_to(p) or p.is_relative_to(root) for p in captured):
        raise ValueError("Output root must not overlap any source, BOM artifact or configuration input")
    if root.exists() and (not root.is_dir() or (request.instruction.output.collision_policy == "fail_if_exists" and any(root.iterdir()))):
        raise ValueError("Output collision; choose a separate empty destination")
    run_parent = root / "runs"
    if run_parent.exists() and any(p.name.casefold() == request.instruction.run_id.casefold() for p in run_parent.iterdir()):
        raise ValueError("Run ID already exists; choose an explicit new run ID (no overwrite or implicit resume)")
    artifact_inputs = tuple(ArtifactReference(artifact_id=f"command-input-{i}", location=str(path), media_type="application/octet-stream",
        content_sha256=hashlib.sha256(data).hexdigest(), byte_count=len(data)) for i, (path, data) in enumerate(captured.items()))
    context = _command_context(request, settings, artifact_inputs)
    control = control or plan.RunControl()
    started = control.clock()
    if request.instruction.limits.elapsed_seconds is not None:
        deadline = started + request.instruction.limits.elapsed_seconds
        control = replace(control, deadline=min(deadline, control.deadline) if control.deadline is not None else deadline)
    session = uuid4().hex
    store = RunStore(root)
    manifest = RunManifest(run_id=request.instruction.run_id, invocation_id=session, created_at=datetime.now(timezone.utc),
        context=context, effective_settings=plan.record_reference(settings, "effective-settings", settings.schema_version),
        code_revision=IMPLEMENTATION, schema_versions=[dict(component="command", version=VERSION), dict(component="cad", version=cad.VERSION),
            dict(component="proposal", version=proposal.VERSION), dict(component="run_records", version=RUN_SCHEMA)],
        runtime_versions=request.cad.runtime_versions, input_paths=[str(p) for p in captured], requested_profile="diagnostic")
    try:
        store.create_run(manifest)
    except OSError as exc:
        raise CommandRunError(f"Could not create the diagnostic run: {exc}") from exc
    event_count = 0
    def event(kind, *, owner="wi_auto_cli", **values):
        nonlocal event_count
        event_count += 1
        record = RunEvent(event_id=f"command:{session}:{event_count}", run_id=manifest.run_id, owner_id=owner,
            stage_id="cad_proposal_command", attempt_id=session, timestamp=datetime.now(timezone.utc), clock_session_id=session,
            elapsed_ns=max(0, int((control.clock() - started) * 1e9)), context=context, kind=kind,
            message="CAD proposal command", **values)
        try:
            return store.append_event(record, expected_manifest=manifest.as_reference())
        except (OSError, ValueError) as exc:
            raise CommandRunError(f"Could not record diagnostic run {manifest.run_id}: {exc}") from exc
    event("stage_started", related_records=[request.as_reference()])
    reports, issues = [], list(bom.issues)
    outcome = "needs_information"
    try:
        stopped = control.stop_reason()
        configured = (services(request) if callable(services) else services or CommandServices()) if not stopped else CommandServices()
        if not isinstance(configured, CommandServices):
            raise ValueError("Service factory must return CommandServices")
        owners = configured.owners()
        missing = {cad.STAGES[s].owner for s in request.cad.stages} - set(owners.owners) - {"plan_contract"}
        if not stopped:
            issues.extend(plan.WorkflowIssue(code="owner_unavailable", owner_id=owner, stage="preflight",
                message=f"{cad.OWNER_NAMES[owner]} has no configured implementation") for owner in sorted(missing))
        outcome = stopped or control.stop_reason() or "needs_information"
        if not issues and outcome == "needs_information":
            coordinator = cad.AssemblyPlanningCoordinator(request.cad, owners)
            bom_result = plan.OwnerResult(record_id="command:prepared-bom", revision="1", owner_id="parse", operation="prepare_bom",
                call=request.as_reference(), context=context, outcome="succeeded", bom=bom)
            previous = None
            for phase in ("prepare", "plan"):
                call = plan.StageCall(record_id=f"command:{session}:{phase}", revision="1", instruction=request.instruction,
                    context=context, settings=settings, owner_id="wi_cad_entry", operation=phase,
                    dependencies=(bom_result, *((previous.result,) if previous else ())), requirements=request.requirements,
                    quantity_bases=request.quantity_bases)
                previous = coordinator.run(plan.Invocation(call, MappingProxyType(sources), control))
                report = cad.CadReport.model_validate_json(next(p.data_json for p in previous.result.payloads if p.owner_schema == cad.VERSION))
                reports.append(report)
                issues.extend(report.findings)
                outcome = report.outcome
                if outcome != "succeeded":
                    break
    except (Exception, KeyboardInterrupt) as exc:
        outcome = "cancelled" if isinstance(exc, KeyboardInterrupt) else "failed"
        issues.append(plan.WorkflowIssue(code="command_runtime_failure", owner_id="wi_auto_cli", stage="execution", message=f"{type(exc).__name__}: {exc}"))
    result_proposal = _proposal(reports)
    if outcome == "succeeded" and result_proposal is None:
        outcome = "failed"
        issues.append(plan.WorkflowIssue(code="proposal_missing", owner_id="wi_auto_cli", stage="execution", message="Coordinator returned success without a diagnostic proposal"))
    for path, original in captured.items():
        try:
            unchanged = path.read_bytes() == original
        except OSError:
            unchanged = False
        if not unchanged:
            outcome = "failed"
            issues.append(plan.WorkflowIssue(code="input_changed_during_run", owner_id="wi_auto_cli", stage="publication",
                message=f"Input changed or became unavailable: {path}; retained results describe the captured inputs only"))
    decision = CommandDecision(record_id=f"command-decision:{session}", revision="1", request=request.as_reference(), outcome=outcome,
        reports=[r.as_reference() for r in reports], proposal=result_proposal.as_reference() if result_proposal else None, issues=issues)
    scope = OutputScope(request=context.request, requested_profile="diagnostic", produced_profile="diagnostic",
        requested_completion="complete" if outcome == "succeeded" else "incomplete", command_outcome=outcome,
        engineering_completeness="unassessed", validation_scope="unassessed", search_quality="not_run", coverage="not_checked",
        document_integrity="passed", review="pending", publication="pending", gate_report=decision.as_reference())
    result = CommandResult(record_id=f"command-result:{session}", revision="1", request=request, context=context, settings=settings,
        inputs=artifact_inputs, reports=reports, proposal=result_proposal, decision=decision, output_scope=scope)
    publication_request = None
    stage_finish_attempted = False
    try:
        try:
            payloads, artifacts = _artifact_set(result, render_text(result))
        except (Exception, KeyboardInterrupt) as exc:
            outcome = "cancelled" if isinstance(exc, KeyboardInterrupt) or outcome == "cancelled" else "failed"
            issues.append(plan.WorkflowIssue(code="command_reporting_failure", owner_id="wi_auto_cli", stage="publication",
                message=f"{type(exc).__name__}: {exc}; completed diagnostic work is retained"))
            decision = decision.validated_replace(outcome=outcome, issues=issues)
            scope = scope.validated_replace(command_outcome=outcome, requested_completion="incomplete", gate_report=decision.as_reference())
            result = result.validated_replace(decision=decision, output_scope=scope)
            # One bounded fallback, using the same typed records and shared publisher.
            payloads, artifacts = _artifact_set(result, "CAD proposal command - DIAGNOSTIC ONLY\n"
                f"Reporting fallback; command outcome: {outcome}.\n"
                "See automatic_sequence_proposal.json for retained work and reporting failure details.\n"
                "Manufacturing feasibility is unassessed; this is not validated or released.\n")
        if result_proposal and result_proposal.diagnostics:
            event("diagnostic", owner="wi_auto", diagnostics=result_proposal.diagnostics, related_records=[result_proposal.as_reference()])
        if issues:
            event("diagnostic", diagnostics=[RunDiagnostic(code=i.code, severity="error" if i.blocking else "information", message=i.message,
                affected=[dict(kind="assembly", target_id=context.assembly_id)], sources=[decision.as_reference()],
                scope=f"{i.owner_id}: {i.stage}", recovery="Resolve the original owner/input issue and use a new run ID") for i in issues])
        stage_finish_attempted = True
        event("stage_finished", outcome=outcome, related_records=[decision.as_reference()])
        head = event("run_outcome", output_scope=scope, related_records=[result.as_reference(), decision.as_reference()])
        publication_request = PublicationRequest(publication_id=f"diagnostic-{request.instruction.attempt}", run=manifest.as_reference(),
            context=context, event_head_sha256=head.fingerprint(), owner_id="wi_auto_cli", owner_publication_decision=result.as_reference(),
            output_scope=scope, artifacts=artifacts)
        receipt = store.publish(publication_request, payloads)
    except (Exception, KeyboardInterrupt) as exc:
        receipt = None
        if publication_request is not None:
            try:
                committed = store.read_publication(manifest.run_id, publication_request.publication_id)
                if committed.request_sha256 == publication_request.fingerprint() and committed.run == manifest.as_reference():
                    receipt = committed
            except (Exception, KeyboardInterrupt):
                pass  # No verified commit; retain the available result with a delivery failure.
        if receipt is None:
            failed_scope = scope.validated_replace(publication="failed", requested_completion="incomplete",
                command_outcome="cancelled" if isinstance(exc, KeyboardInterrupt) or outcome == "cancelled" else "failed")
            error = f"{type(exc).__name__}: {exc}"
            if not stage_finish_attempted:
                try:
                    event("stage_finished", outcome=failed_scope.command_outcome, related_records=[decision.as_reference()])
                except (Exception, KeyboardInterrupt) as journal_error:
                    error += f"; stage closure not confirmed: {type(journal_error).__name__}: {journal_error}"
            try:
                event("run_outcome", output_scope=failed_scope, related_records=[decision.as_reference()])
            except (Exception, KeyboardInterrupt) as journal_error:
                error += f"; final journal outcome not confirmed: {type(journal_error).__name__}: {journal_error}"
            return result.validated_replace(output_scope=failed_scope, publication_error=error)
    return result.validated_replace(output_scope=scope.validated_replace(publication="complete"), publication=receipt)


def main(argv=None, *, services=None) -> int:
    parser = argparse.ArgumentParser(description="CAD proposal command: bounded diagnostics, never validated/released instructions.")
    parser.add_argument("--bom", required=True, help="Supported prepared/reconstructed BOM JSON with original source bindings")
    parser.add_argument("--config", required=True, help="Versioned CommandRequest JSON: CAD inputs/configuration, settings and output policy")
    parser.add_argument("--output", help="Explicit output-root override; inputs cannot overlap it")
    parser.add_argument("--services", help="Explicit trusted Python module:factory returning CommandServices(request); no implicit domain owners")
    args = parser.parse_args(argv)
    try:
        if args.services:
            if services is not None:
                raise ValueError("Supply either injected services or --services")
            module, separator, name = args.services.partition(":")
            if not separator or not module or not name or "." in name:
                raise ValueError("Service factory must be module:callable")
            services = getattr(importlib.import_module(module), name)
            if not callable(services):
                raise ValueError("Configured service factory is not callable")
        result = run_command(args.bom, args.config, services=services, output=args.output)
    except KeyboardInterrupt:
        print(json.dumps({"schema_version": VERSION, "command_outcome": "cancelled", "release_authorized": False}), file=sys.stderr)
        return 130
    except CommandRunError as exc:
        print(json.dumps({"schema_version": VERSION, "command_outcome": "failed", "message": str(exc), "release_authorized": False}), file=sys.stderr)
        return 1
    except (ValueError, OSError, ImportError, AttributeError) as exc:
        print(json.dumps({"schema_version": VERSION, "command_outcome": "invalid_input", "message": str(exc), "release_authorized": False}), file=sys.stderr)
        return 2
    print(json.dumps({"schema_version": VERSION, "run_id": result.request.instruction.run_id,
        "command_outcome": result.output_scope.command_outcome, "diagnostic_termination": result.proposal.termination if result.proposal else None,
        "publication": result.output_scope.publication, "publication_error": result.publication_error,
        "artifact_directory": str(Path(result.request.instruction.output.destination) / "runs" / result.request.instruction.run_id /
            "publications" / result.publication.publication_id / "artifacts") if result.publication else None,
        "release_authorized": False}))
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
