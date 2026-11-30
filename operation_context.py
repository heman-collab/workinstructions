"""Operation context normalizer (ops_context).

Normalize supplied operation facts, never create actions or engineering values.
Source owners supply current identity inventories and authenticate their evidence.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from itertools import combinations
from math import ulp
from typing import Annotated, Callable, Literal, Self

from pydantic import Field, model_validator

from work_instruction.assembly_contracts import (
    ActionCatalogue, ContractContext, NormalizedQuantity, RecordReference, SourceBinding, VersionedRecord,
)
from work_instruction.assembly_measurements import (
    ConversionRequest, ConversionResult, MeasurementObservation, QuantityTarget,
    convert_measurement,
)
from work_instruction.contract_core import (
    ContractModel, Identifier, Text, canonical_json_bytes, unique,
)

BUBBLE_NAME = "Operation context normalizer"
OWNER_ID = "ops_context"
SCHEMA = "operation-context/1"
IMPLEMENTATION_REVISION = "wi-operation-context-2"
EntityKind = Literal["part", "occurrence", "action", "joint", "step", "state", "station", "fixture", "group"]
SourceKind = Literal["manufacturing_route", "canonical_actions", "reviewed_joining", "manual_worksheet", "manual_recipe", "engineering"]


class ContextRecord(VersionedRecord):
    schema_version: Literal["operation-context/1"] = SCHEMA


class EntityKey(ContractModel):
    kind: EntityKind
    target_id: Identifier


class EntityReference(EntityKey):
    owner: RecordReference


class OperationInput(ContractModel):
    """A source owner's current artifact and explicitly declared identity inventory."""
    record: RecordReference
    kind: SourceKind
    sources: Annotated[tuple[SourceBinding, ...], Field(min_length=1)]
    entities: tuple[EntityKey, ...] = ()

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique((s.source_id for s in self.sources), "operation input sources")
        if len(set(self.entities)) != len(self.entities):
            raise ValueError("Duplicate typed identity in an operation input")
        return self


class OperationParameter(ContractModel):
    subject: EntityReference
    observation: MeasurementObservation
    target: QuantityTarget | None = None


class MaterialDeclaration(ContractModel):
    slot: Identifier
    role: Literal["material", "coating", "consumable"]
    subject: EntityReference
    specification: Text | None
    sources: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class ConditionDeclaration(ContractModel):
    name: Identifier
    value: Text | None
    sources: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class OperationDeclaration(ContextRecord):
    source: RecordReference
    authorship: Literal["manual", "automatic"]
    author: Identifier
    condition_basis: Literal["planned", "declared", "observed"]
    condition_scope: Text
    operation_type: Text | None
    process: Text | None = None
    task_phase: Text | None
    action: EntityReference | None = None
    targets: tuple[EntityReference, ...] = ()
    presentation_steps: tuple[EntityReference, ...] = ()
    station: EntityReference | None = None
    state: EntityReference | None = None
    dependencies: tuple[EntityReference, ...] = ()
    parameters: tuple[OperationParameter, ...] = ()
    materials: tuple[MaterialDeclaration, ...] = ()
    conditions: tuple[ConditionDeclaration, ...] = ()
    review_evidence: tuple[RecordReference, ...] = ()
    review_scope: Text | None = None
    missing_facts: tuple[Text, ...] = ()
    conflicting_facts: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def distinct_meanings(self) -> Self:
        for field, kind in (("action", "action"), ("station", "station"), ("state", "state")):
            value = getattr(self, field)
            if value is not None and value.kind != kind:
                raise ValueError(f"{field} must use a {kind} identity")
        if any(s.kind != "step" for s in self.presentation_steps):
            raise ValueError("Presentation steps cannot stand in for physical actions")
        if any(t.kind not in {"part", "occurrence", "joint", "fixture", "group"} for t in self.targets):
            raise ValueError("Operation targets must retain their physical/definition identity kind")
        if any(d.kind != "action" for d in self.dependencies):
            raise ValueError("Dependencies must identify canonical actions")
        for field in ("targets", "presentation_steps", "dependencies", "review_evidence"):
            values = getattr(self, field)
            if len(set(values)) != len(values):
                raise ValueError(f"Duplicate {field}")
        unique((p.observation.record_id for p in self.parameters), "parameter observations")
        keys = [(p.subject, p.observation.attribution.role,
                 p.observation.attribution.purpose, p.observation.attribution.basis) for p in self.parameters]
        if len(set(keys)) != len(keys):
            raise ValueError("Conflicting parameter claims must use separate sourced declarations")
        unique((m.slot for m in self.materials), "material slots")
        unique((c.name for c in self.conditions), "condition names")
        return self


