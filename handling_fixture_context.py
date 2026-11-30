"""Handling, tooling and fixture context: supplied facts, never suitability approval.

Uses the existing measurement and workplace evidence owners. Tool selection,
support/stability, motion/access and safety decisions remain with their owners.
"""
from __future__ import annotations

from datetime import datetime
from math import ulp
from typing import Annotated, Callable, Literal, Self

from pydantic import Field, StrictBool, SerializeAsAny, field_validator, model_validator

import workplace_context as wp
from operation_context import OperationContextResult
from work_instruction.assembly_contracts import (
    ActionCatalogue, AssemblyState, ContractContext, OccurrencePose, RecordReference,
    TransitionRecord, VersionedRecord,
)
from work_instruction.assembly_measurements import (
    ConversionRequest, ConversionResult, MeasurementObservation, QuantityTarget, convert_measurement,
)
from work_instruction.contract_core import ContractModel, Identifier, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Handling, tooling and fixture context"
OWNER_ID = "handling_context"
SCHEMA = "handling-fixture-context/1"
IMPLEMENTATION_REVISION = "wi-handling-fixture-context-2"
HandlingMode = Literal["manual_lifting", "mechanical_lifting", "holding", "clamping", "support", "tool_operation"]
Refs = Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class ContextRecord(VersionedRecord):
    schema_version: Literal["handling-fixture-context/1"] = SCHEMA


class MeasuredFact(ContractModel):
    observation: MeasurementObservation
    target: QuantityTarget


class CentreOfMass(ContractModel):
    frame_id: Identifier
    coordinates: tuple[MeasuredFact, MeasuredFact, MeasuredFact]


class LoadProperties(ContextRecord):
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    sources: Refs
    mass: MeasuredFact | None = None
    weight_force: MeasuredFact | None = None
    centre_of_mass: CentreOfMass | None = None
    dimensions: tuple[MeasuredFact, ...] = ()
    geometry: tuple[RecordReference, ...] = ()
    gaps: tuple[Text, ...] = ()


class TaskCondition(ContractModel):
    name: Identifier
    value: Text
    sources: Refs


class HandlingTask(ContextRecord):
    operation: RecordReference | None
    scope: wp.WorkplaceScope
    mode: HandlingMode
    load: LoadProperties
    operations: RecordReference | None
    workplace: RecordReference | None
    before_state: SerializeAsAny[AssemblyState] | None = None
    after_state: SerializeAsAny[AssemblyState] | None = None
    transition: TransitionRecord | None = None
    poses: tuple[OccurrencePose, ...] = ()
    pose_basis: Literal["intended", "before_state", "after_state"] = "intended"
    state_provenance: Literal["planning_simulation"] = "planning_simulation"
    execution_observation: RecordReference | None = None
    conditions: tuple[TaskCondition, ...] = ()
    gaps: tuple[Text, ...] = ()

    @field_validator('before_state','after_state',mode='wrap')
    @classmethod
    def preserve_native_state(cls,value,handler):
        from work_instruction.state_context_bridge import validate_state
        return validate_state(value,handler)



class RatedCapacity(ContractModel):
    rating_id: Identifier
    quantity: MeasuredFact
    meaning: Literal["mass", "force"]
    arrangement: Text | None
    orientation: Text | None
    restrictions: tuple[Text, ...] = ()
    sources: Refs


class Device(ContextRecord):
    asset: wp.EntityReference
    kind: Literal["device", "tool", "fixture", "adapter"]
    sources: Refs
    documented_uses: tuple[HandlingMode, ...] = ()
    capabilities: tuple[Text, ...] = ()
    capacities: tuple[RatedCapacity, ...] = ()
    geometry: tuple[RecordReference, ...] = ()
    restrictions: tuple[Text, ...] = ()
    gaps: tuple[Text, ...] = ()


class DeviceUse(ContextRecord):
    task: RecordReference
    device: RecordReference
    adapters: tuple[RecordReference, ...] = ()
    attachment_arrangement: Text | None
    lifting_points: tuple[Text, ...] = ()
    load_path: Text | None
    restrictions: tuple[Text, ...] = ()
    sources: Refs
    # Omitting a requirement cannot mean that it is not required. A sourced,
    # current 'not_required' document is the explicit alternative.
    gaps: tuple[Text, ...] = ()


class EquipmentEvidence(ContractModel):
    device: RecordReference
    use: RecordReference
    kind: Literal["availability", "inspection", "calibration", "adapter_compatibility"]
    record: RecordReference


