"""Joining engineering calculations: explicit-input numerical methods.

Current connection evidence and explicit engineering declarations scope each
calculation. A numerical result is never a validated joint or production setting.
"""
from __future__ import annotations

from hashlib import sha256
from fractions import Fraction
from math import isfinite, pi, ulp
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from work_instruction.assembly_contracts import ContractContext, Quantity, RecordReference, SourceBinding, VersionedRecord
from work_instruction import assembly_interfaces as connections_owner, assembly_joining_proposals as proposals_owner
from work_instruction import assembly_measurements as measurement_owner
from work_instruction.planning_settings import SettingsSnapshot, SetValue
from work_instruction.assembly_measurements import (
    MeasurementObservation, ConversionRequest, ConversionResult, QuantityTarget,
    convert_measurement,
)
from work_instruction.contract_core import ContractModel, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Joining engineering calculations"
OWNER_ID = "joining_calculations"
METHOD_VERSION = "joining-numerical-methods/1"
IMPLEMENTATION_REVISION = "joining-engineering-calculations-1"
NASA_TORQUE = "https://standards.nasa.gov/system/files/tmp/NASA-STD-5020B%20Revalidated%201-5-2026.pdf#page=46"
NASA_LOAD = "https://ntrs.nasa.gov/api/citations/19960012183/downloads/19960012183.pdf#page=13"
NASA_BEARING = "https://ntrs.nasa.gov/api/citations/19960012183/downloads/19960012183.pdf#page=22"

# Parameter meaning, explicit conversion target, and physical subject.
PARAMETERS = {
    "nut_factor": ("ratio", "dimensionless", "hardware"),
    "diameter": ("length", "m", "hardware"),
    "preload": ("force", "N", "hardware"),
    "effective_torque": ("torque", "N*m", "hardware"),
    "load_fraction": ("ratio", "dimensionless", "hardware"),
    "external_tension": ("force", "N", "hardware"),
    "bearing_load": ("force", "N", "member"),
    "member_thickness": ("length", "m", "member"),
    "contact_diameter": ("length", "m", "member"),
    "hole_diameter": ("length", "m", "member"),
    "usable_engagement": ("length", "m", "hardware"),
    "required_engagement": ("length", "m", "hardware"),
}
METHODS = {
    "nut_factor_torque/1": (("nut_factor", "diameter", "preload"), ("nut_factor_basis", "preload_basis", "effective_torque_scope"), NASA_TORQUE),
    "nut_factor_preload/1": (("nut_factor", "diameter", "effective_torque"), ("nut_factor_basis", "effective_torque_scope"), NASA_TORQUE),
    "axial_bolt_load/1": (("preload", "load_fraction", "external_tension"), ("linear_elastic_axial_joint", "load_fraction_basis", "load_case_basis"), NASA_LOAD),
    "side_bearing_pressure/1": (("bearing_load", "diameter", "member_thickness"), ("projected_side_bearing", "load_case_basis"), NASA_BEARING),
    "annular_bearing_pressure/1": (("bearing_load", "contact_diameter", "hole_diameter"), ("effective_annular_contact", "load_case_basis"), NASA_BEARING),
    "full_thread_engagement/1": (("usable_engagement", "required_engagement"), ("compatible_full_threads", "engagement_requirement_basis"), "Supplied full-thread engagement criterion; no stripping-strength calculation"),
}


class Applicability(ContractModel):
    condition: Identifier
    status: Literal["declared_applicable", "not_applicable", "unresolved"]
    basis: Text
    evidence: tuple[RecordReference, ...]

    @model_validator(mode="after")
    def references(self):
        unique((r.record_id for r in self.evidence), "applicability evidence")
        if self.status == "declared_applicable" and not self.evidence:
            raise ValueError("Applicable assumptions require original evidence references")
        return self


