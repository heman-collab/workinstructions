from functools import lru_cache
import json
import pytest
from work_instruction import subassembly_planner as units
from work_instruction.assembly_contracts import RigidPose, ValidationBundle, ValidationRequest, ValidationReceipt
import test_wi_base_selection as selection_samples
import test_wi_structural_base_planner as source
import test_wi_joining_tooling_requirements as samples


@lru_cache(maxsize=1)
def request():
    base = source.request().inputs.request
    handoff = units.joining.prepare_joining_handoff(base.joining.request.validated_replace(consumer=units.BUBBLE_NAME))
    policy = units.UnitPolicy(record_id="unit-policy",revision="1",max_units=10,max_members=10,max_alternatives=5,
        evidence=(samples.ref("unit-policy-source"),))
    return units.SubassemblyRequest(record_id="unit-request",revision="1",scene=base.scene,
        connections=handoff.validation.request.connections,joining=handoff,policy=policy,evidence=policy.evidence,owner_sha256=units.owner_stamp())


def test_flat_tree_alternatives_are_labeled_and_never_marked_built():
    req = request(); result = units.plan_subassemblies(req)
    assert len(result.candidates) == 1
    unit = result.candidates[0]
    assert unit.alternative and unit.source_members == ()
    assert set(unit.members) == {o.original.occurrence_id for o in req.scene.occurrences}
    assert unit.build_status == "candidate"
    assert unit.mount_status == unit.transfer_status == "not_assessed"
    assert set(unit.required_checks) == set(units.OWNERS)
    assert all(c.readiness == "required_not_physically_completed" for c in unit.criteria)
    assert unit.internal_joint_ids and not unit.boundary_joint_ids


def alternate(req, name="partial", members=None):
    members = members or (req.scene.occurrences[0].original.occurrence_id,)
    return units.Alternative(record_id=name,revision="1",original_root=None,occurrence_ids=members,
        rationale="Explicit partial-build alternative",evidence=(samples.ref("alternative-source"),))


def test_explicit_partial_boundary_preserves_joining_ownership():
    req = request(); alt = alternate(req)
    req = req.validated_replace(alternatives=(alt,),evidence=(*req.evidence,*alt.evidence))
    result = units.plan_subassemblies(req)
    partial = next(u for u in result.candidates if u.scope_id == alt.record_id)
    assert partial.boundary_joint_ids and partial.receiver_candidates
    assert not partial.internal_joint_ids
    assert result.request.joining == req.joining


def test_selected_overlapping_builds_cannot_double_allocate():
    req = request(); alt = alternate(req)
    req = req.validated_replace(alternatives=(alt,),evidence=(*req.evidence,*alt.evidence))
    result = units.plan_subassemblies(req)
    with pytest.raises(ValueError,match="double-allocate"):
        units.plan_subassemblies(req.validated_replace(selected_scope_ids=tuple(u.scope_id for u in result.candidates)))


def test_budget_omits_whole_alternative_not_members():
    req = request(); alt = alternate(req)
    req = req.validated_replace(alternatives=(alt,),evidence=(*req.evidence,*alt.evidence),policy=req.policy.validated_replace(max_units=1))
    result = units.plan_subassemblies(req)
    assert len(result.candidates) == 1 and result.omissions
    assert result.candidates[0].members == alt.occurrence_ids


def test_boundary_requires_each_occurrence_exactly_once():
    req = request(); unit = units.plan_subassemblies(req).candidates[0]
    intent = units.UnitIntent(record_id="intent",revision="1",scope_id=unit.scope_id,
        roles=(units.MemberRole(occurrence_id=unit.members[0],role="in_unit"),),evidence=(samples.ref("intent-source"),))
    with pytest.raises(ValueError,match="Every source/proposed"):
        units.plan_subassemblies(req.validated_replace(intents=(intent,),evidence=(*req.evidence,*intent.evidence)))
    with pytest.raises(ValueError): intent.validated_replace(roles=(*intent.roles,*intent.roles))