class ToolSelection(ContextRecord):
    owner_id: Literal["joining_tooling"] = "joining_tooling"
    task: RecordReference
    tool: RecordReference
    adapters: tuple[RecordReference, ...] = ()
    status: Literal["candidate", "selected"]
    selection_scope: Text
    evidence: Refs


class CompanyPolicy(ContextRecord):
    task: RecordReference
    adopted: StrictBool
    adoption_evidence: tuple[RecordReference, ...] = ()
    source: RecordReference
    measurement: RecordReference
    threshold: MeasuredFact
    trigger: Literal["greater_than", "at_least"]
    required_check: Text
    interpretation: Literal["company_policy_trigger_only"] = "company_policy_trigger_only"


class HandlingContextRequest(ContextRecord):
    context: ContractContext
    task: HandlingTask
    catalogue: ActionCatalogue | None = None
    operations: OperationContextResult | None = None
    workplace: wp.WorkplaceContextResult | None = None
    # Public workplace contracts own provider identity, temporal validity and
    # source registries for equipment evidence; handling adds exact-use scope.
    evidence: wp.WorkplaceContextResult
    devices: tuple[Device, ...] = ()
    uses: tuple[DeviceUse, ...] = ()
    equipment_evidence: tuple[EquipmentEvidence, ...] = ()
    selections: tuple[ToolSelection, ...] = ()
    policies: tuple[CompanyPolicy, ...] = ()
    invocation: RecordReference | None = None

    @model_validator(mode="after")
    def bindings(self) -> Self:
        task = self.task
        for result in (self.operations, self.workplace, self.evidence):
            if result is not None:
                result.request.context.assert_current(self.context)
        if task.operations != (self.operations.as_reference() if self.operations else None):
            raise ValueError("Task must bind the supplied operation context")
        if task.workplace != (self.workplace.as_reference() if self.workplace else None):
            raise ValueError("Task must bind the supplied workplace context")
        if self.evidence.request.scope != task.scope:
            raise ValueError("Equipment evidence must be evaluated at the exact task scope")
        if self.workplace:
            site = self.workplace.request.scope
            if site.site != task.scope.site or site.station is not None and site.station != task.scope.station:
                raise ValueError("Task site/station differs from supplied workplace context")
            if site.task is not None and site.task != task.scope.task or site.task_phase is not None and site.task_phase != task.scope.task_phase:
                raise ValueError("Task/phase differs from supplied workplace context")
            if self.workplace.request.as_of != self.evidence.request.as_of:
                raise ValueError("Site and equipment evidence must use the same as-of time")
        if self.operations and task.operation is not None:
            matches = [d for d in self.operations.request.declarations if d.as_reference() == task.operation]
            if len(matches) != 1:
                raise ValueError("Unknown or stale operation declaration")
            d = matches[0]
            for actual, supplied in ((d.action, task.scope.task), (d.station, task.scope.station)):
                if actual is not None and (supplied is None or actual.model_dump() != supplied.model_dump()):
                    raise ValueError("Handling task differs from operation action/station")
            if d.task_phase is not None and d.task_phase != task.scope.task_phase:
                raise ValueError("Handling task differs from operation phase")
            if d.state is not None and (task.before_state is None or d.state.owner != task.before_state.as_reference()
                                       or d.state.target_id != task.before_state.record_id):
                raise ValueError("Handling state differs from operation state")
        elif task.operation is not None:
            raise ValueError("Operation declaration needs its actual owner context")
        unique(task.load.occurrence_ids, "load occurrences")
        unique((p.occurrence_id for p in task.poses), "task poses")
        unique((c.name for c in task.conditions), "task conditions")
        for field in (self.devices, self.uses, self.selections, self.policies):
            unique((r.record_id for r in field), "handling record IDs")
        if len(set(self.equipment_evidence)) != len(self.equipment_evidence):
            raise ValueError("Duplicate equipment evidence mapping")
        if self.catalogue:
            self.catalogue.context.assert_current(self.context)
            if not set(task.load.occurrence_ids) <= self.catalogue.model.occurrence_ids():
                raise ValueError("Load contains an unknown occurrence")
            if task.scope.task and (task.scope.task.owner != self.catalogue.as_reference() or
                    task.scope.task.target_id not in {a.record_id for a in self.catalogue.actions}):
                raise ValueError("Handling task must bind the current canonical action")
            frames = {f.frame_id for f in self.catalogue.model.frames}
            for pose in task.poses:
                if not {pose.placement.parent_frame_id, pose.placement.child_frame_id} <= frames:
                    raise ValueError("Handling pose uses an unknown frame")
                original = next((o.placement for o in self.catalogue.model.inputs.occurrences if o.occurrence_id == pose.occurrence_id), None)
                if original and original.child_frame_id != pose.placement.child_frame_id:
                    raise ValueError("Handling pose reassigned an occurrence frame")
            if task.load.centre_of_mass and task.load.centre_of_mass.frame_id not in frames:
                raise ValueError("Centre of mass uses an unknown frame")
        elif task.before_state or task.after_state:
            raise ValueError("States require their current canonical catalogue")
        for state in (task.before_state, task.after_state):
            if state:
                state.assert_catalogue(self.catalogue)
        if task.transition:
            tr = task.transition
            tr.context.assert_current(self.context)
            if task.before_state is None or tr.request.expected_state != task.before_state.as_reference():
                raise ValueError("Transition must retain its exact before state")
            if tr.request.catalogue != self.catalogue.as_reference() or task.scope.task is None or tr.request.action_id != task.scope.task.target_id:
                raise ValueError("Transition differs from handling action/catalogue")
            if tr.outcome == "accepted" and (task.after_state is None or tr.resulting_state != task.after_state.as_reference()):
                raise ValueError("Accepted transition needs its exact resulting state")
        if not {p.occurrence_id for p in task.poses} <= set(task.load.occurrence_ids):
            raise ValueError("Handling pose is outside the declared load")
        if task.pose_basis != "intended":
            state = getattr(task, task.pose_basis)
            if state is None or any(next((o.placement for o in state.occurrences if o.occurrence_id == p.occurrence_id), None) != p.placement for p in task.poses):
                raise ValueError("State-based orientation differs from the named state")
        devices = {d.as_reference(): d for d in self.devices}
        unique((d.asset for d in self.devices), "equipment asset identities")
        uses = {u.as_reference(): u for u in self.uses}
        inputs = {i.record: i for i in self.evidence.request.inputs}
        records = {r.as_reference(): r for r in self.evidence.request.records}

        def external(value):
            if isinstance(value, wp.EntityReference):
                if value.owner not in inputs or wp.EntityKey(kind=value.kind, target_id=value.target_id) not in inputs[value.owner].entities:
                    raise ValueError("Unknown or stale equipment identity")
            elif isinstance(value, RecordReference):
                if value not in inputs:
                    raise ValueError("Handling evidence must bind an exact current source artifact")
            elif isinstance(value, ContractModel):
                for name in type(value).model_fields:
                    external(getattr(value, name))
            elif isinstance(value, tuple):
                for item in value:
                    external(item)
        external(task.load)
        external(task.conditions)
        external(task.execution_observation)
        observations = {}
        for path, fact, meaning, subject in _measurements(self):
            old = observations.setdefault(fact.observation.record_id, fact.observation)
            if old.fingerprint() != fact.observation.fingerprint():
                raise ValueError("Conflicting revisions of a handling observation")
            if fact.observation.attribution.subject_id != subject:
                raise ValueError("Handling measurement is attributed to another subject")
            if fact.target.quantity_kind != meaning:
                raise ValueError("Handling quantity target changes its required physical meaning")
        for device in self.devices:
            if device.asset.kind != "equipment":
                raise ValueError("Device identity must be an equipment identity")
            unique((r.rating_id for r in device.capacities), "rating IDs")
            external(device)
        for use in self.uses:
            if use.task != task.as_reference() or use.device not in devices:
                raise ValueError("Device use has a stale task or device")
            unique(use.adapters, "use adapters")
            if any(a not in devices or devices[a].kind != "adapter" for a in use.adapters) or use.device in use.adapters:
                raise ValueError("Use has an unknown or invalid adapter")
            external(use.sources)
        for entry in self.equipment_evidence:
            if entry.use not in uses or entry.device not in (uses[entry.use].device, *uses[entry.use].adapters):
                raise ValueError("Equipment evidence is for a different/stale device arrangement")
            record = records.get(entry.record)
            if (record is None or not isinstance(record.details, wp.FactDetails) or record.details.subject != devices[entry.device].asset
                    or record.details.property != entry.kind or record.details.value is None):
                raise ValueError("Equipment evidence must identify its actual typed device fact")
        for selection in self.selections:
            if selection.task != task.as_reference() or selection.tool not in devices or devices[selection.tool].kind != "tool":
                raise ValueError("Tool selection has a stale task or non-tool identity")
            if any(a not in devices or devices[a].kind != "adapter" for a in selection.adapters):
                raise ValueError("Tool selection has an unknown adapter")
            external(selection.evidence)
        available_observations = {f.observation.as_reference() for _, f, _, _ in _measurements(self) if f not in [p.threshold for p in self.policies]}
        for policy in self.policies:
            if policy.task != task.as_reference() or policy.measurement not in available_observations:
                raise ValueError("Policy trigger must bind the actual task and measured fact")
            external((policy.source, *policy.adoption_evidence))
            external(policy.threshold)
        _load_scope_resolved(self)
        return self


