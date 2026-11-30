"""Validate supplied joining declarations against explicit current requirements.

Completeness is a declaration check, never physical suitability, WPS qualification
or production approval. Recognition, calculations and tool suggestions have their
own owners; this module only consumes their version-bound evidence.
"""
from __future__ import annotations

from hashlib import sha256
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import RLock
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

import joining_engineering_calculations as calculation_owner
import joining_tooling_requirements as tooling_owner
from . import assembly_interfaces as connection_owner
from .assembly_contracts import ContractContext, RecordReference, SourceBinding, VersionedRecord
from .assembly_measurements import ConversionRequest, ConversionResult, MeasurementObservation, QuantityTarget, convert_measurement
from .contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, unique
from .planning_settings import SettingsSnapshot, SetValue

BUBBLE_NAME = "Joining specification validator"
OWNER_ID = "wi_joint_rules"
Refs = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
SUPPORTED_METHODS = frozenset(tooling_owner.FUNCTIONS)
_VERIFIED_RESULTS = OrderedDict()
_VERIFIED_LOCK = RLock()
_VERIFY_ONLY = ContextVar("joining_verify_only", default=False)
_VERIFIED_LIMIT = 1024


@contextmanager
def verified_result_only():
    """Consumer boundary: verify exact owner-known bytes, never evaluate rules.

    Cold/evicted artifacts require explicit reload_validation by the owner first.
    No caller-supplied checksum or serialized flag can grant verification status.
    """
    token = _VERIFY_ONLY.set(True)
    try:
        yield
    finally:
        _VERIFY_ONLY.reset(token)


def _remember_result(result):
    digest = result.fingerprint()
    with _VERIFIED_LOCK:
        _VERIFIED_RESULTS[digest] = None
        _VERIFIED_RESULTS.move_to_end(digest)
        while len(_VERIFIED_RESULTS) > _VERIFIED_LIMIT:
            _VERIFIED_RESULTS.popitem(last=False)


def _known_result(result):
    digest = result.fingerprint()
    with _VERIFIED_LOCK:
        if digest not in _VERIFIED_RESULTS:
            return False
        _VERIFIED_RESULTS.move_to_end(digest)
        return True
WELD_FIELDS = ("process", "material_grade", "thickness_range", "joint_preparation", "weld_type",
    "weld_size", "weld_length", "weld_location", "filler_consumables", "position", "operating_limits",
    "preheat_interpass", "inspection_criteria")


class JoiningRecord(VersionedRecord):
    schema_version: Literal["joining-specifications/1"] = "joining-specifications/1"


class SpecificationField(JoiningRecord):
    name: Identifier
    text: Text | None = None
    measurement: MeasurementObservation | None = None
    status: Literal["declared", "proposed", "unresolved", "conflicting", "not_required"]
    basis: Text | None
    evidence: tuple[RecordReference, ...]

    @model_validator(mode="after")
    def representation(self):
        if self.text is not None and self.measurement is not None:
            raise ValueError("A specification field cannot hide competing text and numeric representations")
        if self.status == "not_required" and (self.text is not None or self.measurement is not None):
            raise ValueError("A nonrequirement must not carry an operating value")
        return self


class RequiredSpecification(ContractModel):
    name: Identifier
    kind: Literal["text", "quantity"]
    target: QuantityTarget | None = None
    expected_text: Text | None = None
    allow_not_required: StrictBool = False
    tool_setting: StrictBool = False
    evidence: Refs
    calculation_job: RecordReference | None = None
    calculation_role: Identifier | None = None

    @model_validator(mode="after")
    def target_kind(self):
        if (self.kind == "quantity") != (self.target is not None):
            raise ValueError("Quantity requirements need explicit dimensions/units; text requirements cannot have them")
        if self.expected_text is not None and self.kind != "text":
            raise ValueError("Expected text applies only to text requirements")
        if (self.calculation_job is None) != (self.calculation_role is None):
            raise ValueError("Calculation comparison requires both job and output role")
        return self


