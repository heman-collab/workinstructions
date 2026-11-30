"""Programs 21-25 regression fixtures; synthetic evidence is never qualification."""
from functools import lru_cache
from hashlib import sha256
import json
import pytest
from work_instruction import assembly_motion_validator as engine, native_validation_evidence as native
from work_instruction import assembly_plan_validation as coverage, state_support_bridge as support
from work_instruction import state_attachment_motion as mounting, state_motion_bridge as installation
from work_instruction import state_execution_checks as execution, assembly_state as state
from work_instruction.assembly_contracts import (OccurrencePose, MotionSegment, MotionRequest, CandidatePlan, CandidateStep, ScopeTarget, VersionedRecord, OccurrenceState, RequiredCheck)
from work_instruction.cad_sequence_bridge import SearchGoal, ToolSelection
import test_wi_state_motion_bridge as installation_sample
import test_wi_state_execution_checks as execution_sample
import test_wi_action_program_samples as source
import test_wi_base_support_planner as statics

ref = source.refs.ref


def original(exe, receipt=None):
    v = execution.validation_request(exe)
    c = v.checks[0]
    r = receipt or execution_sample.passed(exe,v,c)
    body = json.dumps({'receipt':r.model_dump(mode='json')})
    return native.OriginalPayload(record_id=r.record_id+':payload', revision='1', receipt=r, method=ref('method'),
        payload_utf8=body, payload_sha256=sha256(body.encode()).hexdigest(), dependencies=tuple(dict.fromkeys((*v.environment,ref('method')))),
        tested_segments=c.scope.path_segments, tested_phases=c.scope.phases, geometry_basis=c.scope.geometry_basis,
        clearance_basis=(exe.policy,), applicability_evidence=(), limitations=())


def verification_request(exe=None):
    exe = exe or execution_sample.request()
    if ref('method') not in exe.dependencies: exe=exe.validated_replace(dependencies=(*exe.dependencies,ref('method')))
    return native.VerificationRequest(record_id='verify:'+exe.record_id,revision='1',execution=exe,payloads=(original(exe),),owner_sha256=native.owner_stamp())


@lru_cache(maxsize=1)
def motion_request():
    install = installation_sample.request()
    exe = install.execution
    path = install.paths.candidates[0]
    policy = engine.ClearancePolicy(record_id='box-clearance',revision='1',clearance_mm=0.,numerical_tolerance_mm=0.,
        basis='nominal_only',evidence=(ref('qualified-clearance'),))
    boxes = tuple(engine.BoxGeometry(record_id=o.object_id+':box',revision='1',object_id=o.object_id,
        source=o.as_reference(),geometry=o.geometry,representation='exact_box',lower_mm=(-.5,-.5,-.5),upper_mm=(.5,.5,.5),
        placement=o.placement,accuracy_mm=0.,manufacturing_mm=0.,pose_uncertainty_mm=0.,qualification=(ref('qualified-box'),)) for o in exe.environment.objects)
    phases=engine.PhasePlan(record_id='box-phases',revision='1',segment_phases=tuple((s.segment_id,p) for s in path.segments for p in execution.validation_request(exe).checks[0].scope.phases),evidence=(ref('phase-map'),))
    exe = exe.validated_replace(dependencies=(*exe.dependencies,engine.engine_revision(),policy.as_reference(),phases.as_reference(),*(b.as_reference() for b in boxes)))
    install = install.validated_replace(execution=exe,clearance_policy=(policy.as_reference(),),engine_revision=engine.engine_revision())
    motion = installation.build_motion(install,path)
    return engine.EngineRequest(record_id='box-engine',revision='1',motion=motion,validation=execution.validation_request(exe),
        environment=exe.environment,paths=install.paths,check_id=install.check_id,geometry=boxes,obstacle_bindings=motion.obstacles,policy=policy,phase_plan=phases,max_pairs=100,owner_sha256=engine.owner_stamp())


def test_continuous_sweep_finds_midpath_collision_and_clear_separation():
    a=((0.,0.,0.),(1.,1.,1.)); b=((5.,0.,0.),(6.,1.,1.))
    assert engine.swept_interval(a,b,(10.,0.,0.),0.) == (.4,.6)
    assert engine.swept_interval(a,b,(0.,10.,0.),0.) is None
    assert engine.swept_interval(a,b,(-10.,0.,0.),0.) is None
    assert engine.swept_interval(a,b,(4.,0.,0.),0.) == (1.,1.)


def test_engine_exact_clear_request_and_missing_moving_geometry():
    req=motion_request()
    result=engine.evaluate_motion(req)
    assert result.assessment.receipt.outcome=='passed', result.limitations
    missing=engine.evaluate_motion(req.validated_replace(geometry=()))
    assert missing.assessment.receipt.outcome=='unresolved' and missing.unassessed_segments


