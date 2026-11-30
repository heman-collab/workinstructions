"""Focused supplied-handling contracts; no device suitability or physics doubles."""
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import handling_fixture_context as hc
import operation_context as ops
import workplace_context as wp
import test_wi_complete_contracts as shared
import test_wi_operation_context as ops_samples
import test_wi_operation_context_regressions as ops_reg
import test_wi_workplace_context as wp_samples
from work_instruction.plan import OwnerPayload, OwnerResult, RunControl

NOW = wp_samples.NOW


def fact(identity, subject="load", value=12., unit="kg", meaning="mass", **changes):
    observation = hc.MeasurementObservation(record_id=identity, revision="1", value=value, unit=unit,
        quantity_kind=meaning, attribution=dict(subject_id=subject, role=identity, purpose="physical_value",
            basis="Synthetic supplier evidence for this exact subject", sources=[shared.ref("spec")], evidence_status="declared"))
    return hc.MeasuredFact(observation=observation.validated_replace(**changes), target=hc.QuantityTarget(quantity_kind=meaning, unit=unit))


def request(cat=None, *, mode="mechanical_lifting", adapter=False, tool=False):
    cat = cat or shared.catalogue()
    ctx = cat.context
    route = shared.ref("route")
    def entity(kind, name, owner=route):
        return wp.EntityReference(kind=kind, target_id=name, owner=owner)
    scope = wp.WorkplaceScope(level="task", site=entity("site", "site-1"), station=entity("station", "station-1"),
        task=entity("action", "position", cat.as_reference()), task_phase="assembly")
    d = ops.OperationDeclaration(record_id="op", revision="1", source=route, authorship="manual", author="route-owner",
        condition_basis="planned", condition_scope="Synthetic production configuration", operation_type="position", task_phase="assembly",
        action=ops.EntityReference(**scope.task.model_dump()), station=ops.EntityReference(**scope.station.model_dump()),
        targets=[ops.EntityReference(kind="occurrence", target_id="motor", owner=cat.as_reference())])
    operations = ops.normalize_operations(ops.OperationContextRequest(record_id="ops", revision="1", context=ctx,
        inputs=[ops.catalogue_input(cat), ops.OperationInput(record=route, kind="manufacturing_route", sources=ctx.sources,
            entities=[dict(kind="station", target_id="station-1")])], declarations=[d]))
    input_rows = [wp.WorkplaceInput(record=route, kind="site_record", sources=ctx.sources,
        entities=[dict(kind=k, target_id=i) for k, i in (("site", "site-1"), ("station", "station-1"),
            ("equipment", "device-1"), ("equipment", "adapter-1"))]),
        wp.WorkplaceInput(record=cat.as_reference(), kind="canonical_actions", sources=ctx.sources,
            entities=[dict(kind="action", target_id="position")])]
    input_rows.extend(wp.WorkplaceInput(record=shared.ref(name), kind="engineering", sources=ctx.sources)
        for name in ("spec", "geometry", "provider", "policy-source", "adoption", "selection"))
    provider = wp.EvidenceProvider(provider_id="provider", role="Synthetic equipment/site evidence provider",
        record=shared.ref("provider"), responsibility_scope=wp.WorkplaceScope(level="site", site=scope.site))
    def document(identity, subject, property, value):
        return wp.WorkplaceRecord(record_id=identity, revision="1", source=route, provider_id="provider", scope=scope,
            condition_basis="declared", condition_scope="Supplied production configuration A, fixture arrangement A",
            validity=wp.ValidityWindow(assessed_at=NOW-timedelta(days=1), basis="Synthetic documented period", expires_at=NOW+timedelta(days=5)),
            details=wp.FactDetails(category="operating_condition", property=property, subject=subject, value=value))
    workplace_request = wp.WorkplaceContextRequest(record_id="workplace", revision="1", context=ctx, as_of=NOW, scope=scope,
        inputs=input_rows, providers=[provider], records=[document("site-condition", scope.station, "configuration", "A")],
        operation_context=operations.as_reference())
    workplace = wp.normalize_workplace_context(workplace_request)
    load = hc.LoadProperties(record_id="load", revision="1", occurrence_ids=["motor"], sources=[shared.ref("spec")],
        mass=fact("mass"), centre_of_mass=hc.CentreOfMass(frame_id="motor", coordinates=[fact("com-"+axis, value=0., unit="mm", meaning="length") for axis in "xyz"]),
        geometry=[shared.ref("geometry")])
    task = hc.HandlingTask(record_id="task", revision="1", operation=d.as_reference(), scope=scope, mode=mode, load=load,
        operations=operations.as_reference(), workplace=workplace.as_reference(),
        before_state=shared.state(cat).validated_replace(context=ctx), poses=[dict(occurrence_id="motor", placement=shared.pose("motor"))],
        conditions=[hc.TaskCondition(name=name, value="Supplied " + name, sources=[shared.ref("spec")]) for name in ("grip", "reach", "posture", "frequency")])
    devices = []
    for identity, kind in [("device-1", "tool" if tool else "device"), *([("adapter-1", "adapter")] if adapter else [])]:
        devices.append(hc.Device(record_id=identity, revision="1", asset=entity("equipment", identity), kind=kind,
            sources=[shared.ref("spec")], documented_uses=[mode], geometry=[shared.ref("geometry")], restrictions=["Configuration A only"],
            capacities=[hc.RatedCapacity(rating_id="rating", quantity=fact("rating-"+identity, subject=identity, value=100.),
                meaning="mass", arrangement="Declared fixture arrangement A", orientation="Declared orientation A", sources=[shared.ref("spec")])]))
    use = hc.DeviceUse(record_id="use", revision="1", task=task.as_reference(), device=devices[0].as_reference(),
        adapters=[d.as_reference() for d in devices[1:]], attachment_arrangement="Declared arrangement A", lifting_points=["Supplier point P1"],
        load_path="Supplier documented load path", sources=[shared.ref("spec")])
    records, mappings = [], []
    for device in devices:
        kinds = ["availability", "inspection", "calibration"] + (["adapter_compatibility"] if device.kind == "adapter" else [])
        for kind in kinds:
            doc = document(device.record_id+":"+kind, device.asset, kind, "available" if kind == "availability" else "passed")
            records.append(doc)
            mappings.append(hc.EquipmentEvidence(device=device.as_reference(), use=use.as_reference(), kind=kind, record=doc.as_reference()))
    evidence = wp.normalize_workplace_context(workplace_request.validated_replace(record_id="equipment-evidence", records=records))
    return hc.HandlingContextRequest(record_id="handling-request", revision="1", context=ctx, task=task, catalogue=cat,
        operations=operations, workplace=workplace, evidence=evidence, devices=devices, uses=[use], equipment_evidence=mappings)


