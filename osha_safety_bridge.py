"""Safety applicability and controls: scoped rule evaluation, never execution approval.

Source owners supply typed facts and original evidence. This owner evaluates
reviewed predicates and records control obligations; it does not invent laws,
hazard models, engineering limits, physical checks or risk scores.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from math import ulp
from typing import Annotated, Callable, Literal, Self

from pydantic import Field, StrictBool, SerializeAsAny, field_validator, model_validator

import handling_fixture_context as hc
import operation_context as ops
import safety_rule_registry as sr
import workplace_context as wp
from work_instruction.assembly_contracts import (
    ActionCatalogue, AssemblyState, ContractContext, OutputProfile, Quantity, RecordReference,
    RequirementRecord, SourceBinding, VersionedRecord, normalize_quantity,
)
from work_instruction.contract_core import ContractModel, FiniteNumber, Identifier, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Safety applicability and controls"
OWNER_ID = "cad_osha"
SCHEMA = "safety-applicability/1"
IMPLEMENTATION_REVISION = "wi-safety-applicability-2"
Refs = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
Applicability = Literal["applicable", "not_applicable", "insufficient_information"]
ControlState = Literal["required", "proposed", "supplied", "verified", "failed", "unresolved"]
EvidencePhase = Literal["planning", "execution"]
_PHASES = {"planning": frozenset({"planning"}), "execution": frozenset({"execution"}),
           "both": frozenset({"planning", "execution"}), "unresolved": frozenset()}


class SafetyRecord(VersionedRecord):
    schema_version: Literal["safety-applicability/1"] = SCHEMA


class EntityKey(ContractModel):
    kind: Literal["site", "task", "occurrence", "state", "device", "person", "material"]
    target_id: Identifier


class Subject(EntityKey):
    owner: RecordReference


class SafetyInput(ContractModel):
    record: RecordReference
    sources: Annotated[tuple[SourceBinding, ...], Field(min_length=1)]
    entities: tuple[EntityKey, ...] = ()

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique((s.source_id for s in self.sources), "safety input sources")
        unique(self.entities, "safety input identities")
        return self


class SafetyScope(ContractModel):
    operations: RecordReference
    operation: RecordReference | None
    workplace: RecordReference
    handling: RecordReference | None
    registry: RecordReference
    state: RecordReference | None


class Provider(ContractModel):
    record: RecordReference
    role: Text
    authentication: Literal["not_performed"] = "not_performed"


class SafetyFact(SafetyRecord):
    rule: RecordReference
    fact_id: Identifier
    subject: Subject
    value: StrictBool | Text | FiniteNumber | Quantity | None
    status: Literal["known", "unknown", "unsupported", "conflicted"]
    condition_basis: Literal["planned", "declared", "observed"]
    scope: SafetyScope
    provider: Provider
    evidence: Refs
    validity: wp.ValidityWindow
    explanation: Text


class AssessedControl(SafetyRecord):
    """A supplied reviewed assessment's control; no automatic assessment extraction."""
    assessment: RecordReference
    topic: Identifier
    review: RecordReference
    control_id: Identifier
    description: Text
    phase: Text
    evidence_definitions: tuple[sr.EvidenceDefinition, ...]
    citations: Refs

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique((e.evidence_id for e in self.evidence_definitions), "assessment evidence IDs")
        return self


class ControlKey(ContractModel):
    source: RecordReference  # Exact rule or AssessedControl record.
    control_id: Identifier


class ControlTiming(SafetyRecord):
    control: ControlKey
    scope: SafetyScope
    responsible_owner: Identifier
    required_for: Literal["planning", "execution", "both", "unresolved"]
    due_stage: Identifier
    due_action_id: Identifier | None
    acceptance_basis: Text
    classification_evidence: tuple[RecordReference, ...]
    review: RecordReference | None
    validity: wp.ValidityWindow
    state_required: StrictBool = True


class ControlEvidence(SafetyRecord):
    control: ControlKey
    evidence_id: Identifier
    scope: SafetyScope
    provider: Provider
    acceptance_basis: Text
    outcome: Literal["verified", "failed", "unresolved"]
    evidence: Refs
    validity: wp.ValidityWindow
    # Original evidence-owner declaration; never inferred from current timing.
    assessed_phases: tuple[EvidencePhase, ...] = ()
    limitations: tuple[Text, ...] = ()
    verification: Literal["recorded_owner_evidence_only"] = "recorded_owner_evidence_only"

    @model_validator(mode="after")
    def distinct_phases(self) -> Self:
        unique(self.assessed_phases, "assessed evidence phases")
        return self


class ControlSubmission(SafetyRecord):
    control: ControlKey
    declared_state: ControlState
    solution: Text | None = None
    evidence: tuple[RecordReference, ...] = ()
    receipts: tuple[ControlEvidence, ...] = ()


