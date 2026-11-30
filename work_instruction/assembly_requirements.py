"""Version-bound WI handoff for plan_contract, using routing_requirements.

The upstream owner compares supported part/feature properties. This boundary
binds evidence, preserves history, and checks supplied declarations/answers.
It neither verifies source bytes nor maps parts to physical occurrences.
"""
from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from .assembly_contracts import (
    ContractContext, InformationAnswer, InformationRequest, QuantityKind,
    RecordReference, SourceBinding, VersionedRecord, check_answer_binding,
)
from .assembly_measurements import (
    ConversionRequest, ConversionResult, MeasurementAttribution,
    MeasurementObservation, Purpose, QuantityTarget, convert_measurement,
)
from .contract_core import ContractModel, FiniteNumber, Identifier, Text, canonical_json_bytes, unique

SCHEMA = "work-instruction-requirements/1"
OWNER = "plan_contract"
ObservationStatus = Literal["measured", "declared", "inferred", "proposed", "verified", "conflicting", "unresolved", "rejected"]
HandoffStatus = Literal["declared", "proposed", "verified", "conflicting", "unresolved", "rejected"]
ReconciliationStatus = Literal["resolved", "provisional", "conflict", "unresolved"]


class RequirementsRecord(VersionedRecord):
    schema_version: Literal["work-instruction-requirements/1"] = SCHEMA


class RequirementSource(ContractModel):
    record: RecordReference
    binding: SourceBinding
    kind: Literal["bom", "cad", "engineering", "inference"]
    locator: Text | None = None


class RequirementObservation(RequirementsRecord):
    owner_id: Identifier
    property: Identifier
    quantity_kind: Literal["text"] | QuantityKind | None
    value: FiniteNumber | Text | None
    unit: Text | None
    status: ObservationStatus
    purpose: Purpose
    basis: Text
    sources: Annotated[tuple[RequirementSource, ...], Field(min_length=1)]
    verification_report: RecordReference | None = None
    representation: Literal["scalar", "range", "uncertainty", "unsupported"] = "scalar"
    supplied_expression: Text | None = None
    unresolved_reason: Text | None = None

    @model_validator(mode="after")
    def shape(self) -> Self:
        if self.quantity_kind == "text":
            if self.unit is not None or (self.value is not None and not isinstance(self.value, str)):
                raise ValueError("Text observations require text without a unit")
        elif isinstance(self.value, str):
            raise ValueError("Numeric observations cannot carry numeric strings or unparsed text")
        if self.representation == "scalar":
            if self.supplied_expression is not None:
                raise ValueError("Unparsed expressions require an explicit nonscalar representation")
        elif self.value is not None or self.supplied_expression is None:
            raise ValueError("Nonscalar observations preserve an expression without a replacement scalar")
        if self.status == "unresolved" and (self.value is not None or self.unresolved_reason is None):
            raise ValueError("Unresolved evidence requires a null value and an explanation")
        if self.status == "verified" and self.verification_report is None:
            raise ValueError("Verified evidence requires its supplied owner report")
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("Duplicate observation source/locator")
        return self


def handoff_status(status: ObservationStatus) -> HandoffStatus:
    """Measured means supplied measurement, not independent verification."""
    mapping = {"measured": "declared", "inferred": "proposed"}
    if status not in {"measured", "inferred", "proposed", "declared", "verified", "conflicting", "unresolved", "rejected"}:
        raise ValueError("Unsupported source evidence status")
    return mapping.get(status, status)


class RequirementIssue(ContractModel):
    code: Identifier
    path: Text
    message: Text


def _issue(code: str, path: str, message: str) -> RequirementIssue:
    return RequirementIssue(code=code, path=path, message=message)


def _exact(left, right) -> bool:
    def data(value):
        if isinstance(value, ContractModel):
            return value.model_dump(mode="json")
        if isinstance(value, (tuple, list)):
            return [data(item) for item in value]
        return value
    return canonical_json_bytes(data(left)) == canonical_json_bytes(data(right))


def _references(observation: RequirementObservation) -> tuple[RecordReference, ...]:
    refs = tuple(source.record for source in observation.sources)
    return refs + ((observation.verification_report,) if observation.verification_report else ())


