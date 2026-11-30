"""Focused operation facts/unit tests; no engineering or safety approval doubles."""
import pytest
from pydantic import ValidationError

import operation_context as ops
import test_wi_complete_contracts as shared
from work_instruction.assembly_measurements import MeasurementObservation, QuantityTarget
from work_instruction.plan import Invocation, RunControl, StageCall
from work_instruction.planning_settings import resolve_settings


def entity(kind, identity, owner=None):
    return ops.EntityReference(kind=kind, target_id=identity, owner=owner or shared.ref("route"))


def parameter(identity="length", value=1.0, unit="in", **changes):
    subject = entity("occurrence", "motor")
    observation = MeasurementObservation(record_id=identity, revision="1", value=value, unit=unit,
        quantity_kind="length", attribution=dict(subject_id="motor", role="travel", purpose="physical_value",
            basis="specified stroke", sources=[shared.ref("route")], evidence_status="declared"))
    observation = observation.validated_replace(**changes)
    return ops.OperationParameter(subject=subject, observation=observation,
        target=QuantityTarget(quantity_kind="length", unit="mm"))


def declaration(identity="op-1", **changes):
    return ops.OperationDeclaration(record_id=identity, revision="1", source=shared.ref("route"),
        authorship="automatic", author="manufacturing-route-owner", condition_basis="planned",
        condition_scope="production route A", operation_type="positioning", task_phase="assembly",
        action=entity("action", "position"), targets=[entity("occurrence", "motor"), entity("part", "motor")],
        presentation_steps=[entity("step", "S1")], station=entity("station", "station-1"),
        parameters=[parameter()]).validated_replace(**changes)


def request(declarations=None, **changes):
    return ops.OperationContextRequest(record_id="operations", revision="1", context=shared.context(),
        inputs=[ops.OperationInput(record=shared.ref("route"), kind="manufacturing_route", sources=shared.context().sources,
            entities=[dict(kind=k, target_id=i) for k,i in (("part","motor"),("occurrence","motor"),
                ("action","position"),("action","inspect"),("station","station-1"),("station","station-2"),("step","S1"))])],
        declarations=declarations if declarations is not None else [declaration()]).validated_replace(**changes)


def codes(result):
    return {i.code for i in result.issues}


def test_normalization_is_lossless_deterministic_and_units_only():
    req = request()
    result = ops.normalize_operations(req)
    assert result.status == "normalized"
    assert result.operations[0].task_type == "position"
    assert result.operations[0].quantities[0].quantity.normalized.value == 25.4
    assert result.request == req
    assert result.request.declarations[0].parameters[0].observation.unit == "in"
    assert result.engineering_validation == result.safety_validation == "not_assessed"
    assert ops.normalize_operations(req).fingerprint() == result.fingerprint()
    assert ops.OperationContextResult.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("task,expected", [("setup","setup"),("positioning","position"),("transfer","transfer"),
    ("reorientation","reorient"),("fixture changes","fixture_change"),("inspection","inspect"),
    ("cure","cure"),("readiness","readiness_check"),("rework","rework"),("non-routine","nonroutine")])
def test_supplied_auxiliary_tasks_are_kept_in_original_order(task, expected):
    first = declaration(operation_type=task, dependencies=[entity("action","inspect")])
    result = ops.normalize_operations(request([first, declaration("op-2")]))
    assert [o.declaration.record_id for o in result.operations] == ["op-1","op-2"]
    assert result.operations[0].task_type == expected
    assert result.request.declarations[0].dependencies == first.dependencies


def test_unsupported_and_empty_operations_are_explicit_not_inferred_from_contact():
    d = declaration(operation_type="CAD contact", process=None)
    result = ops.normalize_operations(request([d]))
    assert result.status == "needs_information"
    assert result.operations[0].task_type is None
    assert result.request.declarations[0].operation_type == "CAD contact"
    assert "unsupported_operation" in codes(result)
    joining = ops.normalize_operations(request([d.validated_replace(operation_type="join")]))
    assert joining.operations[0].task_type == "join"
    assert joining.request.declarations[0].process is None
    assert "missing_process" in codes(joining)
    assert "missing_operations" in codes(ops.normalize_operations(request([])))


