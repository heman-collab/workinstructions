"""Source-bound tool suggestions; capability, access and selection stay separate.

No CAD recognition, engineering settings calculation, access simulation or
approval occurs here. Composite ratings must document the exact adapter chain.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from math import ulp
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

import handling_fixture_context as inventory
import joining_engineering_calculations as calculation_owner
from work_instruction import assembly_interfaces as connections
from work_instruction import assembly_measurements as measurements
from work_instruction.assembly_contracts import ContractContext, RecordReference, RigidPose, VersionedRecord
from work_instruction.assembly_measurements import ConversionRequest, MeasurementObservation, QuantityTarget, convert_measurement
from work_instruction.contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, unique

BUBBLE_NAME = "Joining tooling requirements"
OWNER_ID = "joining_tooling"
SCHEMA = "joining-tooling/1"
Refs = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
FUNCTIONS = {"mechanical_fastening": "tightening", "welding": "welding",
             "adhesive_bonding": "dispensing", "interference_fit": "pressing"}
Criterion = Literal["available", "calibrated", "clear_access", "fewer_adapters", "task_suitability"]


class ToolingRecord(VersionedRecord):
    schema_version: Literal["joining-tooling/1"] = SCHEMA


class OperatingRequirement(ContractModel):
    role: Identifier
    setting: MeasurementObservation
    target: QuantityTarget
    maximum_absolute_error: MeasurementObservation | None
    # Explicit absence is permitted; omission never invents an accuracy limit.
    accuracy_basis: Text | None
    accuracy_evidence: tuple[RecordReference, ...] = ()
    calculation_job: RecordReference | None = None
    calculation_role: Identifier | None = None


class AccessScope(ContractModel):
    action: RecordReference
    state: RecordReference
    frame_id: Identifier
    joint_pose: RigidPose
    constraints: tuple[RecordReference, ...] = ()

    @model_validator(mode="after")
    def frame(self):
        if self.joint_pose.parent_frame_id != self.frame_id:
            raise ValueError("Access pose and assessment frame differ")
        return self


class ToolingJob(ToolingRecord):
    joint_id: Identifier
    query_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=2)]
    specification: RecordReference
    method: Text | None
    method_status: Literal["declared", "proposed", "unresolved", "conflicting"]
    evidence: tuple[RecordReference, ...]
    additional_functions: tuple[Identifier, ...] = ()
    required_interface: Text | None = None
    interface_evidence: tuple[RecordReference, ...] = ()
    operating_requirements: tuple[OperatingRequirement, ...] = ()
    settings_basis: Text | None = None
    settings_evidence: tuple[RecordReference, ...] = ()
    calibration_required: StrictBool | None = None
    calibration_basis: tuple[RecordReference, ...] = ()
    access_scope: AccessScope | None = None

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique(self.query_ids, "tooling connection queries")
        unique(self.occurrence_ids, "tooling physical occurrences")
        unique(self.additional_functions, "additional tooling functions")
        unique((r.role for r in self.operating_requirements), "operating requirement roles")
        return self


class DevicePort(ContractModel):
    device: RecordReference
    input_interface: Text | None
    output_interface: Text | None
    evidence: tuple[RecordReference, ...]


class CompositeRating(ContractModel):
    """Output rating declared for this complete ordered tool/adapter assembly."""
    role: Identifier
    minimum: MeasurementObservation
    maximum: MeasurementObservation
    maximum_absolute_error: MeasurementObservation | None
    evidence: Refs


class DatedStatus(ContractModel):
    status: Literal["confirmed", "negative", "unknown"]
    valid_from: datetime | None
    valid_until: datetime | None
    evidence: tuple[RecordReference, ...]
    basis: Text

    @model_validator(mode="after")
    def dates(self) -> Self:
        for value in (self.valid_from, self.valid_until):
            if value is not None and value.utcoffset() is None:
                raise ValueError("Status validity must include a timezone")
        if self.valid_from and self.valid_until and self.valid_from > self.valid_until:
            raise ValueError("Reversed status validity interval")
        if self.status != "unknown" and not self.evidence:
            raise ValueError("Known status requires original evidence")
        return self

    def at(self, instant: datetime) -> str:
        if self.status == "unknown" or self.valid_from is None or self.valid_until is None:
            return "unknown"
        if not self.valid_from <= instant <= self.valid_until:
            return "unknown"
        return self.status


class ToolCombination(ToolingRecord):
    tool: inventory.Device
    adapters: tuple[inventory.Device, ...] = ()
    ports: tuple[DevicePort, ...]
    functions: tuple[Identifier, ...]
    functions_complete: StrictBool
    ratings: tuple[CompositeRating, ...]
    evidence: tuple[RecordReference, ...]
    availability: DatedStatus
    calibration: DatedStatus
    # Supplied scope-specific suitability tiers, never generated scores.
    suitability: Literal["preferred", "acceptable", "unknown"] = "unknown"
    suitability_for: tuple[Identifier, ...] = ()
    suitability_evidence: tuple[RecordReference, ...] = ()

    @model_validator(mode="after")
    def chain(self) -> Self:
        if self.tool.kind != "tool" or any(d.kind != "adapter" for d in self.adapters):
            raise ValueError("Tool combinations require a tool followed by adapters")
        devices = (self.tool, *self.adapters)
        unique((d.record_id for d in devices), "tool/adapter identities")
        unique(((d.asset.kind, d.asset.owner.record_id, d.asset.target_id) for d in devices),
            "physical assets within a tool/adapter chain")
        if tuple(p.device for p in self.ports) != tuple(d.as_reference() for d in devices):
            raise ValueError("Port evidence must bind the exact ordered tool/adapter chain")
        unique(self.functions, "combination functions")
        unique((r.role for r in self.ratings), "composite rating roles")
        unique(self.suitability_for, "task suitability scopes")
        if self.suitability != "unknown" and (not self.suitability_for or not self.suitability_evidence):
            raise ValueError("Task suitability requires scoped source evidence")
        return self


class RankingPolicy(ToolingRecord):
    criteria: Annotated[tuple[Criterion, ...], Field(min_length=1)]
    max_evaluations: PositiveInteger
    max_access_attempts: NonnegativeInteger
    evidence: Refs

    @model_validator(mode="after")
    def criteria_unique(self):
        unique(self.criteria, "ranking criteria")
        return self


class AccessRequest(ToolingRecord):
    owner: Literal["state_specific_access_or_process_validation"] = "state_specific_access_or_process_validation"
    job: RecordReference
    combination: RecordReference
    connection_result: RecordReference
    scope: AccessScope
    geometry: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    authority: Literal["request_only_no_access_claim"] = "request_only_no_access_claim"


class AccessFeedback(ToolingRecord):
    request: AccessRequest
    status: Literal["clear", "blocked", "unknown"]
    coverage: Literal["complete", "partial", "unsupported"]
    evidence: Refs
    reason: Text


class ReviewedSelection(ToolingRecord):
    job: RecordReference
    combination: RecordReference
    reviewer_reference: Text
    evidence: Refs
    authority: Literal["supplied_review_provenance_not_authenticated_approval"] = "supplied_review_provenance_not_authenticated_approval"


class ToolingEngine(ContractModel):
    owner_sha256: Sha256
    inventory_sha256: Sha256
    calculations: calculation_owner.CalculationEngine


def engine_stamp() -> ToolingEngine:
    return ToolingEngine(owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        inventory_sha256=sha256(Path(inventory.__file__).read_bytes()).hexdigest(),
        calculations=calculation_owner.engine_stamp())


def evidence_references(value):
    """Walk supplied contracts without altering their evidence or authority."""
    if isinstance(value, RecordReference):
        yield value
    elif isinstance(value, ContractModel):
        for name in type(value).model_fields:
            yield from evidence_references(getattr(value, name))
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from evidence_references(item)


def _records(value):
    if isinstance(value, VersionedRecord):
        yield value
    if isinstance(value, ContractModel):
        for name in type(value).model_fields:
            yield from _records(getattr(value, name))
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _records(item)


def _access_request(request, job, combination):
    geometry = tuple(g for device in (combination.tool, *combination.adapters) for g in device.geometry)
    if job.access_scope is None or any(not d.geometry for d in (combination.tool, *combination.adapters)):
        return None
    # Preserve shared geometry references once; device identity stays in the chain.
    geometry = tuple(dict.fromkeys(geometry))
    return AccessRequest(record_id=job.record_id+":access:"+combination.record_id, revision=job.revision,
        job=job.as_reference(), combination=combination.as_reference(),
        connection_result=request.connections.as_reference(), scope=job.access_scope, geometry=geometry)


class ToolingRequest(ToolingRecord):
    context: ContractContext
    connections: connections.ConnectionResult
    calculations: calculation_owner.CalculationHandoff | None = None
    jobs: Annotated[tuple[ToolingJob, ...], Field(min_length=1)]
    combinations: tuple[ToolCombination, ...]
    policy: RankingPolicy
    as_of: datetime
    feedback: tuple[AccessFeedback, ...] = ()
    selections: tuple[ReviewedSelection, ...] = ()
    engine: ToolingEngine
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def bindings(self) -> Self:
        if self.as_of.utcoffset() is None:
            raise ValueError("Tool status evaluation time requires a timezone")
        parent = self.connections.request.context
        connections._same_context_inputs(parent, self.context)
        refs = {r.record_id: r for r in self.context.dependencies}
        for ref in (*parent.dependencies, self.connections.as_reference()):
            if refs.get(ref.record_id) != ref:
                raise ValueError("Missing/stale connection dependency")
        settings = {s.consumer_id: s for s in self.context.settings}
        if any(settings.get(s.consumer_id) != s for s in parent.settings):
            raise ValueError("Missing/stale inherited settings binding")
        if self.engine.calculations.connections_sha256 != self.connections.request.owner_sha256:
            raise ValueError("Stale connection implementation")
        if self.calculations:
            if self.calculations.consumer != BUBBLE_NAME or self.calculations.connections != self.connections.as_reference():
                raise ValueError("Calculation handoff has a different consumer or connection scope")
            if self.calculations.result.request.engine != self.engine.calculations:
                raise ValueError("Stale calculation implementation")
            connections._same_context_inputs(self.calculations.context, self.context)
            for ref in (*self.calculations.context.dependencies, self.calculations.as_reference()):
                if refs.get(ref.record_id) != ref:
                    raise ValueError("Missing/stale calculation dependency")
        unique((j.record_id for j in self.jobs), "tooling job IDs")
        unique((c.record_id for c in self.combinations), "tool combination IDs")
        # Identical physical combinations cannot gain extra ranks under aliases.
        unique((str(tuple(d.as_reference() for d in (c.tool, *c.adapters))) for c in self.combinations), "physical tool combinations")
        unique((str(tuple((d.asset.kind, d.asset.owner.record_id, d.asset.target_id)
            for d in (c.tool, *c.adapters))) for c in self.combinations),
            "physical asset chains; conflicting aliases must be reconciled")
        unique((f.request.job.record_id+":"+f.request.combination.record_id for f in self.feedback), "access attempts")
        unique((s.job.record_id for s in self.selections), "reviewed selection scopes")
        if len(self.feedback) > self.policy.max_access_attempts:
            raise ValueError("Supplied access feedback exceeds the explicit attempt budget")
        supplied = (self.jobs, self.combinations, self.policy, self.feedback, self.selections)
        records = tuple(_records(supplied))
        references = tuple(evidence_references(supplied))
        if len(records)+len(references) > self.max_records:
            raise ValueError("Tooling record budget exceeded; no input truncated")
        registry = {}
        for record in records:
            ref = record.as_reference()
            if ref.record_id in registry and registry[ref.record_id] != ref:
                raise ValueError("Mixed revisions or reused record identity")
            if ref.record_id in refs and refs[ref.record_id] != ref:
                raise ValueError("Embedded tooling record differs from its context reference")
            registry[ref.record_id] = ref
        for ref in references:
            if refs.get(ref.record_id) != ref:
                raise ValueError("Missing/stale tooling evidence: "+ref.record_id)
            if ref.record_id in registry and registry[ref.record_id] != ref:
                raise ValueError("Embedded record differs from current evidence")
        answers = {a.query.query_id: a for a in self.connections.answers}
        known = {o.original.occurrence_id for o in self.connections.request.scene.occurrences}
        for job in self.jobs:
            if not set(job.occurrence_ids) <= known:
                raise ValueError("Unknown physical occurrence in tooling scope")
            covered = set()
            for query_id in job.query_ids:
                if query_id not in answers:
                    raise ValueError("Unknown tooling connection query")
                answer = answers[query_id]
                pair = {answer.query.occurrence_a, answer.query.occurrence_b}
                if not pair <= set(job.occurrence_ids):
                    raise ValueError("Tooling job omits a connection endpoint")
                covered |= pair | {f.occurrence_id for f in answer.associated_fasteners}
            if not set(job.occurrence_ids) <= covered:
                raise ValueError("Tooling occurrence has no current connection association")
            for requirement in job.operating_requirements:
                if requirement.setting.attribution.subject_id not in {*job.occurrence_ids, job.joint_id}:
                    raise ValueError("Operating setting belongs to another physical subject")
                if requirement.setting.attribution.role != requirement.role:
                    raise ValueError("Operating setting role mismatch")
        jobs = {j.record_id: j for j in self.jobs}
        combos = {c.record_id: c for c in self.combinations}
        for item in (*self.feedback, *self.selections):
            target = item.request if isinstance(item, AccessFeedback) else item
            job, combo = jobs.get(target.job.record_id), combos.get(target.combination.record_id)
            if job is None or combo is None or job.as_reference() != target.job or combo.as_reference() != target.combination:
                raise ValueError("Stale or unknown access/selection target")
            if isinstance(item, AccessFeedback) and item.request != _access_request(self, job, combo):
                raise ValueError("Access feedback belongs to a different state, pose, geometry or source")
        return self


class CriterionEvidence(ContractModel):
    criterion: Criterion
    value: NonnegativeInteger
    reason: Text
    evidence: tuple[RecordReference, ...]


class CandidateAssessment(ContractModel):
    combination: RecordReference
    capability: Literal["eligible", "excluded", "unknown", "not_evaluated"]
    reasons: tuple[Text, ...]
    conversions: tuple[measurements.ConversionResult, ...]
    availability: Literal["confirmed", "negative", "unknown"]
    calibration: Literal["confirmed", "negative", "unknown", "not_required"]
    access: Literal["clear", "blocked", "unknown"]
    criteria: tuple[CriterionEvidence, ...]
    rank: PositiveInteger | None = None
    access_request: AccessRequest | None = None


class JobAssessment(ContractModel):
    job: RecordReference
    required_functions: tuple[Identifier, ...]
    candidates: tuple[CandidateAssessment, ...]
    suggested: tuple[RecordReference, ...]
    reviewed_selection: ReviewedSelection | None
    selection_conflicts: tuple[Text, ...]
    information_requests: tuple[Text, ...]


def _number(observation, target, expected_subject, purpose, conversions, issues, *, role):
    if observation.attribution.role != role:
        issues.append("Measurement engineering role mismatch: "+observation.record_id)
        return None
    if observation.attribution.subject_id != expected_subject or observation.attribution.purpose != purpose:
        issues.append("Measurement subject or purpose mismatch: "+observation.record_id)
        return None
    if observation.attribution.evidence_status not in {"declared", "verified"} or observation.unresolved_reason:
        issues.append("Unresolved measurement evidence: "+observation.record_id)
        return None
    converted = convert_measurement(ConversionRequest(record_id=observation.record_id+":tooling-normalization",
        revision=observation.revision, observation=observation, target=target))
    conversions.append(converted)
    if converted.status != "normalized":
        issues.extend(i.message for i in converted.issues)
        return None
    value = converted.quantity.normalized.value
    if observation.value != 0 and value == 0:
        issues.append("Numerical unit-conversion underflow: "+observation.record_id)
        return None
    return value


def _ambiguous_boundary(left, right, left_input, right_input):
    # Conversion resolution is not a manufacturing tolerance. Distinct units
    # at an indistinguishable boundary cannot prove compliance or rejection.
    return left_input.unit != right_input.unit and abs(left-right) <= ulp(left)+ulp(right)


def _job_gaps(request, job):
    issues = []
    base = FUNCTIONS.get(job.method)
    functions = tuple(dict.fromkeys((base,) + job.additional_functions)) if base else job.additional_functions
    if base is None:
        issues.append("Supply supported joining-method function requirements; method is unresolved/unsupported")
    if job.method_status != "declared" or not job.evidence:
        issues.append("Supply an evidenced declared joining method; CAD/proposed methods are insufficient")
    if job.required_interface is None or not job.interface_evidence:
        issues.append("Supply the required physical drive/process interface and its evidence")
    if not job.settings_basis or not job.settings_evidence:
        issues.append("Declare required operating settings, or an evidenced absence of numerical settings")
    if job.calibration_required is None or not job.calibration_basis:
        issues.append("Declare whether calibration is required, with applicable evidence")
    for req in job.operating_requirements:
        if not req.accuracy_basis or not req.accuracy_evidence:
            issues.append("Supply required accuracy or evidenced nonrequirement: "+req.role)
        if (req.calculation_job is None) != (req.calculation_role is None):
            issues.append("Calculation job and output role must be supplied together: "+req.role)
        if req.calculation_job:
            results = request.calculations.result.results if request.calculations else ()
            match = next((r for r in results if r.original.as_reference() == req.calculation_job), None)
            if match is None:
                issues.append("Missing current candidate calculation: "+req.role)
            elif match.original.query_id not in job.query_ids or match.original.selected_method != job.method:
                issues.append("Candidate calculation method/connection scope mismatch: "+req.role)
            elif match.original.case.hardware_occurrence_id != req.setting.attribution.subject_id:
                issues.append("Candidate calculation belongs to another physical hardware occurrence: "+req.role)
            elif match.assessment is None or match.assessment.status != "calculated":
                issues.append("Candidate calculation is unresolved: "+req.role)
            else:
                value = next((v for v in match.assessment.values if v.role == req.calculation_role), None)
                if value is None:
                    issues.append("Missing candidate calculated output: "+req.role)
                else:
                    converted = convert_measurement(ConversionRequest(record_id=req.setting.record_id+":calculated-comparison",
                        revision=req.setting.revision, observation=req.setting,
                        target=QuantityTarget(unit=value.quantity.unit, quantity_kind=value.quantity.quantity_kind)))
                    if converted.status != "normalized" or converted.quantity.normalized.value != value.quantity.value:
                        issues.append("Supplied and calculated settings differ or cannot be compared: "+req.role)
    return functions, issues


def _assess(request, job, combo, functions, job_gaps):
    unknown, excluded, conversions = list(job_gaps), [], []
    if not combo.evidence:
        unknown.append("Supply capability evidence for the exact complete tool/adapter combination")
    missing_functions = set(functions) - set(combo.functions)
    if missing_functions:
        (excluded if combo.functions_complete and combo.evidence else unknown).append("Missing documented functions: "+", ".join(sorted(missing_functions)))
    if any(d.gaps or d.restrictions for d in (combo.tool, *combo.adapters)):
        unknown.append("Resolve device gaps/restrictions against this joint and workplace")
    for index, port in enumerate(combo.ports):
        if not port.evidence or port.output_interface is None:
            unknown.append("Missing interface documentation: "+port.device.record_id)
        if index:
            prior = combo.ports[index-1]
            if port.input_interface is None:
                unknown.append("Missing adapter input interface")
            elif prior.output_interface is not None and prior.evidence and port.evidence and prior.output_interface != port.input_interface:
                excluded.append("Incompatible tool/adapter interface chain")
    final = combo.ports[-1]
    if job.required_interface and job.interface_evidence and final.output_interface and final.evidence and final.output_interface != job.required_interface:
        excluded.append("Tool output does not match the required joint interface")
    ratings = {r.role: r for r in combo.ratings}
    for req in job.operating_requirements:
        rating = ratings.get(req.role)
        if rating is None:
            unknown.append("Missing composite operating range: "+req.role)
            continue
        value = _number(req.setting, req.target, req.setting.attribution.subject_id, "physical_value", conversions, unknown, role=req.role)
        lower = _number(rating.minimum, req.target, combo.record_id, "physical_value", conversions, unknown, role=rating.role)
        upper = _number(rating.maximum, req.target, combo.record_id, "physical_value", conversions, unknown, role=rating.role)
        if lower is not None and upper is not None:
            if lower > upper:
                unknown.append("Contradictory composite operating range: "+req.role)
            elif value is not None:
                if (_ambiguous_boundary(value, lower, req.setting, rating.minimum)
                        or _ambiguous_boundary(value, upper, req.setting, rating.maximum)):
                    unknown.append("Unit-conversion resolution cannot establish operating range boundary: "+req.role)
                elif not lower <= value <= upper:
                    excluded.append("Required setting lies outside composite operating range: "+req.role)
        if req.maximum_absolute_error is not None:
            limit = _number(req.maximum_absolute_error, req.target, req.setting.attribution.subject_id, "manufacturing_tolerance", conversions, unknown, role=req.role)
            if rating.maximum_absolute_error is None:
                unknown.append("Missing composite accuracy: "+req.role)
            else:
                error = _number(rating.maximum_absolute_error, req.target, combo.record_id, "uncertainty", conversions, unknown, role=rating.role)
                if limit is not None and error is not None:
                    if limit < 0 or error < 0:
                        unknown.append("Negative absolute accuracy bound: "+req.role)
                    elif _ambiguous_boundary(error, limit, rating.maximum_absolute_error, req.maximum_absolute_error):
                        unknown.append("Unit-conversion resolution cannot establish accuracy boundary: "+req.role)
                    elif error > limit:
                        excluded.append("Composite accuracy does not satisfy requirement: "+req.role)
    availability = combo.availability.at(request.as_of)
    calibration = combo.calibration.at(request.as_of) if job.calibration_required is not False else "not_required"
    access_request = _access_request(request, job, combo)
    feedback = next((f for f in request.feedback if access_request and f.request == access_request), None)
    access = feedback.status if feedback and (feedback.coverage == "complete" or (feedback.coverage == "partial" and feedback.status == "blocked")) else "unknown"
    evidence = []
    for criterion in request.policy.criteria:
        if criterion == "available":
            value, reason, refs = (0 if availability == "confirmed" else 1), "Availability: "+availability, combo.availability.evidence
        elif criterion == "calibrated":
            value, reason, refs = (0 if calibration in {"confirmed", "not_required"} else 1), "Calibration: "+calibration, combo.calibration.evidence
        elif criterion == "clear_access":
            value, reason, refs = (0 if access == "clear" else 1), "State-specific access: "+access, feedback.evidence if feedback else ()
        elif criterion == "fewer_adapters":
            value, reason, refs = len(combo.adapters), "Documented adapter count: "+str(len(combo.adapters)), tuple(d.as_reference() for d in combo.adapters)
        else:
            suitability = combo.suitability if job.joint_id in combo.suitability_for else "unknown"
            value, reason, refs = {"preferred": 0, "acceptable": 1, "unknown": 2}[suitability], "Supplied task suitability: "+suitability, combo.suitability_evidence
        evidence.append(CriterionEvidence(criterion=criterion, value=value, reason=reason, evidence=refs))
    if availability != "confirmed": unknown_status = ["Availability: "+availability]
    else: unknown_status = []
    if calibration not in {"confirmed", "not_required"}: unknown_status.append("Calibration: "+calibration)
    if access != "clear": unknown_status.append("Physical access: "+access)
    capability = "excluded" if excluded else "unknown" if unknown else "eligible"
    return CandidateAssessment(combination=combo.as_reference(), capability=capability,
        reasons=tuple(excluded+unknown+unknown_status), conversions=tuple(conversions),
        availability=availability, calibration=calibration, access=access, criteria=tuple(evidence))


def _rankable(candidate):
    return candidate.capability == "eligible" and candidate.access != "blocked" and candidate.availability != "negative" and candidate.calibration != "negative"


def _derive(request):
    jobs, evaluations, remaining_access = [], 0, request.policy.max_access_attempts-len(request.feedback)
    for job in sorted(request.jobs, key=lambda j: j.record_id):
        functions, gaps = _job_gaps(request, job)
        candidates = []
        for combo in sorted(request.combinations, key=lambda c: c.record_id):
            if evaluations >= request.policy.max_evaluations:
                candidates.append(CandidateAssessment(combination=combo.as_reference(), capability="not_evaluated",
                    reasons=("Tool evaluation budget exhausted",), conversions=(), availability="unknown", calibration="unknown", access="unknown", criteria=()))
                continue
            evaluations += 1
            candidate = _assess(request, job, combo, functions, gaps)
            candidates.append(candidate)
        rank_keys = sorted({tuple(e.value for e in c.criteria) for c in candidates if _rankable(c)})
        candidates = tuple(c.validated_replace(rank=rank_keys.index(tuple(e.value for e in c.criteria))+1) if _rankable(c) else c for c in candidates)
        # Spend bounded access attempts in preference order, with stable ID
        # ordering only as a presentation tie-break, not a preference score.
        pending = {}
        combinations = {c.record_id: c for c in request.combinations}
        for candidate in sorted((c for c in candidates if c.rank is not None), key=lambda c: (c.rank, c.combination.record_id)):
            access_request = _access_request(request, job, combinations[candidate.combination.record_id])
            if candidate.access == "unknown" and access_request and not any(f.request == access_request for f in request.feedback) and remaining_access:
                pending[candidate.combination.record_id] = access_request
                remaining_access -= 1
        candidates = tuple(c.validated_replace(access_request=pending.get(c.combination.record_id)) for c in candidates)
        suggested = tuple(c.combination for c in candidates if c.rank == 1)
        selection = next((s for s in request.selections if s.job == job.as_reference()), None)
        conflicts = []
        if selection:
            selected = next(c for c in candidates if c.combination == selection.combination)
            if not _rankable(selected): conflicts.append("Reviewed tool intent conflicts with capability/access/status evidence; no automatic substitution")
            elif selected.access != "clear" or selected.availability != "confirmed" or selected.calibration not in {"confirmed", "not_required"}:
                conflicts.append("Reviewed tool intent retains unresolved access/availability/calibration conditions")
        info = list(gaps)
        if not suggested:
            info.append("Supply a documented "+("/".join(functions) or "joining")+" tool/adapter combination and missing capability data; no qualifying suggestion")
        for candidate in candidates:
            if candidate.capability in {"unknown", "not_evaluated"}:
                info.extend(candidate.combination.record_id+": "+reason for reason in candidate.reasons)
            if candidate.capability == "eligible" and candidate.access == "unknown":
                info.append(candidate.combination.record_id+": supply current tool geometry, action/state/pose and access evidence within the attempt budget")
        jobs.append(JobAssessment(job=job.as_reference(), required_functions=functions, candidates=candidates,
            suggested=suggested, reviewed_selection=selection, selection_conflicts=tuple(conflicts), information_requests=tuple(dict.fromkeys(info))))
    return tuple(jobs), evaluations


class ToolingResult(ToolingRecord):
    request: ToolingRequest
    jobs: tuple[JobAssessment, ...]
    evaluations: NonnegativeInteger
    coverage: Literal["all_supplied_combinations_evaluated", "evaluation_budget_exhausted"]
    authority: Literal["ranked_suggestions_not_selected_tool_or_production_approval"] = "ranked_suggestions_not_selected_tool_or_production_approval"

    @model_validator(mode="after")
    def replay(self) -> Self:
        jobs, evaluations = _derive(self.request)
        coverage = "all_supplied_combinations_evaluated" if evaluations == len(self.request.jobs)*len(self.request.combinations) else "evaluation_budget_exhausted"
        if (self.jobs, self.evaluations, self.coverage) != (jobs, evaluations, coverage):
            raise ValueError("Tool rankings, status or coverage differ from current evidence/policy")
        if (self.record_id, self.revision) != (self.request.record_id+":tooling", self.request.revision):
            raise ValueError("Tooling result identity mismatch")
        return self


def suggest_tools(request: ToolingRequest) -> ToolingResult:
    request = ToolingRequest.model_validate(request)
    if request.engine != engine_stamp():
        raise ValueError("Stale tooling/inventory/calculation implementation")
    jobs, evaluations = _derive(request)
    return ToolingResult(record_id=request.record_id+":tooling", revision=request.revision, request=request,
        jobs=jobs, evaluations=evaluations, coverage="all_supplied_combinations_evaluated" if evaluations == len(request.jobs)*len(request.combinations) else "evaluation_budget_exhausted")


def reload_tooling(serialized: str | bytes, current_request: ToolingRequest) -> ToolingResult:
    previous = ToolingResult.model_validate_json(serialized)
    if previous.request.as_reference() != current_request.as_reference():
        raise ValueError("Stale tooling request/source/state/policy/status time")
    current = suggest_tools(current_request)
    if previous.as_reference() != current.as_reference():
        raise ValueError("Tooling replay differs from saved result")
    return current


Consumer = Literal["Joining specification validator", "Joining specification handoff", "Handling, tooling and fixture context"]


class ToolingHandoff(ToolingRecord):
    consumer: Consumer
    result: ToolingResult
    authority: Literal["retain_rankings_reviewed_intent_and_unresolved_conditions"] = "retain_rankings_reviewed_intent_and_unresolved_conditions"

    @model_validator(mode="after")
    def identity(self):
        if (self.record_id, self.revision) != (self.result.record_id+":handoff:"+self.consumer, self.result.revision):
            raise ValueError("Tooling handoff identity mismatch")
        return self


def tooling_handoff(result: ToolingResult, current_request: ToolingRequest, consumer: Consumer) -> ToolingHandoff:
    result = reload_tooling(result.model_dump_json(), current_request)
    return ToolingHandoff(record_id=result.record_id+":handoff:"+consumer, revision=result.revision, consumer=consumer, result=result)


def reload_handoff(serialized: str | bytes, current_request: ToolingRequest, consumer: Consumer) -> ToolingHandoff:
    handoff = ToolingHandoff.model_validate_json(serialized)
    if handoff.consumer != consumer:
        raise ValueError("Tooling handoff belongs to another consumer")
    return tooling_handoff(handoff.result, current_request, consumer)