def _load_scope_resolved(request: HandlingContextRequest) -> bool:
    """Validate supplied relationships, without deciding what can move together.

    A whole declared group can extend a load containing an action/operation
    target. Merely sharing an assembly, group or contextual joint is insufficient.
    Unknown source-to-occurrence mappings stay unresolved, never name-matched.
    """
    task, catalogue = request.task, request.catalogue
    if catalogue is None or task.scope.task is None:
        return False
    action = next(a for a in catalogue.actions if a.record_id == task.scope.task.target_id)
    model = catalogue.model
    groups = {g.group_id: set(g.occurrence_ids) for g in model.groups}
    joints = {j.joint_id: set(j.occurrence_ids) for j in model.joints}
    load = set(task.load.occurrence_ids)

    def related(targets: set[str]) -> bool:
        if not load.intersection(targets):
            return False
        allowed = set(targets)
        for members in groups.values():
            if members <= load and members.intersection(targets):
                allowed.update(members)
        return load <= allowed

    action_targets = {o.occurrence_id for o in action.occurrences}
    for group_id in action.group_ids:
        action_targets.update(groups[group_id])
    # Joint context must not override an explicitly identified physical target.
    # Joint-only actions still have a deterministic member mapping.
    if not action_targets:
        for joint_id in action.joint_ids:
            action_targets.update(joints[joint_id])
    if action_targets and not related(action_targets):
        raise ValueError("Load occurrence scope is unrelated to the canonical action targets")
    if request.operations is None or task.operation is None:
        return False
    operation = next(d for d in request.operations.request.declarations if d.as_reference() == task.operation)
    owners = {catalogue.as_reference(), model.as_reference()}
    definitions: dict[str, set[str]] = {}
    for occurrence in (*model.inputs.occurrences, *model.authored_occurrences):
        definitions.setdefault(occurrence.definition_id, set()).add(occurrence.occurrence_id)
    mapping = {"occurrence": {i: {i} for i in model.occurrence_ids()},
               "group": groups, "joint": joints, "part": definitions}
    operation_targets: set[str] = set()
    complete = bool(operation.targets)
    for target in operation.targets:
        members = mapping.get(target.kind, {}).get(target.target_id) if target.owner in owners else None
        if members is None:
            complete = False
        else:
            operation_targets.update(members)
    if complete and not related(operation_targets):
        raise ValueError("Load occurrence scope is unrelated to the selected operation targets")
    return bool(action_targets) and complete


