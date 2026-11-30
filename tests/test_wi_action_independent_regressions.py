"""Independent regressions for reproduced Program 12 gaps (outside repository).

The original reproduction ran through stdin and printed:
PRECONDITION_DROPPED () must-be-clamped
PARTIAL_JOINT_SCOPE_SUPPORTED join 1 2 ('joint',)
UNKNOWN_UNIT_ACCEPTED not-a-unit

These assertions express the corrected behavior and fail against that baseline.
"""
import pytest
from work_instruction import assembly_action_plan as actions
from work_instruction.assembly_contracts import ActionCondition
import test_wi_action_program_samples as sample


def join_inputs():
    request = sample.request()
    fragment = next(f for f in actions._fragments(request) if f.kind == 'join')
    definition = next(d for d in request.definitions if d.semantic_key == fragment.semantic_key)
    return request, fragment, definition


def test_fragment_precondition_survives_canonicalization():
    request, fragment, definition = join_inputs()
    condition = ActionCondition(condition_id='must-be-clamped', description='Hold before joining',
        required_for='planning', evidence=definition.evidence, status='required')
    fragment = fragment.validated_replace(preconditions=(condition,))
    plan = actions.build_catalogue(request.validated_replace(fragments=(fragment,)))
    canonical = next(a for a in plan.catalogue.actions if a.kind == 'join')
    assert condition in canonical.preconditions


def test_whole_joint_completion_rejects_narrowed_member_and_check_scope():
    request, fragment, definition = join_inputs()
    fragment = fragment.validated_replace(occurrence_ids=fragment.occurrence_ids[:1])
    check = definition.checks[0].validated_replace(scope=definition.checks[0].scope.validated_replace(
        targets=(dict(kind='occurrence', target_id=fragment.occurrence_ids[0]),)))
    narrowed = definition.validated_replace(checks=(check,))
    with pytest.raises(ValueError):
        actions.build_catalogue(request.validated_replace(fragments=(fragment,),
            definitions=tuple(narrowed if d == definition else d for d in request.definitions)))


def test_unknown_unit_cannot_become_supported_canonical_action():
    request, fragment, _ = join_inputs()
    fragment = fragment.validated_replace(unit_id='not-a-unit')
    with pytest.raises(ValueError):
        actions.build_catalogue(request.validated_replace(fragments=(fragment,)))


def test_joining_cannot_bypass_placement_with_introduction_roles():
    _,fragment,_=join_inputs()
    with pytest.raises(ValueError,match='introduce physical inventory'):
        fragment.validated_replace(introduced_ids=fragment.occurrence_ids)


def test_constraint_evidence_cannot_override_inherited_revision_or_identity():
    from work_instruction import assembly_precedence as p
    plan=sample.plan(); inherited=plan.catalogue.context.dependencies[0]
    a,b=plan.catalogue.actions[:2]
    changed=inherited.validated_replace(record_sha256='0'*64)
    rule=p.ConstraintRule(record_id='override-rule',revision='1',before=a.as_reference(),after=b.as_reference(),phase='planning',evidence=(changed,),reason='Contradictory supplied source')
    with pytest.raises(ValueError,match='overrides'):
        sample.constraints(rules=(rule,),evidence=(changed,))
    collision=rule.validated_replace(record_id=inherited.record_id,revision=inherited.revision,evidence=(inherited,))
    with pytest.raises(ValueError,match='identity contradicts'):
        sample.constraints(rules=(collision,))


def test_unselected_applicability_gap_does_not_block_unrelated_frontier():
    from work_instruction import assembly_precedence as p
    predicate=sample.refs.ref('unselected-base')
    rule=p.ConstraintRule(record_id='unselected-gap',revision='1',before=None,after=None,phase='planning',status='conditional',
        predicate=predicate,predicate_mode='applicability',evidence=(predicate,),reason='Unmapped unselected alternative')
    result=sample.constraints(rules=(rule,),evidence=(predicate,))
    assert result.constraints[0].status=='conditional'
    assert p.ready_frontier(result)==p.ready_frontier(sample.constraints())
    assert p.ready_frontier(result,predicates=(predicate,))==()


def test_due_action_waits_for_supplied_requirement():
    from work_instruction import assembly_precedence as p
    plan=sample.plan(); positions=[a for a in plan.catalogue.actions if a.kind in {'position','insert'}]; join=next(a for a in plan.catalogue.actions if a.kind=='join')
    rule=p.ConstraintRule(record_id='due-rule',revision='1',before=positions[0].as_reference(),after=join.as_reference(),due_action=positions[1].as_reference(),
        phase='planning',evidence=(sample.refs.ref('due-source'),),reason='Supplied due action')
    result=sample.constraints(rules=(rule,),evidence=rule.evidence)
    assert positions[1].record_id not in p.ready_frontier(result)
    assert positions[1].record_id in p.ready_frontier(result,(positions[0].record_id,))