@pytest.mark.parametrize("field,code", [("action","missing_action"),("station","missing_station"),
    ("task_phase","missing_task_phase"),("operation_type","missing_operation_type")])
def test_absent_readiness_facts_remain_unknown(field, code):
    result = ops.normalize_operations(request([declaration(**{field: None})]))
    assert result.status == "needs_information" and code in codes(result)


@pytest.mark.parametrize("change", ["source_hash","source_revision","artifact_hash","typed_identity","step_as_action","missing_evidence","subject"])
def test_stale_and_mixed_identities_are_rejected(change):
    data = request().model_dump(mode="json")
    if change == "source_hash": data["inputs"][0]["sources"][0]["content_sha256"] = "b"*64
    if change == "source_revision": data["inputs"][0]["sources"][0]["revision"] = "B"
    if change == "artifact_hash": data["declarations"][0]["source"]["record_sha256"] = "b"*64
    if change == "typed_identity": data["declarations"][0]["targets"][0]["target_id"] = "display-label"
    if change == "step_as_action": data["declarations"][0]["action"] = data["declarations"][0]["presentation_steps"][0]
    if change == "missing_evidence": data["declarations"][0]["parameters"][0]["observation"]["attribution"]["sources"][0]["record_id"] = "missing"
    if change == "subject": data["declarations"][0]["parameters"][0]["observation"]["attribution"]["subject_id"] = "position"
    with pytest.raises(ValidationError): ops.normalize_operations(data)


@pytest.mark.parametrize("change,expected", [(dict(unit=None),"missing_unit"),
    (dict(value=None),"missing_value"),(dict(quantity_kind=None),"missing_quantity_kind"),
    (dict(unit="kg"),"unit_conversion_error"),
    (dict(value=None,representation="range",supplied_expression="1 to 2 in"),"unsupported_representation"),
    (dict(unresolved_reason="source owner has not resolved it"),"unresolved_parameter_evidence")])
def test_ambiguous_quantities_are_not_fabricated(change, expected):
    result = ops.normalize_operations(request([declaration(parameters=[parameter(**change)])]))
    assert expected in codes(result) and result.status == "needs_information"


@pytest.mark.parametrize("status", ["conflicting","unresolved","rejected"])
def test_unit_success_does_not_promote_unresolved_evidence(status):
    p = parameter()
    p = p.validated_replace(observation=p.observation.validated_replace(
        attribution=p.observation.attribution.validated_replace(evidence_status=status)))
    result = ops.normalize_operations(request([declaration(parameters=[p])]))
    assert result.operations[0].quantities[0].status == "normalized"
    assert result.status == "needs_information"
    assert "unresolved_parameter_evidence" in codes(result)


def test_missing_explicit_unit_target_and_meaning_mismatch():
    p = parameter().validated_replace(target=None)
    assert "missing_unit_target" in codes(ops.normalize_operations(request([declaration(parameters=[p])])))
    p = parameter().validated_replace(target=QuantityTarget(quantity_kind="force", unit="N"))
    assert "incompatible_meaning" in codes(ops.normalize_operations(request([declaration(parameters=[p])])))


def test_equivalent_units_are_not_conflicts_and_disagreements_preserve_both_claims():
    first = declaration()
    second = declaration("op-2", parameters=[parameter("length-2", 25.4, "mm")])
    assert not ops.normalize_operations(request([first,second])).conflicts
    second = second.validated_replace(parameters=[parameter("length-2", 30.0, "mm")])
    result = ops.normalize_operations(request([first,second]))
    assert result.status == "needs_information"
    assert len(result.conflicts) == 1
    assert result.conflicts[0].declarations == (first.as_reference(), second.as_reference())
    assert len(result.operations) == 2


@pytest.mark.parametrize("changes", [dict(condition_basis="observed"), dict(condition_scope="a later observation"),
    dict(task_phase="setup"), dict(station=entity("station","station-2"))])
def test_different_condition_scopes_do_not_invent_parameter_conflicts(changes):
    second = declaration("op-2", parameters=[parameter("length-2",30.0,"mm")], **changes)
    assert not ops.normalize_operations(request([declaration(),second])).conflicts


