"""Work-instruction boundary for Measurements and unit conversion (module_29).

The upstream unit registry and arithmetic engine remain the sole unit owners.
This adapter adds immutable attribution, explicit targets, unresolved diagnostics
and translation-unit conversion. It performs no frame composition or engineering
approval. Existing contract/settings conversion APIs remain compatible.
"""
from __future__ import annotations

from types import MappingProxyType
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .assembly_contracts import (
    NormalizedQuantity, Quantity, QuantityKind, RecordReference, RigidPose,
    SourcedQuantity, UnresolvedQuantity, VersionedRecord, normalize_quantity,
)
from .contract_core import ContractModel, FiniteNumber, Identifier, Text, canonical_json_bytes

UNIT_SCHEMA = "work-instruction-measurements/1"
Purpose = Literal["physical_value", "numerical_roundoff", "manufacturing_tolerance", "required_clearance", "uncertainty"]
_ASSEMBLY_TARGETS = MappingProxyType({"length": "mm", "angle": "degree", "duration": "s"})


class UnitRecord(VersionedRecord):
    schema_version: Literal["work-instruction-measurements/1"] = UNIT_SCHEMA


class MeasurementAttribution(ContractModel):
    subject_id: Identifier
    role: Identifier
    purpose: Purpose
    basis: Text
    sources: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    evidence_status: Literal["inferred", "proposed", "declared", "verified", "conflicting", "unresolved", "rejected"]
    verification_report: RecordReference | None = None

    @model_validator(mode="after")
    def attributed_sources(self) -> Self:
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("Duplicate measurement source reference")
        if self.evidence_status == "verified" and self.verification_report is None:
            raise ValueError("A supplied verified label requires the original owner verification report")
        return self


class MeasurementObservation(UnitRecord):
    value: FiniteNumber | None
    unit: Text | None
    quantity_kind: QuantityKind | None
    representation: Literal["scalar", "range", "uncertainty", "unsupported"] = "scalar"
    supplied_expression: Text | None = None
    source_field: Identifier | None = None
    unresolved_reason: Text | None = None
    attribution: MeasurementAttribution

    @model_validator(mode="after")
    def observation_shape(self) -> Self:
        if self.representation == "scalar":
            if self.supplied_expression is not None:
                raise ValueError("Scalar input cannot hide an unparsed range/uncertainty expression")
        elif self.value is not None or self.supplied_expression is None:
            raise ValueError("Nonscalar input must preserve its expression without a substituted scalar value")
        return self

    @classmethod
    def from_sourced_quantity(cls, supplied: SourcedQuantity, *, record_id: str, revision: str,
                             subject_id: str, role: str, purpose: Purpose, basis: str,
                             evidence_status: str, verification_report: RecordReference | None = None) -> Self:
        supplied = SourcedQuantity.model_validate(supplied)
        value = supplied.value
        return cls(record_id=record_id, revision=revision,
                   value=value.value if isinstance(value, Quantity) else None,
                   unit=value.unit, quantity_kind=value.quantity_kind,
                   representation=value.representation if isinstance(value, UnresolvedQuantity) else "scalar",
                   supplied_expression=value.supplied_expression if isinstance(value, UnresolvedQuantity) else None,
                   source_field=supplied.name,
                   unresolved_reason=value.unresolved_reason if isinstance(value, UnresolvedQuantity) else None,
                   attribution=MeasurementAttribution(subject_id=subject_id, role=role, purpose=purpose,
                       basis=basis, sources=supplied.sources, evidence_status=evidence_status,
                       verification_report=verification_report))


class QuantityTarget(ContractModel):
    quantity_kind: QuantityKind
    unit: Text
    convention: Literal["explicit", "assembly-mm-degree-second/1"] = "explicit"

    @model_validator(mode="after")
    def convention_matches(self) -> Self:
        if self.convention == "assembly-mm-degree-second/1" and _ASSEMBLY_TARGETS.get(self.quantity_kind) != self.unit:
            raise ValueError("Target does not match the named assembly unit convention")
        return self


def assembly_target(quantity_kind: QuantityKind) -> QuantityTarget:
    """Explicit caller selection of the agreed mm/degree/second convention.

    Other specialist targets must be supplied explicitly; no engineering values
    or new canonical-unit conventions are inferred by this helper.
    """
    if quantity_kind not in _ASSEMBLY_TARGETS:
        raise ValueError("Supply an explicit QuantityTarget for this specialist quantity")
    return QuantityTarget(quantity_kind=quantity_kind, unit=_ASSEMBLY_TARGETS[quantity_kind],
                          convention="assembly-mm-degree-second/1")


class MeasurementIssue(ContractModel):
    code: Literal["missing_value", "missing_unit", "missing_quantity_kind", "incompatible_meaning",
                  "unsupported_representation", "unit_conversion_error", "invalid_arithmetic",
                  "unresolved_evidence", "conflicting_sources", "metadata_mismatch"]
    path: Text
    message: Text


def _issue(code: str, path: str, message: str) -> MeasurementIssue:
    return MeasurementIssue(code=code, path=path, message=message)


