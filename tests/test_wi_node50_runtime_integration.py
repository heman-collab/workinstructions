"""Current joining evidence across the JSON/runtime boundary."""
from types import SimpleNamespace

import pytest

import test_wi_reviewed_joining_bridge as sample
from work_instruction import reviewed_joining_bridge as bridge
from work_instruction.workflow_runtime import BY_ID, NativeRun


def session(tmp_path, request):
    connections = request.validation_request.connections
    run = NativeRun(tmp_path / 'source.step', tmp_path / 'run',
        {'owners': {'wi_reviewed_joining': {'request': request.model_dump(mode='json')}}})
    run.products.update(source=SimpleNamespace(context=request.context),
        sources=request.context.sources, settings=connections.request.settings,
        wi_interfaces=connections,
        wi_joint_rules=bridge.validator.validate_joining(request.validation_request))
    return run


@pytest.mark.parametrize('decision,incomplete', [(None, False), ('accepted', False),
    ('accepted', True), ('rejected', False)])
def test_node50_json_dispatch_retains_validation_reviews_tooling_and_gaps(tmp_path, decision, incomplete):
    request = sample.request(decision=decision, incomplete=incomplete)
    run = session(tmp_path, request)
    run.invoke(BY_ID['wi_reviewed_joining'])
    result = run.products['wi_reviewed_joining']
    assert result.request == request
    assert result.validation == run.products['wi_joint_rules']
    assert result.request.reviews == request.reviews
    assert result.tooling == (request.validation_request.tooling.as_reference()
                             if request.validation_request.tooling else None)
    if incomplete or decision == 'rejected':
        assert not result.eligible_hardware and result.joints[0].unresolved
        assert run.stages[-1]['status'] == 'needs_information'
    else:
        assert result.eligible_hardware
    assert (run.directory / 'wi_reviewed_joining.json').is_file()


def test_node50_explicit_json_rejects_old_connections_and_clears_previous_handoff(tmp_path):
    request = sample.request()
    run = session(tmp_path, request)
    run.invoke(BY_ID['wi_reviewed_joining'])
    assert 'wi_reviewed_joining' in run.products
    # A newly executed query is valid native evidence but supersedes the old
    # query in the explicitly supplied JSON validation request.
    owner = bridge.validator.connection_owner
    current = request.validation_request.connections.request.validated_replace(
        record_id='replacement-connection-query', revision='2')
    run.products['wi_interfaces'] = owner.query_connections(current)
    run.invoke(BY_ID['wi_reviewed_joining'])
    assert 'wi_reviewed_joining' not in run.products
    assert 'wi_reviewed_joining' not in run.products['requests']
    assert run.stages[-1]['status'] == 'needs_information'
    assert 'stale connection' in str(run.stages[-1]).lower()
    run.products['wi_interfaces'] = request.validation_request.connections
    run.invoke(BY_ID['wi_reviewed_joining'])
    assert run.products['wi_reviewed_joining'].request == request


def test_node50_missing_validator_dependency_revokes_previous_handoff(tmp_path):
    request = sample.request()
    run = session(tmp_path, request)
    run.invoke(BY_ID['wi_reviewed_joining'])
    assert 'wi_reviewed_joining' in run.products
    run.products.pop('wi_joint_rules')
    run.invoke(BY_ID['wi_reviewed_joining'])
    assert 'wi_reviewed_joining' not in run.products
    assert 'wi_reviewed_joining' not in run.products['requests']
    assert run.stages[-1]['status'] == 'waiting_for_upstream'


def test_node50_default_binding_consumes_current_validator_request(tmp_path):
    request = sample.request(decision='accepted')
    run = session(tmp_path, request)
    run.inputs['owners']['wi_reviewed_joining']['request'].pop('validation_request')
    run.invoke(BY_ID['wi_reviewed_joining'])
    result = run.products['wi_reviewed_joining']
    assert result.validation == run.products['wi_joint_rules']
    assert result.request.validation_request == request.validation_request
    assert result.request.reviews == request.reviews


