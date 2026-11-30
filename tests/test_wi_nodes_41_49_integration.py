"""Native dispatch checks for the sequential frozen-node audit."""
from dataclasses import replace
from types import SimpleNamespace
import pytest
from work_instruction.workflow_runtime import NativeRun


def session(tmp_path, inv, request):
    owner=inv.call.owner_id
    run=NativeRun(tmp_path/'source.step',tmp_path/'run',{'owners':{owner:{'request':request.model_dump(mode='json')}}})
    run.products.update(source=SimpleNamespace(context=inv.call.context),sources=inv.call.instruction.inputs.sources,
                        settings=inv.call.settings)
    return run


def test_node41_runtime_preserves_site_evidence_and_rejects_old_invocation(tmp_path):
    import test_wi_workplace_context as sample
    inv=sample.invocation(tmp_path)
    request=sample.projection(inv)
    run=session(tmp_path,inv,request)
    binding=run.context_binding('workplace_context')
    result=binding.run(inv).result
    assert result.context_ready
    assert run.products['workplace_context'].request==request
    later=replace(inv,call=inv.call.validated_replace(record_id='later-site-call'))
    with pytest.raises(ValueError,match='invocation'):
        binding.run(later)
    assert 'workplace_context' not in run.products


def test_node41_expired_site_evidence_never_becomes_ready(tmp_path):
    from datetime import timedelta
    import test_wi_workplace_context as sample
    inv=sample.invocation(tmp_path)
    request=sample.projection(inv).validated_replace(as_of=sample.DATE+timedelta(days=60))
    run=session(tmp_path,inv,request)
    response=run.context_binding('workplace_context').run(inv).result
    assert not response.context_ready
    assert any(f.code=='expired_evidence' for f in response.findings)


def test_node42_runtime_keeps_exact_operation_site_and_state(tmp_path):
    import test_wi_handling_fixture_context as sample
    inv,request=sample.workflow_case(tmp_path)
    run=session(tmp_path,inv,request)
    response=run.context_binding('handling_context').run(inv).result
    native=run.products['handling_context']
    assert native.request==request and response.context_ready
    assert native.request.task.before_state==request.task.before_state
    assert native.suitability=='not_assessed'
    dependencies=[d for d in inv.call.dependencies if d.owner_id!='ops_context']
    changed=replace(inv,call=inv.call.validated_replace(dependencies=dependencies))
    run.inputs['owners']['handling_context']['request']=request.validated_replace(invocation=changed.call.as_reference()).model_dump(mode='json')
    with pytest.raises(ValueError):run.context_binding('handling_context').run(changed)
    assert 'handling_context' not in run.products


def test_node42_actual_tooling_handoff_preserves_candidates_and_rejects_promotion():
    import test_wi_joining_tooling_requirements as sample
    import joining_tooling_requirements as tooling
    import handling_fixture_context as handling
    from work_instruction.handling_tooling_bridge import consume_tooling
    source=sample.request()
    result=tooling.suggest_tools(source)
    combo=source.combinations[0]
    selection=handling.ToolSelection(record_id='selection',revision='1',task=sample.ref('task'),
        tool=combo.tool.as_reference(),adapters=tuple(a.as_reference() for a in combo.adapters),
        status='candidate',selection_scope='Original owner candidate only',evidence=(result.as_reference(),))
    supplied=SimpleNamespace(context=source.context,selections=(selection,),devices=(combo.tool,*combo.adapters),
        task=SimpleNamespace(load=SimpleNamespace(occurrence_ids=source.jobs[0].occurrence_ids)))
    handoff=consume_tooling(supplied,result,source)
    assert handoff.result==result and handoff.consumer==handling.BUBBLE_NAME
    supplied.selections=(selection.validated_replace(status='selected'),)
    with pytest.raises(ValueError,match='Candidate'):consume_tooling(supplied,result,source)
    with pytest.raises(ValueError,match='Stale'):
        consume_tooling(supplied,result,source.validated_replace(revision='2'))


@pytest.mark.parametrize('reviewed',[True,False])
def test_node43_runtime_preserves_rule_review_and_source_scope(tmp_path,reviewed):
    import test_wi_safety_rule_registry as sample
    inv,request=sample.workflow_case(tmp_path)
    if not reviewed:request=request.validated_replace(reviews=[])
    run=session(tmp_path,inv,request)
    response=run.context_binding('safety_sources').run(inv).result
    assert response.context_ready==reviewed
    assert run.products['safety_sources'].request==request
    assert run.products['safety_sources'].applicability_evaluation=='not_performed'


