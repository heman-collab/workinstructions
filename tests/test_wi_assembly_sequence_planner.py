import json
import pytest
from work_instruction import assembly_sequence_planner as search
import test_wi_search_program_samples as sample


def single_goal():
    req=sample.request()
    target=next(a for a in req.journal.plan.catalogue.actions if a.kind in {'insert','position'})
    return req.validated_replace(goals=(next(g for g in req.goals if g.target_id==target.record_id),))


def test_complete_candidate_scoring_and_limits_preserve_incumbent():
    req=single_goal(); req=req.validated_replace(limits=req.limits.validated_replace(max_solutions=1,max_seconds=300.))
    result=search.search(req,sample.validate)
    assert result.incumbent and result.incumbent.completion=='complete_candidate'
    assert result.score.total==2.*len(result.incumbent.steps)
    assert result.quality=='best_complete_unproven'
    assert result.coverage_required and not result.release_authorized
    assert result.snapshot.frontier


def test_attempt_limit_resume_and_stale_policy_rejection(tmp_path):
    req=single_goal(); req=req.validated_replace(limits=req.limits.validated_replace(max_attempts=1,max_seconds=300.))
    result=search.search(req,sample.validate)
    assert len(result.snapshot.attempts)==1
    path=tmp_path/'search.json'; search.save_checkpoint(path,result.snapshot)
    saved=search.load_checkpoint(path,req)
    resumed=search.search(req,sample.validate,checkpoint=saved)
    assert len(resumed.snapshot.attempts)>=len(saved.attempts)
    assert resumed.snapshot.resumed and resumed.quality!='optimal_declared_model'
    changed=req.validated_replace(ranking=req.ranking.validated_replace(tool_change_weight=8.))
    with pytest.raises(ValueError,match='Stale'): search.load_checkpoint(path,changed)
    doc=json.loads(path.read_text()); doc['snapshot']['revision']='tampered'; path.write_text(json.dumps(doc))
    with pytest.raises(ValueError,match='checksum'): search.load_checkpoint(path,req)


def test_missing_costs_never_invent_zero_or_promote_partial():
    req=single_goal().validated_replace(costs=())
    result=search.search(req,sample.validate)
    assert result.incumbent is None and result.quality=='no_complete_candidate'
    assert {a.status for a in result.snapshot.attempts}=={'missing_cost'}


def test_cancellation_and_time_budget_preserve_frontier():
    req=single_goal()
    result=search.search(req,sample.validate,cancelled=lambda:True)
    assert result.termination=='cancelled' and result.snapshot.frontier and not result.snapshot.attempts
    times=iter((0.,1000.))
    result=search.search(req,sample.validate,clock=lambda:next(times))
    assert result.termination=='time_limit' and result.incumbent is None


def test_failing_specialist_does_not_advance_state():
    req=single_goal(); req=req.validated_replace(limits=req.limits.validated_replace(max_attempts=1))
    def failed(journal,intent,proposed):
        return sample.bind_packet(sample.source.packet(journal,intent.request.action_id,intent.request.idempotency_key,outcome='failed'))
    result=search.search(req,failed)
    assert result.incumbent is None
    assert result.snapshot.attempts[0].event.outcome.outcome=='rejected'
    assert all(b.journal.accepted==req.journal.accepted for b in result.snapshot.frontier)


def test_validator_cannot_change_pending_identity():
    req=single_goal(); req=req.validated_replace(limits=req.limits.validated_replace(max_attempts=1))
    def stale(journal,intent,proposed): return sample.source.packet(journal,intent.request.action_id,'another-request')
    result=search.search(req,stale)
    assert result.snapshot.attempts[0].status=='validation_error'
    assert result.incumbent is None
