"""Sequential native runtime handoffs; original owners retain all judgments."""
from types import SimpleNamespace
from dataclasses import dataclass
import pytest
from work_instruction.workflow_runtime import NativeRun, BY_ID

@dataclass
class Package:
    result: object


def runtime(tmp_path, owner, request, base):
    connection=base.joining.validation.request.connections
    run=NativeRun(tmp_path/'source.step',tmp_path/'run',
        {'owners':{owner:{'request':request.model_dump(mode='json')}}})
    run.products.update(source=SimpleNamespace(context=base.context),sources=base.context.sources,
        settings=base.settings,wi_interfaces=connection,wi_scene=Package(base.scene),
        wi_reviewed_joining=base.joining)
    return run


def test_node51_consumer_handoff_reuses_validation_and_keeps_missing_inputs(tmp_path,monkeypatch):
    import test_wi_joining_support_bridge as sample
    from work_instruction import reviewed_joining_bridge as joining
    req=sample.request()
    run=runtime(tmp_path,'wi_support_bridge',req,req)
    parent=joining.prepare_joining_handoff(req.joining.request.validated_replace(
        record_id='catalogue-joining',consumer='Assembly action catalogue'))
    run.products['wi_reviewed_joining']=parent
    supplied=run.inputs['owners']['wi_support_bridge']['request']
    supplied.pop('joining');supplied.pop('scene')
    def forbidden(*a,**k):raise AssertionError('Consumer routing must reuse validation')
    monkeypatch.setattr(joining.validator,'validate_joining',forbidden)
    run.invoke(BY_ID['wi_support_bridge'])
    assert 'wi_support_bridge' in run.products,run.stages
    result=run.products['wi_support_bridge']
    assert result.request.joining.validation==parent.validation
    assert result.request.joining.request.consumer=='Base planning input handoff'
    assert result.request.joining.as_reference() in result.request.context.dependencies
    assert result.status=='missing_or_conflicting_inputs'
    assert {i.code for i in result.issues}>={'physical_properties','load_transfer'}
    supplied['analysis_frame_id']='missing-frame'
    run.invoke(BY_ID['wi_support_bridge'])
    assert 'wi_support_bridge' not in run.products
    assert run.stages[-1]['status']=='needs_information'


def test_node52_current_base_inputs_and_bounded_selection_retry(tmp_path):
    import test_wi_structural_base_planner as sample
    import test_wi_base_selection as selected
    req=sample.request()
    run=runtime(tmp_path,'wi_structural',req,req.inputs.request)
    run.products['wi_support_bridge']=req.inputs
    run.inputs['owners']['wi_structural']['request'].pop('inputs')
    run.invoke(BY_ID['wi_structural'])
    assert 'wi_structural' in run.products,run.stages
    original=run.products['wi_structural']
    assert original.request.inputs==req.inputs
    choice=selected.selection.select_base(selected.request())
    run.products['wi_selection']=choice
    run.inputs['base_retry']={'selection':choice.as_reference().model_dump(mode='json'),
        'attempt':choice.reevaluation[0].attempt_sha256}
    run.invoke(BY_ID['wi_structural'])
    assert 'wi_structural' in run.products,run.stages
    retry=run.products['wi_structural']
    assert retry.request.inputs==original.request.inputs
    assert choice.as_reference() in retry.request.evidence
    assert retry.request.revision!=original.request.revision
    run.invoke(BY_ID['wi_structural'])
    assert 'wi_structural' not in run.products
    assert 'already consumed' in str(run.stages[-1])


def test_node53_runtime_support_preserves_inventory_settings_and_unresolved_physics(tmp_path):
    import test_wi_base_support_planner as sample
    req=sample.request()
    run=runtime(tmp_path,'wi_base',req,req.inventory.request.inputs.request)
    run.products['wi_structural']=req.inventory
    run.inputs['owners']['wi_base']['request'].pop('inventory')
    run.invoke(BY_ID['wi_base'])
    assert 'wi_base' in run.products,run.stages
    result=run.products['wi_base']
    assert result.request.inventory==req.inventory
    assert result.request==req
    assert all(c.status=='unresolved' for c in result.candidates)
    run.inputs['owners']['wi_base']['request']['owner_sha256']='0'*64
    run.invoke(BY_ID['wi_base'])
    assert 'wi_base' not in run.products
    assert run.stages[-1]['status']=='needs_information'