class CalculationCase(VersionedRecord):
    method: Text
    hardware_occurrence_id: Identifier
    member_occurrence_id: Identifier | None = None
    parameters: tuple[MeasurementObservation, ...]
    applicability: tuple[Applicability, ...]

    @model_validator(mode="after")
    def distinct(self):
        unique((p.record_id for p in self.parameters), "parameter observation IDs")
        unique((a.condition for a in self.applicability), "applicability conditions")
        if self.member_occurrence_id == self.hardware_occurrence_id:
            raise ValueError("Bearing member and hardware must be distinct physical occurrences")
        return self


class CandidateValue(ContractModel):
    role: Identifier
    quantity: Quantity


class CalculationAssessment(ContractModel):
    original: CalculationCase
    method_version: Literal["joining-numerical-methods/1"] = METHOD_VERSION
    status: Literal["calculated", "unresolved", "outside_applicability", "unsupported"]
    values: tuple[CandidateValue, ...]
    conversions: tuple[ConversionResult, ...]
    issues: tuple[Text, ...]
    method_reference: Text
    criterion: Literal["satisfied", "not_satisfied", "not_assessed"] = "not_assessed"
    authority: Literal["candidate_calculation_not_joint_validation_or_production_approval"] = "candidate_calculation_not_joint_validation_or_production_approval"


