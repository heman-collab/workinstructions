"""Actual runtime operation binding: current calls, evidence and rejection."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
import operation_context as operations
import test_wi_operation_context as samples
import test_wi_operation_context_regressions as catalogues
from work_instruction.workflow_runtime import NativeRun


def session(tmp_path, invocation, request):
    run = NativeRun(tmp_path / 'source.step', tmp_path / 'run', {
        'owners': {'ops_context': {'request': request.model_dump(mode='json')}}})
    run.products.update(source=SimpleNamespace(context=invocation.call.context),
                        sources=invocation.call.instruction.inputs.sources,
                        settings=invocation.call.settings)
    return run


def test_runtime_dispatch_preserves_original_quantities_and_invocation(tmp_path):
    inv = samples.invocation(tmp_path)
    request = samples.projection(inv)
    run = session(tmp_path, inv, request)
    result = run.operation_binding().run(inv).result
    assert result.context_ready
    native = run.products['ops_context']
    assert native.request == request
    assert native.operations[0].quantities[0].quantity.normalized.value == pytest.approx(25.4)
    saved = operations.OperationContextResult.model_validate_json((run.directory / 'ops_context.json').read_bytes())
    assert saved == native


def test_runtime_refresh_rejects_old_call_and_removes_ready_product(tmp_path):
    inv = samples.invocation(tmp_path)
    run = session(tmp_path, inv, samples.projection(inv))
    binding = run.operation_binding()
    assert binding.run(inv).result.context_ready
    newer = replace(inv, call=inv.call.validated_replace(record_id='next-call',operation='state_context'))
    with pytest.raises(ValueError, match='invocation'):
        binding.run(newer)
    assert 'ops_context' not in run.products
    assert 'ops_context' not in run.products['requests']
    assert run.stages[-1]['status'] == 'needs_information'
    run.inputs['owners']['ops_context']['request'] = samples.projection(newer).model_dump(mode='json')
    assert binding.run(newer).result.context_ready
    assert run.products['ops_context'].request.invocation == newer.call.as_reference()


@pytest.mark.parametrize('stale', [False, True])
def test_runtime_checks_current_action_owner_not_just_raw_sources(tmp_path, stale):
    inv = samples.invocation(tmp_path, operation='state_context')
    old, current = catalogues.catalogues(inv)
    inv = replace(inv, call=inv.call.validated_replace(dependencies=[catalogues.dependency(inv,current)]))
    request = catalogues.project_catalogue(inv, old if stale else current)
    run = session(tmp_path, inv, request)
    if stale:
        with pytest.raises(ValueError, match='catalogue'):
            run.operation_binding().run(inv)
        assert 'ops_context' not in run.products
    else:
        assert run.operation_binding().run(inv).result.context_ready
        assert run.products['ops_context'].request.declarations[0].action.owner == current.as_reference()


def test_runtime_missing_operations_remain_explicit(tmp_path):
    inv = samples.invocation(tmp_path)
    run = session(tmp_path, inv, samples.projection(inv).validated_replace(declarations=[]))
    result = run.operation_binding().run(inv).result
    assert not result.context_ready and result.outcome == 'needs_information'
    assert any(f.code == 'missing_operations' for f in result.findings)


@pytest.mark.parametrize('unresolved',[False,True])
def test_canonical_action_projection_retains_original_parameter_units(tmp_path,unresolved):
    from work_instruction.operation_source_bridge import project_operations
    inv=samples.invocation(tmp_path)
    _,catalogue=catalogues.catalogues(inv)
    if unresolved:
        from work_instruction.assembly_contracts import SourcedQuantity
        supplied=SourcedQuantity(name='specified_torque',sources=catalogue.actions[0].parameters[0].sources,
            value={'resolution':'unresolved','representation':'range','supplied_expression':'10-12 N*m','unit':'N*m',
                   'quantity_kind':'torque','unresolved_reason':'Range requires engineering interpretation'})
        catalogue=catalogue.validated_replace(actions=(catalogue.actions[0].validated_replace(parameters=(supplied,)),*catalogue.actions[1:]))
    projected=project_operations(context=inv.call.context,catalogue=catalogue)
    result=operations.normalize_operations(projected)
    supplied=[p for action in catalogue.actions for p in action.parameters]
    mapped=[p for declaration in result.request.declarations for p in declaration.parameters]
    assert supplied and len(mapped)==len(supplied)
    for original,parameter in zip(supplied,mapped):
        assert parameter.observation.value==getattr(original.value,'value',None)
        assert parameter.observation.unit==original.value.unit
        assert parameter.observation.attribution.sources==original.sources
        if original.value.unit is None:
            assert parameter.target is None and parameter.observation.unresolved_reason
        else:assert parameter.target.unit==original.value.unit
    if unresolved:
        assert mapped[0].observation.supplied_expression=='10-12 N*m'
        assert mapped[0].observation.unresolved_reason=='Range requires engineering interpretation'


@pytest.mark.parametrize('decision',['accepted','rejected'])
def test_reviewed_joining_projects_actual_owner_evidence_and_rejects_stale_request(decision):
    import json
    import test_wi_reviewed_joining_bridge as joining
    from work_instruction import reviewed_joining_bridge as owner
    from work_instruction.operation_source_bridge import project_operations
    request=joining.request(decision=decision,incomplete=True)
    handoff=owner.prepare_joining_handoff(request)
    projected=project_operations(context=request.context,joining=handoff,joining_request=request)
    result=operations.normalize_operations(projected)
    declaration=result.request.declarations[0]
    assert declaration.source==handoff.as_reference()
    assert json.loads(declaration.conditions[0].value)==request.validation_request.specifications[0].model_dump(mode='json')
    assert json.loads(declaration.conditions[1].value)==handoff.joints[0].model_dump(mode='json')
    assert declaration.review_scope.endswith(handoff.joints[0].review_status)
    assert set(handoff.joints[0].unresolved)<=set(declaration.missing_facts)
    assert result.status=='needs_information' and declaration.action is None
    with pytest.raises(ValueError,match='Stale'):
        project_operations(context=request.context,joining=handoff,joining_request=request.validated_replace(revision='2'))


def test_manual_graph_and_recipe_project_authored_actions_and_steps():
    import json
    import test_wi_manual_programs as manual
    from work_instruction.operation_source_bridge import project_operations
    conversion=manual.conversion()
    graph=conversion.request.graph
    for projected in (project_operations(context=graph.request.context,graph=graph),
                      project_operations(context=conversion.handoff.recipe.context,recipe=conversion.handoff)):
        result=operations.normalize_operations(projected)
        assert result.status=='needs_information'  # No invented station/task phase.
        assert all(d.authorship=='manual' for d in projected.declarations)
        assert [json.loads(d.conditions[0].value) for d in projected.declarations]==[
            a.model_dump(mode='json') for a in graph.catalogue.actions]
        assert all(d.presentation_steps for d in projected.declarations)
        assert all(d.action.owner==graph.catalogue.as_reference() for d in projected.declarations)
    bad=graph.model_dump(mode='json');bad['status']='incomplete'
    with pytest.raises(ValueError):
        project_operations(context=graph.request.context,graph=type(graph).model_validate(bad))