class OperationContextRequest(ContextRecord):
    context: ContractContext
    reference_documents: Literal['unspecified', 'available', 'unavailable_generate'] = 'unspecified'
    inputs: tuple[OperationInput, ...]
    declarations: tuple[OperationDeclaration, ...]
    invocation: RecordReference | None = None

    @model_validator(mode="after")
    def current_references(self) -> Self:
        unique((s.record.record_id for s in self.inputs), "current input artifact IDs")
        unique((d.record_id for d in self.declarations), "operation declaration IDs")
        sources = {s.source_id: s for s in self.context.sources}
        inputs = {s.record: s for s in self.inputs}
        for source in self.inputs:
            if any(sources.get(s.source_id) != s for s in source.sources):
                raise ValueError("Operation input uses a missing/stale source revision or hash")

        def record(ref: RecordReference):
            if ref not in inputs:
                raise ValueError("Evidence must identify an exact current input artifact")

        def entity(ref: EntityReference):
            record(ref.owner)
            if EntityKey(kind=ref.kind, target_id=ref.target_id) not in inputs[ref.owner].entities:
                raise ValueError("Unknown typed identity; labels/steps cannot substitute for occurrences/actions")

        observations = {}
        for declaration in self.declarations:
            record(declaration.source)
            if inputs[declaration.source].kind in {"manual_worksheet", "manual_recipe"} and declaration.authorship != "manual":
                raise ValueError("Authored manual sources must retain manual provenance")
            for ref in (*declaration.targets, *declaration.presentation_steps, *declaration.dependencies,
                        *(r for r in (declaration.action, declaration.station, declaration.state) if r is not None)):
                entity(ref)
            for parameter in declaration.parameters:
                observation = parameter.observation
                entity(parameter.subject)
                if (parameter.subject not in (*declaration.targets, declaration.action)
                        or observation.attribution.subject_id != parameter.subject.target_id):
                    raise ValueError("Parameter attribution must name this declaration's action or typed target")
                old = observations.setdefault(observation.record_id, observation)
                if old.fingerprint() != observation.fingerprint():
                    raise ValueError("Conflicting revisions of one observation")
                for ref in (*observation.attribution.sources,
                            *((observation.attribution.verification_report,) if observation.attribution.verification_report else ())):
                    record(ref)
            for material in declaration.materials:
                entity(material.subject)
                if material.subject not in declaration.targets:
                    raise ValueError("Material subject must be an explicit operation target")
                for ref in material.sources:
                    record(ref)
            for condition in declaration.conditions:
                for ref in condition.sources:
                    record(ref)
            for ref in declaration.review_evidence:
                record(ref)
        return self


class ContextIssue(ContractModel):
    code: Identifier
    path: Text
    message: Text
    declarations: tuple[RecordReference, ...] = ()


class ContextConflict(ContractModel):
    field: Text
    declarations: Annotated[tuple[RecordReference, ...], Field(min_length=2)]
    values: Annotated[tuple[Text, ...], Field(min_length=2)]
    resolution: Literal["unresolved"] = "unresolved"


class NormalizedOperation(ContractModel):
    declaration: RecordReference
    task_type: Text | None
    quantities: tuple[ConversionResult, ...]


# Vocabulary normalization only. In particular, 'join' never implies 'weld'.
_TASKS = frozenset({"setup", "position", "insert", "fasten", "tighten", "join", "inspect", "transfer",
    "reorient", "fixture_add", "fixture_remove", "fixture_change", "hold", "release", "cure", "wait",
    "readiness_check", "remove", "loosen", "replace", "group_build", "group_mount", "group_finish",
    "rework", "nonroutine", "machine", "form", "cut", "coat", "clean", "weld", "braze", "solder", "bond"})
