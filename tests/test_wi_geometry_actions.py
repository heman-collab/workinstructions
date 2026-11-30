from functools import lru_cache
import json
import pytest
from work_instruction import geometry_actions as actions
from work_instruction.assembly_contracts import RigidPose
import test_wi_structural_base_planner as source
import test_wi_joining_tooling_requirements as samples


def request(connection=None):
    connection = connection or source.request().inputs.request.joining.validation.request.connections
    scene = connection.request.scene
    world = scene.request.catalog.request.structure.request.world_frame_id
    orientation = actions.OrientationInput(record_id="orientation",revision="1",scene=scene.as_reference(),
        pose=RigidPose(parent_frame_id=world,child_frame_id="oriented-assembly",matrix=actions.queries.IDENTITY),
        evidence=(samples.ref("orientation-source"),))
    scope = actions.ActionScope(record_id="moving-unit",revision="1",occurrence_ids=tuple(o.original.occurrence_id for o in scene.occurrences),
        query_ids=tuple(a.query.query_id for a in connection.answers),evidence=(samples.ref("scope-source"),))
    policy = actions.GeometryPolicy(record_id="geometry-policy",revision="1",max_scopes=10,max_directions=50,evidence=(samples.ref("geometry-policy-source"),))
    return actions.GeometryRequest(record_id="geometry-request",revision="1",connections=connection,orientation=orientation,
        scopes=(scope,),policy=policy,evidence=(*orientation.evidence,*scope.evidence,*policy.evidence),owner_sha256=actions.owner_stamp())


@pytest.fixture(scope="module")
def hardware(tmp_path_factory):
    import test_wi_assembly_interfaces as queries
    sample = queries.prepared(tmp_path_factory.mktemp("geometry-actions"),shape=queries.mating_samples.pin_and_hole(),
        translations=((0.,0.,0.),(0.,0.,0.)),with_hardware=True,with_locations=True)
    return actions.queries.query_connections(sample.request)


def test_missing_axes_retains_final_poses_without_inventing_normals():
    result = actions.generate_geometry_actions(request())
    assert result.scopes[0].targets and not result.scopes[0].approaches
    assert any("no published directional axes" in issue for issue in result.scopes[0].issues)
    assert all(t.source_final_pose == t.oriented_final_pose for t in result.scopes[0].targets)


def test_cad_bridge_supplies_backend_scopes_budget_and_source_orientation():
    from work_instruction.cad_weld_draft import action_request
    connection=request().connections
    result=actions.generate_geometry_actions(action_request(connection))
    assert len(result.scopes)==len(connection.request.scene.occurrences)
    assert all(t.source_final_pose==t.oriented_final_pose for s in result.scopes for t in s.targets)
    assert result.request.policy.max_scopes==len(result.scopes)


def test_real_published_axes_are_deduplicated_without_losing_provenance(hardware):
    req = request(hardware)
    result = actions.generate_geometry_actions(req)
    approaches = result.scopes[0].approaches
    assert approaches
    assert len({a.direction for a in approaches}) == len(approaches)
    retained = {(p.query_id,p.original.feature_id,p.original.fastener_occurrence_id,p.sign) for a in approaches for p in a.sources}
    expected = {(a.query.query_id,axis.feature_id,axis.fastener_occurrence_id,sign) for a in hardware.answers for axis in a.axes for sign in (-1,1)}
    assert retained == expected
    assert all(a.authority == "approach_direction_hypothesis_not_validated_motion" for a in approaches)


def test_rotation_and_translation_apply_once_to_poses_and_axes(hardware):
    req = request(hardware)
    transform = (0.,-1.,0.,100., 1.,0.,0.,200., 0.,0.,1.,300., 0.,0.,0.,1.)
    req = req.validated_replace(orientation=req.orientation.validated_replace(pose=req.orientation.pose.validated_replace(matrix=transform)))
    result = actions.generate_geometry_actions(req)
    for target in result.scopes[0].targets:
        expected = actions.queries._product(transform,target.source_final_pose.matrix)
        assert target.oriented_final_pose.matrix == pytest.approx(expected)
    for approach in result.scopes[0].approaches:
        for p in approach.sources:
            original = p.original
            expected = actions.queries._point(transform,original.direction,True)
            assert approach.direction == pytest.approx(tuple(p.sign*x for x in expected))
            assert p.oriented_origin_mm == pytest.approx(actions.queries._point(transform,original.origin_mm))