def _policy_triggered(observed, threshold, trigger: str) -> bool:
    """Ignore only cross-unit conversion roundoff, never a physical tolerance."""
    if observed.original.unit == threshold.original.unit:
        # Preserve even real differences lost by conversion to a display unit.
        a, b = observed.original.value, threshold.original.value
    else:
        a, b = observed.normalized.value, threshold.normalized.value
        if abs(a - b) <= 8 * max(ulp(a), ulp(b)):
            return trigger == "at_least"
    return a > b if trigger == "greater_than" else a >= b


def _measurements(request):
    load = request.task.load
    for name, meaning in (("mass", "mass"), ("weight_force", "force")):
        if getattr(load, name):
            yield "load." + name, getattr(load, name), meaning, load.record_id
    if load.centre_of_mass:
        for axis, fact in zip("xyz", load.centre_of_mass.coordinates):
            yield "load.centre_of_mass." + axis, fact, "length", load.record_id
    for i, fact in enumerate(load.dimensions):
        yield f"load.dimensions.{i}", fact, "length", load.record_id
    for device in request.devices:
        for rating in device.capacities:
            yield f"device.{device.record_id}.capacity.{rating.rating_id}", rating.quantity, rating.meaning, device.asset.target_id
    for policy in request.policies:
        yield "policy." + policy.record_id, policy.threshold, policy.threshold.target.quantity_kind, policy.record_id


class ContextIssue(ContractModel):
    code: Identifier
    message: Text
    record: RecordReference | None = None


class MeasurementOutcome(ContractModel):
    path: Text
    conversion: ConversionResult
    evidence_status: Text


class UseOutcome(ContractModel):
    use: RecordReference
    device: RecordReference
    availability: Literal["available_as_supplied", "unavailable_as_supplied", "unresolved"]
    evidence: tuple[RecordReference, ...]
    suitability: Literal["not_assessed"] = "not_assessed"