def _binding_issues(sources: tuple[SourceBinding, ...], references: tuple[RecordReference, ...],
                    context: ContractContext, path: str) -> list[RequirementIssue]:
    issues = []
    current_sources = {s.source_id: s for s in context.sources}
    current_records = {r.record_id: r for r in context.dependencies}
    for source in sources:
        if current_sources.get(source.source_id) != source:
            issues.append(_issue("stale_or_missing_source", path, f"Source {source.source_id} revision/content hash is not current"))
    for record in references:
        if current_records.get(record.record_id) != record:
            issues.append(_issue("stale_or_missing_evidence", path, f"Evidence {record.record_id} revision/record fingerprint is not current"))
    return issues


class ResolutionDeclaration(RequirementsRecord):
    """A supplied owner's explicit selection; never an automatic source winner."""
    owner_id: Identifier
    property: Identifier
    considered_observations: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    selected_observation: RecordReference
    source_bindings: Annotated[tuple[SourceBinding, ...], Field(min_length=1)]
    evidence_references: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    provider_id: Identifier
    rationale: Text

    @model_validator(mode="after")
    def selection_shape(self) -> Self:
        unique((r.record_id for r in self.considered_observations), "considered observations")
        unique((s.source_id for s in self.source_bindings), "resolution sources")
        unique((r.record_id for r in self.evidence_references), "resolution evidence")
        if self.selected_observation not in self.considered_observations:
            raise ValueError("Selection must reference one of the considered observations")
        return self


class HistoricalConflict(ContractModel):
    prior_result: RecordReference
    part_id: Identifier
    part_revision: Text
    owner_id: Identifier
    property: Identifier
    observations: Annotated[tuple[RequirementObservation, ...], Field(min_length=1)]
    conflicting_observation_pairs: tuple[tuple[Identifier, Identifier], ...]
    kind_conflict: StrictBool
    declarations: tuple[ResolutionDeclaration, ...]

    @model_validator(mode="after")
    def history_scope(self) -> Self:
        ids = unique((o.record_id for o in self.observations), "historical observation IDs")
        if any((o.owner_id, o.property) != (self.owner_id, self.property) for o in self.observations):
            raise ValueError("Historical observations must retain their part/feature/property scope")
        if any(a == b or a not in ids or b not in ids for a, b in self.conflicting_observation_pairs):
            raise ValueError("Historical conflict pairs must refer to retained observations")
        if any((d.owner_id, d.property) != (self.owner_id, self.property) for d in self.declarations):
            raise ValueError("Historical declarations must retain the same property scope")
        return self


class RequirementsRequest(RequirementsRecord):
    context: ContractContext
    part_id: Identifier
    part_revision: Text
    feature_ids: tuple[Identifier, ...] = ()
    observations: tuple[RequirementObservation, ...] = ()
    resolutions: tuple[ResolutionDeclaration, ...] = ()
    history: tuple[HistoricalConflict, ...] = ()

    @model_validator(mode="after")
    def identities(self) -> Self:
        features = unique(self.feature_ids, "feature IDs")
        if self.part_id in features:
            raise ValueError("Part definitions and features must have distinct identities")
        unique((o.record_id for o in self.observations), "observation IDs")
        unique((d.record_id for d in self.resolutions), "resolution declaration IDs")
        unique((r.record_id for r in (*self.observations, *self.resolutions)), "observation/declaration record IDs")
        owners = features | {self.part_id}
        if any(o.owner_id not in owners for o in self.observations):
            raise ValueError("Observation must belong to this part or a declared feature, not an occurrence")
        groups = {(o.owner_id, o.property) for o in self.observations}
        if any((d.owner_id, d.property) not in groups for d in self.resolutions):
            raise ValueError("Resolution declaration must target an existing requirement group")
        if any(h.part_id != self.part_id for h in self.history):
            raise ValueError("History must belong to this part; historical features may have been removed")
        return self


class NormalizedRequirementObservation(ContractModel):
    original: RequirementObservation
    handoff_status: HandoffStatus
    conversion: ConversionResult | None
    normalized_value: FiniteNumber | Text | None
    normalized_unit: Text | None
    issues: tuple[RequirementIssue, ...]


class ResolutionAssessment(ContractModel):
    declaration: ResolutionDeclaration
    status: Literal["accepted_declaration", "unresolved"]
    issues: tuple[RequirementIssue, ...]