def test_node54_actual_unit_feedback_is_retained_without_fabricating_base_certification(tmp_path):
    import test_wi_base_selection as sample
    import test_wi_subassembly_planner as units
    req=sample.request()
    run=runtime(tmp_path,'wi_selection',req,req.support.request.inventory.request.inputs.request)
    run.products['wi_base']=req.support
    source=units.units.plan_subassemblies(units.request())
    run.products['wi_independent']=source
    run.inputs['planning_feedback']={'wi_selection':[{'source_owner':'wi_independent',
        'source':source.as_reference().model_dump(mode='json'),'target':req.as_reference().model_dump(mode='json')}]}
    run.inputs['owners']['wi_selection']['request'].pop('support')
    run.invoke(BY_ID['wi_selection'])
    assert 'wi_selection' in run.products,run.stages
    result=run.products['wi_selection']
    assert source.as_reference() in result.request.evidence
    assert result.status=='provisional' and not result.request.feedback
    assert run.stages[-1]['status']=='needs_information'
    assert run.feedback_reports['wi_selection'][0]['source']==source.model_dump(mode='json')
    run.inputs['planning_feedback']['wi_selection'][0]['source']['revision']='stale'
    run.invoke(BY_ID['wi_selection'])
    assert 'wi_selection' not in run.products


def test_node54_native_feedback_cannot_rewrite_original_owner_bundle():
    import test_wi_base_selection as sample
    import test_wi_subassembly_planner as units
    from work_instruction.planning_feedback_bridge import consume
    req=sample.request()
    source=units.units.plan_subassemblies(units.request())
    forged,_=sample.feedback(req,req.support.request.inventory.candidates[0],'starting_group_build')
    with pytest.raises(ValueError,match='changed or invented'):
        consume('wi_selection',req,'wi_independent',source,source.as_reference(),req.as_reference(),forged)


def test_node55_runtime_preserves_optional_selected_base_and_source_tree(tmp_path):
    import test_wi_subassembly_planner as sample
    import test_wi_base_selection as bases
    req=sample.request()
    base=bases.request().support.request.inventory.request.inputs.request
    run=runtime(tmp_path,'wi_independent',req,base)
    run.products['wi_reviewed_joining']=req.joining
    run.products['source']=SimpleNamespace(context=req.joining.request.context)
    choice=bases.selection.select_base(bases.request())
    run.products['wi_selection']=choice
    data=run.inputs['owners']['wi_independent']['request']
    for key in ('scene','connections','joining','selected_base'):data.pop(key,None)
    run.invoke(BY_ID['wi_independent'])
    assert 'wi_independent' in run.products,run.stages
    result=run.products['wi_independent']
    assert result.request.selected_base==choice
    assert result.request.scene==req.scene
    assert result.request.connections==req.connections
    assert result.request.joining.validation==req.joining.validation
    assert result.candidates
    data['selected_scope_ids']=['missing-unit']
    run.invoke(BY_ID['wi_independent'])
    assert 'wi_independent' not in run.products


def test_node53_actual_state_support_dispatches_shared_static_owner(monkeypatch):
    import test_wi_validation_programs as sample
    from work_instruction import state_support_bridge as support
    req=sample.support_request(static=True)
    calls=[]
    original=support.physics.evaluate_static
    def observed(*args,**kwargs):
        calls.append(args)
        return original(*args,**kwargs)
    monkeypatch.setattr(support.physics,'evaluate_static',observed)
    result=support.check_support(req)
    assert calls
    assert calls[0][0]==req.phases[0].contact
    assert calls[0][1]==req.policy
    assert result.request==req.as_reference()