class HardwareAllocation(ContractModel):
    occurrence_id: Identifier
    role: Text | None
    evidence: tuple[RecordReference, ...]


class ProcedureDeclaration(JoiningRecord):
    source_bindings: tuple[SourceBinding, ...]
    applicable_joint_ids: tuple[Identifier, ...]
    occurrence_ids: tuple[Identifier, ...]
    applicability: Literal["declared_applicable", "not_applicable", "unresolved"]
    evidence: tuple[RecordReference, ...]
    fields: tuple[SpecificationField, ...]
    requirements: tuple[RequiredSpecification, ...] = ()
    qualification_required: StrictBool | None
    qualification: RecordReference | None = None
    qualification_basis: tuple[RecordReference, ...] = ()

    @model_validator(mode="after")
    def distinct(self):
        unique(self.applicable_joint_ids, "procedure joint identities")
        unique(self.occurrence_ids, "procedure physical members")
        unique((r.name for r in self.requirements), "procedure requirement names")
        unique((s.source_id for s in self.source_bindings), "procedure source bindings")
        return self


class ToolingAcceptance(ContractModel):
    required: StrictBool
    selected_tool_required: StrictBool
    access_required_now: StrictBool
    availability_required_now: StrictBool
    calibration_required_now: StrictBool
    evidence: Refs


class JoiningSpecification(JoiningRecord):
    joint_id: Identifier
    query_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=2)]
    method: Text | None
    method_status: Literal["declared", "proposed", "unresolved", "conflicting"]
    source_bindings: tuple[SourceBinding, ...]
    evidence: tuple[RecordReference, ...]
    intended_behavior: Literal["fixed", "moving", "detachable", "unresolved"]
    behavior_evidence: tuple[RecordReference, ...]
    hardware: tuple[HardwareAllocation, ...] = ()
    fields: tuple[SpecificationField, ...] = ()
    requirements: tuple[RequiredSpecification, ...] = ()
    requirements_complete: StrictBool | None
    requirements_basis: tuple[RecordReference, ...]
    tooling: ToolingAcceptance | None
    procedure: ProcedureDeclaration | None = None

    @model_validator(mode="after")
    def identities(self):
        unique(self.query_ids, "joining query IDs")
        unique(self.occurrence_ids, "joint occurrence IDs")
        unique((r.name for r in self.requirements), "declared specification requirements")
        unique((s.source_id for s in self.source_bindings), "joining source bindings")
        return self


class ValidationEngine(ContractModel):
    owner_sha256: Sha256
    tooling: tooling_owner.ToolingEngine


def engine_stamp():
    return ValidationEngine(owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), tooling=tooling_owner.engine_stamp())


def _limit(settings):
    subset = settings.for_consumer(OWNER_ID)
    if subset.issues:
        raise ValueError("Joining validator settings have unresolved requirements")
    selected = next(s.selection for s in subset.settings if s.key == "solver.max_evaluations")
    if not isinstance(selected, SetValue) or type(selected.value) is not int or selected.value <= 0:
        raise ValueError("Joining validator needs an explicit positive evaluation budget")
    return selected.value