def test_cached_selection_rejects_stale_support_owner(monkeypatch):
    from work_instruction import base_selection as base
    import test_wi_base_selection as fixtures
    result=base.select_base(fixtures.request())
    monkeypatch.setattr(base.physics,'owner_stamp',lambda:'0'*64)
    with pytest.raises(ValueError,match='Stale upstream'): base.verified_result(result)


def test_qualified_failure_rejects_even_when_bundle_is_partial():
    from work_instruction import assembly_state as state
    journal=sample.journal(); packet=sample.packet(journal,outcome='failed')
    packet=packet.validated_replace(validation=packet.validation.validated_replace(status='partial'))
    updated,event=state.transition(journal,packet)
    assert event.outcome.outcome=='rejected' and updated.accepted==journal.accepted
    updated,event=state.transition(journal,packet.validated_replace(conditions=()))
    assert event.outcome.outcome=='rejected' and updated.accepted==journal.accepted


def test_reserved_pending_intent_cannot_change_action():
    from work_instruction import assembly_state as state
    journal=sample.journal(); positions=[a for a in journal.plan.catalogue.actions if a.kind in {'position','insert'}]
    pending=sample.intent(journal,positions[0].record_id,key='reserved')
    journal=journal.validated_replace(pending=(pending,))
    with pytest.raises(ValueError,match='Pending transition'):
        state.transition(journal,sample.packet(journal,positions[1].record_id,key='reserved'))


def test_invalidated_pending_request_retains_its_original_payload_identity():
    from work_instruction import assembly_state as state
    journal=sample.journal(); positions=[a for a in journal.plan.catalogue.actions if a.kind in {'position','insert'}]
    old=sample.packet(journal,positions[1].record_id,key='reserved-later')
    journal=journal.validated_replace(pending=(old.intent,))
    updated,event=state.transition(journal,sample.packet(journal,positions[0].record_id,key='first'))
    assert updated.invalidated_pending==(old.intent,)
    with pytest.raises(ValueError,match='Pending transition'):
        state.transition(updated,sample.packet(updated,positions[1].record_id,key='reserved-later'))
    _,event=state.transition(updated,old)
    assert event.outcome.outcome=='conflict'


def test_phase_change_invalidates_before_and_proposed_state_receipts():
    from work_instruction import assembly_state as state, assembly_precedence as p
    plan=sample.plan(); positions=[a for a in plan.catalogue.actions if a.kind in {'position','insert'}]; join=next(a for a in plan.catalogue.actions if a.kind=='join')
    rule=p.ConstraintRule(record_id='phase-rule',revision='1',before=positions[0].as_reference(),after=join.as_reference(),phase='execution',evidence=(sample.refs.ref('phase-source'),),reason='Supplied phase')
    first=state.new_journal(plan,sample.constraints(rules=(rule,),evidence=rule.evidence))
    second=state.new_journal(plan,sample.constraints(rules=(rule.validated_replace(phase='both'),),evidence=rule.evidence))
    assert first.accepted.as_reference()!=second.accepted.as_reference()
    unchanged,event=state.transition(second,sample.packet(first))
    assert event.outcome.outcome=='conflict' and unchanged.accepted==second.accepted


def test_removal_cannot_leave_a_joined_joint_or_positive_unit_readiness():
    from work_instruction import assembly_loop as compiler
    from work_instruction.assembly_contracts import OccurrenceState
    req=sample.request(); oid=req.model.inputs.occurrences[0].occurrence_id; jid=req.model.joints[0].joint_id
    fragment=compiler.Fragment(record_id='removal',revision='1',semantic_key='remove-part',kind='remove',occurrence_ids=(oid,),evidence=req.evidence)
    definition=sample.definition(fragment,req.model)
    definition=definition.validated_replace(effects=definition.effects.validated_replace(occurrences=(OccurrenceState(occurrence_id=oid,installation='removed',attachment='unattached'),),invalidates_action_keys=('join:'+jid,)))
    with pytest.raises(ValueError,match='open affected joints'):
        actions.build_catalogue(req.validated_replace(fragments=(fragment,),definitions=(*req.definitions,definition)))