_ALIASES = {"positioning": "position", "inspection": "inspect", "reorientation": "reorient",
            "fixture_changes": "fixture_change", "readiness": "readiness_check", "non_routine": "nonroutine",
            "welding": "weld", "bonding": "bond", "joining": "join"}


def _token(value: str) -> str:
    return "_".join(value.strip().lower().replace("-", " ").split())


def _same_claim(left, right) -> bool:
    """Allow only conversion roundoff, never a process/manufacturing tolerance.

    Observations with the same declared unit remain exact, even if conversion loses precision.
    Across units, eight floating-point spacings cover scalar conversion noise at
    the actual magnitude. There is no fixed absolute floor or user tolerance.
    The original observations and conversion receipts are never rounded/rewritten.
    """
    a: NormalizedQuantity | None = left[2]
    b: NormalizedQuantity | None = right[2]
    if a is None or b is None:
        return a is b and left[1] == right[1]
    if (a.normalized.quantity_kind, a.normalized.unit) != (b.normalized.quantity_kind, b.normalized.unit):
        return False
    if a.original.unit == b.original.unit:
        return a.original.value == b.original.value
    x, y = a.normalized.value, b.normalized.value
    return abs(x-y) <= 8 * max(ulp(x), ulp(y))


def _derive(request: OperationContextRequest):
    operations, issues = [], []
    claims = defaultdict(list)

    def issue(code, path, message, declaration=None):
        issues.append(ContextIssue(code=code, path=path, message=message,
            declarations=(declaration.as_reference(),) if declaration else ()))

    if not request.declarations:
        issue("missing_operations", "declarations", "No supplied operations; operation context is not ready")
    for d in request.declarations:
        path = f"declarations.{d.record_id}"
        token = _token(d.operation_type) if d.operation_type else None
        task = _ALIASES.get(token, token)
        if task not in _TASKS:
            issue("unsupported_operation" if task else "missing_operation_type", path,
                  "No supported task mapping; retain the original declaration without inventing an action", d)
            task = None
        for field in ("task_phase", "station", "action"):
            if getattr(d, field) is None:
                issue(f"missing_{field}", f"{path}.{field}", f"Supply explicit {field} at its readiness boundary", d)
        if not d.targets:
            issue("missing_targets", f"{path}.targets", "No physical/definition operation targets supplied", d)
        if task in {"join", "weld", "braze", "solder", "bond"} and d.process is None:
            issue("missing_process", f"{path}.process", "Joining method remains unknown; CAD contact does not supply it", d)
        for code, facts in (("source_missing_fact", d.missing_facts), ("source_conflict", d.conflicting_facts)):
            for fact in facts:
                issue(code, path, fact, d)
        # Compare only explicitly aligned canonical actions and condition scopes.
        scope = (d.action, d.condition_basis, d.condition_scope, d.task_phase, d.station, d.state)

        def claim(field, value, quantity=None):
            if d.action is not None and value is not None:
                claims[(scope, field)].append((d.as_reference(), value, quantity))

        claim("operation_type", task or token)
        claim("process", d.process)
        quantities = []
        for p in d.parameters:
            o = p.observation
            qpath = f"{path}.parameters.{o.record_id}"
            if o.attribution.evidence_status in {"conflicting", "unresolved", "rejected"} or o.unresolved_reason:
                issue("unresolved_parameter_evidence", qpath, o.unresolved_reason or o.attribution.evidence_status, d)
            if p.target is None:
                issue("missing_unit_target", qpath, "Supply an explicit quantity meaning and normalization target", d)
                continue
            converted = convert_measurement(ConversionRequest(record_id=f"units:{d.fingerprint()}:{o.record_id}",
                revision=d.revision, observation=o, target=p.target))
            quantities.append(converted)
            for finding in converted.issues:
                issue(finding.code, qpath, finding.message, d)
            if converted.quantity:
                # Compare in the shared engine's canonical unit, independent of each display target.
                from work_instruction.assembly_contracts import normalize_quantity
                quantity = normalize_quantity(converted.quantity.original)
                a = o.attribution
                field = canonical_json_bytes(["parameter", p.subject.model_dump(mode="json"), a.role, a.purpose, a.basis]).decode()
                claim(field, canonical_json_bytes(quantity.normalized.model_dump(mode="json")).decode(), quantity)
        for m in d.materials:
            if m.specification is None:
                issue("missing_material_specification", f"{path}.materials.{m.slot}", "Supplied material/coating/consumable lacks its specification", d)
            claim(f"{m.role}:{m.subject.kind}:{m.subject.target_id}:{m.slot}", m.specification)
        for c in d.conditions:
            if c.value is None:
                issue("missing_condition", f"{path}.conditions.{c.name}", "Supplied condition remains unknown", d)
            claim(f"condition:{c.name}", c.value)
        if next(s for s in request.inputs if s.record == d.source).kind == "reviewed_joining" and (
                not d.review_evidence or d.review_scope is None):
            issue("missing_review_scope", path, "Preserve the supplied joining review evidence and its limited scope", d)
        operations.append(NormalizedOperation(declaration=d.as_reference(), task_type=task, quantities=tuple(quantities)))
    conflicts = tuple(ContextConflict(field=field, declarations=tuple(ref for ref, _, _ in values),
        values=tuple(value for _, value, _ in values)) for (_, field), values in claims.items()
        if any(not _same_claim(a,b) for a,b in combinations(values,2)))
    return tuple(operations), tuple(issues), conflicts