def rebind(req, *, task=None, devices=None, uses=None, **changes):
    """Source-owner supplied revised scope, distinct from stale-ref test cases."""
    task = task or req.task
    devices = tuple(devices if devices is not None else req.devices)
    refs = {old.as_reference(): new.as_reference() for old, new in zip(req.devices, devices)}
    uses = tuple(uses if uses is not None else [u.validated_replace(task=task.as_reference(), device=refs[u.device],
        adapters=[refs[a] for a in u.adapters]) for u in req.uses])
    use_refs = {old.as_reference(): new.as_reference() for old, new in zip(req.uses, uses)}
    mappings = changes.pop("equipment_evidence", [e.validated_replace(device=refs[e.device], use=use_refs[e.use]) for e in req.equipment_evidence])
    return req.validated_replace(task=task, devices=devices, uses=uses, equipment_evidence=mappings, **changes)


def document_change(req, kind="availability", **changes):
    old = next(r for r in req.evidence.request.records if r.details.property == kind)
    new = old.validated_replace(**changes)
    evidence = wp.normalize_workplace_context(req.evidence.request.validated_replace(records=[new if r==old else r for r in req.evidence.request.records]))
    return req.validated_replace(evidence=evidence, equipment_evidence=[e.validated_replace(record=new.as_reference()) if e.record==old.as_reference() else e for e in req.equipment_evidence])


def codes(result):
    return {i.code for i in result.issues}


def test_complete_supplied_context_is_lossless_and_never_approval():
    req = request(adapter=True)
    result = hc.normalize_handling_context(req)
    assert result.status == "normalized", result.issues
    assert result.request == req
    assert [u.availability for u in result.uses] == ["available_as_supplied"] * 2
    assert result.suitability == result.execution_readiness == "not_assessed"
    assert {c.owner_id for c in result.required_checks} == {"joining_tooling", "wi_state_support", "wi_execution", "cad_osha", "wi_independent"}
    assert all(c.status == "required_not_performed" for c in result.required_checks)
    assert hc.HandlingContextResult.model_validate_json(result.model_dump_json()) == result
    assert hc.normalize_handling_context(req).fingerprint() == result.fingerprint()


