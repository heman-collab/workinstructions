"""Program 34: standalone diagnostics delegated to the existing motion owners."""
from __future__ import annotations
from collections import OrderedDict
from hashlib import sha256
from pathlib import Path
from threading import RLock
from typing import Literal
from pydantic import model_validator
from . import state_motion_bridge as installation, state_attachment_motion as mounting
from . import assembly_motion_validator as engine, state_support_bridge as support
from . import state_execution_checks as execution
from .assembly_contracts import VersionedRecord
from .contract_core import Sha256, Text, canonical_json_bytes, unique

OWNER_ID='wi_action_motion'
_RESULTS=OrderedDict()
_LOCK=RLock()


def owner_stamp():
    return sha256(Path(__file__).read_bytes()+''.join(m.owner_stamp() for m in (installation,mounting,engine,support,execution)).encode()).hexdigest()


def _key(value):
    return sha256(canonical_json_bytes(value.model_dump(mode='json') if hasattr(value,'model_dump') else value)).hexdigest()


class StudyRequest(VersionedRecord):
    path: installation.InstallationRequest | mounting.MountingRequest
    engine_requests: tuple[engine.EngineRequest,...] = ()
    support_requests: tuple[support.SupportRequest,...] = ()
    purpose: Text
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256!=owner_stamp(): raise ValueError('Stale diagnostic adapter or shared validation owner')
        path=self.path;vreq=execution.validation_request(path.execution)
        unique((r.record_id for r in self.engine_requests),'diagnostic engine request IDs')
        unique((r.motion.fingerprint() for r in self.engine_requests),'diagnostic engine paths')
        unique((r.record_id for r in self.support_requests),'diagnostic support request IDs')
        unique((r.motion.fingerprint() if r.motion else None for r in self.support_requests),'diagnostic support paths')
        build=installation.build_motion if isinstance(path,installation.InstallationRequest) else mounting.build_motion
        # Requests are original inputs, never a newly inferred scene, path or
        # obstacle set. Missing inputs leave the delegated owner unresolved.
        for r in self.engine_requests:
            if r.validation!=vreq or r.environment!=path.execution.environment or r.paths!=path.paths or r.check_id!=path.check_id:
                raise ValueError('Diagnostic engine input differs from exact action/state/environment/path/settings')
            if path.engine_revision!=engine.engine_revision() or r.policy.as_reference() not in path.clearance_policy:
                raise ValueError('Diagnostic engine/clearance revision mismatch')
            if not any(build(path,p)==r.motion for p in path.paths.candidates if p.segments==r.motion.segments):
                raise ValueError('Diagnostic engine motion is not the exact shared adapter request')
        for r in self.support_requests:
            if not isinstance(path,mounting.MountingRequest): raise ValueError('Installation-only study cannot attach mounting support')
            if r.execution!=path.execution or r.paths!=path.paths or r.check_id!=path.support_check_id or r.motion is None:
                raise ValueError('Diagnostic support differs from exact mounting proposal/path')
            if not any(build(path,p)==r.motion for p in path.paths.candidates if p.segments==r.motion.segments):
                raise ValueError('Diagnostic support motion is not the exact shared adapter request')
        return self


class StudyResult(VersionedRecord):
    request: StudyRequest
    delegated: installation.InstallationResult | mounting.MountingResult
    engine_results: tuple[engine.EngineResult,...]
    support_results: tuple[support.SupportResult,...]
    unassessed_engine_requests: tuple[Text,...]
    unassessed_support_requests: tuple[Text,...]
    authority: Literal['diagnostic_only_no_state_update_or_execution_approval']='diagnostic_only_no_state_update_or_execution_approval'
    release_authorized: Literal[False]=False


def study_motion(request):
    request=StudyRequest.model_validate(request)
    adapter=engine.EngineAdapter(request.engine_requests) if request.engine_requests else None
    supports=[]
    def check_support(motion,vreq,check):
        matches=[r for r in request.support_requests if r.motion==motion and execution.validation_request(r.execution)==vreq and r.check_id==check.check_id]
        if len(matches)!=1: raise ValueError('No unique exact diagnostic support input')
        result=support.check_support(matches[0]);supports.append(result);return result.receipt
    if isinstance(request.path,installation.InstallationRequest):
        delegated=installation.check_installation(request.path,adapter)
    else:
        delegated=mounting.check_mounting(request.path,adapter,check_support if request.support_requests else None)
    engines=tuple(adapter.results) if adapter is not None else ()
    result=StudyResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request,delegated=delegated,
        engine_results=engines,support_results=tuple(supports),
        unassessed_engine_requests=tuple(r.record_id for r in request.engine_requests if r.as_reference() not in {x.request for x in engines}),
        unassessed_support_requests=tuple(r.record_id for r in request.support_requests if r.as_reference() not in {x.request for x in supports}))
    with _LOCK:
        _RESULTS[_key(result)]=result
        while len(_RESULTS)>128: _RESULTS.popitem(last=False)
    return result


def verified_study(value,current_request):
    current=StudyRequest.model_validate(current_request)
    with _LOCK: result=_RESULTS.get(_key(value))
    if result is None or result.request!=current: raise ValueError('Altered/cold diagnostic result or changed source/action/state/path/settings')
    return result


def reload_study(serialized,current_request):
    saved=StudyResult.model_validate_json(serialized)
    if saved.request!=current_request or saved!=study_motion(current_request): raise ValueError('Changed diagnostic inputs or altered saved evidence')
    return verified_study(saved,current_request)
