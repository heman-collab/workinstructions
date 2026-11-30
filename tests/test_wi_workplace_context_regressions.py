"""Station-level operation scope checks; no new workplace/safety semantics."""
from dataclasses import replace

import pytest

import operation_context as ops
import workplace_context as wp
import test_wi_workplace_context as samples
import test_wi_complete_contracts as shared
from work_instruction.contract_core import canonical_json_bytes
from work_instruction.plan import OwnerPayload


def station_request(request, station_id="station-1", phase="assembly"):
    station=request.scope.station.validated_replace(target_id=station_id)
    scope=request.scope.validated_replace(level="station",station=station,task=None,task_phase=phase)
    record=request.records[0].validated_replace(scope=scope,
        details=request.records[0].details.validated_replace(subject=station))
    return request.validated_replace(scope=scope,records=[record])


def changed_operations(inv,request,change):
    dependency=inv.call.dependencies[0]
    previous=ops.OperationContextResult.model_validate_json(dependency.payloads[0].data_json)
    operation=ops.normalize_operations(previous.request.validated_replace(declarations=change(previous.request.declarations)))
    payload=OwnerPayload(record_id="updated-operations",revision="2",owner_schema=ops.SCHEMA,
        data_json=canonical_json_bytes(operation.model_dump(mode="json")).decode(),evidence=[operation.as_reference()])
    dependency=dependency.validated_replace(payloads=[payload],context_ready=operation.status=="normalized",
        outcome="succeeded" if operation.status=="normalized" else "needs_information")
    inv=replace(inv,call=inv.call.validated_replace(dependencies=[dependency]))
    request=request.validated_replace(operation_context=operation.as_reference(),invocation=inv.call.as_reference())
    return inv,request


def response(inv,request):
    return wp.bind_workplace_context(lambda _:request,projection_revision="scope-regression").run(inv).result


@pytest.mark.parametrize("round",["early_context","state_context"])
@pytest.mark.parametrize("station,phase",[("station-2",None),("station-1","different-phase")])
def test_station_only_requests_reject_known_station_or_phase_mismatch(tmp_path,round,station,phase):
    inv,request=samples.operation_handoff(samples.invocation(tmp_path,round))
    request=station_request(request,station,phase)
    assert request.scope.task is None
    with pytest.raises(ValueError,match="station/phase"):
        response(inv,request)


@pytest.mark.parametrize("phase",[None,"assembly"])
def test_matching_station_accepts_optional_matching_phase_without_inventing_task(tmp_path,phase):
    inv,request=samples.operation_handoff(samples.invocation(tmp_path,"state_context"))
    request=station_request(request,phase=phase)
    result=response(inv,request)
    assert result.outcome=="succeeded" and result.context_ready
    payload=wp.WorkplaceContextResult.model_validate_json(result.payloads[0].data_json)
    assert payload.request.scope.task is None and payload.request.scope.task_phase==phase


def test_station_comparison_uses_exact_identity_owner_not_display_id(tmp_path):
    inv,request=samples.operation_handoff(samples.invocation(tmp_path,"state_context"))
    request=station_request(request)
    alias=shared.ref("different-station-owner")
    extra=wp.WorkplaceInput(record=alias,kind="site_record",sources=inv.call.context.sources,
        entities=[wp.EntityKey(kind="station",target_id="station-1")])
    wrong=request.scope.station.validated_replace(owner=alias)
    scope=request.scope.validated_replace(station=wrong)
    record=request.records[0].validated_replace(scope=scope,details=request.records[0].details.validated_replace(subject=wrong))
    request=request.validated_replace(inputs=[*request.inputs,extra],scope=scope,records=[record])
    with pytest.raises(ValueError,match="station/phase"):
        response(inv,request)


@pytest.mark.parametrize("station,phase,accepted",[("station-1","inspection",False),("station-2","inspection",True),
    ("station-1","assembly",True),("station-2",None,True)])
def test_station_and_phase_must_match_the_same_operation(tmp_path,station,phase,accepted):
    inv,request=samples.operation_handoff(samples.invocation(tmp_path,"state_context"))
    def add_other(declarations):
        original=declarations[0]
        second=original.validated_replace(record_id="inspection-operation",station=original.station.validated_replace(target_id="station-2"),
            action=original.action.validated_replace(target_id="inspect"),task_phase="inspection")
        return (*declarations,second)
    inv,request=changed_operations(inv,request,add_other)
    request=station_request(request,station,phase)
    if accepted:
        assert response(inv,request).context_ready
    else:
        with pytest.raises(ValueError,match="station/phase"):
            response(inv,request)


@pytest.mark.parametrize("round",["early_context","state_context"])
def test_site_wide_context_is_not_forced_to_bind_a_station_or_task(tmp_path,round):
    inv,request=samples.operation_handoff(samples.invocation(tmp_path,round))
    scope=wp.WorkplaceScope(level="site",site=request.scope.site)
    record=request.records[0].validated_replace(scope=scope,details=request.records[0].details.validated_replace(subject=scope.site))
    request=request.validated_replace(scope=scope,records=[record])
    result=response(inv,request)
    assert result.context_ready and result.outcome=="succeeded"


@pytest.mark.parametrize("missing",["no_declarations","station","phase"])
def test_early_station_context_survives_operation_facts_not_yet_available(tmp_path,missing):
    inv,request=samples.operation_handoff(samples.invocation(tmp_path,"early_context"))
    def remove_fact(declarations):
        if missing=="no_declarations": return ()
        return (declarations[0].validated_replace(**({"station":None} if missing=="station" else {"task_phase":None})),)
    inv,request=changed_operations(inv,request,remove_fact)
    request=station_request(request)
    assert response(inv,request).context_ready


@pytest.mark.parametrize("missing",["station","phase"])
def test_later_station_context_cannot_claim_a_match_to_unknown_operation_scope(tmp_path,missing):
    inv,request=samples.operation_handoff(samples.invocation(tmp_path,"state_context"))
    inv,request=changed_operations(inv,request,lambda ds:(ds[0].validated_replace(
        **({"station":None} if missing=="station" else {"task_phase":None})),))
    request=station_request(request)
    with pytest.raises(ValueError,match="station/phase"):
        response(inv,request)


def test_early_station_context_without_an_operation_payload_is_unchanged(tmp_path):
    inv=samples.invocation(tmp_path,"early_context")
    request=samples.projection(inv)
    assert request.operation_context is None
    assert response(inv,request).context_ready