class ValidationRequest(JoiningRecord):
    context: ContractContext
    connections: connection_owner.ConnectionResult
    specifications: Annotated[tuple[JoiningSpecification, ...], Field(min_length=1)]
    calculations: calculation_owner.CalculationHandoff | None = None
    tooling: tooling_owner.ToolingHandoff | None = None
    settings: SettingsSnapshot
    engine: ValidationEngine
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def binding(self) -> Self:
        parent = self.connections.request.context
        connection_owner._same_context_inputs(parent, self.context)
        refs = {r.record_id: r for r in self.context.dependencies}
        sources = {s.source_id: s for s in self.context.sources}
        bindings = {s.consumer_id: s for s in self.context.settings}
        for setting in parent.settings:
            if bindings.get(setting.consumer_id) != setting:
                raise ValueError("Missing/stale inherited validator settings")
        if self.settings != self.connections.request.settings:
            raise ValueError("Validator and connection settings differ")
        subset = self.settings.for_consumer(OWNER_ID)
        binding = bindings.get(OWNER_ID)
        if binding is None or (binding.snapshot_sha256, binding.relevant_settings_sha256) != (self.settings.fingerprint(), subset.relevant_fingerprint()):
            raise ValueError("Missing/stale joining validator settings binding")
        _limit(self.settings)
        parents = [self.connections]
        contexts = [parent]
        if self.engine.tooling.calculations.connections_sha256 != self.connections.request.owner_sha256:
            raise ValueError("Stale connection implementation")
        if self.calculations:
            if self.calculations.consumer != BUBBLE_NAME or self.calculations.connections != self.connections.as_reference():
                raise ValueError("Calculation handoff has another consumer/connection scope")
            if self.calculations.result.request.engine != self.engine.tooling.calculations:
                raise ValueError("Stale calculation implementation")
            parents.append(self.calculations)
            contexts.append(self.calculations.context)
        if self.tooling:
            if self.tooling.consumer != BUBBLE_NAME or self.tooling.result.request.connections.as_reference() != self.connections.as_reference():
                raise ValueError("Tooling handoff has another consumer/connection scope")
            if self.tooling.result.request.engine != self.engine.tooling:
                raise ValueError("Stale tooling implementation")
            parents.append(self.tooling)
            contexts.append(self.tooling.result.request.context)
        for context in contexts:
            connection_owner._same_context_inputs(context, self.context)
            for ref in context.dependencies:
                if refs.get(ref.record_id) != ref:
                    raise ValueError("Missing/stale inherited validation evidence")
        for record in parents:
            if refs.get(record.record_id) != record.as_reference():
                raise ValueError("Missing/stale validation parent")
        unique((s.record_id for s in self.specifications), "joining specification IDs")
        records = tuple(tooling_owner._records(self.specifications))
        references = tuple(tooling_owner.evidence_references(self.specifications))
        if len(records)+len(references) > self.max_records:
            raise ValueError("Joining validation input record budget exceeded")
        registry = {}
        for record in records:
            ref = record.as_reference()
            if ref.record_id in registry and registry[ref.record_id] != ref:
                raise ValueError("Mixed revisions or reused specification record identity")
            if ref.record_id in refs and refs[ref.record_id] != ref:
                raise ValueError("Embedded specification differs from its context reference")
            registry[ref.record_id] = ref
        for ref in references:
            if refs.get(ref.record_id) != ref or (ref.record_id in registry and registry[ref.record_id] != ref):
                raise ValueError("Missing/stale specification evidence: "+ref.record_id)
        for spec in self.specifications:
            for source in (*spec.source_bindings, *(spec.procedure.source_bindings if spec.procedure else ())):
                if sources.get(source.source_id) != source:
                    raise ValueError("Missing/stale specification source binding")
        return self


class Finding(ContractModel):
    code: Identifier
    severity: Literal["incomplete", "conflicting"]
    path: Text
    message: Text
    evidence: tuple[RecordReference, ...] = ()


class SpecificationAssessment(ContractModel):
    original: JoiningSpecification
    status: Literal["complete", "incomplete", "conflicting", "not_evaluated"]
    findings: tuple[Finding, ...]
    conversions: tuple[ConversionResult, ...]
    eligible_hardware: tuple[Identifier, ...]
    tooling_job: RecordReference | None
    authority: Literal["complete_only_against_supplied_requirements_not_physical_or_production_approval"] = "complete_only_against_supplied_requirements_not_physical_or_production_approval"