class SafetyRequest(SafetyRecord):
    context: ContractContext
    as_of: wp.UtcTime
    operations: ops.OperationContextResult
    operation: RecordReference | None
    workplace: wp.WorkplaceContextResult
    registry: sr.RegistrySnapshot
    catalogue: ActionCatalogue | None = None
    state: SerializeAsAny[AssemblyState] | None = None
    handling: hc.HandlingContextResult | None = None
    handling_applicability: Literal["applicable", "not_applicable", "unresolved"] = "unresolved"
    handling_basis: tuple[RecordReference, ...] = ()
    inputs: tuple[SafetyInput, ...] = ()
    facts: tuple[SafetyFact, ...] = ()
    required_hazard_topics: tuple[Identifier, ...] = ()
    assessment_controls: tuple[AssessedControl, ...] = ()
    timings: tuple[ControlTiming, ...] = ()
    submissions: tuple[ControlSubmission, ...] = ()
    prior_requirements: tuple[RequirementRecord, ...] = ()
    output_profile: OutputProfile
    invocation: RecordReference | None = None

    @field_validator('state', mode='wrap')
    @classmethod
    def preserve_native_state(cls,value,handler):
        from work_instruction.state_context_bridge import validate_state
        return validate_state(value,handler)

    def evidence_scope(self) -> SafetyScope:
        return SafetyScope(operations=self.operations.as_reference(), operation=self.operation,
            workplace=self.workplace.as_reference(), handling=self.handling.as_reference() if self.handling else None,
            registry=self.registry.as_reference(), state=self.state.as_reference() if self.state else None)

    def selected_operation(self):
        return next((d for d in self.operations.request.declarations if d.as_reference() == self.operation), None)

    @model_validator(mode="after")
    def bindings(self) -> Self:
        for result in (self.operations, self.workplace, self.registry, self.handling):
            if result is not None:
                result.request.context.assert_current(self.context)
        for result in (self.workplace, self.registry):
            if result.request.as_of != self.as_of:
                raise ValueError("Safety evidence must use the current as-of time")
        if self.workplace.request.operation_context != self.operations.as_reference():
            raise ValueError("Workplace must bind the current operation context")
        op = self.selected_operation()
        if self.operation is not None and op is None:
            raise ValueError("Selected operation is missing or stale")
        site = self.workplace.request.scope
        if op:
            for a, b in ((op.action, site.task), (op.station, site.station)):
                if a and b and a.model_dump() != b.model_dump():
                    raise ValueError("Operation differs from workplace task/station")
            if site.task_phase and op.task_phase != site.task_phase:
                raise ValueError("Operation differs from workplace phase")
        if self.catalogue:
            self.catalogue.context.assert_current(self.context)
            if op and op.action:
                if op.action.owner != self.catalogue.as_reference() or op.action.target_id not in {a.record_id for a in self.catalogue.actions}:
                    raise ValueError("Operation must bind the current canonical action")
        if self.state:
            self.state.context.assert_current(self.context)
            if not self.catalogue or self.state.catalogue != self.catalogue.as_reference():
                raise ValueError("Safety state must bind the current catalogue")
            self.state.assert_catalogue(self.catalogue)
        if self.handling:
            h = self.handling.request
            if (h.task.operations != self.operations.as_reference() or h.task.operation != self.operation
                    or h.task.workplace != self.workplace.as_reference() or h.evidence.request.as_of != self.as_of
                    or (h.task.before_state.as_reference() if h.task.before_state else None) != (self.state.as_reference() if self.state else None)
                    or (h.catalogue.as_reference() if h.catalogue else None) != (self.catalogue.as_reference() if self.catalogue else None)):
                raise ValueError("Handling task/state/catalogue/context is stale")
            if self.handling_applicability != "applicable":
                raise ValueError("Supplied handling facts cannot be labelled not applicable")
        declared = self.registry.request.declared_scope
        if site.site and declared.site_ids and site.site.target_id not in declared.site_ids:
            raise ValueError("Registry declared site differs from the requested workplace")
        unique((i.record.record_id for i in self.inputs), "safety input IDs")
        unique(self.required_hazard_topics, "required hazard topics")
        unique((r.requirement_id for r in self.prior_requirements), "prior safety requirement IDs")
        if any(r.owner_id != OWNER_ID for r in self.prior_requirements):
            raise ValueError("Prior safety requirements must retain their owner")
        records = (*self.facts, *self.assessment_controls, *self.timings, *self.submissions,
                   *(e for s in self.submissions for e in s.receipts))
        unique((r.record_id for r in records), "safety record IDs")
        unique((t.control for t in self.timings), "control timing")
        unique((s.control for s in self.submissions), "control submission")
        sources = {s.source_id: s for s in self.context.sources}
        artifacts, identities = {}, set()
        collections = [self.inputs, self.operations.request.inputs, self.workplace.request.inputs, self.registry.request.inputs]
        if self.handling:
            collections.append(self.handling.request.evidence.request.inputs)
        aliases = {"action": "task", "equipment": "device", "product": "material", "chemical": "material"}
        for collection in collections:
            for item in collection:
                if any(sources.get(s.source_id) != s for s in item.sources):
                    raise ValueError("Safety input source revision/hash is stale")
                old = artifacts.setdefault(item.record.record_id, item.record)
                if old != item.record:
                    raise ValueError("Conflicting current artifact revisions")
                for entity in getattr(item, "entities", ()):
                    identities.add((aliases.get(entity.kind, entity.kind), entity.target_id, item.record))
        available = set(artifacts.values())
        available.update(d.as_reference() for d in self.operations.request.declarations)
        identities.update(("task", d.record_id, d.as_reference()) for d in self.operations.request.declarations if d.action is None)
        available.update(r.as_reference() for r in self.workplace.request.records)
        available.update(r.as_reference() for r in self.registry.request.rules)
        available.update(r.as_reference() for r in self.registry.request.sources)
        available.update(r.as_reference() for r in (self.operations, self.workplace, self.registry))
        if self.state:
            available.add(self.state.as_reference())
            identities.add(("state", self.state.record_id, self.state.as_reference()))
        if self.handling:
            available.update(r.as_reference() for r in (self.handling, self.handling.request.task,
                self.handling.request.task.load, *self.handling.request.devices, *self.handling.request.uses))
        def external(value):
            if isinstance(value, RecordReference):
                if value not in available:
                    raise ValueError("Evidence must bind an exact captured current artifact")
            elif isinstance(value, ContractModel):
                for name in type(value).model_fields:
                    external(getattr(value, name))
            elif isinstance(value, tuple):
                for item in value:
                    external(item)
        external(self.handling_basis)
        rules = {r.as_reference(): r for r in self.registry.request.rules}
        for fact in self.facts:
            if fact.rule not in rules or fact.fact_id not in {f.fact_id for f in rules[fact.rule].required_facts}:
                raise ValueError("Fact must name an exact rule and its declared fact ID")
            if (fact.subject.kind, fact.subject.target_id, fact.subject.owner) not in identities:
                raise ValueError("Unknown or stale fact subject")
            external((fact.provider, fact.evidence, fact.validity))
        assessment_index = {r.as_reference(): r for r in self.workplace.request.records if isinstance(r.details, wp.AssessmentDetails)}
        for control in self.assessment_controls:
            if control.assessment not in assessment_index:
                raise ValueError("Assessment control needs its original supplied assessment")
            external((control.review, control.citations))
        specs = _specifications(self)
        for timing in self.timings:
            if timing.control not in specs:
                raise ValueError("Timing must name an existing rule/assessment control")
            external((timing.classification_evidence, timing.review, timing.validity))
        for submission in self.submissions:
            if submission.control not in specs:
                raise ValueError("Submission must name an existing control")
            external(submission.evidence)
            ids = {e.evidence_id for e in specs[submission.control][3]}
            for receipt in submission.receipts:
                if receipt.control != submission.control or receipt.evidence_id not in ids:
                    raise ValueError("Control evidence must bind the exact control and evidence definition")
                external((receipt.provider, receipt.evidence, receipt.validity))
        return self