class OperationContextResult(ContextRecord):
    implementation_revision: Literal["wi-operation-context-2"] = IMPLEMENTATION_REVISION
    request: OperationContextRequest
    operations: tuple[NormalizedOperation, ...]
    issues: tuple[ContextIssue, ...]
    conflicts: tuple[ContextConflict, ...]
    status: Literal["normalized", "needs_information"]
    validation_scope: Literal["supplied_operation_facts_and_units_only"] = "supplied_operation_facts_and_units_only"
    engineering_validation: Literal["not_assessed"] = "not_assessed"
    safety_validation: Literal["not_assessed"] = "not_assessed"

    @model_validator(mode="after")
    def exact_derivation(self) -> Self:
        operations, issues, conflicts = _derive(self.request)
        actual = [v.model_dump(mode="json") for group in (self.operations, self.issues, self.conflicts) for v in group]
        expected = [v.model_dump(mode="json") for group in (operations, issues, conflicts) for v in group]
        if (canonical_json_bytes(actual) != canonical_json_bytes(expected)
                or self.status != ("needs_information" if issues or conflicts else "normalized")):
            raise ValueError("Operation context does not match its supplied declarations and normalization rules")
        return self

    def assert_current(self, request: OperationContextRequest) -> None:
        request = OperationContextRequest.model_validate(request)
        if self.request.fingerprint() != request.fingerprint():
            raise ValueError("Stale operation context; dependent findings/content must be reassessed")


def normalize_operations(request: OperationContextRequest | dict) -> OperationContextResult:
    request = OperationContextRequest.model_validate(request)
    operations, issues, conflicts = _derive(request)
    return OperationContextResult(record_id=f"operation-context:{request.record_id}", revision=request.revision,
        request=request, operations=operations, issues=issues, conflicts=conflicts,
        status="needs_information" if issues or conflicts else "normalized")


def catalogue_input(catalogue: ActionCatalogue) -> OperationInput:
    """Expose existing canonical identities; do not create an action or infer a process."""
    catalogue = ActionCatalogue.model_validate(catalogue)
    entities = [*(EntityKey(kind="action", target_id=a.record_id) for a in catalogue.actions),
        *(EntityKey(kind="occurrence", target_id=i) for i in sorted(catalogue.model.occurrence_ids())),
        *(EntityKey(kind="joint", target_id=j.joint_id) for j in catalogue.model.joints),
        *(EntityKey(kind="group", target_id=g.group_id) for g in catalogue.model.groups)]
    definitions = {o.definition_id for o in (*catalogue.model.inputs.occurrences, *catalogue.model.authored_occurrences)}
    entities.extend(EntityKey(kind="part", target_id=i) for i in sorted(definitions))
    return OperationInput(record=catalogue.as_reference(), kind="canonical_actions",
        sources=catalogue.context.sources, entities=tuple(entities))