@pytest.mark.parametrize("mode", ["manual_lifting", "mechanical_lifting", "holding", "clamping", "support", "tool_operation"])
def test_modes_are_preserved_and_not_interchanged(mode):
    req = request(mode=mode, tool=mode=="tool_operation")
    result = hc.normalize_handling_context(req)
    assert result.status == "normalized" and result.request.task.mode == mode


def test_manual_lifting_requires_conditions_but_does_not_invent_a_device():
    req = request(mode="manual_lifting").validated_replace(devices=[], uses=[], equipment_evidence=[])
    assert hc.normalize_handling_context(req).status == "normalized"
    req = req.validated_replace(task=req.task.validated_replace(conditions=[]))
    assert "missing_manual_conditions" in codes(hc.normalize_handling_context(req))


@pytest.mark.parametrize("field,code", [("mass", "missing_load"), ("centre_of_mass", "missing_centre_of_mass"), ("geometry", "missing_load_geometry")])
def test_missing_load_facts_remain_unresolved(field, code):
    req = request()
    req = rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(**{field: () if field=="geometry" else None})))
    result = hc.normalize_handling_context(req)
    assert code in codes(result) and result.status == "needs_information"


def test_weight_force_is_not_mass_and_no_gravity_conversion_is_invented():
    req = request()
    force = fact("weight", value=120., unit="N", meaning="force")
    req = rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(mass=None, weight_force=force)))
    result = hc.normalize_handling_context(req)
    assert result.measurements[0].conversion.quantity.normalized.quantity_kind == "force"
    assert result.request.task.load.mass is None
    wrong = force.validated_replace(target=hc.QuantityTarget(quantity_kind="mass", unit="kg"))
    req = rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(mass=wrong)))
    assert "incompatible_meaning" in codes(hc.normalize_handling_context(req))


@pytest.mark.parametrize("representation", ["range", "uncertainty"])
def test_uncertainty_keeps_original_expression_without_substituted_scalar(representation):
    req = request()
    value = fact("mass", value=None, representation=representation, supplied_expression="10 to 14 kg")
    req = rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(mass=value)))
    result = hc.normalize_handling_context(req)
    assert result.measurements[0].conversion.quantity is None
    assert result.request.task.load.mass.observation.supplied_expression == "10 to 14 kg"
    assert "unsupported_representation" in codes(result)


@pytest.mark.parametrize("status", ["conflicting", "rejected", "unresolved"])
def test_bad_measurement_evidence_is_not_promoted_by_units(status):
    req = request()
    value = req.task.load.mass
    value = value.validated_replace(observation=value.observation.validated_replace(attribution=value.observation.attribution.validated_replace(evidence_status=status)))
    req = rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(mass=value)))
    assert "unresolved_measurement_evidence" in codes(hc.normalize_handling_context(req))


@pytest.mark.parametrize("field", ["attachment_arrangement", "load_path", "lifting_points"])
def test_missing_attachment_facts_are_not_generated(field):
    req = request()
    use = req.uses[0].validated_replace(**{field: () if field=="lifting_points" else None})
    result = hc.normalize_handling_context(rebind(req, uses=[use]))
    assert result.status == "needs_information"
    assert result.request.uses[0] == use


def test_inventory_and_tool_selection_do_not_establish_availability_or_lifting_capability():
    req = request(tool=True)
    tool = req.devices[0].validated_replace(documented_uses=["tool_operation"])
    req = rebind(req, devices=[tool], equipment_evidence=[])
    selected = hc.ToolSelection(record_id="selection", revision="1", task=req.task.as_reference(), tool=tool.as_reference(),
        status="selected", selection_scope="Joining only", evidence=[shared.ref("selection")])
    result = hc.normalize_handling_context(req.validated_replace(selections=[selected]))
    assert {"unresolved_availability", "undocumented_device_use"} <= codes(result)
    assert result.uses[0].availability == "unresolved"
    req = req.validated_replace(uses=[], equipment_evidence=[], selections=[selected])
    assert "selection_without_use" in codes(hc.normalize_handling_context(req))