def test_engine_manifest_revision_and_source_geometry_are_exact():
    req=motion_request(); box=req.geometry[0]
    with pytest.raises(ValueError,match='source/pose'):
        req.validated_replace(geometry=(box.validated_replace(geometry=ref('other-shape')),))
    with pytest.raises(ValueError,match='proposal/path'):
        req.validated_replace(environment=req.environment.validated_replace(revision='2'))


def test_rotational_trajectory_remains_explicitly_unassessed():
    req=motion_request(); s=req.motion.segments[0]
    m=req.motion.validated_replace(segments=(s.validated_replace(kind='rotation',trajectory=ref('rotation-trajectory')),))
    path=req.paths.candidates[0].validated_replace(segments=m.segments)
    paths=req.paths.validated_replace(candidates=(path,))
    env=req.environment.validated_replace(path=paths.as_reference())
    v=req.validation.validated_replace(path=paths.as_reference(),environment=tuple(env.as_reference() if r==req.environment.as_reference() else r for r in req.validation.environment))
    result=engine.evaluate_motion(req.validated_replace(motion=m,paths=paths,environment=env,validation=v))
    assert result.assessment.receipt.outcome=='unresolved' and result.unassessed_segments


def test_numerical_tolerance_is_separate_from_physical_clearance():
    req=motion_request()
    assert req.policy.numerical_tolerance_mm==0. and req.policy.basis=='nominal_only'
    box=req.geometry[0]
    with pytest.raises(ValueError): box.validated_replace(accuracy_mm=-1.)
    with pytest.raises(ValueError): req.policy.validated_replace(clearance_mm=float('nan'))


def test_original_payload_hash_and_unchanged_receipt_are_required():
    p=original(execution_sample.request())
    with pytest.raises(ValueError,match='hash mismatch'): p.validated_replace(payload_utf8=p.payload_utf8+' ')
    body='{"unrelated":true}'
    with pytest.raises(ValueError,match='unchanged receipt'): p.validated_replace(payload_utf8=body,payload_sha256=sha256(body.encode()).hexdigest())


def test_verification_reuses_originals_without_specialist_dispatch(monkeypatch):
    req=verification_request()
    def forbidden(*a,**k): raise AssertionError('No physics redispatch')
    monkeypatch.setattr(support.physics,'evaluate_static',forbidden)
    monkeypatch.setattr(engine,'evaluate_motion',forbidden)
    result=native.verify_evidence(req)
    assert result.status=='verified', result.findings
    assert result.bundle.receipts==(req.payloads[0].receipt,)
    assert native.reload_verification(result.model_dump_json(),req)==result


@pytest.mark.parametrize('change',[{'tested_phases':()},{'dependencies':()},{'clearance_basis':()},{'limitations':('Unassessed fixture',)}])
def test_missing_native_scope_metadata_never_promotes_pass(change):
    req=verification_request(); p=req.payloads[0].validated_replace(**change)
    result=native.verify_evidence(req.validated_replace(payloads=(p,)))
    assert result.status=='incomplete' and result.originals[0].receipt.outcome=='passed'


def test_failed_partial_and_not_applicable_native_outcomes_are_preserved():
    req=verification_request(); exe=req.execution
    for outcome,coverage_kind in [('failed','full_requested_scope'),('passed','partial'),('not_applicable','full_requested_scope')]:
        r=req.payloads[0].receipt.validated_replace(outcome=outcome,coverage=coverage_kind)
        result=native.verify_evidence(req.validated_replace(payloads=(original(exe,r),)))
        assert result.status!='verified' and result.originals[0].receipt==r


def test_stale_original_receipt_is_invalid_not_rewritten():
    req=verification_request(); exe=req.execution.validated_replace(policy=ref('new-policy'))
    result=native.verify_evidence(req.validated_replace(execution=exe))
    assert result.status=='blocked' and result.findings[0].status=='invalid'
    assert result.originals==req.payloads and not result.bundle.receipts


@lru_cache(maxsize=1)
def coverage_request():
    req=verification_request(); exe=req.execution; verification=native.verify_evidence(req)
    packet=state.TransitionPacket(record_id='coverage-packet',revision='1',intent=exe.intent,validation=verification.bundle,conditions=exe.conditions)
    journal,event=state.transition(exe.journal,packet)
    assert event.outcome.outcome=='accepted'
    action=execution.canonical_action(exe)
    goal=ScopeTarget(kind='action',target_id=action.record_id)
    candidate=CandidatePlan(record_id='coverage-candidate',revision='1',context=journal.accepted.context,
        catalogue=journal.plan.catalogue.as_reference(),initial_state=journal.initial.as_reference(),final_state=journal.accepted.as_reference(),
        initially_completed_actions=(),steps=(CandidateStep(action=action.as_reference(),before_state=journal.initial.as_reference(),after_state=journal.accepted.as_reference(),
        transition=event.outcome.as_reference(),validation=verification.bundle.as_reference()),),required_goals=(goal,),achieved_goals=(goal,),completion='complete_candidate')
    return coverage.PlanCoverageRequest(record_id='coverage-test',revision='1',journal=journal,candidate=candidate,
        goals=(SearchGoal(kind='action',target_id=action.record_id,value='completed',evidence=(ref('goal'),)),),requirements=(),evidence=(verification,),
        inventory_basis=(journal.plan.scene,),owner_sha256=coverage.owner_stamp())