def test_query_local_frame_then_selected_orientation_are_composed(hardware):
    axis = hardware.answers[0].axes[0]
    local_to_world = (0.,0.,1.,10., 0.,1.,0.,20., -1.,0.,0.,30., 0.,0.,0.,1.)
    selected = (0.,-1.,0.,100., 1.,0.,0.,200., 0.,0.,1.,300., 0.,0.,0.,1.)
    origin,direction = actions.oriented_axis(axis,local_to_world,selected)
    composed = actions.queries._product(selected,local_to_world)
    assert origin == pytest.approx(actions.queries._point(composed,axis.origin_mm))
    assert direction == pytest.approx(actions.queries._point(composed,axis.direction,True))


def test_intermediate_pose_kept_distinct_and_already_oriented_not_rotated_again():
    req = request(); scene = req.connections.request.scene; row = scene.occurrences[0]
    transform = (0.,-1.,0.,100., 1.,0.,0.,200., 0.,0.,1.,300., 0.,0.,0.,1.)
    req = req.validated_replace(orientation=req.orientation.validated_replace(pose=req.orientation.pose.validated_replace(matrix=transform)))
    declared = actions.IntermediatePose(record_id="build-pose",revision="1",scope_id=req.scopes[0].record_id,
        occurrence_id=row.original.occurrence_id,phase="build",coordinate_basis="already_oriented_world",
        pose=row.world_geometry_pose,evidence=(samples.ref("build-source"),))
    result = actions.generate_geometry_actions(req.validated_replace(intermediate=(declared,),evidence=(*req.evidence,*declared.evidence)))
    target = result.scopes[0].targets[0]
    assert target.build_pose == declared.pose
    assert target.oriented_final_pose != target.build_pose
    assert target.source_final_pose == row.world_geometry_pose
    assert target.transfer_pose is None


def test_scope_and_direction_budgets_are_explicit(hardware):
    req = request(hardware)
    other = req.scopes[0].validated_replace(record_id="second-scope")
    req = req.validated_replace(scopes=(*req.scopes,other),policy=req.policy.validated_replace(max_scopes=1,max_directions=1))
    result = actions.generate_geometry_actions(req)
    assert len(result.scopes)==1 and len(result.scopes[0].approaches)==1
    assert any("scope budget" in o for o in result.omissions)
    assert any("direction budget" in o for o in result.omissions)


def test_stale_scene_unknown_scope_and_pose_frames_rejected():
    req=request()
    with pytest.raises(ValueError): req.validated_replace(orientation=req.orientation.validated_replace(scene=samples.ref("other")))
    with pytest.raises(ValueError): req.validated_replace(scopes=(req.scopes[0].validated_replace(occurrence_ids=("unknown",)),))
    with pytest.raises(ValueError): req.validated_replace(scopes=(req.scopes[0].validated_replace(query_ids=("unknown",)),))


def test_no_geometry_recognition_joining_or_motion_dispatch(monkeypatch):
    req = request()
    def forbidden(*args,**kwargs): raise AssertionError("Geometry actions must consume published records only")
    monkeypatch.setattr(actions.queries,"query_connections",forbidden)
    assert actions.generate_geometry_actions(req).scopes


def test_replay_and_tampered_final_pose_rejected():
    req=request(); result=actions.generate_geometry_actions(req)
    assert actions.reload_geometry_actions(result.model_dump_json(),req)==result
    data=result.model_dump(mode="json"); data["scopes"][0]["targets"][0]["oriented_final_pose"]["matrix"][3]+=1.
    with pytest.raises(ValueError): actions.GeometryResult.model_validate_json(json.dumps(data))