def test_node50_recipe_reference_is_not_a_joining_declaration(tmp_path):
    from work_instruction.assembly_contracts import AssemblyJoint
    request = sample.request()
    spec = request.validation_request.specifications[0]
    joint = AssemblyJoint(joint_id=spec.joint_id, occurrence_ids=spec.occurrence_ids,
        connection_evidence=(request.validation_request.connections.as_reference(),),
        specification=spec.as_reference())
    # The recipe catalogue preserves the reference, not the source declaration.
    # It cannot be substituted for a native validator specification.
    with pytest.raises(ValueError):
        bridge.validator.JoiningSpecification.model_validate(joint.model_dump())


def authored_recipe(request):
    from work_instruction.assembly_contracts import (
        AssemblyJoint, AssemblyAction, ActionCatalogue, CanonicalRecipe, RecipeHandoff)
    validation = request.validation_request
    spec = validation.specifications[0]
    model = validation.connections.request.scene.model.validated_replace(context=request.context,
        joints=(AssemblyJoint(joint_id=spec.joint_id, occurrence_ids=spec.occurrence_ids,
            connection_evidence=(validation.connections.as_reference(),), specification=spec.as_reference()),))
    action = AssemblyAction(record_id='authored-join', revision='1', kind='join',
        occurrences=(), joint_ids=(spec.joint_id,), authored_by='author', provenance='authored')
    cat = ActionCatalogue(record_id='authored-catalogue', revision='1', context=request.context,
        model=model, actions=(action,))
    recipe = CanonicalRecipe(record_id='authored-recipe', revision='1', context=request.context,
        catalogue=cat.as_reference(), origin='manual_recipe', origin_record=action.as_reference(),
        physical_scope='unassessed', actions=(action,), status='ready_for_rendering',
        steps=(dict(step_id='join-step',title='Join',text='Use the supplied specification',
            wording_provenance='authored',actions=(dict(action_id=action.record_id,segment=1),)),),
        action_to_steps=(dict(action=action.as_reference(),step_ids=('join-step',)),))
    return RecipeHandoff(catalogue=cat,recipe=recipe)


@pytest.mark.parametrize('incomplete', [False, True])
def test_node50_recipe_resolves_original_declarations_through_runtime(tmp_path, incomplete):
    request = sample.request(decision='accepted', incomplete=incomplete)
    recipe = authored_recipe(request)
    run = session(tmp_path, request)
    run.inputs['recipe'] = recipe.model_dump(mode='json')
    run.invoke(BY_ID['wi_reviewed_joining'])
    result = run.products['wi_reviewed_joining']
    assert result.validation.request == request.validation_request
    assert recipe.recipe.as_reference() in result.request.context.dependencies
    assert recipe.catalogue.as_reference() in result.request.context.dependencies
    assert result.request.reviews == request.reviews
    assert result.request.revision != request.revision
    assert bool(result.eligible_hardware) == (not incomplete)
    changed = recipe.recipe.validated_replace(revision='2')
    run.inputs['recipe'] = recipe.validated_replace(recipe=changed).model_dump(mode='json')
    run.invoke(BY_ID['wi_reviewed_joining'])
    assert run.products['wi_reviewed_joining'].request.revision != result.request.revision


def test_node50_recipe_stale_reference_and_connection_rejected(tmp_path):
    request = sample.request()
    recipe = authored_recipe(request)
    run = session(tmp_path, request)
    for field in ('specification', 'connection_evidence'):
        raw = recipe.model_dump(mode='json')
        joint = raw['catalogue']['model']['joints'][0]
        ref = joint[field][0] if field == 'connection_evidence' else joint[field]
        ref['revision'] = 'stale'
        # Keep the recipe's catalogue reference structurally current; the
        # recipe adapter must still reject its stale domain reference.
        from work_instruction.assembly_contracts import ActionCatalogue
        cat = ActionCatalogue.model_validate(raw['catalogue'])
        raw['recipe']['catalogue'] = cat.as_reference().model_dump(mode='json')
        run.inputs['recipe'] = raw
        run.invoke(BY_ID['wi_reviewed_joining'])
        assert 'wi_reviewed_joining' not in run.products
        assert run.stages[-1]['status'] == 'needs_information'
