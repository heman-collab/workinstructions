"""Program 16: exact canonical search/validation handoff, without domain replay."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from . import assembly_state as state
from handling_fixture_context import Device
from .assembly_contracts import RecordReference, VersionedRecord
from .contract_core import ContractModel, FiniteNumber, Identifier, NonnegativeInteger, PositiveInteger, Sha256, Text, unique

OWNER_ID = 'wi_search_bridge'
Evidence = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
Nonnegative = Annotated[FiniteNumber, Field(ge=0)]


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class RankingPolicy(VersionedRecord):
    handling_weight: Nonnegative
    reorientation_weight: Nonnegative
    tool_change_weight: Nonnegative
    handling_unit: Text
    score_unit: Text
    initial_tools: tuple[RecordReference, ...]
    initial_tool_convention: Literal['charge_change_from_declared_initial_set']
    tool_change_convention: Literal['one_per_change_of_nonempty_physical_tool_set_keep_on_toolless_action']
    reorientation_semantics: Text
    tie_break: Literal['canonical_action_history_lexicographic']
    evidence: Evidence

    @model_validator(mode='after')
    def distinct(self):
        unique((r.record_id for r in self.initial_tools), 'initial physical tools')
        return self


class ActionCost(VersionedRecord):
    action: RecordReference
    handling: Nonnegative | None
    handling_unit: Text
    reorientations: NonnegativeInteger | None
    tools: tuple[RecordReference, ...] | None
    evidence: Evidence
    limitation: Text | None = None

    @model_validator(mode='after')
    def qualified(self):
        if self.tools is not None:
            unique((r.record_id for r in self.tools), 'physical scoring tools')
        if (self.handling is None or self.reorientations is None or self.tools is None) and not self.limitation:
            raise ValueError('Missing action costs/tool identities need an explicit limitation')
        return self


class ToolSelection(VersionedRecord):
    action: RecordReference
    source_packages: tuple[RecordReference, ...]
    devices: Annotated[tuple[RecordReference, ...],Field(min_length=1)]
    evidence: Evidence
    authority: Literal['supplied_physical_selection_not_eligibility_or_production_approval']='supplied_physical_selection_not_eligibility_or_production_approval'

    @model_validator(mode='after')
    def distinct(self):
        unique((r.record_id for r in self.devices),'selected physical devices')
        unique((r.record_id for r in self.source_packages),'selected tooling packages')
        return self


class SearchGoal(ContractModel):
    kind: Literal['action', 'unit_stage', 'joint_connection', 'joint_inspection']
    target_id: Identifier
    value: Text
    evidence: Evidence


class SearchLimits(ContractModel):
    max_attempts: PositiveInteger
    max_depth: PositiveInteger
    max_frontier: PositiveInteger
    max_solutions: PositiveInteger
    max_seconds: Annotated[FiniteNumber, Field(gt=0)]
    max_checkpoint_bytes: PositiveInteger
    max_alternative_requests: NonnegativeInteger = 0


class AlternativeRequest(VersionedRecord):
    owner_id: Identifier
    action: RecordReference
    before_state: RecordReference
    kind: Literal['tools', 'approach', 'orientation', 'group']
    reason: Text
    evidence: Evidence
    authority: Literal['scoped_review_suggestion_not_universal_ordering_rule'] = 'scoped_review_suggestion_not_universal_ordering_rule'


class AlternativeRoute(ContractModel):
    owner_id: Identifier
    kind: Literal['tools','approach','orientation','group']
    evidence: Evidence


class AlternativeResponse(VersionedRecord):
    request: RecordReference
    status: Literal['supplied','unavailable','unresolved']
    alternatives: tuple[RecordReference, ...]
    evidence: tuple[RecordReference, ...]
    explanation: Text

    @model_validator(mode='after')
    def qualified(self):
        if self.status=='supplied' and (not self.alternatives or not self.evidence):
            raise ValueError('Supplied alternatives require owner candidate and evidence references')
        return self


class SearchInput(VersionedRecord):
    journal: state.StateJournal
    goals: Annotated[tuple[SearchGoal, ...], Field(min_length=1)]
    ranking: RankingPolicy
    costs: tuple[ActionCost, ...]
    tool_inventory: tuple[Device, ...] = ()
    tool_selections: tuple[ToolSelection, ...] = ()
    alternative_routes: tuple[AlternativeRoute, ...] = ()
    limits: SearchLimits
    scene: RecordReference
    connections: RecordReference
    validation_policy: RecordReference
    validation_dependencies: tuple[RecordReference, ...]
    omitted_alternatives: tuple[Text, ...] = ()
    owner_sha256: Sha256

    @model_validator(mode='after')
    def bindings(self):
        if self.owner_sha256 != owner_stamp():
            raise ValueError('Stale search adapter implementation')
        plan = self.journal.plan
        # The current catalogue retains geometry/joining provenance. Supplied
        # scene/connection identities must occur in that original handoff.
        from . import assembly_action_plan as actions
        plan = actions.verified_plan(plan)
        if (self.scene, self.connections) != (plan.scene, plan.connections):
            raise ValueError('Conflicting scene/connection revision')
        unique((c.action.record_id for c in self.costs), 'canonical action costs')
        unique((r.record_id for r in self.validation_dependencies), 'validation dependencies')
        unique((r.kind+':'+r.owner_id for r in self.alternative_routes),'alternative owner routes')
        known = {a.record_id: a for a in plan.catalogue.actions}
        unique((d.record_id for d in self.tool_inventory),'physical scoring inventory')
        unique(((d.asset.kind,d.asset.owner.record_id,d.asset.target_id) for d in self.tool_inventory),'physical asset aliases')
        devices={d.as_reference():d for d in self.tool_inventory}
        if any(d.kind not in {'tool','adapter'} for d in self.tool_inventory): raise ValueError('Scoring inventory requires physical tools/adapters')
        if not set(self.ranking.initial_tools)<=set(devices): raise ValueError('Initial tools lack physical inventory identities')
        unique((s.action.record_id for s in self.tool_selections),'physical action selections')
        selections={s.action.record_id:s for s in self.tool_selections}
        for selection in self.tool_selections:
            action=known.get(selection.action.record_id)
            if action is None or selection.action!=action.as_reference() or selection.source_packages!=action.tools:
                raise ValueError('Physical selection does not bind the canonical tooling package')
            if not set(selection.devices)<=set(devices): raise ValueError('Selected device lacks physical inventory provenance')
        required_tool_refs={*(s.as_reference() for s in self.tool_selections),*(d.as_reference() for d in self.tool_inventory)}
        if not required_tool_refs<=set(self.validation_dependencies): raise ValueError('Physical tool selections/inventory must bind validation dependencies')
        for c in self.costs:
            action = known.get(c.action.record_id)
            if action is None or action.as_reference() != c.action:
                raise ValueError('Cost references an unknown or stale canonical action')
            if c.handling_unit != self.ranking.handling_unit:
                raise ValueError('Handling cost units differ from ranking policy')
            selected=selections.get(action.record_id)
            if c.tools is not None and c.tools!=(selected.devices if selected else ()):
                raise ValueError('Scoring tools differ from canonical action physical selection')
            if action.tools and selected is None and c.tools is not None:
                raise ValueError('Canonical tooling package needs a physical selection or explicit missing tool cost')
        unique((g.kind + ':' + g.target_id for g in self.goals), 'search goals')
        for g in self.goals:
            if g.kind == 'action' and (g.target_id not in known or g.value != 'completed'):
                raise ValueError('Unknown action goal or unsupported completion value')
            if g.kind == 'unit_stage' and (g.target_id not in {x.group_id for x in plan.catalogue.model.groups}
                    or g.value not in {'internally_assembled','ready_for_transfer','ready_to_mount','mounted_and_joined','released'}):
                raise ValueError('Unknown unit goal or stage')
            if g.kind.startswith('joint_') and g.target_id not in {j.joint_id for j in plan.catalogue.model.joints}:
                raise ValueError('Unknown joint goal')
            if g.kind == 'joint_connection' and g.value not in {'loose','joined','tightened'}:
                raise ValueError('Unsupported joint completion goal')
            if g.kind == 'joint_inspection' and g.value != 'passed':
                raise ValueError('Unsupported joint inspection goal')
        if self.journal.pending:
            raise ValueError('Resolve pending state intents before starting search')
        return self


class ValidationAudit(VersionedRecord):
    intent: RecordReference
    before_state: RecordReference
    proposed_state: RecordReference
    packet: state.TransitionPacket
    alternatives: tuple[AlternativeRequest, ...] = ()


class ValidationAdapter:
    """Call the single coordinator; the state owner alone commits transitions.

    prepare returns the coordinator's exact CheckExecutionRequest. It must bind
    policy/dependencies as well as states. No receipt cache crosses proposals.
    Missing capabilities stay in the returned bundle, including absent engines.
    """
    def __init__(self, request, prepare, specialists=None, execution_observer=None):
        self.request = SearchInput.model_validate(request)
        self.prepare = prepare
        self.specialists = specialists or {}
        self.audit = []
        self.execution_observer = execution_observer

    def __call__(self, journal, intent, proposed):
        from .state_execution_checks import CheckExecutionRequest, check_state_execution
        if journal.plan != self.request.journal.plan or journal.constraints != self.request.journal.constraints:
            raise ValueError('Validation adapter received a different canonical planning model')
        if self.prepare is None:
            packet = state.TransitionPacket(record_id=intent.record_id+':packet', revision='1', intent=intent)
        else:
            req = CheckExecutionRequest.model_validate(self.prepare(journal, intent, proposed))
            if req.journal != journal or req.intent != intent or req.proposed != proposed:
                raise ValueError('Prepared validation changed exact proposal identity')
            if req.policy != self.request.validation_policy or req.dependencies != self.request.validation_dependencies:
                raise ValueError('Prepared validation changed policy/evidence dependencies')
            selected=next((s for s in self.request.tool_selections if s.action.record_id==intent.request.action_id),None)
            if req.tool_selection!=selected:
                raise ValueError('Prepared validation changed selected physical tools')
            result = check_state_execution(req, self.specialists)
            if self.execution_observer is not None:self.execution_observer(req,result)
            packet = state.TransitionPacket(record_id=intent.record_id+':packet', revision=result.revision,
                intent=intent, validation=result.bundle, conditions=result.conditions)
        self.audit.append(ValidationAudit(record_id=intent.record_id+':audit', revision='1', intent=intent.as_reference(),
            before_state=journal.accepted.as_reference(), proposed_state=proposed.as_reference(), packet=packet))
        return packet


def run_search(request, prepare=None, specialists=None, *, checkpoint=None, cancelled=None, alternative_handler=None, execution_observer=None):
    from .assembly_sequence_planner import search
    request = SearchInput.model_validate(request)
    adapter = ValidationAdapter(request, prepare, specialists, execution_observer)
    result = search(request, adapter, checkpoint=checkpoint, cancelled=cancelled,alternative_handler=alternative_handler)
    # Return the exact engine result. Ranking, limits and quality are not rewritten.
    return result, tuple(adapter.audit)