@pytest.mark.parametrize('phase,verified,ready',[('planning',True,True),('planning',False,False),('execution',False,True)])
def test_node44_runtime_retains_control_requirements_and_assessments(tmp_path,phase,verified,ready):
    import test_wi_safety_applicability as sample
    inv,request=sample.workflow_case(tmp_path,phase=phase,verified=verified)
    run=session(tmp_path,inv,request)
    response=run.context_binding('cad_osha').run(inv).result
    result=run.products['cad_osha']
    assert response.context_ready==ready
    assert response.requirements==tuple(c.requirement for c in result.controls)
    assert response.requirement_assessments[0].outcome==('satisfied' if verified else 'unresolved')
    assert result.live_execution_authorization=='not_granted'
    assert result.request==request


@pytest.fixture(scope='module')
def connection_case(tmp_path_factory):
    import test_wi_assembly_interfaces as sample
    from work_instruction import assembly_interfaces as owner
    prepared=sample.prepared(tmp_path_factory.mktemp('audit-connections'))
    return prepared,owner.query_connections(prepared.request)


@pytest.mark.parametrize('consumer',['wi_cad_entry','wi_proposals','wi_joint_rules','wi_reviewed_joining',
                                   'wi_geometry_actions','wi_independent'])
def test_node45_each_native_consumer_receives_current_correlated_evidence(tmp_path,connection_case,consumer,monkeypatch):
    from work_instruction import assembly_joining_proposals as joining
    prepared,result=connection_case
    run=NativeRun(tmp_path/'source.step',tmp_path/'run')
    run.products['wi_interfaces']=result
    def forbidden(*args,**kwargs):raise AssertionError('Connection retrieval must not generate joining recursively')
    monkeypatch.setattr(joining,'propose_joining',forbidden)
    actual=run.connection_evidence(consumer)
    assert actual==result
    assert tuple(a.query for a in actual.answers)==prepared.request.queries
    assert (run.directory/('connections-for-'+consumer+'.json')).is_file()


def test_node45_explicit_query_rejects_changed_assembly(tmp_path,connection_case):
    prepared,result=connection_case
    run=NativeRun(tmp_path/'source.step',tmp_path/'run')
    run.products.update(source=SimpleNamespace(context=prepared.request.context),sources=prepared.scene.result.model.inputs.sources)
    actual=run.connection_evidence('wi_proposals',prepared.request)
    assert actual==result
    run.products['source']=SimpleNamespace(context=prepared.request.context.validated_replace(assembly_revision='changed'))
    with pytest.raises(ValueError):run.connection_evidence('wi_proposals',prepared.request)


def owner_session(tmp_path,owner,request):
    data=request.model_dump(mode='json')
    data.pop('connections',None)
    run=NativeRun(tmp_path/'source.step',tmp_path/'run',{'owners':{owner:{'request':data}}})
    run.products.update(source=SimpleNamespace(context=request.context),sources=request.context.sources,
        settings=request.connections.request.settings,wi_interfaces=request.connections,
        parse=request.connections.request.scene.request.matching.request.bom)
    return run


def test_node46_runtime_uses_native_connection_and_bom_without_promoting_proposals(tmp_path,connection_case):
    import test_wi_assembly_joining_proposals as sample
    from work_instruction.workflow_runtime import BY_ID
    request=sample.request_from(connection_case[1])
    run=owner_session(tmp_path,'wi_proposals',request)
    run.invoke(BY_ID['wi_proposals'])
    assert 'wi_proposals' in run.products,run.stages
    result=run.products['wi_proposals']
    assert result.request.connections==request.connections
    assert result.request.bom==request.bom
    assert all(p.selected_method is None and not p.engineering_validated for p in result.proposals)


def test_node47_runtime_keeps_calculation_inputs_proposals_and_missing_capabilities(tmp_path):
    import test_wi_joining_engineering_calculations as sample
    from work_instruction.workflow_runtime import BY_ID
    request=sample.prepared_request()
    run=owner_session(tmp_path,'joining_calculations',request)
    run.products['wi_proposals']=request.proposals
    run.inputs['owners']['joining_calculations']['request'].pop('proposals')
    run.invoke(BY_ID['joining_calculations'])
    assert 'joining_calculations' in run.products,run.stages
    result=run.products['joining_calculations']
    assert result.request.jobs==request.jobs
    assert result.request.proposals==request.proposals
    assert result.request.settings==request.settings
    unsupported=request.jobs[0].validated_replace(selected_method='welding',
        case=request.jobs[0].case.validated_replace(method='welding_current_from_geometry/1'))
    changed=request.validated_replace(jobs=(unsupported,))
    run.inputs['owners']['joining_calculations']['request']=changed.model_dump(mode='json')
    run.invoke(BY_ID['joining_calculations'])
    item=run.products['joining_calculations'].results[0]
    assert item.status=='unsupported' and not item.assessment.values


