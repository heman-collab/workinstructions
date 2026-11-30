"""Standalone studies must use the real shared paths and retain exact evidence."""
from functools import lru_cache
import pytest
from work_instruction import action_motion_bridge as study, assembly_motion_validator as engine
from work_instruction import state_motion_bridge as installation, state_attachment_motion as mounting, assembly_state
import test_wi_validation_programs as source


@lru_cache(maxsize=1)
def request():
    er=source.motion_request();base=source.installation_sample.request()
    exe=base.execution.validated_replace(dependencies=(*base.execution.dependencies,engine.engine_revision(),er.policy.as_reference(),er.phase_plan.as_reference(),*(g.as_reference() for g in er.geometry)))
    path=base.validated_replace(execution=exe,clearance_policy=(er.policy.as_reference(),),engine_revision=engine.engine_revision())
    return study.StudyRequest(record_id='standalone-study',revision='1',path=path,engine_requests=(er,),purpose='Synthetic qualified-box diagnostic only',owner_sha256=study.owner_stamp())


def test_diagnostic_delegates_exact_path_and_retains_original_engine_report(monkeypatch):
    req=request();original=installation.check_installation;calls=[]
    def spy(path,engine=None): calls.append(path);return original(path,engine)
    monkeypatch.setattr(installation,'check_installation',spy)
    monkeypatch.setattr(assembly_state,'transition',lambda *a,**kw:pytest.fail('Diagnostic cannot accept state'))
    result=study.study_motion(req)
    assert calls==[req.path] and result.delegated.receipt.outcome=='passed'
    assert result.delegated.receipt==result.engine_results[0].assessment.receipt
    assert result.engine_results[0].request==req.engine_requests[0].as_reference()
    assert result.request.path.execution.journal==req.path.execution.journal and not result.release_authorized
    assert result.delegated.omitted_paths and not result.unassessed_engine_requests


def test_missing_capability_and_geometry_remain_unresolved():
    req=request();result=study.study_motion(req.validated_replace(engine_requests=()))
    assert result.delegated.receipt.outcome=='unresolved' and not result.engine_results
    no_geometry=req.engine_requests[0].validated_replace(geometry=())
    result=study.study_motion(req.validated_replace(engine_requests=(no_geometry,)))
    assert result.delegated.receipt.outcome=='unresolved' and result.engine_results[0].limitations


def test_study_reuse_rejects_changed_settings_policy_and_tampered_results():
    req=request();result=study.study_motion(req)
    assert study.verified_study(result,req)==result
    changed=req.validated_replace(purpose='Different diagnostic request')
    with pytest.raises(ValueError,match='changed'):study.verified_study(result,changed)
    with pytest.raises(ValueError,match='exact shared adapter'):
        req.validated_replace(path=req.path.validated_replace(max_attempts=1))
    tampered=result.model_dump(mode='json');tampered['engine_results']=[]
    with pytest.raises(ValueError,match='Altered'):study.verified_study(tampered,req)
    study._RESULTS.clear()
    with pytest.raises(ValueError,match='cold'):study.verified_study(result,req)
    assert study.reload_study(result.model_dump_json(),req)==result


def test_mounting_uses_shared_owner_and_keeps_missing_support_explicit(monkeypatch):
    req=study.StudyRequest(record_id='unit-study',revision='1',path=source.mounting_request(),purpose='Unit diagnostic',owner_sha256=study.owner_stamp())
    calls=[];original=mounting.check_mounting
    def spy(*args):calls.append(args[0]);return original(*args)
    monkeypatch.setattr(mounting,'check_mounting',spy)
    result=study.study_motion(req)
    assert calls==[req.path] and result.delegated.receipt.outcome=='unresolved'
    assert result.delegated.attempts and not result.support_results
    assert result.authority=='diagnostic_only_no_state_update_or_execution_approval'


def test_source_change_invalidates_cached_diagnostic(monkeypatch):
    req=request();result=study.study_motion(req)
    monkeypatch.setattr(engine,'owner_stamp',lambda:'0'*64)
    with pytest.raises(ValueError):study.verified_study(result,req)