class ReconciledRequirement(ContractModel):
    owner_id: Identifier
    property: Identifier
    status: ReconciliationStatus
    comparison_status: ReconciliationStatus
    value: FiniteNumber | Text | None
    unit: Text | None
    quantity_kind: Literal["text"] | QuantityKind | None
    observations: Annotated[tuple[NormalizedRequirementObservation, ...], Field(min_length=1)]
    conflicting_observation_pairs: tuple[tuple[Identifier, Identifier], ...]
    kind_conflict: StrictBool
    resolutions: tuple[ResolutionAssessment, ...]
    issues: tuple[RequirementIssue, ...]
    evidence_state: Literal["supplied", "proposed", "unresolved"]
    engineering_suitability: Literal["not_assessed"] = "not_assessed"


def _normalized(observation: RequirementObservation, context: ContractContext, units: dict):
    """Return the WI observation and a supported upstream input, if possible."""
    from routing_requirements import Observation

    path = f"observations.{observation.record_id}"
    issues = _binding_issues(tuple(s.binding for s in observation.sources), _references(observation), context, path)
    conversion = None
    value = None
    unit = None
    kind = observation.quantity_kind
    if kind == "text" and observation.representation == "scalar":
        value = observation.value.strip() if observation.value is not None else None
    elif kind in units:
        attr = MeasurementAttribution(subject_id=observation.owner_id, role=observation.property,
            purpose=observation.purpose, basis=observation.basis,
            sources=tuple(dict.fromkeys(s.record for s in observation.sources)),
            evidence_status="declared" if observation.status == "measured" else observation.status,
            verification_report=observation.verification_report)
        measured = MeasurementObservation(record_id=observation.record_id, revision=observation.revision,
            value=observation.value, unit=observation.unit, quantity_kind=kind,
            representation=observation.representation, supplied_expression=observation.supplied_expression,
            unresolved_reason=observation.unresolved_reason, attribution=attr)
        conversion = convert_measurement(ConversionRequest(record_id=f"conversion:{observation.record_id}",
            revision=observation.revision, observation=measured, target=QuantityTarget(quantity_kind=kind, unit=units[kind])))
        issues.extend(_issue(i.code, f"{path}.{i.path}", i.message) for i in conversion.issues)
        if conversion.quantity is not None:
            value = conversion.quantity.normalized.value
            unit = units[kind]
    else:
        issues.append(_issue("unsupported_reconciliation_kind", path,
            "This upstream reconciliation owner supports text, length, mass, count, angle, area, volume and density; other meanings remain explicit"))
    if observation.representation != "scalar" and conversion is None:
        issues.append(_issue("unsupported_representation", path, "Range/uncertainty is retained without a scalar replacement"))
    if observation.status in {"unresolved", "rejected", "conflicting"} or observation.unresolved_reason is not None:
        issues.append(_issue("unresolved_evidence", path, observation.unresolved_reason or f"Source evidence is {observation.status}"))
    if observation.value is None and not any(i.code == "missing_value" for i in issues):
        issues.append(_issue("missing_value", path, "No known value was supplied"))

    upstream = None
    if value is not None and (kind == "text" or kind in units):
        record = dict(observation_id=observation.record_id, owner_id=observation.owner_id,
            property=observation.property, quantity_kind=kind, value=observation.value,
            unit=observation.unit, status="inferred" if observation.status in {"inferred", "proposed"} else "declared",
            basis=observation.basis, evidence=[dict(source=s.kind, reference=s.record.record_id, locator=s.locator) for s in observation.sources])
        try:
            Observation.model_validate(record)
            upstream = record
        except ValueError as exc:
            issues.append(_issue("unsupported_upstream_value", path, str(exc)))
    return NormalizedRequirementObservation(original=observation, handoff_status=handoff_status(observation.status),
        conversion=conversion, normalized_value=value, normalized_unit=unit, issues=tuple(issues)), upstream