class DependentArtifact(ContractModel):
    kind: Literal["safety_finding", "content"]
    record: RecordReference
    operation_context: RecordReference


class ContextInvalidation(ContractModel):
    previous: RecordReference
    current: RecordReference
    invalidated: tuple[DependentArtifact, ...]
    reason: Literal["operation_context_changed", "unchanged"]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        changed = self.previous != self.current
        if (self.reason == "operation_context_changed") != changed or (not changed and self.invalidated):
            raise ValueError("Invalidation status disagrees with its context references")
        unique((d.record.record_id for d in self.invalidated), "invalidated artifact IDs")
        if any(d.operation_context != self.previous for d in self.invalidated):
            raise ValueError("Invalidated artifact must depend on the previous context")
        return self


def context_invalidation(previous: OperationContextResult, current: OperationContextResult,
                         dependents: tuple[DependentArtifact, ...]) -> ContextInvalidation:
    previous = OperationContextResult.model_validate(previous)
    current = OperationContextResult.model_validate(current)
    dependents = tuple(DependentArtifact.model_validate(d) for d in dependents)
    if previous.request.context.assembly_id != current.request.context.assembly_id:
        raise ValueError("Cannot compare operation contexts for different assemblies")
    unique((d.record.record_id for d in dependents), "dependent artifact IDs")
    if any(d.operation_context != previous.as_reference() for d in dependents):
        raise ValueError("Dependent artifact is not bound to the previous operation context")
    changed = previous.fingerprint() != current.fingerprint()
    return ContextInvalidation(previous=previous.as_reference(), current=current.as_reference(),
        invalidated=dependents if changed else (), reason="operation_context_changed" if changed else "unchanged")


def context_diagnostics(result: OperationContextResult, *, invalidation: ContextInvalidation | None = None):
    """Shared reporting payloads; Run records and diagnostic reporting owns storage/events."""
    from run_records import RunDiagnostic
    result = OperationContextResult.model_validate(result)
    affected = (dict(kind="assembly", target_id=result.request.context.assembly_id),)
    findings = [RunDiagnostic(code=i.code, severity="warning", message=f"{i.path}: {i.message}",
        affected=affected, sources=(result.as_reference(), *i.declarations), scope=result.validation_scope,
        recovery="Resolve supplied operation facts with their owning source; rerun normalization") for i in result.issues]
    findings.extend(RunDiagnostic(code="operation_conflict", severity="warning", message=f"Conflicting {c.field}: {c.values}",
        affected=affected, sources=(result.as_reference(), *c.declarations), scope=result.validation_scope,
        recovery="Source owners must resolve the disagreement; no declaration was selected as authoritative") for c in result.conflicts)
    if invalidation is not None:
        invalidation = ContextInvalidation.model_validate(invalidation)
        if invalidation.current != result.as_reference():
            raise ValueError("Invalidation report belongs to another operation context")
        if invalidation.reason == "operation_context_changed":
            findings.append(RunDiagnostic(code="operation_context_changed", severity="warning",
                message="Dependent safety findings and content require reassessment", affected=affected,
                sources=(invalidation.previous, invalidation.current, *(d.record for d in invalidation.invalidated)),
                scope=result.validation_scope, recovery="Recompute dependent findings/content; preserve earlier records as history"))
    return tuple(findings)


def operation_context_event(result: OperationContextResult, *, event_id: str, run_id: str,
                            attempt_id: str, timestamp: datetime, clock_session_id: str,
                            elapsed_ns: int, invalidation: ContextInvalidation | None = None):
    """Build an event for the existing RunStore; the caller owns run/clock identity."""
    from run_records import RunEvent
    result = OperationContextResult.model_validate(result)
    diagnostics = context_diagnostics(result, invalidation=invalidation)
    return RunEvent(event_id=event_id, run_id=run_id, owner_id=OWNER_ID,
        stage_id="normalize_operations", attempt_id=attempt_id, timestamp=timestamp,
        clock_session_id=clock_session_id, elapsed_ns=elapsed_ns, context=result.request.context,
        kind="progress", message=f"{BUBBLE_NAME}: {result.status}; engineering and safety validation not assessed",
        diagnostics=diagnostics, related_records=(result.as_reference(), result.request.as_reference(),
            *(i.record for i in result.request.inputs)))


