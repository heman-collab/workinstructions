"""Program 18: one proposal-bound specialist dispatch and evidence aggregation."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from pydantic import Field, model_validator
from . import assembly_state as state
from .cad_sequence_bridge import ToolSelection
from handling_fixture_context import Device
from .validation_source_bridge import OriginalSource, source_findings, obligations as source_obligations
from .assembly_contracts import (BoundRecord, ContractFinding, RecordReference, RigidPose, ScopeTarget,
    ValidationBundle, ValidationReceipt, ValidationRequest, VersionedRecord)
from .contract_core import ContractModel, Identifier, Sha256, Text, unique, canonical_json_bytes

OWNER_ID = 'wi_execution'
Evidence = Annotated[tuple[RecordReference, ...], Field(min_length=1)]
Category = Literal['product', 'workstation', 'fixture', 'tool_attachment', 'handling']
CATEGORIES = {'product','workstation','fixture','tool_attachment','handling'}


def owner_stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


class EnvironmentObject(VersionedRecord):
    object_id: Identifier
    category: Category
    source: RecordReference
    disposition: Literal['included', 'moving', 'excluded', 'unavailable']
    geometry: RecordReference | None
    placement: RigidPose | None
    reason: Text
    evidence: Evidence

    @model_validator(mode='after')
    def geometry_presence(self):
        if self.disposition in {'included','moving'} and (self.geometry is None or self.placement is None):
            raise ValueError('Included/moving geometry needs its exact source and placement')
        if self.disposition == 'moving' and self.category != 'product':
            raise ValueError('Moving products must retain their physical occurrence identity')
        return self


class CategoryCoverage(ContractModel):
    category: Category
    status: Literal['owner_declared_complete', 'limited', 'unresolved']
    reason: Text
    evidence: Evidence


class EnvironmentManifest(BoundRecord):
    action: RecordReference
    before_state: RecordReference
    proposed_state: RecordReference
    path: RecordReference | None
    objects: tuple[EnvironmentObject, ...]
    coverage: tuple[CategoryCoverage, ...]
    limitations: tuple[Text, ...] = ()

    @model_validator(mode='after')
    def distinct(self):
        unique((o.object_id for o in self.objects), 'environment objects')
        unique((c.category for c in self.coverage), 'environment coverage categories')
        return self


class CheckApplicability(ContractModel):
    check_id: Identifier
    owner_id: Identifier
    phase: Literal['planning', 'both', 'execution', 'unresolved']
    applicability: Literal['required', 'not_applicable', 'unresolved']
    reason: Text
    evidence: Evidence


class CheckExecutionRequest(VersionedRecord):
    journal: state.StateJournal
    intent: state.TransitionIntent
    proposed: state.PlanningState
    environment: EnvironmentManifest
    policy: RecordReference
    dependencies: tuple[RecordReference, ...]
    applicability: tuple[CheckApplicability, ...]
    tool_selection: ToolSelection | None = None
    selected_devices: tuple[Device, ...] = ()
    supplied_receipts: tuple[ValidationReceipt, ...] = ()
    conditions: tuple[state.ConditionEvidence, ...] = ()
    owner_sha256: Sha256
    source_context: tuple[OriginalSource, ...] = ()

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale validation coordinator')
        expected = state.propose(self.journal.plan,self.journal.accepted,self.intent)
        if self.proposed != expected: raise ValueError('Proposed state differs from state-owner effects')
        action = next(a for a in self.journal.plan.catalogue.actions if a.record_id == self.intent.request.action_id)
        env = self.environment
        env.context.assert_current(self.journal.accepted.context)
        if (env.action,env.before_state,env.proposed_state) != (action.as_reference(),self.journal.accepted.as_reference(),expected.as_reference()):
            raise ValueError('Environment manifest targets another exact proposal')
        checks = {c.check_id:c for s in self.journal.plan.semantics if s.action==action.as_reference() for c in s.checks}
        if self.tool_selection:
            if self.tool_selection.action!=action.as_reference() or self.tool_selection.source_packages!=action.tools:
                raise ValueError('Physical tooling selection belongs to another action/package')
            if self.tool_selection.devices!=tuple(d.as_reference() for d in self.selected_devices):
                raise ValueError('Physical tool selection differs from original inventory')
            if not {self.tool_selection.as_reference(),*(d.as_reference() for d in self.selected_devices)}<=set(self.dependencies):
                raise ValueError('Selected tooling revisions must bind validation dependencies')
        elif self.selected_devices: raise ValueError('Physical devices need an explicit action selection')
        unique((s.owner for s in self.source_context),'context source owners')
        if any(s.reference not in self.dependencies for s in self.source_context):raise ValueError('Unbound original context source')
        unique((a.check_id for a in self.applicability),'check applicability')
        unique((r.record_id for r in self.dependencies),'validation dependencies')
        unique((c.condition_id for c in self.conditions),'condition evidence')
        for a in self.applicability:
            if a.check_id not in checks or a.owner_id != checks[a.check_id].owner_id:
                raise ValueError('Applicability does not belong to the canonical specialist')
        for c in self.conditions:
            if (c.action,c.before_state,c.proposed_state) != (env.action,env.before_state,env.proposed_state):
                raise ValueError('Condition evidence belongs to another proposal')
        return self


def canonical_action(request):
    return next(a for a in request.journal.plan.catalogue.actions if a.record_id==request.intent.request.action_id)


def validation_request(request):
    action = canonical_action(request)
    checks = next(s.checks for s in request.journal.plan.semantics if s.action==action.as_reference())
    if not checks: raise ValueError('Canonical action lacks required specialist checks')
    applicability=RecordReference(record_id=request.record_id+':applicability',revision='1',
        record_sha256=sha256(canonical_json_bytes([a.model_dump(mode='json') for a in request.applicability])).hexdigest())
    implementation=VersionedRecord(record_id=OWNER_ID+':implementation',revision=owner_stamp()).as_reference()
    return ValidationRequest(record_id=request.intent.record_id+':validation',revision=request.intent.revision,
        context=request.journal.accepted.context, action=action.as_reference(),before_state=request.journal.accepted.as_reference(),
        proposed_state=request.proposed.as_reference(),path=request.environment.path, tools=action.tools,
        environment=tuple(dict.fromkeys((request.environment.as_reference(),request.policy,applicability,implementation,*request.dependencies))),checks=checks)


def moving_occurrences(request):
    action=canonical_action(request)
    before={o.occurrence_id:o for o in request.journal.accepted.occurrences}
    after={o.occurrence_id:o for o in request.proposed.occurrences}
    return {o.occurrence_id for o in action.occurrences if o.role in {'introduced','replacement','removed'}} | {
        oid for oid in before if before[oid].placement!=after[oid].placement}


def environment_gaps(request):
    env=request.environment; action=canonical_action(request); gaps=list(env.limitations)
    categories={c.category:c for c in env.coverage}
    gaps.extend('Unassessed environment category: '+c for c in sorted(CATEGORIES-set(categories)))
    gaps.extend(c.category+': '+c.reason for c in env.coverage if c.status!='owner_declared_complete')
    objects={o.object_id:o for o in env.objects}
    moving=moving_occurrences(request)
    current={o.occurrence_id:o for o in request.journal.accepted.occurrences}
    proposed={o.occurrence_id:o for o in request.proposed.occurrences}
    required={o.occurrence_id for o in current.values() if o.installation not in {'uninstalled','removed'}} | moving
    for oid in sorted(required):
        item=objects.get(oid)
        if item is None or item.category!='product': gaps.append('Missing relevant product geometry: '+oid); continue
        if item.source!=request.journal.plan.scene: gaps.append('Product geometry source differs from current canonical scene: '+oid)
        if item.disposition in {'excluded','unavailable'}:
            # Installed products cannot disappear via a generic exclusion note.
            gaps.append('Relevant product excluded/unavailable: '+oid); continue
        if (item.disposition=='moving') != (oid in moving): gaps.append('Product moving/obstacle role mismatch: '+oid)
        expected=proposed[oid].placement if oid in moving else current[oid].placement
        if expected is None or item.placement!=expected: gaps.append('Missing/stale state placement: '+oid)
    for item in env.objects:
        if item.category=='product' and item.object_id not in current: gaps.append('Unknown physical occurrence: '+item.object_id)
        if item.disposition=='unavailable': gaps.append('Unavailable '+item.category+' geometry: '+item.object_id)
        if item.placement and item.placement.parent_frame_id!=request.journal.plan.orientation.parent_frame_id:
            gaps.append('Environment placement lacks an explicit common-world transform: '+item.object_id)
    if action.tools and request.tool_selection is None: gaps.append('Canonical tooling package lacks an explicit physical device selection')
    for tool in request.selected_devices:
        if not tool.geometry or any(not any(o.category=='tool_attachment' and o.source==tool.as_reference() and o.geometry==geometry and o.disposition=='included'
                for o in env.objects) for geometry in tool.geometry):
            gaps.append('Missing selected physical tool/attachment geometry: '+tool.record_id)
    gaps.extend(source_findings(request))
    return tuple(dict.fromkeys(gaps))


class ExecutionResult(VersionedRecord):
    request: RecordReference
    bundle: ValidationBundle
    original_receipts: tuple[ValidationReceipt, ...]
    conditions: tuple[state.ConditionEvidence, ...]
    applicability: tuple[CheckApplicability, ...]
    environment: EnvironmentManifest
    future_obligations: tuple[RecordReference, ...]
    limitations: tuple[Text, ...]
    acceptance: Literal['state_owner_only'] = 'state_owner_only'
    physical_execution: Literal['unassessed'] = 'unassessed'


def _missing(vreq,check,reason):
    return ValidationReceipt(record_id=vreq.record_id+':'+check.check_id+':unresolved',revision='1',context=vreq.context,
        validation_request=vreq.as_reference(),check_id=check.check_id,owner_id=check.owner_id,basis=check.required_basis,
        outcome='unresolved',coverage='partial',scope=check.scope,original_artifacts=(),evidence=(),explanation=reason)


def check_state_execution(request, specialists=None):
    request=CheckExecutionRequest.model_validate(request); specialists=specialists or {}
    vreq=validation_request(request); gaps=list(environment_gaps(request))
    # Validate every supplied record before reuse; an unrelated record is not
    # silently ignored. Exact originals are returned unchanged in the bundle.
    supplied=ValidationBundle(record_id=vreq.record_id+':supplied',revision='1',context=vreq.context,
        request=vreq,receipts=request.supplied_receipts,status='partial')
    receipts={r.check_id:r for r in supplied.receipts}; originals=list(supplied.receipts)
    applicability={a.check_id:a for a in request.applicability}
    findings=[]
    for check in vreq.checks:
        applied=applicability.get(check.check_id)
        issues=[]
        if check.owner_id in {'wi_state_motion','wi_attach'} and request.environment.path is None:
            issues.append('Required state-specific motion check lacks an exact path binding')
        if applied is None: issues.append('Owner applicability and phase classification missing')
        elif applied.phase not in {'planning','both'}:
            issues.append('Canonical feasibility check cannot be deferred by execution/unresolved phase classification')
        if applied and applied.applicability=='unresolved': issues.append('Check applicability unresolved')
        if check.check_id not in receipts:
            handler=specialists.get(check.owner_id)
            if handler is None:
                receipts[check.check_id]=_missing(vreq,check,'Specialist capability not installed: '+check.owner_id)
            else:
                try:
                    receipt=ValidationReceipt.model_validate(handler(request,vreq,check))
                    ValidationBundle(record_id=vreq.record_id+':checked',revision='1',context=vreq.context,request=vreq,receipts=(receipt,),status='partial')
                    if receipt.check_id!=check.check_id: raise ValueError('Specialist returned a different requested check')
                    receipts[check.check_id]=receipt; originals.append(receipt)
                except (ValueError,NotImplementedError,TimeoutError) as exc:
                    receipts[check.check_id]=_missing(vreq,check,'Specialist unavailable/invalid: '+type(exc).__name__+': '+str(exc))
        receipt=receipts[check.check_id]
        if receipt.outcome=='not_applicable' and (applied is None or applied.applicability!='not_applicable' or not set(applied.evidence)<=set(receipt.evidence)):
            issues.append('Not-applicable receipt lacks matching owner-scoped applicability evidence')
        if applied and applied.applicability=='not_applicable' and receipt.outcome!='not_applicable':
            issues.append('Applicability declaration and specialist outcome conflict')
        for issue in issues:
            findings.append(ContractFinding(code='check_applicability',severity='blocker',message=issue,
                affected=(ScopeTarget(kind='requirement',target_id=check.check_id),)))
    for gap in gaps:
        findings.append(ContractFinding(code='environment_gap',severity='blocker',message=gap,
            affected=(ScopeTarget(kind='action',target_id=vreq.action.record_id),),evidence=(request.environment.as_reference(),)))
    ordered=tuple(receipts[c.check_id] for c in vreq.checks)
    from .base_selection import native_failure
    failed=any(native_failure(r) for r in ordered)
    complete=not findings and all(r.outcome in {'passed','not_applicable'} and r.coverage=='full_requested_scope' for r in ordered)
    bundle=ValidationBundle(record_id=vreq.record_id+':bundle',revision=request.fingerprint(),context=vreq.context,request=vreq,
        receipts=ordered,status='blocked' if failed else ('complete' if complete else 'partial'),findings=tuple(findings))
    action=canonical_action(request)
    semantics=next(s for s in request.journal.plan.semantics if s.action==action.as_reference())
    milestone_conditions=tuple(c for m in semantics.effects.milestones for c in m.conditions) if semantics.effects else ()
    conditions=(*action.preconditions,*action.completion_conditions,*milestone_conditions)
    obligations=tuple(dict.fromkeys(r for c in conditions if c.required_for in {'execution','both'} for r in c.evidence))
    return ExecutionResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request.as_reference(),bundle=bundle,
        original_receipts=tuple(originals),conditions=request.conditions,applicability=request.applicability,environment=request.environment,
        future_obligations=tuple(dict.fromkeys((*obligations,*source_obligations(request)))),limitations=tuple(gaps),physical_execution='unassessed')