def test_complete_single_search_goal_is_not_whole_inventory_coverage():
    req=coverage_request(); result=coverage.validate_plan(req)
    assert result.assessment.result.outcome=='incomplete'
    assert any(i.outcome=='missing' for i in result.assessment.result.items)
    assert not result.release_authorized
    assert coverage.reload_coverage(result.model_dump_json(),req)==result


def test_coverage_requires_original_evidence_and_invalidates_on_change():
    req=coverage_request(); result=coverage.validate_plan(req)
    assert coverage.validate_plan(req.validated_replace(evidence=())).assessment.result.outcome=='blocked'
    with pytest.raises(ValueError,match='changed engineering'): coverage.reload_coverage(result.model_dump_json(),req.validated_replace(inventory_basis=(ref('changed-inventory'),)))
    with pytest.raises(ValueError,match='final state'): req.validated_replace(candidate=req.candidate.validated_replace(final_state=ref('other-state'),steps=(),initial_state=ref('other-state')))


def test_mounting_never_inferrs_rigidity_from_grouping():
    req=motion_request(); s=req.motion.segments[0]
    with pytest.raises(ValueError,match='Grouping alone'):
        mounting.UnitCondition(record_id='unit',revision='1',unit_id='unit',before_state=req.motion.before_state,
            members=s.moving_occurrence_ids,build_poses=s.start_poses,construction='partial',rigidity='qualified_rigid',rigidity_evidence=(),load_transfer_evidence=())


def test_state_support_cannot_accept_an_installation_owner_check():
    req=installation_sample.request()
    with pytest.raises(ValueError,match='owner mismatch'):
        support.SupportRequest(record_id='support',revision='1',execution=req.execution,check_id=req.check_id,
            phases=(),policy=statics.policy(),max_cases=1,owner_sha256=support.owner_stamp())


@lru_cache(maxsize=2)
def unit_execution(static_support=False):
    compiled=source.compiler.compile_subassemblies(source.compiler_request())
    unit=compiled.request.units.candidates[0]
    raw=source.request().validated_replace(compilation=compiled)
    fragment=source.compiler.Fragment(record_id='test-transfer-fragment',revision='1',semantic_key='test-transfer',
        unit_id=unit.scope_id,kind='transfer',occurrence_ids=unit.members,evidence=raw.evidence)
    poses=[]
    for oid in unit.members:
        pose=next(o.placement for o in raw.model.inputs.occurrences if o.occurrence_id==oid)
        matrix=list(pose.matrix); matrix[3]+=10.
        poses.append(OccurrenceState(occurrence_id=oid,installation='positioned',attachment='resting',placement=pose.validated_replace(matrix=tuple(matrix))))
    definition=source.definition(fragment,raw.model)
    scope=dict(targets=(dict(kind='group',target_id=unit.scope_id),*(dict(kind='occurrence',target_id=o) for o in unit.members)),path_segments=('transfer-segment',),phases=('transfer',),geometry_basis='nominal_only')
    checks=(RequiredCheck(check_id='unit-motion',owner_id=mounting.OWNER_ID,required_basis='native_check',scope=scope),
        RequiredCheck(check_id='unit-support',owner_id=support.OWNER_ID,required_basis='native_check',scope={**scope,'path_segments':(),'phases':('before',)} if static_support else scope))
    definition=definition.validated_replace(effects=definition.effects.validated_replace(occurrences=tuple(poses)),checks=checks)
    raw=raw.validated_replace(fragments=(fragment,),definitions=(definition,*(source.definition(f,raw.model) for f in source.actions._fragments(raw) if f.kind in {'position','insert','join'})))
    plan=source.actions.build_catalogue(raw)
    journal=state.new_journal(plan,source.constraints(plan))
    for i,action in enumerate(plan.catalogue.actions):
        if action.kind in {'position','insert'}:
            journal,event=state.transition(journal,source.packet(journal,action.record_id,'unit-intro-'+str(i)))
            assert event.outcome.outcome=='accepted'
    action=next(a for a in plan.catalogue.actions if a.kind=='transfer')
    intent=source.intent(journal,action.record_id,'transfer')
    proposed=state.propose(plan,journal.accepted,intent)
    exe=execution_sample.request(journal,intent,proposed)
    # Transfer changes placement without introducing inventory.
    objects=tuple(o.validated_replace(disposition='moving',placement=next(p.placement for p in proposed.occurrences if p.occurrence_id==o.object_id)) for o in exe.environment.objects)
    return exe.validated_replace(environment=exe.environment.validated_replace(objects=objects))


