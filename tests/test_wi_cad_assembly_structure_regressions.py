"""Focused regressions for rigid composition and bounded diagnostic hashing."""
import json

import pytest

import cad_assembly_structure as structure
import test_wi_cad_assembly_structure as fixture
import test_wi_cad_format_adapters as native


def with_roundoff(pose, index, delta):
    values = list(pose.matrix)
    values[index] += delta
    return pose.validated_replace(matrix=tuple(values))


@pytest.mark.parametrize("index", [12, 13, 14, 15])
@pytest.mark.parametrize("delta", [-5e-10, 5e-10])
def test_tolerated_homogeneous_roundoff_cannot_change_rigid_world_placement(index, delta):
    def reader(call):
        report = native.semantics(call)
        root, child = report.instances
        root = root.validated_replace(local_transform=fixture.matrix("assembly", "frame-1",
            translation=(1e9, -2e9, 3e9), z90=True))
        local = fixture.matrix("frame-1", "frame-2", translation=(2., 3., 4.))
        child = child.validated_replace(local_transform=with_roundoff(local, index, delta))
        return report.validated_replace(instances=(root, child))

    request, package = fixture.prepared(semantic_reader=reader)
    built = structure.build_assembly_structure(request, package)
    row = fixture.rows(built.result.structure)["occurrence-id-2"]
    assert row.world_transform is not None
    # A 90-degree parent rotation maps (2,3,4) to (-3,2,4).
    assert fixture.position(row.world_transform) == (1e9 - 3., -2e9 + 2., 3e9 + 4.)
    assert row.world_transform.matrix[:3] == (0., -1., 0.)
    assert row.world_transform.matrix[12:] == (0., 0., 0., 1.)
    assert row.source_local_transform == package.result.semantics.instances[1].local_transform
    assert row.source_local_transform.matrix[index] == (1. if index == 15 else 0.) + delta
    assert built.result.structure.coverage.status == "available"
    assert structure.reload_assembly_structure(built.result.model_dump_json(), request, package).result == built.result


@pytest.mark.parametrize("where", ["direct_root", "registered_root", "registration"])
def test_root_and_registration_roundoff_only_canonicalizes_derived_homogeneous_row(where):
    def reader(call):
        report = native.semantics(call)
        root, child = report.instances
        if where != "registration":
            root = root.validated_replace(local_transform=with_roundoff(root.local_transform, 15, 5e-10))
        return report.validated_replace(instances=(root, child))

    request, package = fixture.prepared(semantic_reader=reader,
        world="assembly" if where == "direct_root" else "factory")
    if where != "direct_root":
        pose = fixture.matrix("factory", "assembly", translation=(1e9, 0., 0.), z90=True)
        if where == "registration":
            pose = with_roundoff(pose, 15, 5e-10)
        binding = structure.RootFrameBinding(root=package.result.semantics.instances[0].occurrence,
            world_to_parent=pose, evidence=(native.source_samples.ref("registration-evidence"),))
        request = request.validated_replace(root_frames=(binding,))
    built = structure.build_assembly_structure(request, package)
    root = fixture.rows(built.result.structure)["occurrence-id-1"]
    child = fixture.rows(built.result.structure)["occurrence-id-2"]
    expected_root = (2., 3., 4.) if where == "direct_root" else (1e9 - 3., 2., 4.)
    expected_child = (4., 6., 8.) if where == "direct_root" else (1e9 - 6., 4., 8.)
    assert root.world_transform is not None and child.world_transform is not None
    assert fixture.position(root.world_transform) == expected_root
    assert fixture.position(child.world_transform) == expected_child
    assert all(row.world_transform.matrix[12:] == (0., 0., 0., 1.) for row in (root, child))
    assert root.source_local_transform == package.result.semantics.instances[0].local_transform
    assert built.result.request == request  # Neither source poses nor registration evidence are rewritten.


