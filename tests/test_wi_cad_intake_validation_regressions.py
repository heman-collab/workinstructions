"""Focused regressions for degenerate meshes and explicit dependency resolution."""
from math import nextafter

import pytest

import cad_intake_validation as intake
import test_wi_cad_intake_validation as samples


def checks(result):
    return {c.check: c for c in result.files[0].geometry}


def closed_faces(points):
    a, b, c, d = points
    return ((a, c, b), (a, b, d), (a, d, c), (b, c, d))


@pytest.mark.parametrize("builder", [samples.ascii_stl, samples.binary])
@pytest.mark.parametrize("transform", ["original", "translated", "scaled"])
def test_closed_collinear_mesh_fails_topology_and_preserves_original(builder, transform):
    # Every point lies exactly on one line. Edge incidence alone looks closed.
    points = tuple(tuple(float(k*n) for k in (1, 2, 3)) for n in (1, 2, 3, 11))
    if transform == "translated":
        points = tuple(tuple(v + offset for v, offset in zip(p, (7., 13., 19.))) for p in points)
    elif transform == "scaled":
        points = tuple(tuple(v * 2**-20 for v in p) for p in points)
    content = builder(closed_faces(points))
    request, originals = samples.request({"model": content})
    handoff = intake.validate_cad_intake(request, originals)
    result = handoff.result
    geometry = checks(result)
    assert geometry["open_shells"].status == "passed"
    assert geometry["topology"].status == "failed"
    assert geometry["topology"].issue_count == 4
    assert "4 degenerate facets" in geometry["topology"].detail
    assert any("topology: failed" in diagnostic.message for diagnostic in result.diagnostics)
    assert tuple(p.check for p in result.repair_proposals) == ("topology",)
    assert result.repair_proposals[0].source.content_sha256 == request.files[0].source.content_sha256
    assert result.repair_proposals[0].disposition == "proposed_only"
    assert handoff.originals == originals == {"model": content}
    reloaded = intake.reload_cad_intake(result.model_dump_json(), request, originals)
    assert reloaded.result == result and reloaded.originals == originals


@pytest.mark.parametrize("builder", [samples.ascii_stl, samples.binary])
def test_distinct_collinear_vertices_are_degenerate(builder):
    triangle = ((1., 2., 3.), (2., 4., 6.), (3., 6., 9.))
    request, data = samples.request({"model": builder((triangle,))})
    topology = checks(intake.validate_cad_intake(request, data).result)["topology"]
    assert topology.status == "failed" and topology.issue_count == 1
    assert "1 degenerate facets" in topology.detail


@pytest.mark.parametrize("triangle,expected", [
    (((-1e308, -1e308, 0.), (0., 0., 0.), (1e308, 1e308, 0.)), "failed"),
    (((1e-300, 2e-300, 0.), (2e-300, 4e-300, 0.), (3e-300, 6e-300, 0.)), "failed"),
    (((0., 0., 0.), (1e-300, 0., 0.), (0., 1e-300, 0.)), "passed"),
    (((1e300, 0., 0.), (1e300, 1e-300, 0.), (1e300, 0., 1e-300)), "passed"),
    (((1., 2., 3.), (2., 4., 6.), (3., 6., nextafter(9., float("inf")))), "passed"),
])
def test_finite_extremes_and_thin_triangles_have_no_invented_tolerance(triangle, expected):
    request, data = samples.request({"model": samples.ascii_stl((triangle,))})
    topology = checks(intake.validate_cad_intake(request, data).result)["topology"]
    assert topology.status == expected
    assert topology.issue_count == (1 if expected == "failed" else 0)


def dependency_request(caller_target, reader_target, *, reference="child.prt", shared=False):
    request, data = samples.request({"model": samples.STEP, "part": samples.binary()})
    if shared:
        root = request.files[0]
        root = root.validated_replace(source=root.source.validated_replace(dependency_source_ids=("part",)))
        request = request.validated_replace(files=(root, *request.files[1:]))
    caller_ref = intake.RequiredReference(owner_source_id="model", reference=reference, target_source_id=caller_target)
    reader_ref = intake.RequiredReference(owner_source_id="model", reference=reference, target_source_id=reader_target)
    request = samples.with_reader(request).validated_replace(required_references=(caller_ref,))
    def reader(invocation):
        return samples.report(invocation).validated_replace(references=(reader_ref,))
    return request, data, reader


