"""Base-analysis intake: reuse scene, physical properties and joining evidence.

This owner checks bindings/units/frames and reports precise missing inputs. It
does not recognize geometry, validate declarations or calculate stability.
"""
from __future__ import annotations

from hashlib import sha256
from math import isclose, sqrt
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

import cad_physical_properties as physical_owner
import handling_fixture_context as handling_owner
import workplace_context as workplace_owner
from . import reviewed_joining_bridge as joining_owner, assembly_scene_adapter as scene_owner
from .assembly_contracts import ContractContext, Quantity, RecordReference, VersionedRecord, normalize_quantity
from .assembly_measurements import ConversionRequest, ConversionResult, MeasurementObservation, QuantityTarget, convert_measurement
from .contract_core import ContractModel, FiniteNumber, Identifier, PositiveInteger, Sha256, Text, unique
from .planning_settings import SettingsSnapshot

BUBBLE_NAME = "Base planning input handoff"
OWNER_ID = "wi_support_bridge"
Vector = Annotated[tuple[FiniteNumber, ...], Field(min_length=3, max_length=3)]


class BaseRecord(VersionedRecord):
    schema_version: Literal["base-planning-inputs/1"] = "base-planning-inputs/1"


class GravityInput(ContractModel):
    magnitude: MeasurementObservation
    frame_id: Identifier
    direction: Vector
    evidence: tuple[RecordReference, ...]


class LoadTransferAssumption(BaseRecord):
    joint_id: Identifier
    specification: RecordReference
    behavior: Literal["declared_rigid", "owner_verified_rigid", "flexible", "unresolved"]
    basis: Text
    evidence: tuple[RecordReference, ...]
    verification: RecordReference | None = None

    @model_validator(mode="after")
    def verified(self):
        if self.behavior == "owner_verified_rigid" and (not self.evidence or self.verification is None):
            raise ValueError("Verified load-transfer label needs original owner evidence")
        return self


class BaseInputEngine(ContractModel):
    owner_sha256: Sha256
    physical_owner_sha256: Sha256
    handling_owner_sha256: Sha256
    workplace_owner_sha256: Sha256
    joining: joining_owner.HandoffEngine


class BaseWorkplaceRequirements(BaseRecord):
    scope: workplace_owner.WorkplaceScope
    applicability: Literal["required", "not_required", "unresolved"]
    required_facts: tuple[workplace_owner.RequiredFact, ...] = ()
    basis: Text
    evidence: tuple[RecordReference, ...]

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.required_facts)) != len(self.required_facts):
            raise ValueError("Duplicate base workplace requirements")
        if self.applicability == "not_required" and self.required_facts:
            raise ValueError("Workplace nonrequirement conflicts with required facts")
        return self


def engine_stamp():
    digest = lambda module: sha256(Path(module.__file__).read_bytes()).hexdigest()
    return BaseInputEngine(owner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        physical_owner_sha256=digest(physical_owner), handling_owner_sha256=digest(handling_owner),
        workplace_owner_sha256=digest(workplace_owner), joining=joining_owner.engine_stamp())