def test_positive_recovery_opens_joint_and_keeps_completion_history():
    from work_instruction import assembly_loop as compiler, assembly_state as state
    from work_instruction.assembly_contracts import OccurrenceState, JointState
    req=sample.request(); oid=req.model.inputs.occurrences[0].occurrence_id; jid=req.model.joints[0].joint_id
    fragment=compiler.Fragment(record_id='removal',revision='1',semantic_key='remove-part',kind='remove',occurrence_ids=(oid,),joint_ids=(jid,),evidence=req.evidence)
    definition=sample.definition(fragment,req.model)
    definition=definition.validated_replace(effects=definition.effects.validated_replace(occurrences=(OccurrenceState(occurrence_id=oid,installation='removed',attachment='unattached'),),
        joints=(JointState(joint_id=jid,connection='open',inspection='unassessed'),),invalidates_action_keys=('join:'+jid,),
        invalidated_unit_ids=tuple(g.group_id for g in req.model.groups if oid in g.occurrence_ids)))
    check=definition.checks[0].validated_replace(scope=definition.checks[0].scope.validated_replace(targets=tuple(dict(kind='occurrence',target_id=o) for o in req.model.joints[0].occurrence_ids)))
    definition=definition.validated_replace(checks=(check,))
    plan=actions.build_catalogue(req.validated_replace(fragments=(fragment,),definitions=(*req.definitions,definition)))
    journal=state.new_journal(plan,sample.constraints(plan))
    for i,a in enumerate(plan.catalogue.actions):
        if a.kind in {'position','insert'}: journal,event=state.transition(journal,sample.packet(journal,a.record_id,'position-'+str(i))); assert event.outcome.outcome=='accepted'
    for kind in ('join','remove'):
        a=next(a for a in plan.catalogue.actions if a.kind==kind)
        journal,event=state.transition(journal,sample.packet(journal,a.record_id,kind)); assert event.outcome.outcome=='accepted'
    join=next(a for a in plan.catalogue.actions if a.kind=='join')
    assert journal.accepted.joints[0].connection=='open'
    assert next(p for p in journal.accepted.progress if p.action_id==join.record_id).status=='completed'
    assert join.as_reference() in journal.accepted.invalidated_actions


def test_timed_action_requires_bound_clock_evidence():
    from work_instruction import assembly_loop as compiler, assembly_state as state
    req=sample.request(); members=tuple(o.occurrence_id for o in req.model.inputs.occurrences)
    fragment=compiler.Fragment(record_id='timed-wait',revision='1',semantic_key='wait',kind='wait',occurrence_ids=members,evidence=req.evidence)
    definition=sample.definition(fragment,req.model).validated_replace(elapsed_seconds=5.,clock_requirement=req.evidence[0])
    plan=actions.build_catalogue(req.validated_replace(fragments=(fragment,),definitions=(*req.definitions,definition)))
    journal=state.new_journal(plan,sample.constraints(plan))
    for i,a in enumerate(plan.catalogue.actions):
        if a.kind in {'position','insert'}: journal,event=state.transition(journal,sample.packet(journal,a.record_id,'position-'+str(i)))
    action=next(a for a in plan.catalogue.actions if a.kind=='wait'); packet=sample.packet(journal,action.record_id,'waiting')
    unchanged,event=state.transition(journal,packet); assert event.outcome.outcome=='unresolved'
    template=packet.conditions[0]
    clock=template.validated_replace(record_id='clock-report',condition_id='elapsed:'+action.record_id,requirements=(req.evidence[0],),elapsed_seconds=5.,clock_basis='Explicit simulated planning clock with five seconds elapsed')
    updated,event=state.transition(journal,packet.validated_replace(conditions=(*packet.conditions,clock)))
    assert event.outcome.outcome=='accepted'


@pytest.mark.parametrize('mode',['preference','unselected_applicability'])
def test_nonmandatory_or_inactive_time_does_not_gate_transition(mode):
    from work_instruction import assembly_state as state, assembly_precedence as p
    plan=sample.plan(); positions=[a for a in plan.catalogue.actions if a.kind in {'position','insert'}]
    source=sample.refs.ref('optional-time'); predicate=sample.refs.ref('unselected-time-branch')
    rule=p.ConstraintRule(record_id='optional-time-rule',revision='1',before=positions[0].as_reference(),after=positions[1].as_reference(),
        kind='preference' if mode=='preference' else 'mandatory',status='active' if mode=='preference' else 'conditional',
        predicate=None if mode=='preference' else predicate,predicate_mode='applicability',elapsed_seconds=100.,phase='planning',evidence=(source,),reason='Optional/unselected time')
    journal=state.new_journal(plan,sample.constraints(rules=(rule,),evidence=(source,predicate)))
    journal,event=state.transition(journal,sample.packet(journal,positions[0].record_id,'first'))
    assert event.outcome.outcome=='accepted'
    journal,event=state.transition(journal,sample.packet(journal,positions[1].record_id,'second'))
    assert event.outcome.outcome=='accepted'


