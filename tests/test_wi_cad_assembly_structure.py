"""Structure/identity mathematics using actual shared contracts and synthetic CAD reports."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

import cad_assembly_structure as structure
import cad_format_adapters as adapters
import cad_intake_validation as intake
import test_wi_cad_format_adapters as native
import test_wi_cad_format_adapters_regressions as native_regressions
from work_instruction.assembly_contracts import RigidPose


def prepared(*, semantic_reader=native.semantics, geometry_reader=native.geometry,
             world="assembly", missing_dependency=False):
    adapter_request, originals = native.request(missing_dependency=missing_dependency)
    package = native.run(adapter_request, originals, semantic_reader=semantic_reader, geometry_reader=geometry_reader)
    request = structure.StructureRequest(record_id="structure-request", revision="1", adapter=package.result,
        world_frame_id=world)
    return request, package


def build(**options):
    request, package = prepared(**options)
    return structure.build_assembly_structure(request, package)


def rows(data):
    return {o.source.entity_id: o for o in data.occurrences}


def position(pose):
    return tuple(pose.matrix[i] for i in (3, 7, 11))


def matrix(parent, child, *, translation=(0., 0., 0.), z90=False):
    x, y, z = translation
    rotation = (0., -1., 0., 1., 0., 0., 0., 0., 1.) if z90 else (1., 0., 0., 0., 1., 0., 0., 0., 1.)
    return RigidPose(parent_frame_id=parent, child_frame_id=child,
        matrix=(*rotation[:3], x, *rotation[3:6], y, *rotation[6:], z, 0., 0., 0., 1.))


def field_status(report, **statuses):
    return tuple(f.validated_replace(status=statuses[f.field], detail="Explicit synthetic source coverage")
                 if f.field in statuses else f for f in report.fields)


def test_repeated_occurrences_share_one_design_but_keep_identity_state_and_placement():
    package = build()
    result = package.result
    data = result.structure
    first, second = (rows(data)[name] for name in ("occurrence-id-1", "occurrence-id-2"))
    assert len(data.definitions) == 1 and len(data.occurrences) == 2
    assert first.definition_id == second.definition_id == data.definitions[0].definition_id
    assert first.occurrence_id != second.occurrence_id
    assert first.source.display_name == second.source.display_name
    assert first.parent_status == "root" and second.parent_occurrence_id == first.occurrence_id
    assert first.child_occurrence_ids == (second.occurrence_id,)
    assert data.root_occurrence_ids == (first.occurrence_id,)
    assert position(first.world_transform) == (2., 3., 4.)
    assert position(second.world_transform) == (4., 6., 8.)
    assert first.configuration_state == "active" and second.configuration_state == "suppressed"
    assert second.effective_configuration_state == "suppressed"
    assert second.instance_path == ("source-instance-1", "source-instance-2")
    assert second.source_local_transform == result.request.adapter.semantics.instances[1].local_transform
    assert data.coverage.known_occurrences == data.coverage.world_placed_occurrences == 2
    assert data.coverage.active_occurrences == data.coverage.suppressed_occurrences == 1
    assert data.coverage.status == "available" and data.coverage.assembly_coverage == "not_established"
    assert data.groups[0].root_occurrence_id == first.occurrence_id
    assert data.groups[0].source_group == first.source
    assert data.groups[0].direct_member_occurrence_ids == (second.occurrence_id,)
    assert data.groups[0].interpretation == "source_hierarchy_only"
    assert package.source.originals == {"model": b"SYNTHETIC NATIVE INPUT"}
    assert package.source.artifacts["normalized-geometry"] == native.GEOMETRY


def test_rotation_and_translation_compose_in_parent_then_child_order():
    def rotated(call):
        report = native.semantics(call)
        first, second = report.instances
        first = first.validated_replace(local_transform=matrix("assembly", "frame-1", translation=(10., 0., 0.), z90=True))
        second = second.validated_replace(local_transform=matrix("frame-1", "frame-2", translation=(2., 0., 0.)))
        return report.validated_replace(instances=(first, second))
    data = build(semantic_reader=rotated).result.structure
    assert position(rows(data)["occurrence-id-2"].world_transform) == (10., 2., 0.)
    assert rows(data)["occurrence-id-2"].world_transform.matrix[:3] == (0., -1., 0.)


def test_explicit_root_frame_binding_places_native_root_in_selected_world():
    request, package = prepared(world="factory")
    root = package.result.semantics.instances[0].occurrence
    binding = structure.RootFrameBinding(root=root, world_to_parent=matrix("factory", "assembly", translation=(100., 0., 0.), z90=True),
        evidence=(native.source_samples.ref("world-registration"),))
    request = request.validated_replace(root_frames=(binding,))
    data = structure.build_assembly_structure(request, package).result.structure
    assert position(rows(data)["occurrence-id-1"].world_transform) == (97., 2., 4.)
    assert position(rows(data)["occurrence-id-2"].world_transform) == (94., 4., 8.)
    assert all(o.world_transform.parent_frame_id == "factory" for o in data.occurrences)


def test_unregistered_root_frame_does_not_become_an_identity_transform():
    data = build(world="factory").result.structure
    assert all(o.world_transform is None for o in data.occurrences)
    assert data.coverage.status == "partial" and data.coverage.world_placed_occurrences == 0
    assert any("root frame binding" in s for s in rows(data)["occurrence-id-1"].issues)
    assert "Parent world transform is unresolved" in rows(data)["occurrence-id-2"].issues


@pytest.mark.parametrize("which", [0, 1])
def test_missing_local_placement_preserves_unknown_and_blocks_only_its_subtree(which):
    def missing(call):
        report = native.semantics(call)
        instances = list(report.instances)
        instances[which] = instances[which].validated_replace(local_transform=None, issues=("Source placement not extracted",))
        return report.validated_replace(instances=tuple(instances), fields=field_status(report, transforms="partial"))
    data = build(semantic_reader=missing).result.structure
    assert rows(data)["occurrence-id-2"].world_transform is None
    assert (rows(data)["occurrence-id-1"].world_transform is None) == (which == 0)
    assert data.coverage.status == "partial"


def test_nonrepresentable_composition_is_a_gap_without_repair_or_data_loss():
    def extreme(call):
        report = native.semantics(call)
        first, second = report.instances
        first = first.validated_replace(local_transform=matrix("assembly", "frame-1", translation=(1e308, 0., 0.)))
        second = second.validated_replace(local_transform=matrix("frame-1", "frame-2", translation=(1e308, 0., 0.)))
        return report.validated_replace(instances=(first, second))
    data = build(semantic_reader=extreme).result.structure
    first, second = rows(data)["occurrence-id-1"], rows(data)["occurrence-id-2"]
    assert first.world_transform is not None and second.world_transform is None
    assert second.source_local_transform.matrix[3] == 1e308
    assert any("not representable" in issue for issue in second.issues)


@pytest.mark.parametrize("parent_state,child_state,expected", [("suppressed", "active", "suppressed"),
    ("unresolved", "active", "unresolved"), ("unresolved", "suppressed", "suppressed"), ("active", "active", "active")])
def test_effective_configuration_honors_ancestor_state(parent_state, child_state, expected):
    def states(call):
        report = native.semantics(call)
        first, second = report.instances
        first = first.validated_replace(configuration_state=parent_state, issues=("Configuration evidence",))
        second = second.validated_replace(configuration_state=child_state, issues=("Configuration evidence",))
        return report.validated_replace(instances=(first, second),
            fields=field_status(report, assembly_tree="partial" if "unresolved" in (parent_state, child_state) else "recognized"))
    data = build(semantic_reader=states).result.structure
    child = rows(data)["occurrence-id-2"]
    assert child.configuration_state == child_state and child.effective_configuration_state == expected
    assert child.world_transform is not None  # Source placement is retained with its state.


def test_same_display_name_does_not_merge_different_definitions():
    def different_designs(call):
        report = native.semantics(call)
        second_definition = report.entities[0].validated_replace(entity_id="second-design")
        first, second = report.instances
        second = second.validated_replace(definition=second_definition)
        return report.validated_replace(entities=(*report.entities, second_definition), instances=(first, second))
    data = build(semantic_reader=different_designs).result.structure
    assert len(data.definitions) == 2
    assert len({o.definition_id for o in data.occurrences}) == 2
    assert len({d.source.display_name for d in data.definitions}) == 1


@pytest.mark.parametrize("change", ["revision", "hash", "source_id", "document", "configuration", "entity", "basis"])
def test_identity_distinguishes_source_revision_configuration_and_namespace(change):
    package = build()
    entity = package.result.structure.definitions[0].source
    if change in {"revision", "hash", "source_id"}:
        key = {"revision": "revision", "hash": "content_sha256", "source_id": "source_id"}[change]
        value = "0" * 64 if change == "hash" else "different"
        changed = entity.validated_replace(source=entity.source.validated_replace(**{key: value}))
    else:
        key = {"document": "document_id", "configuration": "configuration", "entity": "entity_id", "basis": "identity_basis"}[change]
        value = "source_neutral_id" if change == "basis" else "different"
        changed = entity.validated_replace(**{key: value})
    assert structure.canonical_id(entity) != structure.canonical_id(changed)
    assert structure.canonical_id(entity) == structure.canonical_id(entity.validated_replace(display_name="renamed.prt"))


def test_reordering_source_records_does_not_change_identities_or_derived_tree():
    original = build().result.structure
    def reversed_report(call):
        report = native.semantics(call)
        return report.validated_replace(entities=tuple(reversed(report.entities)), instances=tuple(reversed(report.instances)))
    reordered = build(semantic_reader=reversed_report).result.structure
    assert original.definitions == reordered.definitions
    assert original.occurrences == reordered.occurrences
    assert original.groups == reordered.groups


def missing_definition(call):
    report = native.semantics(call)
    first, second = report.instances
    second = second.validated_replace(definition=None, issues=("Source definition unresolved",))
    return report.validated_replace(instances=(first, second), fields=field_status(report, assembly_tree="partial"))


def test_missing_definition_is_not_resolved_by_equal_names():
    data = build(semantic_reader=missing_definition).result.structure
    second = rows(data)["occurrence-id-2"]
    assert second.definition_id is None and second.definition_basis == "unresolved"
    assert second.source.display_name == data.definitions[0].source.display_name
    assert any(r.kind == "definition" and r.occurrence_id == second.occurrence_id for r in data.unresolved_references)
    assert data.coverage.assembly_coverage == "incomplete"


def test_explicit_exact_identity_binding_resolves_only_its_definition_gap():
    request, package = prepared(semantic_reader=missing_definition, missing_dependency=True)
    report = package.result.semantics
    binding = structure.DefinitionBinding(occurrence=report.instances[1].occurrence, definition=report.entities[0],
        evidence=(native.source_samples.ref("identity-resolution"),))
    request = request.validated_replace(definition_bindings=(binding,))
    data = structure.build_assembly_structure(request, package).result.structure
    second = rows(data)["occurrence-id-2"]
    assert second.definition_id == data.definitions[0].definition_id and second.definition_basis == "explicit_binding"
    assert not any(r.kind == "definition" for r in data.unresolved_references)
    assert any(r.kind == "source_dependency" for r in data.unresolved_references)
    assert data.coverage.source_hierarchy_status.status == "partial" and data.coverage.status == "partial"
    assert data.coverage.assembly_coverage == "incomplete"
    assert report.instances[1].definition is None  # Source evidence is preserved.


@pytest.mark.parametrize("change", ["stale_source", "unknown_definition", "duplicate_binding"])
def test_invalid_definition_bindings_are_rejected(change):
    request, package = prepared(semantic_reader=missing_definition)
    report = package.result.semantics
    occurrence, definition = report.instances[1].occurrence, report.entities[0]
    if change == "stale_source":
        occurrence = occurrence.validated_replace(source=occurrence.source.validated_replace(revision="old"))
    elif change == "unknown_definition":
        definition = definition.validated_replace(entity_id="filename-lookalike.prt")
    binding = structure.DefinitionBinding(occurrence=occurrence, definition=definition,
        evidence=(native.source_samples.ref("binding"),))
    with pytest.raises(ValueError):
        request.validated_replace(definition_bindings=(binding, binding) if change == "duplicate_binding" else (binding,))


def test_definition_binding_cannot_override_existing_source_link():
    def extra_definition(call):
        report = native.semantics(call)
        return report.validated_replace(entities=(*report.entities, report.entities[0].validated_replace(entity_id="other-design")))
    request, package = prepared(semantic_reader=extra_definition)
    report = package.result.semantics
    binding = structure.DefinitionBinding(occurrence=report.instances[1].occurrence, definition=report.entities[-1],
        evidence=(native.source_samples.ref("binding"),))
    with pytest.raises(ValueError, match="conflicts"):
        request.validated_replace(definition_bindings=(binding,))


def test_known_occurrence_without_instance_record_remains_in_the_denominator():
    def unextracted(call):
        report = native.semantics(call)
        return report.validated_replace(instances=(), fields=field_status(report, assembly_tree="not_assessed", transforms="not_assessed"))
    data = build(semantic_reader=unextracted).result.structure
    assert data.coverage.known_occurrences == 2 and data.coverage.supplied_instance_records == 0
    assert len(data.occurrences) == 2 and not data.root_occurrence_ids and not data.groups
    assert all(o.parent_status == "unresolved" and o.instance_path is None and o.world_transform is None for o in data.occurrences)
    assert data.coverage.status == "partial" and data.coverage.unresolved_configuration_occurrences == 2
    assert len([r for r in data.unresolved_references if r.kind == "instance_record"]) == 2


def test_unavailable_adapter_is_not_an_empty_complete_assembly():
    adapter_request, originals = native.request()
    package = adapters.adapt_cad(adapter_request, originals)  # Reader binding unavailable.
    request = structure.StructureRequest(record_id="request", revision="1", adapter=package.result, world_frame_id="assembly")
    data = structure.build_assembly_structure(request, package).result.structure
    assert data.coverage.status == "unavailable" and data.coverage.known_occurrences == 0
    assert data.coverage.assembly_coverage == "not_established"
    assert any(d.code == "cad_structure_unavailable" for d in data.diagnostics)


@pytest.mark.parametrize("geometry_supported", [False, True])
def test_retained_semantics_can_build_structure_without_geometry(geometry_supported):
    if geometry_supported:
        request, package = prepared(geometry_reader=None)
    else:
        adapter_request, originals = native_regressions.semantics_only_request()
        package = native.run(adapter_request, originals, geometry_reader=None)
        request = structure.StructureRequest(record_id="request", revision="1", adapter=package.result, world_frame_id="assembly")
    data = structure.build_assembly_structure(request, package).result.structure
    assert len(data.occurrences) == 2 and data.coverage.world_placed_occurrences == 2
    assert package.result.geometry is None
    assert data.coverage.assembly_coverage == "not_established"


@pytest.mark.parametrize("bad", ["child", "world", "parent_frame", "stale", "duplicate"])
def test_root_frame_bindings_require_exact_root_and_frame_scope(bad):
    request, package = prepared(world="factory")
    report = package.result.semantics
    root = report.instances[1 if bad == "child" else 0].occurrence
    if bad == "stale":
        root = root.validated_replace(source=root.source.validated_replace(revision="old"))
    placement = matrix("wrong-world" if bad == "world" else "factory", "wrong-parent" if bad == "parent_frame" else "assembly")
    binding = structure.RootFrameBinding(root=root, world_to_parent=placement, evidence=(native.source_samples.ref("registration"),))
    with pytest.raises(ValueError):
        request.validated_replace(root_frames=(binding, binding) if bad == "duplicate" else (binding,))


def test_occurrence_budget_rejects_truncation():
    request, _ = prepared()
    with pytest.raises(ValueError, match="budget"):
        request.validated_replace(max_occurrences=1)


def test_nested_subassembly_groups_keep_direct_membership_and_source_group_ids():
    def nested(call):
        report = native.semantics(call)
        second = report.instances[1]
        third_entity = native.entity(call, "occurrence-id-3", "occurrence")
        third = adapters.NativeInstance(occurrence=third_entity, definition=report.entities[0], parent=second.occurrence,
            instance_path=(*second.instance_path, "source-instance-3"), configuration_state="active",
            local_transform=matrix("frame-2", "frame-3", translation=(1., 0., 0.)))
        return report.validated_replace(entities=(*report.entities, third_entity), instances=(*report.instances, third))
    data = build(semantic_reader=nested).result.structure
    by_id = rows(data)
    groups = {g.source_group.entity_id: g for g in data.groups}
    assert groups["occurrence-id-2"].parent_group_id == groups["occurrence-id-1"].group_id
    assert groups["occurrence-id-1"].direct_member_occurrence_ids == (by_id["occurrence-id-2"].occurrence_id,)
    assert groups["occurrence-id-2"].direct_member_occurrence_ids == (by_id["occurrence-id-3"].occurrence_id,)
    assert position(by_id["occurrence-id-3"].world_transform) == (5., 6., 8.)
    assert by_id["occurrence-id-3"].configuration_state == "active"
    assert by_id["occurrence-id-3"].effective_configuration_state == "suppressed"


def test_separate_root_registrations_are_scoped_by_occurrence_not_frame_name():
    def roots(call):
        report = native.semantics(call)
        first, second = report.instances
        second = second.validated_replace(parent=None, instance_path=("second-root",),
            local_transform=matrix("assembly", "frame-2", translation=(1., 0., 0.)))
        return report.validated_replace(instances=(first, second))
    request, package = prepared(semantic_reader=roots, world="factory")
    first, second = package.result.semantics.instances
    bindings = tuple(structure.RootFrameBinding(root=i.occurrence,
        world_to_parent=matrix("factory", "assembly", translation=(x, 0., 0.)),
        evidence=(native.source_samples.ref("registration-" + i.occurrence.entity_id),))
        for i, x in ((first, 100.), (second, 200.)))
    request = request.validated_replace(root_frames=bindings)
    data = structure.build_assembly_structure(request, package).result.structure
    assert len(data.root_occurrence_ids) == 2 and not data.groups
    assert position(rows(data)["occurrence-id-1"].world_transform) == (102., 3., 4.)
    assert position(rows(data)["occurrence-id-2"].world_transform) == (201., 0., 0.)


def test_missing_ancestor_transform_does_not_block_an_independent_root():
    def branches(call):
        report = native.semantics(call)
        first, second = report.instances
        first = first.validated_replace(local_transform=None, issues=("No root placement",))
        third_entity = native.entity(call, "separate-root", "occurrence")
        third = adapters.NativeInstance(occurrence=third_entity, definition=report.entities[0], parent=None,
            instance_path=("other-root",), configuration_state="active",
            local_transform=matrix("assembly", "frame-3", translation=(20., 0., 0.)))
        return report.validated_replace(entities=(*report.entities, third_entity), instances=(first, second, third),
            fields=field_status(report, transforms="partial"))
    data = build(semantic_reader=branches).result.structure
    assert rows(data)["occurrence-id-1"].world_transform is None
    assert rows(data)["occurrence-id-2"].world_transform is None
    assert position(rows(data)["separate-root"].world_transform) == (20., 0., 0.)
    assert data.coverage.world_placed_occurrences == 1


def test_adapter_partial_transform_coverage_is_not_promoted_by_known_placements():
    def partial(call):
        report = native.semantics(call)
        return report.validated_replace(fields=field_status(report, transforms="partial"))
    data = build(semantic_reader=partial).result.structure
    assert data.coverage.world_placed_occurrences == 2
    assert data.coverage.source_transform_status.status == "partial" and data.coverage.status == "partial"


def test_incomplete_source_inventory_stays_partial_without_inventing_dependency_links():
    adapter_request, originals = native.request()
    captured = adapter_request.intake.request
    absent_source = captured.files[0].source.validated_replace(source_id="unavailable-upload", availability="unavailable",
        content_sha256=None, location="capture:unavailable-upload", issue="CAD source bytes unavailable")
    captured = captured.validated_replace(files=(*captured.files, intake.PackageFile(path="missing.prt", source=absent_source)))
    preserved = intake.validate_cad_intake(captured, originals, inspectors={"synthetic-reader": native.inspect})
    package = native.run(adapter_request.validated_replace(intake=preserved.result), originals)
    request = structure.StructureRequest(record_id="request", revision="1", adapter=package.result, world_frame_id="assembly")
    data = structure.build_assembly_structure(request, package).result.structure
    assert data.coverage.assembly_coverage == "incomplete" and data.coverage.status == "partial"
    assert not any(r.kind == "source_dependency" for r in data.unresolved_references)
    assert any(d.message == "CAD source bytes unavailable" for d in data.diagnostics)


def test_explicit_definition_mapping_does_not_invent_missing_instance_data():
    def unextracted(call):
        report = native.semantics(call)
        return report.validated_replace(instances=(), fields=field_status(report, assembly_tree="not_assessed", transforms="not_assessed"))
    request, package = prepared(semantic_reader=unextracted)
    report = package.result.semantics
    occurrence = next(e for e in report.entities if e.kind == "occurrence")
    binding = structure.DefinitionBinding(occurrence=occurrence, definition=report.entities[0],
        evidence=(native.source_samples.ref("explicit-definition"),))
    data = structure.build_assembly_structure(request.validated_replace(definition_bindings=(binding,)), package).result.structure
    row = next(o for o in data.occurrences if o.source == occurrence)
    assert row.definition_id is not None and row.definition_basis == "explicit_binding"
    assert row.parent_status == "unresolved" and row.instance_path is None and row.world_transform is None
    assert not data.root_occurrence_ids and data.coverage.status == "partial"


def test_original_native_tree_survives_geometry_translation_loss():
    adapter_request, originals = native.request(basis="translated")
    def lossy(call):
        output = native.geometry(call)
        effects = tuple(e.validated_replace(status="lost") if e.field == "assembly_tree" else e
                        for e in output.report.translation_effects)
        return adapters.GeometryOutput(output.report.validated_replace(translation_effects=effects), output.contents)
    package = native.run(adapter_request, originals, geometry_reader=lossy)
    request = structure.StructureRequest(record_id="request", revision="1", adapter=package.result, world_frame_id="assembly")
    data = structure.build_assembly_structure(request, package).result.structure
    assert len(data.occurrences) == 2 and len(data.groups) == 1
    assert data.coverage.source_hierarchy_status.status == "recognized"
    assert any(d.code == "adapter_translation_effect" and d.message.startswith("assembly_tree: lost") for d in data.diagnostics)


def test_snapshot_roundtrip_and_current_request_binding():
    request, package = prepared()
    handoff = structure.build_assembly_structure(request, package)
    restored = structure.reload_assembly_structure(handoff.result.model_dump_json(), request, package)
    assert restored.result == handoff.result
    restored.assert_current(request)
    with pytest.raises(ValueError, match="Stale"):
        restored.assert_current(request.validated_replace(world_frame_id="another-world"))


@pytest.mark.parametrize("change", ["definition", "occurrence", "parent", "world", "state", "coverage", "groups", "diagnostics"])
def test_tampered_derived_structure_cannot_be_reloaded(change):
    request, package = prepared(world="factory")
    handoff = structure.build_assembly_structure(request, package)
    payload = handoff.result.model_dump(mode="json")
    data = payload["structure"]
    if change == "definition":
        data["definitions"][0]["definition_id"] = "invented"
    elif change == "occurrence":
        data["occurrences"] = data["occurrences"][:1]
    elif change == "parent":
        data["occurrences"][0]["parent_status"] = "unresolved"
    elif change == "world":
        data["occurrences"][0]["world_transform"] = matrix("factory", "invented-frame").model_dump(mode="json")
    elif change == "state":
        data["occurrences"][0]["configuration_state"] = "unresolved"
    elif change == "coverage":
        data["coverage"]["world_placed_occurrences"] = 2
    elif change == "groups":
        data["groups"] = []
    else:
        data["diagnostics"] = []
    with pytest.raises(ValueError, match="snapshot differs"):
        structure.reload_assembly_structure(json.dumps(payload), request, package)


@pytest.mark.parametrize("changed", ["original", "artifact"])
def test_handoff_validates_actual_parent_bytes(changed):
    request, package = prepared()
    if changed == "original":
        package = replace(package, originals={"model": b"changed"})
    else:
        package = replace(package, artifacts={"normalized-geometry": b"changed"})
    with pytest.raises(ValueError):
        structure.build_assembly_structure(request, package)


def test_different_valid_adapter_report_cannot_replace_the_requested_one():
    request, _ = prepared()
    def renamed(call):
        return native.semantics(call).validated_replace(limitations=("Another captured report",))
    _, other = prepared(semantic_reader=renamed)
    with pytest.raises(ValueError, match="exact supplied adapter report"):
        structure.build_assembly_structure(request, other)


def test_schema_index_and_example():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root / "docs/ASSEMBLY_STRUCTURE_AND_PART_IDENTITY_INDEX.json").read_text(encoding="utf-8"))
    for item in index["schemas"]:
        assert json.loads((root / item["path"]).read_text(encoding="utf-8")) == getattr(structure, item["class_name"]).model_json_schema()
    example = index["examples"][0]
    request = structure.StructureRequest.model_validate_json((root / example["path"]).read_text(encoding="utf-8"))
    original = (root / example["original"]).read_bytes()
    parent = adapters.reload_adapted_package(request.adapter.model_dump_json(), request.adapter.request, {"model": original}, {})
    data = structure.build_assembly_structure(request, parent).result.structure
    assert data.coverage.status == "unavailable" and data.coverage.assembly_coverage == "not_established"
