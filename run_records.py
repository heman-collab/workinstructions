"""Run records, diagnostics and coherent publication (mindmap wi_run_records).

Local filesystem service. Domain owners supply outcomes, gates and checkpoint
validation; this module records them without scheduling work or granting release.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
import hashlib
import os
from pathlib import Path
import re
import stat
from typing import Annotated, Literal, Self
from uuid import uuid4

from pydantic import AfterValidator, Field, model_validator

from work_instruction.assembly_contracts import (
    ContractContext, InformationExchange, OutputProfile, OutputScope, RecordReference, ScopeTarget,
)
from work_instruction.contract_core import (
    ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text,
    canonical_json_bytes, unique,
)

SCHEMA = "work-instruction-run-records/1"
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def _segment(value: str) -> str:
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", value)
            or value.endswith(".") or value.split(".")[0].lower() in _RESERVED):
        raise ValueError("Storage IDs require a portable filename segment (1..80 ASCII characters)")
    return value


def _relative(value: str) -> str:
    if len(value) > 240 or any(_segment(part) != part for part in value.split("/")):
        raise ValueError("Artifact path must contain portable relative filename segments")
    return value


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("Event timestamps must be timezone-aware UTC")
    return value


StorageID = Annotated[Identifier, AfterValidator(_segment)]
RelativePath = Annotated[Identifier, AfterValidator(_relative)]
UtcTime = Annotated[datetime, AfterValidator(_utc)]


class VersionBinding(ContractModel):
    component: Identifier
    version: Text


class RunManifest(ContractModel):
    schema_version: Literal["work-instruction-run-records/1"] = SCHEMA
    run_id: StorageID
    invocation_id: Identifier
    parent_run: RecordReference | None = None
    created_at: UtcTime
    context: ContractContext
    effective_settings: RecordReference
    code_revision: Text
    schema_versions: Annotated[tuple[VersionBinding, ...], Field(min_length=1)]
    runtime_versions: tuple[VersionBinding, ...] = ()
    input_paths: tuple[Text, ...] = ()
    requested_profile: OutputProfile

    @model_validator(mode="after")
    def provenance(self) -> Self:
        unique((v.component for v in self.schema_versions), "schema components")
        unique((v.component for v in self.runtime_versions), "runtime components")
        unique(self.input_paths, "input paths")
        if any(not Path(p).is_absolute() for p in self.input_paths):
            raise ValueError("Input collision protection requires absolute source paths")
        if self.parent_run is not None and self.parent_run.record_id == self.run_id:
            raise ValueError("A run cannot be its own parent")
        if any(s.snapshot_sha256 != self.effective_settings.record_sha256 for s in self.context.settings):
            raise ValueError("Manifest settings and context snapshots differ")
        return self

    def as_reference(self) -> RecordReference:
        return RecordReference(record_id=self.run_id, revision="1", record_sha256=self.fingerprint())


class RunDiagnostic(ContractModel):
    code: Identifier
    severity: Literal["information", "warning", "error", "blocker"]
    message: Text
    affected: Annotated[tuple[ScopeTarget, ...], Field(min_length=1)]
    sources: tuple[RecordReference, ...] = ()
    scope: Text
    recovery: Text


class ModelTelemetry(ContractModel):
    provider: Identifier
    model_revision: Text
    outcome: Literal["response", "cache_hit", "failed", "cancelled", "budget_limited"]
    input_tokens: NonnegativeInteger | None = None
    output_tokens: NonnegativeInteger | None = None
    latency_ns: NonnegativeInteger | None = None
    metrics_scope: Literal["reported_call_only_not_billing"] = "reported_call_only_not_billing"


class CheckpointReference(ContractModel):
    kind: Literal["state", "search"]
    owner_id: Identifier
    checkpoint: RecordReference
    owner_validation: RecordReference
    context: ContractContext
    status: Literal["owner_validated_reference"] = "owner_validated_reference"


class RequestLineage(ContractModel):
    previous: RecordReference
    revised: RecordReference
    owner_verdicts: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    invalidation_record: RecordReference

    @model_validator(mode="after")
    def distinct_revision(self) -> Self:
        if (self.previous.record_id != self.revised.record_id or self.previous.revision == self.revised.revision
                or self.previous.record_sha256 == self.revised.record_sha256):
            raise ValueError("Request lineage requires a new revision and fingerprint of the same request")
        unique((r.record_id for r in self.owner_verdicts), "owner verdict IDs")
        return self


class RunEvent(ContractModel):
    schema_version: Literal["work-instruction-run-records/1"] = SCHEMA
    event_id: Identifier
    run_id: StorageID
    owner_id: Identifier
    stage_id: Identifier
    attempt_id: Identifier
    timestamp: UtcTime
    clock_session_id: Identifier
    elapsed_ns: NonnegativeInteger
    elapsed_basis: Literal["monotonic_since_clock_session_start"] = "monotonic_since_clock_session_start"
    context: ContractContext
    kind: Literal["stage_started", "stage_finished", "progress", "diagnostic", "model_call", "checkpoint", "information", "request_revised", "run_outcome"]
    outcome: Literal["succeeded", "invalid_input", "needs_information", "failed", "cancelled", "budget_limited", "skipped", "not_checked", "pending"] | None = None
    message: Text
    diagnostics: tuple[RunDiagnostic, ...] = ()
    related_records: tuple[RecordReference, ...] = ()
    telemetry: ModelTelemetry | None = None
    checkpoint: CheckpointReference | None = None
    information: InformationExchange | None = None
    lineage: RequestLineage | None = None
    output_scope: OutputScope | None = None

    @model_validator(mode="after")
    def payload_kind(self) -> Self:
        for kind, field in (("model_call", "telemetry"), ("checkpoint", "checkpoint"),
                            ("information", "information"), ("request_revised", "lineage"), ("run_outcome", "output_scope")):
            if (self.kind == kind) != (getattr(self, field) is not None):
                raise ValueError(f"{field} belongs exactly to {kind} events")
        if (self.kind == "stage_finished") != (self.outcome is not None):
            raise ValueError("Only a stage_finished event supplies a stage outcome")
        if self.kind == "diagnostic" and not self.diagnostics:
            raise ValueError("Diagnostic events require structured diagnostics")
        if self.checkpoint is not None:
            self.checkpoint.context.assert_current(self.context)
            if self.checkpoint.owner_id != self.owner_id:
                raise ValueError("Only the supplying checkpoint owner records its validated reference")
        if self.information is not None and self.information.question.requesting_owner != self.owner_id:
            raise ValueError("Information events retain the original requesting owner")
        if self.output_scope is not None and self.output_scope.request != self.context.request:
            raise ValueError("Outcome belongs to a different request revision")
        if self.lineage is not None and self.lineage.revised != self.context.request:
            raise ValueError("Revised event context must match request lineage")
        return self


class EventEntry(ContractModel):
    schema_version: Literal["work-instruction-run-records/1"] = SCHEMA
    sequence: PositiveInteger
    previous_sha256: Sha256 | None
    event: RunEvent


def _validate_events(manifest: RunManifest, entries: tuple[EventEntry, ...]) -> ContractContext:
    current = manifest.context
    previous_hash = None
    ids = set()
    clocks = {}
    attempts = {}
    for sequence, entry in enumerate(entries, 1):
        event = entry.event
        if entry.sequence != sequence or entry.previous_sha256 != previous_hash or event.event_id in ids:
            raise ValueError("Event sequence, hash chain or event identity is inconsistent")
        if event.run_id != manifest.run_id:
            raise ValueError("Mixed-run event")
        if event.timestamp < manifest.created_at:
            raise ValueError("Event timestamp predates the run")
        if event.elapsed_ns < clocks.get(event.clock_session_id, 0):
            raise ValueError("Elapsed time moved backwards within one monotonic clock session")
        clocks[event.clock_session_id] = event.elapsed_ns
        if event.lineage is not None:
            if event.lineage.previous != current.request or event.context.assembly_id != current.assembly_id:
                raise ValueError("Stale or unrelated request lineage")
            if any(s.snapshot_sha256 != manifest.effective_settings.record_sha256 for s in event.context.settings):
                raise ValueError("One run cannot mix effective-settings snapshots")
            current = event.context
        else:
            event.context.assert_current(current)
        if event.output_scope is not None and event.output_scope.requested_profile != manifest.requested_profile:
            raise ValueError("Run reporting cannot silently change the requested output profile")
        attempt = (event.stage_id, event.attempt_id)
        if event.kind == "stage_started":
            if attempt in attempts:
                raise ValueError("A retry requires a distinct attempt ID")
            attempts[attempt] = (event.owner_id, "started", event.context)
        elif event.kind == "stage_finished":
            state = attempts.get(attempt)
            if state is None and event.outcome in {"skipped", "not_checked", "pending"}:
                attempts[attempt] = (event.owner_id, "finished", event.context)
            elif state is None or state[:2] != (event.owner_id, "started"):
                raise ValueError("Stage outcome requires its matching open owner/stage/attempt")
            else:
                state[2].assert_current(event.context)
                attempts[attempt] = (event.owner_id, "finished", event.context)
        ids.add(event.event_id)
        previous_hash = entry.fingerprint()
    return current


class RunReport(ContractModel):
    schema_version: Literal["work-instruction-run-records/1"] = SCHEMA
    manifest: RunManifest
    events: tuple[EventEntry, ...]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        _validate_events(self.manifest, self.events)
        return self

    @property
    def current_context(self) -> ContractContext:
        return _validate_events(self.manifest, self.events)

    @property
    def event_head_sha256(self) -> str | None:
        return self.events[-1].fingerprint() if self.events else None

    def summary(self) -> dict:
        current = self.current_context
        scopes = [entry.event.output_scope for entry in self.events
                  if entry.event.output_scope is not None and entry.event.context.request == current.request]
        telemetry = [entry.event.telemetry for entry in self.events if entry.event.telemetry is not None]
        metrics = {"reported_model_events": len(telemetry), "scope": "reported_call_only_not_billing"}
        for name in ("input_tokens", "output_tokens"):
            metrics[f"{name}_known_sum"] = sum(getattr(t, name) for t in telemetry if getattr(t, name) is not None)
            metrics[f"{name}_unknown_events"] = sum(getattr(t, name) is None for t in telemetry)
        stages = [dict(stage=e.event.stage_id, attempt=e.event.attempt_id, owner=e.event.owner_id,
                       outcome=e.event.outcome, request=e.event.context.request.model_dump(mode="json"))
                  for e in self.events if e.event.kind == "stage_finished"]
        open_attempts = [dict(stage=e.event.stage_id, attempt=e.event.attempt_id, owner=e.event.owner_id, outcome="pending",
                             request=e.event.context.request.model_dump(mode="json"))
                         for e in self.events if e.event.kind == "stage_started" and not any(
                             end.event.kind == "stage_finished" and (end.event.stage_id, end.event.attempt_id) == (e.event.stage_id, e.event.attempt_id)
                             for end in self.events)]
        return {"run_id": self.manifest.run_id, "manifest_sha256": self.manifest.fingerprint(),
                "event_head_sha256": self.event_head_sha256, "event_count": len(self.events),
                "current_request": current.request.model_dump(mode="json"), "stage_outcomes": stages,
                "open_attempts": open_attempts,
                "owner_output_scope": scopes[-1].model_dump(mode="json") if scopes else None,
                "model_metrics": metrics, "release_authorized": False}

    def summary_text(self) -> str:
        summary = self.summary()
        lines = [f"Run: {self.manifest.run_id}", f"Recorded events: {len(self.events)}",
                 "Scope: owner-reported outcomes; publication is separate; no release authorization."]
        for stage in summary["stage_outcomes"] + summary["open_attempts"]:
            lines.append(f"{stage['stage']}/{stage['attempt']}: {stage['outcome']}")
        scope = summary["owner_output_scope"]
        lines.append("Owner output scope: " + (str(scope) if scope else "not reported for current request"))
        for entry in self.events:
            for diagnostic in entry.event.diagnostics:
                lines.append(f"{diagnostic.severity} {diagnostic.code}: {diagnostic.message} Recovery: {diagnostic.recovery}")
        lines.append("Model metrics: " + str(summary["model_metrics"]))
        return "\n".join(lines) + "\n"


class ArtifactCandidate(ContractModel):
    artifact_id: Identifier
    relative_path: RelativePath
    record: RecordReference
    content_sha256: Sha256
    byte_count: NonnegativeInteger
    media_type: Text
    profile: OutputProfile
    context: ContractContext


class PublicationRequest(ContractModel):
    schema_version: Literal["work-instruction-run-records/1"] = SCHEMA
    publication_id: StorageID
    run: RecordReference
    context: ContractContext
    event_head_sha256: Sha256 | None
    owner_id: Identifier
    owner_publication_decision: RecordReference
    output_scope: OutputScope
    artifacts: Annotated[tuple[ArtifactCandidate, ...], Field(min_length=1)]
    collision_policy: Literal["immutable_new_publication_or_exact_retry"] = "immutable_new_publication_or_exact_retry"

    @model_validator(mode="after")
    def publication_scope(self) -> Self:
        _segment(self.run.record_id)
        unique((a.artifact_id for a in self.artifacts), "publication artifact IDs")
        unique((a.record.record_id for a in self.artifacts), "artifact record IDs")
        paths = sorted(a.relative_path.casefold() for a in self.artifacts)
        unique(paths, "case-insensitive artifact paths")
        path_set = set(paths)
        if any("/".join(path.split("/")[:i]) in path_set for path in paths for i in range(1, len(path.split("/")))):
            raise ValueError("An artifact cannot also be another artifact's parent directory")
        if self.output_scope.request != self.context.request or self.output_scope.publication != "pending":
            raise ValueError("Publication needs the current request's pending owner output scope")
        if self.output_scope.produced_profile is None:
            raise ValueError("Publication requires an explicit produced profile")
        for artifact in self.artifacts:
            artifact.context.assert_current(self.context)
            if artifact.profile != self.output_scope.produced_profile:
                raise ValueError("Artifact profile differs from its owner-declared produced profile")
        return self


class PublishedFile(ContractModel):
    relative_path: RelativePath
    content_sha256: Sha256
    byte_count: NonnegativeInteger


class PublicationReceipt(ContractModel):
    schema_version: Literal["work-instruction-run-records/1"] = SCHEMA
    run: RecordReference
    publication_id: StorageID
    request_sha256: Sha256
    files: Annotated[tuple[PublishedFile, ...], Field(min_length=1)]
    publication_status: Literal["committed"] = "committed"
    requested_completion: Literal["complete", "incomplete", "blocked"]
    produced_profile: OutputProfile
    release_authorized: Literal[False] = False


class IncompletePublication(ContractModel):
    schema_version: Literal["work-instruction-run-records/1"] = SCHEMA
    run_id: StorageID
    publication_id: StorageID
    publication_status: Literal["incomplete"] = "incomplete"
    pending_location: Text
    code: Literal["publication_interrupted"] = "publication_interrupted"
    message: Text


class RunRecordError(ValueError):
    """Invalid binding, corrupt storage or conflicting retry; no success claim."""


class StoreBusyError(RunRecordError):
    """Another writer owns the OS lock; the caller decides whether to retry."""


class PublicationError(RunRecordError):
    def __init__(self, failure: IncompletePublication):
        self.failure = failure
        super().__init__(failure.message)


class _StoredManifest(ContractModel):
    manifest: RunManifest
    record_sha256: Sha256

    @model_validator(mode="after")
    def checksum(self) -> Self:
        if self.manifest.fingerprint() != self.record_sha256:
            raise ValueError("Manifest checksum mismatch")
        return self


class _StoredEvent(ContractModel):
    entry: EventEntry
    record_sha256: Sha256

    @model_validator(mode="after")
    def checksum(self) -> Self:
        if self.entry.fingerprint() != self.record_sha256:
            raise ValueError("Event checksum mismatch")
        return self


def _bytes(record: ContractModel) -> bytes:
    return canonical_json_bytes(record.model_dump(mode="json")) + b"\n"


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _safe(path: Path) -> Path:
    """Reject existing symlink/junction components before traversing store paths."""
    path = Path(os.path.abspath(path))
    for component in (*reversed(path.parents), path):
        try:
            status = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(status.st_mode) or getattr(status, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise RunRecordError(f"Store paths cannot traverse links/reparse points: {component}")
    return path


def _mkdir(path: Path) -> None:
    _safe(path).mkdir(parents=True, exist_ok=True)


def _write_new(path: Path, content: bytes) -> None:
    _safe(path)
    _mkdir(path.parent)
    with path.open("xb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def _sync_directory(path: Path) -> None:
    # Windows has no portable directory fsync. File contents are flushed before
    # rename; the guarantee is process-crash coherence on a local filesystem.
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _commit_file(path: Path, content: bytes) -> None:
    _safe(path)
    if path.exists():
        raise RunRecordError(f"Refusing to overwrite {path.name}")
    temporary = path.parent / f".pending-event-{uuid4().hex}"
    _write_new(temporary, content)
    _safe(path)
    os.rename(temporary, path)
    _sync_directory(path.parent)


def _read_model(path: Path, cls):
    try:
        return cls.model_validate_json(_safe(path).read_bytes())
    except (OSError, ValueError) as exc:
        raise RunRecordError(f"Unreadable, incompatible or corrupt {path.name}: {exc}") from exc


class RunStore:
    """Cooperating processes share one nonblocking OS lock per output root.

    No overwrite switch: new publication IDs preserve all prior committed sets.
    Pending directories/files are retained for inspection, never auto-published.
    """
    def __init__(self, root: str | Path):
        self.root = _safe(Path(root))

    def _path(self, *parts: str) -> Path:
        path = _safe(self.root.joinpath(*parts))
        if not path.is_relative_to(self.root) or path == self.root:
            raise RunRecordError("Store path escaped its root")
        return path

    @contextmanager
    def _locked(self):
        _mkdir(self.root)
        lock_path = self._path(".run-records.lock")
        magic = b"work-instruction-run-records-lock/1\n"
        with lock_path.open("a+b") as handle:
            # Lock before initialization: concurrent first writers must not
            # both append a lock header. OS locks are released on process death.
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise StoreBusyError("Another writer owns the run-record store; caller may retry") from exc
            try:
                handle.seek(0)
                existing = handle.read()
                if existing not in (b"", magic):
                    raise RunRecordError("Output-root lock file belongs to another format")
                if not existing:
                    handle.write(magic)
                    handle.flush()
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _protect_inputs(self, manifest: RunManifest) -> None:
        for location in manifest.input_paths:
            source = Path(location).resolve()
            if self.root == source or self.root.is_relative_to(source) or source.is_relative_to(self.root):
                raise RunRecordError("Use a separate output root; it cannot contain or overlap declared input paths")

    def _run_path(self, run_id: str) -> Path:
        return self._path("runs", _segment(run_id))

    def _manifest(self, run_id: str, expected: RecordReference | None = None) -> RunManifest:
        manifest = _read_model(self._run_path(run_id) / "manifest.json", _StoredManifest).manifest
        if manifest.run_id != run_id or (expected is not None and manifest.as_reference() != expected):
            raise RunRecordError("Run manifest identity/fingerprint differs from the caller's binding")
        self._protect_inputs(manifest)
        return manifest

    @staticmethod
    def _collision(parent: Path, name: str) -> bool:
        return parent.exists() and any(p.name.casefold() == name.casefold() for p in _safe(parent).iterdir())

    def create_run(self, manifest: RunManifest | dict) -> RecordReference:
        manifest = RunManifest.model_validate(manifest)
        self._protect_inputs(manifest)  # Before creating a root or lock near inputs.
        with self._locked():
            destination = self._run_path(manifest.run_id)
            if self._collision(destination.parent, destination.name):
                existing = self._manifest(manifest.run_id)
                if existing.fingerprint() != manifest.fingerprint():
                    raise RunRecordError("Run ID already exists with a different manifest")
                return existing.as_reference()
            pending = self._path("runs", f".pending-run-{uuid4().hex}")
            _mkdir(pending / "events")
            _mkdir(pending / "publications")
            _write_new(pending / "manifest.json", _bytes(_StoredManifest(manifest=manifest, record_sha256=manifest.fingerprint())))
            _safe(destination)
            os.rename(pending, destination)
            _sync_directory(destination.parent)
            return manifest.as_reference()

    def _report(self, run_id: str, expected: RecordReference | None = None) -> RunReport:
        manifest = self._manifest(run_id, expected)
        events_path = _safe(self._run_path(run_id) / "events")
        entries = []
        try:
            for path in sorted(events_path.iterdir()):
                _safe(path)
                if path.name.startswith(".pending-event-"):
                    continue
                if not re.fullmatch(r"[0-9]{12}\.json", path.name) or not path.is_file():
                    raise RunRecordError("Unexpected event journal entry")
                entry = _read_model(path, _StoredEvent).entry
                if path.name != f"{entry.sequence:012d}.json":
                    raise RunRecordError("Event filename differs from its sequence")
                entries.append(entry)
            return RunReport(manifest=manifest, events=tuple(entries))
        except (OSError, ValueError) as exc:
            raise RunRecordError(f"Invalid event journal: {exc}") from exc

    def read_report(self, run_id: str, *, expected_manifest: RecordReference | None = None) -> RunReport:
        with self._locked():
            return self._report(run_id, expected_manifest)

    def append_event(self, event: RunEvent | dict, *, expected_manifest: RecordReference) -> EventEntry:
        event = RunEvent.model_validate(event)
        with self._locked():
            report = self._report(event.run_id, expected_manifest)
            for entry in report.events:
                if entry.event.event_id == event.event_id:
                    if entry.event.fingerprint() != event.fingerprint():
                        raise RunRecordError("Event ID was retried with a changed payload")
                    return entry
            entry = EventEntry(sequence=len(report.events) + 1, previous_sha256=report.event_head_sha256, event=event)
            try:
                _validate_events(report.manifest, (*report.events, entry))
            except ValueError as exc:
                raise RunRecordError(str(exc)) from exc
            destination = self._run_path(event.run_id) / "events" / f"{entry.sequence:012d}.json"
            _commit_file(destination, _bytes(_StoredEvent(entry=entry, record_sha256=entry.fingerprint())))
            return entry

    def _publication(self, run_id: str, publication_id: str) -> tuple[PublicationRequest, PublicationReceipt]:
        directory = self._path("runs", _segment(run_id), "publications", _segment(publication_id))
        request = _read_model(directory / "publication.json", PublicationRequest)
        receipt = _read_model(directory / "COMPLETE.json", PublicationReceipt)
        if (request.run.record_id != run_id or request.publication_id != publication_id
                or receipt.run != request.run or receipt.publication_id != publication_id
                or receipt.request_sha256 != request.fingerprint()
                or receipt.requested_completion != request.output_scope.requested_completion
                or receipt.produced_profile != request.output_scope.produced_profile):
            raise RunRecordError("Publication receipt has mixed or changed bindings")
        expected_files = {"publication.json", "report.json", "summary.json", "summary.txt"}
        expected_files.update(f"artifacts/{a.relative_path}" for a in request.artifacts)
        if {f.relative_path for f in receipt.files} != expected_files or len(receipt.files) != len(expected_files):
            raise RunRecordError("Receipt file index is incomplete or duplicated")
        actual = set()
        for path in directory.rglob("*"):
            _safe(path)
            if path.is_file():
                actual.add(path.relative_to(directory).as_posix())
        if actual != expected_files | {"COMPLETE.json"}:
            raise RunRecordError("Publication contains missing or unexpected files")
        for record in receipt.files:
            content = _safe(directory / record.relative_path).read_bytes()
            if len(content) != record.byte_count or _digest(content) != record.content_sha256:
                raise RunRecordError(f"Published bytes failed integrity verification: {record.relative_path}")
        files = {r.relative_path: r for r in receipt.files}
        for artifact in request.artifacts:
            record = files[f"artifacts/{artifact.relative_path}"]
            if (record.content_sha256, record.byte_count) != (artifact.content_sha256, artifact.byte_count):
                raise RunRecordError("Artifact index differs from the supplied artifact candidate")
        report = _read_model(directory / "report.json", RunReport)
        if report.manifest.as_reference() != request.run or report.event_head_sha256 != request.event_head_sha256:
            raise RunRecordError("Published report is bound to a different run/event revision")
        report.current_context.assert_current(request.context)
        self._check_owner_publication(request, report)
        if ((directory / "summary.json").read_bytes() != canonical_json_bytes(report.summary()) + b"\n"
                or (directory / "summary.txt").read_bytes() != report.summary_text().encode("utf-8")):
            raise RunRecordError("Published summaries differ from their owner event records")
        return request, receipt

    @staticmethod
    def _check_owner_publication(request: PublicationRequest, report: RunReport) -> None:
        outcomes = [e.event for e in report.events if e.event.output_scope is not None
                    and e.event.context.request == request.context.request]
        if (not outcomes or outcomes[-1].owner_id != request.owner_id
                or outcomes[-1].output_scope.fingerprint() != request.output_scope.fingerprint()
                or request.owner_publication_decision not in outcomes[-1].related_records):
            raise RunRecordError("Publication must match the current recorded owner's outcome and publication decision")

    def read_publication(self, run_id: str, publication_id: str) -> PublicationReceipt:
        with self._locked():
            manifest = self._manifest(run_id)
            request, receipt = self._publication(run_id, publication_id)
            if request.run != manifest.as_reference():
                raise RunRecordError("Publication uses an incompatible run manifest")
            return receipt

    def publish(self, request: PublicationRequest | dict, contents: dict[str, bytes]) -> PublicationReceipt:
        request = PublicationRequest.model_validate(request)
        if set(contents) != {a.artifact_id for a in request.artifacts}:
            raise RunRecordError("Supply bytes for exactly the declared artifact IDs")
        payloads = {}
        for artifact in request.artifacts:
            content = contents[artifact.artifact_id]
            if not isinstance(content, bytes) or len(content) != artifact.byte_count or _digest(content) != artifact.content_sha256:
                raise RunRecordError(f"Candidate bytes differ from supplied size/hash: {artifact.artifact_id}")
            payloads[f"artifacts/{artifact.relative_path}"] = content
        with self._locked():
            report = self._report(request.run.record_id, request.run)
            destination = self._path("runs", request.run.record_id, "publications", request.publication_id)
            if self._collision(destination.parent, destination.name):
                existing, receipt = self._publication(request.run.record_id, request.publication_id)
                if existing.fingerprint() != request.fingerprint():
                    raise RunRecordError("Publication ID was retried with a changed payload")
                return receipt  # Historical exact retry; does not establish current reuse.
            report.current_context.assert_current(request.context)
            if request.event_head_sha256 != report.event_head_sha256:
                raise RunRecordError("Publication event snapshot is stale")
            if request.output_scope.requested_profile != report.manifest.requested_profile:
                raise RunRecordError("Publication changes the requested profile")
            self._check_owner_publication(request, report)
            payloads.update({"publication.json": _bytes(request), "report.json": _bytes(report),
                "summary.json": canonical_json_bytes(report.summary()) + b"\n", "summary.txt": report.summary_text().encode("utf-8")})
            files = tuple(PublishedFile(relative_path=path, content_sha256=_digest(content), byte_count=len(content))
                          for path, content in sorted(payloads.items()))
            receipt = PublicationReceipt(run=request.run, publication_id=request.publication_id,
                request_sha256=request.fingerprint(), files=files, requested_completion=request.output_scope.requested_completion,
                produced_profile=request.output_scope.produced_profile)
            pending = self._path("runs", request.run.record_id, "publications", f".pending-publication-{uuid4().hex}")
            try:
                _mkdir(pending)
                for relative, content in payloads.items():
                    _write_new(pending / relative, content)
                for item in files:
                    data = _safe(pending / item.relative_path).read_bytes()
                    if len(data) != item.byte_count or _digest(data) != item.content_sha256:
                        raise RunRecordError("Staged artifact verification failed")
                _write_new(pending / "COMPLETE.json", _bytes(receipt))
                _sync_directory(pending)
                _safe(destination)
                os.rename(pending, destination)  # Only this atomic rename commits the set.
                _sync_directory(destination.parent)
            except (OSError, ValueError) as exc:
                # An interruption after rename may have committed successfully.
                # Verify that durable set rather than inventing a failed outcome.
                if destination.exists():
                    existing, committed = self._publication(request.run.record_id, request.publication_id)
                    if existing.fingerprint() == request.fingerprint():
                        return committed
                failure = IncompletePublication(run_id=request.run.record_id, publication_id=request.publication_id,
                    pending_location=str(pending), message=str(exc) or type(exc).__name__)
                if pending.exists():
                    try:
                        _write_new(pending / "INCOMPLETE.json", _bytes(failure))
                    except OSError:
                        pass
                raise PublicationError(failure) from exc
            return receipt

    def incomplete_records(self) -> tuple[str, ...]:
        """List abandoned staging entries; never finalize or discard owner work."""
        with self._locked():
            runs = self._path("runs")
            if not runs.exists():
                return ()
            found = []
            for path in runs.rglob("*"):
                _safe(path)
                if path.name.startswith((".pending-run-", ".pending-event-", ".pending-publication-")):
                    found.append(path.relative_to(self.root).as_posix())
            return tuple(sorted(found))
