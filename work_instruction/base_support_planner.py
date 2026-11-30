"""Static rigid-body support owner; calculations are conditional on supplied models.

The reusable kernel uses N, mm and N*mm in one explicit support frame. It
supports convex planar and flat circular footprints, never curved/rolling
contact. No reaction distribution, material property or safety factor is guessed.
"""
from __future__ import annotations

from hashlib import sha256
from math import hypot, sqrt
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from . import structural_base_planner as candidates
from .assembly_contracts import RecordReference, VersionedRecord
from .contract_core import ContractModel, FiniteNumber, Identifier, PositiveInteger, Sha256, Text, unique

BUBBLE_NAME = "Base support and stability"
OWNER_ID = "wi_base"
Vector = Annotated[tuple[FiniteNumber, ...], Field(min_length=3, max_length=3)]
Point = Annotated[tuple[FiniteNumber, ...], Field(min_length=2, max_length=2)]
Nonnegative = Annotated[FiniteNumber, Field(ge=0)]
Positive = Annotated[FiniteNumber, Field(gt=0)]
Evidence = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
Status = Literal["passed_under_stated_conditions", "failed", "unresolved"]


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class SupportRecord(VersionedRecord):
    schema_version: Literal["base-support/1"] = "base-support/1"


class AcceptancePolicy(SupportRecord):
    minimum_margin_mm: Nonnegative
    minimum_normal_n: Positive
    zero_torsion_tolerance_n_mm: Nonnegative
    evidence: Evidence


class ContactModel(SupportRecord):
    frame_id: Identifier
    model: Literal["convex_planar", "flat_circular", "curved", "rolling", "compliant", "unknown"]
    plane_z_mm: FiniteNumber
    polygon_mm: tuple[Point, ...] = ()
    centre_mm: Point | None = None
    radius_mm: Positive | None = None
    friction_coefficient: Nonnegative | None = None
    normal_capacity_n: Positive | None = None
    geometry: RecordReference
    qualification: RecordReference | None = None
    applicability: Text
    evidence: Evidence

    @model_validator(mode="after")
    def footprint(self):
        if self.model == "convex_planar":
            if len(self.polygon_mm) < 3 or len(set(self.polygon_mm)) != len(self.polygon_mm):
                raise ValueError("Planar support needs at least three distinct ordered vertices")
            if self.centre_mm is not None or self.radius_mm is not None:
                raise ValueError("Polygon cannot also declare a circle")
            # Every other vertex must lie strictly left of every CCW edge.
            # This rejects concave, self-crossing, collinear and clockwise input.
            p = self.polygon_mm
            for i, a in enumerate(p):
                b = p[(i+1) % len(p)]
                if any((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]) <= 0
                       for j, c in enumerate(p) if j not in {i, (i+1) % len(p)}):
                    raise ValueError("Footprint must be a strictly convex counterclockwise polygon")
        elif self.model == "flat_circular":
            if self.centre_mm is None or self.radius_mm is None or self.polygon_mm:
                raise ValueError("Flat circle requires centre/radius and no polygon")
        return self


class AppliedLoad(SupportRecord):
    frame_id: Identifier
    force_n: Vector
    point_mm: Vector
    couple_n_mm: Vector = (0., 0., 0.)
    evidence: Evidence


class FixtureReaction(SupportRecord):
    asset: RecordReference
    availability: Literal["available", "unavailable", "unknown"]
    reaction: AppliedLoad
    force_capacity_n: Positive | None = None
    moment_capacity_n_mm: Nonnegative | None = None
    verification: RecordReference | None = None
    evidence: Evidence


class LoadCase(SupportRecord):
    regime: Literal["static", "dynamic", "impact"]
    loads: tuple[AppliedLoad, ...]
    external_load_basis: Text
    fixtures: tuple[FixtureReaction, ...] = ()
    evidence: Evidence

    @model_validator(mode="after")
    def distinct(self):
        unique((l.record_id for l in (*self.loads,*(f.reaction for f in self.fixtures))), "direct/fixture physical load identities")
        unique((f.asset.record_id for f in self.fixtures), "physical fixture assets")
        return self


class Check(ContractModel):
    kind: Identifier
    status: Status
    detail: Text
    value: FiniteNumber | None = None
    unit: Text | None = None


class StaticResult(ContractModel):
    checks: tuple[Check, ...]
    status: Status
    resultant_force_n: Vector
    resultant_moment_n_mm: Vector
    centre_of_pressure_mm: Point | None


def _status(checks):
    return ("failed" if any(c.status == "failed" for c in checks) else
            "unresolved" if any(c.status == "unresolved" for c in checks) else
            "passed_under_stated_conditions")