@lru_cache(maxsize=2)
def mounting_request(static_support=False):
    exe=unit_execution(static_support); group=exe.journal.accepted.groups[0]
    before=tuple(OccurrencePose(occurrence_id=o.occurrence_id,placement=o.placement) for o in exe.journal.accepted.occurrences if o.occurrence_id in group.occurrence_ids)
    after=tuple(OccurrencePose(occurrence_id=o.occurrence_id,placement=o.placement) for o in exe.proposed.occurrences if o.occurrence_id in group.occurrence_ids)
    segment=MotionSegment(segment_id='transfer-segment',kind='translation',moving_occurrence_ids=group.occurrence_ids,
        frame_id=before[0].placement.parent_frame_id,start_poses=before,end_poses=after,holding_conditions=(ref('holding'),))
    path=installation.PathCandidate(record_id='transfer-path',revision='1',segments=(segment,),evidence=(ref('path-source'),),rationale='Synthetic rigid transfer')
    paths=installation.InstallationPaths(record_id='unit-paths',revision='1',action=exe.environment.action,before_state=exe.environment.before_state,
        proposed_state=exe.environment.proposed_state,candidates=(path,))
    unit=mounting.UnitCondition(record_id='built-unit',revision='1',unit_id=group.group_id,before_state=exe.environment.before_state,members=group.occurrence_ids,
        build_poses=before,construction='complete',rigidity='qualified_rigid',rigidity_evidence=(ref('rigidity'),),load_transfer_evidence=(ref('load-path'),))
    exe=exe.validated_replace(environment=exe.environment.validated_replace(path=paths.as_reference()),dependencies=(*exe.dependencies,unit.as_reference(),ref('engine'),ref('clearance')))
    return mounting.MountingRequest(record_id='mount-unit',revision='1',execution=exe,check_id='unit-motion',support_check_id='unit-support',unit=unit,
        paths=paths,clearance_policy=(ref('clearance'),),engine_revision=ref('engine'),max_attempts=2,owner_sha256=mounting.owner_stamp())


def unit_engine(m,v,c):
    r=execution_sample.passed(mounting_request().execution,v,c)
    return installation.EngineAssessment(record_id='unit-motion-report',revision='1',motion=m.as_reference(),engine_revision=ref('engine'),receipt=r,
        assessed_segments=tuple(s.segment_id for s in m.segments),assessed_phases=c.scope.phases,limitations=())


def unit_support(m,v,c):
    return execution_sample.passed(mounting_request().execution,v,c).validated_replace(evidence=(m.as_reference(),ref('support-report')))


def test_mounting_requires_motion_and_continuous_support_keeps_originals():
    req=mounting_request()
    assert mounting.check_mounting(req,unit_engine).receipt.outcome=='unresolved'
    result=mounting.check_mounting(req,unit_engine,unit_support)
    assert result.receipt.outcome=='passed', result
    assert result.receipt==result.attempts[0].assessment.receipt and result.support_receipts
    assert mounting.check_mounting(req.validated_replace(attempted=(result.attempts[0].attempt_sha256,)),unit_engine,unit_support).receipt.outcome=='unresolved'


def test_mounting_wrong_build_pose_and_unqualified_rigidity_never_pass():
    req=mounting_request(); path=req.paths.candidates[0]
    with pytest.raises(ValueError,match='build poses'):
        mounting.build_motion(req,path.validated_replace(segments=(path.segments[0].validated_replace(start_poses=path.segments[0].end_poses),)))
    unit=req.unit.validated_replace(rigidity='unresolved',rigidity_evidence=())
    exe=req.execution.validated_replace(dependencies=tuple(unit.as_reference() if r==req.unit.as_reference() else r for r in req.execution.dependencies))
    result=mounting.check_mounting(req.validated_replace(execution=exe,unit=unit),unit_engine,unit_support)
    assert result.receipt.outcome=='unresolved'