def _specifications(request):
    specs = {}
    for rule in request.registry.request.rules:
        evidence = {e.evidence_id: e for e in rule.evidence_definitions}
        for c in rule.controls:
            specs[ControlKey(source=rule.as_reference(), control_id=c.control_id)] = (
                c.description, c.phase, tuple(x for x in rule.citations if x.citation_id in c.citation_ids),
                tuple(evidence[i] for i in c.required_evidence_ids))
    for c in request.assessment_controls:
        specs[ControlKey(source=c.as_reference(), control_id=c.control_id)] = (
            c.description, c.phase, c.citations, c.evidence_definitions)
    return specs


def _validity(window: wp.ValidityWindow, as_of):
    reasons = []
    if window.assessed_at is None or window.assessed_at > as_of or not window.basis:
        reasons.append("Missing or future assessment/basis")
    if window.valid_from and (window.valid_from > as_of or window.expires_at and window.valid_from >= window.expires_at):
        reasons.append("Invalid or future validity start")
    if window.expires_at:
        if as_of >= window.expires_at or window.assessed_at and window.expires_at <= window.assessed_at:
            reasons.append("Expired or contradictory validity")
    elif not window.review_triggers:
        reasons.append("No expiry or review-trigger evidence")
    for c in window.conditions:
        if c.status != "satisfied" or not c.evidence:
            reasons.append("Unresolved/violated validity condition: " + c.name)
    for t in window.review_triggers:
        if t.status != "clear" or not t.evidence or t.checked_at is None or t.checked_at > as_of or not window.expires_at and t.checked_at != as_of:
            reasons.append("Unresolved or stale review trigger: " + t.trigger_id)
    return tuple(reasons)


def _scope_match(rule: sr.DeclaredScope, actual: sr.DeclaredScope, *, site_id: str | None):
    # Compare explicit declarations only. Broader/nested legal scopes require
    # source-owner interpretation; country names do not imply authority coverage.
    if not rule.jurisdictions or not actual.jurisdictions or rule.industry_coverage == "unresolved" or actual.industry_coverage == "unresolved":
        return None
    if rule.site_ids:
        if site_id is None:
            return None
        if site_id not in rule.site_ids:
            return False
    if rule.industry_coverage == "listed":
        if actual.industry_coverage != "listed":
            return None
        if not set(rule.industries) & set(actual.industries):
            return False
    exact = lambda j: (j.country, j.subdivision, j.coverage, j.authority)
    if any(j.coverage == "unresolved" or not j.authority or not j.basis for j in (*rule.jurisdictions, *actual.jurisdictions)):
        return None
    if any(exact(a) == exact(b) for a in rule.jurisdictions for b in actual.jurisdictions):
        return True
    countries = {j.country for j in rule.jurisdictions}
    actual_countries = {j.country for j in actual.jurisdictions}
    if None not in countries | actual_countries and not countries & actual_countries:
        return False
    return None


def _compare(left, right, operator):
    if isinstance(left, Quantity) and isinstance(right, Quantity):
        if left.quantity_kind != right.quantity_kind:
            return None
        if left.unit == right.unit:
            a, b, epsilon = left.value, right.value, 0.
        else:
            a = normalize_quantity(left).normalized.value
            b = normalize_quantity(right).normalized.value
            epsilon = 8 * max(ulp(a), ulp(b))
        equal = abs(a - b) <= epsilon
    elif type(left) is type(right) and isinstance(left, (str, bool, float)):
        a, b, equal = left, right, left == right
    else:
        return None
    if operator == "equals": return equal
    if operator == "not_equals": return not equal
    if isinstance(a, (str, bool)): return None
    return {"greater_than": a > b and not equal, "at_least": a > b or equal,
            "less_than": a < b and not equal, "at_most": a < b or equal}.get(operator)