def _observation_issues(observation: MeasurementObservation, path: str) -> tuple[MeasurementIssue, ...]:
    if observation.representation != "scalar":
        return (_issue("unsupported_representation", path,
                       "Range/uncertainty/unsupported observations remain unresolved; no scalar has been substituted"),)
    issues = []
    for field, code in (("value", "missing_value"), ("unit", "missing_unit"), ("quantity_kind", "missing_quantity_kind")):
        if getattr(observation, field) is None:
            issues.append(_issue(code, f"{path}.{field}", f"Supply explicit {field}; it cannot be inferred from units or targets"))
    return tuple(issues)


def _quantity(observation: MeasurementObservation) -> Quantity:
    return Quantity(value=observation.value, unit=observation.unit, quantity_kind=observation.quantity_kind)


def _exact(left: ContractModel | None, right: ContractModel | None) -> bool:
    def data(value: ContractModel | None):
        return value.model_dump(mode="json") if value is not None else None
    return canonical_json_bytes(data(left)) == canonical_json_bytes(data(right))


class ConversionRequest(UnitRecord):
    observation: MeasurementObservation
    target: QuantityTarget


def _conversion(request: ConversionRequest) -> tuple[NormalizedQuantity | None, tuple[MeasurementIssue, ...]]:
    issues = _observation_issues(request.observation, "observation")
    if issues:
        return None, issues
    if request.observation.quantity_kind != request.target.quantity_kind:
        return None, (_issue("incompatible_meaning", "target.quantity_kind", "Unit conversion cannot change the declared quantity meaning"),)
    try:
        return normalize_quantity(_quantity(request.observation), request.target.unit), ()
    except ValueError as exc:
        return None, (_issue("unit_conversion_error", "observation/target.unit", str(exc)),)


class ConversionResult(ContractModel):
    schema_version: Literal["work-instruction-measurements/1"] = UNIT_SCHEMA
    request: ConversionRequest
    status: Literal["normalized", "unresolved"]
    quantity: NormalizedQuantity | None
    issues: tuple[MeasurementIssue, ...]
    validation_scope: Literal["units_only"] = "units_only"
    engineering_suitability: Literal["not_assessed"] = "not_assessed"

    @model_validator(mode="after")
    def original_and_result_match(self) -> Self:
        expected, issues = _conversion(self.request)
        if (not _exact(self.quantity, expected) or self.issues != issues
                or self.status != ("unresolved" if issues else "normalized")):
            raise ValueError("Conversion result differs from its original observation and explicit target")
        return self


def convert_measurement(request: ConversionRequest | dict) -> ConversionResult:
    request = ConversionRequest.model_validate(request)
    quantity, issues = _conversion(request)
    return ConversionResult(request=request, status="unresolved" if issues else "normalized", quantity=quantity, issues=issues)


class ArithmeticRequest(UnitRecord):
    left: MeasurementObservation
    right: MeasurementObservation
    operation: Literal["add", "subtract", "multiply", "divide"]
    target: QuantityTarget
    result_subject_id: Identifier
    result_role: Identifier
    result_purpose: Purpose
    result_basis: Text


def _upstream_observation(observation: MeasurementObservation) -> dict:
    attribution = observation.attribution
    return {"value": observation.value, "unit": observation.unit,
            "quantity_kind": "ratio" if observation.quantity_kind == "friction" else observation.quantity_kind,
            "role": f"{attribution.purpose}:{attribution.role}", "subject_id": attribution.subject_id,
            "basis": attribution.basis, "source": attribution.model_dump(mode="json")}


def _arithmetic(request: ArithmeticRequest) -> tuple[Quantity | None, str | None, tuple[MeasurementIssue, ...]]:
    issues = [*_observation_issues(request.left, "left"), *_observation_issues(request.right, "right")]
    left, right = request.left, request.right
    if any(o.attribution.evidence_status in {"unresolved", "conflicting", "rejected"}
           or o.unresolved_reason is not None for o in (left, right)):
        issues.append(_issue("unresolved_evidence", "operands", "Resolve conflicting/rejected/unresolved operand evidence before combining values"))
    references: dict[str, RecordReference] = {}
    for observation in (left, right):
        bindings = (observation.as_reference(), *observation.attribution.sources)
        if observation.attribution.verification_report is not None:
            bindings += (observation.attribution.verification_report,)
        for source in bindings:
            if source.record_id in references and source != references[source.record_id]:
                issues.append(_issue("conflicting_sources", "operands", "One arithmetic result cannot combine conflicting observation, source or verification-report revisions/fingerprints"))
            references[source.record_id] = source
    if request.operation in {"add", "subtract"}:
        keys = ("subject_id", "role", "purpose", "basis")
        expected = tuple(getattr(left.attribution, key) for key in keys)
        actual = tuple(getattr(right.attribution, key) for key in keys)
        result = (request.result_subject_id, request.result_role, request.result_purpose, request.result_basis)
        if expected != actual or expected != result:
            issues.append(_issue("metadata_mismatch", "operands/result", "Addition/subtraction must preserve subject, role, purpose and basis"))
        if left.quantity_kind != right.quantity_kind or request.target.quantity_kind != left.quantity_kind:
            issues.append(_issue("incompatible_meaning", "operands/result.quantity_kind", "Addition/subtraction cannot mix or rename quantity meanings"))
    if issues:
        return None, None, tuple(issues)
    from backend.app.core.measurements import calculate_measurements
    kind = "ratio" if request.target.quantity_kind == "friction" else request.target.quantity_kind
    try:
        result = calculate_measurements(_upstream_observation(left), _upstream_observation(right),
            operation=request.operation, target_unit=request.target.unit, result_kind=kind)
        return Quantity(value=result["value"], unit=result["unit"], quantity_kind=request.target.quantity_kind), result["schema_version"], ()
    except ValueError as exc:
        return None, None, (_issue("invalid_arithmetic", "operands/operation/target", str(exc)),)