@pytest.mark.parametrize("kind", ["availability", "inspection", "calibration"])
@pytest.mark.parametrize("fault", ["missing", "expired", "future", "provider", "changed", "unknown", "adverse"])
def test_equipment_records_need_current_provider_time_conditions_and_status(kind, fault):
    req = request()
    doc = next(r for r in req.evidence.request.records if r.details.property == kind)
    if fault == "missing":
        req = req.validated_replace(equipment_evidence=[e for e in req.equipment_evidence if e.kind != kind])
    else:
        changes = {
            "expired": dict(validity=doc.validity.validated_replace(expires_at=NOW)),
            "future": dict(validity=doc.validity.validated_replace(valid_from=NOW+timedelta(days=1))),
            "provider": dict(provider_id=None),
            "changed": dict(validity=doc.validity.validated_replace(conditions=[dict(name="pose", description="Pose changed", status="violated")])),
            "unknown": dict(details=doc.details.validated_replace(value="unknown")),
            "adverse": dict(details=doc.details.validated_replace(value="unavailable" if kind=="availability" else "failed")),
        }[fault]
        req = document_change(req, kind, **changes)
    result = hc.normalize_handling_context(req)
    assert "unresolved_"+kind in codes(result) and result.status == "needs_information"
    if fault == "adverse" and kind == "availability":
        assert result.uses[0].availability == "unavailable_as_supplied"


def test_explicit_sourced_calibration_not_required_is_preserved():
    req = request()
    doc = next(r for r in req.evidence.request.records if r.details.property == "calibration")
    req = document_change(req, "calibration", details=doc.details.validated_replace(value="not_required"))
    assert hc.normalize_handling_context(req).status == "normalized"


def test_adapter_compatibility_is_separate_from_device_inspection():
    req = request(adapter=True)
    req = req.validated_replace(equipment_evidence=[e for e in req.equipment_evidence if e.kind != "adapter_compatibility"])
    assert "unresolved_adapter_compatibility" in codes(hc.normalize_handling_context(req))


def test_adapter_documentation_cannot_be_promoted_to_lifting_use():
    req = request(adapter=True)
    adapter = req.devices[1].validated_replace(documented_uses=["tool_operation"])
    result = hc.normalize_handling_context(rebind(req, devices=[req.devices[0], adapter]))
    assert "undocumented_device_use" in codes(result)


def test_evidence_for_another_phase_or_device_does_not_apply():
    req = request(adapter=True)
    doc = next(r for r in req.evidence.request.records if r.details.property == "inspection")
    changed = document_change(req, "inspection", scope=doc.scope.validated_replace(task_phase="different"))
    assert "unresolved_inspection" in codes(hc.normalize_handling_context(changed))
    with pytest.raises(ValueError, match="actual typed device"):
        req.validated_replace(equipment_evidence=[req.equipment_evidence[0].validated_replace(device=req.devices[1].as_reference()), *req.equipment_evidence[1:]])


@pytest.mark.parametrize("kind", ["purpose", "negative_mass", "negative_capacity"])
def test_numeric_conversion_cannot_sanitize_wrong_physical_facts(kind):
    req = request()
    if kind == "negative_capacity":
        d = req.devices[0]
        rating = d.capacities[0].validated_replace(quantity=fact("rating-device-1", subject="device-1", value=-1.))
        req = rebind(req, devices=[d.validated_replace(capacities=[rating])])
    else:
        f = fact("mass", value=-1.) if kind == "negative_mass" else req.task.load.mass
        if kind == "purpose":
            f = f.validated_replace(observation=f.observation.validated_replace(attribution=f.observation.attribution.validated_replace(purpose="uncertainty")))
        req = rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(mass=f)))
    assert hc.normalize_handling_context(req).status == "needs_information"


def test_conflicting_availability_is_retained_without_selecting_a_safe_value():
    req = request()
    old = next(r for r in req.evidence.request.records if r.details.property == "availability")
    other = old.validated_replace(record_id="other-availability", details=old.details.validated_replace(value="unavailable"))
    evidence = wp.normalize_workplace_context(req.evidence.request.validated_replace(records=[*req.evidence.request.records, other]))
    entry = req.equipment_evidence[0].validated_replace(record=other.as_reference())
    result = hc.normalize_handling_context(req.validated_replace(evidence=evidence, equipment_evidence=[*req.equipment_evidence, entry]))
    assert result.uses[0].availability == "unresolved"
    assert result.request.evidence.conflicts