def evaluate_case(case: CalculationCase) -> CalculationAssessment:
    """Evaluate one explicitly scoped case; preserve missing or unusable inputs.

    Uses the shared unit owner for normalization. Equations combine distinct
    engineering roles only after normalization, retaining their original meaning.
    No generic add/subtract operation relabels observations as interchangeable.
    """
    case = CalculationCase.model_validate(case)
    conversions, issues, values = [], [], []
    reference = "Unsupported method; separately qualified implementation required"
    criterion = "not_assessed"

    def finish(status):
        return CalculationAssessment(original=case, status=status, values=tuple(values),
            conversions=tuple(conversions), issues=tuple(issues), method_reference=reference, criterion=criterion)

    if case.method not in METHODS:
        issues.append("Unsupported joining calculation; no welding, adhesive or interference-fit values inferred")
        return finish("unsupported")
    required, conditions, reference = METHODS[case.method]
    declarations = {a.condition:a for a in case.applicability}
    for key in conditions:
        if key not in declarations or declarations[key].status != "declared_applicable":
            issues.append("Missing or inapplicable engineering basis: " + key)
    references = {}
    refs = [r for a in case.applicability for r in a.evidence]
    for obs in case.parameters:
        refs.extend((obs.as_reference(), *obs.attribution.sources))
        if obs.attribution.verification_report: refs.append(obs.attribution.verification_report)
    for ref in refs:
        if ref.record_id in references and references[ref.record_id] != ref:
            issues.append("Conflicting source/observation revision: " + ref.record_id)
        references[ref.record_id] = ref
    supplied = {p.attribution.role:p for p in case.parameters}
    if len(supplied) != len(case.parameters):
        issues.append("Competing parameter observations for one role; alternatives remain unresolved")
    for extra in supplied.keys() - set(required):
        issues.append("Parameter is not consumed by this method: " + extra)
    numbers = {}
    for role in required:
        if role not in supplied:
            issues.append("Missing parameter: " + role)
            continue
        obs = supplied[role]
        kind, unit, subject = PARAMETERS[role]
        expected = case.hardware_occurrence_id if subject == "hardware" else case.member_occurrence_id
        if not expected or obs.attribution.subject_id != expected:
            issues.append("Parameter physical subject mismatch: " + role)
        if obs.attribution.evidence_status not in {"declared", "verified"} or obs.unresolved_reason:
            issues.append("Parameter needs usable supplied engineering evidence: " + role)
        if obs.attribution.purpose != "physical_value":
            issues.append("Parameter purpose is not a physical engineering value: " + role)
        conversion = convert_measurement(ConversionRequest(record_id=case.record_id+":"+role,
            revision=case.revision, observation=obs, target=QuantityTarget(quantity_kind=kind, unit=unit)))
        conversions.append(conversion)
        if conversion.status != "normalized":
            issues.extend(role+": "+i.message for i in conversion.issues)
            continue
        value = conversion.quantity.normalized.value
        if obs.value != 0 and value == 0:
            issues.append("Numerical unit conversion underflow: " + role)
        if value < 0 or (value == 0 and role not in {"load_fraction", "external_tension", "bearing_load", "usable_engagement"}):
            issues.append("Invalid physical domain: " + role)
        if role == "load_fraction" and value >= 1:
            issues.append("Closed-joint load fraction must be in [0, 1)")
        numbers[role] = value
    if issues: return finish("unresolved")

    def emit(role, value, kind, unit):
        if not isfinite(value): raise ArithmeticError("Nonfinite calculation result")
        values.append(CandidateValue(role=role, quantity=Quantity(value=value, quantity_kind=kind, unit=unit)))

    def finite(value):
        if not isfinite(value): raise ArithmeticError("Nonfinite intermediate calculation")
        return value

    def multiply(left, right):
        value = finite(left*right)
        if left != 0 and right != 0 and value == 0: raise ArithmeticError("Intermediate multiplication underflow")
        return value

    def divide(left, right):
        value = finite(left/right)
        if left != 0 and value == 0: raise ArithmeticError("Intermediate division underflow")
        return value

    def unresolved_comparison(left_role, right_role):
        left, right = numbers[left_role], numbers[right_role]
        original_left, original_right = supplied[left_role], supplied[right_role]
        # Exact same-unit supplied equality has no conversion ambiguity. Other
        # collapsed equalities, or a difference within one representable spacing
        # of each normalized operand, cannot establish an engineering sign. This
        # is an unavailable comparison, never an allowed physical shortfall.
        exact_same_input = (original_left.unit == original_right.unit and original_left.value == original_right.value)
        ambiguous = (left == right and not exact_same_input) or (left != right and abs(left-right) <= ulp(left)+ulp(right))
        if ambiguous:
            issues.append("Engineering comparison is unresolved at floating unit-conversion resolution: "+left_role+" / "+right_role)
        return ambiguous

    x = numbers
    try:
        if case.method == "nut_factor_torque/1":
            emit("effective_torque", multiply(multiply(x["nut_factor"],x["preload"]),x["diameter"]), "torque", "N*m")
        elif case.method == "nut_factor_preload/1":
            emit("preload", divide(x["effective_torque"],multiply(x["nut_factor"],x["diameter"])), "force", "N")
        elif case.method == "axial_bolt_load/1":
            increment = multiply(x["load_fraction"],x["external_tension"])
            finite(x["preload"]-multiply(1-x["load_fraction"],x["external_tension"]))
            bolt_load = finite(x["preload"]+increment)
            # Classify the boundary from the canonical decimal representations
            # of normalized scalar inputs. Binary cancellation must not create
            # positive clamp force at exact nominal separation. This introduces
            # no engineering tolerance and does not reinterpret input uncertainty.
            exact = lambda role: Fraction(str(x[role]))
            relief_exact = (1-exact("load_fraction"))*exact("external_tension")
            clamp_exact = exact("preload")-relief_exact
            clamp = finite(float(clamp_exact))
            converted_input = any(supplied[role].unit != PARAMETERS[role][1] or supplied[role].value != x[role]
                for role in ("preload","load_fraction","external_tension"))
            # Propagate normalized representation resolution through the whole
            # expression, including C's amplification by the external load. The
            # rational interval bound cannot itself underflow or overflow.
            spacing = lambda role: Fraction(str(ulp(x[role])))
            resolution = (spacing("preload")+abs(exact("external_tension"))*spacing("load_fraction")+
                abs(1-exact("load_fraction"))*spacing("external_tension")+
                spacing("load_fraction")*spacing("external_tension"))
            if converted_input and abs(clamp_exact) <= resolution:
                issues.append("Axial separation comparison is unresolved at floating unit-conversion resolution; positive or negative residue cannot establish the joint state")
                return finish("unresolved")
            if clamp_exact <= 0:
                issues.append("At or beyond joint separation; closed-joint load sharing does not apply")
                return finish("outside_applicability")
            if clamp == 0: raise ArithmeticError("Remaining clamp force underflow")
            emit("bolt_load_increment", increment, "force", "N")
            emit("bolt_load", bolt_load, "force", "N")
            emit("remaining_clamp_force", clamp, "force", "N")
        elif case.method in {"side_bearing_pressure/1", "annular_bearing_pressure/1"}:
            if case.method == "side_bearing_pressure/1":
                area = multiply(x["diameter"],x["member_thickness"])
            else:
                if unresolved_comparison("contact_diameter","hole_diameter"):
                    return finish("unresolved")
                if x["contact_diameter"] <= x["hole_diameter"]:
                    issues.append("Effective contact diameter must exceed hole diameter")
                    return finish("outside_applicability")
                area = multiply(multiply(pi/4,finite(x["contact_diameter"]-x["hole_diameter"])),finite(x["contact_diameter"]+x["hole_diameter"]))
            emit("projected_bearing_area", area, "area", "m**2")
            emit("average_bearing_pressure", divide(x["bearing_load"],area), "pressure", "Pa")
        else:
            if unresolved_comparison("usable_engagement","required_engagement"):
                return finish("unresolved")
            margin = x["usable_engagement"]-x["required_engagement"]
            emit("engagement_margin", margin, "length", "m")
            criterion = "satisfied" if margin >= 0 else "not_satisfied"
    except (ArithmeticError, ValueError) as exc:
        values.clear()
        issues.append("Numerical calculation unavailable: "+str(exc))
        return finish("unresolved")
    return finish("calculated")


