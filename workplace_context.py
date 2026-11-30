"""Workplace and exposure context (workplace_context).

Normalize supplied facts and dated evidence. This is not a site connection,
authentication service, hazard assessment, exposure model or work scheduler.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from itertools import combinations
from math import ulp
from typing import Annotated, Callable, Literal, Self

from pydantic import AfterValidator, Field, model_validator

from work_instruction.assembly_contracts import (
    ContractContext, RecordReference, SourceBinding, VersionedRecord, normalize_quantity,
)
from work_instruction.assembly_measurements import (
    ConversionRequest, ConversionResult, MeasurementObservation, QuantityTarget, convert_measurement,
)
from work_instruction.contract_core import ContractModel, Identifier, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Workplace and exposure context"
OWNER_ID = "workplace_context"
SCHEMA = "workplace-context/1"
IMPLEMENTATION_REVISION = "wi-workplace-context-1"
WORKFLOW_SCOPE_REVISION = "station-scope-1"


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Evidence times must include an explicit timezone")
    return value.astimezone(timezone.utc)


UtcTime = Annotated[datetime, AfterValidator(_utc)]
EntityKind = Literal["site", "station", "action", "equipment", "environment", "chemical", "product"]
FactCategory = Literal["location", "jurisdiction", "industry", "ventilation", "combustibles", "access", "space", "environment", "chemical", "exposure", "operating_condition", "restriction", "other"]


class ContextRecord(VersionedRecord):
    schema_version: Literal["workplace-context/1"] = SCHEMA


class EntityKey(ContractModel):
    kind: EntityKind
    target_id: Identifier


class EntityReference(EntityKey):
    owner: RecordReference


class WorkplaceScope(ContractModel):
    level: Literal["site", "station", "task"]
    site: EntityReference | None
    station: EntityReference | None = None
    task: EntityReference | None = None
    task_phase: Text | None = None

    @model_validator(mode="after")
    def identity_kinds(self) -> Self:
        for field, kind in (("site", "site"), ("station", "station"), ("task", "action")):
            ref = getattr(self, field)
            if ref is not None and ref.kind != kind:
                raise ValueError(f"{field} must retain its {kind} identity")
        if self.level == "site" and (self.station or self.task or self.task_phase):
            raise ValueError("Site scope cannot conceal station/task restrictions")
        if self.level == "station" and self.task:
            raise ValueError("A task identity requires task scope")
        return self


class WorkplaceInput(ContractModel):
    record: RecordReference
    kind: Literal["site_record", "cad", "engineering", "assessment", "sds", "readiness_record", "provider_record", "canonical_actions"]
    sources: Annotated[tuple[SourceBinding, ...], Field(min_length=1)]
    entities: tuple[EntityKey, ...] = ()

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique((s.source_id for s in self.sources), "workplace input sources")
        if len(set(self.entities)) != len(self.entities):
            raise ValueError("Duplicate typed workplace identity")
        return self


class EvidenceProvider(ContractModel):
    provider_id: Identifier
    role: Text
    organization: Text | None = None
    record: RecordReference
    responsibility_scope: WorkplaceScope
    authentication: Literal["not_performed"] = "not_performed"


class ValidityCondition(ContractModel):
    name: Identifier
    description: Text
    status: Literal["satisfied", "violated", "unknown"]
    evidence: tuple[RecordReference, ...] = ()


class ReviewTrigger(ContractModel):
    trigger_id: Identifier
    description: Text
    status: Literal["clear", "triggered", "unknown"]
    checked_at: UtcTime | None = None
    evidence: tuple[RecordReference, ...] = ()


class ValidityWindow(ContractModel):
    assessed_at: UtcTime | None
    basis: Text | None
    valid_from: UtcTime | None = None
    expires_at: UtcTime | None = None
    conditions: tuple[ValidityCondition, ...] = ()
    review_triggers: tuple[ReviewTrigger, ...] = ()

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique((c.name for c in self.conditions), "validity conditions")
        unique((t.trigger_id for t in self.review_triggers), "review triggers")
        return self


class FactDetails(ContractModel):
    kind: Literal["fact"] = "fact"
    category: FactCategory
    property: Identifier
    subject: EntityReference
    value: Text | None = None
    measurement: MeasurementObservation | None = None
    target: QuantityTarget | None = None
    product: EntityReference | None = None
    unsupported_reason: Text | None = None

    @model_validator(mode="after")
    def one_representation(self) -> Self:
        if self.value is not None and self.measurement is not None:
            raise ValueError("Use one explicit fact representation")
        if self.measurement is None and self.target is not None:
            raise ValueError("Unit target requires its original measurement")
        if self.measurement and self.measurement.attribution.subject_id != self.subject.target_id:
            raise ValueError("Measurement attribution differs from its typed subject")
        if self.product is not None and self.product.kind not in {"product", "chemical"}:
            raise ValueError("Product references must identify an actual product or chemical")
        return self


class ChemicalDetails(ContractModel):
    kind: Literal["chemical"] = "chemical"
    product: EntityReference
    product_identifier: Text | None
    manufacturer: Text | None
    chemical_identity: Text | None = None
    sds: RecordReference | None = None
    operating_exposure_conditions: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def product_kind(self) -> Self:
        if self.product.kind not in {"product", "chemical"}:
            raise ValueError("Chemical context requires a product/chemical identity")
        return self


class GeometryDetails(ContractModel):
    kind: Literal["geometry"] = "geometry"
    environment: EntityReference
    geometry: RecordReference | None
    availability: Literal["available", "unavailable", "excluded", "unsupported"]
    explanation: Text | None = None
    surfaces: tuple[RecordReference, ...] = ()
    restrictions: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def environment_kind(self) -> Self:
        if self.environment.kind != "environment":
            raise ValueError("Environment geometry requires its environment identity")
        return self


class AssessmentDetails(ContractModel):
    kind: Literal["assessment"] = "assessment"
    assessment_type: Literal["hazard", "exposure"]
    declared_status: Literal["assessed", "unassessed", "unsupported"]
    covered_scope: tuple[Identifier, ...]
    unassessed_scope: tuple[Identifier, ...] = ()
    unsupported_scope: tuple[Identifier, ...] = ()
    evidence: tuple[RecordReference, ...] = ()
    review: RecordReference | None = None
    review_scope: Text | None = None
    relevant_changes: tuple[Text, ...] = ()
    nonroutine_work: tuple[Text, ...] = ()
    operating_exposure_conditions: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def scopes_do_not_overlap(self) -> Self:
        unique((*self.covered_scope, *self.unassessed_scope, *self.unsupported_scope), "assessment scope topics")
        return self


class ReadinessDetails(ContractModel):
    kind: Literal["readiness"] = "readiness"
    evidence_type: Literal["training", "qualification", "permit", "inspection", "exposure", "other"]
    requirement_id: Identifier
    subject: RecordReference | None = None
    applicability: Literal["applicable", "not_applicable", "unresolved"]
    applicability_basis: Text | None
    applicability_evidence: tuple[RecordReference, ...] = ()
    declared_status: Text | None
    evidence: tuple[RecordReference, ...] = ()


Details = Annotated[FactDetails | ChemicalDetails | GeometryDetails | AssessmentDetails | ReadinessDetails, Field(discriminator="kind")]


class WorkplaceRecord(ContextRecord):
    source: RecordReference
    provider_id: Identifier | None
    scope: WorkplaceScope
    condition_basis: Literal["planned", "declared", "observed"]
    condition_scope: Text
    observed_at: UtcTime | None = None
    validity: ValidityWindow
    details: Details
    missing_facts: tuple[Text, ...] = ()
    conflicting_facts: tuple[Text, ...] = ()


class RequiredFact(ContractModel):
    category: FactCategory
    property: Identifier
    subject: EntityReference
    condition_basis: Literal["planned", "declared", "observed"]
    condition_scope: Text


class WorkplaceContextRequest(ContextRecord):
    context: ContractContext
    as_of: UtcTime
    scope: WorkplaceScope
    inputs: tuple[WorkplaceInput, ...]
    providers: tuple[EvidenceProvider, ...]
    records: tuple[WorkplaceRecord, ...]
    required_facts: tuple[RequiredFact, ...] = ()
    operation_context: RecordReference | None = None
    invocation: RecordReference | None = None

    @model_validator(mode="after")
    def bound_inputs(self) -> Self:
        unique((i.record.record_id for i in self.inputs), "current workplace input IDs")
        unique((p.provider_id for p in self.providers), "provider IDs")
        unique((r.record_id for r in self.records), "workplace record IDs")
        if len(set(self.required_facts)) != len(self.required_facts):
            raise ValueError("Duplicate required workplace fact")
        inputs = {i.record:i for i in self.inputs}
        sources = {s.source_id:s for s in self.context.sources}
        for item in self.inputs:
            if any(sources.get(s.source_id) != s for s in item.sources):
                raise ValueError("Workplace input has stale/missing source revision or hash")

        def walk(value):
            if isinstance(value, EntityReference):
                if value.owner not in inputs or EntityKey(kind=value.kind,target_id=value.target_id) not in inputs[value.owner].entities:
                    raise ValueError("Unknown or stale typed workplace identity")
            elif isinstance(value, RecordReference):
                if value not in inputs:
                    raise ValueError("Workplace evidence must reference an exact current source artifact")
            elif isinstance(value, ContractModel):
                for name in type(value).model_fields:
                    walk(getattr(value,name))
            elif isinstance(value, tuple):
                for item in value:
                    walk(item)
        # The invocation and prior operation result have distinct workflow-owned bindings.
        for value in (self.scope,self.providers,self.records,self.required_facts):
            walk(value)
        observations = {}
        for record in self.records:
            if isinstance(record.details,FactDetails):
                scope_field = {"site":"site","station":"station","action":"task"}.get(record.details.subject.kind)
                if scope_field and getattr(record.scope,scope_field) != record.details.subject:
                    raise ValueError("Fact subject differs from its declared site/station/task scope")
            if isinstance(record.details,FactDetails) and record.details.measurement:
                o = record.details.measurement
                old = observations.setdefault(o.record_id,o)
                if old.fingerprint() != o.fingerprint():
                    raise ValueError("Conflicting revisions of one workplace observation")
        return self


def _scope_missing(scope: WorkplaceScope) -> bool:
    return (scope.site is None or scope.level in {"station","task"} and scope.station is None
            or scope.level == "task" and (scope.task is None or scope.task_phase is None))


def _scope_relation(supplied: WorkplaceScope, requested: WorkplaceScope) -> str:
    if _scope_missing(supplied) or _scope_missing(requested):
        return "unresolved"
    if supplied.site != requested.site:
        return "outside_scope"
    if supplied.level in {"station","task"} and supplied.station != requested.station:
        return "outside_scope"
    if supplied.level == "task" and supplied.task != requested.task:
        return "outside_scope"
    if supplied.task_phase is not None and supplied.task_phase != requested.task_phase:
        return "outside_scope"
    return "applicable"


class ContextIssue(ContractModel):
    code: Identifier
    message: Text
    record: RecordReference | None = None
    blocking: bool = True


class RecordOutcome(ContractModel):
    record: RecordReference
    scope_status: Literal["applicable", "outside_scope", "unresolved"]
    validity_status: Literal["current_by_supplied_record", "expired", "not_yet_valid", "review_required", "unknown", "conflicting"]
    status: Literal["usable_supplied_context", "unresolved", "outside_scope", "not_applicable"]
    conversion: ConversionResult | None = None
    assessment_scope: Literal["not_an_assessment", "assessed_as_supplied", "partially_assessed", "unassessed", "unsupported"]


class ContextConflict(ContractModel):
    property: Text
    records: Annotated[tuple[RecordReference, ...], Field(min_length=2)]
    values: Annotated[tuple[Text, ...], Field(min_length=2)]
    resolution: Literal["unresolved"] = "unresolved"


def _validity(record: WorkplaceRecord, as_of: datetime):
    v = record.validity
    issues = []
    if v.assessed_at is None or v.basis is None:
        issues.append(("unknown_validity", "Assessment time and validity basis are required"))
    if v.assessed_at and (v.assessed_at > as_of or record.observed_at and record.observed_at > v.assessed_at):
        issues.append(("future_or_inconsistent_time", "Evidence observation/assessment dates are not coherent at the requested time"))
    if record.condition_basis == "observed" and record.observed_at is None:
        issues.append(("missing_observation_time", "Observed conditions require their actual supplied observation time"))
    if v.expires_at and ((v.valid_from and v.valid_from >= v.expires_at) or (v.assessed_at and v.assessed_at >= v.expires_at)):
        return "conflicting", [*issues,("conflicting_validity", "Expiry contradicts the supplied start/assessment date")]
    if v.expires_at and as_of >= v.expires_at:
        return "expired", [*issues,("expired_evidence", "Supplied validity period has expired")]
    if v.valid_from and as_of < v.valid_from:
        return "not_yet_valid", [*issues,("not_yet_valid", "Supplied validity period has not begun")]
    if not v.expires_at and not v.review_triggers:
        issues.append(("unknown_validity", "Supply expiry or an explicitly evaluated review trigger; validity is not indefinite"))
    for c in v.conditions:
        if c.status == "violated":
            return "review_required", [*issues,("validity_condition_changed", c.description)]
        if c.status != "satisfied" or not c.evidence:
            issues.append(("unknown_validity_condition", c.description))
    for t in v.review_triggers:
        if t.status == "triggered":
            return "review_required", [*issues,("review_triggered", t.description)]
        if (t.status != "clear" or not t.evidence or t.checked_at is None or t.checked_at > as_of
                or v.assessed_at and t.checked_at < v.assessed_at
                or v.expires_at is None and t.checked_at != as_of):
            issues.append(("unresolved_review_trigger", "Trigger-only validity needs an evidence-backed check at this as-of time: " + t.description))
    return ("unknown" if issues else "current_by_supplied_record"), issues


def _equal_values(a, b) -> bool:
    if a[2] is None or b[2] is None:
        return a[2] is b[2] and a[1] == b[1]
    x,y = a[2],b[2]
    if (x.normalized.quantity_kind,x.normalized.unit) != (y.normalized.quantity_kind,y.normalized.unit):
        return False
    if x.original.unit == y.original.unit:
        return x.original.value == y.original.value
    return abs(x.normalized.value-y.normalized.value) <= 8*max(ulp(x.normalized.value),ulp(y.normalized.value))


def _derive(request: WorkplaceContextRequest):
    outcomes,issues = [],[]
    claims = defaultdict(list)
    providers = {p.provider_id:p for p in request.providers}
    inputs = {i.record:i for i in request.inputs}

    def issue(code,message,record=None,blocking=True):
        issues.append(ContextIssue(code=code,message=message,record=record.as_reference() if record else None,blocking=blocking))

    if _scope_missing(request.scope):
        issue("missing_request_scope", "Supply the requested site/station/task identities and task phase")
    if not request.records:
        issue("missing_workplace_records", "No supplied workplace facts or assessments")
    for record in request.records:
        start = len(issues)
        scope = _scope_relation(record.scope,request.scope)
        active = scope != "outside_scope"
        validity, validity_issues = _validity(record,request.as_of)
        for code,message in validity_issues:
            issue(code,message,record,active)
        if scope != "applicable":
            issue("workplace_scope_"+scope, "Record does not establish the requested workplace scope",record,active)
        provider = providers.get(record.provider_id)
        if provider is None or _scope_relation(provider.responsibility_scope,record.scope) != "applicable":
            issue("missing_responsible_provider", "Establish the responsible site/equipment evidence provider for this scope",record,active)
        if inputs[record.source].kind == "cad" and record.condition_basis != "planned":
            issue("cad_not_observed_site_evidence", "CAD supplies planned geometry, not actual workplace conditions",record,active)
        for message in record.missing_facts:
            issue("source_missing_fact",message,record,active)
        for message in record.conflicting_facts:
            issue("source_conflict",message,record,active)
        detail = record.details
        conversion = None
        assessment_scope = "not_an_assessment"
        not_applicable = False
        claim_value = None
        quantity = None
        if isinstance(detail,FactDetails):
            if detail.unsupported_reason:
                issue("unsupported_fact",detail.unsupported_reason,record,active)
            if detail.value is None and detail.measurement is None:
                issue("missing_fact_value",detail.property,record,active)
            if detail.category == "chemical" and detail.product is None:
                issue("missing_chemical_identity", "A generic chemical name does not identify the actual product",record,active)
            claim_value = detail.value
            if detail.measurement is not None:
                o = detail.measurement
                if o.attribution.evidence_status in {"unresolved","conflicting","rejected"} or o.unresolved_reason:
                    issue("unresolved_measurement_evidence",o.unresolved_reason or o.attribution.evidence_status,record,active)
                if detail.target is None:
                    issue("missing_unit_target", "Supply explicit quantity meaning and conversion target",record,active)
                else:
                    conversion = convert_measurement(ConversionRequest(record_id=f"units:{record.fingerprint()}",
                        revision=record.revision,observation=o,target=detail.target))
                    for finding in conversion.issues:
                        issue(finding.code,finding.message,record,active)
                    if conversion.quantity:
                        quantity = normalize_quantity(conversion.quantity.original)
                        claim_value = canonical_json_bytes(quantity.normalized.model_dump(mode="json")).decode()
        elif isinstance(detail,ChemicalDetails):
            if detail.product_identifier is None or detail.manufacturer is None or detail.sds is None:
                issue("missing_product_or_sds", "Retain actual product identifier/manufacturer and current SDS reference",record,active)
            elif inputs[detail.sds].kind != "sds":
                issue("unsupported_sds_reference", "The supplied reference is not identified as an SDS artifact",record,active)
        elif isinstance(detail,GeometryDetails):
            if detail.availability != "available" or detail.geometry is None:
                issue("unassessed_environment_geometry",detail.explanation or detail.availability,record,active)
        elif isinstance(detail,AssessmentDetails):
            assessment_scope = detail.declared_status
            if detail.declared_status != "assessed":
                issue("assessment_"+detail.declared_status,"Assessment scope has not been established",record,active)
            elif not detail.evidence or not detail.review or not detail.review_scope or not detail.covered_scope:
                assessment_scope = "unassessed"
                issue("missing_assessment_evidence", "Status/reviewer labels alone do not establish reviewed assessment evidence or scope",record,active)
            else:
                assessment_scope = "partially_assessed" if detail.unassessed_scope or detail.unsupported_scope else "assessed_as_supplied"
            if detail.unassessed_scope or detail.unsupported_scope:
                issue("incomplete_assessment_scope", "Preserve unassessed/unsupported topics: " + ", ".join((*detail.unassessed_scope,*detail.unsupported_scope)),record,active)
        elif isinstance(detail,ReadinessDetails):
            if (detail.applicability == "unresolved" or not detail.applicability_basis or not detail.applicability_evidence):
                issue("unresolved_readiness_applicability", "Readiness evidence requires explicit applicable scope and its supplied basis",record,active)
            elif detail.applicability == "not_applicable":
                not_applicable = True
            elif not detail.evidence or detail.declared_status is None:
                issue("missing_readiness_evidence", "A submitted status label or provider name alone is not readiness evidence",record,active)
            if detail.evidence_type == "other":
                issue("unsupported_readiness", "Readiness evidence type needs its owner interpretation",record,active)
        unresolved = any(i.blocking for i in issues[start:])
        status = "outside_scope" if not active else "unresolved" if unresolved else "not_applicable" if not_applicable else "usable_supplied_context"
        outcomes.append(RecordOutcome(record=record.as_reference(),scope_status=scope,validity_status=validity,
            status=status,conversion=conversion,assessment_scope=assessment_scope))
        if isinstance(detail,FactDetails) and scope == "applicable":
            key = (detail.category,detail.property,detail.subject,detail.product,record.condition_basis,record.condition_scope)
            if detail.measurement:
                a = detail.measurement.attribution
                key += (a.role,a.purpose,a.basis)
            if claim_value is not None and validity == "current_by_supplied_record":
                claims[key].append((record.as_reference(),claim_value,quantity))
        if scope == "applicable" and validity == "current_by_supplied_record":
            if isinstance(detail,ChemicalDetails):
                for field in ("product_identifier","manufacturer","chemical_identity"):
                    value = getattr(detail,field)
                    if value is not None:
                        key = ("chemical",field,detail.product,record.condition_basis,record.condition_scope)
                        claims[key].append((record.as_reference(),value,None))
            elif isinstance(detail,ReadinessDetails) and detail.applicability != "unresolved" and detail.applicability_evidence and detail.applicability_basis:
                key = ("readiness",detail.requirement_id,detail.subject,detail.evidence_type,record.condition_basis,record.condition_scope)
                value = canonical_json_bytes([detail.applicability,detail.declared_status if detail.applicability == "applicable" else None]).decode()
                claims[key].append((record.as_reference(),value,None))
    conflicts = tuple(ContextConflict(property=f"{key[0]}:{key[1]}",records=tuple(r for r,_,_ in values),values=tuple(v for _,v,_ in values))
        for key,values in claims.items() if any(not _equal_values(a,b) for a,b in combinations(values,2)))
    conflicting_records = {ref for conflict in conflicts for ref in conflict.records}
    outcomes = [o.validated_replace(status="unresolved") if o.record in conflicting_records else o for o in outcomes]
    chemical_products = {r.details.product for r,o in zip(request.records,outcomes)
        if isinstance(r.details,ChemicalDetails) and o.status == "usable_supplied_context"}
    for index,(record,outcome) in enumerate(zip(request.records,outcomes)):
        if (isinstance(record.details,FactDetails) and record.details.product
                and outcome.scope_status == "applicable" and record.details.product not in chemical_products):
            issue("unresolved_product_context", "Chemical/exposure fact lacks applicable current product/SDS context",record)
            outcomes[index] = outcome.validated_replace(status="unresolved")
    present = {RequiredFact(category=r.details.category,property=r.details.property,subject=r.details.subject,
        condition_basis=r.condition_basis,condition_scope=r.condition_scope)
        for r,o in zip(request.records,outcomes) if isinstance(r.details,FactDetails) and o.status == "usable_supplied_context"}
    for need in request.required_facts:
        if need not in present:
            issue("missing_required_fact",f"No usable supplied {need.condition_basis} fact: {need.category}:{need.property} for {need.subject.target_id}")
    if request.records and not any(o.status == "usable_supplied_context" for o in outcomes):
        issue("no_usable_workplace_context", "No applicable current supplied context was established")
    return tuple(outcomes),tuple(issues),conflicts


class WorkplaceContextResult(ContextRecord):
    implementation_revision: Literal["wi-workplace-context-1"] = IMPLEMENTATION_REVISION
    request: WorkplaceContextRequest
    records: tuple[RecordOutcome, ...]
    issues: tuple[ContextIssue, ...]
    conflicts: tuple[ContextConflict, ...]
    status: Literal["normalized", "needs_information"]
    validation_scope: Literal["supplied_workplace_facts_dates_units_and_scope_only"] = "supplied_workplace_facts_dates_units_and_scope_only"
    evidence_authentication: Literal["not_performed"] = "not_performed"
    live_verification: Literal["not_performed"] = "not_performed"
    safety_assessment: Literal["not_performed"] = "not_performed"

    @model_validator(mode="after")
    def exact_derivation(self) -> Self:
        records,issues,conflicts = _derive(self.request)
        def encoded(groups):
            return canonical_json_bytes([[v.model_dump(mode="json") for v in group] for group in groups])
        if (encoded((self.records,self.issues,self.conflicts)) != encoded((records,issues,conflicts))
                or self.status != ("needs_information" if conflicts or any(i.blocking for i in issues) else "normalized")):
            raise ValueError("Workplace result differs from supplied facts, dates, scope or normalization rules")
        return self

    def assert_current(self, request: WorkplaceContextRequest) -> None:
        request = WorkplaceContextRequest.model_validate(request)
        if self.request.fingerprint() != request.fingerprint():
            raise ValueError("Stale workplace context; reevaluate changed facts, scope and as-of time")


def normalize_workplace_context(request: WorkplaceContextRequest | dict) -> WorkplaceContextResult:
    request = WorkplaceContextRequest.model_validate(request)
    records,issues,conflicts = _derive(request)
    return WorkplaceContextResult(record_id=f"workplace-context:{request.record_id}",revision=request.revision,
        request=request,records=records,issues=issues,conflicts=conflicts,
        status="needs_information" if conflicts or any(i.blocking for i in issues) else "normalized")


class DependentArtifact(ContractModel):
    record: RecordReference
    workplace_context: RecordReference
    owner_id: Literal["cad_osha", "handling_context", "wi_execution", "wi_output", "wi_generate"]


class ContextInvalidation(ContractModel):
    previous: RecordReference
    current: RecordReference
    invalidated: tuple[DependentArtifact, ...]

    @model_validator(mode="after")
    def binding(self) -> Self:
        unique((d.record.record_id for d in self.invalidated), "invalidated downstream records")
        if self.previous == self.current and self.invalidated or any(d.workplace_context != self.previous for d in self.invalidated):
            raise ValueError("Invalidation must bind changed workplace context and its actual dependent records")
        return self


def context_invalidation(previous: WorkplaceContextResult, current: WorkplaceContextResult,
                         dependents: tuple[DependentArtifact, ...]) -> ContextInvalidation:
    previous = WorkplaceContextResult.model_validate(previous)
    current = WorkplaceContextResult.model_validate(current)
    dependents = tuple(DependentArtifact.model_validate(d) for d in dependents)
    if previous.request.context.assembly_id != current.request.context.assembly_id:
        raise ValueError("Cannot invalidate across unrelated assemblies")
    if any(d.workplace_context != previous.as_reference() for d in dependents):
        raise ValueError("Dependent artifact is not bound to the previous workplace context")
    return ContextInvalidation(previous=previous.as_reference(),current=current.as_reference(),
        invalidated=dependents if previous.fingerprint() != current.fingerprint() else ())


def context_diagnostics(result: WorkplaceContextResult, *, invalidation: ContextInvalidation | None = None):
    from run_records import RunDiagnostic
    result = WorkplaceContextResult.model_validate(result)
    affected = (dict(kind="assembly",target_id=result.request.context.assembly_id),)
    diagnostics = [RunDiagnostic(code=i.code,severity="warning" if i.blocking else "information",message=i.message,
        affected=affected,sources=(result.as_reference(),*((i.record,) if i.record else ())),scope=result.validation_scope,
        recovery="Ask the responsible site/equipment evidence provider; reassess current scope and validity") for i in result.issues]
    diagnostics.extend(RunDiagnostic(code="workplace_fact_conflict",severity="warning",message=f"Conflicting {c.property}: {c.values}",
        affected=affected,sources=(result.as_reference(),*c.records),scope=result.validation_scope,
        recovery="Resolve the supplied disagreement; no safe/current value was selected") for c in result.conflicts)
    if invalidation is not None:
        invalidation = ContextInvalidation.model_validate(invalidation)
        if invalidation.current != result.as_reference():
            raise ValueError("Invalidation belongs to another workplace result")
        if invalidation.previous != invalidation.current:
            diagnostics.append(RunDiagnostic(code="workplace_context_changed",severity="warning",message="Reassess dependent findings/content; retain earlier evidence as history",
                affected=affected,sources=(invalidation.previous,invalidation.current,*(d.record for d in invalidation.invalidated)),
                scope=result.validation_scope,recovery="Recompute registered downstream results before reuse"))
    return tuple(diagnostics)


def workplace_context_event(result: WorkplaceContextResult, *, event_id: str,run_id: str,attempt_id: str,
                            timestamp: datetime,clock_session_id: str,elapsed_ns: int,
                            invalidation: ContextInvalidation | None = None):
    from run_records import RunEvent
    result = WorkplaceContextResult.model_validate(result)
    return RunEvent(event_id=event_id,run_id=run_id,owner_id=OWNER_ID,stage_id="normalize_workplace_context",
        attempt_id=attempt_id,timestamp=timestamp,clock_session_id=clock_session_id,elapsed_ns=elapsed_ns,
        context=result.request.context,kind="progress",message=f"{BUBBLE_NAME}: {result.status}; no authentication/live verification/safety assessment",
        diagnostics=context_diagnostics(result,invalidation=invalidation),
        related_records=(result.as_reference(),result.request.as_reference(),*(i.record for i in result.request.inputs)))


def _workflow_bindings(request: WorkplaceContextRequest, call) -> None:
    from operation_context import OperationContextResult, SCHEMA as OPS_SCHEMA
    operation = None
    catalogue = None
    for dependency in call.dependencies:
        if dependency.catalogue is not None and dependency.recipe is not None and dependency.catalogue.as_reference() != dependency.recipe.catalogue.as_reference():
            raise ValueError("Conflicting current workflow catalogue references")
        if dependency.catalogue is not None:
            catalogue = dependency.catalogue
        if dependency.recipe is not None:
            catalogue = dependency.recipe.catalogue
        if dependency.owner_id == "ops_context":
            payloads = [p for p in dependency.payloads if p.owner_schema == OPS_SCHEMA]
            if len(payloads) > 1:
                raise ValueError("Ambiguous operation context payloads")
            operation = OperationContextResult.model_validate_json(payloads[0].data_json) if payloads else None
    if request.operation_context != (operation.as_reference() if operation else None):
        raise ValueError("Workplace context must bind the actual current operation-context result")
    if operation:
        operation.request.context.assert_current(call.context)
        if request.scope.task:
            matches = [d for d in operation.request.declarations if d.action and d.action.model_dump() == request.scope.task.model_dump()]
            if request.scope.station is None or not any(d.station and d.station.model_dump() == request.scope.station.model_dump()
                       and d.task_phase == request.scope.task_phase for d in matches):
                raise ValueError("Workplace task/station/phase differs from current operation context")
        elif request.scope.level == "station" and request.scope.station is not None:
            stations = [d for d in operation.request.declarations if d.station is not None]
            matches = [d for d in stations if d.station.model_dump() == request.scope.station.model_dump()]
            # Early site facts may precede known operation stations/phases. Once
            # known, they must agree; later context rounds require a real match.
            if not matches:
                if stations or call.operation != "early_context":
                    raise ValueError("Workplace station/phase has no matching current operation context")
            elif request.scope.task_phase is not None:
                phases = [d.task_phase for d in matches if d.task_phase is not None]
                if request.scope.task_phase not in phases and (phases or call.operation != "early_context"):
                    raise ValueError("Workplace station/phase differs from current operation context")
    if catalogue and request.scope.task:
        catalogue.context.assert_current(call.context)
        if request.scope.task.owner != catalogue.as_reference() or request.scope.task.target_id not in {a.record_id for a in catalogue.actions}:
            raise ValueError("Workplace task must bind the current workflow catalogue")


def bind_workplace_context(project: Callable, *, projection_revision: str):
    """Bind an explicit source-owner projection; no default site parser/connection."""
    from work_instruction.plan import OwnerBinding,OwnerPayload,OwnerResponse,OwnerResult,WorkflowIssue
    if not projection_revision.strip():
        raise ValueError("Source projection needs its explicit implementation revision")
    def run(invocation):
        call = invocation.call
        if call.owner_id != OWNER_ID or call.operation not in {"early_context","state_context"}:
            raise ValueError("Workplace and exposure context requires its named workflow call")
        stop = invocation.control.stop_reason()
        payloads,findings = (),()
        ready = False
        outcome = stop
        if stop is None:
            request = WorkplaceContextRequest.model_validate(project(invocation))
            request.context.assert_current(call.context)
            if request.invocation != call.as_reference():
                raise ValueError("Workplace projection must bind this exact workflow invocation")
            _workflow_bindings(request,call)
            result = normalize_workplace_context(request)
            payloads = (OwnerPayload(record_id=f"payload:{result.record_id}",revision=result.revision,owner_schema=SCHEMA,
                data_json=canonical_json_bytes(result.model_dump(mode="json")).decode(),
                evidence=(request.as_reference(),result.as_reference(),*(i.record for i in request.inputs))),)
            findings = tuple(WorkflowIssue(code=d.code,owner_id=OWNER_ID,stage=call.operation,message=d.message,
                blocking=d.severity != "information") for d in context_diagnostics(result))
            stop = invocation.control.stop_reason()
            ready = result.status == "normalized" and stop is None
            outcome = stop or ("succeeded" if ready else "needs_information")
        return OwnerResponse(OwnerResult(record_id=f"workplace:{call.record_id}",revision="1",owner_id=OWNER_ID,
            operation=call.operation,call=call.as_reference(),context=call.context,outcome=outcome,
            findings=findings,context_ready=ready,payloads=payloads))
    return OwnerBinding(f"{IMPLEMENTATION_REVISION}:{WORKFLOW_SCOPE_REVISION}:projection:{projection_revision}",run)