def test_node48_runtime_calculation_handoff_and_scoped_alternatives(tmp_path):
    import test_wi_joining_tooling_requirements as sample
    from work_instruction.workflow_runtime import BY_ID
    from work_instruction.cad_sequence_bridge import AlternativeRequest
    request=sample.request(calculations=True)
    run=owner_session(tmp_path,'joining_tooling',request)
    run.products['joining_calculations']=request.calculations.result
    run.inputs['owners']['joining_tooling']['request'].pop('calculations')
    run.invoke(BY_ID['joining_tooling'])
    assert 'joining_tooling' in run.products,run.stages
    assert run.products['joining_tooling'].request.calculations==request.calculations
    run.inputs['search']={'alternatives':{'joining_tooling':{'inputs':{'request':request.model_dump(mode='json')}}}}
    scope=request.jobs[0].access_scope
    question=AlternativeRequest(record_id='alternatives',revision='1',owner_id='joining_tooling',kind='tools',
        action=scope.action,before_state=scope.state,reason='Owner reported unresolved access',evidence=(request.as_reference(),))
    response=run.alternative_handler(question)
    assert response.status=='supplied' and response.alternatives==(request.combinations[0].as_reference(),)
    with pytest.raises(ValueError,match='action/state'):
        run.alternative_handler(question.validated_replace(before_state=sample.ref('different-state')))


@pytest.mark.parametrize('passed',[False,True])
def test_node48_execution_feedback_retains_whole_bundle_and_never_invents_access(passed,tmp_path):
    import test_wi_joining_tooling_requirements as sample
    import test_wi_state_execution_checks as execution
    from work_instruction.tooling_execution_bridge import access_feedback
    req=execution.request()
    before=req.journal.accepted
    result=execution.checks.check_state_execution(req,specialists=execution.handlers(req)) if passed else execution.checks.check_state_execution(req)
    tools=sample.request()
    access=sample.assessment(tools).candidates[0].access_request
    access=access.validated_replace(scope=access.scope.validated_replace(
        action=result.bundle.request.action,state=result.bundle.request.before_state))
    feedback=access_feedback(access,req,result,tools.combinations[0])
    assert feedback.status=='unknown' and feedback.coverage=='partial'
    assert result.bundle.as_reference() in feedback.evidence and result.as_reference() in feedback.evidence
    assert req.journal.accepted==before
    from work_instruction.cad_sequence_bridge import AlternativeRequest
    import json
    scoped=sample.update(tools,jobs=(tools.jobs[0].validated_replace(access_scope=access.scope),))
    run=owner_session(tmp_path,'joining_tooling',scoped)
    run.capture_execution(req,result)
    run.inputs['search']={'alternatives':{'joining_tooling':{'inputs':{'request':scoped.model_dump(mode='json')}}}}
    question=AlternativeRequest(record_id='execution-tools',revision='1',owner_id='joining_tooling',kind='tools',
        action=access.scope.action,before_state=access.scope.state,reason='Check alternatives with original execution',evidence=(result.as_reference(),))
    response=run.alternative_handler(question)
    assert response.status in {'supplied','unresolved'}
    stored=json.loads(next(run.directory.glob('alternatives-*.json')).read_text())
    assert stored['request']['feedback'][0]['status']=='unknown'
    assert result.bundle.as_reference().model_dump(mode='json') in stored['request']['feedback'][0]['evidence']
    with pytest.raises(ValueError):
        access_feedback(access.validated_replace(scope=access.scope.validated_replace(state=sample.ref('stale'))),req,result,tools.combinations[0])


def test_node48_search_observer_receives_complete_uncommitted_execution():
    import test_wi_state_execution_checks as execution
    from work_instruction.cad_sequence_bridge import ValidationAdapter
    request=execution.sample.request()
    observed=[]
    adapter=ValidationAdapter(request,lambda journal,intent,proposed:execution.request(journal,intent,proposed),
        execution_observer=lambda req,result:observed.append((req,result)))
    journal=request.journal
    intent=execution.sample.source.intent(journal)
    proposed=execution.state.propose(journal.plan,journal.accepted,intent)
    packet=adapter(journal,intent,proposed)
    assert len(observed)==1
    req,result=observed[0]
    assert result.bundle==packet.validation and result.request==req.as_reference()
    assert journal.accepted==request.journal.accepted


def test_node48_proposals_reach_tooling_as_incomplete_drafts(tmp_path):
    import test_wi_joining_tooling_requirements as sample
    import test_wi_assembly_joining_proposals as proposals
    from work_instruction.workflow_runtime import BY_ID
    from work_instruction.joining_draft_bridge import DraftJoiningInput,DraftScope
    request=sample.request()
    source=proposals.joining.propose_joining(proposals.request_from(request.connections))
    p=source.proposals[0]
    draft=DraftJoiningInput(record_id='draft-scopes',revision='1',proposals=source.as_reference(),
        scopes=(DraftScope(proposal=p.as_reference(),joint_id='explicit-draft-joint',
            hypothesis=p.hypotheses[0].as_reference() if p.hypotheses else None),))
    run=owner_session(tmp_path,'joining_tooling',request)
    run.products['wi_proposals']=source
    run.inputs['joining_drafts']=draft.model_dump(mode='json')
    run.inputs['owners']['joining_tooling']['request'].pop('jobs')
    run.invoke(BY_ID['joining_tooling'])
    assert 'joining_tooling' in run.products,run.stages
    result=run.products['joining_tooling']
    assert result.request.jobs[0].method_status in {'proposed','unresolved'}
    assert result.jobs[0].information_requests and not result.jobs[0].reviewed_selection