def evaluate_static(contact: ContactModel, policy: AcceptancePolicy, loads: tuple[AppliedLoad, ...],
                    regime: str = "static") -> StaticResult:
    """Reusable statics kernel, including downstream intermediate states.

    The caller supplies *all* gravity, tool, handling and fixture reaction loads.
    A result is conditional on these loads and the qualified support footprint.
    """
    contact, policy = ContactModel.model_validate(contact), AcceptancePolicy.model_validate(policy)
    loads = tuple(AppliedLoad.model_validate(l) for l in loads)
    unique((l.record_id for l in loads), "physical static load identities")
    if any(l.frame_id != contact.frame_id for l in loads):
        raise ValueError("All loads and contacts must use the same explicit frame")
    force = tuple(sum(l.force_n[i] for l in loads) for i in range(3))
    moment = [0., 0., 0.]
    for load in loads:
        x, y, z = load.point_mm; z -= contact.plane_z_mm
        fx, fy, fz = load.force_n
        for i, v in enumerate((y*fz-z*fy, z*fx-x*fz, x*fy-y*fx)):
            moment[i] += v + load.couple_n_mm[i]
    checks = []
    def check(kind, status, detail, value=None, unit=None):
        checks.append(Check(kind=kind, status=status, detail=detail, value=value, unit=unit))
    if regime != "static":
        check("regime", "unresolved", "Dynamic/impact analysis is not implemented")
    if not loads:
        check("loads", "unresolved", "No complete load case supplied")
    if contact.qualification is None:
        check("contact_qualification", "unresolved", "Contact model lacks scoped qualification evidence")
    normal = -force[2]
    pressure = None
    if not loads:
        pass
    elif normal < policy.minimum_normal_n:
        check("normal_reaction", "failed", "Unilateral support lacks required compressive reaction", normal, "N")
    else:
        check("normal_reaction", "passed_under_stated_conditions", "Positive compressive resultant", normal, "N")
        pressure = (moment[1]/normal, -moment[0]/normal)
        margin = None
        if contact.model == "convex_planar":
            p = contact.polygon_mm
            margin = min(((p[(i+1)%len(p)][0]-a[0])*(pressure[1]-a[1])-
                          (p[(i+1)%len(p)][1]-a[1])*(pressure[0]-a[0])) /
                         hypot(p[(i+1)%len(p)][0]-a[0], p[(i+1)%len(p)][1]-a[1]) for i, a in enumerate(p))
        elif contact.model == "flat_circular":
            margin = contact.radius_mm-hypot(pressure[0]-contact.centre_mm[0], pressure[1]-contact.centre_mm[1])
        if margin is None:
            check("tipping_overturning", "unresolved", "Curved, rolling, compliant or unknown contact requires another qualified model")
        else:
            check("tipping_overturning", "passed_under_stated_conditions" if margin >= policy.minimum_margin_mm else "failed",
                  "Signed distance from resultant centre of pressure to footprint boundary", margin, "mm")
        if contact.friction_coefficient is None:
            check("sliding", "unresolved", "No sourced Coulomb friction coefficient")
        else:
            reserve = contact.friction_coefficient*normal-hypot(force[0], force[1])
            check("sliding", "passed_under_stated_conditions" if reserve >= 0 else "failed", "Coulomb resultant force reserve", reserve, "N")
        if contact.normal_capacity_n is None:
            check("contact_capacity", "unresolved", "No qualified total normal contact capacity; no pressure distribution inferred")
        else:
            reserve = contact.normal_capacity_n-normal
            check("contact_capacity", "passed_under_stated_conditions" if reserve >= 0 else "failed", "Qualified total normal capacity reserve", reserve, "N")
        # Reaction (-Fx,-Fy,N) at the pressure centre leaves this free torque.
        residual = moment[2]-pressure[0]*force[1]+pressure[1]*force[0]
        check("torsion", "passed_under_stated_conditions" if abs(residual) <= policy.zero_torsion_tolerance_n_mm else "unresolved",
              "Nonzero residual torsion needs a distributed friction/contact model", residual, "N*mm")
    applicable = regime == "static" and contact.qualification is not None and contact.model in {"convex_planar","flat_circular"} and bool(loads)
    return StaticResult(checks=tuple(checks), status=_status(checks) if applicable else "unresolved", resultant_force_n=force,
                        resultant_moment_n_mm=tuple(moment), centre_of_pressure_mm=pressure)


class CandidateAnalysis(SupportRecord):
    candidate: RecordReference
    contact: ContactModel
    cases: Annotated[tuple[LoadCase, ...], Field(min_length=1)]
    evidence: Evidence

    @model_validator(mode="after")
    def distinct(self):
        unique((c.record_id for c in self.cases), "load case IDs")
        return self