@pytest.mark.parametrize("change", ["task", "device", "adapter", "pose", "load", "station", "phase", "source"])
def test_stale_or_misbound_inputs_are_rejected(change):
    req = request(adapter=True)
    with pytest.raises(ValueError):
        if change == "task": req.validated_replace(task=req.task.validated_replace(revision="2"))
        elif change == "device": req.validated_replace(devices=[req.devices[0].validated_replace(revision="2"), req.devices[1]])
        elif change == "adapter": req.validated_replace(devices=[req.devices[0], req.devices[1].validated_replace(revision="2")])
        elif change == "pose": req.validated_replace(task=req.task.validated_replace(poses=[]))
        elif change == "load": req.validated_replace(task=req.task.validated_replace(load=req.task.load.validated_replace(revision="2")))
        elif change in {"station", "phase"}:
            scope = req.task.scope.validated_replace(**({"station": req.task.scope.station.validated_replace(target_id="other")} if change=="station" else {"task_phase":"other"}))
            req.validated_replace(task=req.task.validated_replace(scope=scope))
        else:
            rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(sources=[shared.ref("spec", revision="2")])) )


@pytest.mark.parametrize("case", ["occurrence", "frame", "com_frame", "measurement_subject", "meaning"])
def test_unknown_physical_identity_or_meaning_is_rejected(case):
    req = request()
    with pytest.raises(ValueError):
        if case == "occurrence": rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(occurrence_ids=["invented"])))
        elif case == "frame": rebind(req, task=req.task.validated_replace(poses=[dict(occurrence_id="motor", placement=shared.pose("base"))]))
        elif case == "com_frame": rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(centre_of_mass=req.task.load.centre_of_mass.validated_replace(frame_id="unknown"))))
        else:
            f = fact("mass", subject="other") if case == "measurement_subject" else fact("mass", unit="N", meaning="force")
            rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(mass=f)))


def test_intended_pose_is_kept_distinct_from_recorded_state_pose():
    req = request()
    pose = req.task.poses[0]
    matrix = list(pose.placement.matrix); matrix[3] = 50.
    changed = pose.validated_replace(placement=pose.placement.validated_replace(matrix=matrix))
    req = rebind(req, task=req.task.validated_replace(poses=[changed]))
    assert hc.normalize_handling_context(req).request.task.pose_basis == "intended"
    with pytest.raises(ValueError, match="State-based"):
        rebind(req, task=req.task.validated_replace(pose_basis="before_state"))


@pytest.mark.parametrize("outcome", ["accepted", "pending"])
def test_state_owner_status_and_planning_provenance_are_preserved(outcome):
    req = request()
    checkpoint = shared.checkpoint()
    transition = checkpoint.history[0]
    if outcome == "pending":
        transition = transition.validated_replace(outcome="pending", resulting_state=None)
    req = rebind(req, task=req.task.validated_replace(before_state=checkpoint.states[0], after_state=checkpoint.states[1], transition=transition))
    result = hc.normalize_handling_context(req)
    assert result.request.task.transition.outcome == outcome
    assert result.request.task.state_provenance == result.request.task.after_state.execution_scope == "planning_simulation"
    assert result.execution_readiness == "not_assessed"
    if outcome == "accepted":
        with pytest.raises(ValueError, match="exact resulting state"):
            rebind(req, task=req.task.validated_replace(after_state=checkpoint.states[0]))


def test_mass_conversion_reuses_shared_units_and_retains_source_units():
    req = request()
    mass = fact("mass", value=12000., unit="g").validated_replace(target=hc.QuantityTarget(quantity_kind="mass", unit="kg"))
    result = hc.normalize_handling_context(rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(mass=mass))))
    quantity = result.measurements[0].conversion.quantity
    assert quantity.original.value == 12000. and quantity.original.unit == "g"
    assert quantity.normalized.value == 12. and quantity.normalized.unit == "kilogram"


@pytest.mark.parametrize("adopted,threshold,expected", [(False, 10., "not_adopted"), (True, 10., "triggered"), (True, 20., "not_triggered")])
def test_company_threshold_is_only_an_explicit_policy_trigger(adopted, threshold, expected):
    req = request()
    policy = hc.CompanyPolicy(record_id="policy", revision="1", task=req.task.as_reference(), adopted=adopted,
        adoption_evidence=[shared.ref("adoption")] if adopted else [], source=shared.ref("policy-source"),
        measurement=req.task.load.mass.observation.as_reference(), threshold=fact("policy-threshold", subject="policy", value=threshold),
        trigger="at_least", required_check="Request company handling review")
    result = hc.normalize_handling_context(req.validated_replace(policies=[policy]))
    assert result.policies[0].status == expected
    assert result.policies[0].meaning == "company_policy_trigger_only"
    assert result.suitability == "not_assessed"
    if expected == "triggered":
        assert any(c.purpose == policy.required_check for c in result.required_checks)
    if adopted:
        result = hc.normalize_handling_context(req.validated_replace(policies=[policy.validated_replace(adoption_evidence=[])]))
        assert result.policies[0].status == "unresolved"


