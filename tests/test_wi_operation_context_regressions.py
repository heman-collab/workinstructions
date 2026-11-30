"""Current catalogue handoffs and conversion-roundoff regressions only."""
from dataclasses import replace
from itertools import permutations
import json
import math

import pytest
from pydantic import ValidationError

import operation_context as ops
import test_wi_complete_contracts as shared
import test_wi_operation_context as samples
from work_instruction.assembly_contracts import RecipeHandoff
from work_instruction.assembly_measurements import QuantityTarget
from work_instruction.plan import OwnerResult


def catalogues(inv):
    base = shared.catalogue()
    model = base.model.validated_replace(context=inv.call.context,
        inputs=base.model.inputs.validated_replace(sources=inv.call.instruction.inputs.sources))
    old = base.validated_replace(context=inv.call.context, model=model)
    current = old.validated_replace(revision="2", actions=[old.actions[0].validated_replace(
        revision="2", method="Current corrected process declaration"), *old.actions[1:]])
    return old, current


def dependency(inv, catalogue, via="catalogue"):
    products = {"catalogue": catalogue}
    if via == "recipe":
        recipe = shared.recipe(catalogue, origin="manual_recipe").validated_replace(context=inv.call.context)
        products = {"recipe": RecipeHandoff(catalogue=catalogue, recipe=recipe)}
    return OwnerResult(record_id=f"producer:{catalogue.revision}", revision=catalogue.revision,
        owner_id="wi_cad_entry" if via == "catalogue" else "wi_manual_adapter", operation="prepare",
        call=shared.ref("producer-call"), context=inv.call.context, outcome="succeeded", **products)


def project_catalogue(inv, catalogue):
    req = samples.projection(inv)
    declaration = req.declarations[0].validated_replace(source=catalogue.as_reference(),
        process=catalogue.actions[0].method, action=ops.EntityReference(kind="action",
            target_id="position", owner=catalogue.as_reference()))
    return req.validated_replace(inputs=[*req.inputs, ops.catalogue_input(catalogue)], declarations=[declaration])


@pytest.mark.parametrize("via", ["catalogue", "recipe"])
@pytest.mark.parametrize("mismatch", ["revision", "fingerprint", "identity", "relabeled"])
def test_workflow_rejects_stale_catalogue_even_with_current_context_and_call(tmp_path, via, mismatch):
    inv = samples.invocation(tmp_path, operation="state_context")
    old, current = catalogues(inv)
    if mismatch == "fingerprint":
        old = old.validated_replace(revision=current.revision)
    if mismatch == "identity":
        current = current.validated_replace(record_id="replacement-catalogue")
    inv = replace(inv, call=inv.call.validated_replace(dependencies=[dependency(inv,current,via)]))
    def project(call):
        req = project_catalogue(call, old)
        if mismatch == "relabeled":
            req = req.validated_replace(inputs=[*req.inputs[:-1], req.inputs[-1].validated_replace(kind="manufacturing_route")])
        return req
    # The call and raw sources are current; only the projected action artifact is stale.
    assert project(inv).invocation == inv.call.as_reference()
    project(inv).context.assert_current(inv.call.context)
    with pytest.raises(ValueError, match="catalogue"):
        ops.bind_operation_context(project, projection_revision="regression").run(inv)


@pytest.mark.parametrize("via", ["catalogue", "recipe"])
def test_current_catalogue_passes_and_old_dependency_history_does_not_override_it(tmp_path, via):
    inv = samples.invocation(tmp_path, operation="state_context")
    old, current = catalogues(inv)
    inv = replace(inv, call=inv.call.validated_replace(dependencies=[dependency(inv,old),dependency(inv,current,via)]))
    result = ops.bind_operation_context(lambda call: project_catalogue(call,current), projection_revision="regression").run(inv).result
    assert result.outcome == "succeeded" and result.context_ready
    payload = ops.OperationContextResult.model_validate_json(result.payloads[0].data_json)
    assert payload.request.declarations[0].action.owner == current.as_reference()
    with pytest.raises(ValueError, match="catalogue"):
        ops.bind_operation_context(lambda call: project_catalogue(call,old), projection_revision="regression").run(inv)


def test_canonical_input_without_current_catalogue_is_not_marked_ready(tmp_path):
    inv = samples.invocation(tmp_path)
    old, _ = catalogues(inv)
    with pytest.raises(ValueError, match="catalogue"):
        ops.bind_operation_context(lambda call: project_catalogue(call,old), projection_revision="regression").run(inv)