def test_pose_changes_invalidate_unit_target_without_changing_source_tree():
    req = request(); before = units.plan_subassemblies(req).candidates[0]
    pose = RigidPose(parent_frame_id=req.scene.request.catalog.request.structure.request.world_frame_id,
        child_frame_id="unit-build",matrix=units.structural.IDENTITY)
    intent = units.UnitIntent(record_id="intent",revision="1",scope_id=before.scope_id,roles=before.target.proposed_roles,
        build_pose=pose,evidence=(samples.ref("intent-source"),))
    after = units.plan_subassemblies(req.validated_replace(intents=(intent,),evidence=(*req.evidence,*intent.evidence))).candidates[0]
    assert after.target.as_reference() != before.target.as_reference()
    assert after.source_members == before.source_members and after.members == before.members
    assert "transfer" in after.required_checks


def test_receipts_are_bound_to_exact_target_phase_and_state():
    req = request(); before = units.plan_subassemblies(req).candidates[0]
    # Reuse structurally valid source-bound receipt construction from selection tests.
    fake_candidate = source.planner.BaseCandidate(record_id=before.target.record_id,revision=before.target.revision,
        occurrence_ids=before.members,origins=(),orientation=RigidPose(parent_frame_id="world",child_frame_id="unit",matrix=units.structural.IDENTITY),
        orientation_origins=(),orientation_basis=(),alternative_group=True,input_issues=())
    f,_ = selection_samples.feedback(selection_samples.request(),fake_candidate,"starting_group_build")
    bad = units.UnitFeedback(record_id="bad",revision="1",target=before.target.as_reference(),phase="internal_build",validation=f.validation)
    with pytest.raises(ValueError,match="another boundary/pose"):
        units.plan_subassemblies(req.validated_replace(feedback=(bad,)))


def test_missing_or_wrong_completion_owner_never_invents_cure():
    req = request(); unit = units.plan_subassemblies(req).candidates[0]
    assert all(c.kind != "cure" for c in unit.criteria)
    with pytest.raises(ValueError): units.CompletionCriterion(record_id="invented",revision="1",scope_id=unit.scope_id,
        kind="cure",owner_id="wi_independent",requirement=samples.ref("cure"),evidence=(samples.ref("unowned"),))


def test_added_completion_criterion_invalidates_unit_validation_target():
    req=request(); before=units.plan_subassemblies(req).candidates[0]
    criterion=units.CompletionCriterion(record_id="sourced-inspection",revision="1",scope_id=before.scope_id,
        kind="inspection",owner_id="wi_reviewed_joining",requirement=samples.ref("inspection-requirement"),evidence=(samples.ref("inspection-source"),))
    result=units.plan_subassemblies(req.validated_replace(completion=(criterion,),evidence=(*req.evidence,criterion.requirement,*criterion.evidence)))
    assert result.candidates[0].target.as_reference()!=before.target.as_reference()
    assert criterion in result.candidates[0].criteria


def native_feedback(req,target,phase,outcome="passed"):
    context=samples.context_for(req.joining.request.context,req.scene,req.joining,target)
    scope=dict(targets=tuple(dict(kind="occurrence",target_id=r.occurrence_id) for r in target.proposed_roles if r.role=="in_unit"),
        phases=(phase,),geometry_basis="nominal_only")
    validation=ValidationRequest(record_id=phase+":request",revision="1",context=context,action=target.as_reference(),
        before_state=target.receiving_state or samples.ref("build-state"),proposed_state=samples.ref("next-state"),
        checks=(dict(check_id=phase,owner_id=units.OWNERS[phase],required_basis="native_check",scope=scope),))
    receipt=ValidationReceipt(record_id=phase+":receipt",revision="1",context=context,validation_request=validation.as_reference(),
        check_id=phase,owner_id=units.OWNERS[phase],basis="native_check",outcome=outcome,coverage="full_requested_scope",scope=scope,
        original_artifacts=(),evidence=(samples.ref("native-unit-result"),),explanation="Synthetic owner report for binding/coverage tests")
    bundle=ValidationBundle(record_id=phase+":bundle",revision="1",context=context,request=validation,receipts=(receipt,),
        status="complete" if outcome=="passed" else "blocked")
    return units.UnitFeedback(record_id=phase+":feedback",revision="1",target=target.as_reference(),phase=phase,validation=bundle)