def _fields(request, spec, fields, requirements, path, findings, conversions):
    def issue(code, message, severity="incomplete", name="fields"):
        findings.append(Finding(code=code, severity=severity, path=path+"."+name, message=message))
    grouped = {}
    for field in fields:
        grouped.setdefault(field.name, []).append(field)
        if not field.basis or not field.evidence:
            issue("missing_field_provenance", "Supply field basis and original evidence", name=field.name)
        if field.status == "conflicting":
            issue("conflicting_field", "Conflicting supplied specification retained", "conflicting", field.name)
        elif field.status not in {"declared", "not_required"}:
            issue("unconfirmed_field", "Proposed/unresolved field is not a supplied engineering declaration", name=field.name)
        if field.status == "declared" and field.text is None and field.measurement is None:
            issue("missing_field_value", "Supply a specification value", name=field.name)
        if field.measurement:
            observation = field.measurement
            if observation.attribution.subject_id not in {*spec.occurrence_ids, spec.joint_id}:
                issue("measurement_subject", "Specification measurement belongs to another physical subject", "conflicting", field.name)
            if observation.attribution.role != field.name:
                issue("measurement_role", "Specification measurement role differs from field name", "conflicting", field.name)
            if observation.attribution.evidence_status not in {"declared", "verified"} or observation.unresolved_reason:
                issue("measurement_evidence", "Specification measurement needs usable evidence", name=field.name)
            if observation.attribution.purpose != "physical_value":
                issue("measurement_purpose", "Specification requires physical engineering values", name=field.name)
            if observation.unit is None or observation.quantity_kind is None:
                issue("missing_field_units", "Every supplied numeric field requires explicit dimensions and units", name=field.name)
            else:
                checked = convert_measurement(ConversionRequest(record_id=field.record_id+":supplied-units", revision=field.revision,
                    observation=observation, target=QuantityTarget(unit=observation.unit, quantity_kind=observation.quantity_kind)))
                conversions.append(checked)
                if checked.status != "normalized":
                    issue("invalid_field_quantity", "Supplied numeric field is unsupported or unresolved", name=field.name)
    for name, values in grouped.items():
        if len(values) > 1:
            issue("competing_fields", "Competing declarations for one field are retained", "conflicting", name)
    for required in requirements:
        values = grouped.get(required.name, ())
        if not values:
            issue("missing_required_field", "Supply required specification: "+required.name, name=required.name)
            continue
        if len(values) != 1:
            continue
        field = values[0]
        if field.status == "not_required":
            if not required.allow_not_required:
                issue("required_field_waived", "Required specification cannot be waived by this declaration", "conflicting", required.name)
            continue
        if required.kind == "text":
            if field.text is None:
                issue("required_text", "Supply the required text declaration", name=required.name)
            elif required.expected_text is not None and field.text != required.expected_text:
                issue("text_conflict", "Supplied text disagrees with the declared requirement", "conflicting", required.name)
        elif field.measurement is None:
            issue("required_quantity", "Supply a measured quantity with explicit units", name=required.name)
        else:
            conversion = convert_measurement(ConversionRequest(record_id=field.record_id+":validation-units", revision=field.revision,
                observation=field.measurement, target=required.target))
            conversions.append(conversion)
            if conversion.status != "normalized":
                issue("invalid_required_units", "Required dimensions/units cannot be normalized: "+"; ".join(i.message for i in conversion.issues), name=required.name)
        if required.calculation_job:
            results = request.calculations.result.results if request.calculations else ()
            calculated = next((r for r in results if r.original.as_reference() == required.calculation_job), None)
            if calculated is None or calculated.status != "calculated" or calculated.assessment is None:
                issue("missing_calculation", "Required candidate calculation is missing/unresolved/not evaluated", name=required.name)
                continue
            original = calculated.original
            if calculated.assessment.criterion == "not_satisfied":
                issue("failed_calculation_criterion", "Linked calculation fails its supplied engineering requirement; original result retained", "conflicting", required.name)
            member_output = (original.case.method in {"side_bearing_pressure/1", "annular_bearing_pressure/1"}
                and required.calculation_role in {"average_bearing_pressure", "projected_bearing_area"})
            subject = original.case.member_occurrence_id if member_output else original.case.hardware_occurrence_id
            if original.query_id not in spec.query_ids or original.selected_method != spec.method or field.measurement is None or subject != field.measurement.attribution.subject_id:
                issue("calculation_scope", "Calculation method, physical subject or connection scope differs", "conflicting", required.name)
                continue
            value = next((v for v in calculated.assessment.values if v.role == required.calculation_role), None)
            if value is None:
                issue("missing_calculated_output", "Required calculated output role is absent", name=required.name)
                continue
            comparison = convert_measurement(ConversionRequest(record_id=field.record_id+":calculation-comparison", revision=field.revision,
                observation=field.measurement, target=QuantityTarget(unit=value.quantity.unit, quantity_kind=value.quantity.quantity_kind)))
            conversions.append(comparison)
            if comparison.status != "normalized":
                issue("unresolved_calculated_comparison", "Supplied/calculated values cannot be compared", name=required.name)
            elif comparison.quantity.normalized.value != value.quantity.value:
                issue("supplied_calculated_conflict", "Supplied and calculated values differ; both originals retained without replacement", "conflicting", required.name)


