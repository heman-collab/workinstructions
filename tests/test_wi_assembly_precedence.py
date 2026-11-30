import pytest
from work_instruction import assembly_precedence as p
import test_wi_action_program_samples as sample

def rule(before,after,**changes):
    return p.ConstraintRule(record_id='rule',revision='1',before=before,after=after,phase='planning',evidence=(sample.refs.ref('rule-source'),),reason='Supplied logical requirement').validated_replace(**changes)

def test_frontier_positions_before_declared_joint_use():
    result=sample.constraints(); plan=sample.plan()
    initial=p.ready_frontier(result)
    positions={a.record_id for a in plan.catalogue.actions if a.kind in {'position','insert'}}
    assert set(initial)==positions
    assert set(p.ready_frontier(result,positions))=={a.record_id for a in plan.catalogue.actions if a.kind=='join'}

def test_cycles_are_reported_and_preferences_do_not_block():
    a,b=sample.plan().catalogue.actions[:2]
    first=rule(a.as_reference(),b.as_reference()); second=rule(b.as_reference(),a.as_reference(),record_id='reverse')
    result=sample.constraints(rules=(first,second),evidence=first.evidence)
    assert a.record_id in result.cycle_action_ids and b.record_id in result.cycle_action_ids
    pref=sample.constraints(rules=(second.validated_replace(kind='preference'),),evidence=second.evidence)
    assert not pref.cycle_action_ids

def test_unknown_stale_and_unclassified_requirements_stay_unresolved():
    action=sample.plan().catalogue.actions[0]
    r=rule(sample.refs.ref('unknown'),action.as_reference(),phase='unresolved')
    result=sample.constraints(rules=(r,))
    assert result.constraints[0].status=='unresolved'
    assert action.record_id not in p.ready_frontier(result)

def test_duplicate_edges_consolidate_sources():
    a,b=sample.plan().catalogue.actions[:2]; r=rule(a.as_reference(),b.as_reference())
    result=sample.constraints(rules=(r,r.validated_replace(record_id='duplicate')),evidence=r.evidence)
    row=next(c for c in result.constraints if r.as_reference() in c.sources)
    assert len(row.sources)==2

def test_execution_obligations_preserved_without_blocking_planning():
    a,b=sample.plan().catalogue.actions[:2]; r=rule(b.as_reference(),a.as_reference(),phase='execution',elapsed_seconds=60.)
    result=sample.constraints(rules=(r,),evidence=r.evidence)
    assert result.constraints[0].elapsed_seconds==60.
    assert a.record_id in p.ready_frontier(result) or a.kind=='join'

def test_conditional_predicate_never_infers_physics():
    a,b=[a for a in sample.plan().catalogue.actions if a.kind in {'position','insert'}]
    predicate=sample.refs.ref('installed-state-predicate'); r=rule(a.as_reference(),b.as_reference(),status='conditional',predicate=predicate)
    result=sample.constraints(rules=(r,),evidence=(*r.evidence,predicate))
    assert b.record_id not in p.ready_frontier(result,(a.record_id,))
    assert b.record_id in p.ready_frontier(result,(a.record_id,),(predicate,))
