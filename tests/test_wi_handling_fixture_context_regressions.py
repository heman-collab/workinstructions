"""Only load/operation relationships and company-trigger comparison boundaries."""
import math

import pytest
from pydantic import ValidationError

import handling_fixture_context as hc
import operation_context as ops
import workplace_context as wp
import test_wi_complete_contracts as shared
import test_wi_handling_fixture_context as samples


def with_load(req, identities):
    load = req.task.load.validated_replace(occurrence_ids=identities,
        centre_of_mass=req.task.load.centre_of_mass.validated_replace(frame_id=identities[0]))
    return samples.rebind(req, task=req.task.validated_replace(load=load,
        poses=[dict(occurrence_id=i, placement=shared.pose(i)) for i in identities]))


def with_targets(req, targets, *, inputs=None):
    d = req.operations.request.declarations[0].validated_replace(revision="2", targets=targets)
    operations = ops.normalize_operations(req.operations.request.validated_replace(declarations=[d],
        inputs=inputs if inputs is not None else req.operations.request.inputs))
    workplace = wp.normalize_workplace_context(req.workplace.request.validated_replace(operation_context=operations.as_reference()))
    evidence = wp.normalize_workplace_context(req.evidence.request.validated_replace(operation_context=operations.as_reference()))
    return samples.rebind(req, task=req.task.validated_replace(operation=d.as_reference(), operations=operations.as_reference(),
        workplace=workplace.as_reference()), operations=operations, workplace=workplace, evidence=evidence)


def target(req, kind, identity, owner=None):
    return ops.EntityReference(kind=kind, target_id=identity, owner=owner or req.catalogue.as_reference())


def test_motor_operation_rejects_base_load_despite_shared_assembly_group_and_joint():
    req = samples.request()
    assert req.catalogue.actions[0].joint_ids == ("J1",)
    assert req.catalogue.model.groups[0].occurrence_ids == ("base", "motor")
    with pytest.raises(ValueError, match="[Ll]oad.*(action|operation)"):
        with_load(req, ["base"])


def test_operation_target_disagreement_cannot_hide_behind_the_correct_action_id():
    req = samples.request()
    with pytest.raises(ValueError, match="[Ll]oad.*operation"):
        with_targets(req, [target(req, "occurrence", "base")])


def test_including_the_correct_part_does_not_authorize_unrelated_load_members():
    cat = shared.catalogue()
    # The joint remains contextual evidence; it does not silently expand an
    # action that already explicitly identifies the motor occurrence.
    cat = cat.validated_replace(model=cat.model.validated_replace(groups=[]))
    req = samples.request(cat)
    with pytest.raises(ValueError, match="[Ll]oad.*(action|operation)"):
        with_load(req, ["motor", "base"])


def test_declared_whole_subassembly_containing_the_operation_target_remains_supported():
    req = with_load(samples.request(), ["base", "motor"])
    result = hc.normalize_handling_context(req)
    assert result.status == "normalized"
    assert result.request.task.load.occurrence_ids == ("base", "motor")
    assert result.suitability == "not_assessed"


@pytest.mark.parametrize("kind,identity", [("group", "unit"), ("joint", "J1")])
def test_explicit_group_or_joint_actions_resolve_their_actual_members(kind, identity):
    cat = shared.catalogue()
    action = cat.actions[0].validated_replace(occurrences=[],
        group_ids=[identity] if kind=="group" else [], joint_ids=[identity] if kind=="joint" else [])
    cat = cat.validated_replace(actions=[action, *cat.actions[1:]])
    req = samples.request(cat)
    req = with_targets(req, [target(req, kind, identity)])
    assert hc.normalize_handling_context(with_load(req, ["base", "motor"])).status == "normalized"


@pytest.mark.parametrize("owner", ["catalogue", "model"])
def test_current_physical_targets_keep_their_versioned_owner(owner):
    req = samples.request()
    if owner == "catalogue":
        assert hc.normalize_handling_context(req).status == "normalized"
        return
    model_ref = req.catalogue.model.as_reference()
    model_input = ops.OperationInput(record=model_ref, kind="engineering", sources=req.context.sources,
        entities=[dict(kind="occurrence", target_id="motor")])
    req = with_targets(req, [target(req, "occurrence", "motor", model_ref)], inputs=[*req.operations.request.inputs, model_input])
    assert hc.normalize_handling_context(req).status == "normalized"


def test_part_definition_uses_canonical_action_occurrences_instead_of_replacing_identity():
    req = samples.request()
    req = with_targets(req, [target(req, "part", "motor")])
    assert hc.normalize_handling_context(req).status == "normalized"
    with pytest.raises(ValueError, match="[Ll]oad.*(action|operation)"):
        with_load(req, ["base"])