class CalculationRecord(VersionedRecord):
    schema_version: Literal["joining-engineering-calculations/1"] = "joining-engineering-calculations/1"


class CalculationEngine(ContractModel):
    owner_sha256: Sha256
    measurements_sha256: Sha256
    quantity_engine_sha256: Sha256
    contracts_sha256: Sha256
    connections_sha256: Sha256
    proposals: proposals_owner.ProposalEngine


def engine_stamp() -> CalculationEngine:
    from backend.app.core import measurements as units
    from work_instruction import assembly_contracts
    digest = lambda module: sha256(Path(module.__file__).read_bytes()).hexdigest()
    return CalculationEngine(owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        measurements_sha256=digest(measurement_owner), quantity_engine_sha256=digest(units),
        contracts_sha256=digest(assembly_contracts), connections_sha256=connections_owner.owner_stamp(),
        proposals=proposals_owner.engine_stamp())


class CalculationJob(CalculationRecord):
    """An explicit engineering selection, not a promotion of a CAD hypothesis.

    Source bindings identify the supplied engineering package; evidence identifies
    its versioned records in the request context. Missing selection information is
    preserved and blocks this job without blocking independent jobs.
    """
    query_id: Identifier
    selected_method: Text | None
    selection_status: Literal["declared", "unresolved", "conflicting"]
    selection_basis: Text | None
    source_bindings: tuple[SourceBinding, ...]
    evidence: tuple[RecordReference, ...]
    case: CalculationCase
    proposal: RecordReference | None = None
    supplied_specifications: tuple[MeasurementObservation, ...] = ()

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique((s.source_id for s in self.source_bindings), "engineering sources")
        unique((r.record_id for r in self.evidence), "selection evidence")
        unique((o.record_id for o in (*self.case.parameters,*self.supplied_specifications)), "job observation IDs")
        return self