def _resolution(declaration: ResolutionDeclaration, records: tuple[NormalizedRequirementObservation, ...],
                context: ContractContext) -> ResolutionAssessment:
    path = f"resolutions.{declaration.record_id}"
    issues = _binding_issues(declaration.source_bindings, declaration.evidence_references, context, path)
    expected = {r.original.record_id: r.original.as_reference() for r in records}
    if {r.record_id: r for r in declaration.considered_observations} != expected:
        issues.append(_issue("stale_resolution", path, "Declaration must bind every current observation revision/fingerprint in this property"))
    required_sources = {s.binding for r in records for s in r.original.sources}
    if not required_sources.issubset(set(declaration.source_bindings)):
        issues.append(_issue("incomplete_resolution_sources", path, "Declaration must bind all considered sources"))
    selected = next((r for r in records if r.original.as_reference() == declaration.selected_observation), None)
    if selected is None or selected.issues or selected.normalized_value is None:
        issues.append(_issue("unusable_selection", path, "Selected claim must be current and supported; a declaration cannot repair missing/invalid input"))
    # A stale competing observation cannot be suppressed by selecting a different source.
    if any(i.code.startswith("stale_or_missing") for r in records for i in r.issues):
        issues.append(_issue("stale_evidence_set", path, "Refresh the full evidence set before applying a resolution declaration"))
    return ResolutionAssessment(declaration=declaration, status="unresolved" if issues else "accepted_declaration", issues=tuple(issues))


def _reconcile(request: RequirementsRequest) -> tuple[ReconciledRequirement, ...]:
    from routing_requirements import UNITS, build_requirements

    groups: dict[tuple[str, str], list] = {}
    upstream_records = []
    for observation in request.observations:
        normalized, upstream = _normalized(observation, request.context, UNITS)
        groups.setdefault((observation.owner_id, observation.property), []).append(normalized)
        if upstream is not None:
            upstream_records.append(upstream)
    compared = build_requirements(dict(part_id=request.part_id, revision=request.part_revision,
        feature_ids=list(request.feature_ids), observations=upstream_records))
    comparisons = {(r["owner_id"], r["property"]): r for r in compared["requirements"]}
    requirements = []
    for key, items in groups.items():
        records = tuple(items)
        comparison = comparisons.get(key)
        kinds = {r.original.quantity_kind for r in records}
        issues = [i for r in records for i in r.issues]
        semantics = {(r.original.purpose, r.original.basis) for r in records}
        if len(semantics) != 1:
            issues.append(_issue("incompatible_comparison_basis", f"{key[0]}.{key[1]}",
                "Compare only the same physical purpose and basis; roundoff, tolerance, clearance and per-part/per-batch values are distinct"))
        pairs = tuple(tuple(p) for p in comparison["conflicting_observation_pairs"]) if comparison else ()
        kind_conflict = len(kinds) != 1
        explicit_conflict = any(r.original.status == "conflicting" for r in records)
        if pairs or kind_conflict or explicit_conflict:
            status = "conflict"
        elif issues or comparison is None:
            status = "unresolved"
        elif any(r.handoff_status == "proposed" for r in records):
            status = "provisional"
        else:
            status = comparison["status"]
        comparison_status = status
        value = comparison["value"] if comparison and status == "resolved" else None
        unit = UNITS.get(next(iter(kinds))) if len(kinds) == 1 else None
        assessments = tuple(_resolution(d, records, request.context) for d in request.resolutions if (d.owner_id, d.property) == key)
        accepted = [a for a in assessments if a.status == "accepted_declaration"]
        for a in assessments:
            issues.extend(a.issues)
        if any(a.status == "unresolved" for a in assessments):
            status, value = ("conflict" if pairs or kind_conflict or explicit_conflict else "unresolved"), None
        elif accepted:
            selections = {a.declaration.selected_observation for a in accepted}
            if len(selections) != 1:
                status, value = "conflict", None
                issues.append(_issue("conflicting_resolutions", f"{key[0]}.{key[1]}", "Competing declarations select different observations; no latest/source winner is chosen"))
            elif len(semantics) != 1 or kind_conflict:
                status, value = "conflict", None
                issues.append(_issue("incompatible_resolution", f"{key[0]}.{key[1]}", "Resolution cannot relabel quantity meaning, purpose or comparison basis"))
            else:
                selected = next(r for r in records if r.original.as_reference() in selections)
                status = "provisional" if selected.handoff_status == "proposed" else "resolved"
                value = selected.normalized_value if status == "resolved" else None
        requirements.append(ReconciledRequirement(owner_id=key[0], property=key[1], status=status,
            comparison_status=comparison_status, value=value, unit=unit,
            quantity_kind=next(iter(kinds)) if len(kinds) == 1 else None,
            observations=records, conflicting_observation_pairs=pairs, kind_conflict=kind_conflict,
            resolutions=assessments, issues=tuple(issues),
            evidence_state="supplied" if status == "resolved" else "proposed" if status == "provisional" else "unresolved"))
    return tuple(requirements)