class PolicyOutcome(ContractModel):
    policy: RecordReference
    status: Literal["triggered", "not_triggered", "not_adopted", "unresolved"]
    meaning: Literal["company_policy_trigger_only"] = "company_policy_trigger_only"


class CheckRequest(ContractModel):
    owner_id: Literal["joining_tooling", "wi_state_support", "wi_execution", "cad_osha", "wi_independent"]
    task: RecordReference
    uses: tuple[RecordReference, ...]
    purpose: Text
    status: Literal["required_not_performed"] = "required_not_performed"


def _derive(request):
    task = request.task
    issues, measurements, outcomes, policies = [], [], [], []

    def issue(code, message, record=None):
        issues.append(ContextIssue(code=code, message=message, record=record))
    if request.operations is None or task.operation is None:
        issue("missing_operation", "Supply the actual operation context and declaration")
    if request.catalogue is None or task.scope.task is None:
        issue("missing_canonical_task", "Occurrence/action mapping is unresolved; no action is invented")
    if not _load_scope_resolved(request):
        issue("unresolved_load_scope", "Supply explicit current operation/action-to-load occurrence mappings")
    if task.scope.site is None or task.scope.station is None or task.scope.task_phase is None:
        issue("missing_task_scope", "Supply site, station and task phase")
    for label, result in (("operation", request.operations), ("workplace", request.workplace)):
        if result is None or result.status != "normalized":
            issue("unresolved_" + label + "_context", "Retain missing/conflicting " + label + " facts for its owner")
    if task.before_state is None:
        issue("missing_state", "Exact planning state is unresolved")
    if set(p.occurrence_id for p in task.poses) != set(task.load.occurrence_ids):
        issue("missing_orientation", "Supply scoped orientation for every load occurrence")
    if task.load.mass is None and task.load.weight_force is None:
        issue("missing_load", "Load mass/weight-force is unresolved; no value is calculated")
    if task.load.centre_of_mass is None:
        issue("missing_centre_of_mass", "Support/handling owner needs scoped centre-of-mass evidence or its own unresolved assessment")
    if not task.load.geometry and not task.load.dimensions:
        issue("missing_load_geometry", "Load dimensions/geometry are unresolved")
    if task.mode == "manual_lifting":
        missing = {"grip", "reach", "posture", "frequency"} - {c.name for c in task.conditions}
        if missing:
            issue("missing_manual_conditions", "Supply task conditions: " + ", ".join(sorted(missing)))
    elif not request.uses:
        issue("missing_device_use", "Inventory/selection alone does not establish the actual handling arrangement")
    for gap in (*task.gaps, *task.load.gaps):
        issue("supplied_gap", gap)
    by_observation, unresolved_observations = {}, set()
    for path, fact, meaning, _ in _measurements(request):
        conversion = convert_measurement(ConversionRequest(record_id="units:" + fact.observation.fingerprint(),
            revision=fact.observation.revision, observation=fact.observation, target=fact.target))
        measurements.append(MeasurementOutcome(path=path, conversion=conversion, evidence_status=fact.observation.attribution.evidence_status))
        by_observation[fact.observation.as_reference()] = conversion
        if conversion.quantity is None:
            unresolved_observations.add(fact.observation.as_reference())
        for finding in conversion.issues:
            issue(finding.code, path + ": " + finding.message, fact.observation.as_reference())
        if fact.observation.attribution.evidence_status in {"conflicting", "unresolved", "rejected"} or fact.observation.unresolved_reason:
            issue("unresolved_measurement_evidence", path + ": " + (fact.observation.unresolved_reason or fact.observation.attribution.evidence_status))
            unresolved_observations.add(fact.observation.as_reference())
        if fact.observation.attribution.purpose != "physical_value":
            issue("nonphysical_measurement_purpose", path + ": uncertainty/tolerance values cannot stand in for physical values")
            unresolved_observations.add(fact.observation.as_reference())
        if conversion.quantity and conversion.quantity.normalized.value < 0 and (
                meaning in {"mass", "force"} or path.startswith("load.dimensions")):
            issue("negative_physical_magnitude", path + ": negative load, capacity or dimension magnitude remains unresolved")
            unresolved_observations.add(fact.observation.as_reference())
    devices = {d.as_reference(): d for d in request.devices}
    evidence = {r.as_reference(): r for r in request.evidence.request.records}
    normalized = {r.record: r for r in request.evidence.records}
    for use in request.uses:
        if use.attachment_arrangement is None or use.load_path is None:
            issue("unresolved_attachment", "Attachment arrangement/load path must be supplied for this use", use.as_reference())
        if task.mode == "mechanical_lifting" and not use.lifting_points:
            issue("missing_lifting_points", "Lifting points are unresolved; none are inferred", use.as_reference())
        for gap in use.gaps:
            issue("supplied_gap", gap, use.as_reference())
        for device_ref in (use.device, *use.adapters):
            member = devices[device_ref]
            if task.mode not in member.documented_uses:
                issue("undocumented_device_use", "No documented capability for " + task.mode, device_ref)
            if not member.geometry:
                issue("missing_equipment_geometry", "Supply geometry for motion/access checking", device_ref)
            if task.mode != "tool_operation" and not member.capacities:
                issue("missing_capacity", "Documented capacity is unresolved; no rating is inferred", device_ref)
            for rating in member.capacities:
                if rating.arrangement is None or rating.orientation is None:
                    issue("unscoped_capacity", "Capacity needs its original arrangement/orientation conditions", device_ref)
            for gap in member.gaps:
                issue("supplied_gap", gap, device_ref)
            records, available = [], "unresolved"
            kinds = ["availability", "inspection", "calibration"]
            if device_ref in use.adapters:
                kinds.append("adapter_compatibility")
            for kind in kinds:
                entries = [e for e in request.equipment_evidence if e.device == device_ref and e.use == use.as_reference() and e.kind == kind]
                records.extend(e.record for e in entries)
                valid = [e for e in entries if normalized[e.record].status == "usable_supplied_context"]
                values = {evidence[e.record].details.value for e in valid}
                # Every supplied record remains in the request, including failed,
                # expired, out-of-scope and contradictory records.
                good = {"available"} if kind == "availability" else {"passed", "not_required"}
                if len(values) != 1 or not values <= good or len(valid) != len(entries):
                    issue("unresolved_" + kind, "Missing, invalid, conflicting or adverse " + kind + " evidence for this exact use", device_ref)
                if kind == "availability" and len(values) == 1 and len(valid) == len(entries):
                    available = {"available": "available_as_supplied", "unavailable": "unavailable_as_supplied"}.get(next(iter(values)), "unresolved")
            outcomes.append(UseOutcome(use=use.as_reference(), device=device_ref, availability=available, evidence=tuple(records)))
    for selection in request.selections:
        if not any(u.device == selection.tool and u.adapters == selection.adapters for u in request.uses):
            issue("selection_without_use", "Selected/candidate tool has no exact use, availability or access evidence", selection.as_reference())
    for policy in request.policies:
        status = "not_adopted"
        if policy.adopted:
            status = "unresolved"
            observed = by_observation[policy.measurement]
            threshold = by_observation[policy.threshold.observation.as_reference()]
            if (policy.adoption_evidence and observed.quantity and threshold.quantity
                    and policy.measurement not in unresolved_observations
                    and policy.threshold.observation.as_reference() not in unresolved_observations):
                source = observed.request.observation
                if source.attribution.evidence_status in {"declared", "verified"} and policy.threshold.observation.attribution.evidence_status in {"declared", "verified"} and not source.unresolved_reason and not policy.threshold.observation.unresolved_reason:
                    comparison = convert_measurement(ConversionRequest(record_id="policy-units:" + policy.fingerprint(), revision=policy.revision,
                        observation=source, target=policy.threshold.target))
                    if comparison.quantity:
                        status = "triggered" if _policy_triggered(comparison.quantity, threshold.quantity, policy.trigger) else "not_triggered"
            if status == "unresolved":
                issue("unresolved_policy", "Adopted trigger needs adoption evidence and compatible resolved quantities", policy.as_reference())
        policies.append(PolicyOutcome(policy=policy.as_reference(), status=status))
    uses = tuple(u.as_reference() for u in request.uses)
    purposes = {
        "joining_tooling": "Match/rank/select tooling and adapter compatibility; preserve separate availability and access checks",
        "wi_state_support": "Assess exact state, load, pose, attachment, holding/clamping/support arrangement and stability",
        "wi_execution": "Route exact equipment/adapter/fixture geometry, restrictions and unresolved motion/access checks",
        "cad_osha": "Assess handling task and site evidence; adopted company triggers are not regulatory limits or suitability approval",
        "wi_independent": "Assess independent build/transfer/mount conditions using scoped load and device facts",
    }
    checks = tuple(CheckRequest(owner_id=owner, task=task.as_reference(), uses=uses, purpose=purpose) for owner, purpose in purposes.items())
    checks += tuple(CheckRequest(owner_id="cad_osha", task=task.as_reference(), uses=uses, purpose=policy.required_check)
        for policy, outcome in zip(request.policies, policies) if outcome.status == "triggered")
    return tuple(measurements), tuple(outcomes), tuple(policies), checks, tuple(issues)


