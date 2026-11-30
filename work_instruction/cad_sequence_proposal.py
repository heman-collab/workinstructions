"""Diagnostic CAD sequence proposals (wi_auto), never an accepted action plan."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from types import MappingProxyType
from typing import Annotated, Callable, Literal, Mapping, Self
from uuid import uuid4

from pydantic import Field, model_validator
from run_records import RunDiagnostic

from .assembly_contracts import (ActionCatalogue, AssemblyModel, ContractContext, Quantity,
    RecordReference, VersionedRecord, normalize_quantity)
from .cad_entry import GeometryBinding
from .contract_core import ContractModel, FiniteNumber, Identifier, NonnegativeInteger, PositiveInteger, Text, unique
from .plan import OwnerPayload, RunControl
from .planning_settings import Disabled, ResultSettingsBinding, SetValue, SettingsSnapshot, bind_result

VERSION = "diagnostic-cad-proposals/2"
IMPLEMENTATION = "wi-auto-3"
DIRECTIONS = ("+x", "-x", "+y", "-y", "+z", "-z")
Direction = Literal["+x", "-x", "+y", "-y", "+z", "-z"]
Vector = tuple[FiniteNumber, FiniteNumber, FiniteNumber]
LIMITATIONS = (
    "Envelope clearance is not support, stability, tooling, joining or manufacturing validation.",
    "Envelope blockage or exhausted budgets do not prove physical infeasibility.",
    "Units and fixed bases are supplied hypotheses; hierarchy alone does not establish independent builds.",
    "Removed units are hypothesized to leave the scene; handling and the external workplace are unassessed.",
    "Motion evidence concerns this hypothetical parts-only translation, never another state or an authoritative planning receipt.",
)


class ProposalRecord(VersionedRecord):
    schema_version: Literal["diagnostic-cad-proposals/2"] = VERSION


class Bounds(ContractModel):
    minimum: Vector
    maximum: Vector
    unit: Literal["mm"] = "mm"

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if any(a > b for a, b in zip(self.minimum, self.maximum)):
            raise ValueError("Bounds minimum exceeds maximum")
        return self

    @classmethod
    def from_coordinates(cls, minimum, maximum, *, unit: str):
        def convert(values):
            return tuple(normalize_quantity(Quantity(value=v, unit=unit, quantity_kind="length"), "mm").normalized.value for v in values)
        return cls(minimum=convert(minimum), maximum=convert(maximum))


class OccurrenceEnvelope(ContractModel):
    occurrence_id: Identifier
    bounds: Bounds | None
    evidence: RecordReference
    unresolved_reason: Text | None = None

    @model_validator(mode="after")
    def availability(self) -> Self:
        if (self.bounds is None) != (self.unresolved_reason is not None):
            raise ValueError("Missing bounds require an explicit reason; resolved bounds cannot hide an unresolved reason")
        return self


class UnitHypothesis(ContractModel):
    unit_id: Identifier
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    assumption: Text
    status: Literal["hypothesis"] = "hypothesis"

    @model_validator(mode="after")
    def members(self) -> Self:
        unique(self.occurrence_ids, "hypothesis occurrences")
        return self


class ProposalPolicy(ContractModel):
    max_trials: PositiveInteger
    max_envelope_pairs: PositiveInteger
    max_solid_evaluations: PositiveInteger
    travel_mm: Annotated[FiniteNumber, Field(ge=0)]
    time_seconds: Annotated[FiniteNumber, Field(ge=0)] | None


class OccurrenceSolidMapping(ContractModel):
    occurrence_id: Identifier
    resource_id: Identifier


def resolved_policy(settings: SettingsSnapshot) -> ProposalPolicy:
    subset = settings.for_consumer("wi_auto")
    if subset.issues:
        raise ValueError("Diagnostic settings have unresolved requirements")
    values = {s.key: s.selection for s in subset.settings}
    def value(key):
        selection = values[key]
        if not isinstance(selection, SetValue):
            raise ValueError(f"Resolve an explicit diagnostic setting: {key}")
        return selection.value
    travel = value("search.travel_bound")
    if not isinstance(travel, Quantity):
        raise ValueError("Diagnostic travel requires a length quantity")
    time = values["search.time_budget"]
    seconds = None if isinstance(time, Disabled) else normalize_quantity(value("search.time_budget"), "s").normalized.value
    return ProposalPolicy(max_trials=value("search.max_expansions"), max_envelope_pairs=value("query.max_evaluations"),
        max_solid_evaluations=value("solver.max_evaluations"),
        travel_mm=normalize_quantity(travel, "mm").normalized.value, time_seconds=seconds)


class ProposalRequest(ProposalRecord):
    context: ContractContext
    model: AssemblyModel
    frame_id: Identifier
    envelopes: tuple[OccurrenceEnvelope, ...]
    units: Annotated[tuple[UnitHypothesis, ...], Field(min_length=1)]
    interfaces: Annotated[tuple[RecordReference, ...], Field(min_length=1)]
    interface_records: tuple[OwnerPayload, ...] = ()
    fixed_base_units: tuple[Identifier, ...] = ()
    base_evidence: tuple[RecordReference, ...] = ()
    settings: SettingsSnapshot
    directions: Annotated[tuple[Direction, ...], Field(min_length=1)] = DIRECTIONS
    motion_policy: Literal["envelopes_only", "require_scoped_solids"] = "envelopes_only"
    motion_implementation: Text | None = None
    geometry: tuple[GeometryBinding, ...] = ()
    occurrence_solids: tuple[OccurrenceSolidMapping, ...] = ()

    @model_validator(mode="after")
    def current_inputs(self) -> Self:
        self.model.context.assert_current(self.context)
        if self.frame_id not in {f.frame_id for f in self.model.frames}:
            raise ValueError("Bounds need one declared common frame; frame composition belongs to the scene owner")
        known = self.model.occurrence_ids()
        if not known or unique((e.occurrence_id for e in self.envelopes), "envelope IDs") != known:
            raise ValueError("Retain every occurrence, explicitly marking missing bounds")
        units = unique((u.unit_id for u in self.units), "unit IDs")
        if unique((o for u in self.units for o in u.occurrence_ids), "unit membership") != known:
            raise ValueError("Unit hypotheses must partition the exact occurrence inventory")
        if not unique(self.fixed_base_units, "fixed bases") <= units or bool(self.fixed_base_units) != bool(self.base_evidence):
            raise ValueError("Fixed base hypotheses require known units and explicit evidence")
        unique(self.directions, "diagnostic directions")
        unique((r.record_id for r in self.interfaces), "interface records")
        unique((r.record_id for r in self.interface_records), "connection-owner payloads")
        self.settings.for_consumer("wi_auto")
        for binding in self.context.settings:
            current = self.settings.for_consumer(binding.consumer_id)
            if binding.snapshot_sha256 != self.settings.fingerprint() or binding.relevant_settings_sha256 != current.relevant_fingerprint():
                raise ValueError("Proposal mixes source/settings contexts")
        if "wi_auto" not in {b.consumer_id for b in self.context.settings}:
            raise ValueError("Proposal context requires its wi_auto settings binding")
        policy = resolved_policy(self.settings)
        if any(not math.isfinite(v + sign * policy.travel_mm) for e in self.envelopes if e.bounds
               for v in (*e.bounds.minimum, *e.bounds.maximum) for sign in (-1, 1)):
            raise ValueError("Bounds and travel exceed finite numerical coordinates")
        if (self.motion_policy == "require_scoped_solids") != (self.motion_implementation is not None):
            raise ValueError("Declare the exact motion implementation only when scoped solid checks are required")
        unique((g.resource_id for g in self.geometry), "solid resources")
        unique((m.occurrence_id for m in self.occurrence_solids), "solid occurrence mappings")
        occurrences = {o.occurrence_id: o for o in self.model.inputs.occurrences}
        sources = {s.source_id: s for s in self.context.sources}
        geometry = {g.resource_id: g for g in self.geometry}
        if set(geometry) != {m.resource_id for m in self.occurrence_solids}:
            raise ValueError("Every solid resource needs an explicit occurrence mapping")
        for mapping in self.occurrence_solids:
            g = geometry[mapping.resource_id]
            occurrence = occurrences.get(mapping.occurrence_id)
            if (occurrence is None or g.geometry_reference != occurrence.geometry_reference
                    or g.source != sources.get(occurrence.source_id)):
                raise ValueError("Solid binding differs from its current source occurrence")
        return self


class HypotheticalState(ProposalRecord):
    proposal_request: RecordReference
    remaining_units: tuple[Identifier, ...]
    scope: Literal["hypothetical_removal"] = "hypothetical_removal"


class SolidMotionQuery(ProposalRecord):
    proposal_request: RecordReference
    state: RecordReference
    model: AssemblyModel
    frame_id: Identifier
    moving_occurrences: tuple[Identifier, ...]
    obstacle_occurrences: tuple[Identifier, ...]
    translation_mm: Vector
    geometry: tuple[GeometryBinding, ...]
    occurrence_solids: tuple[OccurrenceSolidMapping, ...]
    implementation_revision: Text
    max_evaluations: PositiveInteger
    scope: Literal["hypothetical_parts_only_translation"] = "hypothetical_parts_only_translation"


class MotionComparisonScope(ContractModel):
    """Motion-owner declarations needed before comparing with exact envelopes."""
    contact_rule: Literal["separating_initial_contact_allowed", "all_contact_blocks", "other"]
    clearance_mm: Annotated[FiniteNumber, Field(ge=0)]
    tolerance_mm: Annotated[FiniteNumber, Field(ge=0)]
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class SolidMotionReceipt(ProposalRecord):
    query: RecordReference
    outcome: Literal["clear", "collision", "unresolved", "failed"]
    coverage: Literal["full_requested_scope", "partial"]
    evaluations: NonnegativeInteger
    evidence: tuple[RecordReference, ...]
    explanation: Text
    comparison_scope: MotionComparisonScope | None = None
    scope: Literal["hypothetical_parts_only_translation"] = "hypothetical_parts_only_translation"

    @model_validator(mode="after")
    def evidence_scope(self) -> Self:
        if self.outcome in {"clear", "collision"} and (not self.evidence or self.evaluations == 0):
            raise ValueError("A motion finding requires owner evidence and actual evaluations")
        return self


@dataclass(frozen=True)
class MotionCapability:
    implementation_revision: str
    geometry: Mapping[str, object]
    check: Callable[[SolidMotionQuery, Mapping[str, object], RunControl], SolidMotionReceipt]


class RemovalTrial(ProposalRecord):
    state: HypotheticalState
    unit_id: Identifier
    direction: Direction
    checked_obstacles: tuple[Identifier, ...]
    blocked_envelopes: tuple[Identifier, ...]
    envelope_outcome: Literal["clear", "blocked", "incomplete", "travel_limited"]
    motion_query: SolidMotionQuery | None = None
    motion_receipt: SolidMotionReceipt | None = None

    def permits_removal(self, request: ProposalRequest) -> bool:
        if self.envelope_outcome in {"incomplete", "travel_limited"}:
            return False
        if request.motion_policy == "envelopes_only":
            return self.envelope_outcome == "clear"
        receipt = self.motion_receipt
        return bool(receipt and receipt.outcome == "clear" and receipt.coverage == "full_requested_scope")


class ProposalUsage(ContractModel):
    trials: NonnegativeInteger
    envelope_pairs: NonnegativeInteger
    motion_calls: NonnegativeInteger
    solid_evaluations_reported: NonnegativeInteger


class ProposalCoverage(ContractModel):
    """Unique target/obstacle counts and trial scope, never whole-plan coverage."""
    total_units: NonnegativeInteger
    total_occurrences: NonnegativeInteger
    attempted_units: NonnegativeInteger
    attempted_occurrences: NonnegativeInteger
    obstacle_only_occurrences: NonnegativeInteger
    removal_hypotheses_units: NonnegativeInteger
    removal_hypotheses_occurrences: NonnegativeInteger
    unattempted_movable_units: tuple[Identifier, ...]
    fixed_base_units: tuple[Identifier, ...]
    missing_bounds_occurrences: tuple[Identifier, ...]
    complete_envelope_trials: NonnegativeInteger
    partial_envelope_trials: NonnegativeInteger
    full_motion_receipts: NonnegativeInteger
    partial_motion_receipts: NonnegativeInteger
    motion_queries_without_receipts: NonnegativeInteger
    scope: Literal["retained_trials_only"] = "retained_trials_only"
    exhaustive_analysis: Literal[False] = False


def _coverage(request, trials, removed):
    units = {u.unit_id: set(u.occurrence_ids) for u in request.units}
    attempted = {t.unit_id for t in trials}
    movers = {o for u in attempted for o in units[u]}
    obstacles = {o for t in trials for u in t.checked_obstacles for o in units[u]}
    return ProposalCoverage(total_units=len(units), total_occurrences=len(request.model.occurrence_ids()),
        attempted_units=len(attempted), attempted_occurrences=len(movers), obstacle_only_occurrences=len(obstacles - movers),
        removal_hypotheses_units=len(removed), removal_hypotheses_occurrences=len({o for u in removed for o in units[u]}),
        unattempted_movable_units=sorted(set(units) - attempted - set(request.fixed_base_units)),
        fixed_base_units=request.fixed_base_units, missing_bounds_occurrences=sorted(e.occurrence_id for e in request.envelopes if e.bounds is None),
        complete_envelope_trials=sum(t.envelope_outcome != "incomplete" for t in trials),
        partial_envelope_trials=sum(t.envelope_outcome == "incomplete" for t in trials),
        full_motion_receipts=sum(bool(t.motion_receipt and t.motion_receipt.coverage == "full_requested_scope") for t in trials),
        partial_motion_receipts=sum(bool(t.motion_receipt and t.motion_receipt.coverage == "partial") for t in trials),
        motion_queries_without_receipts=sum(t.motion_query is not None and t.motion_receipt is None for t in trials))


def _discrepancies(request, trials):
    findings = []
    units = {u.unit_id: u.occurrence_ids for u in request.units}
    for trial in trials:
        receipt = trial.motion_receipt
        if receipt is None or (trial.envelope_outcome, receipt.outcome) not in {("clear", "collision"), ("blocked", "clear")}:
            continue
        comparison = receipt.comparison_scope
        comparable = (receipt.coverage == "full_requested_scope" and comparison is not None
            and comparison.contact_rule == "separating_initial_contact_allowed"
            and comparison.clearance_mm == 0 and comparison.tolerance_mm == 0)
        if not comparable:
            code, severity = "envelope_motion_scope_unconfirmed", "information"
            message = "Envelope and motion outcomes differ; full coverage or equivalent contact/clearance/tolerance scope is absent. No contradiction is established."
        elif trial.envelope_outcome == "blocked":
            code, severity = "envelope_refined_by_solids", "information"
            message = "Scoped solid clearance refines conservative envelope blockage; this is not a diagnostic contradiction."
        else:
            code, severity = "envelope_motion_disagreement", "warning"
            message = "Clear envelope and collision receipt disagree under the declared matching scope. The discrepancy remains unresolved."
        findings.append(RunDiagnostic(code=code, severity=severity, message=message,
            affected=[dict(kind="occurrence", target_id=o) for o in units[trial.unit_id]],
            sources=(request.as_reference(), trial.as_reference(), trial.motion_query.as_reference(), receipt.as_reference()),
            scope="Exact source/model, hypothetical state, frame and translation are bound by the query; envelope and motion findings remain in the original trial.",
            recovery="Source and motion owners retain review of bounds, contact rules and tolerance scope; no engineering approval or automatic resolution."))
    return tuple(findings)


def _unit_bounds(request):
    by_id = {e.occurrence_id: e.bounds for e in request.envelopes}
    return {u.unit_id: Bounds(minimum=tuple(min(by_id[o].minimum[i] for o in u.occurrence_ids) for i in range(3)),
        maximum=tuple(max(by_id[o].maximum[i] for o in u.occurrence_ids) for i in range(3))) for u in request.units}


def _overlaps_path(moving, obstacle, direction, travel):
    axis = "xyz".index(direction[1])
    if any(moving.maximum[i] < obstacle.minimum[i] or moving.minimum[i] > obstacle.maximum[i]
           for i in range(3) if i != axis):
        return False
    # Contact at t=0 while moving away is excluded; contact later is conservative blockage.
    if direction[0] == "+":
        return obstacle.maximum[axis] > moving.minimum[axis] and obstacle.minimum[axis] <= moving.maximum[axis] + travel
    return obstacle.minimum[axis] < moving.maximum[axis] and obstacle.maximum[axis] >= moving.minimum[axis] - travel


def _escaped(boxes, moving, obstacles, direction, travel):
    if travel <= 0:
        return False
    axis = "xyz".index(direction[1])
    if not obstacles:
        return True
    if direction[0] == "+":
        return boxes[moving].minimum[axis] + travel > max(boxes[o].maximum[axis] for o in obstacles)
    return boxes[moving].maximum[axis] - travel < min(boxes[o].minimum[axis] for o in obstacles)


def _motion_query(request, reference, state, unit, direction, allowance, identity):
    members = {u.unit_id: u.occurrence_ids for u in request.units}
    moving = members[unit]
    obstacles = tuple(o for u in state.remaining_units if u != unit for o in members[u])
    axis = "xyz".index(direction[1])
    travel = resolved_policy(request.settings).travel_mm
    vector = tuple((travel if direction[0] == "+" else -travel) if i == axis else 0.0 for i in range(3))
    geometry = {g.resource_id: g for g in request.geometry}
    mappings = {m.occurrence_id: m for m in request.occurrence_solids}
    selected = [mappings[o] for o in (*moving, *obstacles)]
    resources = tuple(dict.fromkeys(m.resource_id for m in selected))
    return SolidMotionQuery(record_id=identity, revision="1", proposal_request=reference, state=state.as_reference(), model=request.model,
        frame_id=request.frame_id, moving_occurrences=moving, obstacle_occurrences=obstacles, translation_mm=vector,
        geometry=[geometry[r] for r in resources], occurrence_solids=selected,
        implementation_revision=request.motion_implementation, max_evaluations=allowance)


class ProposalResult(ProposalRecord):
    request: ProposalRequest
    settings_binding: ResultSettingsBinding
    trials: tuple[RemovalTrial, ...]
    removal_order: tuple[Identifier, ...]
    proposed_order: tuple[Identifier, ...]
    unresolved_core: tuple[Identifier, ...]
    independent_build_hypotheses: tuple[UnitHypothesis, ...]
    termination: Literal["completed", "unresolved_core", "needs_information", "budget_limited", "cancelled", "failed"]
    termination_reason: Text
    usage: ProposalUsage
    coverage_summary: ProposalCoverage
    diagnostics: tuple[RunDiagnostic, ...] = ()
    interface_assessment: Literal["unassessed", "owner_records_retained"] = "unassessed"
    elapsed_seconds: Annotated[FiniteNumber, Field(ge=0)]
    limitations: tuple[Text, ...] = LIMITATIONS
    classification: Literal["diagnostic_proposal"] = "diagnostic_proposal"
    physical_validation: Literal["not_assessed"] = "not_assessed"
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def actual_scope(self) -> Self:
        request = self.request
        reference = request.as_reference()
        binding = bind_result(request.settings, "wi_auto", implementation_revision=IMPLEMENTATION, dependencies=(reference,))
        if self.settings_binding != binding or self.limitations != LIMITATIONS:
            raise ValueError("Proposal changed its settings binding or evidence limitations")
        policy = resolved_policy(request.settings)
        remaining = sorted(u.unit_id for u in request.units)
        removed, pairs, evaluations, calls = [], 0, 0, 0
        boxes = _unit_bounds(request) if all(e.bounds for e in request.envelopes) else {}
        unique((t.record_id for t in self.trials), "trial IDs")
        for trial in self.trials:
            if not boxes or trial.state.proposal_request != reference or trial.state.remaining_units != tuple(remaining):
                raise ValueError("Trial belongs to a different hypothetical state")
            if trial.unit_id not in remaining or trial.unit_id in request.fixed_base_units or trial.direction not in request.directions:
                raise ValueError("Trial moves an unknown/fixed unit or undeclared direction")
            obstacles = tuple(u for u in remaining if u != trial.unit_id)
            checked = trial.checked_obstacles
            if checked != obstacles[:len(checked)]:
                raise ValueError("Trial checked/unchecked scope is inconsistent")
            expected_blocked = tuple(o for o in checked if _overlaps_path(boxes[trial.unit_id], boxes[o], trial.direction, policy.travel_mm))
            expected_outcome = ("incomplete" if checked != obstacles else "travel_limited" if not _escaped(boxes, trial.unit_id, obstacles, trial.direction, policy.travel_mm)
                                else "blocked" if expected_blocked else "clear")
            if trial.blocked_envelopes != expected_blocked or trial.envelope_outcome != expected_outcome:
                raise ValueError("Trial envelope findings differ from the supplied bounds and checked scope")
            pairs += len(checked)
            if trial.motion_query:
                if request.motion_policy != "require_scoped_solids" or expected_outcome in {"incomplete", "travel_limited"}:
                    raise ValueError("Motion query exceeds the declared trial scope")
                expected = _motion_query(request, reference, trial.state, trial.unit_id, trial.direction,
                                         policy.max_solid_evaluations - evaluations, trial.motion_query.record_id)
                if trial.motion_query != expected:
                    raise ValueError("Motion query differs from the actual hypothetical state, solids or budget")
                calls += 1
            if trial.motion_receipt:
                receipt = trial.motion_receipt
                if not trial.motion_query or receipt.query != trial.motion_query.as_reference() or receipt.evaluations > trial.motion_query.max_evaluations:
                    raise ValueError("Motion receipt is stale, substituted or over budget")
                evaluations += receipt.evaluations
            if trial.permits_removal(request):
                remaining.remove(trial.unit_id)
                removed.append(trial.unit_id)
        expected_core = tuple(u for u in remaining if u not in request.fixed_base_units)
        if self.removal_order != tuple(removed) or self.proposed_order != tuple(reversed(removed)) or self.unresolved_core != expected_core:
            raise ValueError("Proposal order/core differs from the checked removal history")
        if self.independent_build_hypotheses != tuple(u for u in request.units if len(u.occurrence_ids) > 1):
            raise ValueError("Independent-build hypotheses were changed or promoted")
        if self.usage != ProposalUsage(trials=len(self.trials), envelope_pairs=pairs, motion_calls=calls, solid_evaluations_reported=evaluations):
            raise ValueError("Proposal usage differs from actual checked work")
        if self.coverage_summary != _coverage(request, self.trials, removed) or self.diagnostics != _discrepancies(request, self.trials):
            raise ValueError("Proposal coverage/discrepancies differ from the retained trials")
        if self.interface_assessment != ("owner_records_retained" if request.interface_records else "unassessed"):
            raise ValueError("Interface assessment must retain owner records or remain unassessed")
        if len(self.trials) > policy.max_trials or pairs > policy.max_envelope_pairs or evaluations > policy.max_solid_evaluations:
            raise ValueError("Proposal exceeded an explicit diagnostic budget")
        if self.termination == "completed" and expected_core:
            raise ValueError("Unresolved core cannot be reported as a complete diagnostic order")
        if self.termination == "unresolved_core" and not expected_core:
            raise ValueError("Unresolved-core termination requires remaining movable units")
        return self


def propose_sequence(request: ProposalRequest | dict, *, motion: MotionCapability | None = None,
                     control: RunControl | None = None, emit: Callable[[str, RecordReference, str], None] | None = None) -> ProposalResult:
    """Bounded greedy removal diagnostics; emit receives started/progress/finished records.

    Solid owners must cooperate with control and honor max_evaluations. Native
    calls are not forcibly interrupted. No source file, model API or kernel is selected implicitly.
    """
    request = ProposalRequest.model_validate(request)
    policy = resolved_policy(request.settings)
    control = control or RunControl()
    started = control.clock()
    reference = request.as_reference()
    remaining = sorted(u.unit_id for u in request.units)
    trials, removed = [], []
    pairs = evaluations = calls = 0
    termination, reason = "completed", "Every movable unit has a diagnostic removal hypothesis"
    def event(kind, record, message):
        if emit: emit(kind, record, message)
    def stop():
        external = control.stop_reason()
        if external: return external
        if policy.time_seconds is not None and control.clock() - started >= policy.time_seconds: return "budget_limited"
        return None
    event("started", reference, "Diagnostic CAD sequence proposals; no physical approval")
    missing = [e.occurrence_id for e in request.envelopes if e.bounds is None]
    requires_motion = request.motion_policy == "require_scoped_solids"
    if missing:
        termination, reason = "needs_information", f"Missing bounds remain possible obstacles: {', '.join(missing)}"
    elif requires_motion and (motion is None or motion.implementation_revision != request.motion_implementation
            or {m.occurrence_id for m in request.occurrence_solids} != request.model.occurrence_ids()
            or any(motion.geometry.get(g.resource_id) is None for g in request.geometry)):
        termination, reason = "needs_information", "Required current solid-motion capability or source-bound native handles are missing"
    else:
        boxes = _unit_bounds(request)
        while any(u not in request.fixed_base_units for u in remaining):
            stopped = stop()
            if stopped:
                termination, reason = stopped, "Run cancellation or elapsed-time budget stopped diagnostic work"
                break
            found = False
            for unit in tuple(remaining):
                if unit in request.fixed_base_units: continue
                for direction in request.directions:
                    stopped = stop()
                    if stopped or len(trials) >= policy.max_trials:
                        termination, reason = stopped or "budget_limited", "Run limit or diagnostic trial budget reached"
                        break
                    state = HypotheticalState(record_id=f"{request.record_id}:state:{len(removed)}", revision=request.revision,
                        proposal_request=reference, remaining_units=remaining)
                    obstacles = tuple(u for u in remaining if u != unit)
                    checked, blocked = [], []
                    for obstacle in obstacles:
                        stopped = stop()
                        if stopped or pairs >= policy.max_envelope_pairs:
                            termination, reason = stopped or "budget_limited", "Run limit or envelope-pair budget reached"
                            break
                        pairs += 1
                        checked.append(obstacle)
                        if _overlaps_path(boxes[unit], boxes[obstacle], direction, policy.travel_mm): blocked.append(obstacle)
                    outcome = ("incomplete" if tuple(checked) != obstacles else "travel_limited" if not _escaped(boxes, unit, obstacles, direction, policy.travel_mm)
                               else "blocked" if blocked else "clear")
                    query = receipt = None
                    identity = f"{request.record_id}:trial:{len(trials)}"
                    if requires_motion and outcome not in {"incomplete", "travel_limited"}:
                        stopped = stop()
                        if stopped or evaluations >= policy.max_solid_evaluations:
                            termination, reason = stopped or "budget_limited", "Run limit or solid-evaluation budget reached"
                        else:
                            query = _motion_query(request, reference, state, unit, direction, policy.max_solid_evaluations - evaluations, f"{identity}:motion")
                            calls += 1
                            try:
                                supplied = SolidMotionReceipt.model_validate(motion.check(query, MappingProxyType({g.resource_id: motion.geometry[g.resource_id] for g in query.geometry}), control))
                                if supplied.query != query.as_reference() or supplied.evaluations > query.max_evaluations:
                                    raise ValueError("Motion receipt changed the checked state/scope or exceeded its budget")
                                receipt = supplied
                                evaluations += receipt.evaluations
                                if receipt.outcome == "failed": termination, reason = "failed", receipt.explanation
                            except KeyboardInterrupt:
                                termination, reason = "cancelled", "Motion owner interrupted; unreported evaluations remain unknown"
                            except Exception as exc:
                                termination, reason = "failed", f"Motion owner failed; unreported evaluations remain unknown: {type(exc).__name__}: {exc}"
                    trial = RemovalTrial(record_id=identity, revision=request.revision, state=state, unit_id=unit, direction=direction,
                        checked_obstacles=checked, blocked_envelopes=blocked, envelope_outcome=outcome, motion_query=query, motion_receipt=receipt)
                    trials.append(trial)
                    if trial.permits_removal(request):
                        remaining.remove(unit)
                        removed.append(unit)
                        found = True
                    event("progress", trial.as_reference(), f"{unit} {direction}: envelope {outcome}; solid {receipt.outcome if receipt else 'no receipt' if query else 'not checked'}")
                    if termination != "completed" or found: break
                if termination != "completed" or found: break
            if termination != "completed": break
            if not found:
                termination, reason = "unresolved_core", "No further removal found within the declared directions, travel and evidence scope; not a proof of infeasibility"
                break
        stopped = stop()
        if stopped and termination in {"completed", "unresolved_core"}:
            termination, reason = stopped, "Run stopped after the retained diagnostic work"
    result = ProposalResult(record_id=f"proposal:{request.record_id}", revision=request.revision, request=request,
        settings_binding=bind_result(request.settings, "wi_auto", implementation_revision=IMPLEMENTATION, dependencies=(reference,)),
        trials=trials, removal_order=removed, proposed_order=list(reversed(removed)),
        unresolved_core=[u for u in remaining if u not in request.fixed_base_units],
        independent_build_hypotheses=[u for u in request.units if len(u.occurrence_ids) > 1],
        termination=termination, termination_reason=reason,
        usage=ProposalUsage(trials=len(trials), envelope_pairs=pairs, motion_calls=calls, solid_evaluations_reported=evaluations),
        coverage_summary=_coverage(request, trials, removed), diagnostics=_discrepancies(request, trials),
        interface_assessment="owner_records_retained" if request.interface_records else "unassessed",
        elapsed_seconds=max(0.0, control.clock() - started))
    event("finished", result.as_reference(), result.termination)
    return result


class UnitActionMapping(ContractModel):
    unit_id: Identifier
    occurrences: tuple[Identifier, ...]
    actions: Annotated[tuple[RecordReference, ...], Field(min_length=1)]


class CanonicalProposalMapping(ProposalRecord):
    proposal: RecordReference
    catalogue: RecordReference
    units: tuple[UnitActionMapping, ...]
    owner_id: Literal["wi_action_plan"] = "wi_action_plan"
    owner_validation: RecordReference


class PlanningProposalHandoff(ProposalRecord):
    proposal: RecordReference
    catalogue: RecordReference
    mapping: CanonicalProposalMapping
    unresolved_core: tuple[Identifier, ...]
    classification: Literal["unvalidated_action_candidates"] = "unvalidated_action_candidates"
    required_gates: tuple[Literal["wi_state", "wi_execution", "wi_sequence", "wi_review"], ...] = ("wi_state", "wi_execution", "wi_sequence", "wi_review")
    release_authorized: Literal[False] = False

    @model_validator(mode="after")
    def retains_gates(self) -> Self:
        if self.required_gates != ("wi_state", "wi_execution", "wi_sequence", "wi_review"):
            raise ValueError("Diagnostic handoff cannot remove or reorder the required planning gates")
        if self.proposal != self.mapping.proposal or self.catalogue != self.mapping.catalogue:
            raise ValueError("Handoff and canonical mapping references differ")
        return self


def map_to_catalogue(proposal: ProposalResult, current_request: ProposalRequest, catalogue: ActionCatalogue,
                     mapping: CanonicalProposalMapping) -> PlanningProposalHandoff:
    proposal = ProposalResult.model_validate(proposal)
    current_request = ProposalRequest.model_validate(current_request)
    catalogue = ActionCatalogue.model_validate(catalogue)
    mapping = CanonicalProposalMapping.model_validate(mapping)
    if proposal.request != current_request or catalogue.model != current_request.model:
        raise ValueError("Missing/stale proposal-to-model mapping; reprepare against current inputs")
    catalogue.context.assert_current(current_request.context)
    if mapping.proposal != proposal.as_reference() or mapping.catalogue != catalogue.as_reference():
        raise ValueError("Mapping must bind the exact current proposal and canonical catalogue")
    if proposal.termination in {"needs_information", "failed"} or not proposal.proposed_order:
        raise ValueError("Proposal has no usable occurrence order to map")
    if tuple(u.unit_id for u in mapping.units) != proposal.proposed_order:
        raise ValueError("Mapping must retain every proposed unit in order; no omission or substitution")
    units = {u.unit_id: u for u in current_request.units}
    actions = {a.record_id: a for a in catalogue.actions}
    unique((a.record_id for u in mapping.units for a in u.actions), "mapped action IDs")
    for unit in mapping.units:
        if unit.occurrences != units[unit.unit_id].occurrence_ids:
            raise ValueError("Mapping changed the exact occurrence membership")
        targeted = set()
        for reference in unit.actions:
            action = actions.get(reference.record_id)
            if action is None or action.as_reference() != reference or action.kind == "unsupported":
                raise ValueError("Mapping uses an unknown, stale or unsupported canonical action")
            targeted.update(o.occurrence_id for o in action.occurrences)
            targeted.update(o for g in catalogue.model.groups if g.group_id in action.group_ids for o in g.occurrence_ids)
            targeted.update(o for j in catalogue.model.joints if j.joint_id in action.joint_ids for o in j.occurrence_ids)
        if not set(unit.occurrences) <= targeted:
            raise ValueError("Canonical actions do not cover the mapped occurrences")
    return PlanningProposalHandoff(record_id=f"mapping:{proposal.record_id}", revision=proposal.revision,
        proposal=proposal.as_reference(), catalogue=catalogue.as_reference(), mapping=mapping, unresolved_core=proposal.unresolved_core)


def bind_cad_proposals(build_request, *, input_adapter_revision: str, motion: MotionCapability | None = None):
    """Explicit adapter for the existing diagnostic_proposal CAD stage.

    The source owner supplies common-frame bounds and optional unit/base hypotheses.
    This binding records its own events; it does not alter the parent workflow,
    publish instructions, or implement deferred diagnostic forwarding elsewhere.
    """
    from run_records import RunEvent, RunStore
    from .cad_entry import CadOwnerBinding, CadOwnerResponse, CadOwnerResult
    from .plan import OwnerPayload
    from .contract_core import canonical_json_bytes
    if not input_adapter_revision.strip() or not callable(build_request):
        raise ValueError("Declare the source adapter's implementation revision")
    def run(invocation):
        call = invocation.call
        if call.owner_id != "wi_auto" or call.stage_id != "diagnostic_proposal" or call.operation != "plan":
            raise ValueError("Diagnostic proposal binding accepts only its existing CAD stage")
        request = ProposalRequest.model_validate(build_request(invocation))
        request.context.assert_current(call.context)
        if request.settings != call.settings or request.model != call.planning_model:
            raise ValueError("Proposal adapter substituted the prepared model or effective settings")
        connections = next((d for d in call.dependencies if d.owner_id == "wi_interfaces"), None)
        references = {connections.as_reference(), *(p.as_reference() for p in connections.payloads)} if connections else set()
        if not set(request.interfaces) <= references:
            raise ValueError("Proposal interfaces must retain the actual connection-owner handoff")
        owner_records = connections.payloads if connections else ()
        if request.interface_records and request.interface_records != owner_records:
            raise ValueError("Proposal substituted or omitted original connection-owner uncertainty records")
        request = request.validated_replace(interface_records=owner_records)
        current_evidence = {request.model.as_reference(), *call.context.dependencies}
        for dependency in call.dependencies:
            current_evidence.add(dependency.as_reference())
            current_evidence.update(p.as_reference() for p in dependency.payloads)
        if any(not set(unit.evidence) <= current_evidence for unit in request.units) or not set(request.base_evidence) <= current_evidence:
            raise ValueError("Unit/base hypotheses refer to stale or missing owner evidence")
        scene = next((d for d in call.dependencies if d.owner_id == "wi_scene"), None)
        if scene is None or scene.scene is None:
            raise ValueError("Proposal bounds evidence requires the current scene-owner handoff")
        bounds_evidence = {request.model.as_reference(), scene.as_reference(), scene.scene.as_reference(),
                           *(p.as_reference() for p in scene.payloads)}
        if any(envelope.evidence not in bounds_evidence for envelope in request.envelopes):
            raise ValueError("Proposal bounds evidence must reference the current scene/model handoff")
        if request.geometry and (scene is None or not set(request.geometry) <= set(scene.geometry)):
            raise ValueError("Proposal solids differ from scene-owner bindings")
        for geometry in request.geometry:
            if motion and motion.geometry.get(geometry.resource_id) is not invocation.geometry.get(geometry.resource_id):
                raise ValueError("Motion capability substituted the source owner's native geometry")
        store = RunStore(call.instruction.output.destination)
        report = store.read_report(call.instruction.run_id)
        report.current_context.assert_current(call.context)
        session = uuid4().hex
        started = invocation.control.clock()
        sequence = 0
        def emit(kind, reference, message):
            nonlocal sequence
            sequence += 1
            values = dict(event_id=f"proposal:{session}:{sequence}", run_id=call.instruction.run_id, owner_id="wi_auto",
                stage_id="cad:diagnostic_proposal:engine", attempt_id=session, timestamp=datetime.now(timezone.utc),
                clock_session_id=session, elapsed_ns=max(0, int((invocation.control.clock() - started) * 1e9)),
                context=call.context, kind={"started":"stage_started", "progress":"progress", "finished":"stage_finished"}[kind],
                message=message, related_records=(call.as_reference(), reference))
            if kind == "finished": values["outcome"] = "succeeded" if message in {"completed", "unresolved_core"} else message
            store.append_event(RunEvent(**values), expected_manifest=report.manifest.as_reference())
        result = propose_sequence(request, motion=motion, control=invocation.control, emit=emit)
        payload = OwnerPayload(record_id=result.record_id, revision=result.revision, owner_schema=VERSION,
            data_json=canonical_json_bytes(result.model_dump(mode="json")).decode(),
            evidence=[request.as_reference()])
        return CadOwnerResponse(CadOwnerResult(record_id=result.record_id, revision=result.revision, stage_id=call.stage_id,
            owner_id="wi_auto", call=call.as_reference(), context=call.context,
            outcome="succeeded" if result.termination in {"completed", "unresolved_core"} else result.termination, payloads=[payload]))
    revision = f"{IMPLEMENTATION}:{input_adapter_revision}:{motion.implementation_revision if motion else 'envelopes-only'}"
    return CadOwnerBinding(revision, run)