def support_request(static=False):
    mount=mounting_request(static); exe=mount.execution
    motion=mounting.build_motion(mount,mount.paths.candidates[0])
    poses=mount.unit.build_poses; frame=poses[0].placement.parent_frame_id
    contact=statics.contact(frame_id=frame)
    phase=support.SupportPhase(record_id='support-phase',revision='1',phase_id='before' if static else 'transfer',segment_id='transfer-segment',location='before',
        group_id=mount.unit.unit_id,members=mount.unit.members,poses=poses,condition='resting',contact=contact,
        case=support.physics.LoadCase(record_id='case',revision='1',regime='static',loads=(statics.load().validated_replace(frame_id=frame),),
            external_load_basis='Synthetic fully declared gravity-only case',evidence=(ref('case'),)),
        mass_com_evidence=(ref('mass-com'),),gravity_evidence=(ref('gravity'),),load_transfer_evidence=(ref('load-path'),),
        geometry_evidence=(contact.geometry,),uncertainty_evidence=(ref('uncertainty'),),assumptions=('Rigid qualified planar reference case',))
    policy=statics.policy()
    exe=exe.validated_replace(dependencies=(*exe.dependencies,phase.as_reference(),policy.as_reference()))
    return support.SupportRequest(record_id='state-support',revision='1',execution=exe,check_id='unit-support',motion=motion,paths=mount.paths,
        phases=(phase,),policy=policy,max_cases=10,owner_sha256=support.owner_stamp())


def test_endpoint_statics_does_not_certify_transfer_and_reuses_only_solver(monkeypatch):
    req=support_request(); calls=[]; original_solver=support.physics.evaluate_static
    def observed(*a,**k): calls.append(a); return original_solver(*a,**k)
    monkeypatch.setattr(support.physics,'evaluate_static',observed)
    result=support.check_support(req)
    assert len(calls)==1 and result.phases[0].calculations.status=='passed_under_stated_conditions'
    assert result.receipt.outcome=='unresolved' and any('Continuous' in x for x in result.limitations)


def test_continuous_moving_support_is_unresolved_even_with_static_pass():
    req=support_request(); phase=req.phases[0].validated_replace(location='continuous_segment')
    exe=req.execution.validated_replace(dependencies=tuple(phase.as_reference() if r==req.phases[0].as_reference() else r for r in req.execution.dependencies))
    result=support.check_support(req.validated_replace(execution=exe,phases=(phase,)))
    assert result.receipt.outcome=='unresolved' and result.phases[0].limitations


def test_support_rejects_member_and_pose_drift():
    req=support_request(); phase=req.phases[0]
    with pytest.raises(ValueError,match='every group member'):
        phase.validated_replace(poses=phase.poses[:-1])


def test_explicit_endpoint_scope_can_pass_without_claiming_continuous_support():
    result=support.check_support(support_request(static=True))
    assert result.receipt.outcome=='passed', result
    assert not result.receipt.scope.path_segments and result.receipt.scope.phases==('before',)


def test_support_missing_uncertainty_and_held_mode_remain_unresolved():
    req=support_request(static=True); phase=req.phases[0].validated_replace(condition='held',uncertainty_evidence=())
    exe=req.execution.validated_replace(dependencies=tuple(phase.as_reference() if r==req.phases[0].as_reference() else r for r in req.execution.dependencies))
    result=support.check_support(req.validated_replace(execution=exe,phases=(phase,)))
    assert result.receipt.outcome=='unresolved' and any('uncertainty' in x for x in result.phases[0].limitations)


@lru_cache(maxsize=5)
def complete_coverage_request(requirement=None,execution_rule=None):
    journal=source.journal(); verifications=[]; steps=[]
    if execution_rule is not None:
        journal=state.new_journal(journal.plan,source.constraints(journal.plan,rules=(execution_rule,),evidence=execution_rule.evidence))
    actions=sorted(journal.plan.catalogue.actions,key=lambda a:a.kind=='join')
    for i,action in enumerate(actions):
        intent=source.intent(journal,action.record_id,'full-'+str(i))
        proposed=state.propose(journal.plan,journal.accepted,intent)
        exe=execution_sample.request(journal,intent,proposed)
        if action.tools:
            tool=source.refs.device('coverage-tool')
            selection=ToolSelection(record_id='coverage-selection',revision='1',action=action.as_reference(),source_packages=action.tools,
                devices=(tool.as_reference(),),evidence=(ref('selected-tool'),))
            pose=proposed.occurrences[0].placement
            obj=execution.EnvironmentObject(record_id='tool-environment',revision='1',object_id='coverage-tool',category='tool_attachment',source=tool.as_reference(),
                disposition='included',geometry=tool.geometry[0],placement=pose,reason='Synthetic tool geometry in world frame',evidence=(ref('tool-placement'),))
            exe=exe.validated_replace(tool_selection=selection,selected_devices=(tool,),dependencies=(*exe.dependencies,tool.as_reference(),selection.as_reference()),
                environment=exe.environment.validated_replace(objects=(*exe.environment.objects,obj)))
        if requirement is not None and requirement.due_action_id == action.record_id:
            exe=exe.validated_replace(dependencies=(*exe.dependencies,coverage.requirement_ref(requirement)))
        vr=verification_request(exe); exe=vr.execution; verified=native.verify_evidence(vr)
        assert verified.status=='verified', verified.findings
        packet=state.TransitionPacket(record_id='full-packet-'+str(i),revision='1',intent=intent,validation=verified.bundle,conditions=exe.conditions)
        before=journal.accepted
        journal,event=state.transition(journal,packet)
        assert event.outcome.outcome=='accepted'
        steps.append(CandidateStep(action=action.as_reference(),before_state=before.as_reference(),after_state=journal.accepted.as_reference(),
            transition=event.outcome.as_reference(),validation=verified.bundle.as_reference()))
        verifications.append(verified)
    goals=tuple(SearchGoal(kind='action',target_id=a.record_id,value='completed',evidence=(ref('goals'),)) for a in actions)
    targets=tuple(ScopeTarget(kind='action',target_id=a.record_id) for a in actions)
    candidate=CandidatePlan(record_id='complete-candidate',revision='1',context=journal.accepted.context,catalogue=journal.plan.catalogue.as_reference(),
        initial_state=journal.initial.as_reference(),final_state=journal.accepted.as_reference(),initially_completed_actions=(),steps=tuple(steps),
        required_goals=targets,achieved_goals=targets,completion='complete_candidate')
    return coverage.PlanCoverageRequest(record_id='full-coverage',revision='1',journal=journal,candidate=candidate,goals=goals,
        requirements=(requirement,) if requirement is not None else (),evidence=tuple(verifications),inventory_basis=(journal.plan.scene,),owner_sha256=coverage.owner_stamp())