@pytest.fixture(scope='module')
def compiled_case():
    import test_wi_action_program_samples as sample
    compiled=sample.compiler.compile_subassemblies(sample.compiler_request())
    req=sample.raw_request().validated_replace(compilation=compiled)
    return sample,compiled,req,sample.actions.build_catalogue(req)


def test_node56_requirements_map_to_exact_canonical_actions(compiled_case):
    from work_instruction.unit_action_graph import graph
    sample,compiled,req,plan=compiled_case
    pending=graph(compiled)
    assert pending['status']=='awaiting_canonical_catalogue'
    result=graph(compiled,plan)
    assert result['status']=='mapped'
    assert result['requirements']==compiled.mappings
    assert {m.action for m in result['actions']}<={a.as_reference() for a in plan.catalogue.actions}
    assert result['constraints']==sample.precedence.rules_from_compilation(plan,compiled)
    with pytest.raises(ValueError):graph(compiled.validated_replace(revision='stale'),plan)


def test_node57_selected_orientation_reaches_geometry_once(tmp_path):
    import test_wi_geometry_actions as sample
    import test_wi_base_selection as bases
    req=sample.request()
    base=bases.request().support.request.inventory.request.inputs.request
    run=runtime(tmp_path,'wi_geometry_actions',req,base)
    choice=bases.selection.select_base(bases.request())
    run.products['wi_selection']=choice
    data=run.inputs['owners']['wi_geometry_actions']['request']
    data.pop('orientation');data.pop('connections')
    run.invoke(BY_ID['wi_geometry_actions'])
    assert 'wi_geometry_actions' in run.products,run.stages
    result=run.products['wi_geometry_actions']
    selected=next(c for c in choice.request.support.request.inventory.candidates if c.as_reference()==choice.selected_candidate)
    assert result.request.orientation.pose==selected.orientation
    assert choice.as_reference() in result.request.orientation.evidence
    assert result.request.connections==req.connections
    changed=result.request.orientation.model_dump(mode='json')
    changed['pose']['matrix'][3]+=10
    data['orientation']=changed
    run.invoke(BY_ID['wi_geometry_actions'])
    assert 'wi_geometry_actions' not in run.products
    assert 'differs from selected base' in str(run.stages[-1])


def test_node58_runtime_compiles_explicit_selected_units_and_publishes_graph(tmp_path,compiled_case):
    sample,compiled,_,_=compiled_case
    req=compiled.request
    base=req.units.request.joining.validation.request.connections.request.scene
    import test_wi_joining_support_bridge as bases
    run=runtime(tmp_path,'wi_loop',req,bases.request())
    selected=req.units.request.validated_replace(selected_scope_ids=req.selected_scope_ids)
    units=sample.compiler.units.plan_subassemblies(selected)
    run.products['wi_independent']=units
    data=run.inputs['owners']['wi_loop']['request']
    data.pop('units');data.pop('selected_scope_ids')
    run.invoke(BY_ID['wi_loop'])
    assert 'wi_loop' in run.products,run.stages
    result=run.products['wi_loop']
    assert result.request.units==units
    assert result.request.selected_scope_ids==selected.selected_scope_ids
    assert result.fragments and result.mappings
    assert run.products['wi_independent_graph']['status']=='awaiting_canonical_catalogue'
    data['selected_scope_ids']=['missing']
    run.invoke(BY_ID['wi_loop'])
    assert 'wi_loop' not in run.products


