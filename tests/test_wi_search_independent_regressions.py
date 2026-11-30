"""Reproductions closed during the independent Programs 16-20 checkpoint review."""
from functools import lru_cache
from types import SimpleNamespace as N
import pytest
from work_instruction import cad_sequence_bridge as bridge, assembly_sequence_planner as search, assembly_state as state
from work_instruction import state_execution_checks as execution, state_motion_bridge as motion, start_position_planner as starts
import test_wi_search_program_samples as sample
import test_wi_state_execution_checks as execution_sample
import test_wi_state_motion_bridge as motion_sample
import test_wi_start_position_planner as start_sample


@lru_cache(maxsize=1)
def prepared():
    req=sample.request(); journal=req.journal
    introductions=sorted((a for a in journal.plan.catalogue.actions if a.kind in {'position','insert'}),key=lambda a:a.record_id)
    for i,a in enumerate(introductions):
        key=req.record_id+':attempt:0' if i==0 else 'external-'+str(i)
        journal,event=state.transition(journal,sample.source.packet(journal,a.record_id,key))
        assert event.outcome.outcome=='accepted'
    join=next(a for a in journal.plan.catalogue.actions if a.kind=='join')
    goal=next(g for g in req.goals if g.target_id==join.record_id)
    return req.validated_replace(journal=journal,goals=(goal,))


def test_16_1_physical_devices_are_distinct_from_tooling_package():
    req=sample.request(); selected=req.tool_selections[0]
    cost=next(c for c in req.costs if c.action==selected.action)
    assert cost.tools==selected.devices and cost.tools!=selected.source_packages
    bad=cost.validated_replace(tools=selected.source_packages)
    with pytest.raises(ValueError,match='physical selection'): req.validated_replace(costs=(bad,))
    device=req.tool_inventory[0]
    with pytest.raises(ValueError,match='physical asset aliases'):
        req.validated_replace(tool_inventory=(*req.tool_inventory,device.validated_replace(record_id='alias')))


def test_17_1_existing_initial_history_does_not_collide_with_search_attempts():
    req=prepared()
    result=search.search(req,sample.validate)
    assert result.incumbent and len(result.incumbent.steps)==1
    assert all(a.status=='accepted' for a in result.snapshot.attempts)


def test_17_2_initial_complete_candidate_survives_immediate_cancellation():
    req=prepared(); action=req.goals[0].target_id
    journal,event=state.transition(req.journal,sample.source.packet(req.journal,action,'previously-completed-join'))
    assert event.outcome.outcome=='accepted'
    result=search.search(req.validated_replace(journal=journal),sample.validate,cancelled=lambda:True)
    assert result.incumbent and result.incumbent.steps==() and result.score.total==0.


def test_17_3_direct_callback_cannot_drop_policy_dependencies():
    req=prepared()
    def unbound(journal,intent,proposed): return sample.source.packet(journal,intent.request.action_id,intent.request.idempotency_key)
    result=search.search(req,unbound)
    assert not result.incumbent and result.snapshot.attempts[0].status=='validation_error'
    assert 'dependencies' in result.snapshot.attempts[0].explanation


def test_17_4_owner_alternatives_are_bounded_retained_and_not_auto_adopted():
    req=sample.request().validated_replace(costs=(),alternative_routes=(bridge.AlternativeRoute(owner_id='wi_tooling',kind='tools',
        evidence=(sample.source.refs.ref('alternative-route'),)),))
    req=req.validated_replace(limits=req.limits.validated_replace(max_alternative_requests=1))
    calls=[]
    def owner(question):
        calls.append(question)
        return bridge.AlternativeResponse(record_id='owner-response',revision='1',request=question.as_reference(),status='supplied',
            alternatives=(sample.source.refs.ref('new-tool-candidate'),),evidence=(sample.source.refs.ref('new-tool-evidence'),),explanation='Requires revised canonical handoff')
    result=search.search(req,sample.validate,alternative_handler=owner)
    assert len(calls)==len(result.snapshot.alternative_attempts)==1 and result.incumbent is None
    resumed=search.search(req,sample.validate,checkpoint=result.snapshot,alternative_handler=owner)
    assert len(calls)==1 and resumed.snapshot.alternative_attempts==result.snapshot.alternative_attempts


@pytest.mark.parametrize('limit',['time','memory','cancel'])
def test_17_5_alternative_calls_obey_cooperative_limits_between_owners(limit):
    req=sample.request().validated_replace(costs=(),alternative_routes=tuple(bridge.AlternativeRoute(owner_id='owner-'+kind,kind=kind,
        evidence=(sample.source.refs.ref('route'),)) for kind in ('tools','approach','orientation')))
    ceiling=len(req.journal.model_dump_json().encode())*2+10000
    req=req.validated_replace(limits=req.limits.validated_replace(max_alternative_requests=3,max_seconds=1.,max_checkpoint_bytes=ceiling))
    calls=[]; now=[0.]; cancelled=[False]
    def owner(question):
        calls.append(question)
        if limit=='time': now[0]=2.
        if limit=='cancel': cancelled[0]=True
        return bridge.AlternativeResponse(record_id=question.record_id+':answer',revision='1',request=question.as_reference(),status='unavailable',
            alternatives=(),evidence=(),explanation='x'*(ceiling+100) if limit=='memory' else 'No alternate available')
    result=search.search(req,sample.validate,alternative_handler=owner,clock=lambda:now[0],cancelled=lambda:cancelled[0])
    assert len(calls)==1 and result.snapshot.alternative_omissions
    assert result.termination=={'time':'time_limit','memory':'memory_limit','cancel':'cancelled'}[limit]