def test_complete_draft_and_future_execution_obligations_are_separate():
    from work_instruction.assembly_contracts import RequirementRecord
    req=complete_coverage_request()
    result=coverage.validate_plan(req)
    assert result.assessment.result.outcome=='complete_draft', result.assessment.result
    due=req.candidate.steps[-1].action.record_id
    obligation=RequirementRecord(requirement_id='future-inspection',revision='1',owner_id='wi_state_support',affected=({'kind':'action','object_id':due},),
        applicability='applicable',applicability_basis='Sourced future execution requirement',required_for='execution',due_stage='assembly',due_action_id=due,
        acceptance_basis='Observe the specified inspection criterion during production',evidence_state='required',evidence_references=(ref('future-criterion'),),blocking_scope='production execution')
    result=coverage.validate_plan(req.validated_replace(requirements=(obligation,)))
    assert result.assessment.result.outcome=='complete_draft' and result.future_obligations==(obligation,)
    assert not result.release_authorized


def test_foreign_owner_evidence_cannot_complete_planning_requirement():
    from work_instruction.assembly_contracts import RequirementRecord
    req=complete_coverage_request(); verified=req.evidence[-1]
    obligation=RequirementRecord(requirement_id='wrong-owner',revision='1',owner_id='another-owner',affected=({'kind':'action','object_id':verified.bundle.request.action.record_id},),
        applicability='applicable',applicability_basis='Sourced planning requirement',required_for='planning',due_stage='assembly',due_action_id=verified.bundle.request.action.record_id,
        acceptance_basis='Planning assessment',evidence_state='verified',evidence_references=verified.originals[0].receipt.evidence,blocking_scope='planning')
    assert coverage.validate_plan(req.validated_replace(requirements=(obligation,))).assessment.result.outcome=='blocked'


def test_original_engine_limitations_and_phase_metadata_cannot_be_removed():
    req=verification_request(); p=req.payloads[0]
    body=json.dumps({'receipt':p.receipt.model_dump(mode='json'),'limitations':['unassessed rotation']})
    with pytest.raises(ValueError,match='limitations cannot be omitted'):
        p.validated_replace(payload_utf8=body,payload_sha256=sha256(body.encode()).hexdigest())


def obstructed_request(representation='exact_box',number=1):
    req=motion_request(); s=req.motion.segments[0]
    start,end=s.start_poses[0].placement,s.end_poses[0].placement
    matrix=list(start.matrix)
    for i in (3,7,11): matrix[i]=(start.matrix[i]+end.matrix[i])/2.
    objects=[]; boxes=[]
    for i in range(number):
        pose=start.validated_replace(child_frame_id='obstacle-frame-'+str(i),matrix=tuple(matrix))
        obj=execution.EnvironmentObject(record_id='obstacle-'+str(i),revision='1',object_id='obstacle-'+str(i),category='workstation',source=ref('workstation'),
            disposition='included',geometry=ref('obstacle-shape-'+str(i)),placement=pose,reason='Midpath test obstacle',evidence=(ref('survey'),))
        objects.append(obj)
        boxes.append(engine.BoxGeometry(record_id='obstacle-box-'+str(i),revision='1',object_id=obj.object_id,source=obj.as_reference(),geometry=obj.geometry,
            representation=representation,lower_mm=(-.5,-.5,-.5),upper_mm=(.5,.5,.5),placement=pose,accuracy_mm=0.,manufacturing_mm=0.,pose_uncertainty_mm=0.,qualification=(ref('box-method'),)))
    env=req.environment.validated_replace(objects=(*req.environment.objects,*objects))
    motion=req.motion.validated_replace(obstacles=tuple(o.as_reference() for o in env.objects if o.disposition=='included'))
    v=req.validation.validated_replace(environment=tuple(env.as_reference() if r==req.environment.as_reference() else r for r in req.validation.environment)+tuple(b.as_reference() for b in boxes))
    return req.validated_replace(environment=env,motion=motion,validation=v,geometry=(*req.geometry,*boxes),obstacle_bindings=motion.obstacles)