def _predicate(node, values):
    if isinstance(node, sr.Predicate):
        value = values.get(node.fact_id)
        if value is None: return None
        return True if node.operator == "exists" else _compare(value, node.expected, node.operator)
    if node is None: return None
    children = [_predicate(c, values) for c in node.children]
    if node.operator == "not": return None if children[0] is None else not children[0]
    if node.operator == "all": return False if False in children else None if None in children else True
    return True if True in children else None if None in children else False


class SafetyIssue(ContractModel):
    code: Identifier
    message: Text
    subjects: tuple[RecordReference, ...] = ()
    planning_blocker: StrictBool = True
    review_owner: Identifier = OWNER_ID


class ApplicabilityFinding(ContractModel):
    rule: RecordReference
    availability: Text
    applicability: Applicability
    reason: Text
    trigger_facts: tuple[RecordReference, ...]
    missing_facts: tuple[Identifier, ...]
    citations: tuple[sr.Citation, ...]


class HazardCoverage(ContractModel):
    requested: tuple[Identifier, ...]
    assessed: tuple[Identifier, ...]
    unassessed: tuple[Identifier, ...]
    unsupported: tuple[Identifier, ...]
    assessments: tuple[RecordReference, ...]
    exhaustive: Literal["not_established"] = "not_established"


class EvidenceOutcome(ContractModel):
    receipt: RecordReference
    state: Literal["verified", "failed", "unresolved"]
    assessed_phases: tuple[EvidencePhase, ...]
    reasons: tuple[Text, ...]


class ControlOutcome(ContractModel):
    control: ControlKey
    description: Text
    applicability: Applicability
    declared_state: ControlState
    evidence_state: ControlState
    evidence: tuple[EvidenceOutcome, ...]
    missing_evidence: tuple[Identifier, ...]
    requirement: RequirementRecord
    responsible_owner: Identifier
    classification_evidence: tuple[RecordReference, ...]
    citations: tuple[sr.Citation | RecordReference, ...]
    verification_scope: Literal["recorded_owner_evidence_only"] = "recorded_owner_evidence_only"


class CheckRequest(ContractModel):
    control: ControlKey
    owner_id: Identifier
    via_owner: Literal["wi_execution"] = "wi_execution"
    scope: SafetyScope
    required_for: Text
    due_stage: Text
    due_action_id: Identifier | None
    acceptance_basis: Text
    evidence_definitions: tuple[sr.EvidenceDefinition, ...]
    status: Literal["required_not_performed"] = "required_not_performed"


class ReviewTask(ContractModel):
    responsible_owner: Identifier
    via_owner: Literal["wi_decisions"] = "wi_decisions"
    scope: SafetyScope
    code: Identifier
    reason: Text
    subjects: tuple[RecordReference, ...]
    status: Literal["required"] = "required"


