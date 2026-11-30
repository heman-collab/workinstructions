"""Independent scene-boundary regressions using real STEP and synthetic source declarations."""
from dataclasses import replace

import pytest

import test_wi_assembly_scene_adapter as samples


def _with_matching(request, runtime, data):
    package = samples.matching.build_matching(*data)
    refs = {r.record_id: r for r in request.context.dependencies}
    for reference in (*package.result.request.context.dependencies, package.result.as_reference()):
        refs[reference.record_id] = reference
    context = request.context.validated_replace(dependencies=tuple(refs.values()))
    return request.validated_replace(matching=package.result, context=context), replace(runtime, matching=package)


@pytest.mark.parametrize("population", ["outside", "full"])
def test_quantity_readiness_cannot_escape_original_matching_population(tmp_path, population):
    request, runtime = samples.prepared(tmp_path, specs=[dict(number="P1", quantity=1., unit="each", basis="per_assembly")])
    package = runtime.matching
    data = (package.result.request, package.structure, package.metadata, package.bom_originals)
    first, outside = (p.occurrence_id for p in request.placements[:2])
    data = samples.matching_samples.updates(data, occurrence_ids=(first,), quantity_scopes=())
    data = samples.matching_samples.updates(data, quantity_scopes=samples.matching_samples.quantity_scopes(data))
    request, runtime = _with_matching(request, runtime, data)
    query = samples.scene.SceneConsumer(consumer_id="quantity-consumer", occurrence_ids=(outside,) if population == "outside" else None, inputs=("quantity",))
    request = request.validated_replace(consumers=(query,))
    result = samples.scene.build_scene(request, runtime).result
    quantity = result.request.matching.matching.quantities[0]
    assert quantity.status == "balanced_in_declared_scope"
    assert quantity.scope.occurrence_ids == (first,)
    availability = result.availability[0]
    assert availability.status == "missing_inputs"
    assert outside in availability.blocking_occurrence_ids
    assert availability.issues


@pytest.mark.parametrize("population", ["explicit_all", "strict_subset"])
def test_full_population_queries_preserve_extra_bom_row_blockers(tmp_path, population):
    request, runtime = samples.prepared(tmp_path, specs=[
        dict(number="P1", quantity=3., unit="each", basis="per_assembly"),
        dict(number="P2", quantity=1., unit="each", basis="per_assembly"),
    ])
    occurrence_ids = tuple(p.occurrence_id for p in request.placements)
    query = samples.scene.SceneConsumer(consumer_id="scoped-planning", occurrence_ids=occurrence_ids if population == "explicit_all" else occurrence_ids[:1])
    result = samples.scene.build_scene(request.validated_replace(consumers=(query,)), runtime).result
    assert result.request.matching.matching.unmatched_bom_row_ids == (request.matching.request.bom.rows[1].row_id,)
    assert result.request.matching.matching.quantities[0].status == "balanced_in_declared_scope"
    assert result.availability[0].status == ("missing_inputs" if population == "explicit_all" else "inputs_available")


def test_material_conflict_blocks_planning_mapping_but_not_geometry_only(tmp_path):
    request, runtime = samples.prepared(tmp_path)
    package = runtime.matching
    data = (package.result.request, package.structure, package.metadata, package.bom_originals)
    observations = (
        samples.matching_samples.observed(data, "definition", 0, "material", "Steel", None, "text", name="review-cad-material"),
        samples.matching_samples.observed(data, "bom_row", 0, "material", "Aluminium", None, "text", name="review-bom-material"),
    )
    request, runtime = _with_matching(request, runtime, samples.matching_samples.updates(data, observations=observations))
    request = request.validated_replace(consumers=(samples.scene.SceneConsumer(consumer_id="planning"), samples.scene.SceneConsumer(consumer_id="illustration", inputs=("geometry",))))
    result = samples.scene.build_scene(request, runtime).result
    assert result.model is not None
    assert all(c.status == "conflict" for c in result.request.matching.matching.property_comparisons)
    available = {a.query.consumer_id: a for a in result.availability}
    assert available["planning"].status == "missing_inputs"
    assert set(available["planning"].blocking_occurrence_ids) == {o.original.occurrence_id for o in result.occurrences}
    assert available["illustration"].status == "inputs_available"
    assert not available["illustration"].blocking_occurrence_ids


def test_consumer_handoff_retains_original_bom_quantities_matching_and_context(tmp_path):
    request, runtime = samples.prepared(tmp_path, identified=False, specs=[dict(number="P1", quantity=17., unit="each", basis="per_assembly")])
    package = samples.scene.build_scene(request, runtime)
    handoff = samples.scene.scene_handoff(package, request, "planning")
    assert handoff.matching == request.matching
    assert handoff.prepared_bom == request.matching.request.bom
    assert handoff.coverage == request.coverage.as_reference()
    assert handoff.context == request.context
    assert handoff.matching.matching.mappings
    assert handoff.matching.matching.quantities[0].original_quantity.value == 17.
    assert handoff.matching.matching.unmatched_bom_row_ids


@pytest.mark.parametrize("query_kind", ["geometry_only", "subset"])
def test_optional_consumers_cannot_make_coordinator_scene_planning_ready(tmp_path, query_kind):
    def provider(invocation, request, runtime):
        query = samples.scene.SceneConsumer(consumer_id="illustration", inputs=("geometry",)) if query_kind == "geometry_only" else samples.scene.SceneConsumer(
            consumer_id="partial-planning", occurrence_ids=(request.placements[0].occurrence_id,))
        return request.validated_replace(consumers=(query,)), runtime

    case = samples.CoordinatorCase(tmp_path, modify_provider=provider)
    response = case.run()
    report = samples.coordinator_samples.report(response)
    stage = next(s for s in report.stages if s.stage_id == "scene")
    assert stage.result is not None
    assert stage.result.scene is not None
    assert stage.result.outcome == "needs_information"
    assert response.result.outcome != "succeeded"


@pytest.mark.parametrize("artifact", ["missing", "stale", "exact"])
def test_coordinator_binds_converted_interpretation_to_exact_artifact(tmp_path, monkeypatch, artifact):
    prepared = samples.prepared
    monkeypatch.setattr(samples, "prepared", lambda *args, **kwargs: prepared(*args, **{**kwargs, "direct": False}))
    case = samples.CoordinatorCase(tmp_path)
    reports = case.scene_request.catalog.request.interpreter_reports
    assert reports and all(r.input_artifact is not None for r in reports)

    def observations(values):
        for value, report in zip(values, reports, strict=True):
            if artifact != "missing":
                value["input_artifact"] = report.input_artifact.model_dump(mode="json")
                if artifact == "stale":
                    value["input_artifact"]["content_sha256"] = "f" * 64
        return values

    case.modify_interpretation = observations
    response = case.run()
    report = samples.coordinator_samples.report(response)
    if artifact == "exact":
        assert response.result.outcome == "succeeded", report.findings
        assert next(s.result for s in report.stages if s.stage_id == "scene").scene is not None
    else:
        assert response.result.outcome == "failed"
        assert next(s for s in report.stages if s.stage_id == "scene").result is None
        assert any(f.owner_id == "wi_scene" for f in report.findings)
