"""Planning settings resolver (wi_settings, Shared contracts and units).

Pure, versioned resolution: documented defaults then explicit project overrides.
Engineering inputs remain references for specialist owners to assess. No files,
environment variables, planners, model calls or engineering calculators are run.
See docs/PLANNING_SETTINGS_RESOLVER.txt for the catalog and integration contract.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from types import MappingProxyType
from typing import Annotated, Literal, Self

from pydantic import Field, StrictInt, StrictStr, model_validator

from .assembly_contracts import Quantity, QuantityKind, RecordReference, normalize_quantity
from .contract_core import (
    ContractModel, FiniteNumber, Identifier, Sha256, Text, canonical_json_bytes, unique,
)

SETTINGS_VERSION = "work-instruction-settings/1"
CATALOG_VERSION = "work-instruction-settings-catalog/1"
ConsumerId = Literal[
    "wi_plan", "wi_cad_entry", "wi_start", "wi_search_bridge", "wi_interfaces",
    "wi_base", "wi_motion", "wi_state_motion", "wi_state_support", "wi_execution",
    "wi_sequence", "wi_joint_rules", "joining_calculations", "wi_auto", "wi_run_records",
]


class Unset(ContractModel):
    state: Literal["unset"] = "unset"


class Disabled(ContractModel):
    state: Literal["disabled"] = "disabled"


class SetValue(ContractModel):
    state: Literal["set"] = "set"
    value: StrictInt | FiniteNumber | StrictStr | Quantity | RecordReference


Selection = Annotated[SetValue | Unset | Disabled, Field(discriminator="state")]


class SettingOverride(ContractModel):
    key: Identifier
    selection: Selection


class EngineeringRequirement(ContractModel):
    requirement_id: Identifier
    description: Text


class ConsumerRequirements(ContractModel):
    consumer_id: ConsumerId
    # A required setting must be set, not merely present or explicitly disabled.
    required_settings: tuple[Identifier, ...] = ()
    engineering_requirements: tuple[EngineeringRequirement, ...] = ()

    @model_validator(mode="after")
    def distinct_requirements(self) -> Self:
        unique(self.required_settings, "required setting keys")
        unique((r.requirement_id for r in self.engineering_requirements), "engineering requirement IDs")
        return self


class EngineeringInput(ContractModel):
    consumer_id: ConsumerId
    requirement_id: Identifier
    status: Literal["supplied", "unresolved", "invalid"]
    references: tuple[RecordReference, ...] = ()
    reason: Text | None = None

    @model_validator(mode="after")
    def evidence_status(self) -> Self:
        if self.status == "supplied":
            unique((r.record_id for r in self.references), "engineering reference IDs")
        elif len(set(self.references)) != len(self.references):
            raise ValueError("Duplicate engineering reference")
        if self.status == "supplied" and not self.references:
            raise ValueError("Supplied engineering inputs need source/owner record references")
        if self.status != "supplied" and self.reason is None:
            raise ValueError("Unresolved/invalid engineering inputs need an explicit reason")
        return self


class SettingsRequest(ContractModel):
    schema_version: Literal["work-instruction-settings/1"] = SETTINGS_VERSION
    catalog_version: Literal["work-instruction-settings-catalog/1"] = CATALOG_VERSION
    project_source: RecordReference | None = None
    overrides: tuple[SettingOverride, ...] = ()
    consumers: Annotated[tuple[ConsumerRequirements, ...], Field(min_length=1)]
    engineering_inputs: tuple[EngineeringInput, ...] = ()

    @model_validator(mode="after")
    def input_identity(self) -> Self:
        unique((o.key for o in self.overrides), "override keys")
        unique((c.consumer_id for c in self.consumers), "consumer IDs")
        pairs = tuple((e.consumer_id, e.requirement_id) for e in self.engineering_inputs)
        if len(set(pairs)) != len(pairs):
            raise ValueError("Duplicate engineering input for a consumer/requirement")
        if self.overrides and self.project_source is None:
            raise ValueError("Explicit project overrides require a versioned source reference")
        return self


@dataclass(frozen=True)
class _Definition:
    kind: Literal["integer", "quantity", "choice", "reference"]
    purpose: str
    default: Selection = Unset()
    unit: str | None = None
    quantity_kind: QuantityKind | None = None
    minimum: float = 0
    maximum_exclusive: float | None = None
    choices: tuple[str, ...] = ()
    allow_disabled: bool = False


def _quantity(value: float, unit: str, kind: QuantityKind) -> SetValue:
    return SetValue(value=Quantity(value=value, unit=unit, quantity_kind=kind))


# These are computational controls, never manufacturing tolerances or safety limits.
_CATALOG = MappingProxyType({
    "numerical.relative_roundoff": _Definition(
        "quantity", "Dimensionless numerical comparison roundoff; never acceptance criteria.",
        _quantity(1e-9, "dimensionless", "ratio"), "dimensionless", "ratio", maximum_exclusive=1),
    "numerical.length_roundoff": _Definition(
        "quantity", "Length computation roundoff; never required fit or clearance.",
        _quantity(1e-9, "m", "length"), "m", "length"),
    "numerical.angular_roundoff": _Definition(
        "quantity", "Angular computation roundoff; never an allowed assembly misalignment.",
        _quantity(1e-9, "radian", "angle"), "radian", "angle"),
    "search.max_candidates": _Definition(
        "integer", "Maximum retained candidates, bounded by evaluated expansions.", SetValue(value=1000), minimum=1),
    "search.max_expansions": _Definition(
        "integer", "Maximum search expansions; exhaustion is not proof of infeasibility.", SetValue(value=10000), minimum=1),
    "search.max_refinements": _Definition(
        "integer", "Maximum refinements; zero means no refinement attempts.", SetValue(value=10)),
    "search.time_budget": _Definition(
        "quantity", "Search elapsed-time budget; zero allows no further work; disabled means no time cap.",
        unit="s", quantity_kind="duration", allow_disabled=True),
    "search.travel_bound": _Definition(
        "quantity", "Search exploration distance only; zero permits no translation; never a safe travel envelope.",
        unit="m", quantity_kind="length"),
    "search.objective_policy": _Definition(
        "reference", "Explicit versioned objective policy; the search owner checks applicability and support."),
    "query.max_evaluations": _Definition(
        "integer", "Maximum assembly connection query evaluations.", SetValue(value=1000), minimum=1),
    "solver.max_evaluations": _Definition(
        "integer", "Maximum specialist solver evaluations; consumers own enforcement.", SetValue(value=10000), minimum=1),
    "display.length_unit": _Definition(
        "choice", "Report display preference, independent of canonical calculation units.",
        choices=("mm", "cm", "m", "in", "ft")),
})

_NUMERICAL = ("numerical.relative_roundoff", "numerical.length_roundoff", "numerical.angular_roundoff")
_SEARCH = ("search.max_candidates", "search.max_expansions", "search.max_refinements",
           "search.time_budget", "search.travel_bound", "search.objective_policy")
_PHYSICS = tuple(k for k in _CATALOG if not k.startswith("display."))
_CONSUMER_KEYS = MappingProxyType({
    "wi_plan": tuple(_CATALOG),
    "wi_cad_entry": _PHYSICS,
    "wi_execution": _PHYSICS,
    "wi_start": _NUMERICAL + _SEARCH,
    "wi_search_bridge": _PHYSICS,
    "wi_interfaces": _NUMERICAL + ("query.max_evaluations",),
    "wi_base": _NUMERICAL + ("solver.max_evaluations",),
    "wi_motion": _NUMERICAL + ("solver.max_evaluations", "search.max_refinements", "search.time_budget"),
    "wi_state_motion": _NUMERICAL + ("solver.max_evaluations", "search.max_refinements", "search.time_budget"),
    "wi_state_support": _NUMERICAL + ("solver.max_evaluations",),
    "wi_sequence": _NUMERICAL + _SEARCH,
    "wi_joint_rules": ("numerical.relative_roundoff", "solver.max_evaluations"),
    "joining_calculations": ("numerical.relative_roundoff", "solver.max_evaluations"),
    "wi_auto": _NUMERICAL + _SEARCH + ("query.max_evaluations", "solver.max_evaluations"),
    "wi_run_records": tuple(_CATALOG),
})

# Bounded execution cannot be removed by omitting an extra caller requirement.
# Additional owner-declared policy requirements can only strengthen these.
_REQUIRED_SETTINGS = MappingProxyType({
    "wi_start": ("search.max_expansions",),
    "wi_search_bridge": ("search.max_expansions", "solver.max_evaluations", "query.max_evaluations"),
    "wi_interfaces": ("query.max_evaluations",),
    "wi_base": ("solver.max_evaluations",),
    "wi_motion": ("solver.max_evaluations",),
    "wi_state_motion": ("solver.max_evaluations",),
    "wi_state_support": ("solver.max_evaluations",),
    "wi_sequence": ("search.max_expansions",),
    "wi_joint_rules": ("solver.max_evaluations",),
    "joining_calculations": ("solver.max_evaluations",),
    "wi_auto": ("search.max_expansions", "solver.max_evaluations", "query.max_evaluations"),
})


def _required_for(consumer: ConsumerRequirements) -> tuple[str, ...]:
    return tuple(sorted(set(consumer.required_settings) | set(_REQUIRED_SETTINGS.get(consumer.consumer_id, ()))))


def _reference_order(reference: RecordReference) -> tuple[str, str, str]:
    return reference.record_id, reference.revision, reference.record_sha256


def _hash(value: object) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _canonical_records(records: tuple[ContractModel, ...]) -> bytes:
    """Compare complete records using the same numeric rules as their fingerprints.

    Model equality treats an integer and an equal float as identical. Canonical
    JSON retains that distinction, including within provenance, while preserving
    the shared encoding's intentional equivalence of negative and positive zero.
    """
    return canonical_json_bytes([record.model_dump(mode="json") for record in records])


def catalog_document() -> dict:
    """Return a detached, JSON-ready description of supported fields and consumers."""
    return {"version": CATALOG_VERSION, "precedence": ["defaults", "project_override"],
            "fields": {key: {
                "kind": d.kind, "purpose": d.purpose, "default": d.default.model_dump(mode="json"),
                "unit": d.unit, "quantity_kind": d.quantity_kind, "minimum": d.minimum,
                "maximum_exclusive": d.maximum_exclusive, "choices": list(d.choices),
                "allow_disabled": d.allow_disabled,
            } for key, d in sorted(_CATALOG.items())},
            "consumers": {key: sorted(values) for key, values in sorted(_CONSUMER_KEYS.items())},
            "required_by_consumer": {key: sorted(values) for key, values in sorted(_REQUIRED_SETTINGS.items())}}


def _catalog_reference() -> RecordReference:
    return RecordReference(record_id="planning-settings-catalog", revision=CATALOG_VERSION,
                           record_sha256=_hash(catalog_document()))


class SettingsIssue(ContractModel):
    code: Literal["unknown_key", "invalid_value", "incompatible_units", "invalid_range",
                  "cross_field", "undeclared_requirement", "missing_setting", "disabled_setting",
                  "missing_engineering", "unresolved_engineering", "invalid_engineering"]
    path: Text
    message: Text
    consumers: tuple[ConsumerId, ...]


class SettingsResolutionError(ValueError):
    """Invalid settings produce structured issues and no usable snapshot."""
    def __init__(self, issues: tuple[SettingsIssue, ...]):
        self.issues = issues
        super().__init__("; ".join(f"{i.path}: {i.message}" for i in issues))


class Contribution(ContractModel):
    layer: Literal["defaults", "project_override"]
    source: RecordReference
    selection: Selection


class EffectiveSetting(ContractModel):
    key: Identifier
    selection: Selection
    provenance: Annotated[tuple[Contribution, ...], Field(min_length=1)]
    conversion_schema: Text | None = None


class EngineeringResolution(ContractModel):
    requirement: EngineeringRequirement
    status: Literal["missing", "supplied", "unresolved", "invalid"]
    references: tuple[RecordReference, ...] = ()
    reason: Text | None = None
    validation_scope: Literal["reference_presence_only"] = "reference_presence_only"


def _normalize(selection: Selection, d: _Definition) -> tuple[Selection, str | None]:
    if isinstance(selection, Unset):
        return selection, None
    if isinstance(selection, Disabled):
        if not d.allow_disabled:
            raise ValueError("invalid_value: this setting cannot be disabled")
        return selection, None
    value = selection.value
    conversion_schema = None
    if d.kind == "integer":
        if type(value) is not int:
            raise ValueError("invalid_value: expected a strict integer")
        numeric = value
    elif d.kind == "quantity":
        if not isinstance(value, Quantity) or value.quantity_kind != d.quantity_kind:
            raise ValueError(f"incompatible_units: expected a typed {d.quantity_kind} quantity")
        try:
            converted = normalize_quantity(value, d.unit)
        except ValueError as exc:
            raise ValueError(f"incompatible_units: {exc}") from exc
        value = converted.normalized
        conversion_schema = converted.conversion_schema
        numeric = value.value
    elif d.kind == "choice":
        if value not in d.choices:
            raise ValueError(f"invalid_value: expected one of {d.choices}")
        return selection, None
    else:
        if not isinstance(value, RecordReference):
            raise ValueError("invalid_value: expected a versioned policy record reference")
        return selection, None
    if numeric < d.minimum or (d.maximum_exclusive is not None and numeric >= d.maximum_exclusive):
        raise ValueError(f"invalid_range: value must be >= {d.minimum}"
                         + (f" and < {d.maximum_exclusive}" if d.maximum_exclusive is not None else ""))
    return SetValue(value=value), conversion_schema


def _resolve(request: SettingsRequest) -> tuple[tuple[EffectiveSetting, ...], tuple[SettingsIssue, ...]]:
    consumers = tuple(sorted(c.consumer_id for c in request.consumers))
    issues: list[SettingsIssue] = []
    settings: list[EffectiveSetting] = []
    overrides = {o.key: o for o in request.overrides}
    catalog_source = _catalog_reference()
    for key in sorted(overrides.keys() - _CATALOG.keys()):
        issues.append(SettingsIssue(code="unknown_key", path=f"overrides.{key}",
                                    message="Unsupported setting key; engineering values are not settings", consumers=consumers))
    for consumer in sorted(request.consumers, key=lambda c: c.consumer_id):
        for key in _required_for(consumer):
            if key not in _CONSUMER_KEYS[consumer.consumer_id]:
                issues.append(SettingsIssue(code="unknown_key", path=f"consumers.{consumer.consumer_id}.{key}",
                                            message="Setting is not in this consumer's supported policy subset",
                                            consumers=(consumer.consumer_id,)))
    declared = {(c.consumer_id, r.requirement_id) for c in request.consumers for r in c.engineering_requirements}
    for item in sorted(request.engineering_inputs, key=lambda e: (e.consumer_id, e.requirement_id)):
        if (item.consumer_id, item.requirement_id) not in declared:
            issues.append(SettingsIssue(code="undeclared_requirement", path=f"engineering_inputs.{item.requirement_id}",
                                        message="Engineering input has no declared consumer requirement", consumers=(item.consumer_id,)))
    for key, definition in sorted(_CATALOG.items()):
        history = [Contribution(layer="defaults", source=catalog_source, selection=definition.default)]
        if key in overrides:
            history.append(Contribution(layer="project_override", source=request.project_source, selection=overrides[key].selection))
        try:
            selection, conversion_schema = _normalize(history[-1].selection, definition)
        except ValueError as exc:
            code, _, message = str(exc).partition(": ")
            issues.append(SettingsIssue(code=code, path=f"settings.{key}", message=message,
                                        consumers=tuple(c for c in consumers if key in _CONSUMER_KEYS[c])))
            continue
        settings.append(EffectiveSetting(key=key, selection=selection, provenance=tuple(history), conversion_schema=conversion_schema))
    resolved = {s.key: s.selection for s in settings}
    candidates, expansions = resolved.get("search.max_candidates"), resolved.get("search.max_expansions")
    if isinstance(candidates, SetValue) and isinstance(expansions, SetValue) and candidates.value > expansions.value:
        issues.append(SettingsIssue(code="cross_field", path="settings.search.max_candidates",
                                    message="Retained candidates cannot exceed the search expansion budget",
                                    consumers=tuple(c for c in consumers if "search.max_candidates" in _CONSUMER_KEYS[c])))
    if issues:
        raise SettingsResolutionError(tuple(issues))
    for consumer in sorted(request.consumers, key=lambda c: c.consumer_id):
        for key in _required_for(consumer):
            selected = resolved[key]
            if not isinstance(selected, SetValue):
                issues.append(SettingsIssue(code="disabled_setting" if isinstance(selected, Disabled) else "missing_setting",
                                            path=f"settings.{key}", message=f"Required setting is {selected.state}",
                                            consumers=(consumer.consumer_id,)))
        for engineering in _engineering_for(request, consumer.consumer_id):
            if engineering.status != "supplied":
                issues.append(SettingsIssue(code=f"{engineering.status}_engineering",
                                            path=f"requirements.{consumer.consumer_id}.{engineering.requirement.requirement_id}",
                                            message=engineering.reason or "Required engineering input has not been supplied",
                                            consumers=(consumer.consumer_id,)))
    return tuple(settings), tuple(issues)


def _engineering_for(request: SettingsRequest, consumer_id: str) -> tuple[EngineeringResolution, ...]:
    consumer = next(c for c in request.consumers if c.consumer_id == consumer_id)
    supplied = {e.requirement_id: e for e in request.engineering_inputs if e.consumer_id == consumer_id}
    return tuple(EngineeringResolution(
        requirement=r, status=supplied[r.requirement_id].status if r.requirement_id in supplied else "missing",
        references=tuple(sorted(supplied[r.requirement_id].references, key=_reference_order)) if r.requirement_id in supplied else (),
        reason=supplied[r.requirement_id].reason if r.requirement_id in supplied else None,
    ) for r in sorted(consumer.engineering_requirements, key=lambda x: x.requirement_id))


class ConsumerSettings(ContractModel):
    schema_version: Literal["work-instruction-settings/1"] = SETTINGS_VERSION
    catalog_version: Literal["work-instruction-settings-catalog/1"] = CATALOG_VERSION
    consumer_id: ConsumerId
    snapshot_sha256: Sha256
    settings: tuple[EffectiveSetting, ...]
    required_settings: tuple[Identifier, ...]
    engineering: tuple[EngineeringResolution, ...]
    issues: tuple[SettingsIssue, ...]

    def relevant_fingerprint(self) -> str:
        """Behavior/evidence identity; full source history stays in the snapshot.

        Excluding override-file hashes and original unit spellings lets display
        edits and equivalent-unit edits reuse unchanged physics results.
        """
        return _hash({"encoding": "wi-settings-subset/1", "schema": self.schema_version,
                      "catalog": self.catalog_version, "consumer": self.consumer_id,
                      "audit_snapshot": self.snapshot_sha256 if self.consumer_id == "wi_run_records" else None,
                      "settings": [{"key": s.key, "selection": s.selection.model_dump(mode="json"),
                                    "conversion_schema": s.conversion_schema} for s in self.settings],
                      "required_settings": self.required_settings,
                      "engineering": [e.model_dump(mode="json") for e in self.engineering],
                      "issues": [i.model_dump(mode="json") for i in self.issues]})


class SettingsSnapshot(ContractModel):
    schema_version: Literal["work-instruction-settings/1"] = SETTINGS_VERSION
    request: SettingsRequest
    settings: tuple[EffectiveSetting, ...]
    issues: tuple[SettingsIssue, ...]

    @model_validator(mode="after")
    def validate_resolved_content(self) -> Self:
        settings, issues = _resolve(self.request)
        if (_canonical_records(self.settings) != _canonical_records(settings)
                or _canonical_records(self.issues) != _canonical_records(issues)):
            raise ValueError("Snapshot does not match the versioned resolution of its request")
        return self

    def for_consumer(self, consumer_id: str) -> ConsumerSettings:
        consumer = next((c for c in self.request.consumers if c.consumer_id == consumer_id), None)
        if consumer is None:
            raise ValueError(f"Consumer was not declared for this snapshot: {consumer_id}")
        return ConsumerSettings(
            consumer_id=consumer.consumer_id, snapshot_sha256=self.fingerprint(),
            settings=tuple(s for s in self.settings if s.key in _CONSUMER_KEYS[consumer_id]),
            required_settings=_required_for(consumer),
            engineering=_engineering_for(self.request, consumer_id),
            issues=tuple(i for i in self.issues if consumer_id in i.consumers),
        )

    def assert_coherent(self, *subsets: ConsumerSettings) -> None:
        """Reject stale/mixed/tampered handoffs, including equal policies from another revision."""
        for subset in subsets:
            expected = self.for_consumer(subset.consumer_id)
            if _canonical_records((subset,)) != _canonical_records((expected,)):
                raise ValueError(f"Stale or inconsistent settings handoff for {subset.consumer_id}")


def resolve_settings(request: SettingsRequest | dict) -> SettingsSnapshot:
    """Resolve once at workflow intake; no environment/CLI override layer is supported.

    Invalid structure/version -> Pydantic ValidationError. Invalid settings ->
    SettingsResolutionError with issues and no snapshot. Missing or unresolved
    declared requirements -> immutable snapshot with scoped blocking issues.
    """
    request = SettingsRequest.model_validate(request)
    # Canonical ordering makes input collection order irrelevant, unlike semantic arrays.
    request = request.validated_replace(
        overrides=tuple(sorted(request.overrides, key=lambda o: o.key)),
        consumers=tuple(c.validated_replace(
            required_settings=tuple(sorted(c.required_settings)),
            engineering_requirements=tuple(sorted(c.engineering_requirements, key=lambda r: r.requirement_id)),
        ) for c in sorted(request.consumers, key=lambda c: c.consumer_id)),
        engineering_inputs=tuple(e.validated_replace(references=tuple(sorted(e.references, key=_reference_order)))
                                 for e in sorted(request.engineering_inputs, key=lambda e: (e.consumer_id, e.requirement_id))),
    )
    settings, issues = _resolve(request)
    return SettingsSnapshot(request=request, settings=settings, issues=issues)


class ResultSettingsBinding(ContractModel):
    schema_version: Literal["work-instruction-settings/1"] = SETTINGS_VERSION
    consumer_id: ConsumerId
    producing_snapshot_sha256: Sha256
    relevant_settings_sha256: Sha256
    implementation_revision: Text
    dependencies: tuple[RecordReference, ...]

    @model_validator(mode="after")
    def distinct_dependencies(self) -> Self:
        unique((d.record_id for d in self.dependencies), "result dependency IDs")
        if self.dependencies != tuple(sorted(self.dependencies, key=lambda r: r.record_id)):
            raise ValueError("Result dependency references must be ordered by record_id")
        return self

    def cache_key(self) -> str:
        return _hash({"encoding": "wi-settings-result/1", "consumer": self.consumer_id,
                      "schema": self.schema_version, "settings": self.relevant_settings_sha256,
                      "implementation": self.implementation_revision,
                      "dependencies": [r.model_dump(mode="json") for r in self.dependencies]})


def bind_result(snapshot: SettingsSnapshot, consumer_id: str, *, implementation_revision: str,
                dependencies: tuple[RecordReference, ...]) -> ResultSettingsBinding:
    """Bind relevant policy and caller-declared CAD/state/evidence to a result.

    This only checks declared input completeness. It cannot establish source
    truth, specialist validity, physical feasibility or production approval.
    """
    snapshot = SettingsSnapshot.model_validate(snapshot)
    subset = snapshot.for_consumer(consumer_id)
    if subset.issues:
        raise SettingsResolutionError(subset.issues)
    references = tuple(RecordReference.model_validate(r) for r in dependencies)
    return ResultSettingsBinding(consumer_id=subset.consumer_id, producing_snapshot_sha256=snapshot.fingerprint(),
                                 relevant_settings_sha256=subset.relevant_fingerprint(),
                                 implementation_revision=implementation_revision,
                                 dependencies=tuple(sorted(references, key=lambda r: r.record_id)))


def can_reuse_result(binding: ResultSettingsBinding, snapshot: SettingsSnapshot, *,
                    implementation_revision: str, dependencies: tuple[RecordReference, ...]) -> bool:
    """Check relevant cache validity across snapshots; retain producing provenance on reuse."""
    binding = ResultSettingsBinding.model_validate(binding)
    if binding.consumer_id not in {c.consumer_id for c in snapshot.request.consumers}:
        return False
    try:
        current = bind_result(snapshot, binding.consumer_id, implementation_revision=implementation_revision,
                              dependencies=dependencies)
    except SettingsResolutionError:
        return False
    return current.cache_key() == binding.cache_key()


def affected_consumers(previous: SettingsSnapshot, current: SettingsSnapshot) -> tuple[str, ...]:
    """Return added, removed or changed policy/evidence consumers for invalidation."""
    old = {c.consumer_id: previous.for_consumer(c.consumer_id).relevant_fingerprint() for c in previous.request.consumers}
    new = {c.consumer_id: current.for_consumer(c.consumer_id).relevant_fingerprint() for c in current.request.consumers}
    return tuple(sorted(c for c in old.keys() | new.keys() if old.get(c) != new.get(c)))