def test_independent_build_can_pass_without_receiving_base_or_mount_completion():
    req=request(); unit=units.plan_subassemblies(req).candidates[0]
    frame=req.scene.request.catalog.request.structure.request.world_frame_id
    pose=RigidPose(parent_frame_id=frame,child_frame_id="unit-build",matrix=units.structural.IDENTITY)
    intent=units.UnitIntent(record_id="intent",revision="1",scope_id=unit.scope_id,roles=unit.target.proposed_roles,
        build_pose=pose,evidence=(samples.ref("intent-source"),))
    req=req.validated_replace(intents=(intent,),evidence=(*req.evidence,*intent.evidence))
    unit=units.plan_subassemblies(req).candidates[0]
    feedback=tuple(native_feedback(req,unit.target,p) for p in ("internal_build","intermediate_support","tool_access","complete_unit_handling"))
    result=units.plan_subassemblies(req.validated_replace(feedback=feedback))
    assert result.candidates[0].build_status=="passed_under_stated_conditions"
    assert result.candidates[0].mount_status=="not_assessed"
    assert result.candidates[0].transfer_status=="not_assessed"


def test_transfer_receipt_does_not_hide_missing_transfer_pose():
    req=request(); unit=units.plan_subassemblies(req).candidates[0]
    result=units.plan_subassemblies(req.validated_replace(feedback=(native_feedback(req,unit.target,"transfer"),)))
    assert result.candidates[0].transfer_status=="unresolved"
    assert "transfer" in result.candidates[0].required_checks


def test_replay_and_promoted_build_status_rejected():
    req = request(); result = units.plan_subassemblies(req)
    assert units.reload_subassemblies(result.model_dump_json(),req) == result
    data=result.model_dump(mode="json"); data["candidates"][0]["build_status"]="passed_under_stated_conditions"
    with pytest.raises(ValueError): units.SubassemblyResult.model_validate_json(json.dumps(data))


def test_source_tree_first_with_actual_nested_scene(tmp_path):
    import test_wi_assembly_interfaces as query_samples
    sample = query_samples.prepared(tmp_path,nested=True,snapshot=request().connections.request.settings)
    queried = units.connections.query_connections(sample.request)
    validator = units.joining.validator
    members = tuple(o.original.occurrence_id for o in sample.scene.result.occurrences)
    spec = validator.JoiningSpecification(record_id="nested-spec",revision="1",joint_id="nested-joint",query_ids=("pair",),
        occurrence_ids=members,method=None,method_status="unresolved",source_bindings=sample.request.context.sources,
        evidence=(),intended_behavior="unresolved",behavior_evidence=(),requirements_complete=None,requirements_basis=(),tooling=None)
    context = samples.context_for(sample.request.context,queried)
    validation = validator.ValidationRequest(record_id="nested-validation",revision="1",context=context,connections=queried,
        specifications=(spec,),settings=sample.request.settings,engine=validator.engine_stamp())
    handoff_request = units.joining.JoiningHandoffRequest(record_id="nested-handoff",revision="1",planning_request=context.request,
        context=context,validation_request=validation,consumer=units.BUBBLE_NAME,engine=units.joining.engine_stamp())
    handoff = units.joining.prepare_joining_handoff(handoff_request)
    req = request().validated_replace(scene=sample.scene.result,connections=queried,joining=handoff)
    result = units.plan_subassemblies(req)
    assert len(result.candidates) == 1 and not result.candidates[0].alternative
    assert set(result.candidates[0].source_members) == set(members)
    assert result.candidates[0].members == result.candidates[0].source_members
    assert result.candidates[0].source_root in members
    limited = units.plan_subassemblies(req.validated_replace(policy=req.policy.validated_replace(max_members=1)))
    assert not limited.candidates and limited.omissions
    failed=native_feedback(req,result.candidates[0].target,"internal_build","failed")
    alternatives=units.plan_subassemblies(req.validated_replace(feedback=(failed,)))
    assert alternatives.candidates[0].build_status=="blocked"
    assert any(u.alternative and u.removed and u.source_members==result.candidates[0].source_members for u in alternatives.candidates[1:])