def test_midpath_engine_collision_and_conservative_envelope_ambiguity():
    exact=engine.evaluate_motion(obstructed_request())
    assert exact.assessment.receipt.outcome=='failed' and any(f.outcome=='collision' for f in exact.findings)
    conservative=engine.evaluate_motion(obstructed_request('conservative_box'))
    assert conservative.assessment.receipt.outcome=='unresolved'
    bounded=engine.evaluate_motion(obstructed_request('conservative_box',2).validated_replace(max_pairs=1))
    assert bounded.unassessed_segments and any('budget' in x for x in bounded.limitations)


def test_shared_engine_adapter_and_native_verification_roundtrip():
    req=motion_request(); check=req.validation.checks[0]
    adapter=engine.EngineAdapter((req,))
    assessment=adapter(req.motion,req.validation,check)
    assert assessment.receipt.outcome=='passed'
    with pytest.raises(ValueError,match='unique exact'): adapter(req.motion.validated_replace(revision='changed'),req.validation,check)
    exe=installation_sample.request().execution
    exe=exe.validated_replace(dependencies=(*exe.dependencies,engine.engine_revision(),req.policy.as_reference(),req.phase_plan.as_reference(),*(b.as_reference() for b in req.geometry)))
    assert execution.validation_request(exe)==req.validation
    body=adapter.results[0].model_dump_json()
    payload=native.OriginalPayload(record_id='engine-native-payload',revision='1',receipt=assessment.receipt,method=engine.engine_revision(),
        payload_utf8=body,payload_sha256=sha256(body.encode()).hexdigest(),payload_kind='motion_result',dependencies=req.validation.environment,tested_segments=assessment.assessed_segments,
        tested_phases=assessment.assessed_phases,geometry_basis=req.policy.basis,clearance_basis=(req.policy.as_reference(),),applicability_evidence=(),limitations=assessment.limitations)
    verification=native.VerificationRequest(record_id='verify-engine',revision='1',execution=exe,payloads=(payload,),paths=req.paths,motions=(req.motion,),owner_sha256=native.owner_stamp())
    result=native.verify_evidence(verification)
    assert result.status=='verified', result.findings


def test_native_artifact_bytes_and_duplicate_json_keys_are_checked():
    import base64
    from work_instruction.assembly_contracts import ArtifactReference
    req=verification_request(); p=req.payloads[0]; content=b'original specialist artifact'
    artifact=ArtifactReference(artifact_id='native-file',location='offline/report.bin',media_type='application/octet-stream',
        content_sha256=sha256(content).hexdigest(),byte_count=len(content))
    r=p.receipt.validated_replace(original_artifacts=(artifact,))
    p=original(req.execution,r)
    assert native.verify_evidence(req.validated_replace(payloads=(p,))).status=='incomplete'
    data=native.ArtifactBytes(artifact=artifact,content_base64=base64.b64encode(content).decode())
    assert native.verify_evidence(req.validated_replace(payloads=(p.validated_replace(artifacts=(data,)),))).status=='verified'
    with pytest.raises(ValueError,match='size/hash'): data.validated_replace(content_base64=base64.b64encode(b'changed').decode())
    body='{"duplicate":1,"duplicate":2}'
    with pytest.raises(ValueError,match='valid finite JSON'): p.validated_replace(payload_utf8=body,payload_sha256=sha256(body.encode()).hexdigest())


def test_support_cannot_substitute_stationary_motion_for_bound_transfer():
    req=support_request(); s=req.motion.segments[0]
    stationary=s.validated_replace(end_poses=s.start_poses)
    with pytest.raises(ValueError,match='original bound path'):
        req.validated_replace(motion=req.motion.validated_replace(segments=(stationary,)))


def test_geometry_engine_cannot_issue_a_support_receipt():
    req=motion_request()
    check=req.validation.checks[0].validated_replace(owner_id=support.OWNER_ID)
    with pytest.raises(ValueError,match='another specialist'):
        req.validated_replace(validation=req.validation.validated_replace(checks=(check,)))


