"""Reproduced independent-review defects for Programs 6-10."""
import pytest
from work_instruction import base_support_planner as support, base_selection as selection
import test_wi_base_support_planner as physics
import test_wi_base_selection as ranking
import test_wi_joining_tooling_requirements as samples


@pytest.mark.parametrize("contact,loads,regime", [
    (dict(qualification=None),(dict(point=(20.,0.,10.)),),"static"),
    ({},(dict(point=(20.,0.,10.)),),"dynamic"),
    (dict(model="rolling",polygon_mm=()),(dict(force=(60.,0.,-100.)),),"static")])
def test_review_7_1_inapplicable_physics_does_not_prove_infeasibility(contact,loads,regime):
    result=support.evaluate_static(physics.contact(**contact),physics.policy(),tuple(physics.load(**l) for l in loads),regime)
    assert any(c.status=="failed" for c in result.checks)
    assert result.status=="unresolved"


def test_review_7_2_policy_self_reference_cannot_contradict_record():
    req=physics.request()
    req=req.validated_replace(evidence=(*req.evidence,req.policy.as_reference()))
    with pytest.raises(ValueError,match="current evidence reference"):
        req.validated_replace(policy=req.policy.validated_replace(minimum_margin_mm=0.))


def test_review_8_1_receipt_cannot_be_rewrapped_for_changed_support():
    req=ranking.request(); candidate=req.support.request.inventory.candidates[0]
    f,state=ranking.feedback(req,candidate,"starting_group_build")
    changed=support.evaluate_support(req.support.request.validated_replace(revision="2"))
    with pytest.raises(ValueError,match="support or candidate binding"):
        req.validated_replace(support=changed,feedback=(f.validated_replace(support=changed.as_reference()),),states=(state,))


def test_review_8_1_missing_inherited_receipt_context_rejected():
    req=ranking.request(); candidate=req.support.request.inventory.candidates[0]
    f,state=ranking.feedback(req,candidate,"starting_group_build")
    bundle=f.validation; context=bundle.context.validated_replace(dependencies=(),settings=())
    vr=bundle.request.validated_replace(context=context)
    receipts=tuple(r.validated_replace(context=context,validation_request=vr.as_reference()) for r in bundle.receipts)
    stripped=bundle.validated_replace(context=context,request=vr,receipts=receipts)
    with pytest.raises(ValueError,match="inherited context"):
        req.validated_replace(feedback=(f.validated_replace(validation=stripped),),states=(state,))


def test_review_8_2_blocked_envelope_without_failed_check_stays_unknown():
    req=ranking.request(); candidate=req.support.request.inventory.candidates[0]
    f,state=ranking.feedback(req,candidate,"starting_group_build","unresolved")
    f=f.validated_replace(validation=f.validation.validated_replace(status="blocked"))
    result=selection.select_base(req.validated_replace(feedback=(f,),states=(state,)))
    row=next(r for r in result.ranked if r.candidate==candidate.as_reference())
    assert row.downstream_status=="unresolved" and row.eligibility=="provisional"


def test_review_8_2_proposal_failure_does_not_exclude_candidate():
    req=ranking.request(); candidate=req.support.request.inventory.candidates[0]
    f,state=ranking.feedback(req,candidate,"starting_group_build","failed")
    receipt=f.validation.receipts[0].validated_replace(basis="proposal",evidence=())
    f=f.validated_replace(validation=f.validation.validated_replace(receipts=(receipt,)))
    result=selection.select_base(req.validated_replace(feedback=(f,),states=(state,)))
    assert next(r for r in result.ranked if r.candidate==candidate.as_reference()).eligibility=="provisional"


