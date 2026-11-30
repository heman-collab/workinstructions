from functools import lru_cache
import pytest
from work_instruction import state_motion_bridge as motion, assembly_action_plan as actions, assembly_state as state
from work_instruction.assembly_contracts import ValidationReceipt
import test_wi_search_program_samples as sample
import test_wi_state_execution_checks as execution_sample
import test_wi_start_position_planner as start_sample


@lru_cache(maxsize=1)
def request():
    raw=sample.source.request()
    definitions=tuple(d.validated_replace(checks=tuple(c.validated_replace(owner_id=motion.OWNER_ID) for c in d.checks)) for d in raw.definitions)
    plan=actions.build_catalogue(raw.validated_replace(record_id='motion-catalogue',definitions=definitions))
    journal=state.new_journal(plan,sample.source.constraints(plan))
    exe=execution_sample.request(journal)
    result=start_sample.starts.generate_starts(start_sample.request(exe)); paths=motion.paths_from_starts(result)
    exe=exe.validated_replace(environment=exe.environment.validated_replace(path=paths.as_reference()),
        dependencies=(*exe.dependencies,sample.source.refs.ref('clearance-policy'),sample.source.refs.ref('native-motion-engine')))
    return motion.InstallationRequest(record_id='installation',revision='1',execution=exe,
        check_id=exe.applicability[0].check_id,paths=paths,clearance_policy=(sample.source.refs.ref('clearance-policy'),),
        max_attempts=2,engine_revision=sample.source.refs.ref('native-motion-engine'),owner_sha256=motion.owner_stamp())


def engine(m,v,c):
    receipt=ValidationReceipt(record_id=m.record_id+':receipt',revision='1',context=v.context,validation_request=v.as_reference(),
        check_id=c.check_id,owner_id=c.owner_id,basis=c.required_basis,outcome='passed',coverage='full_requested_scope',scope=c.scope,
        original_artifacts=(),evidence=(m.as_reference(),),explanation='Synthetic native motion report')
    return motion.EngineAssessment(record_id=m.record_id+':assessment',revision='1',motion=m.as_reference(),engine_revision=request().engine_revision,
        receipt=receipt,assessed_segments=tuple(s.segment_id for s in m.segments),assessed_phases=c.scope.phases,limitations=())


def test_missing_engine_is_unresolved_and_bounded():
    req=request(); result=motion.check_installation(req)
    assert result.receipt.outcome=='unresolved' and result.selected_path is None
    assert len(result.attempts)==2 and all(a.motion for a in result.attempts)
    assert all(a.status=='unresolved' for a in result.attempts)


def test_exact_engine_pass_preserves_original_and_obstacles():
    req=request(); result=motion.check_installation(req,engine)
    assert result.receipt==result.attempts[0].assessment.receipt
    assert result.selected_path==req.paths.candidates[0].as_reference()
    assert result.attempts[0].motion.before_state==req.execution.journal.accepted.as_reference()
    assert result.omitted_paths  # Remaining alternative is not falsely assessed.


def test_partial_phases_stale_native_report_and_missing_context_do_not_pass():
    req=request()
    def partial(m,v,c): return engine(m,v,c).validated_replace(assessed_phases=())
    assert motion.check_installation(req,partial).receipt.outcome=='unresolved'
    def stale(m,v,c): return engine(m,v,c).validated_replace(motion=sample.source.refs.ref('old-motion'))
    assert all(a.status=='invalid' for a in motion.check_installation(req,stale).attempts)
    exe=req.execution.validated_replace(environment=req.execution.environment.validated_replace(coverage=()))
    assert motion.check_installation(req.validated_replace(execution=exe),engine).receipt.outcome=='unresolved'


def test_target_drift_and_attempt_retries_never_become_passes():
    req=request(); path=req.paths.candidates[0]; segment=path.segments[0]; endpoint=segment.end_poses[0]
    matrix=list(endpoint.placement.matrix); matrix[3]+=1.
    changed=endpoint.validated_replace(placement=endpoint.placement.validated_replace(matrix=tuple(matrix)))
    bad=path.validated_replace(segments=(segment.validated_replace(end_poses=(changed,)),))
    with pytest.raises(ValueError,match='target differs'): motion.build_motion(req,bad)
    result=motion.check_installation(req)
    again=motion.check_installation(req.validated_replace(attempted=tuple(a.attempt_sha256 for a in result.attempts)),engine)
    assert not again.attempts and again.omitted_paths and again.receipt.outcome=='unresolved'
