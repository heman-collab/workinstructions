"""Safety sources and rule registry: reviewed, versioned supplied rule snapshots.

No legal rule library, source retrieval, extraction model, applicability evaluator,
hazard assessment or waiver authority is implemented here.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Callable, Literal, Self

from pydantic import Field, StrictBool, StringConstraints, model_validator

from workplace_context import UtcTime
from work_instruction.assembly_contracts import ContractContext, Quantity, QuantityKind, RecordReference, SourceBinding, VersionedRecord, normalize_quantity
from work_instruction.contract_core import ContractModel, FiniteNumber, Identifier, PositiveInteger, Text, canonical_json_bytes, unique

BUBBLE_NAME = "Safety sources and rule registry"
OWNER_ID = "safety_sources"
SCHEMA = "safety-rule-registry/1"
IMPLEMENTATION_REVISION = "wi-safety-rule-registry-2"
Refs = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
Purpose = Literal["source_review", "rule_review", "lifecycle_review", "policy_adoption_review"]
SourceClass = Literal["binding_requirement", "advisory_guidance", "manufacturer_instruction", "safety_data_sheet", "internal_document", "company_policy"]
Authority = Literal["binding_requirement", "advisory", "manufacturer_instruction", "product_information", "internal_reference", "company_policy"]
_ALLOWED_AUTHORITY = {
    "binding_requirement": {"binding_requirement", "advisory"},
    "advisory_guidance": {"advisory"},
    "manufacturer_instruction": {"manufacturer_instruction", "advisory"},
    "safety_data_sheet": {"product_information", "advisory"},
    "internal_document": {"internal_reference", "advisory"},
    "company_policy": {"company_policy"},
}
_CHECKS = {"source_review": {"identity", "version", "classification", "scope", "effective_dates"},
    "rule_review": {"citations", "structured_rule", "scope", "authority", "effective_dates"},
    "lifecycle_review": {"identity", "scope", "effective_dates", "supersession"},
    "policy_adoption_review": {"authority", "scope", "effective_dates", "adoption"}}


class RegistryRecord(VersionedRecord):
    schema_version: Literal["safety-rule-registry/1"] = SCHEMA


class Jurisdiction(ContractModel):
    country: Annotated[str, StringConstraints(strict=True, pattern="^[A-Z]{2}$")] | None
    subdivision: Text | None = None
    coverage: Literal["federal", "state_plan", "mixed", "national", "local", "supranational", "not_applicable", "unresolved"]
    authority: Text | None
    basis: Text | None


class DeclaredScope(ContractModel):
    jurisdictions: tuple[Jurisdiction, ...]
    industries: tuple[Identifier, ...]
    industry_coverage: Literal["listed", "all_declared_industries", "unresolved"]
    site_ids: tuple[Identifier, ...] = ()
    description: Text
    evidence: Refs

    @model_validator(mode="after")
    def distinct(self) -> Self:
        unique(self.industries, "declared industries")
        unique(self.site_ids, "declared sites")
        if len(set(self.jurisdictions)) != len(self.jurisdictions):
            raise ValueError("Duplicate jurisdiction declaration")
        if self.industry_coverage != "listed" and self.industries:
            raise ValueError("Industry list must retain its listed scope")
        return self


class RegistryInput(ContractModel):
    record: RecordReference
    sources: Annotated[tuple[SourceBinding, ...], Field(min_length=1)]


class SourceDocument(RegistryRecord):
    document_id: Identifier
    title: Text
    source_class: SourceClass
    edition: Text
    captured_record: RecordReference
    location: Text
    retrieved_at: UtcTime
    retrieved_by: RecordReference
    retrieval_method: Text
    scope: DeclaredScope
    effective_from: UtcTime | None
    effective_until: UtcTime | None = None
    gaps: tuple[Text, ...] = ()


class Citation(ContractModel):
    citation_id: Identifier
    document: RecordReference
    section: Text | None = None
    page: PositiveInteger | None = None
    locator: Text | None = None
    quoted_text: Text | None = None

    @model_validator(mode="after")
    def exact_location(self) -> Self:
        if self.section is None and self.page is None and self.locator is None:
            raise ValueError("An exact citation needs section, page or a source locator")
        return self


class FactDefinition(ContractModel):
    fact_id: Identifier
    description: Text
    provider_role: Text
    subject_kind: Literal["site", "task", "occurrence", "state", "device", "person", "material"]
    value_kind: Literal["boolean", "text", "number", "quantity"]
    quantity_kind: QuantityKind | None = None

    @model_validator(mode="after")
    def quantity_meaning(self) -> Self:
        if (self.value_kind == "quantity") != (self.quantity_kind is not None):
            raise ValueError("Only quantity facts require their explicit quantity meaning")
        return self


class Predicate(ContractModel):
    kind: Literal["fact"] = "fact"
    fact_id: Identifier
    operator: Literal["exists", "equals", "not_equals", "greater_than", "at_least", "less_than", "at_most"]
    expected: StrictBool | Text | FiniteNumber | Quantity | None = None


class PredicateGroup(ContractModel):
    kind: Literal["group"] = "group"
    operator: Literal["all", "any", "not"]
    children: Annotated[tuple[Annotated[Predicate | PredicateGroup, Field(discriminator="kind")], ...], Field(min_length=1)]

    @model_validator(mode="after")
    def unary_not(self) -> Self:
        if self.operator == "not" and len(self.children) != 1:
            raise ValueError("A not predicate requires exactly one child")
        return self


class EvidenceDefinition(ContractModel):
    evidence_id: Identifier
    description: Text
    provider_role: Text
    acceptance_criteria: Text
    validity_requirement: Text


class ControlDefinition(ContractModel):
    control_id: Identifier
    description: Text
    phase: Text
    required_evidence_ids: tuple[Identifier, ...]
    citation_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]


class ExtractionProvenance(ContractModel):
    method: Literal["authored", "parser", "model_assisted"]
    producer: Text
    implementation_version: Text
    extracted_at: UtcTime
    model_identifier: Text | None = None

    @model_validator(mode="after")
    def model_identity(self) -> Self:
        if self.method == "model_assisted" and self.model_identifier is None:
            raise ValueError("Model-assisted extraction must retain the model identifier")
        return self


class RuleCandidate(RegistryRecord):
    rule_id: Identifier
    structured_rule_version: Text
    source: RecordReference
    authority: Authority
    scope: DeclaredScope
    statement: Text
    effective_from: UtcTime | None
    effective_until: UtcTime | None = None
    citations: Annotated[tuple[Citation, ...], Field(min_length=1)]
    extraction: ExtractionProvenance
    required_facts: tuple[FactDefinition, ...]
    applicability: Annotated[Predicate | PredicateGroup, Field(discriminator="kind")] | None
    controls: tuple[ControlDefinition, ...]
    evidence_definitions: tuple[EvidenceDefinition, ...]
    gaps: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def structured_references(self) -> Self:
        facts = {f.fact_id: f for f in self.required_facts}
        unique((f.fact_id for f in self.required_facts), "fact definitions")
        citation_ids = unique((c.citation_id for c in self.citations), "citation IDs")
        evidence_ids = unique((e.evidence_id for e in self.evidence_definitions), "evidence definitions")
        unique((c.control_id for c in self.controls), "control IDs")
        if any(c.document != self.source for c in self.citations):
            raise ValueError("Citations must bind the exact source document version")
        for control in self.controls:
            unique(control.required_evidence_ids, "required evidence IDs")
            unique(control.citation_ids, "control citations")
            if not set(control.required_evidence_ids) <= evidence_ids or not set(control.citation_ids) <= citation_ids:
                raise ValueError("Control references missing evidence definitions or citations")
        def check(node):
            if isinstance(node, PredicateGroup):
                for child in node.children:
                    check(child)
            elif node is not None:
                if node.fact_id not in facts:
                    raise ValueError("Predicate refers to an undefined required fact")
                fact, value = facts[node.fact_id], node.expected
                if node.operator == "exists":
                    if value is not None:
                        raise ValueError("Exists predicate cannot hide a comparison value")
                    return
                valid = {"boolean": isinstance(value, bool), "text": isinstance(value, str),
                    "number": isinstance(value, (int, float)) and not isinstance(value, bool),
                    "quantity": isinstance(value, Quantity) and value.quantity_kind == fact.quantity_kind}
                if not valid[fact.value_kind] or node.operator not in {"equals", "not_equals"} and fact.value_kind not in {"number", "quantity"}:
                    raise ValueError("Predicate comparison must retain its fact's declared type and quantity meaning")
                if isinstance(value, Quantity):
                    normalize_quantity(value)  # Validate units, retaining the original definition unchanged.
        check(self.applicability)
        return self


class Reviewer(RegistryRecord):
    identity: RecordReference
    role: Text
    organization: Text
    purposes: Annotated[tuple[Purpose, ...], Field(min_length=1)]
    scope: DeclaredScope
    authentication: Literal["not_performed"] = "not_performed"


class Review(RegistryRecord):
    subject: RecordReference
    purpose: Purpose
    reviewer: RecordReference
    scope: DeclaredScope
    outcome: Literal["approved", "rejected", "changes_requested"]
    reviewed_at: UtcTime
    valid_until: UtcTime | None
    checks: tuple[Literal["identity", "version", "classification", "scope", "effective_dates", "citations", "structured_rule", "authority", "supersession", "adoption"], ...]
    evidence: Refs
    rationale: Text
    limitations: tuple[Text, ...] = ()
    waiver: Literal["not_granted"] = "not_granted"


class PolicyAdoption(RegistryRecord):
    policy: RecordReference
    scope: DeclaredScope
    adopting_authority: RecordReference
    adopted_at: UtcTime
    effective_from: UtcTime
    effective_until: UtcTime | None = None
    evidence: Refs


class LifecycleChange(RegistryRecord):
    subject: RecordReference
    action: Literal["supersede", "archive", "withdraw"]
    replacement: RecordReference | None = None
    effective_at: UtcTime
    scope: DeclaredScope
    evidence: Refs
    rationale: Text

    @model_validator(mode="after")
    def replacement_shape(self) -> Self:
        if (self.action == "supersede") != (self.replacement is not None) or self.subject == self.replacement:
            raise ValueError("Only supersession requires a distinct replacement")
        return self


class ReportedConflict(RegistryRecord):
    kind: Literal["authority", "applicability", "source_version", "rule_version"]
    subjects: Annotated[tuple[RecordReference, ...], Field(min_length=2)]
    scope: DeclaredScope
    description: Text
    evidence: Refs
    reported_at: UtcTime
    responsible_role: Literal["source_reviewer", "site_reviewer", "source_and_site_reviewers"]
    status: Literal["unresolved"] = "unresolved"


class RegistryRequest(RegistryRecord):
    context: ContractContext
    as_of: UtcTime
    declared_scope: DeclaredScope
    inputs: tuple[RegistryInput, ...]
    sources: tuple[SourceDocument, ...]
    rules: tuple[RuleCandidate, ...]
    reviewers: tuple[Reviewer, ...] = ()
    reviews: tuple[Review, ...] = ()
    adoptions: tuple[PolicyAdoption, ...] = ()
    lifecycle: tuple[LifecycleChange, ...] = ()
    conflicts: tuple[ReportedConflict, ...] = ()
    invocation: RecordReference | None = None

    @model_validator(mode="after")
    def exact_bindings(self) -> Self:
        inputs = {i.record for i in self.inputs}
        unique((i.record.record_id for i in self.inputs), "input record IDs")
        sources = {s.source_id: s for s in self.context.sources}
        for item in self.inputs:
            unique((s.source_id for s in item.sources), "input source bindings")
            if any(sources.get(s.source_id) != s for s in item.sources):
                raise ValueError("Registry input source revision/hash is missing or stale")
        records = (*self.sources, *self.rules, *self.reviewers, *self.reviews, *self.adoptions, *self.lifecycle, *self.conflicts)
        unique(((r.record_id, r.revision) for r in records), "registry record revisions")
        documents = {r.as_reference(): r for r in self.sources}
        rules = {r.as_reference(): r for r in self.rules}
        reviewers = {r.as_reference(): r for r in self.reviewers}
        adoptions = {r.as_reference(): r for r in self.adoptions}
        changes = {r.as_reference(): r for r in self.lifecycle}
        subjects = {**documents, **rules, **adoptions}
        reviewable = {**subjects, **changes}
        def external(value):
            if isinstance(value, RecordReference):
                if value not in inputs:
                    raise ValueError("Evidence must reference an exact captured registry input")
            elif isinstance(value, ContractModel):
                for name in type(value).model_fields:
                    external(getattr(value, name))
            elif isinstance(value, tuple):
                for item in value:
                    external(item)
        external(self.declared_scope)
        for source in self.sources:
            external((source.captured_record, source.retrieved_by, source.scope))
        for rule in self.rules:
            if rule.source not in documents:
                raise ValueError("Rule source document is missing or stale")
            if rule.authority not in _ALLOWED_AUTHORITY[documents[rule.source].source_class]:
                raise ValueError("Rule authority cannot promote or misclassify its source class")
            external(rule.scope)
        for reviewer in self.reviewers:
            unique(reviewer.purposes, "reviewer purposes")
            external((reviewer.identity, reviewer.scope))
        for adoption in self.adoptions:
            if adoption.policy not in rules or rules[adoption.policy].authority != "company_policy":
                raise ValueError("Adoption must bind an exact company-policy rule version")
            external((adoption.adopting_authority, adoption.scope, adoption.evidence))
        graph = {}
        for change in self.lifecycle:
            if change.subject not in subjects or change.scope != subjects[change.subject].scope:
                raise ValueError("Lifecycle subject or original scope is missing/stale")
            if change.replacement:
                original, replacement = subjects[change.subject], subjects.get(change.replacement)
                if type(original) is not type(replacement):
                    raise ValueError("Supersession cannot replace a different artifact kind")
                key = "document_id" if isinstance(original, SourceDocument) else "rule_id" if isinstance(original, RuleCandidate) else "policy"
                if getattr(original, key) != getattr(replacement, key):
                    raise ValueError("Supersession must preserve the source/rule/adoption family identity")
                graph.setdefault(change.subject, []).append(change.replacement)
            external((change.scope, change.evidence))
        def visit(node, path):
            if node in path:
                raise ValueError("Cyclic supersession history")
            for successor in graph.get(node, ()):
                visit(successor, {*path, node})
        for node in graph:
            visit(node, set())
        for review in self.reviews:
            subject = reviewable.get(review.subject)
            if subject is None or review.reviewer not in reviewers:
                raise ValueError("Review must bind the exact subject and reviewer versions")
            expected = "source_review" if isinstance(subject, SourceDocument) else "rule_review" if isinstance(subject, RuleCandidate) else "policy_adoption_review" if isinstance(subject, PolicyAdoption) else "lifecycle_review"
            if review.purpose != expected:
                raise ValueError("Generic or wrong-purpose review cannot approve this subject")
            unique(review.checks, "review checks")
            external((review.scope, review.evidence))
        for conflict in self.conflicts:
            unique(conflict.subjects, "conflict subjects")
            if not set(conflict.subjects) <= subjects.keys():
                raise ValueError("Conflict must retain exact existing subject versions")
            external((conflict.scope, conflict.evidence))
        return self


class RegistryIssue(ContractModel):
    code: Identifier
    message: Text
    subjects: tuple[RecordReference, ...] = ()
    blocking: StrictBool = True


class ReviewRequest(ContractModel):
    subjects: Refs
    responsible_role: Literal["source_reviewer", "site_reviewer", "source_and_site_reviewers"]
    reason: Text
    scope: DeclaredScope
    status: Literal["required"] = "required"


class RecordOutcome(ContractModel):
    record: RecordReference
    status: Literal["reviewed_candidate", "draft", "rejected", "unresolved", "not_yet_effective", "expired", "superseded", "archived", "withdrawn", "unadopted_policy", "conflicted"]
    review_status: Literal["reviewed", "draft", "rejected", "conflicted"]
    reviews: tuple[RecordReference, ...] = ()
    lifecycle: tuple[RecordReference, ...] = ()
    adoptions: tuple[RecordReference, ...] = ()


def _scope_known(scope: DeclaredScope) -> bool:
    return (bool(scope.jurisdictions) and scope.industry_coverage != "unresolved"
        and (scope.industry_coverage != "listed" or bool(scope.industries))
        and all(j.coverage != "unresolved" and j.basis and j.authority and (j.country or j.coverage == "not_applicable")
                and (j.country != "US" or j.coverage in {"federal", "state_plan", "mixed", "local", "not_applicable"})
                for j in scope.jurisdictions))


def _period(start, end, as_of):
    if start is None or end is not None and end <= start:
        return "unresolved"
    if as_of < start:
        return "not_yet_effective"
    return "expired" if end is not None and as_of >= end else "reviewed_candidate"


def _derive(request: RegistryRequest):
    issues, routes = [], []
    reviewer_index = {r.as_reference(): r for r in request.reviewers}
    def issue(code, message, subjects=(), blocking=True):
        issues.append(RegistryIssue(code=code, message=message, subjects=subjects, blocking=blocking))
    def route(subject, reason, role="source_reviewer"):
        routes.append(ReviewRequest(subjects=(subject.as_reference(),), responsible_role=role, reason=reason, scope=subject.scope))
    def reviewed(subject, purpose, *, historical_decision=False):
        reviews = [r for r in request.reviews if r.subject == subject.as_reference()]
        created = (subject.retrieved_at if isinstance(subject, SourceDocument) else
            subject.extraction.extracted_at if isinstance(subject, RuleCandidate) else
            subject.adopted_at if isinstance(subject, PolicyAdoption) else None)
        valid = []
        for r in reviews:
            reviewer = reviewer_index[r.reviewer]
            if (r.reviewed_at <= request.as_of and (created is None or created <= r.reviewed_at)
                    and r.valid_until is not None and r.reviewed_at < r.valid_until
                    and (historical_decision or request.as_of < r.valid_until)
                    and r.scope == subject.scope == reviewer.scope
                    and purpose in reviewer.purposes):
                # Approval needs complete, unrestricted checks. A scoped adverse
                # decision may stop early or explain its objection in limitations.
                if r.outcome != "approved" or (_CHECKS[purpose] <= set(r.checks) and not r.limitations):
                    valid.append(r)
        refs = tuple(r.as_reference() for r in reviews)
        if not valid:
            return "draft", refs
        outcomes = {r.outcome for r in valid}
        if len(outcomes) > 1:
            return "conflicted", refs
        return {"approved": "reviewed_candidate", "rejected": "rejected", "changes_requested": "draft"}[next(iter(outcomes))], refs
    def review_label(state):
        return "reviewed" if state == "reviewed_candidate" else state
    if not _scope_known(request.declared_scope):
        issue("unresolved_declared_scope", "Supply jurisdiction/industry and federal/state-plan or other coverage basis; no default rule set is assumed")
    active_changes = {}
    for change in request.lifecycle:
        # A previously reviewed retirement must not reactivate an old rule when
        # the review's currency window later expires.
        state, _ = reviewed(change, "lifecycle_review", historical_decision=True)
        if change.effective_at <= request.as_of:
            if state == "reviewed_candidate":
                active_changes.setdefault(change.subject, []).append(change)
            else:
                issue("unreviewed_lifecycle_change", "Lifecycle change needs its own scoped review", (change.as_reference(), change.subject))
                route(change, "Review the effective version/lifecycle change")
    def lifecycle(subject):
        changes = active_changes.get(subject.as_reference(), ())
        refs = tuple(c.as_reference() for c in changes)
        if len({(c.action, c.replacement) for c in changes}) > 1:
            retirements = [c for c in changes if c.action != "archive"]
            archives = [c for c in changes if c.action == "archive"]
            # A later archive preserves an already retired version and its
            # replacement link; it does not reverse the retirement decision.
            # Competing replacements or ambiguous ordering still need review.
            if (archives and len({(c.action, c.replacement) for c in retirements}) == 1
                    and max(c.effective_at for c in retirements) < min(c.effective_at for c in archives)):
                return "archived", refs
            return "conflicted", refs
        return ({"supersede": "superseded", "archive": "archived", "withdraw": "withdrawn"}[changes[0].action], refs) if changes else (None, ())
    source_results = []
    for source in request.sources:
        state, review_refs = reviewed(source, "source_review")
        review_status = review_label(state)
        period = _period(source.effective_from, source.effective_until, request.as_of)
        if period != "reviewed_candidate":
            state = period
        if source.retrieved_at > request.as_of or not _scope_known(source.scope) or source.gaps:
            state = "unresolved"
        retired, change_refs = lifecycle(source)
        state = retired or state
        source_results.append(RecordOutcome(record=source.as_reference(), status=state, review_status=review_status,
            reviews=review_refs, lifecycle=change_refs))
        if state in {"draft", "unresolved", "conflicted", "rejected"}:
            issue("source_" + state, "Source identity/classification/version/scope needs responsible review", (source.as_reference(),))
            route(source, "Review exact source identity, authority, version and validity")
    source_states = {r.record: r for r in source_results}
    adoption_states = {}
    for adoption in request.adoptions:
        state, _ = reviewed(adoption, "policy_adoption_review")
        period = _period(adoption.effective_from, adoption.effective_until, request.as_of)
        if period != "reviewed_candidate":
            state = period
        if adoption.adopted_at > request.as_of or adoption.adopted_at > adoption.effective_from or adoption.scope != request.declared_scope:
            state = "unresolved"
        retired, _ = lifecycle(adoption)
        adoption_states[adoption.as_reference()] = retired or state
    rule_results = []
    for rule in request.rules:
        state, review_refs = reviewed(rule, "rule_review")
        review_status = review_label(state)
        source_status = source_states[rule.source].status
        period = _period(rule.effective_from, rule.effective_until, request.as_of)
        if period != "reviewed_candidate":
            state = period
        if source_status != "reviewed_candidate":
            state = "unresolved"
        if rule.extraction.extracted_at > request.as_of or not _scope_known(rule.scope) or rule.gaps or rule.applicability is None:
            state = "unresolved"
        retired, change_refs = lifecycle(rule)
        if source_status in {"superseded", "archived", "withdrawn", "not_yet_effective", "expired", "conflicted"}:
            state = source_status
        state = retired or state
        policy_adoptions = tuple(a.as_reference() for a in request.adoptions if a.policy == rule.as_reference())
        if state == "reviewed_candidate" and rule.authority == "company_policy" and not any(adoption_states[a] == "reviewed_candidate" for a in policy_adoptions):
            state = "unadopted_policy"
        rule_results.append(RecordOutcome(record=rule.as_reference(), status=state, review_status=review_status,
            reviews=review_refs, lifecycle=change_refs, adoptions=policy_adoptions))
        if state in {"draft", "unresolved", "conflicted", "rejected", "unadopted_policy"}:
            issue("rule_" + state, "Rule is unavailable for applicability evaluation until its exact source/rule/adoption scope is resolved", (rule.as_reference(),))
            route(rule, "Review the exact structured rule/citation version; a generic review is not a waiver",
                  "source_and_site_reviewers" if state == "unadopted_policy" else "source_reviewer")
    conflicts = []
    active_statuses = {**{r.record: r.status for r in (*source_results, *rule_results)}, **adoption_states}
    for conflict in request.conflicts:
        if conflict.reported_at <= request.as_of:
            active = any(active_statuses[ref] not in {"superseded", "archived", "withdrawn", "not_yet_effective", "expired"} for ref in conflict.subjects)
            conflicts.append(RegistryIssue(code="reported_" + conflict.kind + "_conflict", message=conflict.description, subjects=conflict.subjects, blocking=active))
            routes.append(ReviewRequest(subjects=conflict.subjects, responsible_role=conflict.responsible_role, reason=conflict.description, scope=conflict.scope))
    for records, attr, label in ((request.sources, "document_id", "source"), (request.rules, "rule_id", "rule")):
        families = {}
        for record in records:
            if active_statuses[record.as_reference()] == "reviewed_candidate":
                families.setdefault(getattr(record, attr), []).append(record)
        for family in families.values():
            if len(family) > 1:
                refs = tuple(r.as_reference() for r in family)
                conflicts.append(RegistryIssue(code="concurrent_" + label + "_versions", message="Multiple reviewed effective versions lack an explicit reviewed supersession", subjects=refs))
                routes.append(ReviewRequest(subjects=refs, responsible_role="source_reviewer", reason="Resolve concurrent effective versions; no newest/weakest rule is selected", scope=family[0].scope))
    blocked = {ref for conflict in conflicts if conflict.blocking for ref in conflict.subjects}
    source_results = [r.validated_replace(status="conflicted") if r.record in blocked else r for r in source_results]
    rule_results = [r.validated_replace(status="conflicted") if r.record in blocked or rule.source in blocked
                    or any(a in blocked for a in r.adoptions) else r for rule, r in zip(request.rules, rule_results)]
    issues.extend(conflicts)
    candidates = tuple(r.record for r in rule_results if r.status == "reviewed_candidate")
    if not candidates:
        issue("no_reviewed_rule_candidates", "No reviewed current candidate rules; no-match is not evidence of safety or complete hazard coverage")
    return tuple(source_results), tuple(rule_results), candidates, tuple(issues), tuple(routes)


class RegistrySnapshot(RegistryRecord):
    implementation_revision: Literal["wi-safety-rule-registry-2"] = IMPLEMENTATION_REVISION
    request: RegistryRequest
    sources: tuple[RecordOutcome, ...]
    rules: tuple[RecordOutcome, ...]
    candidates: tuple[RecordReference, ...]
    issues: tuple[RegistryIssue, ...]
    review_requests: tuple[ReviewRequest, ...]
    status: Literal["reviewed_snapshot", "needs_information"]
    applicability_owner: Literal["cad_osha"] = "cad_osha"
    applicability_evaluation: Literal["not_performed"] = "not_performed"
    hazard_coverage: Literal["not_established"] = "not_established"
    compliance: Literal["not_assessed"] = "not_assessed"
    source_authentication: Literal["not_performed"] = "not_performed"

    @model_validator(mode="after")
    def derived(self) -> Self:
        expected = _derive(self.request)
        actual = (self.sources, self.rules, self.candidates, self.issues, self.review_requests)
        def encode(rows):
            return canonical_json_bytes([[v.model_dump(mode="json") for v in row] for row in rows])
        if encode(expected) != encode(actual) or self.status != ("needs_information" if any(i.blocking for i in self.issues) else "reviewed_snapshot"):
            raise ValueError("Registry snapshot differs from its exact source/rule/review request")
        return self

    def assert_current(self, request: RegistryRequest):
        if self.request.fingerprint() != RegistryRequest.model_validate(request).fingerprint():
            raise ValueError("Registry snapshot is stale for the requested scope, date, sources, rules or reviews")


def resolve_rule_registry(request: RegistryRequest | dict) -> RegistrySnapshot:
    request = RegistryRequest.model_validate(request)
    sources, rules, candidates, issues, routes = _derive(request)
    return RegistrySnapshot(record_id="safety-registry:" + request.record_id, revision=request.revision, request=request,
        sources=sources, rules=rules, candidates=candidates, issues=issues, review_requests=routes,
        status="needs_information" if any(i.blocking for i in issues) else "reviewed_snapshot")


class DependentArtifact(ContractModel):
    record: RecordReference
    kind: Literal["finding", "control_requirement", "instruction"]
    registry_snapshot: RecordReference


class RegistryInvalidation(ContractModel):
    previous: RecordReference
    current: RecordReference
    invalidated: tuple[DependentArtifact, ...]
    history: Literal["preserved"] = "preserved"

    @model_validator(mode="after")
    def exact_dependencies(self) -> Self:
        unique((d.record for d in self.invalidated), "dependent artifacts")
        if any(d.registry_snapshot != self.previous for d in self.invalidated) or self.previous == self.current and self.invalidated:
            raise ValueError("Invalidation must retain exact prior snapshot dependencies")
        return self


def registry_invalidation(previous: RegistrySnapshot, current: RegistrySnapshot, dependents: tuple[DependentArtifact, ...] = ()):
    previous, current = map(RegistrySnapshot.model_validate, (previous, current))
    dependencies = tuple(DependentArtifact.model_validate(d) for d in dependents)
    if any(d.registry_snapshot != previous.as_reference() for d in dependencies):
        raise ValueError("Dependent artifact belongs to a different registry snapshot")
    return RegistryInvalidation(previous=previous.as_reference(), current=current.as_reference(),
        invalidated=dependencies if previous.as_reference() != current.as_reference() else ())


def registry_diagnostics(snapshot: RegistrySnapshot, *, invalidation: RegistryInvalidation | None = None):
    from run_records import RunDiagnostic
    snapshot = RegistrySnapshot.model_validate(snapshot)
    issues = list(snapshot.issues)
    if invalidation:
        invalidation = RegistryInvalidation.model_validate(invalidation)
        if invalidation.current != snapshot.as_reference():
            raise ValueError("Invalidation belongs to another registry snapshot")
        if invalidation.current != invalidation.previous:
            issues.append(RegistryIssue(code="safety_registry_changed", message="Reassess dependent findings, controls and instructions; preserve historical decisions",
                subjects=(invalidation.previous, *(d.record for d in invalidation.invalidated))))
    return tuple(RunDiagnostic(code=i.code, severity="warning" if i.blocking else "information", message=i.message,
        affected=(dict(kind="assembly", target_id=snapshot.request.context.assembly_id),), sources=(snapshot.as_reference(), *i.subjects),
        scope="supplied_source_rule_registry_only", recovery="Route to responsible source/site reviewer; no waiver or weaker-rule selection is inferred") for i in issues)


def registry_event(snapshot: RegistrySnapshot, *, event_id: str, run_id: str, attempt_id: str, timestamp: datetime,
                   clock_session_id: str, elapsed_ns: int, invalidation: RegistryInvalidation | None = None):
    from run_records import RunEvent
    snapshot = RegistrySnapshot.model_validate(snapshot)
    return RunEvent(event_id=event_id, run_id=run_id, owner_id=OWNER_ID, stage_id="resolve_rule_registry", attempt_id=attempt_id,
        timestamp=timestamp, clock_session_id=clock_session_id, elapsed_ns=elapsed_ns, context=snapshot.request.context, kind="progress",
        message=f"{BUBBLE_NAME}: {snapshot.status}; applicability and hazard coverage not established",
        diagnostics=registry_diagnostics(snapshot, invalidation=invalidation),
        related_records=(snapshot.as_reference(), snapshot.request.as_reference(), *(i.record for i in snapshot.request.inputs)))


def bind_safety_rule_registry(project: Callable, *, projection_revision: str):
    """Register an explicit captured-source projection with the existing WI caller."""
    from work_instruction.plan import OwnerBinding, OwnerPayload, OwnerResponse, OwnerResult, WorkflowIssue
    if not projection_revision.strip():
        raise ValueError("Source projection needs an explicit implementation revision")
    def run(invocation):
        call = invocation.call
        if call.owner_id != OWNER_ID or call.operation not in {"early_context", "state_context"}:
            raise ValueError("Safety registry requires its named workflow context call")
        stop = invocation.control.stop_reason()
        payloads, findings, ready = (), (), False
        outcome = stop
        if stop is None:
            request = RegistryRequest.model_validate(project(invocation))
            request.context.assert_current(call.context)
            if request.invocation != call.as_reference():
                raise ValueError("Registry projection must bind this exact workflow invocation")
            snapshot = resolve_rule_registry(request)
            payloads = (OwnerPayload(record_id="payload:" + snapshot.record_id, revision=snapshot.revision, owner_schema=SCHEMA,
                data_json=canonical_json_bytes(snapshot.model_dump(mode="json")).decode(),
                evidence=(request.as_reference(), snapshot.as_reference(), *(i.record for i in request.inputs))),)
            findings = tuple(WorkflowIssue(code=d.code, owner_id=OWNER_ID, stage=call.operation, message=d.message,
                blocking=d.severity != "information") for d in registry_diagnostics(snapshot))
            stop = invocation.control.stop_reason()
            ready = snapshot.status == "reviewed_snapshot" and stop is None
            outcome = stop or ("succeeded" if ready else "needs_information")
        return OwnerResponse(OwnerResult(record_id="safety-registry:" + call.record_id, revision="1", owner_id=OWNER_ID,
            operation=call.operation, call=call.as_reference(), context=call.context, outcome=outcome, context_ready=ready,
            findings=findings, payloads=payloads))
    return OwnerBinding(f"{IMPLEMENTATION_REVISION}:projection:{projection_revision}", run)