def priority_request():
    import test_wi_subassembly_planner as u
    from work_instruction.assembly_contracts import RigidPose,ValidationRequest,ValidationReceipt,ValidationBundle
    req=u.request(); unit=u.units.plan_subassemblies(req).candidates[0]
    frame=req.scene.request.catalog.request.structure.request.world_frame_id
    pose=RigidPose(parent_frame_id=frame,child_frame_id="unit-frame",matrix=u.units.structural.IDENTITY)
    intent=u.units.UnitIntent(record_id="priority-intent",revision="1",scope_id=unit.scope_id,roles=unit.target.proposed_roles,
        build_pose=pose,transfer_pose=pose,mount_pose=pose,receiving_state=samples.ref("receiver"),evidence=(samples.ref("intent-source"),))
    req=req.validated_replace(intents=(intent,),evidence=(*req.evidence,*intent.evidence))
    unit=u.units.plan_subassemblies(req).candidates[0]
    context=samples.context_for(req.joining.request.context,req.scene,req.joining,unit.target)
    scope=dict(targets=tuple(dict(kind="occurrence",target_id=o) for o in unit.members),
        phases=("receiving_access_after_mount",),geometry_basis="nominal_only")
    vr=ValidationRequest(record_id="priority-request",revision="1",context=context,action=samples.ref("receiving-operation"),
        before_state=intent.receiving_state,proposed_state=samples.ref("receiver-after"),environment=(unit.target.as_reference(),),
        checks=(dict(check_id="access",owner_id="wi_state_motion",required_basis="native_check",scope=scope),))
    receipt=ValidationReceipt(record_id="priority-receipt",revision="1",context=context,validation_request=vr.as_reference(),
        check_id="access",owner_id="wi_state_motion",basis="native_check",outcome="failed",coverage="full_requested_scope",scope=scope,
        original_artifacts=(),evidence=(samples.ref("native-obstruction"),),explanation="Synthetic native obstruction reference")
    bundle=ValidationBundle(record_id="priority-bundle",revision="1",context=context,request=vr,receipts=(receipt,),status="blocked")
    priority=u.units.PriorityEvidence(record_id="priority",revision="1",scope_id=unit.scope_id,target=unit.target.as_reference(),
        receiving_operation=vr.action,receiving_state=intent.receiving_state,alternatives=(bundle,),evidence=(samples.ref("priority-source"),))
    return req.validated_replace(priority_evidence=(priority,),evidence=(*req.evidence,*priority.evidence)),unit


def test_review_9_1_priority_cannot_survive_changed_mount_pose():
    import test_wi_subassembly_planner as u
    req,unit=priority_request()
    assert u.units.plan_subassemblies(req).candidates[0].receiving_priorities
    intent=req.intents[0]; matrix=list(intent.mount_pose.matrix); matrix[3]+=1000.
    changed=intent.validated_replace(mount_pose=intent.mount_pose.validated_replace(matrix=tuple(matrix)))
    with pytest.raises(ValueError,match="stale unit"):
        u.units.plan_subassemblies(req.validated_replace(intents=(changed,)))


def test_review_9_1_outer_priority_cannot_rebind_old_native_request():
    import test_wi_subassembly_planner as u
    req,unit=priority_request(); original=req.priority_evidence[0]
    intent=req.intents[0]; matrix=list(intent.mount_pose.matrix); matrix[3]+=1000.
    changed=intent.validated_replace(mount_pose=intent.mount_pose.validated_replace(matrix=tuple(matrix)))
    revised=req.validated_replace(intents=(changed,),priority_evidence=())
    target=u.units.plan_subassemblies(revised).candidates[0].target
    with pytest.raises(ValueError,match="source, target or inherited context"):
        u.units.plan_subassemblies(revised.validated_replace(priority_evidence=(original.validated_replace(target=target.as_reference()),)))


def test_review_9_2_proposal_failure_neither_prioritizes_nor_blocks():
    import test_wi_subassembly_planner as u
    req,unit=priority_request(); priority=req.priority_evidence[0]; bundle=priority.alternatives[0]
    proposed=bundle.validated_replace(receipts=(bundle.receipts[0].validated_replace(basis="proposal"),))
    result=u.units.plan_subassemblies(req.validated_replace(priority_evidence=(priority.validated_replace(alternatives=(proposed,)),)))
    assert not result.candidates[0].receiving_priorities
    f=u.native_feedback(req,unit.target,"internal_build","failed")
    f=f.validated_replace(validation=f.validation.validated_replace(receipts=(f.validation.receipts[0].validated_replace(basis="proposal",evidence=()),)))
    assert u.units.plan_subassemblies(req.validated_replace(feedback=(f,))).candidates[0].build_status=="unresolved"


def test_review_9_3_source_generated_and_declared_scope_ids_are_unique():
    import test_wi_subassembly_planner as u
    req=u.request(); unit=u.units.plan_subassemblies(req).candidates[0]
    alt=u.alternate(req,name=unit.scope_id,members=unit.members[:1])
    with pytest.raises(ValueError,match="scope identities"):
        u.units.plan_subassemblies(req.validated_replace(alternatives=(alt,),evidence=(*req.evidence,*alt.evidence)))


def test_review_9_4_transfer_cannot_switch_unit_frame_identity():
    req,unit=priority_request(); intent=req.intents[0]
    with pytest.raises(ValueError,match="same explicit unit frame"):
        intent.validated_replace(transfer_pose=intent.transfer_pose.validated_replace(child_frame_id="unrelated-frame"))


