"""Adversarial checkpoint review: limits, evidence drift and branch eligibility."""
from types import SimpleNamespace
import pytest
from work_instruction import assembly_sequence_planner as sequence, state_execution_checks as execution
from work_instruction import state_motion_bridge as motion
import test_wi_search_program_samples as sample
import test_wi_assembly_sequence_planner as search_sample
import test_wi_state_execution_checks as execution_sample
import test_wi_state_motion_bridge as motion_sample


def test_scoring_tool_changes_keep_toolless_actions_and_count_reorientation():
    req=sample.request(); da,db=sample.source.refs.device('tool-a'),sample.source.refs.device('tool-b'); a,b=da.as_reference(),db.as_reference()
    costs=tuple(SimpleNamespace(action=SimpleNamespace(record_id=str(i)),handling=2.,reorientations=i,tools=tools)
        for i,tools in enumerate(((a,),(),(a,),(b,))))
    events=tuple(SimpleNamespace(packet=SimpleNamespace(intent=SimpleNamespace(request=SimpleNamespace(action_id=str(i))))) for i in range(4))
    ranking=req.ranking.validated_replace(initial_tools=(a,))
    synthetic=SimpleNamespace(journal=SimpleNamespace(events=()),costs=costs,ranking=ranking,tool_inventory=(da,db))
    score=sequence.score_branch(synthetic,SimpleNamespace(journal=SimpleNamespace(events=events)))
    assert (score.handling,score.reorientation,score.tool_change,score.total)==(16.,18.,5.,39.)


def test_search_backtracks_failed_order_without_promoting_it():
    req=sample.request(); req=req.validated_replace(limits=req.limits.validated_replace(max_seconds=300.))
    introductions=sorted(a.record_id for a in req.journal.plan.catalogue.actions if a.kind in {'position','insert'})
    assert len(introductions)==2
    def validator(journal,intent,proposed):
        action=next(a for a in journal.plan.catalogue.actions if a.record_id==intent.request.action_id)
        history=[e.packet.intent.request.action_id for e in journal.events]
        outcome='failed' if action.kind=='join' and history and history[0]==introductions[0] else 'passed'
        return sample.bind_packet(sample.source.packet(journal,intent.request.action_id,intent.request.idempotency_key,outcome=outcome))
    result=sequence.search(req,validator)
    assert result.incumbent and result.incumbent.steps[0].action.record_id==introductions[1]
    assert any(a.status=='rejected' for a in result.snapshot.attempts)
    assert all(e.outcome.outcome=='accepted' for b in result.snapshot.complete for e in b.journal.events)


def test_depth_memory_and_frontier_limits_preserve_partial_progress():
    req=sample.request(); req=req.validated_replace(limits=req.limits.validated_replace(max_depth=1,max_seconds=300.))
    result=sequence.search(req,sample.validate)
    assert result.termination=='depth_limit' and result.snapshot.deferred and result.incumbent is None
    limited=req.validated_replace(limits=req.limits.validated_replace(max_checkpoint_bytes=1))
    result=sequence.search(limited,sample.validate)
    assert result.termination=='memory_limit' and result.snapshot.frontier and not result.snapshot.attempts
    result=sequence.search(req.validated_replace(limits=req.limits.validated_replace(max_frontier=1)),sample.validate)
    assert result.termination=='frontier_limit' and result.snapshot.frontier


def test_changed_applicability_cannot_reuse_old_passed_receipt():
    req=execution_sample.request(); result=execution.check_state_execution(req,execution_sample.handlers(req))
    changed=req.validated_replace(applicability=tuple(a.validated_replace(reason='Revised applicability rationale') for a in req.applicability),
        supplied_receipts=result.bundle.receipts)
    with pytest.raises(ValueError,match='stale/different'): execution.check_state_execution(changed)


def test_motion_clearance_and_engine_are_shared_cache_dependencies():
    req=motion_sample.request()
    with pytest.raises(ValueError,match='shared validation dependencies'):
        req.validated_replace(clearance_policy=(sample.source.refs.ref('different-clearance'),))
    with pytest.raises(ValueError,match='shared validation dependencies'):
        req.validated_replace(engine_revision=sample.source.refs.ref('different-engine'))


def test_start_uncertainty_is_not_erased_by_native_pass():
    req=motion_sample.request()
    paths=req.paths.validated_replace(limitations=('Staging geometry unavailable',))
    exe=req.execution.validated_replace(environment=req.execution.environment.validated_replace(path=paths.as_reference()))
    result=motion.check_installation(req.validated_replace(paths=paths,execution=exe),motion_sample.engine)
    assert result.receipt.outcome=='unresolved' and result.selected_path is None
    assert all(a.assessment.receipt.outcome=='passed' for a in result.attempts)


def test_current_installed_product_cannot_be_excluded_to_get_clearance():
    req=execution_sample.request()
    obj=req.environment.objects[0].validated_replace(disposition='excluded',reason='Would block tool')
    req=req.validated_replace(environment=req.environment.validated_replace(objects=(obj,)))
    result=execution.check_state_execution(req,execution_sample.handlers(req))
    assert result.bundle.status=='partial'
    assert any('Relevant product excluded' in gap for gap in result.limitations)