def test_node49_runtime_preserves_calculation_tooling_and_validator_findings(tmp_path):
    import test_wi_assembly_joint_rules as sample
    from work_instruction.workflow_runtime import BY_ID
    request=sample.request(calculations=True)
    run=owner_session(tmp_path,'wi_joint_rules',request)
    run.products.update(joining_calculations=request.calculations.result,joining_tooling=request.tooling.result)
    data=run.inputs['owners']['wi_joint_rules']['request']
    data.pop('calculations');data.pop('tooling')
    run.invoke(BY_ID['wi_joint_rules'])
    assert 'wi_joint_rules' in run.products,run.stages
    result=run.products['wi_joint_rules']
    assert result.request.calculations==request.calculations
    assert result.request.tooling==request.tooling
    assert result==sample.rules.validate_joining(request)


def test_node49_proposal_drafts_remain_incomplete_and_stale_scopes_reject(tmp_path):
    import test_wi_assembly_joint_rules as sample
    import test_wi_assembly_joining_proposals as proposals
    from work_instruction.workflow_runtime import BY_ID
    from work_instruction.joining_draft_bridge import DraftJoiningInput,DraftScope
    request=sample.request(tool=False)
    source=proposals.joining.propose_joining(proposals.request_from(request.connections))
    draft=DraftJoiningInput(record_id='draft-validation',revision='1',proposals=source.as_reference(),
        scopes=(DraftScope(proposal=source.proposals[0].as_reference(),joint_id='explicit-draft'),))
    run=owner_session(tmp_path,'wi_joint_rules',request)
    run.inputs['owners']['wi_joint_rules']['request'].pop('specifications')
    run.inputs['joining_drafts']=draft.model_dump(mode='json')
    run.products['wi_proposals']=source
    run.invoke(BY_ID['wi_joint_rules'])
    assert 'wi_joint_rules' in run.products,run.stages
    row=run.products['wi_joint_rules'].specifications[0]
    assert row.status!='complete' and not row.eligible_hardware and row.findings
    assert run.stages[-1]['status']=='needs_information'
    run.inputs['joining_drafts']['proposals']['revision']='stale'
    run.invoke(BY_ID['wi_joint_rules'])
    assert 'wi_joint_rules' not in run.products
    assert run.stages[-1]['status']=='needs_information'


def test_node49_selected_ownership_feedback_blocks_only_current_declarations(tmp_path):
    import test_wi_subassembly_planner as sample
    from work_instruction.workflow_runtime import BY_ID
    from work_instruction.joining_ownership_bridge import ownership_feedback
    req=sample.request()
    validation=req.joining.validation.request
    hardware=validation.specifications[0].hardware[0].occurrence_id
    alt=sample.alternate(req,members=(hardware,))
    req=req.validated_replace(alternatives=(alt,),evidence=(*req.evidence,*alt.evidence))
    result=sample.units.plan_subassemblies(req)
    report=ownership_feedback(result,req,validation)
    assert any(row['ownership_conflicts'] for row in report['scopes'])
    assert not report['blocking_findings']
    req=req.validated_replace(selected_scope_ids=(alt.record_id,))
    result=sample.units.plan_subassemblies(req)
    report=ownership_feedback(result,req,validation)
    assert report['blocking_findings']
    run=owner_session(tmp_path,'wi_joint_rules',validation)
    run.products.update(wi_independent=result,wi_joint_rules=req.joining.validation)
    run.products['requests']['wi_independent']=req
    run.invoke(BY_ID['wi_joint_rules'])
    assert 'wi_joint_rules' not in run.products
    assert run.stages[-1]['status']=='needs_information'
    assert (run.directory/'wi_joint_rules-ownership-feedback.json').is_file()
    import test_wi_assembly_joint_rules as rules_sample
    revised=rules_sample.update(validation,tooling=None,calculations=None,
        specifications=tuple(s.validated_replace(record_id=s.record_id+':revised',revision='2') for s in validation.specifications))
    report=ownership_feedback(result,req,revised)
    assert report['status']=='superseded_requires_new_subassembly_pass' and not report['blocking_findings']
    with pytest.raises(ValueError):ownership_feedback(result,req.validated_replace(revision='stale'),validation)