class SupportRequest(SupportRecord):
    inventory: candidates.CandidateResult
    analyses: tuple[CandidateAnalysis, ...]
    policy: AcceptancePolicy
    evidence: tuple[RecordReference, ...]
    owner_sha256: Sha256
    max_cases: PositiveInteger

    @model_validator(mode="after")
    def bindings(self):
        if self.owner_sha256 != owner_stamp() or self.inventory.request.engine != candidates.engine_stamp():
            raise ValueError("Stale support/candidate/input owner")
        current = {c.record_id: c.as_reference() for c in self.inventory.candidates}
        unique((a.candidate.record_id for a in self.analyses), "candidate analyses")
        refs = {r.record_id: r for r in self.inventory.request.inputs.request.context.dependencies}
        for ref in self.evidence:
            if ref.record_id in refs and refs[ref.record_id] != ref:
                raise ValueError("Support evidence overrides inherited revision")
            refs[ref.record_id] = ref
        unique((r.record_id for r in self.evidence), "support evidence")
        required = list(self.policy.evidence)
        local = [self.policy]
        for a in self.analyses:
            local.extend((a,a.contact))
            if current.get(a.candidate.record_id) != a.candidate:
                raise ValueError("Unknown/stale candidate analysis")
            if a.contact.frame_id != self.inventory.request.inputs.request.analysis_frame_id:
                raise ValueError("Contact is in another frame")
            if a.contact.geometry != self.inventory.request.inputs.request.scene.as_reference():
                raise ValueError("Contact model must bind the exact current source scene")
            required += [*a.evidence, *a.contact.evidence, a.contact.geometry]
            if a.contact.qualification: required.append(a.contact.qualification)
            for case in a.cases:
                local.append(case)
                required.extend(case.evidence)
                for load in (*case.loads, *(f.reaction for f in case.fixtures)):
                    local.append(load)
                    if load.frame_id != a.contact.frame_id: raise ValueError("Load frame mismatch")
                    required.extend(load.evidence)
                for f in case.fixtures:
                    local.append(f)
                    required.extend((*f.evidence, f.asset))
                    if f.verification: required.append(f.verification)
        if any(refs.get(r.record_id) != r for r in required):
            raise ValueError("Missing/stale support, contact, load or fixture evidence")
        current = {}
        for record in local:
            reference = record.as_reference()
            if record.record_id in current and current[record.record_id] != reference:
                raise ValueError("Conflicting local support record identity")
            if record.record_id in refs and refs[record.record_id] != reference:
                raise ValueError("Local support record differs from its current evidence reference")
            current[record.record_id] = reference
        return self


class CaseResult(ContractModel):
    case: RecordReference
    calculations: StaticResult | None
    checks: tuple[Check, ...]
    status: Status


class CandidateSupport(ContractModel):
    candidate: RecordReference
    analysis: RecordReference | None
    cases: tuple[CaseResult, ...]
    status: Status
    issues: tuple[Text, ...]


def _point(matrix, vector):
    return tuple(sum(matrix[4*i+j]*vector[j] for j in range(3))+matrix[4*i+3] for i in range(3))