class RequirementsResult(ContractModel):
    schema_version: Literal["work-instruction-requirements/1"] = SCHEMA
    request: RequirementsRequest
    requirements: tuple[ReconciledRequirement, ...]
    upstream_schema: Literal["stonair-routing-requirements-1"] = "stonair-routing-requirements-1"
    completeness: Literal["not_assessed"] = "not_assessed"
    validation_scope: Literal["evidence_reconciliation_only"] = "evidence_reconciliation_only"

    @model_validator(mode="after")
    def result_matches_inputs(self) -> Self:
        if not _exact(self.requirements, _reconcile(self.request)):
            raise ValueError("Reconciliation differs from its version-bound observations and declarations")
        return self

    def as_reference(self) -> RecordReference:
        return RecordReference(record_id=f"result:{self.request.record_id}", revision=self.request.revision, record_sha256=self.fingerprint())

    def assert_current(self, current_request: RequirementsRequest) -> None:
        current_request = RequirementsRequest.model_validate(current_request)
        self.request.context.assert_current(current_request.context)
        if not _exact(self.request, current_request):
            raise ValueError("Reconciliation is stale for the current observation/declaration/history snapshot")

    def conflict_history(self) -> tuple[HistoricalConflict, ...]:
        additions = tuple(HistoricalConflict(prior_result=self.as_reference(), owner_id=r.owner_id, property=r.property,
            part_id=self.request.part_id, part_revision=self.request.part_revision,
            observations=tuple(o.original for o in r.observations), conflicting_observation_pairs=r.conflicting_observation_pairs,
            kind_conflict=r.kind_conflict, declarations=tuple(a.declaration for a in r.resolutions))
            for r in self.requirements if r.comparison_status == "conflict" or r.status == "conflict" or r.resolutions)
        return self.request.history + additions


def reconcile_requirements(request: RequirementsRequest | dict) -> RequirementsResult:
    request = RequirementsRequest.model_validate(request)
    return RequirementsResult(request=request, requirements=_reconcile(request))


class RequirementAnswerRequest(RequirementsRecord):
    reconciliation: RequirementsResult
    current_context: ContractContext
    question: InformationRequest
    answer: InformationAnswer
    declaration: RequirementObservation
    proposed_revision: Text
    resolution_declaration: ResolutionDeclaration | None = None


class RequirementAnswerResult(ContractModel):
    schema_version: Literal["work-instruction-requirements/1"] = SCHEMA
    request: RequirementAnswerRequest
    question_id: Identifier
    owner_id: Literal["plan_contract"] = OWNER
    verdict: Literal["accepted", "rejected"]
    issues: tuple[RequirementIssue, ...]
    affected_dependencies: tuple[RecordReference, ...]
    evaluation: RequirementsResult | None
    evidence_status: Literal["declared"] = "declared"
    validation_scope: Literal["requirements_answer_only"] = "requirements_answer_only"

    @model_validator(mode="after")
    def verdict_matches_inputs(self) -> Self:
        issues, dependencies, evaluation = _answer(self.request)
        if (self.question_id != self.request.question.question_id or self.verdict != ("rejected" if issues else "accepted")
                or not _exact(self.issues, issues) or not _exact(self.affected_dependencies, dependencies)
                or not _exact(self.evaluation, evaluation)):
            raise ValueError("Answer verdict differs from its question, source versions or evaluated evidence")
        return self