class HandlingContextResult(ContextRecord):
    implementation_revision: Literal["wi-handling-fixture-context-2"] = IMPLEMENTATION_REVISION
    request: HandlingContextRequest
    measurements: tuple[MeasurementOutcome, ...]
    uses: tuple[UseOutcome, ...]
    policies: tuple[PolicyOutcome, ...]
    required_checks: tuple[CheckRequest, ...]
    issues: tuple[ContextIssue, ...]
    status: Literal["normalized", "needs_information"]
    validation_scope: Literal["supplied_handling_facts_and_units_only"] = "supplied_handling_facts_and_units_only"
    suitability: Literal["not_assessed"] = "not_assessed"
    execution_readiness: Literal["not_assessed"] = "not_assessed"

    @model_validator(mode="after")
    def derived(self) -> Self:
        expected = _derive(self.request)
        actual = (self.measurements, self.uses, self.policies, self.required_checks, self.issues)
        def encode(values):
            return canonical_json_bytes([[v.model_dump(mode="json") for v in seq] for seq in values])
        if encode(expected) != encode(actual) or self.status != ("needs_information" if self.issues else "normalized"):
            raise ValueError("Handling result differs from its exact supplied request")
        return self

    def assert_current(self, request: HandlingContextRequest) -> None:
        if self.request.fingerprint() != HandlingContextRequest.model_validate(request).fingerprint():
            raise ValueError("Handling result is stale: task, device, pose, load, site or evidence changed")


