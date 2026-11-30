"""Independent Program34 regression: trajectory equality is not candidate identity."""
import pytest
import test_wi_action_motion_bridge as sample
from work_instruction import action_motion_bridge as study, state_motion_bridge as installation
from work_instruction import state_attachment_motion as mounting, state_execution_checks as execution
from work_instruction import assembly_motion_validator as engine


def test_exact_later_engine_candidate_with_identical_segments_keeps_provenance():
    req=sample.request();original=req.path.paths.candidates[0]
    later=original.validated_replace(record_id=original.record_id+':independent-source',rationale='Same path from separately identified source')
    paths=req.path.paths.validated_replace(candidates=(original,later))
    exe=req.path.execution.validated_replace(environment=req.path.execution.environment.validated_replace(path=paths.as_reference()))
    path=req.path.validated_replace(paths=paths,execution=exe)
    motion=installation.build_motion(path,later)
    native=req.engine_requests[0].validated_replace(motion=motion,paths=paths,environment=exe.environment,validation=execution.validation_request(exe))
    shared=installation.check_installation(path,engine.EngineAdapter((native,)))
    assert shared.receipt.outcome=='passed' and shared.selected_path==later.as_reference()
    diagnostic=req.validated_replace(path=path,engine_requests=(native,))
    result=study.study_motion(diagnostic)
    assert result.delegated==shared and result.engine_results[0].request==native.as_reference()
    altered=native.validated_replace(motion=motion.validated_replace(record_id='unbound-motion'))
    with pytest.raises(ValueError,match='exact shared adapter'):
        req.validated_replace(path=path,engine_requests=(altered,))


def test_exact_later_support_candidate_retains_original_report_and_missing_engine():
    supplied=sample.source.support_request();base=sample.source.mounting_request()
    original=base.paths.candidates[0]
    later=original.validated_replace(record_id=original.record_id+':independent-source',rationale='Same transfer with distinct provenance')
    paths=base.paths.validated_replace(candidates=(original,later))
    exe=supplied.execution.validated_replace(environment=supplied.execution.environment.validated_replace(path=paths.as_reference()))
    path=base.validated_replace(execution=exe,paths=paths)
    motion=mounting.build_motion(path,later)
    native=supplied.validated_replace(execution=exe,paths=paths,motion=motion)
    request=study.StudyRequest(record_id='duplicate-support-path',revision='1',path=path,support_requests=(native,),purpose='Exact support provenance regression',owner_sha256=study.owner_stamp())
    result=study.study_motion(request)
    assert len(result.support_results)==1 and result.support_results[0].request==native.as_reference()
    assert result.delegated.support_receipts==(result.support_results[0].receipt,)
    assert result.delegated.receipt.outcome=='unresolved' and not result.engine_results
    assert result.unassessed_support_requests==()
