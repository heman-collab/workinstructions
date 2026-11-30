import pytest
from work_instruction import start_position_planner as starts
from work_instruction.assembly_contracts import OccurrencePose
import test_wi_state_execution_checks as execution_sample
import test_wi_search_program_samples as sample


def request(execution=None):
    execution=execution or execution_sample.request(); env=execution.environment
    moving=tuple(o for o in env.objects if o.disposition=='moving'); frame=moving[0].placement.parent_frame_id
    evidence=(sample.source.refs.ref('declared-staging-policy'),)
    approach=starts.Approach(record_id='approach-x',revision='1',source_hypothesis=sample.source.refs.ref('supplied-x-axis'),
        frame_id=frame,direction=(1.,0.,0.),evidence=evidence)
    envelopes=tuple(starts.Envelope(record_id=o.object_id+':box',revision='1',object_id=o.object_id,geometry=o.geometry,placement=o.placement,
        minimum_local_mm=(-1.,-2.,-3.),maximum_local_mm=(1.,2.,3.),evidence=evidence) for o in env.objects if o.disposition in {'included','moving'})
    policy=starts.StartPolicy(record_id='start-policy',revision='1',clearance_mm=2.,minimum_travel_mm=10.,maximum_travel_mm=100.,
        additional_travel_mm=(0.,5.),max_attempts=5,supported_motion_types=('translation',),evidence=evidence)
    space=starts.SpaceLimit(record_id='work-envelope',revision='1',frame_id=frame,minimum_mm=(-1000.,-1000.,-1000.),
        maximum_mm=(1000.,1000.,1000.),kind='workspace',evidence=evidence)
    return starts.StartRequest(record_id='starts',revision='1',context=env.context,action=env.action,before_state=env.before_state,
        proposed_state=env.proposed_state,environment=env,targets=tuple(OccurrencePose(occurrence_id=o.object_id,placement=o.placement) for o in moving),
        approaches=(approach,),envelopes=envelopes,space_limits=(space,),
        space_nonrequirements=tuple(starts.SpaceNonrequirement(kind=k,reason='Synthetic fixture declares no separate space restriction',evidence=evidence)
            for k in sorted(starts.SPACE_KINDS-{'workspace'})),policy=policy,holding_conditions=(),owner_sha256=starts.owner_stamp())


def test_translation_preserves_targets_frames_and_explicit_distances():
    req=request(); result=starts.generate_starts(req)
    assert [c.travel_mm for c in result.candidates]==[10.,15.]
    assert not result.collision_approval
    for c in result.candidates:
        assert c.segment.end_poses==req.targets
        for before,after in zip(c.segment.start_poses,c.segment.end_poses):
            assert before.placement.child_frame_id==after.placement.child_frame_id
            assert before.placement.matrix[3]==after.placement.matrix[3]-c.travel_mm
    assert starts.verify_result(result)==result


def test_missing_policies_axes_and_workspace_remain_explicit():
    req=request()
    assert starts.generate_starts(req.validated_replace(approaches=())).status=='missing_inputs'
    missing=req.validated_replace(policy=req.policy.validated_replace(clearance_mm=None))
    assert starts.generate_starts(missing).status=='missing_inputs'
    result=starts.generate_starts(req.validated_replace(space_limits=()))
    assert result.candidates and any('Unmodeled' in x for x in result.limitations)


def test_budget_and_space_limits_never_claim_impossibility():
    req=request(); bounded=req.validated_replace(policy=req.policy.validated_replace(max_attempts=1))
    result=starts.generate_starts(bounded)
    assert result.attempts==1 and len(result.candidates)==1 and result.omissions
    space=req.space_limits[0].validated_replace(minimum_mm=(0.,0.,0.),maximum_mm=(0.,0.,0.))
    result=starts.generate_starts(req.validated_replace(space_limits=(space,)))
    assert result.status=='bounded_exhausted' and not result.candidates and result.omissions


def test_duplicate_approach_retains_sources_and_stale_geometry_rejects():
    req=request(); other=req.approaches[0].validated_replace(record_id='same-axis-other-source',source_hypothesis=sample.source.refs.ref('other-axis'))
    result=starts.generate_starts(req.validated_replace(approaches=(*req.approaches,other)))
    assert len(result.candidates)==2 and len(result.candidates[0].approaches)==2
    with pytest.raises(ValueError,match='exact included/moving'):
        req.validated_replace(envelopes=(req.envelopes[0].validated_replace(geometry=sample.source.refs.ref('stale-shape')),))
    with pytest.raises(ValueError,match='Altered'):
        starts.verify_result(result.validated_replace(candidates=()))


def test_rotated_local_box_is_transformed_once():
    req=request(); e=req.envelopes[0]
    m=(0.,-1.,0.,10.,1.,0.,0.,20.,0.,0.,1.,30.,0.,0.,0.,1.)
    e=e.validated_replace(placement=e.placement.validated_replace(matrix=m))
    corners=starts.world_corners(e)
    assert min(p[0] for p in corners)==8. and max(p[0] for p in corners)==12.
    assert min(p[1] for p in corners)==19. and max(p[1] for p in corners)==21.