def _derive(request: SafetyRequest):
    issues, findings, controls, checks = [], [], [], []
    scope = request.evidence_scope()
    op = request.selected_operation()
    def issue(code, message, subjects=(), blocking=True, owner=OWNER_ID):
        issues.append(SafetyIssue(code=code, message=message, subjects=subjects, planning_blocker=blocking, review_owner=owner))
    for label, result, success, responsible in (("operation", request.operations, "normalized", "ops_context"),
            ("workplace", request.workplace, "normalized", "workplace_context"),
            ("registry", request.registry, "reviewed_snapshot", "safety_sources")):
        if result.status != success:
            issue("unresolved_" + label, "Resolve the supplied " + label + " findings", (result.as_reference(),), owner=responsible)
    if op is None or op.task_phase is None or op.station is None or not (op.action or op.presentation_steps):
        issue("missing_task_scope", "Supply the exact operation, action/authored step, station and phase")
    if op and op.action and request.catalogue is None:
        issue("missing_catalogue", "Canonical action applicability requires the current action catalogue")
    if request.handling_applicability == "unresolved" or request.handling_applicability == "applicable" and request.handling is None:
        issue("missing_handling_context", "Supply handling context or a sourced not-applicable declaration")
    if request.handling_applicability == "not_applicable" and not request.handling_basis:
        issue("missing_handling_basis", "Not-applicable handling needs current source evidence")
    if request.handling and request.handling.status != "normalized":
        issue("unresolved_handling", "Resolve current task/device/load context", (request.handling.as_reference(),), owner="handling_context")

    # Preserve supplied assessment coverage, including gaps outside the requested
    # topic list. Neither a rule match nor a control receipt establishes coverage.
    assessed, unassessed, unsupported, assessment_refs = set(), set(), set(), []
    usable_assessments = {}
    outcomes = {r.record: r for r in request.workplace.records}
    for record in request.workplace.request.records:
        d = record.details
        if not isinstance(d, wp.AssessmentDetails) or d.assessment_type != "hazard":
            continue
        out = outcomes[record.as_reference()]
        if out.scope_status == "outside_scope": continue
        assessment_refs.append(record.as_reference())
        unassessed.update(d.unassessed_scope)
        unsupported.update(d.unsupported_scope)
        usable = (out.scope_status == "applicable" and out.validity_status == "current_by_supplied_record"
            and out.assessment_scope in {"assessed_as_supplied", "partially_assessed"}
            and not record.missing_facts and not record.conflicting_facts)
        if usable:
            assessed.update(d.covered_scope)
            usable_assessments[record.as_reference()] = record
        elif d.declared_status == "unsupported":
            unsupported.update(d.covered_scope)
        else:
            unassessed.update(d.covered_scope)
    unassessed.update(set(request.required_hazard_topics) - assessed - unsupported)
    assessed.difference_update(unassessed | unsupported)
    if not request.required_hazard_topics:
        issue("missing_assessment_scope", "Responsible owners must declare the required hazard-assessment scope")
    if unassessed or unsupported or not assessment_refs:
        issue("incomplete_hazard_assessment", "Retain unassessed/unsupported hazards; no-match is not evidence of safety", tuple(assessment_refs))
    coverage = HazardCoverage(requested=request.required_hazard_topics, assessed=sorted(assessed),
        unassessed=sorted(unassessed), unsupported=sorted(unsupported), assessments=assessment_refs)
    rule_applicability = {}
    states = {r.record: r.status for r in request.registry.rules}
    retired = {"superseded", "archived", "withdrawn", "expired", "not_yet_effective"}
    documents = {s.as_reference(): s for s in request.registry.request.sources}
    for rule in request.registry.request.rules:
        rows = [f for f in request.facts if f.rule == rule.as_reference()]
        values, missing = {}, []
        for definition in rule.required_facts:
            facts = [f for f in rows if f.fact_id == definition.fact_id]
            valid = []
            for fact in facts:
                typed = ((definition.value_kind == "boolean" and type(fact.value) is bool)
                    or (definition.value_kind == "text" and type(fact.value) is str)
                    or (definition.value_kind == "number" and type(fact.value) is float)
                    or (definition.value_kind == "quantity" and isinstance(fact.value, Quantity)
                        and fact.value.quantity_kind == definition.quantity_kind))
                relevant = fact.subject.kind == definition.subject_kind
                if fact.subject.kind == "task":
                    expected_task = ((op.action.target_id, op.action.owner) if op and op.action else
                                     (op.record_id, op.as_reference()) if op else None)
                    relevant = relevant and (fact.subject.target_id, fact.subject.owner) == expected_task
                elif fact.subject.kind == "site":
                    site = request.workplace.request.scope.site
                    relevant = relevant and site is not None and (fact.subject.target_id, fact.subject.owner) == (site.target_id, site.owner)
                elif fact.subject.kind == "state":
                    relevant = relevant and request.state is not None and fact.subject.owner == request.state.as_reference()
                elif fact.subject.kind == "occurrence":
                    relevant = relevant and op is not None and any(
                        t.kind == "occurrence" and (t.target_id, t.owner) == (fact.subject.target_id, fact.subject.owner) for t in op.targets)
                elif fact.subject.kind == "device":
                    devices = request.handling.request.devices if request.handling else ()
                    used = {u.device for u in request.handling.request.uses} if request.handling else set()
                    relevant = relevant and any(d.as_reference() in used and
                        (d.asset.target_id, d.asset.owner) == (fact.subject.target_id, fact.subject.owner) for d in devices)
                if typed and relevant and fact.status == "known" and fact.scope == scope and fact.provider.role == definition.provider_role and not _validity(fact.validity, request.as_of):
                    try:
                        if isinstance(fact.value, Quantity): normalize_quantity(fact.value)
                        valid.append(fact.value)
                    except ValueError:
                        pass
            if facts and len(valid) == len(facts) and all(_compare(valid[0], v, "equals") is True for v in valid):
                values[definition.fact_id] = valid[0]
            else:
                missing.append(definition.fact_id)
        availability = states[rule.as_reference()]
        site = request.workplace.request.scope.site
        matches = [_scope_match(s, request.registry.request.declared_scope, site_id=site.target_id if site else None)
                   for s in (rule.scope, documents[rule.source].scope)]
        answer = _predicate(rule.applicability, values)
        if availability != "reviewed_candidate":
            app, reason = "insufficient_information", "Rule is unavailable: " + availability
        elif False in matches:
            app, reason = "not_applicable", "Explicit source/rule scope excludes the actual task site or declared workplace scope"
        elif None in matches:
            app, reason = "insufficient_information", "Actual task site or source/rule jurisdiction/industry coverage is unresolved"
        elif answer is None:
            app, reason = "insufficient_information", "Required trigger facts are missing, conflicting, unsupported or stale"
        else:
            app = "applicable" if answer else "not_applicable"
            reason = "Reviewed predicate evaluated " + str(answer).lower() + " against the recorded trigger facts"
        findings.append(ApplicabilityFinding(rule=rule.as_reference(), availability=availability, applicability=app,
            reason=reason, trigger_facts=[r.as_reference() for r in rows], missing_facts=missing, citations=rule.citations))
        if availability not in retired:
            rule_applicability[rule.as_reference()] = app
            if app == "insufficient_information":
                issue("unresolved_applicability", reason, (rule.as_reference(),))
    for control in request.assessment_controls:
        record = usable_assessments.get(control.assessment)
        valid = (record is not None and control.review == record.details.review
                 and control.topic in record.details.covered_scope and control.topic in assessed)
        rule_applicability[control.as_reference()] = "applicable" if valid else "insufficient_information"
        if not valid:
            issue("unreviewed_assessment_control", "Control requires its exact current reviewed hazard assessment and covered topic", (control.as_reference(),))

    affected = []
    if op:
        for target in (*op.targets, *((op.action,) if op.action else ()), *op.presentation_steps):
            if target.kind in {"part", "occurrence", "joint", "action", "step"}:
                item = dict(kind=target.kind, object_id=target.target_id)
                if item not in affected: affected.append(item)
    if not affected:
        affected = [dict(kind="input_field", object_id="operation")]
    timings = {t.control: t for t in request.timings}
    submissions = {s.control: s for s in request.submissions}
    prior = {r.requirement_id: r for r in request.prior_requirements}
    for key, (description, source_phase, citations, definitions) in _specifications(request).items():
        app = rule_applicability.get(key.source)
        if app is None or app == "not_applicable": continue
        timing, submission = timings.get(key), submissions.get(key)
        # Stable IDs survive source revisions so phase downgrades remain visible.
        identity = sha256(canonical_json_bytes([request.operation.record_id if request.operation else "missing",
                                               key.source.record_id, key.control_id])).hexdigest()
        requirement_id = "safety:" + identity
        phase, owner, due, action, acceptance = "unresolved", OWNER_ID, "safety_review", None, "Unresolved acceptance basis"
        classification = ()
        timing_valid = (timing is not None and timing.scope == scope and timing.review is not None
            and bool(timing.classification_evidence) and not _validity(timing.validity, request.as_of)
            and op is not None and (timing.due_action_id == op.action.target_id if op.action else timing.due_action_id is None))
        if timing_valid:
            phase, owner, due, action, acceptance = timing.required_for, timing.responsible_owner, timing.due_stage, timing.due_action_id, timing.acceptance_basis
            classification = (*timing.classification_evidence, timing.review)
            # Explicit phases on reviewed source controls cannot be weakened by a projection.
            if source_phase in _PHASES and not _PHASES[source_phase] <= _PHASES[phase]:
                phase = "unresolved"
        old = prior.get(requirement_id)
        if old and (old.required_for == "both" and phase != "both"
                    or old.required_for == "planning" and phase not in {"planning", "both"}
                    or old.required_for == "execution" and phase not in {"execution", "both"}):
            phase = "unresolved"
        if phase == "unresolved":
            issue("unresolved_control_phase", "Bind control owner, due action/stage, acceptance basis and reviewed phase; planning requirements cannot be deferred", (key.source,))
        evidence_outcomes, accepted, failed = [], {}, False
        expected = {d.evidence_id: d for d in definitions}
        for receipt in submission.receipts if submission else ():
            definition = expected[receipt.evidence_id]
            reasons = list(_validity(receipt.validity, request.as_of))
            if receipt.scope != scope: reasons.append("Evidence context/state/station/rule revisions differ")
            if receipt.provider.role != definition.provider_role: reasons.append("Evidence provider role differs")
            if not timing_valid or receipt.acceptance_basis != acceptance: reasons.append("Acceptance basis differs or is unresolved")
            if timing and timing.state_required and request.state is None: reasons.append("Required state is missing")
            if not receipt.assessed_phases: reasons.append("Evidence owner has not declared the assessed phase")
            if receipt.limitations: reasons.extend(receipt.limitations)
            state = receipt.outcome if not reasons else "unresolved"
            if state == "verified":
                accepted.setdefault(receipt.evidence_id, set()).update(receipt.assessed_phases)
            if receipt.outcome == "failed" and receipt.scope == scope:
                failed = True  # A current-scope reported failure cannot be hidden by an approval.
            evidence_outcomes.append(EvidenceOutcome(receipt=receipt.as_reference(), state=state,
                assessed_phases=receipt.assessed_phases, reasons=reasons))
        # Each evidence definition must be covered in every required phase.
        # Separate original planning/execution receipts may jointly cover both.
        missing_evidence = tuple(i for i in expected if not _PHASES[phase] or not _PHASES[phase] <= accepted.get(i, set()))
        declared = submission.declared_state if submission else "required"
        state = declared
        if failed or declared == "failed":
            state = "failed"
        elif declared == "verified":
            if (not definitions or missing_evidence or not timing_valid
                    or any(r.state != "verified" for r in evidence_outcomes)):
                state = "unresolved"
        if app == "insufficient_information" and state != "failed":
            state = "unresolved"
        if state in {"required", "proposed", "supplied", "unresolved", "failed"}:
            issue("control_" + state, description + ": " + state, (key.source,),
                  blocking=phase != "execution" or app != "applicable", owner=owner)
            checks.append(CheckRequest(control=key, owner_id=owner, scope=scope, required_for=phase,
                due_stage=due, due_action_id=action, acceptance_basis=acceptance, evidence_definitions=definitions))
        evidence_refs = tuple(r.receipt for r in evidence_outcomes if r.state == "verified") if state == "verified" else tuple(
            r.receipt for r in evidence_outcomes)
        requirement = RequirementRecord(requirement_id=requirement_id, revision=request.revision, owner_id=OWNER_ID,
            affected=affected, applicability=app, applicability_basis="Exact reviewed source and scoped applicability finding",
            required_for=phase, due_stage=due, due_action_id=action, acceptance_basis=acceptance,
            evidence_state=state, evidence_references=evidence_refs,
            blocking_scope="Exact operation/state/station and supplied source revisions",
            unresolved_reason="Resolve control applicability, phase or evidence" if phase == "unresolved" or app == "insufficient_information" or state == "unresolved" else None)
        controls.append(ControlOutcome(control=key, description=description, applicability=app, declared_state=declared,
            evidence_state=state, evidence=evidence_outcomes, missing_evidence=missing_evidence, requirement=requirement,
            responsible_owner=owner, classification_evidence=classification, citations=citations))
    current_ids = {c.requirement.requirement_id for c in controls}
    for old in request.prior_requirements:
        if old.applicability != "not_applicable" and old.requirement_id not in current_ids:
            issue("prior_requirement_removed", "Prior obligation requires explicit owner revision; it cannot disappear from the projection")
    return tuple(findings), coverage, tuple(controls), tuple(checks), tuple(issues)