def _reconcile_procedure(request, spec, findings, conversions):
    """Reconcile overlapping declarations and both sets of supplied requirements."""
    joint = {f.name: f for f in spec.fields}
    procedure = {f.name: f for f in spec.procedure.fields}
    shared = joint.keys() & procedure.keys()
    for name in sorted(shared):
        left, right = joint[name], procedure[name]
        differs = left.status != right.status or (left.text is None) != (right.text is None)
        if left.text is not None and right.text is not None:
            differs |= left.text != right.text
        if (left.measurement is None) != (right.measurement is None):
            differs = True
        elif left.measurement and right.measurement:
            a, b = left.measurement, right.measurement
            if a.unit is None or a.quantity_kind is None:
                differs = True
            else:
                conversion = convert_measurement(ConversionRequest(record_id=right.record_id+":joint-comparison", revision=right.revision,
                    observation=b, target=QuantityTarget(unit=a.unit, quantity_kind=a.quantity_kind)))
                conversions.append(conversion)
                differs |= (conversion.status != "normalized" or a.value != conversion.quantity.normalized.value
                    or a.attribution.subject_id != b.attribution.subject_id or a.attribution.role != b.attribution.role)
        if differs:
            findings.append(Finding(code="joint_procedure_conflict", severity="conflicting", path=spec.record_id+".procedure."+name,
                message="Joint and procedure declarations disagree; both originals retained", evidence=(*left.evidence, *right.evidence)))
    _fields(request, spec, tuple(procedure[n] for n in sorted(shared)), tuple(r for r in spec.requirements if r.name in shared),
        spec.record_id+".procedure_against_joint", findings, conversions)
    _fields(request, spec, tuple(joint[n] for n in sorted(shared)), tuple(r for r in spec.procedure.requirements if r.name in shared),
        spec.record_id+".joint_against_procedure", findings, conversions)