def _controls(settings):
    subset = settings.for_consumer(OWNER_ID)
    if subset.issues: raise ValueError("Joining calculation settings contain unresolved requirements")
    selections = {s.key:s.selection for s in subset.settings}
    maximum = selections["solver.max_evaluations"]
    roundoff = selections["numerical.relative_roundoff"]
    if not isinstance(maximum, SetValue) or type(maximum.value) is not int or maximum.value < 1:
        raise ValueError("Joining calculations require a positive explicit evaluation budget")
    if not isinstance(roundoff, SetValue) or not isinstance(roundoff.value, Quantity):
        raise ValueError("Joining calculations require explicit numerical roundoff")
    return maximum.value, roundoff.value.value


class CalculationRequest(CalculationRecord):
    context: ContractContext
    connections: connections_owner.ConnectionResult
    proposals: proposals_owner.JoiningResult | None = None
    settings: SettingsSnapshot
    engine: CalculationEngine
    jobs: Annotated[tuple[CalculationJob, ...], Field(min_length=1)]
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def bindings(self) -> Self:
        parent = self.connections.request.context
        connections_owner._same_context_inputs(parent,self.context)
        refs = {r.record_id:r for r in self.context.dependencies}
        sources = {s.source_id:s for s in self.context.sources}
        bindings = {s.consumer_id:s for s in self.context.settings}
        for ref in parent.dependencies:
            if refs.get(ref.record_id) != ref: raise ValueError("Missing/stale inherited connection context dependency")
        for setting in parent.settings:
            if bindings.get(setting.consumer_id) != setting: raise ValueError("Missing/stale inherited settings dependency")
        if self.settings != self.connections.request.settings: raise ValueError("Calculation settings differ from current connection snapshot")
        if self.engine.connections_sha256 != self.connections.request.owner_sha256:
            raise ValueError("Calculation engine differs from its connection owner")
        required_parents = [self.connections]
        if self.proposals is not None:
            if self.proposals.request.connections.as_reference() != self.connections.as_reference():
                raise ValueError("Joining proposals belong to different connection evidence")
            if self.proposals.request.settings != self.settings or self.proposals.request.engine != self.engine.proposals:
                raise ValueError("Joining proposal settings/engine are stale")
            connections_owner._same_context_inputs(self.proposals.request.context,self.context)
            for ref in self.proposals.request.context.dependencies:
                if refs.get(ref.record_id) != ref: raise ValueError("Missing/stale inherited proposal dependency")
            required_parents.append(self.proposals)
        for record in required_parents:
            if refs.get(record.record_id) != record.as_reference(): raise ValueError("Missing/stale calculation parent reference")
        subset = self.settings.for_consumer(OWNER_ID)
        if OWNER_ID not in bindings: raise ValueError("Missing joining calculation settings dependency")
        for setting in self.context.settings:
            current = self.settings.for_consumer(setting.consumer_id)
            if (setting.snapshot_sha256,setting.relevant_settings_sha256) != (self.settings.fingerprint(),current.relevant_fingerprint()):
                raise ValueError("Stale calculation settings dependency")
        _controls(self.settings)
        unique((j.record_id for j in self.jobs), "calculation job IDs")
        unique((j.case.record_id for j in self.jobs), "calculation case IDs")
        answers = {a.query.query_id:a for a in self.connections.answers}
        proposals = {p.record_id:p for p in self.proposals.proposals} if self.proposals else {}
        known = {o.original.occurrence_id:o for o in self.connections.request.scene.occurrences}
        observations = {}
        count = len(self.jobs)
        for job in self.jobs:
            if job.query_id not in answers: raise ValueError("Unknown connection query scope")
            answer = answers[job.query_id]
            pair = {answer.query.occurrence_a,answer.query.occurrence_b}
            allowed = pair | {f.occurrence_id for f in answer.associated_fasteners}
            if job.case.hardware_occurrence_id not in known or job.case.hardware_occurrence_id not in allowed:
                raise ValueError("Calculation hardware is not a current endpoint/associated physical occurrence")
            if job.case.member_occurrence_id is not None and job.case.member_occurrence_id not in pair:
                raise ValueError("Calculation bearing member is outside the current connection pair")
            if job.proposal:
                proposal = proposals.get(job.proposal.record_id)
                if proposal is None or proposal.as_reference() != job.proposal or set(proposal.pair_occurrence_ids) != pair:
                    raise ValueError("Missing/stale or differently scoped joining proposal")
            for source in job.source_bindings:
                if sources.get(source.source_id) != source: raise ValueError("Engineering source binding is absent/stale")
            evidence = [*job.evidence, *(r for a in job.case.applicability for r in a.evidence)]
            for observation in (*job.case.parameters,*job.supplied_specifications):
                reference = observation.as_reference()
                if observation.record_id in observations and observations[observation.record_id] != reference:
                    raise ValueError("One calculation batch mixes revisions of a supplied observation")
                observations[observation.record_id] = reference
                if observation.record_id in refs and refs[observation.record_id] != reference:
                    raise ValueError("Supplied observation differs from its current context reference")
                evidence.extend(observation.attribution.sources)
                if observation.attribution.verification_report: evidence.append(observation.attribution.verification_report)
            for ref in evidence:
                if refs.get(ref.record_id) != ref: raise ValueError("Engineering/assumption evidence is absent/stale")
            count += len(job.case.parameters)+len(job.case.applicability)+len(job.supplied_specifications)+len(evidence)+len(job.source_bindings)
        if count > self.max_records: raise ValueError("Calculation input record budget exceeded; no records truncated")
        return self