def test_18_1_motion_members_follow_pose_changes_not_group_membership():
    action=N(record_id='a',occurrences=(N(occurrence_id='part',role='reference'),),group_ids=('unit',))
    req=N(intent=N(request=N(action_id='a')),journal=N(plan=N(catalogue=N(actions=(action,))),accepted=N(occurrences=(N(occurrence_id='part',placement='old'),))),
        proposed=N(occurrences=(N(occurrence_id='part',placement='old'),)))
    assert execution.moving_occurrences(req)==set()
    req.proposed=N(occurrences=(N(occurrence_id='part',placement='new'),))
    assert execution.moving_occurrences(req)=={'part'}


def test_18_2_product_source_must_be_current_canonical_scene():
    req=execution_sample.request()
    obj=req.environment.objects[0].validated_replace(source=sample.source.refs.ref('old-scene'))
    req=req.validated_replace(environment=req.environment.validated_replace(objects=(obj,)))
    result=execution.check_state_execution(req,execution_sample.handlers(req))
    assert result.bundle.status=='partial' and any('canonical scene' in g for g in result.limitations)


def test_18_3_required_installation_check_needs_exact_path():
    req=motion_sample.request().execution
    req=req.validated_replace(environment=req.environment.validated_replace(path=None))
    result=execution.check_state_execution(req,execution_sample.handlers(req))
    assert result.bundle.status=='partial'
    assert any('path binding' in f.message for f in result.bundle.findings)


def test_18_3_mounting_owner_uses_frozen_wi_attach_path_gate():
    from work_instruction import assembly_action_plan as actions
    raw=sample.source.request()
    definitions=tuple(d.validated_replace(checks=tuple(c.validated_replace(owner_id='wi_attach') for c in d.checks)) for d in raw.definitions)
    plan=actions.build_catalogue(raw.validated_replace(record_id='mounting-owner-regression',definitions=definitions))
    journal=state.new_journal(plan,sample.source.constraints(plan))
    req=execution_sample.request(journal)
    result=execution.check_state_execution(req,execution_sample.handlers(req))
    assert result.bundle.status=='partial' and any('path binding' in f.message for f in result.bundle.findings)


def test_18_4_unknown_workstation_frame_cannot_establish_clearance():
    req=motion_sample.request(); env=req.execution.environment
    template=env.objects[0]
    obj=template.validated_replace(record_id='unknown-frame-table',object_id='table',category='workstation',disposition='included',
        placement=template.placement.validated_replace(parent_frame_id='unresolved-external-frame'))
    exe=req.execution.validated_replace(environment=env.validated_replace(objects=(*env.objects,obj)))
    result=motion.check_installation(req.validated_replace(execution=exe),motion_sample.engine)
    assert result.receipt.outcome=='unresolved' and any('common-world transform' in s for s in result.limitations)


def test_19_1_explicitly_unsupported_motion_cannot_be_passed_by_callback():
    req=motion_sample.request(); path=req.paths.candidates[0]
    unsupported=path.segments[0].validated_replace(kind='unsupported',unsupported_description='Unsupported helical path without trajectory')
    paths=req.paths.validated_replace(candidates=(path.validated_replace(segments=(unsupported,)),))
    exe=req.execution.validated_replace(environment=req.execution.environment.validated_replace(path=paths.as_reference()))
    result=motion.check_installation(req.validated_replace(paths=paths,execution=exe),motion_sample.engine)
    assert result.receipt.outcome=='unresolved' and result.attempts[0].status=='unsupported'


def test_20_1_fixture_travel_is_not_workspace_coverage():
    req=start_sample.request()
    fixture=req.space_limits[0].validated_replace(kind='fixture_travel')
    req=req.validated_replace(space_limits=(fixture,),space_nonrequirements=())
    result=starts.generate_starts(req)
    assert result.candidates and any('workspace' in s for s in result.limitations)


def test_20_2_generation_omissions_survive_installation_handoff():
    req=start_sample.request(); req=req.validated_replace(policy=req.policy.validated_replace(max_attempts=1))
    result=starts.generate_starts(req); paths=motion.paths_from_starts(result)
    assert result.omissions and paths.candidate_omissions==result.omissions
    assert paths.generation_attempts==result.attempts and paths.limitations==result.limitations