def test_process_material_and_condition_conflicts_and_gaps_survive():
    base = declaration(process="GMAW", materials=[dict(slot="surface",role="coating",subject=entity("part","motor"),
        specification="coating A",sources=[shared.ref("route")])], conditions=[dict(name="orientation",value="upright",sources=[shared.ref("route")])])
    other = base.validated_replace(record_id="op-2",process="GTAW",
        materials=[base.materials[0].validated_replace(specification="coating B")],
        conditions=[base.conditions[0].validated_replace(value="inverted")])
    result = ops.normalize_operations(request([base,other]))
    assert {c.field for c in result.conflicts} == {"process","coating:part:motor:surface","condition:orientation"}
    exact_names = ops.normalize_operations(request([base.validated_replace(process="Method-A"),
        base.validated_replace(record_id="op-2",process="Method A")]))
    assert [c.field for c in exact_names.conflicts] == ["process"]
    missing = base.validated_replace(materials=[base.materials[0].validated_replace(specification=None)],
        conditions=[base.conditions[0].validated_replace(value=None)], missing_facts=["Missing shielding gas"],
        conflicting_facts=["Source owner reports conflicting consumables"])
    assert {"missing_material_specification","missing_condition","source_missing_fact","source_conflict"} <= codes(ops.normalize_operations(request([missing])))


def test_manual_provenance_and_joining_review_scope_are_preserved():
    req = request()
    manual = req.inputs[0].validated_replace(kind="manual_worksheet")
    with pytest.raises(ValidationError): req.validated_replace(inputs=[manual])
    req = req.validated_replace(inputs=[manual],declarations=[declaration(authorship="manual")])
    assert ops.normalize_operations(req).request.declarations[0].authorship == "manual"
    req = req.validated_replace(inputs=[manual.validated_replace(kind="reviewed_joining")])
    assert "missing_review_scope" in codes(ops.normalize_operations(req))
    req = req.validated_replace(declarations=[req.declarations[0].validated_replace(
        review_scope="Method declaration only, no physical validation",review_evidence=[manual.record])])
    assert ops.normalize_operations(req).status == "normalized"


@pytest.mark.parametrize("change", ["normalized_value","task_type","issues","status","source"])
def test_serialized_results_cannot_launder_changed_input_or_derived_output(change):
    data = ops.normalize_operations(request([declaration(station=None)])).model_dump(mode="json")
    if change == "normalized_value": data["operations"][0]["quantities"][0]["quantity"]["normalized"]["value"] = 99
    if change == "task_type": data["operations"][0]["task_type"] = "weld"
    if change == "issues": data["issues"] = []
    if change == "status": data["status"] = "normalized"
    if change == "source": data["request"]["declarations"][0]["process"] = "invented method"
    with pytest.raises(ValidationError): ops.OperationContextResult.model_validate(data)


@pytest.mark.parametrize("change", ["process","parameters","source","settings"])
def test_changed_context_rejects_reuse_and_invalidates_bound_safety_and_content(change):
    previous = ops.normalize_operations(request())
    req = previous.request
    if change == "process": req = req.validated_replace(declarations=[declaration(process="supplied method")])
    if change == "parameters": req = req.validated_replace(declarations=[declaration(parameters=[parameter(value=2.0)])])
    if change == "source":
        data = req.model_dump(mode="json")
        data["context"]["sources"][0]["revision"] = data["inputs"][0]["sources"][0]["revision"] = "B"
        req = ops.OperationContextRequest.model_validate(data)
    if change == "settings":
        setting = req.context.settings[0].validated_replace(relevant_settings_sha256="c"*64)
        req = req.validated_replace(context=req.context.validated_replace(settings=[setting]))
    current = ops.normalize_operations(req)
    with pytest.raises(ValueError, match="Stale"): previous.assert_current(req)
    dependents = tuple(ops.DependentArtifact(kind=kind,record=shared.ref(kind),operation_context=previous.as_reference()) for kind in ("safety_finding","content"))
    invalidation = ops.context_invalidation(previous,current,dependents)
    assert invalidation.invalidated == dependents
    assert not ops.context_invalidation(previous,previous,dependents).invalidated
    assert ops.context_diagnostics(current,invalidation=invalidation)[0].code == "operation_context_changed"
    with pytest.raises(ValueError): ops.context_diagnostics(previous,invalidation=invalidation)
    with pytest.raises(ValueError): ops.context_invalidation(current,previous,dependents)