class BaseInputRequest(BaseRecord):
    context: ContractContext
    scene: scene_owner.SceneResult
    joining: joining_owner.JoiningHandoff
    properties: physical_owner.PropertyResult | None = None
    gravity: GravityInput | None = None
    handling: handling_owner.HandlingContextResult | None = None
    workplace: workplace_owner.WorkplaceContextResult | None = None
    workplace_requirements: BaseWorkplaceRequirements | None = None
    load_transfer: tuple[LoadTransferAssumption, ...] = ()
    analysis_frame_id: Identifier
    settings: SettingsSnapshot
    engine: BaseInputEngine
    max_records: PositiveInteger = 200000

    @model_validator(mode="after")
    def bindings(self):
        parent = self.joining.request.context
        if self.joining.request.consumer != BUBBLE_NAME:
            raise ValueError("Joining handoff belongs to another consumer")
        if self.engine.joining != self.joining.request.engine:
            raise ValueError("Stale joining handoff implementation")
        connection = self.joining.validation.request.connections
        if connection.request.scene.as_reference() != self.scene.as_reference():
            raise ValueError("Joining and base inputs refer to different scenes")
        if self.settings != connection.request.settings:
            raise ValueError("Base settings differ from the current source snapshot")
        validate_context = joining_owner.validator.connection_owner._same_context_inputs
        validate_context(parent, self.context)
        refs = {r.record_id: r for r in self.context.dependencies}
        settings = {s.consumer_id: s for s in self.context.settings}
        for context in (parent, self.scene.request.context):
            validate_context(context, self.context)
            for ref in context.dependencies:
                if refs.get(ref.record_id) != ref:
                    raise ValueError("Missing/stale inherited base-input evidence")
            if any(settings.get(s.consumer_id) != s for s in context.settings):
                raise ValueError("Missing/stale inherited base-input settings")
        for record in (self.scene, self.joining, self.properties, self.handling, self.workplace):
            if record and refs.get(record.record_id) != record.as_reference():
                raise ValueError("Missing/stale base-input parent reference")
        if self.scene.model is not None and self.analysis_frame_id not in {f.frame_id for f in self.scene.model.frames}:
            raise ValueError("Unknown base analysis frame")
        embedded = self.scene.request.coverage.request.properties
        if embedded is not None and (self.properties is None or embedded.as_reference() != self.properties.as_reference()):
            raise ValueError("Base intake must reuse the scene's supplied physical-property evidence")
        if self.properties:
            original = self.properties.request
            if original.features.request.catalog.as_reference() != self.scene.request.catalog.as_reference():
                raise ValueError("Physical properties refer to another source catalogue")
            current_physical = physical_owner.engine_stamp()
            if (original.engine.owner_sha256 != self.engine.physical_owner_sha256
                    or original.engine.measurement_code != current_physical.measurement_code
                    or original.engine.pint_version != current_physical.pint_version):
                raise ValueError("Stale physical-property implementation")
            expected_metadata = self.scene.request.catalog.request.metadata
            if expected_metadata and original.metadata.as_reference() != expected_metadata.as_reference():
                raise ValueError("Physical-property metadata differs from the current scene")
            occurrences = {o.original.occurrence_id: o for o in self.scene.occurrences}
            for row in self.properties.properties.occurrences:
                current = occurrences.get(row.occurrence_id)
                if current is None or row.definition_id != current.original.definition_id:
                    raise ValueError("Physical-property identity is absent/different in the current scene")
                if row.world_geometry_pose is not None and row.world_geometry_pose != current.world_geometry_pose:
                    raise ValueError("Physical properties have a stale/different geometry placement")
        for result in (self.properties, self.handling, self.workplace):
            context = getattr(result.request, "context", None) if result else None
            if context:
                validate_context(context, self.context)
                for ref in context.dependencies:
                    if refs.get(ref.record_id) != ref:
                        raise ValueError("Missing/stale supplied context evidence")
        tooling = joining_owner.validator.tooling_owner
        references = tuple(tooling.evidence_references((self.gravity, self.load_transfer, self.workplace_requirements)))
        if len(references)+len(self.scene.occurrences)+len(self.load_transfer) > self.max_records:
            raise ValueError("Base input record budget exceeded; no records truncated")
        for ref in references:
            if refs.get(ref.record_id) != ref:
                raise ValueError("Missing/stale gravity/load-transfer evidence")
        for record in tooling._records((self.gravity, self.load_transfer, self.workplace_requirements)):
            if record.record_id in refs and refs[record.record_id] != record.as_reference():
                raise ValueError("Gravity/load-transfer record differs from its context fingerprint")
        unique((a.joint_id for a in self.load_transfer), "load-transfer joint scopes")
        joints = {j.joint_id: j for j in self.joining.joints}
        for assumption in self.load_transfer:
            if assumption.joint_id not in joints or joints[assumption.joint_id].specification != assumption.specification:
                raise ValueError("Load-transfer declaration targets an unknown/stale joint specification")
        return self


class InputIssue(ContractModel):
    code: Identifier
    subject_id: Identifier
    message: Text
    status: Literal["missing", "conflicting", "unsupported"]


class BaseOccurrenceInput(ContractModel):
    original: scene_owner.SceneOccurrence
    physical: physical_owner.OccurrenceProperties | None
    mass_kg: Quantity | None
    centre_of_mass: physical_owner.CentreOfMass | None
    issues: tuple[InputIssue, ...]