class SpecificationComparison(ContractModel):
    original: MeasurementObservation
    calculated: CandidateValue | None
    normalized: ConversionResult | None
    status: Literal["same_numeric_value", "different_value", "unresolved", "not_calculated"]
    within_numerical_roundoff: bool | None
    issues: tuple[Text, ...]
    authority: Literal["comparison_only_no_specification_override_or_engineering_acceptance"] = "comparison_only_no_specification_override_or_engineering_acceptance"


class JobResult(ContractModel):
    original: CalculationJob
    status: Literal["calculated", "unresolved", "outside_applicability", "unsupported", "not_evaluated"]
    assessment: CalculationAssessment | None
    comparisons: tuple[SpecificationComparison, ...]
    issues: tuple[Text, ...]


def _comparisons(job, assessment, roundoff):
    values = {v.role:v for v in assessment.values} if assessment else {}
    output = []
    for original in job.supplied_specifications:
        value = values.get(original.attribution.role)
        conversion, within, issues = None, None, []
        status = "not_calculated"
        if value:
            conversion = convert_measurement(ConversionRequest(record_id=job.record_id+":compare:"+original.record_id,
                revision=job.revision,observation=original,target=QuantityTarget(quantity_kind=value.quantity.quantity_kind,unit=value.quantity.unit)))
            member_roles = {"projected_bearing_area","average_bearing_pressure"}
            subject = job.case.member_occurrence_id if original.attribution.role in member_roles else job.case.hardware_occurrence_id
            usable = (conversion.status == "normalized" and original.attribution.subject_id == subject and
                original.attribution.purpose == "physical_value" and original.attribution.evidence_status in {"declared","verified"} and not original.unresolved_reason)
            if not usable:
                status = "unresolved"; issues.append("Supplied specification is unresolved, incompatible or belongs to another subject; original retained")
            else:
                supplied, calculated = conversion.quantity.normalized.value, value.quantity.value
                if original.value != 0 and supplied == 0:
                    status = "unresolved"; issues.append("Supplied specification unit normalization underflow")
                else:
                    status = "same_numeric_value" if supplied == calculated else "different_value"
                    scale = max(abs(supplied),abs(calculated))
                    # Scaling before subtraction avoids overflow. This diagnostic
                    # never changes the exact comparison or engineering criterion.
                    within = scale == 0 or abs(supplied/scale-calculated/scale) <= roundoff
                    if status == "different_value": issues.append("Supplied and calculated values differ; neither is overwritten, including differences within numerical roundoff")
        output.append(SpecificationComparison(original=original,calculated=value,normalized=conversion,status=status,
            within_numerical_roundoff=within,issues=tuple(issues)))
    return tuple(output)


