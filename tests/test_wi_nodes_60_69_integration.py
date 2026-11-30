"""Native runtime integration; synthetic fixtures do not qualify factory execution."""
from types import SimpleNamespace
import pytest
from work_instruction.workflow_runtime import NativeRun, BY_ID


def runtime(tmp_path, owner, request):
    run=NativeRun(tmp_path/'source.step',tmp_path/'run',
        {'owners':{owner:{'request':request.model_dump(mode='json')}}})
    import test_wi_action_program_samples as source
    context=source.plan().catalogue.context
    run.products.update(settings=object(),source=SimpleNamespace(context=context),sources=context.sources)
    return run


def test_node60_current_selection_catalogue_and_rejected_refresh(tmp_path):
    import test_wi_support_prerequisite_bridge as source
    req=source.request();run=runtime(tmp_path,'wi_prereq_bridge',req)
    run.products.update(wi_selection=req.selection,wi_action_plan=req.plan)
    for field in ('selection','plan'):run.inputs['owners']['wi_prereq_bridge']['request'].pop(field)
    run.invoke(BY_ID['wi_prereq_bridge'])
    result=run.products['wi_prereq_bridge']
    assert result.request.selection==req.selection and result.request.plan==req.plan
    assert any(r.status=='unresolved' for r in result.requirements)
    run.products.update(wi_precedence=object(),wi_state=object(),constrained_plan=object(),verified_evidence=(object(),))
    run.inputs['owners']['wi_prereq_bridge']['request']['owner_sha256']='0'*64
    run.invoke(BY_ID['wi_prereq_bridge'])
    assert not {'wi_prereq_bridge','wi_precedence','wi_state','constrained_plan','verified_evidence'} & run.products.keys()


def test_node61_base_rules_reach_normalizer_and_invalidate_state(tmp_path):
    import test_wi_support_prerequisite_bridge as source
    req=source.request();run=runtime(tmp_path,'wi_prereq_bridge',req)
    run.products.update(wi_selection=req.selection,wi_action_plan=req.plan)
    run.invoke(BY_ID['wi_prereq_bridge']);run.invoke(BY_ID['wi_precedence'])
    result=run.products['wi_precedence']
    assert result.request.rules and any(r.status=='unresolved' for r in result.request.rules)
    assert run.products['constrained_plan'].constraints==result.as_reference()
    run.products['wi_state']=object()
    run.inputs['owners']['wi_precedence']={'arguments':{'plan':{'$ref':'wi_selection'}}}
    run.invoke(BY_ID['wi_precedence'])
    assert 'wi_precedence' not in run.products and 'wi_state' not in run.products


def test_node62_current_constraints_seed_state_without_accepting_actions(tmp_path):
    import test_wi_action_program_samples as source
    run=NativeRun(tmp_path/'source.step',tmp_path/'run')
    run.products.update(wi_action_plan=source.plan(),wi_precedence=source.constraints())
    run.invoke(BY_ID['wi_state'])
    journal=run.products['wi_state']
    assert not journal.events and journal.accepted==journal.initial
    assert journal.constraints==run.products['wi_precedence']
    run.inputs['owners']={'wi_state':{'arguments':{'constraints':{'$ref':'wi_action_plan'}}}}
    run.invoke(BY_ID['wi_state'])
    assert 'wi_state' not in run.products


def test_node62_checkpoint_owner_reload_and_path_rejection(tmp_path):
    import test_wi_action_program_samples as source
    from work_instruction.assembly_state import JournalStore, new_journal
    run=NativeRun(tmp_path/'source.step',tmp_path/'run',{'state_checkpoint':'journal.json'})
    plan=source.plan();constraints=source.constraints()
    journal=new_journal(plan,constraints)
    JournalStore(run.directory/'journal.json').initialize(journal)
    run.products.update(wi_action_plan=plan,wi_precedence=constraints)
    run.invoke(BY_ID['wi_state'])
    assert run.products['wi_state']==journal
    run.inputs['state_checkpoint']='../outside.json'
    run.invoke(BY_ID['wi_state'])
    assert 'wi_state' not in run.products
    assert 'inside the captured' in str(run.stages[-1])


def test_node63_start_candidates_remain_hypotheses_and_missing_axes_reported(tmp_path):
    import test_wi_start_position_planner as source
    req=source.request();run=runtime(tmp_path,'wi_start',req)
    run.products['wi_state']=source.execution_sample.request().journal
    run.products['source']=SimpleNamespace(context=req.context)
    run.products['sources']=req.context.sources
    run.invoke(BY_ID['wi_start'])
    result=run.products['wi_start']
    assert result.candidates and not result.collision_approval
    run.inputs['owners']['wi_start']['request']['approaches']=[]
    run.invoke(BY_ID['wi_start'])
    assert run.products['wi_start'].status=='missing_inputs'


def test_node64_native_motion_preserves_exact_manifest_and_missing_geometry(tmp_path):
    import test_wi_validation_programs as source
    req=source.motion_request();run=runtime(tmp_path,'wi_motion',req)
    run.invoke(BY_ID['wi_motion'])
    assert run.products['wi_motion'].assessment.receipt.outcome=='passed',run.stages
    run.inputs['owners']['wi_motion']['request']['geometry']=[]
    run.invoke(BY_ID['wi_motion'])
    assert run.products['wi_motion'].assessment.receipt.outcome=='unresolved'
    run.products['source']=SimpleNamespace(context=run.products['source'].context.validated_replace(assembly_revision='other-upload'))
    run.invoke(BY_ID['wi_motion'])
    assert 'wi_motion' not in run.products
    assert 'another uploaded assembly' in str(run.stages[-1])