def test_node59_runtime_catalogue_constraints_and_exact_state_alternatives(tmp_path):
    import test_wi_action_program_samples as sample
    import test_wi_joining_support_bridge as bases
    from work_instruction.cad_sequence_bridge import AlternativeRequest
    req=sample.request()
    run=runtime(tmp_path,'wi_action_plan',req,bases.request())
    run.products.update(wi_geometry_actions=req.geometry,wi_reviewed_joining=req.joining)
    run.inputs['owners']['wi_action_plan']['request'].pop('geometry')
    run.inputs['owners']['wi_action_plan']['request'].pop('joining')
    run.invoke(BY_ID['wi_action_plan'])
    assert 'wi_action_plan' in run.products,run.stages
    plan=run.products['wi_action_plan']
    assert plan.catalogue==sample.plan().catalogue
    run.invoke(BY_ID['wi_precedence'])
    assert 'constrained_plan' in run.products,run.stages
    assert run.products['constrained_plan'].plan==plan
    journal=sample.state.new_journal(plan,run.products['wi_precedence'])
    run.products['wi_state']=journal
    run.inputs['search']={'alternatives':{'wi_action_plan':{
        'inputs':{'request':req.model_dump(mode='json')},'candidate_path':'catalogue.actions'}}}
    question=AlternativeRequest(record_id='action-alternatives',revision='1',owner_id='wi_action_plan',kind='approach',
        action=plan.catalogue.actions[0].as_reference(),before_state=journal.accepted.as_reference(),
        reason='Request scoped canonical alternatives',evidence=(plan.as_reference(),))
    answer=run.alternative_handler(question)
    assert answer.status=='supplied' and answer.alternatives
    with pytest.raises(ValueError,match='current catalogue and state'):
        run.alternative_handler(question.validated_replace(before_state=sample.refs.ref('stale-state')))


def test_node59_diagnostic_mapping_routes_through_existing_owner(tmp_path,monkeypatch):
    import test_wi_cad_sequence_proposal as sample
    request,catalogue,proposal,mapping=sample.mapping_case(monkeypatch)
    run=NativeRun(tmp_path/'source.step',tmp_path/'run')
    # The proposal suite supplies a source-bound shared catalogue and explicit
    # owner mapping; this transport check does not claim a validated sequence.
    run.products.update(wi_auto=proposal,wi_action_plan=SimpleNamespace(catalogue=catalogue))
    run.products['requests']['wi_auto']=request
    handoff=run.forward_diagnostic_mapping(mapping)
    assert handoff==sample.proposal.map_to_catalogue(proposal,request,catalogue,mapping)
    assert not handoff.release_authorized
    assert handoff.required_gates==('wi_state','wi_execution','wi_sequence','wi_review')
    with pytest.raises(ValueError):
        run.forward_diagnostic_mapping(mapping.validated_replace(proposal=sample.samples.ref('stale')))
    assert 'diagnostic_handoff' not in run.products


def test_node54_base_refresh_invalidates_old_dependent_actions(tmp_path):
    import test_wi_base_selection as sample
    req=sample.request()
    run=runtime(tmp_path,'wi_selection',req,req.support.request.inventory.request.inputs.request)
    run.products.update(wi_base=req.support,wi_action_plan=object(),wi_state=object(),wi_loop=object())
    run.invoke(BY_ID['wi_selection'])
    assert 'wi_selection' in run.products,run.stages
    assert not {'wi_action_plan','wi_state','wi_loop'} & run.products.keys()


def test_node54_pending_feedback_blocks_coordinator_readiness(tmp_path):
    from work_instruction.workflow_bindings import CadBindings
    from work_instruction.assembly_contracts import VersionedRecord
    import test_wi_joining_support_bridge as sample
    req=sample.request()
    run=runtime(tmp_path,'wi_support_bridge',req,req)
    class StageReport(VersionedRecord):
        status: str
    # A controlled stage-owner double isolates the coordinator readiness gate;
    # this record is not registered or represented as a native selection result.
    run.products['wi_selection']=StageReport(record_id='stage-double',revision='1',status='selected_under_stated_conditions')
    run.feedback_reports['wi_selection']=[{'status':'needs_scoped_native_check'}]
    ref=VersionedRecord(record_id='base-call',revision='1').as_reference()
    call=SimpleNamespace(record_id='base-call',stage_id='base',owner_id='wi_base',
        context=req.context,as_reference=lambda:ref)
    response=CadBindings(run,None).run(SimpleNamespace(call=call))
    assert response.result.outcome=='needs_information'