def test_unmapped_source_target_is_unresolved_even_when_its_label_matches():
    req = samples.request()
    foreign = shared.ref("source-occurrence-map")
    source = ops.OperationInput(record=foreign, kind="engineering", sources=req.context.sources,
        entities=[dict(kind="occurrence", target_id="motor")])
    req = with_targets(req, [target(req, "occurrence", "motor", foreign)], inputs=[*req.operations.request.inputs, source])
    result = hc.normalize_handling_context(req)
    assert result.status == "needs_information"
    assert "unresolved_load_scope" in {i.code for i in result.issues}


def test_workflow_cannot_accept_a_misbound_load_by_updating_the_use_references(tmp_path):
    inv, req = samples.workflow_case(tmp_path)
    with pytest.raises(ValueError, match="[Ll]oad.*(action|operation)"):
        hc.bind_handling_context(lambda _: with_load(req, ["base"]), projection_revision="scope-regression").run(inv)


def policy_result(value, unit, threshold, threshold_unit, *, trigger="at_least", output_unit="kg"):
    req = samples.request()
    mass = samples.fact("mass", value=value, unit=unit).validated_replace(target=hc.QuantityTarget(quantity_kind="mass", unit=output_unit))
    req = samples.rebind(req, task=req.task.validated_replace(load=req.task.load.validated_replace(mass=mass)))
    limit = samples.fact("threshold", subject="policy", value=threshold, unit=threshold_unit).validated_replace(
        target=hc.QuantityTarget(quantity_kind="mass", unit=output_unit))
    policy = hc.CompanyPolicy(record_id="policy", revision="1", task=req.task.as_reference(), adopted=True,
        source=shared.ref("policy-source"), adoption_evidence=[shared.ref("adoption")], measurement=mass.observation.as_reference(),
        threshold=limit, trigger=trigger, required_check="Explicit company handling review")
    return hc.normalize_handling_context(req.validated_replace(policies=[policy]))


@pytest.mark.parametrize("trigger,expected", [("at_least", "triggered"), ("greater_than", "not_triggered")])
@pytest.mark.parametrize("values", [(700., "g", .7, "kg"), (.7, "kg", 700., "g"),
    (700e-200, "g", .7e-200, "kg"), (700e200, "g", .7e200, "kg"), (0., "g", 0., "kg")])
def test_equivalent_quantities_have_the_same_company_boundary_decision(values, trigger, expected):
    result = policy_result(*values, trigger=trigger)
    assert result.policies[0].status == expected
    policy = result.request.policies[0]
    assert any(c.purpose == policy.required_check for c in result.required_checks) == (expected == "triggered")
    assert result.request.task.load.mass.observation.value == values[0]
    assert result.request.task.load.mass.observation.unit == values[1]
    assert policy.threshold.observation.value == values[2]
    assert policy.threshold.observation.unit == values[3]
    assert hc.HandlingContextResult.model_validate_json(result.model_dump_json()) == result
    assert result.suitability == "not_assessed"


@pytest.mark.parametrize("values,trigger,expected", [
    ((700.000001, "g", .7, "kg"), "greater_than", "triggered"),
    ((699.999999, "g", .7, "kg"), "at_least", "not_triggered"),
    ((1e-250, "g", 0., "kg"), "greater_than", "triggered"),
    ((math.nextafter(.7, math.inf), "kg", .7, "kg"), "greater_than", "triggered"),
    ((.7, "kg", math.nextafter(.7, math.inf), "kg"), "at_least", "not_triggered"),
    ((math.nextafter(1e-320, math.inf), "g", 1e-320, "g"), "greater_than", "triggered"),
])
def test_real_differences_remain_exact_without_manufacturing_or_absolute_tolerance(values, trigger, expected):
    assert policy_result(*values, trigger=trigger).policies[0].status == expected


def test_fixed_decision_cannot_be_reloaded_as_the_old_rounded_outcome():
    result = policy_result(.7, "kg", 700., "g")
    legacy = result.model_dump(mode="json")
    legacy["implementation_revision"] = "wi-handling-fixture-context-1"
    with pytest.raises(ValidationError):
        hc.HandlingContextResult.model_validate(legacy)
    data = result.model_dump(mode="json")
    data["policies"][0]["status"] = "not_triggered"
    data["required_checks"] = [c for c in data["required_checks"] if c["purpose"] != "Explicit company handling review"]
    with pytest.raises(ValidationError):
        hc.HandlingContextResult.model_validate(data)