def test_catalogue_identity_inventory_reuses_current_canonical_contract():
    catalogue = shared.catalogue()
    source = ops.catalogue_input(catalogue)
    assert source.record == catalogue.as_reference()
    assert {e.target_id for e in source.entities if e.kind == "action"} == {a.record_id for a in catalogue.actions}
    assert ops.EntityKey(kind="part",target_id="motor") in source.entities
    assert ops.EntityKey(kind="occurrence",target_id="motor") in source.entities


def invocation(tmp_path, operation="early_context", control=None):
    import test_wi_workflow as workflow_samples
    from work_instruction.plan import _context
    req = workflow_samples.request(tmp_path)
    settings = resolve_settings(req.settings)
    call = StageCall(record_id="ops-call",revision="1",instruction=req.instruction,context=_context(req,settings),
        settings=settings,owner_id="ops_context",operation=operation,dependencies=(),requirements=())
    return Invocation(call,{},control or RunControl())


def projection(inv):
    req = request()
    return req.validated_replace(context=inv.call.context,invocation=inv.call.as_reference(),
        inputs=[req.inputs[0].validated_replace(sources=inv.call.context.sources)])


@pytest.mark.parametrize("operation", ["early_context","state_context"])
def test_existing_workflow_binding_carries_payload_and_honest_readiness(tmp_path, operation):
    inv = invocation(tmp_path,operation)
    binding = ops.bind_operation_context(projection,projection_revision="fixture-1")
    response = binding.run(inv).result
    assert response.context_ready and response.outcome == "succeeded"
    payload = ops.OperationContextResult.model_validate_json(response.payloads[0].data_json)
    assert payload.request.invocation == inv.call.as_reference()
    missing = ops.bind_operation_context(lambda i: projection(i).validated_replace(declarations=[]),projection_revision="fixture-2").run(inv).result
    assert missing.outcome == "needs_information" and not missing.context_ready
    assert missing.payloads and missing.findings[0].code == "missing_operations"


def test_binding_rejects_stale_call_and_context(tmp_path):
    inv = invocation(tmp_path)
    for project in (lambda i: projection(i).validated_replace(invocation=shared.ref("old-call")),
                    lambda i: projection(i).validated_replace(context=i.call.context.validated_replace(assembly_revision="old"))):
        with pytest.raises(ValueError): ops.bind_operation_context(project,projection_revision="fixture").run(inv)


@pytest.mark.parametrize("reason", ["cancelled","budget_limited","cancelled_after_normalization"])
def test_binding_preserves_cancellation_and_budget(tmp_path, reason):
    state = {"cancelled":reason=="cancelled"}
    control = RunControl(cancelled=lambda:state["cancelled"],clock=lambda:5.0,deadline=1.0 if reason=="budget_limited" else None)
    inv = invocation(tmp_path,control=control)
    calls = []
    def project(i):
        calls.append(i)
        state["cancelled"] = True
        return projection(i)
    result = ops.bind_operation_context(project,projection_revision="fixture").run(inv).result
    assert result.outcome == ("budget_limited" if reason=="budget_limited" else "cancelled")
    assert not result.context_ready
    assert bool(result.payloads) == bool(calls) == (reason=="cancelled_after_normalization")


def test_shared_reporter_records_versioned_context_findings_and_invalidation(tmp_path):
    from datetime import datetime, timezone
    import test_wi_run_records as reporting
    from run_records import RunStore
    previous = ops.normalize_operations(request())
    result = ops.normalize_operations(request([declaration(process="new declared method",station=None)]))
    dependent = ops.DependentArtifact(kind="content",record=shared.ref("content"),operation_context=previous.as_reference())
    invalidation = ops.context_invalidation(previous,result,(dependent,))
    event = ops.operation_context_event(result,event_id="operation-facts",run_id="run-1",attempt_id="attempt-1",
        timestamp=datetime(2026,11,26,tzinfo=timezone.utc),clock_session_id="test-process",elapsed_ns=1,invalidation=invalidation)
    store = RunStore(tmp_path/"records")
    manifest = reporting.manifest(context=result.request.context)
    manifest_ref = store.create_run(manifest)
    store.append_event(event,expected_manifest=manifest_ref)
    stored = store.read_report("run-1").events[0].event
    assert stored == event
    assert stored.owner_id == "ops_context"
    assert {d.code for d in stored.diagnostics} == {"missing_station","operation_context_changed"}
    assert dependent.record in stored.diagnostics[1].sources
    assert result.request.as_reference() in stored.related_records