def normalize_handling_context(request: HandlingContextRequest | dict) -> HandlingContextResult:
    request = HandlingContextRequest.model_validate(request)
    measurements, uses, policies, checks, issues = _derive(request)
    return HandlingContextResult(record_id="handling:" + request.record_id, revision=request.revision,
        request=request, measurements=measurements, uses=uses, policies=policies, required_checks=checks,
        issues=issues, status="needs_information" if issues else "normalized")


class DependentCheck(ContractModel):
    record: RecordReference
    handling_context: RecordReference
    owner_id: Identifier


class ContextInvalidation(ContractModel):
    previous: RecordReference
    current: RecordReference
    invalidated: tuple[DependentCheck, ...]
    history: Literal["preserved"] = "preserved"

    @model_validator(mode="after")
    def bindings(self) -> Self:
        if any(d.handling_context != self.previous for d in self.invalidated) or self.previous == self.current and self.invalidated:
            raise ValueError("Invalidation must retain exact previous dependencies")
        unique((d.record for d in self.invalidated), "invalidated checks")
        return self


def context_invalidation(previous: HandlingContextResult, current: HandlingContextResult,
                         dependents: tuple[DependentCheck, ...] = ()) -> ContextInvalidation:
    previous, current = map(HandlingContextResult.model_validate, (previous, current))
    items = tuple(DependentCheck.model_validate(d) for d in dependents)
    if any(d.handling_context != previous.as_reference() for d in items):
        raise ValueError("Dependent checks must bind the prior context")
    return ContextInvalidation(previous=previous.as_reference(), current=current.as_reference(),
        invalidated=items if previous.as_reference() != current.as_reference() else ())


def context_diagnostics(result: HandlingContextResult, *, invalidation: ContextInvalidation | None = None):
    from run_records import RunDiagnostic
    result = HandlingContextResult.model_validate(result)
    findings = list(result.issues)
    if invalidation:
        invalidation = ContextInvalidation.model_validate(invalidation)
        if invalidation.current != result.as_reference():
            raise ValueError("Invalidation belongs to another handling result")
        if invalidation.previous != invalidation.current:
            findings.append(ContextIssue(code="handling_context_changed", message="Reassess registered dependent checks; prior evidence remains historical", record=invalidation.previous))
    return tuple(RunDiagnostic(code=i.code, severity="warning", message=i.message,
        affected=(dict(kind="assembly", target_id=result.request.context.assembly_id),),
        sources=(result.as_reference(), *((i.record,) if i.record else ())), scope=result.validation_scope,
        recovery="Request scoped facts from their owner and rerun affected specialist checks") for i in findings)