def _derive(request):
    issues, rows = [], []
    def issue(code, subject, message, status="missing"):
        return InputIssue(code=code, subject_id=subject, message=message, status=status)
    physics = {p.occurrence_id: p for p in request.properties.properties.occurrences} if request.properties else {}
    for occurrence in request.scene.occurrences:
        oid = occurrence.original.occurrence_id
        properties = physics.get(oid)
        gaps, mass, com = [], None, None
        if occurrence.original.effective_configuration_state != "active":
            gaps.append(issue("configuration", oid, "Resolve suppressed/unknown occurrence configuration before base analysis"))
        if occurrence.geometry_reference is None or occurrence.world_geometry_pose is None:
            gaps.append(issue("geometry", oid, "Supply current source solids and exact occurrence geometry placement"))
        if occurrence.world_geometry_pose and occurrence.world_geometry_pose.parent_frame_id != request.analysis_frame_id:
            gaps.append(issue("geometry_frame", oid, "Supply geometry placement in the requested analysis frame; no transform is guessed", "unsupported"))
        if properties is None:
            gaps.append(issue("physical_properties", oid, "Supply current CAD mass, distribution and material evidence for this physical occurrence"))
        else:
            if properties.configuration_state != occurrence.original.effective_configuration_state:
                gaps.append(issue("physical_configuration", oid, "Physical properties and scene configurations disagree", "conflicting"))
            values = properties.properties
            if values.mass is None:
                gaps.append(issue("mass", oid, "Supply source mass or supported volume/density evidence; known subtotals are not a full mass"))
            else:
                try:
                    normalized = normalize_quantity(values.mass, "kg")
                    if values.mass.quantity_kind != "mass" or normalized.normalized.value <= 0:
                        raise ValueError("Mass must have mass dimensions and be positive")
                    mass = normalized.normalized
                except ValueError as exc:
                    gaps.append(issue("mass_units", oid, "Resolve mass evidence: "+str(exc), "conflicting"))
            if values.discrepancies:
                gaps.extend(issue("physical_discrepancy", oid, detail, "conflicting") for detail in values.discrepancies)
            if properties.world_centre_of_mass is None:
                gaps.append(issue("mass_distribution", oid, "Supply supported material distribution and centre-of-mass evidence; geometry centroid is not assumed to be mass centre"))
            elif properties.world_centre_of_mass.frame_id != request.analysis_frame_id:
                gaps.append(issue("centre_of_mass_frame", oid, "Supply centre of mass in the current analysis frame", "unsupported"))
            else:
                com = properties.world_centre_of_mass
            if not values.material_fact_ids:
                gaps.append(issue("material", oid, "Supply applicable material/contact-property evidence; a material label does not establish strength or friction"))
            gaps.extend(issue("physical_owner_gap", oid, detail) for detail in (*values.issues, *properties.issues))
        rows.append(BaseOccurrenceInput(original=occurrence, physical=properties, mass_kg=mass, centre_of_mass=com, issues=tuple(gaps)))
        issues.extend(gaps)
    gravity = None
    original = request.gravity
    if original is None:
        issues.append(issue("gravity", request.context.assembly_id, "Supply gravity magnitude, direction, frame and evidence"))
    else:
        observation = original.magnitude
        gravity = convert_measurement(ConversionRequest(record_id=request.record_id+":gravity-units", revision=request.revision,
            observation=observation, target=QuantityTarget(quantity_kind="acceleration", unit="m/s**2")))
        if gravity.status != "normalized" or gravity.quantity.normalized.value <= 0:
            issues.append(issue("gravity_magnitude", request.context.assembly_id, "Supply positive gravity magnitude with acceleration dimensions"))
        if observation.attribution.purpose != "physical_value" or observation.attribution.evidence_status not in {"declared", "verified"} or observation.unresolved_reason:
            issues.append(issue("gravity_evidence", request.context.assembly_id, "Supply usable physical gravity evidence"))
        if observation.attribution.subject_id not in {request.context.assembly_id, request.analysis_frame_id} or original.frame_id != request.analysis_frame_id:
            issues.append(issue("gravity_frame", request.context.assembly_id, "Gravity scope/frame differs from the requested analysis frame", "conflicting"))
        if not original.evidence or not isclose(sqrt(sum(v*v for v in original.direction)), 1., rel_tol=0., abs_tol=1e-12):
            issues.append(issue("gravity_direction", request.context.assembly_id, "Supply an evidenced unit direction vector; the numerical unit-vector check is not an engineering tolerance"))
    assumptions = {a.joint_id: a for a in request.load_transfer}
    for joint in request.joining.joints:
        if joint.validation_status != "complete" or joint.review_status in {"revision_requested", "conflicting_reviews"}:
            issues.append(issue("joining", joint.joint_id, "Resolve retained joining specification/review findings before claiming multi-part load transfer"))
        assumption = assumptions.get(joint.joint_id)
        if assumption is None:
            issues.append(issue("load_transfer", joint.joint_id, "Supply supported load-transfer/rigidity evidence; reviewed connectivity alone is insufficient"))
        elif assumption.behavior != "owner_verified_rigid":
            issues.append(issue("load_transfer_applicability", joint.joint_id, "Supplied load-transfer assumption remains declared/flexible/unresolved; retain for physical owner assessment"))
    if request.handling is None:
        issues.append(issue("fixture_context", request.context.assembly_id, "Supply applicable support/fixture/tool-load context or an evidenced nonrequirement"))
    elif request.handling.status != "normalized":
        issues.append(issue("fixture_context_gaps", request.context.assembly_id, "Resolve retained handling/fixture owner findings; full original issues are attached"))
    required = request.workplace_requirements
    if required is None or not required.evidence or required.applicability == "unresolved" or workplace_owner._scope_missing(required.scope):
        issues.append(issue("workplace_context", request.context.assembly_id, "Declare applicable base workplace scope and required facts, or an evidenced nonrequirement"))
    else:
        if request.handling and request.handling.request.task.scope != required.scope:
            issues.append(issue("workplace_scope", request.context.assembly_id, "Handling task and base workplace requirement scopes differ", "conflicting"))
        if required.applicability == "required":
            if not required.required_facts:
                issues.append(issue("workplace_requirements", request.context.assembly_id, "Supply the explicit required base-context facts; an empty list is not evidence of completeness"))
            if request.workplace is None:
                issues.append(issue("workplace_context", request.context.assembly_id, "Supply the workplace owner's current applicable result for the declared base-context requirements"))
            else:
                if request.workplace.request.scope != required.scope:
                    issues.append(issue("workplace_scope", request.context.assembly_id, "Workplace result belongs to another base-analysis scope", "conflicting"))
                if not set(required.required_facts) <= set(request.workplace.request.required_facts):
                    issues.append(issue("workplace_required_facts", request.context.assembly_id, "Workplace owner has not checked all declared base-context requirements"))
                if request.workplace.status != "normalized":
                    issues.append(issue("workplace_context_gaps", request.context.assembly_id, "Resolve retained workplace owner conflicts and missing required facts; originals are attached"))
    if "wi_base" not in {c.consumer_id for c in request.settings.request.consumers}:
        issues.append(issue("analysis_settings", request.context.assembly_id, "Resolve the wi_base analysis-settings consumer and regenerate affected source bindings"))
    else:
        issues.extend(issue("analysis_settings", request.context.assembly_id, i.message) for i in request.settings.for_consumer("wi_base").issues)
    return tuple(rows), gravity, tuple(issues)