def _tooling(request, spec, findings):
    def issue(code, message, severity="incomplete"):
        findings.append(Finding(code=code, severity=severity, path=spec.record_id+".tooling", message=message))
    acceptance = spec.tooling
    required_settings = {r.name for r in (*spec.requirements, *(spec.procedure.requirements if spec.procedure else ())) if r.tool_setting}
    if acceptance is None:
        issue("missing_tooling_requirements", "Declare applicable tooling and selection/access/status requirements")
        return None
    if not acceptance.required:
        if required_settings:
            issue("tooling_requirement_conflict", "Tooling is waived despite explicitly required tool settings", "conflicting")
        return None
    if request.tooling is None:
        issue("missing_tooling", "Supply current tooling requirements and capability results")
        return None
    tool_request = request.tooling.result.request
    jobs = [j for j in tool_request.jobs if j.joint_id == spec.joint_id]
    if len(jobs) != 1:
        issue("missing_or_competing_tooling", "Require one current tooling job for this whole joint")
        return None
    job = jobs[0]
    if job.specification != spec.as_reference() or job.method != spec.method or set(job.occurrence_ids) != set(spec.occurrence_ids) or set(job.query_ids) != set(spec.query_ids):
        issue("tooling_specification_conflict", "Tooling targets another specification revision/method/whole-joint scope", "conflicting")
        return job.as_reference()
    fields = {}
    for field in (*spec.fields, *(spec.procedure.fields if spec.procedure else ())):
        fields.setdefault(field.name, []).append(field)
    if required_settings - {r.role for r in job.operating_requirements}:
        issue("missing_tooling_settings", "Tooling omitted required operating settings: "+", ".join(sorted(required_settings - {r.role for r in job.operating_requirements})))
    for requirement in job.operating_requirements:
        matching = fields.get(requirement.role, ())
        # Preserve every original; reconciliation separately rejects disagreements.
        # The setting must bind one original, not invent a merged observation.
        if not matching or all(field.measurement != requirement.setting for field in matching):
            issue("tooling_setting_conflict", "Tooling setting does not retain the exact supplied specification observation: "+requirement.role, "conflicting")
    row = next(r for r in request.tooling.result.jobs if r.job == job.as_reference())
    eligible = [c for c in row.candidates if c.capability == "eligible"]
    if row.reviewed_selection:
        eligible = [c for c in eligible if c.combination == row.reviewed_selection.combination]
    elif acceptance.selected_tool_required:
        issue("missing_reviewed_tool", "A ranked suggestion does not satisfy the required explicit reviewed choice")
    if not eligible:
        issue("missing_capable_tool", "No capability-eligible documented tool combination")
    else:
        def current(candidate):
            return ((not acceptance.access_required_now or candidate.access == "clear")
                and (not acceptance.availability_required_now or candidate.availability == "confirmed")
                and (not acceptance.calibration_required_now or candidate.calibration == "confirmed"))
        if not any(current(c) for c in eligible):
            issue("unresolved_tool_conditions", "Required current access/availability/calibration conditions are not established")
        if row.reviewed_selection and any(c.access == "blocked" or c.availability == "negative" or c.calibration == "negative" for c in eligible):
            issue("reviewed_tool_conflict", "Reviewed tool intent conflicts with current tool/access evidence", "conflicting")
    return job.as_reference()


