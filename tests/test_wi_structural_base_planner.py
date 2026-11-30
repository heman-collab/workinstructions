from functools import lru_cache
import json

import pytest
from work_instruction import structural_base_planner as planner
from work_instruction.assembly_contracts import RigidPose
import test_wi_joining_support_bridge as base_samples
import test_wi_joining_tooling_requirements as samples


@lru_cache(maxsize=1)
def request():
    source = planner.inputs.prepare_base_inputs(base_samples.request())
    policy = planner.CandidatePolicy(record_id="candidate-policy", revision="1", max_scopes=10, max_members_per_scope=10,
        max_candidates=50, max_axis_orientations=24, include_connection_alternatives=True, evidence=(samples.ref("candidate-policy-source"),))
    return planner.CandidateRequest(record_id="candidate-request", revision="1", inputs=source, policy=policy,
        evidence=policy.evidence, engine=planner.engine_stamp())


def test_source_occurrences_precede_labeled_cross_tree_alternative():
    req = request()
    result = planner.generate_base_candidates(req)
    originals = {o.original.original.occurrence_id for o in req.inputs.occurrences}
    assert len(result.candidates) == 3
    assert len(result.candidates[0].occurrence_ids) == len(result.candidates[1].occurrence_ids) == 1
    assert not result.candidates[0].alternative_group
    assert result.candidates[2].alternative_group and set(result.candidates[2].occurrence_ids) == originals
    assert result.candidates[2].origins[0].kind == "connection_alternative"
    assert result.stability == result.buildability == "not_assessed"
    assert result.request.inputs.status == "missing_or_conflicting_inputs"


def test_missing_geometry_does_not_invent_orientation_support():
    result = planner.generate_base_candidates(request())
    assert all(c.orientation.matrix == planner.IDENTITY for c in result.candidates)
    assert any("positioned envelopes" in o.reason for o in result.omissions)
    assert all(c.input_issues for c in result.candidates)


def test_axis_envelope_sampling_is_finite_unique_and_right_handed():
    rotations = planner._rotations((10.,20.,30.))
    assert len(rotations) == len(set(rotations)) == 24
    for matrix in rotations:
        assert RigidPose(parent_frame_id="world", child_frame_id="sample", matrix=matrix)
    # The first height is the shortest supplied envelope dimension, a sampling
    # order only. It says nothing about real contacts or stability.
    first = rotations[0]
    assert abs(first[8]) == 1.


def test_user_orientations_are_retained_and_duplicates_preserve_all_provenance():
    req = request()
    oid = req.inputs.occurrences[0].original.original.occurrence_id
    pose = RigidPose(parent_frame_id=req.inputs.request.analysis_frame_id, child_frame_id="user-frame", matrix=planner._rotations((10.,20.,30.))[0])
    declared = planner.UserOrientation(record_id="user-orientation", revision="1", occurrence_ids=(oid,), pose=pose,
        rationale="Supplied engineering start orientation", evidence=(samples.ref("orientation-source"),))
    duplicate = declared.validated_replace(record_id="duplicate-orientation")
    req = req.validated_replace(orientations=(declared,duplicate), evidence=(*req.evidence,*declared.evidence))
    result = planner.generate_base_candidates(req)
    matches = [c for c in result.candidates if c.occurrence_ids == (oid,) and c.orientation.matrix == pose.matrix]
    assert len(matches) == 1
    assert {r.record_id for r in matches[0].orientation_origins} >= {declared.record_id,duplicate.record_id}
    assert not result.unassessed_user_orientations