@pytest.mark.parametrize("index", [12, 15])
def test_homogeneous_values_outside_existing_shared_tolerance_still_rejected(index):
    with pytest.raises(ValueError, match="homogeneous last row"):
        with_roundoff(fixture.matrix("assembly", "child"), index, 1e-7)


def incomplete_request(count):
    def reader(call):
        report = native.semantics(call)
        root = report.instances[0]
        instances = tuple(root.validated_replace(
            occurrence=root.occurrence.validated_replace(entity_id=f"occ-{i}"),
            instance_path=(f"path-{i}",), local_transform=None,
            issues=("Source placement not extracted",)) for i in range(count))
        return report.validated_replace(entities=(report.entities[0], *(i.occurrence for i in instances)),
            instances=instances, properties=(), mates=(),
            fields=fixture.field_status(report, transforms="partial", metadata="not_present", declared_mates="not_present"))
    return fixture.prepared(semantic_reader=reader)


@pytest.mark.parametrize("count", [1, 32])
def test_public_build_and_reload_hash_request_a_bounded_number_of_times(monkeypatch, count):
    request, package = incomplete_request(count)
    expected_reference = request.as_reference()
    original = structure.StructureRequest.as_reference
    calls = []

    def counted(self):
        calls.append(self.record_id)
        return original(self)

    monkeypatch.setattr(structure.StructureRequest, "as_reference", counted)
    built = structure.build_assembly_structure(request, package)
    # Build plus derived-result validation: cost must not grow with warning count.
    assert 0 < len(calls) <= 2
    data = built.result.structure
    gaps = [d for d in data.diagnostics if d.code == "cad_structure_gap"]
    assert len(gaps) == 2 * count
    assert all(d.sources == (expected_reference,) for d in gaps)
    assert {d.affected[0].target_id for d in gaps} == {o.occurrence_id for o in data.occurrences}
    assert data.diagnostics[:len(package.result.diagnostics)] == package.result.diagnostics
    assert data.coverage.status == "partial" and data.coverage.known_occurrences == count
    assert data.coverage.world_placed_occurrences == 0
    calls.clear()
    restored = structure.reload_assembly_structure(built.result.model_dump_json(), request, package)
    assert restored.result == built.result
    # Rebuild once, then compare two request references for freshness.
    assert 0 < len(calls) <= 3


def test_cached_diagnostic_reference_never_leaks_between_requests():
    request, package = incomplete_request(2)
    first = structure.build_assembly_structure(request, package)
    changed = request.validated_replace(world_frame_id="another-world", revision="2")
    second = structure.build_assembly_structure(changed, package)
    for result, expected in ((first.result, request.as_reference()), (second.result, changed.as_reference())):
        gaps = [d for d in result.structure.diagnostics if d.code == "cad_structure_gap"]
        assert gaps and all(d.sources == (expected,) for d in gaps)
    with pytest.raises(ValueError, match="Stale"):
        structure.reload_assembly_structure(first.result.model_dump_json(), changed, package)


def test_snapshot_cannot_accept_injected_world_position_error():
    request, package = fixture.prepared()
    built = structure.build_assembly_structure(request, package)
    payload = built.result.model_dump(mode="json")
    payload["structure"]["occurrences"][0]["world_transform"]["matrix"][3] += .5
    with pytest.raises(ValueError, match="snapshot differs"):
        structure.reload_assembly_structure(json.dumps(payload), request, package)


def test_pre_fix_snapshots_require_recomputation_under_current_implementation():
    request, package = fixture.prepared()
    built = structure.build_assembly_structure(request, package)
    assert built.result.implementation_revision == "wi-cad-assembly-structure-2"
    payload = built.result.model_dump(mode="json")
    payload["implementation_revision"] = "wi-cad-assembly-structure-1"
    with pytest.raises(ValueError, match="implementation_revision"):
        structure.reload_assembly_structure(json.dumps(payload), request, package)