class SafetyResult(SafetyRecord):
    implementation_revision: Literal["wi-safety-applicability-2"] = IMPLEMENTATION_REVISION
    request: SafetyRequest
    findings: tuple[ApplicabilityFinding, ...]
    coverage: HazardCoverage
    controls: tuple[ControlOutcome, ...]
    check_requests: tuple[CheckRequest, ...]
    review_tasks: tuple[ReviewTask, ...]
    issues: tuple[SafetyIssue, ...]
    status: Literal["evaluated", "needs_information"]
    open_execution: tuple[Identifier, ...]
    compliance: Literal["not_assessed"] = "not_assessed"
    live_execution_authorization: Literal["not_granted"] = "not_granted"
    physical_verification: Literal["not_performed"] = "not_performed"

    @model_validator(mode="after")
    def derived(self) -> Self:
        actual = (self.findings, self.coverage, self.controls, self.check_requests, self.issues)
        def encode(value):
            if isinstance(value, ContractModel): return value.model_dump(mode="json")
            return [encode(v) for v in value]
        if canonical_json_bytes(encode(actual)) != canonical_json_bytes(encode(_derive(self.request))):
            raise ValueError("Safety result differs from its exact source/context/evidence request")
        if self.status != ("needs_information" if any(i.planning_blocker for i in self.issues) else "evaluated"):
            raise ValueError("Safety status does not preserve planning blockers")
        expected = tuple(c.requirement.requirement_id for c in self.controls if c.requirement.required_for in {"execution", "both"}
                         and c.evidence_state != "verified")
        if self.open_execution != expected:
            raise ValueError("Open execution obligations cannot be hidden")
        if self.review_tasks != _review_tasks(self.request, self.issues):
            raise ValueError("Required scoped review tasks cannot be hidden")
        return self

    def assert_current(self, request: SafetyRequest):
        if self.request.fingerprint() != SafetyRequest.model_validate(request).fingerprint():
            raise ValueError("Safety result is stale for the task, rules, equipment, workplace or evidence")