@pytest.mark.parametrize("caller_target,reader_target", [(None, "part"), ("part", None), ("part", "part")])
def test_unique_known_mapping_resolves_reference_without_rewriting_evidence(caller_target, reader_target):
    request, data, reader = dependency_request(caller_target, reader_target)
    result = samples.run_reader(request, data, reader).result
    assert len(result.dependencies) == 1
    dependency = result.dependencies[0]
    assert dependency.reference.target_source_id == "part"
    assert dependency.status == "present"
    assert dependency.target == next(s for s in request.context.sources if s.source_id == "part")
    assert result.request.required_references[0].target_source_id == caller_target
    assert result.files[0].inspection.references[0].target_source_id == reader_target
    assert result.assembly_coverage == "not_established"
    assert not any(d.code == "cad_dependency_gap" for d in result.diagnostics)
    assert intake.reload_cad_intake(result.model_dump_json(), request, data).result == result


@pytest.mark.parametrize("caller_target,reader_target,status", [
    (None, None, "unresolved"), (None, "absent", "missing"), ("absent", None, "missing"),
])
def test_incomplete_reference_stays_incomplete_after_merging(caller_target, reader_target, status):
    request, data, reader = dependency_request(caller_target, reader_target)
    result = samples.run_reader(request, data, reader).result
    assert result.dependencies[0].status == status
    assert result.dependencies[0].target is None
    assert result.assembly_coverage == "incomplete"
    assert any(d.code == "cad_dependency_gap" for d in result.diagnostics)


@pytest.mark.parametrize("caller_target,reader_target", [("part", "different"), ("different", "part")])
def test_two_distinct_known_targets_are_still_rejected(caller_target, reader_target):
    request, data, reader = dependency_request(caller_target, reader_target)
    with pytest.raises(ValueError, match="Conflicting dependency mapping"):
        samples.run_reader(request, data, reader)


@pytest.mark.parametrize("caller_target,reader_target", [(None, None), (None, "part"), ("part", None)])
def test_shared_source_dependency_mapping_survives_unresolved_declarations(caller_target, reader_target):
    request, data, reader = dependency_request(caller_target, reader_target, reference="part", shared=True)
    result = samples.run_reader(request, data, reader).result
    assert len(result.dependencies) == 1
    assert result.dependencies[0].status == "present"
    assert result.dependencies[0].reference.target_source_id == "part"
    assert result.request.required_references[0].target_source_id == caller_target
    assert result.files[0].inspection.references[0].target_source_id == reader_target


@pytest.mark.parametrize("caller_target,reader_target", [(None, "different"), ("different", None)])
def test_unresolved_declaration_cannot_hide_conflict_with_shared_dependency(caller_target, reader_target):
    request, data, reader = dependency_request(caller_target, reader_target, reference="part", shared=True)
    with pytest.raises(ValueError, match="Conflicting dependency mapping"):
        samples.run_reader(request, data, reader)


def test_resolved_mapping_to_unavailable_file_is_still_missing():
    request, data, reader = dependency_request(None, "part")
    root, part = request.files
    part = part.validated_replace(source=part.source.validated_replace(
        availability="unavailable", content_sha256=None, issue="Referenced file was not uploaded"))
    request = request.validated_replace(files=(root, part),
        context=request.context.validated_replace(sources=tuple(s for s in request.context.sources if s.source_id != "part")))
    result = samples.run_reader(request, {"model": data["model"]}, reader).result
    assert result.dependencies[0].reference.target_source_id == "part"
    assert result.dependencies[0].status == "missing" and result.dependencies[0].target is None
    assert result.assembly_coverage == "incomplete"


def test_revision_one_snapshot_requires_recomputation():
    request, data = samples.request()
    result = intake.validate_cad_intake(request, data).result
    assert result.implementation_revision == "wi-cad-intake-validation-2"
    old = result.model_dump(mode="json")
    old["implementation_revision"] = "wi-cad-intake-validation-1"
    with pytest.raises(ValueError, match="implementation_revision"):
        intake.IntakeResult.model_validate(old)