def test_compiler_constraints_preserve_unit_requirements_and_no_base_gate():
    from work_instruction import assembly_loop as compiler, assembly_precedence as p
    compilation=compiler.compile_subassemblies(sample.compiler_request())
    req=sample.raw_request().validated_replace(compilation=compilation)
    plan=actions.build_catalogue(req)
    result=p.normalize_plan(plan,compilation=compilation)
    assert result.constraints
    assert any(c.phase=='unresolved' for c in result.constraints)
    assert all('base completion' not in ' '.join(c.reasons) for c in result.constraints)
    assert plan.catalogue.model.groups
    assert p.normalize_plan(plan).constraints[0].status=='unresolved'


def test_unit_readiness_cannot_skip_internal_build_stage():
    with pytest.raises(ValueError,match='preceding stage'):
        actions.MilestoneDefinition(record_id='ready',revision='1',unit_id='unit',stage='ready_for_transfer',conditions=(sample.request().definitions[0].completion_conditions[0],))


def test_unit_recovery_requires_and_applies_readiness_invalidation():
    from work_instruction import assembly_loop as compiler, assembly_state as state
    from work_instruction.assembly_contracts import OccurrenceState, JointState
    compilation=compiler.compile_subassemblies(sample.compiler_request())
    unit=compilation.request.units.candidates[0]; req=sample.raw_request().validated_replace(compilation=compilation,evidence=sample.request().evidence)
    # Only define source position, join and finish fragments; other unsupported
    # requirements remain explicit and are not asserted to be completed.
    fragments=actions._fragments(req)
    definitions=[sample.definition(f,req.model) for f in fragments if f.kind in {'position','insert','join'}]
    finish=next(f for f in fragments if f.kind=='group_finish')
    d=sample.definition(finish,req.model)
    milestone=actions.MilestoneDefinition(record_id='unit-built',revision='1',unit_id=unit.scope_id,stage='internally_assembled',previous_stage='candidate',conditions=d.completion_conditions)
    d=d.validated_replace(effects=d.effects.validated_replace(milestones=(milestone,))); definitions.append(d)
    oid=unit.members[0]; jid=req.model.joints[0].joint_id
    removal=compiler.Fragment(record_id='unit-removal',revision='1',semantic_key='remove-unit-member',kind='remove',occurrence_ids=(oid,),joint_ids=(jid,),evidence=req.evidence)
    rd=sample.definition(removal,req.model)
    effects=rd.effects.validated_replace(occurrences=(OccurrenceState(occurrence_id=oid,installation='removed',attachment='unattached'),),
        joints=(JointState(joint_id=jid,connection='open',inspection='unassessed'),),invalidates_action_keys=(finish.semantic_key,),invalidated_unit_ids=(unit.scope_id,))
    check=rd.checks[0].validated_replace(scope=rd.checks[0].scope.validated_replace(targets=tuple(dict(kind='occurrence',target_id=o) for o in unit.members)))
    rd=rd.validated_replace(effects=effects,checks=(check,)); definitions.append(rd)
    plan=actions.build_catalogue(req.validated_replace(fragments=(removal,),definitions=tuple(definitions)))
    # Construct a branch to exercise this supported transition only. Whole-plan
    # completion remains blocked by the unclassified compiler criteria.
    journal=state.new_journal(plan,sample.constraints(plan))
    for i,a in enumerate(plan.catalogue.actions):
        if a.kind in {'position','insert'}: journal,event=state.transition(journal,sample.packet(journal,a.record_id,'p-'+str(i))); assert event.outcome.outcome=='accepted'
    for kind in ('join','group_finish','remove'):
        a=next(a for a in plan.catalogue.actions if a.kind==kind)
        journal,event=state.transition(journal,sample.packet(journal,a.record_id,kind)); assert event.outcome.outcome=='accepted'
    assert journal.accepted.milestones[0].status=='invalidated'
    bad=rd.validated_replace(effects=effects.validated_replace(invalidated_unit_ids=()))
    with pytest.raises(ValueError,match='every affected unit'):
        actions.build_catalogue(req.validated_replace(fragments=(removal,),definitions=tuple(bad if x==rd else x for x in definitions)))