def _derive(request):
    inputs = request.inventory.request.inputs
    rows = {r.original.original.occurrence_id:r for r in inputs.occurrences}
    analyses = {a.candidate.record_id:a for a in request.analyses}
    out, count = [], 0
    properties = inputs.request.properties
    kernels = {k.definition_id:k for k in properties.kernel.definitions} if properties else {}
    specifications = {s.joint_id:s for s in inputs.request.joining.validation.request.specifications}
    joint_status = {j.joint_id:j for j in inputs.request.joining.joints}
    for candidate in request.inventory.candidates:
        analysis = analyses.get(candidate.record_id)
        issues = []
        if analysis is None:
            out.append(CandidateSupport(candidate=candidate.as_reference(), analysis=None, cases=(), status="unresolved", issues=("No contact/load analysis supplied",)))
            continue
        loads = []
        for oid in candidate.occurrence_ids:
            row = rows[oid]
            k = kernels.get(row.original.original.definition_id)
            if k is None or k.status != "measured" or k.solid_count < 1:
                issues.append("Verified source solid unavailable: "+oid)
            if row.mass_kg is None or row.centre_of_mass is None or row.mass_kg.value <= 0:
                issues.append("Positive mass or centre of mass unavailable: "+oid)
            elif row.centre_of_mass.frame_id != analysis.contact.frame_id:
                issues.append("Mass distribution frame mismatch: "+oid)
            elif inputs.gravity_conversion and not any(i.code.startswith("gravity") for i in inputs.issues):
                g = inputs.gravity_conversion.quantity.normalized.value
                loads.append(AppliedLoad(record_id=oid+":gravity", revision=request.revision,
                    frame_id=analysis.contact.frame_id,
                    force_n=tuple(row.mass_kg.value*g*d for d in inputs.request.gravity.direction),
                    point_mm=_point(candidate.orientation.matrix, row.centre_of_mass.coordinates_mm),
                    evidence=(inputs.as_reference(),)))
            else: issues.append("Usable gravity unavailable")
        # A rigid multi-member model requires verified load-transfer connectivity
        # entirely inside the candidate, not an external path through a receiver.
        members = set(candidate.occurrence_ids)
        if any(members.intersection(rows[o].original.original.child_occurrence_ids) for o in members):
            issues.append("Nested mass ownership requires exclusive candidate-scope aggregation; no inclusive parent/child sum assumed")
            loads = []
        adjacency = {o:set() for o in members}
        for a in inputs.request.load_transfer:
            spec, status = specifications[a.joint_id], joint_status[a.joint_id]
            if (a.behavior == "owner_verified_rigid" and status.validation_status == "complete"
                    and status.review_status not in {"revision_requested", "conflicting_reviews"}
                    and set(spec.occurrence_ids) <= members):
                for o in spec.occurrence_ids: adjacency[o].update(spec.occurrence_ids)
        reached, pending = set(), list(candidate.occurrence_ids[:1])
        while pending:
            oid = pending.pop()
            if oid not in reached: reached.add(oid); pending.extend(adjacency[oid]-reached)
        if reached != members: issues.append("Internal rigid load-transfer coverage is unresolved")
        # An upstream missing context cannot become a passed physical result.
        issues.extend(i.message for i in inputs.issues if i.code not in {"load_transfer", "load_transfer_applicability", "joining"})
        results = []
        for case in analysis.cases:
            checks = [Check(kind="input", status="unresolved", detail=i) for i in dict.fromkeys(issues)]
            calculation = None
            if count >= request.max_cases:
                checks.append(Check(kind="budget", status="unresolved", detail="Case budget exhausted; not physical infeasibility"))
            else:
                count += 1
                for fixture in case.fixtures:
                    force = sqrt(sum(x*x for x in fixture.reaction.force_n))
                    moment = sqrt(sum(x*x for x in fixture.reaction.couple_n_mm))
                    state = "unresolved"
                    if fixture.availability == "unavailable": state = "failed"
                    elif fixture.verification and fixture.availability == "available" and fixture.force_capacity_n is not None and fixture.moment_capacity_n_mm is not None:
                        state = "passed_under_stated_conditions" if force <= fixture.force_capacity_n and moment <= fixture.moment_capacity_n_mm else "failed"
                    checks.append(Check(kind="fixture", status=state, detail="Scoped fixture availability, reaction and capacity: "+fixture.asset.record_id))
                if len(loads) == len(members):
                    calculation = evaluate_static(analysis.contact, request.policy,
                        (*loads, *case.loads, *(f.reaction for f in case.fixtures)), case.regime)
                    checks.extend(calculation.checks)
                else: checks.append(Check(kind="gravity", status="unresolved", detail="Incomplete gravity loads prevent resultant calculation"))
            # Numerical failures remain diagnostics when their applicability is
            # missing. They cannot turn absent solids/contact models into proof
            # that this real candidate is physically infeasible.
            governing = [c for c in checks if c.kind == "fixture"]
            if calculation is not None:
                governing.append(Check(kind="static_model",status=calculation.status,detail="Qualified static model aggregate"))
            status = "unresolved" if issues or calculation is None or any(c.status == "unresolved" for c in governing) else _status(governing)
            results.append(CaseResult(case=case.as_reference(), calculations=calculation, checks=tuple(checks), status=status))
        aggregate = [Check(kind="case", status=c.status, detail=c.case.record_id) for c in results]
        out.append(CandidateSupport(candidate=candidate.as_reference(), analysis=analysis.as_reference(), cases=tuple(results),
            status=_status(aggregate), issues=tuple(dict.fromkeys(issues))))
    return tuple(out)


class SupportResult(SupportRecord):
    request: SupportRequest
    candidates: tuple[CandidateSupport, ...]
    authority: Literal["conditional_static_support_not_buildability_or_safe_assembly"] = "conditional_static_support_not_buildability_or_safe_assembly"

    @model_validator(mode="after")
    def exact(self):
        if self.candidates != _derive(self.request): raise ValueError("Altered support calculations/coverage")
        if (self.record_id, self.revision) != (self.request.record_id+":support", self.request.revision):
            raise ValueError("Support result identity mismatch")
        return self


def evaluate_support(request: SupportRequest) -> SupportResult:
    request = SupportRequest.model_validate(request)
    return SupportResult(record_id=request.record_id+":support", revision=request.revision,
        request=request, candidates=_derive(request))


def reload_support(serialized: str | bytes, current_request: SupportRequest) -> SupportResult:
    result = SupportResult.model_validate_json(serialized)
    current_request = SupportRequest.model_validate(current_request)
    if result.request.as_reference() != current_request.as_reference(): raise ValueError("Stale support request")
    return result