def test_local_geometry_policy_binding_matches_current_record():
    import test_wi_geometry_actions as g
    req=g.request()
    req=req.validated_replace(evidence=(*req.evidence,req.policy.as_reference()))
    with pytest.raises(ValueError,match="current evidence reference"):
        req.validated_replace(policy=req.policy.validated_replace(max_directions=1))


def test_all_five_consumers_reuse_verified_joining_without_semantic_replay(monkeypatch):
    import test_wi_structural_base_planner as s
    import test_wi_subassembly_planner as u
    import test_wi_geometry_actions as g
    requests=(s.request(),physics.request(),ranking.request(),u.request(),g.request())
    def forbidden(*args,**kwargs): raise AssertionError("Downstream consumer replayed joining semantics")
    monkeypatch.setattr(s.planner.inputs.joining_owner.validator,"_derive",forbidden)
    owners=(s.planner.generate_base_candidates,support.evaluate_support,selection.select_base,u.units.plan_subassemblies,g.actions.generate_geometry_actions)
    for owner,request in zip(owners,requests): assert owner(request)


def test_review_7_followup_unknown_fixture_reaction_cannot_prove_failure():
    # Pure owner reference-case inputs isolate the statics aggregation. These
    # stand-ins are never serialized as source-verified production evidence.
    from types import SimpleNamespace as NS
    candidate=physics.source.planner.BaseCandidate(record_id="candidate",revision="1",occurrence_ids=("part",),origins=(),
        orientation=physics.source.planner.RigidPose(parent_frame_id="world",child_frame_id="base",matrix=physics.source.planner.IDENTITY),
        orientation_origins=(),orientation_basis=(),alternative_group=False,input_issues=())
    load=physics.load((1000.,0.,0.),(0.,0.,1000.))
    fixture=support.FixtureReaction(record_id="fixture",revision="1",asset=samples.ref("asset"),availability="unknown",
        reaction=load,force_capacity_n=1000.,moment_capacity_n_mm=0.,verification=None,evidence=(samples.ref("fixture-source"),))
    case=support.LoadCase(record_id="case",revision="1",regime="static",loads=(),fixtures=(fixture,),
        external_load_basis="Reference case",evidence=(samples.ref("case-source"),))
    analysis=support.CandidateAnalysis(record_id="analysis",revision="1",candidate=candidate.as_reference(),contact=physics.contact(),
        cases=(case,),evidence=(samples.ref("analysis-source"),))
    row=NS(original=NS(original=NS(occurrence_id="part",definition_id="definition",child_occurrence_ids=())),
        mass_kg=NS(value=10.),centre_of_mass=NS(frame_id="world",coordinates_mm=(0.,0.,10.)))
    inputs=NS(occurrences=(row,),issues=(),as_reference=lambda:samples.ref("inputs"),
        gravity_conversion=NS(quantity=NS(normalized=NS(value=10.))),
        request=NS(properties=NS(kernel=NS(definitions=(NS(definition_id="definition",status="measured",solid_count=1),))),
            joining=NS(joints=(),validation=NS(request=NS(specifications=()))),load_transfer=(),gravity=NS(direction=(0.,0.,-1.))))
    request=NS(inventory=NS(request=NS(inputs=inputs),candidates=(candidate,)),analyses=(analysis,),policy=physics.policy(),revision="1",max_cases=1)
    result=support._derive(request)[0]
    assert result.status=="unresolved"
    assert any(c.status=="failed" for c in result.cases[0].checks)
    with pytest.raises(ValueError,match="physical load identities"):
        case.validated_replace(loads=(load,))
    with pytest.raises(ValueError,match="physical static load identities"):
        support.evaluate_static(physics.contact(),physics.policy(),(load,load))


def test_review_7_2_contact_self_reference_cannot_contradict_friction():
    req=physics.request(); c=physics.contact(frame_id=req.inventory.request.inputs.request.analysis_frame_id,
        geometry=req.inventory.request.inputs.request.scene.as_reference())
    case=support.LoadCase(record_id="contact-case",revision="1",regime="static",loads=(),external_load_basis="Reference no external loads",
        evidence=(samples.ref("case-source"),))
    analysis=support.CandidateAnalysis(record_id="contact-analysis",revision="1",candidate=req.inventory.candidates[0].as_reference(),
        contact=c,cases=(case,),evidence=(samples.ref("analysis-source"),))
    req=req.validated_replace(analyses=(analysis,),evidence=(*req.evidence,c.as_reference(),*c.evidence,c.qualification,*case.evidence,*analysis.evidence))
    with pytest.raises(ValueError,match="current evidence reference"):
        req.validated_replace(analyses=(analysis.validated_replace(contact=c.validated_replace(friction_coefficient=100.)),))