def evaluate_safety(request: SafetyRequest | dict) -> SafetyResult:
    request = SafetyRequest.model_validate(request)
    findings, coverage, controls, checks, issues = _derive(request)
    return SafetyResult(record_id="safety:" + request.record_id, revision=request.revision, request=request,
        findings=findings, coverage=coverage, controls=controls, check_requests=checks, issues=issues,
        review_tasks=_review_tasks(request, issues),
        status="needs_information" if any(i.planning_blocker for i in issues) else "evaluated",
        open_execution=[c.requirement.requirement_id for c in controls if c.requirement.required_for in {"execution", "both"}
                        and c.evidence_state != "verified"])


def _review_tasks(request, issues):
    return tuple(ReviewTask(responsible_owner=i.review_owner, scope=request.evidence_scope(),
        code=i.code, reason=i.message, subjects=i.subjects) for i in issues if i.planning_blocker)


class DependentArtifact(ContractModel):
    record: RecordReference
    kind: Literal["control", "evidence", "review", "instruction", "coverage", "prerequisite"]
    safety_result: RecordReference


class SafetyInvalidation(ContractModel):
    previous: RecordReference
    current: RecordReference
    invalidated: tuple[DependentArtifact, ...]
    history: Literal["preserved"] = "preserved"

    @model_validator(mode="after")
    def exact(self) -> Self:
        unique((d.record for d in self.invalidated), "safety dependents")
        if any(d.safety_result != self.previous for d in self.invalidated) or self.previous == self.current and self.invalidated:
            raise ValueError("Invalidation must retain exact previous safety dependencies")
        return self


def safety_invalidation(previous: SafetyResult, current: SafetyResult, dependents=()):
    previous, current = map(SafetyResult.model_validate, (previous, current))
    items = tuple(DependentArtifact.model_validate(d) for d in dependents)
    if any(d.safety_result != previous.as_reference() for d in items):
        raise ValueError("Dependent artifact belongs to a different safety result")
    return SafetyInvalidation(previous=previous.as_reference(), current=current.as_reference(),
        invalidated=items if previous.as_reference() != current.as_reference() else ())


def safety_diagnostics(result: SafetyResult, *, invalidation: SafetyInvalidation | None = None):
    from run_records import RunDiagnostic
    result = SafetyResult.model_validate(result)
    issues = list(result.issues)
    if invalidation:
        invalidation = SafetyInvalidation.model_validate(invalidation)
        if invalidation.current != result.as_reference():
            raise ValueError("Invalidation belongs to another safety result")
        if invalidation.previous != invalidation.current:
            issues.append(SafetyIssue(code="safety_context_changed", message="Reassess dependent controls/evidence/reviews/instructions; retain history",
                subjects=(invalidation.previous, *(d.record for d in invalidation.invalidated))))
    return tuple(RunDiagnostic(code=i.code, severity="warning" if i.planning_blocker else "information", message=i.message,
        affected=(dict(kind="assembly", target_id=result.request.context.assembly_id),),
        sources=(result.as_reference(), *i.subjects), scope="supplied_task_rules_assessments_and_evidence_only",
        recovery="Route to " + i.review_owner + "; generic reviews and printed warnings do not verify controls") for i in issues)


