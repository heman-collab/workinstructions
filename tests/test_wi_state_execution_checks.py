import pytest
from work_instruction import state_execution_checks as checks, assembly_state as state
from work_instruction.assembly_contracts import ValidationReceipt
import test_wi_search_program_samples as sample


def request(journal=None,intent=None,proposed=None):
    journal=journal or sample.request().journal
    intent=intent or sample.source.intent(journal)
    proposed=proposed or state.propose(journal.plan,journal.accepted,intent)
    action=next(a for a in journal.plan.catalogue.actions if a.record_id==intent.request.action_id)
    moving={o.occurrence_id for o in action.occurrences if o.role in {'introduced','replacement','removed'}}
    objects=[]
    for old in journal.accepted.occurrences:
        if old.installation in {'uninstalled','removed'} and old.occurrence_id not in moving: continue
        pose=next(o.placement for o in proposed.occurrences if o.occurrence_id==old.occurrence_id) if old.occurrence_id in moving else old.placement
        objects.append(checks.EnvironmentObject(record_id=old.occurrence_id+':geometry',revision='1',object_id=old.occurrence_id,
            category='product',source=journal.plan.scene,disposition='moving' if old.occurrence_id in moving else 'included',
            geometry=sample.source.refs.ref(old.occurrence_id+':shape'),placement=pose,reason='Exact test state geometry',evidence=(journal.plan.scene,)))
    coverage=tuple(checks.CategoryCoverage(category=c,status='owner_declared_complete',reason='Synthetic fixture explicitly declares complete scope',
        evidence=(sample.source.refs.ref('workplace-survey'),)) for c in sorted(checks.CATEGORIES))
    manifest=checks.EnvironmentManifest(record_id='environment:'+intent.record_id,revision='1',context=journal.accepted.context,
        action=action.as_reference(),before_state=journal.accepted.as_reference(),proposed_state=proposed.as_reference(),path=None,
        objects=tuple(objects),coverage=coverage)
    canonical=next(s.checks for s in journal.plan.semantics if s.action==action.as_reference())
    return checks.CheckExecutionRequest(record_id=intent.record_id+':execution',revision='1',journal=journal,intent=intent,proposed=proposed,
        environment=manifest,policy=sample.request().validation_policy,dependencies=sample.request().validation_dependencies,
        applicability=tuple(checks.CheckApplicability(check_id=c.check_id,owner_id=c.owner_id,phase='planning',applicability='required',
            reason='Synthetic specialist planning classification',evidence=(sample.source.refs.ref('applicability'),)) for c in canonical),
        conditions=sample.source.packet(journal,intent.request.action_id,intent.request.idempotency_key).conditions,owner_sha256=checks.owner_stamp())


def passed(req,vreq,check):
    return ValidationReceipt(record_id=vreq.record_id+':receipt:'+check.check_id,revision='1',context=vreq.context,
        validation_request=vreq.as_reference(),check_id=check.check_id,owner_id=check.owner_id,basis=check.required_basis,
        outcome='passed',coverage='full_requested_scope',scope=check.scope,original_artifacts=(),
        evidence=(sample.source.refs.ref('synthetic-owner-report'),),explanation='Synthetic owner report, no physical qualification')


def handlers(req): return {a.owner_id:passed for a in req.applicability}


def test_dispatch_exact_once_and_leave_state_unchanged():
    req=request(); calls=[]
    def report(r,v,c): calls.append((v,c)); return passed(r,v,c)
    result=checks.check_state_execution(req,{a.owner_id:report for a in req.applicability})
    assert result.bundle.status=='complete' and len(calls)==len(req.applicability)
    assert result.bundle.receipts==result.original_receipts
    assert req.journal.accepted==sample.request().journal.accepted
    assert result.acceptance=='state_owner_only' and result.physical_execution=='unassessed'


def test_missing_capability_or_environment_never_passes():
    req=request()
    result=checks.check_state_execution(req)
    assert result.bundle.status=='partial' and all(r.outcome=='unresolved' for r in result.bundle.receipts)
    req=req.validated_replace(environment=req.environment.validated_replace(coverage=(),objects=()))
    result=checks.check_state_execution(req,handlers(req))
    assert result.bundle.status=='partial' and result.limitations
    assert result.original_receipts[0].outcome=='passed'  # Native result retained, aggregate limited.


def test_exact_saved_receipt_reuse_without_dispatch_and_revision_invalidation():
    req=request(); good=checks.check_state_execution(req,handlers(req))
    req=req.validated_replace(supplied_receipts=good.bundle.receipts)
    assert checks.check_state_execution(req).bundle.status=='complete'
    changed=req.validated_replace(environment=req.environment.validated_replace(revision='2'))
    with pytest.raises(ValueError,match='stale/different'): checks.check_state_execution(changed)


def test_not_applicable_needs_matching_scoped_evidence():
    req=request(); vreq=checks.validation_request(req); check=vreq.checks[0]
    receipt=passed(req,vreq,check).validated_replace(outcome='not_applicable')
    result=checks.check_state_execution(req.validated_replace(supplied_receipts=(receipt,)))
    assert result.bundle.status=='partial'
    app=req.applicability[0].validated_replace(applicability='not_applicable',evidence=receipt.evidence)
    scoped=req.validated_replace(applicability=(app,))
    receipt=receipt.validated_replace(validation_request=checks.validation_request(scoped).as_reference())
    result=checks.check_state_execution(scoped.validated_replace(supplied_receipts=(receipt,)))
    assert result.bundle.status=='complete'


def test_execution_label_cannot_bypass_canonical_feasibility():
    req=request(); req=req.validated_replace(applicability=tuple(a.validated_replace(phase='execution') for a in req.applicability))
    assert checks.check_state_execution(req,handlers(req)).bundle.status=='partial'


def test_stale_condition_and_manifest_states_reject():
    req=request()
    with pytest.raises(ValueError,match='another exact proposal'):
        req.validated_replace(environment=req.environment.validated_replace(before_state=sample.source.refs.ref('other-state')))
    with pytest.raises(ValueError,match='another proposal'):
        req.validated_replace(conditions=(req.conditions[0].validated_replace(proposed_state=sample.source.refs.ref('other-state')),))


def test_search_adapter_preserves_result_and_calls_shared_coordinator():
    from work_instruction.cad_sequence_bridge import ValidationAdapter
    req=sample.request(); adapter=ValidationAdapter(req,request,handlers(request()))
    initial=req.journal; intent=sample.source.intent(initial); proposed=state.propose(initial.plan,initial.accepted,intent)
    packet=adapter(initial,intent,proposed)
    assert packet.validation.status=='complete' and adapter.audit[0].packet==packet
    updated,event=state.transition(initial,packet)
    assert event.outcome.outcome=='accepted' and updated.accepted==proposed