def test_company_policy_cannot_compare_mass_with_weight_force():
    req = request()
    policy = hc.CompanyPolicy(record_id="policy", revision="1", task=req.task.as_reference(), adopted=True,
        adoption_evidence=[shared.ref("adoption")], source=shared.ref("policy-source"), measurement=req.task.load.mass.observation.as_reference(),
        threshold=fact("threshold", subject="policy", value=10., unit="N", meaning="force"), trigger="at_least", required_check="Company review")
    result = hc.normalize_handling_context(req.validated_replace(policies=[policy]))
    assert result.policies[0].status == "unresolved"
    with pytest.raises(ValidationError): policy.validated_replace(adopted="yes")


@pytest.mark.parametrize("field", ["issues", "uses", "required_checks", "status", "measurement"])
def test_serialized_result_cannot_launder_scope_status_or_checks(field):
    result = hc.normalize_handling_context(request().validated_replace(equipment_evidence=[]))
    data = json.loads(result.model_dump_json())
    if field == "status": data[field] = "normalized"
    elif field == "measurement": data["measurements"][0]["conversion"]["quantity"]["normalized"]["value"] = 0
    else: data[field] = []
    with pytest.raises(ValidationError): hc.HandlingContextResult.model_validate(data)


@pytest.mark.parametrize("change", ["load", "pose", "device", "time"])
def test_registered_checks_are_invalidated_after_scope_changes(change):
    req = request()
    previous = hc.normalize_handling_context(req)
    if change == "load": req = rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(revision="2")))
    elif change == "pose": req = rebind(req, task=req.task.validated_replace(poses=[]))
    elif change == "device": req = rebind(req, devices=[req.devices[0].validated_replace(revision="2")])
    else:
        workplace = wp.normalize_workplace_context(req.workplace.request.validated_replace(as_of=NOW+timedelta(days=1)))
        evidence = wp.normalize_workplace_context(req.evidence.request.validated_replace(as_of=NOW+timedelta(days=1)))
        req = rebind(req, task=req.task.validated_replace(workplace=workplace.as_reference()), workplace=workplace, evidence=evidence)
    current = hc.normalize_handling_context(req)
    dep = hc.DependentCheck(record=shared.ref("support-receipt"), handling_context=previous.as_reference(), owner_id="wi_state_support")
    invalidation = hc.context_invalidation(previous, current, (dep,))
    assert invalidation.invalidated == (dep,) and invalidation.history == "preserved"
    assert not hc.context_invalidation(previous, previous, (dep,)).invalidated
    with pytest.raises(ValueError, match="stale"): previous.assert_current(req)
    event = hc.handling_context_event(current, event_id="event", run_id="run", attempt_id="attempt", timestamp=NOW,
        clock_session_id="clock", elapsed_ns=100, invalidation=invalidation)
    assert event.owner_id == "handling_context" and "handling_context_changed" in {d.code for d in event.diagnostics}


def workflow_case(tmp_path, operation="state_context", control=None):
    inv = ops_samples.invocation(tmp_path, operation=operation, control=control)
    _, cat = ops_reg.catalogues(inv)
    req = request(cat)
    dependencies = [ops_reg.dependency(inv, cat)]
    for owner, result in (("ops_context", req.operations), ("workplace_context", req.workplace)):
        dependencies.append(OwnerResult(record_id=owner, revision="1", owner_id=owner, operation=operation,
            call=shared.ref(owner+"-call"), context=inv.call.context, outcome="succeeded", context_ready=True,
            payloads=[OwnerPayload(record_id=owner+"-payload", revision="1", owner_schema=result.schema_version,
                data_json=hc.canonical_json_bytes(result.model_dump(mode="json")).decode(), evidence=[result.as_reference()])]))
    inv = replace(inv, call=inv.call.validated_replace(owner_id="handling_context", dependencies=dependencies))
    return inv, req.validated_replace(invocation=inv.call.as_reference())