def safety_event(result: SafetyResult, *, event_id: str, run_id: str, attempt_id: str,
                 timestamp: datetime, clock_session_id: str, elapsed_ns: int, invalidation=None):
    from run_records import RunEvent
    result = SafetyResult.model_validate(result)
    return RunEvent(event_id=event_id, run_id=run_id, owner_id=OWNER_ID, stage_id="evaluate_safety", attempt_id=attempt_id,
        timestamp=timestamp, clock_session_id=clock_session_id, elapsed_ns=elapsed_ns, context=result.request.context,
        kind="progress", message=f"{BUBBLE_NAME}: {result.status}; execution authorization not granted",
        diagnostics=safety_diagnostics(result, invalidation=invalidation),
        related_records=(result.as_reference(), result.request.as_reference()))


def _workflow_bindings(request, call):
    types = {"ops_context": (ops.SCHEMA, ops.OperationContextResult, request.operations),
        "workplace_context": (wp.SCHEMA, wp.WorkplaceContextResult, request.workplace),
        "safety_sources": (sr.SCHEMA, sr.RegistrySnapshot, request.registry),
        "handling_context": (hc.SCHEMA, hc.HandlingContextResult, request.handling)}
    latest = {d.owner_id: d for d in call.dependencies}
    for owner, (schema, cls, supplied) in types.items():
        dependency = latest.get(owner)
        payloads = [p for p in dependency.payloads if p.owner_schema == schema] if dependency else []
        if len(payloads) > 1: raise ValueError("Ambiguous current " + owner + " payloads")
        actual = cls.model_validate_json(payloads[0].data_json) if payloads else None
        if (actual.as_reference() if actual else None) != (supplied.as_reference() if supplied else None):
            raise ValueError("Safety must consume the actual current " + owner + " payload")
    catalogue = next((d.catalogue or d.recipe.catalogue for d in reversed(call.dependencies) if d.catalogue or d.recipe), None)
    if (catalogue.as_reference() if catalogue else None) != (request.catalogue.as_reference() if request.catalogue else None):
        raise ValueError("Safety must consume the current workflow catalogue")
    candidate = next((d.candidate for d in reversed(call.dependencies) if d.candidate), None)
    op = request.selected_operation()
    if candidate:
        if request.catalogue is None:
            raise ValueError("Candidate safety checks require the current catalogue")
        candidate.assert_catalogue(request.catalogue)
    if candidate and op and op.action:
        steps = [s for s in candidate.steps if s.action.record_id == op.action.target_id]
        if steps and (request.state is None or request.state.as_reference() != steps[0].before_state):
            raise ValueError("Safety state differs from the current candidate step")
    prior = tuple(r for r in call.requirements if r.owner_id == OWNER_ID)
    if request.prior_requirements != prior:
        raise ValueError("Safety must retain current prior requirements and their phase")
    if request.output_profile != call.instruction.output.profile:
        raise ValueError("Safety output scope differs from the requested workflow profile")


def bind_safety_applicability(project: Callable, *, projection_revision: str):
    from work_instruction.plan import (
        OwnerBinding, OwnerPayload, OwnerResponse, OwnerResult, RequirementAssessment, WorkflowIssue, record_reference,
    )
    if not projection_revision.strip():
        raise ValueError("Source projection needs an explicit implementation revision")
    def run(invocation):
        call = invocation.call
        if call.owner_id != OWNER_ID or call.operation not in {"early_context", "state_context"}:
            raise ValueError("Safety applicability requires its named workflow context call")
        stop = invocation.control.stop_reason()
        payloads, findings, requirements, assessments, ready = (), (), (), (), False
        outcome = stop
        if stop is None:
            request = SafetyRequest.model_validate(project(invocation))
            request.context.assert_current(call.context)
            if request.invocation != call.as_reference():
                raise ValueError("Safety projection must bind this exact workflow invocation")
            _workflow_bindings(request, call)
            result = evaluate_safety(request)
            payloads = (OwnerPayload(record_id="payload:" + result.record_id, revision=result.revision, owner_schema=SCHEMA,
                data_json=canonical_json_bytes(result.model_dump(mode="json")).decode(),
                evidence=(request.as_reference(), result.as_reference())),)
            requirements = tuple(c.requirement for c in result.controls)
            assessments = tuple(RequirementAssessment(requirement=record_reference(r, r.requirement_id, r.revision),
                owner_id=OWNER_ID, outcome="satisfied" if r.evidence_state == "verified" else "unsatisfied" if r.evidence_state == "failed" else "unresolved",
                report=result.as_reference()) for r in requirements)
            findings = tuple(WorkflowIssue(code=i.code, owner_id=OWNER_ID, stage=call.operation,
                message=i.message, blocking=i.planning_blocker) for i in result.issues)
            stop = invocation.control.stop_reason()
            ready = result.status == "evaluated" and stop is None
            outcome = stop or ("succeeded" if ready else "needs_information")
        return OwnerResponse(OwnerResult(record_id="safety:" + call.record_id, revision="1", owner_id=OWNER_ID,
            operation=call.operation, call=call.as_reference(), context=call.context, outcome=outcome,
            context_ready=ready, findings=findings, requirements=requirements, requirement_assessments=assessments, payloads=payloads))
    return OwnerBinding(f"{IMPLEMENTATION_REVISION}:projection:{projection_revision}", run)