def test_same_scope_declared_alternative_deduplicates_without_hiding_rationale():
    req = request()
    members = tuple(o.original.original.occurrence_id for o in req.inputs.occurrences)
    declared = planner.AlternativeGroup(record_id="declared-group", revision="1", occurrence_ids=members,
        rationale="Explicit alternative grouping rationale", evidence=(samples.ref("group-source"),))
    result = planner.generate_base_candidates(req.validated_replace(alternatives=(declared,), evidence=(*req.evidence,*declared.evidence)))
    matches = [c for c in result.candidates if set(c.occurrence_ids) == set(members)]
    assert len(matches) == 1 and len(matches[0].origins) == 2
    assert any(o.rationale == declared.rationale for o in matches[0].origins)


def test_scope_candidate_and_membership_budgets_are_explicit():
    req = request()
    result = planner.generate_base_candidates(req.validated_replace(policy=req.policy.validated_replace(max_scopes=1,max_candidates=1)))
    assert len(result.candidates) == result.assessed_scopes == 1
    assert any("budget exhausted" in o.reason for o in result.omissions)
    limited = planner.generate_base_candidates(req.validated_replace(policy=req.policy.validated_replace(max_members_per_scope=1)))
    assert all(len(c.occurrence_ids) == 1 for c in limited.candidates)
    assert any("no truncated group" in o.reason for o in limited.omissions)


def test_unretained_user_orientation_is_reported_under_budget():
    req = request()
    oid = sorted(o.original.original.occurrence_id for o in req.inputs.occurrences)[-1]
    declared = planner.UserOrientation(record_id="later-orientation", revision="1", occurrence_ids=(oid,),
        pose=RigidPose(parent_frame_id=req.inputs.request.analysis_frame_id, child_frame_id="user", matrix=planner.IDENTITY),
        rationale="Explicit later member", evidence=(samples.ref("orientation-source"),))
    req = req.validated_replace(orientations=(declared,), evidence=(*req.evidence,*declared.evidence), policy=req.policy.validated_replace(max_scopes=1))
    assert planner.generate_base_candidates(req).unassessed_user_orientations == (declared.as_reference(),)


def test_unknown_members_and_stale_provenance_are_rejected():
    req = request()
    group = planner.AlternativeGroup(record_id="bad", revision="1", occurrence_ids=("unknown",), rationale="Unknown member", evidence=req.policy.evidence)
    with pytest.raises(ValueError): req.validated_replace(alternatives=(group,))
    with pytest.raises(ValueError): req.validated_replace(evidence=())


def test_replay_rejects_promoted_stability_and_tampered_members():
    req = request()
    result = planner.generate_base_candidates(req)
    assert planner.reload_candidates(result.model_dump_json(), req) == result
    forged = result.model_dump(mode="json")
    forged["candidates"][0]["occurrence_ids"] = ["unknown"]
    with pytest.raises(ValueError): planner.CandidateResult.model_validate_json(json.dumps(forged))
    forged = result.model_dump(mode="json"); forged["stability"] = "passed"
    with pytest.raises(ValueError): planner.CandidateResult.model_validate_json(json.dumps(forged))


def test_generation_never_dispatches_intake_or_physics(monkeypatch):
    req = request()
    def forbidden(*args, **kwargs): raise AssertionError("No upstream owner should be rerun")
    monkeypatch.setattr(planner.inputs, "prepare_base_inputs", forbidden)
    assert planner.generate_base_candidates(req).candidates


def test_answered_query_without_connection_evidence_does_not_create_group():
    answer = request().inputs.request.joining.validation.request.connections.answers[0]
    empty = answer.validated_replace(geometric_connections=(), native_connections=(),
        associated_fasteners=(), joining_overlays=())
    assert planner._connection_members(empty) == set()
    assert planner._connection_members(answer) == {answer.query.occurrence_a, answer.query.occurrence_b}
    assert planner._connection_members(answer.validated_replace(status="budget_exhausted")) == set()


def test_global_missing_context_is_not_hidden_by_candidate_packaging():
    req = request()
    result = planner.generate_base_candidates(req)
    issues = {i.message for i in req.inputs.issues}
    assert issues
    assert all(issues <= set(c.input_issues) for c in result.candidates)