def test_real_workflow_uses_normalizer_payload_and_reports_missing_action_without_promotion(tmp_path, monkeypatch):
    import test_wi_workflow as workflow_samples
    from work_instruction.plan import plan_instructions
    owners = workflow_samples.Owners(monkeypatch)
    def missing_action(inv):
        owners.current = inv.call
        req = projection(inv)
        return req.validated_replace(declarations=[req.declarations[0].validated_replace(action=None)])
    owners.bindings["ops_context"] = ops.bind_operation_context(missing_action,projection_revision="fixture-1")
    result = plan_instructions(workflow_samples.request(tmp_path,"manual_recipe"),services=owners.services)
    stage = next(s.result for s in result.stages if s.owner_id == "ops_context")
    assert stage.outcome == "needs_information" and not stage.context_ready
    assert stage.payloads[0].owner_schema == ops.SCHEMA
    assert any(i.code == "missing_action" for i in result.issues)
    assert not result.output_scope.release_authorized


def test_workflow_can_resolve_provisional_early_facts_at_declared_action_boundary(tmp_path, monkeypatch):
    import test_wi_workflow as workflow_samples
    from work_instruction.plan import ContextNeed, OwnerResponse, plan_instructions
    owners = workflow_samples.Owners(monkeypatch)
    def staged_facts(inv):
        owners.current = inv.call
        req = projection(inv)
        if inv.call.operation == "early_context":
            req = req.validated_replace(declarations=[req.declarations[0].validated_replace(action=None)])
        else:
            catalogue = next(d.catalogue for d in reversed(inv.call.dependencies) if d.catalogue is not None)
            req = req.validated_replace(inputs=[*req.inputs,ops.catalogue_input(catalogue)],
                declarations=[req.declarations[0].validated_replace(action=ops.EntityReference(
                    kind="action",target_id="position",owner=catalogue.as_reference()))])
        return req
    owners.bindings["ops_context"] = ops.bind_operation_context(staged_facts,projection_revision="fixture-1")
    def action_boundary(call, response):
        if any(d.owner_id == "ops_context" and d.context_ready for d in call.dependencies):
            return response
        return OwnerResponse(response.result.validated_replace(context_needs=[ContextNeed(owner_id="ops_context",
            reason="Canonical actions are now supplied; normalize their declared operation facts",
            dependencies=[response.result.catalogue.as_reference()])]))
    owners.changes[("wi_search_bridge","prepare")] = action_boundary
    result = plan_instructions(workflow_samples.request(tmp_path),services=owners.services)
    stages = [s.result for s in result.stages if s.owner_id == "ops_context"]
    assert [s.context_ready for s in stages] == [False,True]
    assert result.output_scope.requested_completion == "complete", [i.message for i in result.issues]
    assert result.output_scope.validation_scope == "declared_model"
    assert not result.output_scope.release_authorized


def test_exported_contract_schemas_and_synthetic_example_match():
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root/"docs/OPERATION_CONTEXT_NORMALIZER_INDEX.json").read_text(encoding="utf-8"))
    assert (index["mindmap_bubble"],index["name"]) == (ops.OWNER_ID,ops.BUBBLE_NAME)
    for schema in index["schemas"]:
        assert json.loads((root/schema["path"]).read_text(encoding="utf-8")) == getattr(ops,schema["class_name"]).model_json_schema()
    for example in index["examples"]:
        req = ops.OperationContextRequest.model_validate_json((root/example["path"]).read_text(encoding="utf-8"))
        assert ops.normalize_operations(req).status == "normalized"