def test_node65_standalone_installation_uses_shared_engine_adapter(tmp_path):
    import test_wi_validation_programs as source
    engine=source.motion_request();old=source.installation_sample.request()
    exe=old.execution.validated_replace(dependencies=(*old.execution.dependencies,source.engine.engine_revision(),
        engine.policy.as_reference(),engine.phase_plan.as_reference(),*(b.as_reference() for b in engine.geometry)))
    req=old.validated_replace(execution=exe,clearance_policy=(engine.policy.as_reference(),),engine_revision=source.engine.engine_revision())
    run=runtime(tmp_path,'wi_state_motion',req)
    run.inputs['specialists']={'wi_state_motion':{'owner':'wi_state_motion','motion_engine':{'request':engine.model_dump(mode='json')}}}
    run.invoke(BY_ID['wi_state_motion'])
    result=run.products['wi_state_motion']
    assert result.receipt.outcome=='passed',run.stages
    assert result.attempts[0].assessment.receipt==result.receipt
    run.inputs['specialists']={}
    run.invoke(BY_ID['wi_state_motion'])
    assert run.products['wi_state_motion'].receipt.outcome=='unresolved'


def test_node66_state_support_retains_endpoint_and_continuous_scope(tmp_path):
    import test_wi_validation_programs as source
    req=source.support_request(True);run=runtime(tmp_path,'wi_state_support',req)
    run.invoke(BY_ID['wi_state_support'])
    assert run.products['wi_state_support'].receipt.outcome=='passed',run.stages
    run.inputs['owners']['wi_state_support']['request']=source.support_request(False).model_dump(mode='json')
    run.invoke(BY_ID['wi_state_support'])
    assert run.products['wi_state_support'].receipt.outcome=='unresolved'


def test_node67_mounting_keeps_missing_support_explicit(tmp_path):
    import test_wi_validation_programs as source
    req=source.mounting_request();run=runtime(tmp_path,'wi_attach',req)
    run.invoke(BY_ID['wi_attach'])
    result=run.products['wi_attach']
    assert result.receipt.outcome=='unresolved' and result.selected_path is None
    assert result.attempts
    run.inputs['owners']['wi_attach']['request']['unit']['before_state']=source.ref('stale-state').model_dump(mode='json')
    run.invoke(BY_ID['wi_attach'])
    assert 'wi_attach' not in run.products


def test_node68_standalone_execution_dispatches_original_support_receipt(tmp_path):
    import test_wi_validation_programs as source
    support=source.support_request(True);req=support.execution
    run=runtime(tmp_path,'wi_execution',req)
    run.inputs['specialists']={'wi_state_support':{'owner':'wi_state_support',
        'inputs':{'request':support.model_dump(mode='json')}}}
    run.invoke(BY_ID['wi_execution'])
    result=run.products['wi_execution']
    receipt=next(r for r in result.original_receipts if r.owner_id=='wi_state_support')
    assert receipt.outcome=='passed',run.stages
    assert run.original_payloads[req.fingerprint()][0].receipt==receipt
    assert run.execution_requests[req.fingerprint()]==req
    assert run.products['requests']['wi_execution'].journal==req.journal
    module,verification,_=run.request_for(BY_ID['wi_native'])
    assert verification.execution==req
    assert verification.payloads==tuple(run.original_payloads[req.fingerprint()])
    checked=module.verify_evidence(verification)
    assert checked.status=='incomplete'  # Other required checks remain missing.
    run.inputs['specialists']={}
    run.invoke(BY_ID['wi_execution'])
    assert not run.original_payloads
    assert all(r.outcome=='unresolved' for r in run.products['wi_execution'].bundle.receipts)


def test_node69_original_verification_and_empty_cache_never_pass(tmp_path):
    import test_wi_validation_programs as source
    req=source.verification_request();run=runtime(tmp_path,'wi_native',req)
    run.products['verified_evidence']=()
    run.invoke(BY_ID['wi_native'])
    assert run.products['wi_native'].status=='verified',run.stages
    run.products['verified_evidence']=(run.products['wi_native'],)
    run.inputs['owners']['wi_native']['request']['payloads']=[]
    run.invoke(BY_ID['wi_native'])
    assert run.products['wi_native'].status=='incomplete'
    assert 'verified_evidence' not in run.products
    run.inputs['owners']={};run.products['verified_evidence']=()
    run.invoke(BY_ID['wi_native'])
    assert run.stages[-1]['native_status']=='incomplete'


def test_deferred_execution_does_not_discard_search_originals(tmp_path):
    run=NativeRun(tmp_path/'source.step',tmp_path/'run')
    run.original_payloads['current']=['original']
    run.execution_requests['current']='request'
    run.invoke(BY_ID['wi_execution'])
    assert run.original_payloads=={'current':['original']}
    assert run.execution_requests=={'current':'request'}
    assert run.stages[-1]['status']=='search_dispatch'


@pytest.mark.parametrize('owner',['wi_prereq_bridge','wi_precedence','wi_state','wi_start'])
def test_missing_upstream_removes_previous_owner_result(tmp_path,owner):
    run=NativeRun(tmp_path/'source.step',tmp_path/'run')
    run.products[owner]=object()
    run.products['requests'][owner]=object()
    run.invoke(BY_ID[owner])
    assert owner not in run.products and owner not in run.products['requests']
    assert run.stages[-1]['status']=='waiting_for_upstream'
