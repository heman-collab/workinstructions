"""Supplied workplace facts/validity tests; no live verification or safety models."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import workplace_context as wp
import test_wi_complete_contracts as shared
from work_instruction.assembly_measurements import MeasurementObservation,QuantityTarget

DATE = datetime(2026,11,25,tzinfo=timezone.utc)
NOW = DATE + timedelta(days=1)


def entity(kind,identity,owner=None):
    return wp.EntityReference(kind=kind,target_id=identity,owner=owner or shared.ref("site-record"))


def scope(**changes):
    return wp.WorkplaceScope(level="station",site=entity("site","site-1"),station=entity("station","station-1")).validated_replace(**changes)


def record(identity="ventilation",details=None,**changes):
    return wp.WorkplaceRecord(record_id=identity,revision="1",source=shared.ref("site-record"),provider_id="site-provider",
        scope=scope(),condition_basis="planned",condition_scope="production configuration A",
        validity=wp.ValidityWindow(assessed_at=DATE,basis="Supplied site record validity",expires_at=DATE+timedelta(days=30)),
        details=details or wp.FactDetails(category="ventilation",property="system",subject=entity("station","station-1"),value="Specified system V1")).validated_replace(**changes)


def request(records=None,**changes):
    ctx=shared.context()
    inputs=[wp.WorkplaceInput(record=shared.ref("site-record"),kind="site_record",sources=ctx.sources,entities=[
        wp.EntityKey(kind=k,target_id=i) for k,i in (("site","site-1"),("station","station-1"),("station","station-2"),
            ("action","position"),("action","inspect"),("environment","bay"),("product","product-1"))])]
    inputs.extend(wp.WorkplaceInput(record=shared.ref(name),kind=kind,sources=ctx.sources) for name,kind in (
        ("provider","provider_record"),("report","assessment"),("review","assessment"),("sds","sds"),("geometry","cad")))
    return wp.WorkplaceContextRequest(record_id="workplace-request",revision="1",context=ctx,as_of=NOW,scope=scope(),inputs=inputs,
        providers=[wp.EvidenceProvider(provider_id="site-provider",role="Responsible site evidence provider",record=shared.ref("provider"),
            responsibility_scope=wp.WorkplaceScope(level="site",site=entity("site","site-1")))],
        records=records if records is not None else [record()]).validated_replace(**changes)


def codes(result): return {i.code for i in result.issues}


def measurement(value=12.,unit="in",identity="clearance"):
    return MeasurementObservation(record_id=identity,revision="1",value=value,unit=unit,quantity_kind="length",
        attribution=dict(subject_id="station-1",role="access_width",purpose="physical_value",basis="declared access envelope",
            sources=[shared.ref("site-record")],evidence_status="declared"))


def measured(value=12.,unit="in",identity="width",**changes):
    return record(identity,details=wp.FactDetails(category="space",property="access_width",subject=entity("station","station-1"),
        measurement=measurement(value,unit,identity),target=QuantityTarget(quantity_kind="length",unit="mm"))).validated_replace(**changes)


def test_current_supplied_facts_remain_unauthenticated_and_not_safety_acceptance():
    req=request()
    result=wp.normalize_workplace_context(req)
    assert result.status=="normalized"
    assert result.records[0].validity_status=="current_by_supplied_record"
    assert result.records[0].status=="usable_supplied_context"
    assert result.evidence_authentication==result.live_verification==result.safety_assessment=="not_performed"
    assert result.request==req
    assert wp.WorkplaceContextResult.model_validate_json(result.model_dump_json())==result
    assert wp.normalize_workplace_context(req).fingerprint()==result.fingerprint()


@pytest.mark.parametrize("category",["location","jurisdiction","industry","ventilation","combustibles","access","environment","operating_condition","restriction"])
def test_supplied_site_fact_categories_are_preserved(category):
    supplied=record(details=wp.FactDetails(category=category,property="supplied_value",subject=entity("station","station-1"),value="Explicit source declaration"))
    result=wp.normalize_workplace_context(request([supplied]))
    assert result.status=="normalized" and result.request.records[0]==supplied


@pytest.mark.parametrize("basis",["planned","declared","observed"])
def test_condition_basis_is_preserved_without_promotion(basis):
    supplied=record(condition_basis=basis,observed_at=DATE if basis=="observed" else None)
    assert wp.normalize_workplace_context(request([supplied])).request.records[0].condition_basis==basis


@pytest.mark.parametrize("change,status,code",[
    (dict(assessed_at=None),"unknown","unknown_validity"),
    (dict(basis=None),"unknown","unknown_validity"),
    (dict(expires_at=None),"unknown","unknown_validity"),
    (dict(expires_at=NOW),"expired","expired_evidence"),
    (dict(valid_from=NOW+timedelta(days=1)),"not_yet_valid","not_yet_valid"),
    (dict(assessed_at=NOW+timedelta(days=1)),"unknown","future_or_inconsistent_time"),
    (dict(expires_at=DATE-timedelta(days=1)),"conflicting","conflicting_validity"),
])
def test_missing_expired_future_and_contradictory_validity_remain_unresolved(change,status,code):
    r=record()
    result=wp.normalize_workplace_context(request([r.validated_replace(validity=r.validity.validated_replace(**change))]))
    assert result.status=="needs_information" and result.records[0].validity_status==status and code in codes(result)


@pytest.mark.parametrize("case",["missing","future","after_assessment"])
def test_observed_facts_require_coherent_observation_time(case):
    observed={"missing":None,"future":NOW+timedelta(days=1),"after_assessment":DATE+timedelta(hours=1)}[case]
    result=wp.normalize_workplace_context(request([record(condition_basis="observed",observed_at=observed)]))
    assert result.status=="needs_information"


def test_timezone_is_required_and_equivalent_instants_are_normalized():
    with pytest.raises(ValidationError): request(as_of=NOW.replace(tzinfo=None))
    assert request(as_of=NOW.astimezone(timezone(timedelta(hours=-5)))).fingerprint()==request().fingerprint()


@pytest.mark.parametrize("state,evidence,code",[("unknown",True,"unknown_validity_condition"),
    ("violated",True,"validity_condition_changed"),("satisfied",False,"unknown_validity_condition")])
def test_validity_conditions_do_not_become_satisfied_from_labels_alone(state,evidence,code):
    r=record()
    condition=wp.ValidityCondition(name="configuration",description="Ventilation configuration unchanged",status=state,
        evidence=[shared.ref("report")] if evidence else [])
    result=wp.normalize_workplace_context(request([r.validated_replace(validity=r.validity.validated_replace(conditions=[condition]))]))
    assert code in codes(result) and result.status=="needs_information"


def test_trigger_only_validity_is_snapshot_bound_and_changes_require_review():
    r=record()
    trigger=wp.ReviewTrigger(trigger_id="process-change",description="Review after process/site changes",status="clear",checked_at=NOW,evidence=[shared.ref("report")])
    r=r.validated_replace(validity=r.validity.validated_replace(expires_at=None,review_triggers=[trigger]))
    result=wp.normalize_workplace_context(request([r]))
    assert result.status=="normalized"
    assert "unresolved_review_trigger" in codes(wp.normalize_workplace_context(request([r],as_of=NOW+timedelta(seconds=1))))
    for state in ("unknown","triggered"):
        changed=r.validated_replace(validity=r.validity.validated_replace(review_triggers=[trigger.validated_replace(status=state)]))
        assert wp.normalize_workplace_context(request([changed])).status=="needs_information"


@pytest.mark.parametrize("change",["missing_provider","wrong_responsibility","cad_observed","stale_source","stale_artifact","wrong_identity","wrong_subject"])
def test_identity_provider_and_cad_evidence_boundaries(change):
    req=request()
    if change=="missing_provider": req=req.validated_replace(providers=[])
    if change=="wrong_responsibility":
        provider=req.providers[0].validated_replace(responsibility_scope=scope(station=entity("station","station-2")))
        req=req.validated_replace(providers=[provider])
    if change=="cad_observed":
        req=req.validated_replace(inputs=[req.inputs[0].validated_replace(kind="cad"),*req.inputs[1:]],
            records=[record(condition_basis="observed",observed_at=DATE)])
    if change in {"missing_provider","wrong_responsibility","cad_observed"}:
        assert wp.normalize_workplace_context(req).status=="needs_information"
        return
    data=req.model_dump(mode="json")
    if change=="stale_source": data["inputs"][0]["sources"][0]["revision"]="old"
    if change=="stale_artifact": data["records"][0]["source"]["record_sha256"]="b"*64
    if change=="wrong_identity": data["records"][0]["scope"]["station"]["target_id"]="unknown-station"
    if change=="wrong_subject": data["records"][0]["details"]["subject"]["target_id"]="station-2"
    with pytest.raises(ValidationError): wp.normalize_workplace_context(data)


def test_outside_scope_records_remain_history_and_cannot_fill_required_facts():
    other=record("other",scope=scope(station=entity("station","station-2")),details=wp.FactDetails(category="ventilation",property="system",
        subject=entity("station","station-2"),value="Other station system"))
    result=wp.normalize_workplace_context(request([record(),other]))
    assert result.status=="normalized" and result.records[1].status=="outside_scope"
    required=wp.RequiredFact(category="ventilation",property="system",subject=entity("station","station-1"),condition_basis="observed",condition_scope="production configuration A")
    missing=wp.normalize_workplace_context(request([other],required_facts=[required]))
    assert "missing_required_fact" in codes(missing)


def test_no_records_and_incomplete_task_scope_are_not_ready():
    assert "missing_workplace_records" in codes(wp.normalize_workplace_context(request([])))
    assert "missing_request_scope" in codes(wp.normalize_workplace_context(request(scope=scope(level="task"))))


def test_units_preserve_source_meaning_and_ignore_only_conversion_roundoff():
    first,second=measured(),measured(304.8,"mm","width-2")
    result=wp.normalize_workplace_context(request([first,second]))
    assert result.status=="normalized" and not result.conflicts
    assert result.records[0].conversion.quantity.original.unit=="in"
    assert result.records[0].conversion.validation_scope=="units_only"
    different=wp.normalize_workplace_context(request([first,measured(304.800000001,"mm","width-2")]))
    assert different.conflicts and different.status=="needs_information"


@pytest.mark.parametrize("change,code",[(dict(unit=None),"missing_unit"),(dict(value=None),"missing_value"),
    (dict(unit="kg"),"unit_conversion_error"),(dict(unresolved_reason="Provider reports conflicting evidence"),"unresolved_measurement_evidence"),
    (dict(value=None,representation="range",supplied_expression="10 to 12 in"),"unsupported_representation")])
def test_quantity_unknowns_remain_explicit(change,code):
    r=measured()
    r=r.validated_replace(details=r.details.validated_replace(measurement=r.details.measurement.validated_replace(**change)))
    result=wp.normalize_workplace_context(request([r]))
    assert result.status=="needs_information" and code in codes(result)


def test_missing_unit_target_unsupported_model_and_source_conflicts_are_retained():
    r=measured()
    r=r.validated_replace(details=r.details.validated_replace(target=None,unsupported_reason="No supported exposure model supplied"),
        missing_facts=["Missing exposure sampling basis"],conflicting_facts=["Conflicting provider readings"])
    assert {"missing_unit_target","unsupported_fact","source_missing_fact","source_conflict"} <= codes(wp.normalize_workplace_context(request([r])))


def test_conflicting_text_facts_are_not_resolved_by_selection_or_planned_observed_merging():
    first=record()
    second=record("second",details=first.details.validated_replace(value="Different system V2"))
    result=wp.normalize_workplace_context(request([first,second]))
    assert result.conflicts[0].records==(first.as_reference(),second.as_reference())
    assert all(o.status=="unresolved" for o in result.records)
    observed=second.validated_replace(condition_basis="observed",observed_at=DATE)
    assert not wp.normalize_workplace_context(request([first,observed])).conflicts


def chemical(**changes):
    return record("chemical",details=wp.ChemicalDetails(product=entity("product","product-1"),product_identifier="Supplier product 123",
        manufacturer="Supplied manufacturer",chemical_identity="Supplied mixture identity",sds=shared.ref("sds"),
        operating_exposure_conditions=["Declared application method and duration"])).validated_replace(**changes)


def test_actual_product_and_sds_are_required_and_retained_for_chemical_facts():
    fact=record("chemical-use",details=wp.FactDetails(category="chemical",property="application",subject=entity("station","station-1"),
        product=entity("product","product-1"),value="Supplied application conditions"))
    result=wp.normalize_workplace_context(request([chemical(),fact]))
    assert result.status=="normalized"
    assert result.request.records[0].details.operating_exposure_conditions
    assert "unresolved_product_context" in codes(wp.normalize_workplace_context(request([fact])))
    missing=chemical().validated_replace(details=chemical().details.validated_replace(product_identifier=None,sds=None))
    assert "missing_product_or_sds" in codes(wp.normalize_workplace_context(request([missing,fact])))
    generic=fact.validated_replace(details=fact.details.validated_replace(product=None))
    assert "missing_chemical_identity" in codes(wp.normalize_workplace_context(request([generic])))


@pytest.mark.parametrize("availability",["available","unavailable","excluded","unsupported"])
def test_environment_geometry_scope_and_exclusions_are_preserved(availability):
    detail=wp.GeometryDetails(environment=entity("environment","bay"),geometry=shared.ref("geometry") if availability=="available" else None,
        availability=availability,explanation="Supplied geometry coverage",restrictions=["Supplied surface/access restriction"])
    result=wp.normalize_workplace_context(request([record("environment",details=detail)]))
    assert result.request.records[0].details==detail
    assert result.status==("normalized" if availability=="available" else "needs_information")


def assessment(**changes):
    return wp.AssessmentDetails(assessment_type="hazard",declared_status="assessed",covered_scope=["ordinary_task"],
        evidence=[shared.ref("report")],review=shared.ref("review"),review_scope="Only the listed task and station",
        relevant_changes=["Record reorientation changes"],nonroutine_work=["Supplied rework scope"],
        operating_exposure_conditions=["Supplied duration and operating conditions"]).validated_replace(**changes)


def test_reviewed_assessments_preserve_covered_unassessed_and_nonroutine_scope():
    complete=wp.normalize_workplace_context(request([record("assessment",details=assessment())]))
    assert complete.records[0].assessment_scope=="assessed_as_supplied"
    assert complete.safety_assessment=="not_performed"
    partial=wp.normalize_workplace_context(request([record("assessment",details=assessment(unassessed_scope=["changed_process"],unsupported_scope=["exposure_model"]))]))
    assert partial.records[0].assessment_scope=="partially_assessed" and partial.status=="needs_information"
    assert partial.request.records[0].details.nonroutine_work==("Supplied rework scope",)


@pytest.mark.parametrize("changes",[dict(evidence=[]),dict(review=None),dict(review_scope=None),dict(covered_scope=[]),dict(declared_status="unassessed"),dict(declared_status="unsupported")])
def test_assessment_labels_alone_do_not_establish_assessed_evidence(changes):
    result=wp.normalize_workplace_context(request([record("assessment",details=assessment(**changes))]))
    assert result.status=="needs_information"
    assert result.records[0].assessment_scope in {"unassessed","unsupported"}


def readiness(**changes):
    return wp.ReadinessDetails(evidence_type="permit",requirement_id="site-permit",applicability="applicable",applicability_basis="Supplied task/site applicability",
        applicability_evidence=[shared.ref("review")],declared_status="passed as submitted",evidence=[shared.ref("report")]).validated_replace(**changes)


@pytest.mark.parametrize("kind",["training","qualification","permit","inspection","exposure"])
def test_readiness_types_preserve_dates_applicability_and_provider_without_authentication(kind):
    result=wp.normalize_workplace_context(request([record("readiness",details=readiness(evidence_type=kind))]))
    assert result.status=="normalized" and result.evidence_authentication=="not_performed"
    assert result.request.records[0].provider_id=="site-provider"


@pytest.mark.parametrize("change,code",[(dict(applicability="unresolved"),"unresolved_readiness_applicability"),
    (dict(applicability_evidence=[]),"unresolved_readiness_applicability"),(dict(evidence=[]),"missing_readiness_evidence"),
    (dict(evidence_type="other"),"unsupported_readiness")])
def test_readiness_requires_scope_and_referenced_evidence(change,code):
    result=wp.normalize_workplace_context(request([record("readiness",details=readiness(**change))]))
    assert result.status=="needs_information" and code in codes(result)


def test_not_applicable_evidence_and_failed_status_are_not_execution_approval():
    result=wp.normalize_workplace_context(request([record(),record("readiness",details=readiness(applicability="not_applicable",evidence=[]))]))
    assert result.records[1].status=="not_applicable"
    failed=wp.normalize_workplace_context(request([record("readiness",details=readiness(declared_status="failed"))]))
    assert failed.request.records[0].details.declared_status=="failed" and failed.safety_assessment=="not_performed"
    data=failed.model_dump(mode="json"); data["live_verification"]="verified"
    with pytest.raises(ValidationError): wp.WorkplaceContextResult.model_validate(data)


@pytest.mark.parametrize("field",["status","validity","issues","source","as_of","quantity"])
def test_serialized_result_revalidates_actual_facts_and_derived_outcomes(field):
    result=wp.normalize_workplace_context(request([measured()]))
    data=result.model_dump(mode="json")
    if field=="status": data["status"]="needs_information"
    if field=="validity": data["records"][0]["validity_status"]="expired"
    if field=="issues": data["issues"]=[dict(code="invented",message="Invented finding",blocking=True)]
    if field=="source": data["request"]["records"][0]["source"]["revision"]="old"
    if field=="as_of": data["request"]["as_of"]="2027-01-01T00:00:00Z"
    if field=="quantity": data["records"][0]["conversion"]["quantity"]["normalized"]["value"]=305.
    with pytest.raises(ValidationError): wp.WorkplaceContextResult.model_validate(data)


@pytest.mark.parametrize("change",["time","fact","scope","source","operation"])
def test_changes_invalidate_bound_downstream_results_and_preserve_history(change):
    old=wp.normalize_workplace_context(request())
    req=old.request
    if change=="time": req=req.validated_replace(as_of=NOW+timedelta(seconds=1))
    if change=="fact": req=req.validated_replace(records=[record(details=record().details.validated_replace(value="Changed site condition"))])
    if change=="scope": req=req.validated_replace(scope=scope(level="task",task=entity("action","position"),task_phase="assembly"))
    if change=="source":
        data=req.model_dump(mode="json"); data["context"]["sources"][0]["revision"]="B"
        for i in data["inputs"]: i["sources"][0]["revision"]="B"
        req=wp.WorkplaceContextRequest.model_validate(data)
    if change=="operation": req=req.validated_replace(operation_context=shared.ref("changed-operation-context"))
    current=wp.normalize_workplace_context(req)
    with pytest.raises(ValueError,match="Stale"): old.assert_current(req)
    dependent=wp.DependentArtifact(record=shared.ref("safety-finding"),workplace_context=old.as_reference(),owner_id="cad_osha")
    invalidation=wp.context_invalidation(old,current,(dependent,))
    assert invalidation.invalidated==(dependent,) and old.request==request()
    assert not wp.context_invalidation(old,old,(dependent,)).invalidated
    with pytest.raises(ValueError): wp.context_invalidation(current,old,(dependent,))


def invocation(tmp_path,operation="early_context",control=None):
    import test_wi_operation_context as ops_samples
    inv=ops_samples.invocation(tmp_path,operation,control)
    return replace(inv,call=inv.call.validated_replace(owner_id="workplace_context"))


def projection(inv):
    req=request()
    return req.validated_replace(context=inv.call.context,invocation=inv.call.as_reference(),
        inputs=[i.validated_replace(sources=inv.call.context.sources) for i in req.inputs])


@pytest.mark.parametrize("operation",["early_context","state_context"])
def test_workflow_binding_returns_actual_payload_and_honest_context_readiness(tmp_path,operation):
    inv=invocation(tmp_path,operation)
    result=wp.bind_workplace_context(projection,projection_revision="fixture").run(inv).result
    assert result.outcome=="succeeded" and result.context_ready
    payload=wp.WorkplaceContextResult.model_validate_json(result.payloads[0].data_json)
    assert payload.request.invocation==inv.call.as_reference()
    missing=wp.bind_workplace_context(lambda i:projection(i).validated_replace(records=[]),projection_revision="fixture").run(inv).result
    assert missing.outcome=="needs_information" and not missing.context_ready


@pytest.mark.parametrize("bad",["call","context","operation"])
def test_workflow_rejects_stale_invocation_context_or_unavailable_operation_reference(tmp_path,bad):
    inv=invocation(tmp_path)
    def project(i):
        req=projection(i)
        if bad=="call": return req.validated_replace(invocation=shared.ref("other-call"))
        if bad=="context": return req.validated_replace(context=req.context.validated_replace(assembly_revision="old"))
        return req.validated_replace(operation_context=shared.ref("unavailable-operations"))
    with pytest.raises(ValueError): wp.bind_workplace_context(project,projection_revision="fixture").run(inv)


@pytest.mark.parametrize("reason",["cancelled","budget_limited","after_normalization"])
def test_cancellation_and_deadline_do_not_disappear(tmp_path,reason):
    from work_instruction.plan import RunControl
    state={"cancelled":reason=="cancelled"}
    control=RunControl(cancelled=lambda:state["cancelled"],clock=lambda:5.,deadline=1. if reason=="budget_limited" else None)
    inv=invocation(tmp_path,control=control)
    def project(i):
        state["cancelled"]=True
        return projection(i)
    result=wp.bind_workplace_context(project,projection_revision="fixture").run(inv).result
    assert result.outcome==("budget_limited" if reason=="budget_limited" else "cancelled") and not result.context_ready
    assert bool(result.payloads)==(reason=="after_normalization")


def test_real_reporter_records_findings_and_invalidation_without_compliance_claims(tmp_path):
    import test_wi_run_records as reporting
    from run_records import RunStore
    old=wp.normalize_workplace_context(request())
    current=wp.normalize_workplace_context(request(as_of=DATE+timedelta(days=31)))
    dependent=wp.DependentArtifact(record=shared.ref("handling-check"),workplace_context=old.as_reference(),owner_id="handling_context")
    invalidation=wp.context_invalidation(old,current,(dependent,))
    event=wp.workplace_context_event(current,event_id="workplace",run_id="run-1",attempt_id="attempt-1",timestamp=NOW,
        clock_session_id="fixture",elapsed_ns=1,invalidation=invalidation)
    store=RunStore(tmp_path/"records")
    manifest=reporting.manifest(context=current.request.context)
    ref=store.create_run(manifest)
    store.append_event(event,expected_manifest=ref)
    saved=store.read_report("run-1").events[0].event
    assert saved==event
    assert {"expired_evidence","workplace_context_changed"} <= {d.code for d in saved.diagnostics}
    assert dependent.record in saved.diagnostics[-1].sources


def test_real_workflow_consumes_workplace_payload(tmp_path,monkeypatch):
    import test_wi_workflow as workflow_samples
    from work_instruction.plan import plan_instructions
    owners=workflow_samples.Owners(monkeypatch)
    def project(inv):
        owners.current=inv.call
        return projection(inv)
    owners.bindings["workplace_context"]=wp.bind_workplace_context(project,projection_revision="fixture")
    result=plan_instructions(workflow_samples.request(tmp_path,"manual_recipe"),services=owners.services)
    stage=next(s.result for s in result.stages if s.owner_id=="workplace_context")
    assert stage.context_ready and stage.payloads[0].owner_schema==wp.SCHEMA
    assert result.output_scope.requested_completion=="complete"
    assert not result.output_scope.release_authorized


def test_conflicting_readiness_and_product_claims_are_retained():
    first=record("permit-a",details=readiness())
    second=record("permit-b",details=readiness(declared_status="failed"))
    result=wp.normalize_workplace_context(request([first,second]))
    assert result.status=="needs_information" and result.conflicts[0].property=="readiness:site-permit"
    assert all(o.status=="unresolved" for o in result.records)
    distinct=second.validated_replace(details=second.details.validated_replace(requirement_id="another-permit"))
    assert not wp.normalize_workplace_context(request([first,distinct])).conflicts
    product=chemical()
    other=product.validated_replace(record_id="chemical-2",details=product.details.validated_replace(product_identifier="Different product"))
    assert wp.normalize_workplace_context(request([product,other])).conflicts[0].property=="chemical:product_identifier"


def test_a_different_operating_condition_cannot_fill_a_required_fact():
    requirement=wp.RequiredFact(category="ventilation",property="system",subject=entity("station","station-1"),
        condition_basis="planned",condition_scope="different operating configuration")
    assert "missing_required_fact" in codes(wp.normalize_workplace_context(request(required_facts=[requirement])))


def operation_handoff(inv):
    import operation_context as ops
    import test_wi_operation_context as ops_samples
    from work_instruction.plan import OwnerPayload,OwnerResult
    from work_instruction.contract_core import canonical_json_bytes
    operation_request=ops_samples.projection(inv)
    operation=ops.normalize_operations(operation_request)
    payload=OwnerPayload(record_id="operation-payload",revision="1",owner_schema=ops.SCHEMA,
        data_json=canonical_json_bytes(operation.model_dump(mode="json")).decode(),evidence=[operation.as_reference()])
    dependency=OwnerResult(record_id="operations",revision="1",owner_id="ops_context",operation="state_context",call=shared.ref("operation-call"),
        context=inv.call.context,outcome="succeeded",context_ready=True,payloads=[payload])
    inv=replace(inv,call=inv.call.validated_replace(dependencies=[dependency]))
    req=projection(inv)
    d=operation.request.declarations[0]
    station=wp.EntityReference.model_validate(d.station.model_dump())
    task=wp.EntityReference.model_validate(d.action.model_dump())
    requested=scope(level="task",station=station,task=task,task_phase=d.task_phase)
    extra=wp.WorkplaceInput(record=operation.request.inputs[0].record,kind="engineering",sources=inv.call.context.sources,
        entities=[wp.EntityKey(kind=e.kind,target_id=e.target_id) for e in operation.request.inputs[0].entities if e.kind in {"station","action"}])
    rec=req.records[0].validated_replace(scope=requested,details=req.records[0].details.validated_replace(subject=station))
    req=req.validated_replace(scope=requested,records=[rec],inputs=[*req.inputs,extra],operation_context=operation.as_reference())
    return inv,req


@pytest.mark.parametrize("change",[None,"reference","task","station","phase"])
def test_operation_context_reference_and_task_station_phase_are_checked(tmp_path,change):
    inv,req=operation_handoff(invocation(tmp_path,"state_context"))
    if change=="reference": req=req.validated_replace(operation_context=shared.ref("old-operation"))
    if change=="task": req=req.validated_replace(scope=req.scope.validated_replace(task=req.scope.task.validated_replace(target_id="inspect")))
    if change=="station": req=req.validated_replace(scope=req.scope.validated_replace(station=req.scope.station.validated_replace(target_id="station-2")))
    if change=="phase": req=req.validated_replace(scope=req.scope.validated_replace(task_phase="different phase"))
    binding=wp.bind_workplace_context(lambda _:req,projection_revision="fixture")
    if change is None:
        assert binding.run(inv).result.context_ready
    else:
        with pytest.raises(ValueError): binding.run(inv)


@pytest.mark.parametrize("stale",[False,True])
def test_workplace_task_cannot_use_an_older_workflow_catalogue(tmp_path,stale):
    import test_wi_operation_context_regressions as ops_regressions
    inv=invocation(tmp_path,"state_context")
    old,current=ops_regressions.catalogues(inv)
    inv=replace(inv,call=inv.call.validated_replace(dependencies=[ops_regressions.dependency(inv,current)]))
    req=projection(inv)
    selected=old if stale else current
    extra=wp.WorkplaceInput(record=selected.as_reference(),kind="canonical_actions",sources=inv.call.context.sources,
        entities=[wp.EntityKey(kind="action",target_id=a.record_id) for a in selected.actions])
    requested=req.scope.validated_replace(level="task",task=wp.EntityReference(kind="action",target_id="position",owner=selected.as_reference()),task_phase="assembly")
    req=req.validated_replace(scope=requested,inputs=[*req.inputs,extra],records=[req.records[0].validated_replace(scope=requested)])
    binding=wp.bind_workplace_context(lambda _:req,projection_revision="fixture")
    if stale:
        with pytest.raises(ValueError,match="catalogue"): binding.run(inv)
    else:
        assert binding.run(inv).result.context_ready


def test_exported_schemas_and_synthetic_dated_example_match_implemented_contracts():
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/"docs/WORKPLACE_AND_EXPOSURE_CONTEXT_INDEX.json").read_text(encoding="utf-8"))
    assert (index["mindmap_bubble"],index["name"])==(wp.OWNER_ID,wp.BUBBLE_NAME)
    for schema in index["schemas"]:
        assert json.loads((root/schema["path"]).read_text(encoding="utf-8"))==getattr(wp,schema["class_name"]).model_json_schema()
    for example in index["examples"]:
        req=wp.WorkplaceContextRequest.model_validate_json((root/example["path"]).read_text(encoding="utf-8"))
        result=wp.normalize_workplace_context(req)
        assert result.status=="normalized" and result.live_verification=="not_performed"