class CalculationCoverage(ContractModel):
    requested_jobs: NonnegativeInteger
    evaluated_jobs: NonnegativeInteger
    calculated_jobs: NonnegativeInteger
    unresolved_jobs: NonnegativeInteger
    outside_applicability_jobs: NonnegativeInteger
    unsupported_jobs: NonnegativeInteger
    unevaluated_job_ids: tuple[Identifier, ...]
    evaluation_limit: PositiveInteger
    budget_exhausted: bool
    parent_query_coverage: connections_owner.QueryCoverage
    complete_joint_validation: Literal[False] = False


LIMITATIONS = (
    "Candidate engineering calculations only; no validated specification, production setting, joint feasibility, engineering approval or release is established.",
    "Scalar methods require supplied applicable engineering inputs. No material grade, friction, preload, service load, safety factor or manufacturing tolerance is inferred.",
    "Nut-factor torque is effective torque and excludes running torque. Axial loading is limited to the declared closed linear-elastic load case, including its supplied loading-plane effect.",
    "The axial separation boundary uses exact decimal representations of normalized scalar inputs; numerical roundoff is never an engineering acceptance tolerance.",
    "Axial separation, engagement and annular-domain comparisons that are unresolved at floating unit-conversion resolution remain unresolved without a joint-state/pass/fail claim or synthesized bearing area.",
    "Bearing outputs are average projected pressures, not local contact stresses or material/edge strength. Engagement compares a supplied usable full-thread length with a supplied requirement; it is not stripping capacity.",
    "Ranges and uncertainty expressions remain unresolved. Unsupported welding, adhesive and interference-fit methods require separately qualified implementations; source specifications are never replaced.",
    "Connection evidence, proposal uncertainty, original engineering inputs and unchecked jobs remain in the immutable request. Calculations do not import CAD, recognize geometry or validate the truth of supplied engineering declarations.",
)


def _derive(request):
    maximum, roundoff = _controls(request.settings)
    answers = {a.query.query_id:a for a in request.connections.answers}
    occurrences = {o.original.occurrence_id:o.original for o in request.connections.request.scene.occurrences}
    output = []
    for index, job in enumerate(request.jobs):
        issues, assessment = [], None
        if index >= maximum:
            status = "not_evaluated"; issues.append("Explicit calculation evaluation budget exhausted")
        else:
            if (not job.selected_method or job.selection_status != "declared" or
                    not job.selection_basis or not job.evidence or not job.source_bindings):
                issues.append("An explicit current joining-method selection with engineering source/basis is required; CAD proposals cannot select it")
            elif job.case.method in METHODS and job.selected_method != "mechanical_fastening":
                issues.append("Selected joining method is incompatible with the requested supported bolted calculation")
            if answers[job.query_id].status != "answered": issues.append("Source connection query was not evaluated")
            for identifier in (job.case.hardware_occurrence_id,job.case.member_occurrence_id):
                if identifier and occurrences[identifier].effective_configuration_state != "active":
                    issues.append("Suppressed or configuration-unresolved occurrence cannot support this active calculation")
            if issues: status = "unresolved"
            else:
                assessment = evaluate_case(job.case); status = assessment.status
        output.append(JobResult(original=job,status=status,assessment=assessment,
            comparisons=_comparisons(job,assessment,roundoff),issues=tuple(issues)))
    coverage = CalculationCoverage(requested_jobs=len(output),evaluated_jobs=min(len(output),maximum),
        calculated_jobs=sum(r.status=="calculated" for r in output),unresolved_jobs=sum(r.status=="unresolved" for r in output),
        outside_applicability_jobs=sum(r.status=="outside_applicability" for r in output),unsupported_jobs=sum(r.status=="unsupported" for r in output),
        unevaluated_job_ids=tuple(r.original.record_id for r in output if r.status=="not_evaluated"),evaluation_limit=maximum,
        budget_exhausted=len(output)>maximum,parent_query_coverage=request.connections.coverage)
    return tuple(output),coverage