@pytest.mark.parametrize('outcome',['failed','unresolved','unsupported','partial'])
def test_failed_original_aggregate_cannot_supply_a_convenient_pass_subreceipt(outcome):
    p=verification_request().payloads[0]
    body=json.dumps({'receipt':p.receipt.model_dump(mode='json'),'status':outcome})
    with pytest.raises(ValueError,match='aggregate outcome'):
        p.validated_replace(payload_utf8=body,payload_sha256=sha256(body.encode()).hexdigest())


def test_unsupported_interior_mounting_segment_is_reported_without_crashing():
    req=mounting_request(); path=req.paths.candidates[0]; segment=path.segments[0]
    unsupported=MotionSegment(segment_id='unsupported-interior',kind='unsupported',moving_occurrence_ids=segment.moving_occurrence_ids,
        frame_id=segment.frame_id,start_poses=(),end_poses=(),unsupported_description='Unmodeled sling transfer')
    path=path.validated_replace(segments=(segment,unsupported,segment.validated_replace(segment_id='last')))
    paths=req.paths.validated_replace(candidates=(path,))
    exe=req.execution.validated_replace(environment=req.execution.environment.validated_replace(path=paths.as_reference()))
    result=mounting.check_mounting(req.validated_replace(execution=exe,paths=paths))
    assert result.receipt.outcome=='unresolved' and result.attempts[0].status=='unsupported'


def test_incomplete_load_basis_preserves_calculation_failure_without_claiming_state_failure():
    req=support_request(static=True); p=req.phases[0]
    load=p.case.loads[0].validated_replace(point_mm=(11.,0.,10.))
    changed=p.validated_replace(case=p.case.validated_replace(loads=(load,)),gravity_evidence=())
    exe=req.execution.validated_replace(dependencies=tuple(changed.as_reference() if r==p.as_reference() else r for r in req.execution.dependencies))
    result=support.check_support(req.validated_replace(execution=exe,phases=(changed,)))
    assert result.phases[0].calculations.status=='failed'
    assert result.phases[0].outcome==result.receipt.outcome=='unresolved'


def test_requirement_acceptance_edit_requires_refreshed_exact_owner_evidence():
    from work_instruction.assembly_contracts import RequirementRecord
    base=complete_coverage_request(); verified=base.evidence[-1]
    requirement=RequirementRecord(requirement_id='bound-planning-requirement',revision='1',owner_id=verified.originals[0].receipt.owner_id,
        affected=({'kind':'action','object_id':verified.bundle.request.action.record_id},),applicability='applicable',
        applicability_basis='Supplied planning requirement',required_for='planning',due_stage='assembly',due_action_id=verified.bundle.request.action.record_id,
        acceptance_basis='Original criterion',evidence_state='verified',evidence_references=verified.originals[0].receipt.evidence,blocking_scope='planning')
    req=complete_coverage_request(requirement)
    assert coverage.validate_plan(req).assessment.result.outcome=='complete_draft'
    changed=requirement.validated_replace(revision='2',acceptance_basis='Changed engineering acceptance criterion')
    assert coverage.validate_plan(req.validated_replace(requirements=(changed,))).assessment.result.outcome=='blocked'


def test_execution_only_prerequisite_is_retained_at_its_future_step():
    base=complete_coverage_request()
    rule=source.precedence.ConstraintRule(record_id='future-elapsed',revision='1',before=base.candidate.steps[0].action,after=base.candidate.steps[-1].action,
        phase='execution',elapsed_seconds=30.,due_action=base.candidate.steps[-1].action,evidence=(ref('future-elapsed-criterion'),),reason='Observe at least thirty seconds at the due production step')
    req=complete_coverage_request(execution_rule=rule)
    result=coverage.validate_plan(req)
    assert result.assessment.result.outcome=='complete_draft', result.assessment.result
    future=next(c for c in result.future_constraints if rule.as_reference() in c.sources)
    assert future.elapsed_seconds==30. and future.due_action==rule.due_action
    assert not result.release_authorized
    unresolved=rule.validated_replace(status='unresolved')
    bad=complete_coverage_request(execution_rule=unresolved)
    assert coverage.validate_plan(bad).assessment.result.outcome=='blocked'


@pytest.mark.parametrize('metadata',[{'status':[]},{'assessed_segments':None},{'limitations':None},{'assessed_phases':[{}]},{'status':'error'}])
def test_malformed_native_metadata_is_a_validation_error(metadata):
    p=verification_request().payloads[0]
    body=json.dumps({'receipt':p.receipt.model_dump(mode='json'),**metadata})
    with pytest.raises(ValueError): p.validated_replace(payload_utf8=body,payload_sha256=sha256(body.encode()).hexdigest())