def _answer(request: RequirementAnswerRequest):
    previous = request.reconciliation
    current = request.current_context
    question, answer, declaration = request.question, request.answer, request.declaration
    issues = []
    scope = (declaration.owner_id, declaration.property)
    records = tuple(o for o in previous.request.observations if (o.owner_id, o.property) == scope)
    dependencies = tuple(dict.fromkeys((previous.as_reference(), declaration.as_reference(),
        *(o.as_reference() for o in records), *(ref for o in (*records, declaration) for ref in _references(o)))))
    try:
        previous.request.context.assert_current(current)
        check_answer_binding(question, answer)
    except ValueError as exc:
        issues.append(_issue("stale_or_invalid_answer", "question/answer/context", str(exc)))
    if question.request != current.request or question.requesting_owner != OWNER:
        issues.append(_issue("wrong_question_owner_or_request", "question", "Question must belong to this requirements owner and the current instruction request"))
    if not any(a.kind in {"part", "input_field"} and a.object_id == declaration.owner_id and a.field == declaration.property for a in question.affected):
        issues.append(_issue("wrong_question_scope", "question.affected", "Question must explicitly identify this part/feature property"))
    sources = tuple(s.binding for o in (*records, declaration) for s in o.sources)
    question_sources = {s.source_id: s for s in question.source_bindings}
    if any(question_sources.get(s.source_id) != s for s in sources):
        issues.append(_issue("incomplete_question_sources", "question.source_bindings", "Question must bind all sources in the affected evidence set"))
    issues.extend(_binding_issues(question.source_bindings, answer.evidence_references, current, "answer"))
    if declaration.status != "declared" or declaration.verification_report is not None:
        issues.append(_issue("answer_evidence_promotion", "declaration.status", "An answer supplies a declaration, not verified evidence"))
    if not _exact(declaration.value, answer.value) or declaration.unit != answer.unit:
        # Pydantic quantity fields represent finite numeric scalars as floats;
        # integer answers may map to that same finite scalar, never bool/string.
        numeric_match = (type(answer.value) in {int, float} and type(declaration.value) is float
                         and declaration.value == answer.value and declaration.unit == answer.unit)
        if not numeric_match:
            issues.append(_issue("answer_value_mismatch", "declaration", "Declaration must preserve the supplied answer value and unit"))
    if set(s.record for s in declaration.sources) != set(answer.evidence_references):
        issues.append(_issue("answer_evidence_mismatch", "declaration.sources", "Declaration must preserve the answer's evidence references"))
    if answer.supersedes_answer_id is not None:
        issues.append(_issue("unsupported_answer_supersession", "answer.supersedes_answer_id", "Workflow must supply the retained predecessor and perform revision/invalidation before supersession"))
    if declaration.record_id in {o.record_id for o in previous.request.observations} or request.proposed_revision == previous.request.revision:
        issues.append(_issue("non_additive_answer", "declaration/proposed_revision", "Retain existing claims and use a new observation ID and reconciliation revision"))
    resolution = request.resolution_declaration
    if resolution is not None:
        if ((resolution.owner_id, resolution.property) != scope
                or resolution.selected_observation != declaration.as_reference()
                or resolution.provider_id != answer.provider_id
                or set(resolution.evidence_references) != set(answer.evidence_references)):
            issues.append(_issue("answer_resolution_mismatch", "resolution_declaration", "A question-bound resolution must explicitly select this declaration and retain the answer provider/evidence"))
    if issues:
        return tuple(issues), dependencies, None
    try:
        resolutions = previous.request.resolutions
        if resolution is not None:
            resolutions = tuple(d for d in resolutions if (d.owner_id, d.property) != scope) + (resolution,)
        proposed = previous.request.validated_replace(revision=request.proposed_revision,
            observations=(*previous.request.observations, declaration), history=previous.conflict_history(), resolutions=resolutions)
        evaluation = reconcile_requirements(proposed)
    except ValueError as exc:
        return (_issue("unsupported_declaration", "declaration", str(exc)),), dependencies, None
    affected = next(r for r in evaluation.requirements if (r.owner_id, r.property) == scope)
    if affected.status != "resolved":
        issues.append(_issue("unresolved_or_conflicting_answer", "declaration", "The submitted claim remains provisional, unresolved or contradictory; its evaluated evidence is retained"))
    return tuple(issues), dependencies, evaluation


def validate_requirement_answer(request: RequirementAnswerRequest | dict) -> RequirementAnswerResult:
    request = RequirementAnswerRequest.model_validate(request)
    issues, dependencies, evaluation = _answer(request)
    return RequirementAnswerResult(request=request, question_id=request.question.question_id,
        verdict="rejected" if issues else "accepted", issues=issues, affected_dependencies=dependencies, evaluation=evaluation)