class CalculationResult(CalculationRecord):
    implementation_revision: Literal["joining-engineering-calculations-1"] = IMPLEMENTATION_REVISION
    request: CalculationRequest
    results: tuple[JobResult, ...]
    coverage: CalculationCoverage
    limitations: tuple[Text, ...] = LIMITATIONS
    authority: Literal["candidate_values_for_separate_specification_validation"] = "candidate_values_for_separate_specification_validation"

    @model_validator(mode="after")
    def derived(self) -> Self:
        if self.record_id != self.request.record_id+":calculations" or self.revision != self.request.revision:
            raise ValueError("Calculation result identity differs from its request")
        if (self.results,self.coverage) != _derive(self.request) or self.limitations != LIMITATIONS:
            raise ValueError("Calculation snapshot differs from current inputs, assumptions, comparisons or budget coverage")
        return self


def calculate_joining(request: CalculationRequest) -> CalculationResult:
    request = CalculationRequest.model_validate(request)
    if request.engine != engine_stamp(): raise ValueError("Calculation, unit or evidence-owner implementation is stale")
    results, coverage = _derive(request)
    return CalculationResult(record_id=request.record_id+":calculations",revision=request.revision,request=request,results=results,coverage=coverage)


def reload_calculations(serialized: str | bytes, current_request: CalculationRequest) -> CalculationResult:
    result = CalculationResult.model_validate_json(serialized)
    if result.request.as_reference() != current_request.as_reference(): raise ValueError("Stale calculation source/input/context/settings revision")
    rebuilt = calculate_joining(current_request)
    if result.as_reference() != rebuilt.as_reference(): raise ValueError("Calculation snapshot differs from current evidence replay")
    return rebuilt


Consumer = Literal["Joining specification validator", "Joining tooling requirements"]


class CalculationHandoff(CalculationRecord):
    consumer: Consumer
    result: CalculationResult
    context: ContractContext
    connections: RecordReference
    proposals: RecordReference | None
    authority: Literal["candidate_calculations_with_original_inputs_and_unresolved_findings"] = "candidate_calculations_with_original_inputs_and_unresolved_findings"

    @model_validator(mode="after")
    def exact(self) -> Self:
        request = self.result.request
        request.context.assert_current(self.context)
        if (self.connections,self.proposals) != (request.connections.as_reference(),request.proposals.as_reference() if request.proposals else None):
            raise ValueError("Calculation handoff parents differ from its original calculation evidence")
        if self.record_id != self.result.record_id+":handoff:"+self.consumer or self.revision != self.result.revision:
            raise ValueError("Calculation handoff identity differs from original result")
        return self


def calculation_handoff(result: CalculationResult,current_request: CalculationRequest,consumer: Consumer) -> CalculationHandoff:
    result = reload_calculations(result.model_dump_json(),current_request)
    return CalculationHandoff(record_id=result.record_id+":handoff:"+consumer,revision=result.revision,consumer=consumer,
        result=result,context=current_request.context,connections=current_request.connections.as_reference(),
        proposals=current_request.proposals.as_reference() if current_request.proposals else None)


def reload_handoff(serialized: str | bytes,current_request: CalculationRequest,consumer: Consumer) -> CalculationHandoff:
    handoff = CalculationHandoff.model_validate_json(serialized)
    if handoff.consumer != consumer: raise ValueError("Calculation handoff belongs to another consumer")
    return calculation_handoff(handoff.result,current_request,consumer)