@pytest.mark.parametrize("operation", ["early_context", "state_context"])
def test_existing_workflow_binding_consumes_real_current_owner_payloads(tmp_path, operation):
    inv, req = workflow_case(tmp_path, operation)
    binding = hc.bind_handling_context(lambda _: req, projection_revision="synthetic-fixture-1")
    result = binding.run(inv).result
    assert result.context_ready and result.outcome == "succeeded"
    payload = hc.HandlingContextResult.model_validate_json(result.payloads[0].data_json)
    assert payload.request == req


@pytest.mark.parametrize("mismatch", ["ops_context", "workplace_context", "catalogue", "call"])
def test_workflow_rejects_same_source_stale_handoffs(tmp_path, mismatch):
    inv, req = workflow_case(tmp_path)
    if mismatch == "call": req = req.validated_replace(invocation=shared.ref("old-call"))
    else:
        deps = list(inv.call.dependencies)
        if mismatch == "catalogue": deps[0] = deps[0].validated_replace(catalogue=deps[0].catalogue.validated_replace(revision="later"))
        else:
            index = next(i for i, d in enumerate(deps) if d.owner_id == mismatch)
            deps[index] = deps[index].validated_replace(context_ready=False, payloads=[])
        inv = replace(inv, call=inv.call.validated_replace(dependencies=deps))
        req = req.validated_replace(invocation=inv.call.as_reference())
    with pytest.raises(ValueError): hc.bind_handling_context(lambda _: req, projection_revision="fixture").run(inv)


def test_workflow_checks_state_against_current_candidate_step(tmp_path):
    inv, req = workflow_case(tmp_path)
    candidate = shared.candidate(req.catalogue).validated_replace(context=req.context)
    dep = OwnerResult(record_id="candidate-owner", revision="1", owner_id="wi_cad_entry", operation="prepare",
        call=shared.ref("candidate-call"), context=req.context, outcome="succeeded", candidate=candidate)
    inv = replace(inv, call=inv.call.validated_replace(dependencies=[*inv.call.dependencies, dep]))
    req = req.validated_replace(invocation=inv.call.as_reference())
    with pytest.raises(ValueError, match="current candidate step"):
        hc.bind_handling_context(lambda _: req, projection_revision="fixture").run(inv)


def test_early_missing_state_and_owner_context_are_reported_without_inventing_them(tmp_path):
    inv, req = workflow_case(tmp_path, operation="early_context")
    inv = replace(inv, call=inv.call.validated_replace(dependencies=[]))
    req = rebind(req, task=req.task.validated_replace(operation=None, operations=None, workplace=None, before_state=None),
        catalogue=None, operations=None, workplace=None, invocation=inv.call.as_reference())
    result = hc.bind_handling_context(lambda _: req, projection_revision="fixture").run(inv).result
    assert result.outcome == "needs_information" and not result.context_ready
    assert {"missing_state", "missing_operation", "missing_canonical_task"} <= {i.code for i in result.findings}


@pytest.mark.parametrize("stop", ["cancelled", "budget_limited"])
@pytest.mark.parametrize("after", [False, True])
def test_cancellation_and_budget_preserve_completed_payload_without_readiness(tmp_path, stop, after):
    checks = []
    def cancelled():
        checks.append(1)
        return len(checks) > (1 if after else 0)
    control = RunControl(cancelled=cancelled) if stop=="cancelled" else RunControl(clock=lambda: 2., deadline=1.)
    if stop == "budget_limited" and after:
        def clock(): checks.append(1); return float(len(checks))
        control = RunControl(clock=clock, deadline=2.)
    inv, req = workflow_case(tmp_path, control=control)
    result = hc.bind_handling_context(lambda _: req, projection_revision="fixture").run(inv).result
    assert result.outcome == stop and not result.context_ready
    assert bool(result.payloads) == after


def test_exported_contracts_and_synthetic_example_match_runtime():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root/"docs/HANDLING_TOOLING_AND_FIXTURE_CONTEXT_INDEX.json").read_text())
    assert index["name"] == hc.BUBBLE_NAME
    for spec in index["schemas"]:
        assert json.loads((root/spec["path"]).read_text()) == getattr(hc, spec["class_name"]).model_json_schema()
    for spec in index["examples"]:
        parsed = getattr(hc, spec["class_name"]).model_validate_json((root/spec["path"]).read_text())
        assert hc.normalize_handling_context(parsed).status == "normalized"