def _validate_workflow_catalogue(request: OperationContextRequest, call) -> None:
    """Check the actual current owner artifact, not just unchanged raw sources.

    Dependency order is workflow order; revisions are opaque, not sortable.
    A recipe handoff carries its catalogue too. Earlier dependencies may remain
    as history, but cannot authorize older action facts for the current call.
    """
    current = None
    catalogue_ids = set()
    for dependency in call.dependencies:
        direct = dependency.catalogue
        recipe = dependency.recipe.catalogue if dependency.recipe else None
        if direct is not None and recipe is not None and direct.as_reference() != recipe.as_reference():
            raise ValueError("Workflow dependency supplies conflicting catalogue references")
        catalogue = direct if direct is not None else recipe
        if catalogue is not None:
            current = catalogue
            catalogue_ids.add(catalogue.record_id)
    supplied = tuple(i for i in request.inputs if i.kind == "canonical_actions" or i.record.record_id in catalogue_ids)
    if current is None:
        if supplied:
            raise ValueError("Canonical operation input requires the current workflow catalogue")
        return  # Early/manual source declarations may precede canonical actions.
    current.context.assert_current(call.context)
    expected = catalogue_input(current)
    entities = set(expected.entities)
    for source in supplied:
        if source.record != expected.record or not set(source.entities) <= entities:
            raise ValueError("Operation input differs from the current workflow catalogue or its identity inventory")
    for declaration in request.declarations:
        action_refs = declaration.dependencies + ((declaration.action,) if declaration.action else ())
        for ref in action_refs:
            if ref.owner != expected.record or EntityKey(kind=ref.kind,target_id=ref.target_id) not in entities:
                raise ValueError("Operation action/dependency must bind the current workflow catalogue")


def bind_operation_context(project: Callable, *, projection_revision: str):
    """Bind a source-owner projection to the existing workflow without changing it.

    The projection reads the invocation's captured sources/current owner results,
    returns a typed request bound to that exact call, and owns source extraction.
    No legacy file format or engineering mapping is guessed by this normalizer.
    """
    from work_instruction.plan import OwnerBinding, OwnerPayload, OwnerResponse, OwnerResult, WorkflowIssue
    if not projection_revision.strip():
        raise ValueError("The source projection needs an explicit implementation revision")

    def run(invocation):
        call = invocation.call
        if call.owner_id != OWNER_ID or call.operation not in {"early_context", "state_context"}:
            raise ValueError("Operation context normalizer requires its named workflow context call")
        stop = invocation.control.stop_reason()
        payloads, findings = (), ()
        ready = False
        outcome = stop
        if stop is None:
            request = OperationContextRequest.model_validate(project(invocation))
            request.context.assert_current(call.context)
            if request.invocation != call.as_reference():
                raise ValueError("Operation projection must bind the exact current workflow invocation")
            _validate_workflow_catalogue(request, call)
            result = normalize_operations(request)
            payloads = (OwnerPayload(record_id=f"payload:{result.record_id}", revision=result.revision,
                owner_schema=SCHEMA, data_json=canonical_json_bytes(result.model_dump(mode="json")).decode(),
                evidence=(request.as_reference(), result.as_reference(), *(i.record for i in request.inputs))),)
            findings = tuple(WorkflowIssue(code=d.code, owner_id=OWNER_ID, stage=call.operation,
                message=d.message, blocking=True) for d in context_diagnostics(result))
            stop = invocation.control.stop_reason()
            ready = result.status == "normalized" and stop is None
            outcome = stop or ("succeeded" if ready else "needs_information")
        return OwnerResponse(OwnerResult(record_id=f"ops-context:{call.record_id}", revision="1",
            owner_id=OWNER_ID, operation=call.operation, call=call.as_reference(), context=call.context,
            outcome=outcome, findings=findings, context_ready=ready, payloads=payloads))
    return OwnerBinding(f"{IMPLEMENTATION_REVISION}:projection:{projection_revision}", run)