def test_current_fingerprint_does_not_authorize_an_invented_action_inventory(tmp_path):
    inv = samples.invocation(tmp_path, operation="state_context")
    _, current = catalogues(inv)
    inv = replace(inv, call=inv.call.validated_replace(dependencies=[dependency(inv,current)]))
    def project(call):
        req = project_catalogue(call,current)
        inventory = req.inputs[-1].validated_replace(entities=[*req.inputs[-1].entities,
            ops.EntityKey(kind="action",target_id="invented-action")])
        declaration = req.declarations[0].validated_replace(action=ops.EntityReference(kind="action",
            target_id="invented-action",owner=current.as_reference()))
        return req.validated_replace(inputs=[*req.inputs[:-1],inventory],declarations=[declaration])
    with pytest.raises(ValueError, match="catalogue"):
        ops.bind_operation_context(project, projection_revision="regression").run(inv)


@pytest.mark.parametrize("field", ["action", "dependencies"])
def test_known_catalogue_cannot_be_bypassed_using_route_action_inventory(tmp_path, field):
    inv = samples.invocation(tmp_path, operation="state_context")
    _, current = catalogues(inv)
    inv = replace(inv, call=inv.call.validated_replace(dependencies=[dependency(inv,current)]))
    def project(call):
        req = project_catalogue(call,current)
        change = {"action": samples.entity("action","position")} if field == "action" else {
            "dependencies": [samples.entity("action","inspect")]}
        return req.validated_replace(declarations=[req.declarations[0].validated_replace(**change)])
    with pytest.raises(ValueError, match="catalogue"):
        ops.bind_operation_context(project, projection_revision="regression").run(inv)


def comparison(pairs, *, kind="length", target="mm"):
    declarations = []
    for index, (value,unit) in enumerate(pairs):
        parameter = samples.parameter(f"quantity-{index}",value,unit,quantity_kind=kind).validated_replace(
            target=QuantityTarget(quantity_kind=kind,unit=target))
        declarations.append(samples.declaration(f"operation-{index}",parameters=[parameter]))
    return ops.normalize_operations(samples.request(declarations))


@pytest.mark.parametrize("pairs,kind,target", [
    (((12.,"in"),(304.8,"mm")),"length","mm"),
    (((3.,"ft"),(914.4,"mm")),"length","mm"),
    (((12e-200,"in"),(304.8e-200,"mm")),"length","m"),
    (((12e200,"in"),(304.8e200,"mm")),"length","m"),
    (((0.,"degC"),(32.,"degF")),"temperature","K"),
    (((0.,"K"),(-459.67,"degF")),"temperature","K"),
])
def test_equivalent_unit_values_ignore_only_conversion_roundoff(pairs,kind,target):
    result = comparison(pairs,kind=kind,target=target)
    assert result.status == "normalized" and not result.conflicts
    originals = [d.parameters[0].observation for d in result.request.declarations]
    assert [(o.value,o.unit) for o in originals] == list(pairs)
    assert result.engineering_validation == result.safety_validation == "not_assessed"
    assert ops.OperationContextResult.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("pairs", [
    ((12.,"in"),(304.800000001,"mm")),
    ((12e-200,"in"),(304.800000001e-200,"mm")),
    ((12e200,"in"),(304.800000001e200,"mm")),
    ((1.,"mm"),(math.nextafter(1.,math.inf),"mm")),
    ((0.,"m"),(1e-250,"mm")),
])
def test_actual_differences_remain_conflicts_without_manufacturing_tolerance(pairs):
    result = comparison(pairs)
    assert result.status == "needs_information" and len(result.conflicts) == 1
    assert len(result.conflicts[0].values) == 2


def test_quantity_meaning_and_all_pairs_remain_distinct():
    # Nearby claims must not form a transitive tolerance chain that hides the extremes.
    pairs = [(1.,"m"),(1000.000000000001,"mm"),(100.00000000000023,"cm")]
    assert not comparison(pairs[:2]).conflicts
    assert not comparison(pairs[1:]).conflicts
    for ordered in permutations(pairs):
        assert comparison(ordered).conflicts
    first = samples.parameter()
    other = samples.parameter("force",first.observation.value, "N",quantity_kind="force").validated_replace(
        target=QuantityTarget(quantity_kind="force",unit="N"))
    result = ops.normalize_operations(samples.request([samples.declaration(parameters=[first]),
        samples.declaration("op-2",parameters=[other])]))
    assert result.conflicts


def test_roundoff_fix_does_not_allow_tampered_conversion_receipts():
    result = comparison([(12.,"in"),(304.8,"mm")])
    data = json.loads(result.model_dump_json())
    data["operations"][0]["quantities"][0]["quantity"]["normalized"]["value"] = 305.
    with pytest.raises(ValidationError):
        ops.OperationContextResult.model_validate(data)