class ArithmeticResult(ContractModel):
    schema_version: Literal["work-instruction-measurements/1"] = UNIT_SCHEMA
    request: ArithmeticRequest
    status: Literal["calculated", "unresolved"]
    quantity: Quantity | None
    unit_engine_version: Text | None
    issues: tuple[MeasurementIssue, ...]
    evidence_status: Literal["derived_unverified"] = "derived_unverified"
    validation_scope: Literal["dimensional_arithmetic_only"] = "dimensional_arithmetic_only"
    engineering_suitability: Literal["not_assessed"] = "not_assessed"

    @model_validator(mode="after")
    def operands_and_result_match(self) -> Self:
        quantity, version, issues = _arithmetic(self.request)
        if (not _exact(self.quantity, quantity) or self.unit_engine_version != version or self.issues != issues
                or self.status != ("unresolved" if issues else "calculated")):
            raise ValueError("Arithmetic result differs from its explicitly attributed operands and operation")
        return self


def calculate_measurement(request: ArithmeticRequest | dict) -> ArithmeticResult:
    request = ArithmeticRequest.model_validate(request)
    quantity, version, issues = _arithmetic(request)
    return ArithmeticResult(request=request, status="unresolved" if issues else "calculated",
                            quantity=quantity, unit_engine_version=version, issues=issues)


class SourcePose(UnitRecord):
    parent_frame_id: Identifier
    child_frame_id: Identifier
    supplied_translation_unit: Text | None
    convention: Literal["right_handed_column_vectors"] = "right_handed_column_vectors"
    matrix: Annotated[tuple[FiniteNumber, ...], Field(min_length=16, max_length=16)]
    attribution: MeasurementAttribution

    @model_validator(mode="after")
    def pose_structure(self) -> Self:
        # Check rigid structure only. No unit conversion or coordinate transform occurs here.
        RigidPose(parent_frame_id=self.parent_frame_id, child_frame_id=self.child_frame_id, matrix=self.matrix)
        if self.attribution.purpose != "physical_value":
            raise ValueError("Pose coordinates are physical values, not roundoff/tolerance/clearance settings")
        return self


def _pose_conversion(source: SourcePose) -> tuple[RigidPose | None, str | None, tuple[MeasurementIssue, ...]]:
    if source.supplied_translation_unit is None:
        return None, None, (_issue("missing_unit", "supplied_translation_unit", "Supply the source translation unit; it is never guessed"),)
    matrix = list(source.matrix)
    try:
        for position in (3, 7, 11):
            value = normalize_quantity(Quantity(value=source.matrix[position], unit=source.supplied_translation_unit,
                                               quantity_kind="length"), "mm")
            matrix[position] = value.normalized.value
        pose = RigidPose(parent_frame_id=source.parent_frame_id, child_frame_id=source.child_frame_id, matrix=tuple(matrix))
        return pose, value.conversion_schema, ()
    except ValueError as exc:
        return None, None, (_issue("unit_conversion_error", "supplied_translation_unit", str(exc)),)


class PoseConversionResult(ContractModel):
    schema_version: Literal["work-instruction-measurements/1"] = UNIT_SCHEMA
    source: SourcePose
    status: Literal["normalized", "unresolved"]
    pose: RigidPose | None
    unit_engine_version: Text | None
    issues: tuple[MeasurementIssue, ...]
    validation_scope: Literal["translation_units_only"] = "translation_units_only"
    engineering_suitability: Literal["not_assessed"] = "not_assessed"

    @model_validator(mode="after")
    def pose_matches_source(self) -> Self:
        pose, version, issues = _pose_conversion(self.source)
        if (not _exact(self.pose, pose) or self.unit_engine_version != version or self.issues != issues
                or self.status != ("unresolved" if issues else "normalized")):
            raise ValueError("Normalized pose differs from its original frame identities, rotation or translation conversion")
        return self


def normalize_pose_units(source: SourcePose | dict) -> PoseConversionResult:
    source = SourcePose.model_validate(source)
    pose, version, issues = _pose_conversion(source)
    return PoseConversionResult(source=source, status="unresolved" if issues else "normalized",
                                pose=pose, unit_engine_version=version, issues=issues)