@pytest.fixture(scope='module')
def downstream_sources():
    import test_wi_validation_programs as sample
    import test_wi_action_program_samples as actions
    import test_wi_search_program_samples as search
    support=sample.support.check_support(sample.support_request(static=True))
    mount=sample.mounting.check_mounting(sample.mounting_request(),sample.unit_engine,sample.unit_support)
    execution=sample.execution.check_state_execution(sample.execution_sample.request())
    coverage=sample.coverage.validate_plan(sample.coverage_request())
    outcome,_=search.bridge.run_search(search.request(),cancelled=lambda:True)
    return {'wi_state_support':support,'wi_attach':mount,'wi_execution':execution,
        'wi_state':actions.journal(),'wi_review':coverage,'wi_search_bridge':outcome}


@pytest.mark.parametrize('target,source_id', [('wi_selection','wi_state_support'),('wi_selection','wi_review'),
    ('wi_independent','wi_state_support'),('wi_independent','wi_attach'),
    ('wi_independent','wi_execution'),('wi_independent','wi_state'),
    ('wi_selection','wi_search_bridge'),('wi_independent','wi_search_bridge')])
def test_nodes54_55_original_downstream_reports_keep_scope_and_missing_checks(target,source_id,downstream_sources):
    import test_wi_base_selection as bases
    import test_wi_subassembly_planner as units
    from work_instruction.planning_feedback_bridge import consume
    req=bases.request() if target=='wi_selection' else units.request()
    source=downstream_sources[source_id]
    updated,report=consume(target,req,source_id,source,source.as_reference(),req.as_reference())
    assert source.as_reference() in updated.evidence
    assert report['source']==source.model_dump(mode='json')
    assert report['status']=='needs_scoped_native_check'
    assert updated.feedback==req.feedback
    with pytest.raises(ValueError,match='Stale feedback target'):
        consume(target,req,source_id,source,source.as_reference(),req.as_reference().validated_replace(revision='stale'))


def test_node55_handling_from_another_source_cannot_certify_a_unit():
    import test_wi_handling_fixture_context as handling
    import test_wi_subassembly_planner as units
    from work_instruction.planning_feedback_bridge import consume
    source=handling.hc.normalize_handling_context(handling.request())
    req=units.request()
    with pytest.raises(ValueError):
        consume('wi_independent',req,'handling_context',source,source.as_reference(),req.as_reference())


def test_native_editor_exposes_recipe_schema_and_rejects_unknown_feedback_routes(tmp_path):
    from work_instruction.workflow_runtime import schemas
    assert schemas()['wi_reviewed_joining']['authored_recipe_input_schema']['title']=='RecipeHandoff'
    with pytest.raises(ValueError,match='feedback target'):
        NativeRun(tmp_path/'a.step',tmp_path/'run',{'planning_feedback':{'unknown':[]}})


def test_node52_retry_rejects_budget_increase_and_unknown_attempt():
    import test_wi_base_selection as sample
    from work_instruction.base_candidate_retry import bind_retry
    selected=sample.selection.select_base(sample.request())
    req=selected.request.support.request.inventory.request
    attempt=selected.reevaluation[0].attempt_sha256
    with pytest.raises(ValueError,match='budget'):
        bind_retry(req.validated_replace(policy=req.policy.validated_replace(max_candidates=req.policy.max_candidates+1)),
            selected,selected.request,attempt)
    with pytest.raises(ValueError,match='exhausted'):
        bind_retry(req,selected,selected.request,'0'*64)


def test_node55_exact_scoped_native_feedback_is_forwarded_without_relabeling():
    import test_wi_subassembly_planner as sample
    from work_instruction.planning_feedback_bridge import consume
    req=sample.request()
    unit=sample.units.plan_subassemblies(req).candidates[0]
    # Original typed owner-feedback fixture; this tests the transport contract,
    # not actual physical support qualification.
    original=sample.native_feedback(req,unit.target,'intermediate_support')
    updated,report=consume('wi_independent',req,'wi_state_support',original,
        original.as_reference(),req.as_reference(),original)
    assert updated.feedback==(original,)
    assert updated.feedback[0].validation==original.validation
    assert report['status']=='native_bundle_forwarded'
