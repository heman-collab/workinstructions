"""Independent Program 13 regressions using real owner-produced selections.

These cases reproduce review findings 13.2 and 13.3. They never construct or
patch a SelectionResult to bypass the selection/support/source owners.
"""
import pytest

from work_instruction import support_prerequisite_bridge as bridge
import test_wi_support_prerequisite_bridge as bridge_samples
import test_wi_base_selection as selection_samples
import test_wi_action_program_samples as action_samples


def test_selected_base_orientation_must_retain_parent_frame():
    original = bridge_samples.request()
    physics = bridge.selection.physics
    structural = physics.candidates
    old_inventory = original.selection.request.support.request.inventory
    old_inputs = old_inventory.request.inputs
    other_frame = next(
        frame.frame_id for frame in old_inputs.request.scene.model.frames
        if frame.frame_id != old_inputs.request.analysis_frame_id
    )

    # An explicitly different, declared analysis frame produces a new valid
    # inventory and unresolved support analysis. Equal matrix values do not
    # make a transformation in this frame equal to a world-frame transform.
    inputs = structural.inputs.prepare_base_inputs(
        old_inputs.request.validated_replace(analysis_frame_id=other_frame)
    )
    inventory = structural.generate_base_candidates(
        old_inventory.request.validated_replace(inputs=inputs)
    )
    support = physics.evaluate_support(
        original.selection.request.support.request.validated_replace(
            inventory=inventory, analyses=()
        )
    )
    selection = bridge.selection.select_base(
        original.selection.request.validated_replace(support=support)
    )
    selected = next(
        candidate for candidate in inventory.candidates
        if candidate.as_reference() == selection.selected_candidate
    )
    assert selected.orientation.matrix == original.plan.orientation.matrix
    assert selected.orientation.parent_frame_id != original.plan.orientation.parent_frame_id
    assert bridge.selection.verified_result(selection) == selection

    with pytest.raises(ValueError, match="orientation/frame"):
        original.validated_replace(selection=selection)


def test_all_blocked_candidates_keep_explicit_missing_selection_obligation():
    original = bridge_samples.request()
    candidates = original.selection.request.support.request.inventory.candidates
    feedback_and_states = tuple(
        selection_samples.feedback(
            original.selection.request, candidate, "sequence", "failed"
        )
        for candidate in candidates
    )
    selection = bridge.selection.select_base(
        original.selection.request.validated_replace(
            feedback=tuple(feedback for feedback, _ in feedback_and_states),
            states=tuple(state for _, state in feedback_and_states),
        )
    )
    assert selection.status == "blocked"
    assert selection.selected_candidate is None
    assert selection.ranked
    assert bridge.selection.verified_result(selection) == selection

    request = original.validated_replace(selection=selection)
    result = bridge.handoff_prerequisites(request)
    missing = tuple(
        requirement for requirement in result.requirements
        if requirement.status == "unresolved"
        and "No selected base" in requirement.reason
    )
    assert len(missing) == 1
    assert missing[0].candidate == selection.as_reference()
    assert missing[0].before is None and missing[0].after is None
    assert all(
        requirement.status == "conditional"
        for requirement in result.requirements if requirement not in missing
    )

    # The missing-selection obligation must also retain supplied receiver
    # scope, without inventing executable action IDs or gating every build.
    dependent = next(
        action for action in request.plan.catalogue.actions if action.kind == "join"
    ).as_reference()
    candidate = candidates[0]
    positions = tuple(
        action.as_reference() for action in request.plan.catalogue.actions
        if action.kind in {"position", "insert"}
        and set(candidate.occurrence_ids).intersection(
            use.occurrence_id for use in action.occurrences
        )
    )
    evidence = (action_samples.refs.ref("independent-review-receiver-mapping"),)
    mapping = bridge.BaseActionMapping(
        candidate=candidate.as_reference(), positioning=positions,
        completion=(), dependent_actions=(dependent,), evidence=evidence,
    )
    scoped = bridge.handoff_prerequisites(
        request.validated_replace(mappings=(mapping,), evidence=evidence)
    )
    missing = next(
        requirement for requirement in scoped.requirements
        if requirement.status == "unresolved"
        and "No selected base" in requirement.reason
    )
    assert dependent in missing.affected_actions
    assert set(missing.affected_actions) <= {
        action.as_reference() for action in request.plan.catalogue.actions
    }


def test_stale_mapping_diagnostic_still_blocks_its_affected_receiver():
    from work_instruction import assembly_precedence as prerequisites
    from work_instruction.assembly_contracts import AssemblyAction
    import test_wi_complete_contracts as contracts

    catalogue = contracts.catalogue().validated_replace(actions=tuple(
        AssemblyAction(record_id=name, revision="1", kind="readiness_check",
                       occurrences=(), authored_by="owner", provenance="owner_defined")
        for name in ("position", "mount")
    ))
    position, mount = catalogue.actions
    source = contracts.ref("mapping-source")
    rule = prerequisites.ConstraintRule(
        record_id="stale-positioning-mapping", revision="1", before=None,
        after=position.as_reference().validated_replace(revision="old"),
        status="unresolved", phase="planning", scope_mode="affected_actions",
        affected_actions=(mount.as_reference(),), evidence=(source,),
        reason="Unknown/stale canonical positioning mapping",
    )
    result = prerequisites.normalize_constraints(prerequisites.ConstraintRequest(
        record_id="stale-mapping-prerequisites", revision="1", catalogue=catalogue,
        rules=(rule,), evidence=(source,), owner_sha256=prerequisites.owner_stamp(),
    ))
    assert result.constraints[0].status == "unresolved"
    assert mount.record_id not in prerequisites.ready_frontier(result)