def _derive(request):
    claims, joint_ids = {}, {}
    for spec in request.specifications:
        joint_ids.setdefault(spec.joint_id, []).append(spec.record_id)
        for hardware in spec.hardware:
            claims.setdefault(hardware.occurrence_id, []).append(spec.record_id)
    known = {o.original.occurrence_id: o for o in request.connections.request.scene.occurrences}
    answers = {a.query.query_id: a for a in request.connections.answers}
    rows = []
    for index, spec in enumerate(request.specifications):
        findings, conversions = [], []
        def issue(code, message, severity="incomplete"):
            findings.append(Finding(code=code, severity=severity, path=spec.record_id, message=message))
        if index >= _limit(request.settings):
            rows.append(SpecificationAssessment(original=spec, status="not_evaluated", findings=(Finding(code="evaluation_budget", severity="incomplete",
                path=spec.record_id, message="Specification evaluation budget exhausted"),), conversions=(), eligible_hardware=(), tooling_job=None))
            continue
        if len(joint_ids[spec.joint_id]) > 1:
            issue("competing_joint_declarations", "Multiple declarations target the same whole joint", "conflicting")
        if not spec.source_bindings or not spec.evidence:
            issue("missing_specification_provenance", "Supply engineering source bindings and declaration evidence")
        if spec.method_status == "conflicting":
            issue("conflicting_method", "Joining method conflicts remain unresolved", "conflicting")
        elif spec.method_status != "declared" or spec.method not in SUPPORTED_METHODS:
            issue("missing_supported_method", "Supply a supported explicit engineering method; CAD contact is insufficient")
        if spec.intended_behavior == "unresolved" or not spec.behavior_evidence:
            issue("missing_behavior", "Declare intended fixed, moving or detachable behavior with evidence")
        if spec.requirements_complete is not True or not spec.requirements_basis:
            issue("missing_requirement_scope", "Supply an explicit complete applicable requirements declaration")
        if not set(spec.occurrence_ids) <= set(known):
            issue("unknown_physical_occurrence", "Whole-joint scope contains unknown physical occurrences", "conflicting")
        for occurrence in spec.occurrence_ids:
            if occurrence in known and known[occurrence].original.effective_configuration_state != "active":
                issue("inactive_or_unknown_configuration", "Physical joint member is suppressed or has unresolved configuration")
        covered, adjacency = set(), {o: set() for o in spec.occurrence_ids}
        for query_id in spec.query_ids:
            answer = answers.get(query_id)
            if answer is None:
                issue("unknown_connection_query", "Joint references an unknown connection query", "conflicting")
                continue
            pair = {answer.query.occurrence_a, answer.query.occurrence_b}
            if not pair <= set(spec.occurrence_ids):
                issue("connection_scope_conflict", "Whole joint omits a referenced connection endpoint", "conflicting")
            if answer.status != "answered":
                issue("unassessed_connection", "Connection query was not evaluated")
            associated = {f.occurrence_id for f in answer.associated_fasteners}
            covered |= pair | associated
            local = (pair | associated) & set(spec.occurrence_ids)
            for occurrence in local: adjacency[occurrence].update(local - {occurrence})
        if not set(spec.occurrence_ids) <= covered:
            issue("unassociated_joint_members", "Whole-joint members lack current connection association", "conflicting")
        reached, pending = set(), [spec.occurrence_ids[0]]
        while pending:
            item = pending.pop()
            if item in reached: continue
            reached.add(item)
            pending.extend(adjacency[item]-reached)
        if reached != set(spec.occurrence_ids):
            issue("disconnected_joint_scope", "Declared multi-part joint contains disconnected connection scopes", "conflicting")
        if spec.method == "mechanical_fastening" and not spec.hardware:
            issue("missing_hardware", "Declare the physical fastening hardware for the whole joint")
        for hardware in spec.hardware:
            if hardware.occurrence_id not in spec.occurrence_ids:
                issue("hardware_scope", "Hardware occurrence is outside this whole joint", "conflicting")
            if not hardware.role or not hardware.evidence:
                issue("missing_hardware_role", "Supply hardware role and original engineering evidence")
            if len(claims[hardware.occurrence_id]) > 1:
                issue("hardware_ownership_conflict", "One physical hardware occurrence is allocated multiple times; group its whole multi-part joint explicitly", "conflicting")
        _fields(request, spec, spec.fields, spec.requirements, spec.record_id, findings, conversions)
        if spec.method == "welding":
            procedure = spec.procedure
            if procedure is None:
                issue("missing_wps", "Supply the applicable versioned welding procedure")
            else:
                if not procedure.source_bindings or not procedure.evidence:
                    issue("missing_wps_provenance", "Supply WPS source/revision and applicability evidence")
                if spec.joint_id not in procedure.applicable_joint_ids or not set(spec.occurrence_ids) <= set(procedure.occurrence_ids):
                    issue("wps_scope", "WPS applicability does not cover this joint and all physical members", "conflicting")
                if procedure.applicability == "not_applicable":
                    issue("wps_inapplicable", "Supplied procedure is declared inapplicable", "conflicting")
                elif procedure.applicability != "declared_applicable":
                    issue("wps_applicability", "Supply explicit procedure applicability evidence")
                if procedure.qualification_required is None or not procedure.qualification_basis:
                    issue("wps_qualification_requirement", "Declare whether supporting qualification is required")
                elif procedure.qualification_required and procedure.qualification is None:
                    issue("missing_wps_qualification", "Reference required supporting qualification; this validator does not authenticate it")
                supplied = {r.name: r for r in procedure.requirements}
                requirements = tuple(supplied.get(name) or RequiredSpecification(name=name, kind="text", allow_not_required=True,
                    evidence=procedure.evidence or spec.evidence or (spec.as_reference(),)) for name in WELD_FIELDS)
                requirements += tuple(r for r in procedure.requirements if r.name not in WELD_FIELDS)
                mandatory = {"process", "material_grade", "thickness_range", "joint_preparation", "weld_type", "weld_location", "position", "operating_limits"}
                requirements = tuple(r.validated_replace(allow_not_required=False) if r.name in mandatory else r for r in requirements)
                _fields(request, spec, procedure.fields, requirements, spec.record_id+".procedure", findings, conversions)
                _reconcile_procedure(request, spec, findings, conversions)
        elif spec.procedure is not None:
            issue("unexpected_procedure", "Welding procedure supplied for a different joining method", "conflicting")
        tooling_job = _tooling(request, spec, findings)
        status = "conflicting" if any(f.severity == "conflicting" for f in findings) else "incomplete" if findings else "complete"
        rows.append(SpecificationAssessment(original=spec, status=status, findings=tuple(findings), conversions=tuple(conversions),
            eligible_hardware=tuple(h.occurrence_id for h in spec.hardware) if status == "complete" else (), tooling_job=tooling_job))
    return tuple(rows)