def handling_context_event(result: HandlingContextResult, *, event_id: str, run_id: str, attempt_id: str,
                           timestamp: datetime, clock_session_id: str, elapsed_ns: int,
                           invalidation: ContextInvalidation | None = None):
    from run_records import RunEvent
    result = HandlingContextResult.model_validate(result)
    return RunEvent(event_id=event_id, run_id=run_id, owner_id=OWNER_ID, stage_id="normalize_handling_context",
        attempt_id=attempt_id, timestamp=timestamp, clock_session_id=clock_session_id, elapsed_ns=elapsed_ns,
        context=result.request.context, kind="progress", message=f"{BUBBLE_NAME}: {result.status}; suitability and execution readiness not assessed",
        diagnostics=context_diagnostics(result, invalidation=invalidation),
        related_records=(result.as_reference(), result.request.as_reference(), result.request.task.as_reference(),
                         *(i.record for i in result.request.evidence.request.inputs)))


def _workflow_bindings(request, call):
    from operation_context import SCHEMA as OPS_SCHEMA
    current = {"ops_context": None, "workplace_context": None}
    catalogue = None
    for dep in call.dependencies:
        if dep.catalogue and dep.recipe and dep.catalogue.as_reference() != dep.recipe.catalogue.as_reference():
            raise ValueError("Conflicting current workflow catalogues")
        if dep.catalogue or dep.recipe:
            catalogue = dep.catalogue or dep.recipe.catalogue
        if dep.owner_id in current:
            schema, cls = (OPS_SCHEMA, OperationContextResult) if dep.owner_id == "ops_context" else (wp.SCHEMA, wp.WorkplaceContextResult)
            payloads = [p for p in dep.payloads if p.owner_schema == schema]
            if len(payloads) > 1:
                raise ValueError("Ambiguous current context payloads")
            current[dep.owner_id] = cls.model_validate_json(payloads[0].data_json) if payloads else None
    for name, result in (("ops_context", request.operations), ("workplace_context", request.workplace)):
        actual = current[name]
        if (result.as_reference() if result else None) != (actual.as_reference() if actual else None):
            raise ValueError("Handling must consume the actual current " + name + " owner payload")
    if (request.catalogue.as_reference() if request.catalogue else None) != (catalogue.as_reference() if catalogue else None):
        raise ValueError("Handling must consume the current workflow catalogue")
    # Candidate steps identify exact state revisions even before the future state
    # owner exposes full state payloads. Do not accept a same-source stale state.
    candidate = next((d.candidate for d in reversed(call.dependencies) if d.candidate), None)
    if candidate and request.task.scope.task:
        steps = [s for s in candidate.steps if s.action.record_id == request.task.scope.task.target_id]
        if steps:
            step = steps[0]
            if request.task.before_state is None or request.task.before_state.as_reference() != step.before_state:
                raise ValueError("Handling state differs from current candidate step")
            if request.task.after_state and request.task.after_state.as_reference() != step.after_state:
                raise ValueError("Handling after state differs from current candidate step")


def bind_handling_context(project: Callable, *, projection_revision: str):
    """Explicit captured-source projection, registered by the WI caller only."""
    from work_instruction.plan import OwnerBinding, OwnerPayload, OwnerResponse, OwnerResult, WorkflowIssue
    if not projection_revision.strip():
        raise ValueError("Source projection needs an explicit implementation revision")
    def run(invocation):
        call = invocation.call
        if call.owner_id != OWNER_ID or call.operation not in {"early_context", "state_context"}:
            raise ValueError("Handling context requires its named workflow context call")
        stop = invocation.control.stop_reason()
        payloads, findings, ready = (), (), False
        outcome = stop
        if stop is None:
            request = HandlingContextRequest.model_validate(project(invocation))
            request.context.assert_current(call.context)
            if request.invocation != call.as_reference():
                raise ValueError("Handling projection must bind this exact invocation")
            _workflow_bindings(request, call)
            result = normalize_handling_context(request)
            payloads = (OwnerPayload(record_id="payload:" + result.record_id, revision=result.revision,
                owner_schema=SCHEMA, data_json=canonical_json_bytes(result.model_dump(mode="json")).decode(),
                evidence=(request.as_reference(), result.as_reference(), request.evidence.as_reference())),)
            findings = tuple(WorkflowIssue(code=d.code, owner_id=OWNER_ID, stage=call.operation, message=d.message,
                blocking=True) for d in context_diagnostics(result))
            stop = invocation.control.stop_reason()
            ready = result.status == "normalized" and stop is None
            outcome = stop or ("succeeded" if ready else "needs_information")
        return OwnerResponse(OwnerResult(record_id="handling:" + call.record_id, revision="1", owner_id=OWNER_ID,
            operation=call.operation, call=call.as_reference(), context=call.context, outcome=outcome,
            findings=findings, context_ready=ready, payloads=payloads))
    return OwnerBinding(f"{IMPLEMENTATION_REVISION}:projection:{projection_revision}", run)