class BaseInputResult(BaseRecord):
    request: BaseInputRequest
    occurrences: tuple[BaseOccurrenceInput, ...]
    gravity_conversion: ConversionResult | None
    issues: tuple[InputIssue, ...]
    status: Literal["inputs_available", "missing_or_conflicting_inputs"]
    authority: Literal["normalized_intake_not_support_stability_or_buildability_validation"] = "normalized_intake_not_support_stability_or_buildability_validation"

    @model_validator(mode="after")
    def exact(self):
        rows, gravity, issues = _derive(self.request)
        if (self.occurrences, self.gravity_conversion, self.issues) != (rows, gravity, issues):
            raise ValueError("Base intake altered original evidence, units, frames or missing inputs")
        if self.status != ("missing_or_conflicting_inputs" if issues else "inputs_available"):
            raise ValueError("Base intake hides unresolved inputs")
        if (self.record_id, self.revision) != (self.request.record_id+":base-inputs", self.request.revision):
            raise ValueError("Base input result identity mismatch")
        return self


def prepare_base_inputs(request: BaseInputRequest) -> BaseInputResult:
    request = BaseInputRequest.model_validate(request)
    if request.engine != engine_stamp():
        raise ValueError("Stale base-input owner/evidence implementation")
    rows, gravity, issues = _derive(request)
    return BaseInputResult(record_id=request.record_id+":base-inputs", revision=request.revision, request=request,
        occurrences=rows, gravity_conversion=gravity, issues=issues, status="missing_or_conflicting_inputs" if issues else "inputs_available")


def reload_base_inputs(serialized: str | bytes, current_request: BaseInputRequest) -> BaseInputResult:
    previous = BaseInputResult.model_validate_json(serialized)
    if previous.request.as_reference() != current_request.as_reference():
        raise ValueError("Stale base source/joining/property/fixture/settings input")
    current = prepare_base_inputs(current_request)
    if previous.as_reference() != current.as_reference():
        raise ValueError("Base input replay differs from current evidence")
    return current