class ValidationResult(JoiningRecord):
    request: ValidationRequest
    specifications: tuple[SpecificationAssessment, ...]
    evaluated: NonnegativeInteger
    coverage: Literal["all_supplied_specifications_evaluated", "evaluation_budget_exhausted"]
    authority: Literal["declaration_completeness_not_physical_suitability_or_production_approval"] = "declaration_completeness_not_physical_suitability_or_production_approval"

    @model_validator(mode="after")
    def replay(self):
        if _known_result(self):
            return self
        if _VERIFY_ONLY.get():
            raise ValueError("Joining result is altered or not owner-verified in this process; explicitly reload_validation before consumer reuse")
        rows = _derive(self.request)
        evaluated = sum(row.status != "not_evaluated" for row in rows)
        coverage = "all_supplied_specifications_evaluated" if evaluated == len(rows) else "evaluation_budget_exhausted"
        if (self.specifications, self.evaluated, self.coverage) != (rows, evaluated, coverage):
            raise ValueError("Joining validation differs from current declarations, evidence or coverage")
        if (self.record_id, self.revision) != (self.request.record_id+":validation", self.request.revision):
            raise ValueError("Joining validation identity mismatch")
        _remember_result(self)
        return self


def validate_joining(request: ValidationRequest) -> ValidationResult:
    request = ValidationRequest.model_validate(request)
    if request.engine != engine_stamp():
        raise ValueError("Stale joining validation/tooling/evidence implementation")
    rows = _derive(request)
    evaluated = sum(row.status != "not_evaluated" for row in rows)
    # All fields below are owner-produced from validated inputs. Mint the exact
    # result once, rather than re-running _derive inside its output constructor.
    result = ValidationResult.model_construct(record_id=request.record_id+":validation", revision=request.revision, request=request,
        specifications=rows, evaluated=evaluated, coverage="all_supplied_specifications_evaluated" if evaluated == len(rows) else "evaluation_budget_exhausted")
    _remember_result(result)
    return result


def reload_validation(serialized: str | bytes, current_request: ValidationRequest) -> ValidationResult:
    previous = ValidationResult.model_validate_json(serialized)
    if previous.request.as_reference() != current_request.as_reference():
        raise ValueError("Stale joining specification request/source/evidence/settings")
    if current_request.engine != engine_stamp():
        raise ValueError("Stale joining validation implementation")
    return previous
