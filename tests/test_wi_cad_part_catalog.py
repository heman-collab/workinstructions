"""Catalogue acceptance with actual shared boundaries and synthetic source evidence."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import pytest

import cad_part_catalog as catalog
import cad_assembly_structure as structure
import cad_metadata_pmi as metadata
import cad_format_adapters as adapters
import test_wi_cad_assembly_structure as tree
import test_wi_cad_metadata_pmi as properties
import test_wi_cad_format_adapters as native
from work_instruction.assembly_contracts import BomQuantity, BomRow, ContractContext, OccurrenceMapping, SourceBinding


def prepared(reader=native.semantics, with_metadata=False):
    if with_metadata:
        metadata_request, package = properties.prepared(reader if reader != native.semantics else properties.semantics)
        structured_request = structure.StructureRequest(record_id="structure-request", revision="1", adapter=package.result, world_frame_id="assembly")
        structured = structure.build_assembly_structure(structured_request, package)
        metadata_package = metadata.build_cad_metadata(metadata_request, package)
    else:
        structured = tree.build(semantic_reader=reader)
        metadata_package = None
    request = catalog.CatalogRequest(record_id="catalog-request", revision="1", structure=structured.result,
        metadata=metadata_package.result if metadata_package else None)
    return request, structured, metadata_package


def context(request, *references, sources=()):
    bindings = {s.source_id: s for s in request.structure.request.adapter.request.intake.request.context.sources}
    bindings.update({s.source_id: s for s in sources})
    dependencies = (request.structure.as_reference(), *references)
    if request.metadata:
        dependencies += (request.metadata.as_reference(),)
    return ContractContext(assembly_id="assembly", assembly_revision="A", request=native.source_samples.ref("wi-request"),
        sources=tuple(bindings.values()), settings=(), dependencies=dependencies)


def geometry_evidence(request, *, converted=False, import_mode="assembly", geometry=None):
    definition = request.structure.structure.definitions[0]
    artifact = request.structure.request.adapter.geometry.assets[0].artifact if converted else None
    if converted:
        subject = request.structure.request.adapter.geometry.assets[0].subject
        definition = next((d for d in request.structure.structure.definitions if d.source == subject), definition)
    data = {"schema_version": "stonair-universal-cad-interpretation-7",
        "source": {"file": "source.step", "sha256": artifact.content_sha256 if artifact else definition.source.source.content_sha256,
                   "import_mode": import_mode},
        "units": {"length": "mm", "area": "mm2", "volume": "mm3"},
        "parts": [{"id": "upstream-part", "name": "source-file_1", "instance_count": 999,
            "geometry": geometry if geometry is not None else {"geometry_class": "solid", "status": "measured",
                "interpretation_status": "complete_geometry_observations", "bounds_local_mm": {"min": [0., 0., 0.], "max": [10., 20., 30.], "size": [10., 20., 30.]}}}],
        "instances": [{"id": "upstream-copy", "part_id": "upstream-part", "name": "original upstream label"}],
        "hierarchy": [], "summary": {"instance_count": 999},
        "limitations": ["Explicitly synthetic interpreter-shaped report; not real kernel acceptance"]}
    report = catalog.InterpreterEvidence(record_id="interpretation", revision="1", source=definition.source.source,
        input_artifact=artifact, report_json=json.dumps(data))
    evidence = native.source_samples.ref("exact-definition-mapping")
    link = catalog.DefinitionGeometryLink(definition_id=definition.definition_id, report=report.as_reference(),
        interpreter_part_id="upstream-part", local_frame_id="definition-local-frame", evidence=(evidence,))
    return request.validated_replace(interpreter_reports=(report,), geometry_links=(link,),
        current_context=context(request, report.as_reference(), evidence)), report, link


def bom_evidence(request, *, status="matched", basis="per_parent", quantity=100., description="BOM bracket name"):
    content = b"Synthetic BOM input, independently bound"
    source = SourceBinding(source_id="bom", revision="B", content_sha256=sha256(content).hexdigest())
    row = BomRow(row_id="bom-row", source_id="bom", source_row_id="sheet:2", part_id="bom-part",
        parent_part_id="bom-parent" if basis == "per_parent" else None, description=description,
        quantity=BomQuantity(value=quantity, unit="each" if quantity is not None else None, basis=basis,
            issue="Unresolved source quantity" if basis == "unresolved" or quantity is None else None))
    occurrence = request.structure.structure.occurrences[0]
    reference = native.source_samples.ref("matching-evidence")
    mapping = OccurrenceMapping(mapping_id="mapping", status=status,
        occurrence_id=None if status == "bom_only" else occurrence.occurrence_id,
        bom_row_ids=() if status == "cad_only" else (row.row_id,),
        source_bindings=(occurrence.source.source, source), evidence_references=(reference,),
        issue=None if status == "matched" else "Supplied association remains unresolved")
    bom = catalog.BomEvidence(record_id="bom-evidence", revision="1", sources=(source,), rows=(row,), mappings=(mapping,))
    return request.validated_replace(bom=bom, current_context=context(request, bom.as_reference(), reference, sources=(source,))), {"bom": content}


def test_distinct_occurrences_shared_design_source_names_and_hierarchy_preserved():
    request, parent, _ = prepared()
    data = catalog.build_part_catalog(request, parent).result.catalog
    assert len(data.definitions) == 1 and len(data.occurrences) == 2
    entry = data.definitions[0]
    assert entry.definition == parent.result.structure.definitions[0]
    assert entry.original_name == entry.definition.source.display_name
    assert set(entry.occurrence_ids) == {o.occurrence.occurrence_id for o in data.occurrences}
    assert entry.quantity.total == 2 and entry.quantity.active == entry.quantity.suppressed == 1
    assert entry.quantity.basis == "observed_source_occurrences"
    assert tuple(o.occurrence for o in data.occurrences) == parent.result.structure.occurrences
    assert data.groups == parent.result.structure.groups and data.root_occurrence_ids == parent.result.structure.root_occurrence_ids
    assert {o.tree_role for o in data.occurrences} == {"source_parent", "source_leaf"}
    assert data.coverage.bom_quantity_reconciliation == "not_assessed"


def test_unused_and_same_named_definitions_are_not_merged():
    def reader(call):
        report = native.semantics(call)
        extra = report.entities[0].validated_replace(entity_id="unused-design")
        return report.validated_replace(entities=(*report.entities, extra))
    request, parent, _ = prepared(reader)
    data = catalog.build_part_catalog(request, parent).result.catalog
    assert len(data.definitions) == 2 and len({d.original_name for d in data.definitions}) == 1
    assert sorted(d.quantity.total for d in data.definitions) == [0, 2]
    assert len({d.definition.definition_id for d in data.definitions}) == 2


def test_nested_children_are_counted_once_and_inherit_suppression():
    def reader(call):
        report = native.semantics(call)
        parent = report.instances[1]
        subject = native.entity(call, "nested-copy", "occurrence")
        child = adapters.NativeInstance(occurrence=subject, definition=report.entities[0], parent=parent.occurrence,
            instance_path=(*parent.instance_path, "nested"), configuration_state="active",
            local_transform=tree.matrix("frame-2", "frame-3"))
        return report.validated_replace(entities=(*report.entities, subject), instances=(*report.instances, child))
    request, parent, _ = prepared(reader)
    data = catalog.build_part_catalog(request, parent).result.catalog
    assert data.definitions[0].quantity.total == 3 and data.definitions[0].quantity.suppressed == 2
    assert data.groups == parent.result.structure.groups and len(data.groups) == 2


def test_unresolved_definition_and_configuration_stay_explicit():
    def reader(call):
        report = tree.missing_definition(call)
        first, second = report.instances
        second = second.validated_replace(configuration_state="unresolved")
        return report.validated_replace(instances=(first, second))
    request, parent, _ = prepared(reader)
    data = catalog.build_part_catalog(request, parent).result.catalog
    assert len(data.occurrences) == 2 and data.definitions[0].quantity.total == 1
    assert any(o.occurrence.definition_id is None and o.occurrence.effective_configuration_state == "unresolved" for o in data.occurrences)
    assert data.unresolved_references == parent.result.structure.unresolved_references
    assert data.coverage.status == "partial"


def test_known_identity_without_extracted_instance_stays_unresolved():
    def reader(call):
        report = native.semantics(call)
        return report.validated_replace(instances=(), fields=tree.field_status(report, assembly_tree="not_assessed", transforms="not_assessed"))
    request, parent, _ = prepared(reader)
    data = catalog.build_part_catalog(request, parent).result.catalog
    assert len(data.occurrences) == 2 and all(o.tree_role == "unresolved" for o in data.occurrences)
    assert not data.root_occurrence_ids


def test_metadata_is_preserved_and_linked_only_to_its_exact_entity():
    request, parent, props = prepared(with_metadata=True)
    data = catalog.build_part_catalog(request, parent, props).result.catalog
    assert data.metadata == props.result.metadata
    assert set(data.definitions[0].metadata_fact_ids) == {f.fact_id for f in props.result.metadata.facts}
    assert all(not o.metadata_fact_ids for o in data.occurrences)
    assert data.definitions[0].original_name != "Aluminium 6061"


@pytest.mark.parametrize("basis,quantity", [("per_parent", 100.), ("per_assembly", 7.), ("run_total", 1200.), ("unresolved", None)])
def test_bom_quantity_basis_and_descriptions_do_not_rewrite_cad_inventory(basis, quantity):
    request, parent, _ = prepared()
    request, originals = bom_evidence(request, basis=basis, quantity=quantity)
    package = catalog.build_part_catalog(request, parent, bom_originals=originals)
    data = package.result.catalog
    assert data.definitions[0].quantity.total == 2
    assert data.bom_rows[0].quantity == request.bom.rows[0].quantity
    description = next(o for o in data.occurrences if o.bom_descriptions).bom_descriptions[0]
    assert description.text == "BOM bracket name" and description.basis == "supplied_bom_description"
    assert description.row_id == "bom-row" and description.source_row_id == "sheet:2"
    assert all(o.original_name == o.occurrence.source.display_name for o in data.occurrences)
    assert data.coverage.bom_quantity_reconciliation == "not_assessed"
    with pytest.raises(TypeError): package.bom_originals["bom"] = b"other"


@pytest.mark.parametrize("status", ["cad_only", "bom_only", "ambiguous", "conflicting"])
def test_unresolved_associations_and_unmatched_rows_survive(status):
    request, parent, _ = prepared()
    request, originals = bom_evidence(request, status=status)
    data = catalog.build_part_catalog(request, parent, bom_originals=originals).result.catalog
    assert data.bom_mappings == request.bom.mappings and data.bom_rows == request.bom.rows
    assert data.coverage.bom_association_status == "partial"
    if status == "cad_only": assert data.coverage.unassociated_bom_row_ids == ("bom-row",)
    if status == "bom_only": assert all(o.bom_mapping is None for o in data.occurrences)
    if status in {"ambiguous", "conflicting"}:
        assert next(o for o in data.occurrences if o.bom_descriptions).bom_descriptions[0].association_status == status


@pytest.mark.parametrize("change", ["occurrence", "row", "source", "missing_source", "missing_evidence", "stale_snapshot"])
def test_bom_mapping_requires_exact_current_identities_and_evidence(change):
    request, _, _ = prepared()
    request, _ = bom_evidence(request)
    bom = request.bom
    mapping = bom.mappings[0]
    updates = {"occurrence": {"occurrence_id": "unknown"}, "row": {"bom_row_ids": ("unknown",)},
        "source": {"source_bindings": tuple(s.validated_replace(revision="old") for s in mapping.source_bindings)},
        "missing_source": {"source_bindings": (mapping.source_bindings[0],)}, "missing_evidence": {"evidence_references": ()}}
    if change == "stale_snapshot":
        bom = bom.validated_replace(rows=(bom.rows[0].validated_replace(description="changed"),))
        with pytest.raises(ValueError, match="stale"):
            request.validated_replace(bom=bom)
        return
    bom = bom.validated_replace(mappings=(mapping.validated_replace(**updates[change]),))
    evidence = mapping.evidence_references[0]
    with pytest.raises(ValueError):
        request.validated_replace(bom=bom, current_context=context(request, bom.as_reference(), evidence, sources=bom.sources))


def test_duplicate_occurrence_mapping_is_not_a_second_quantity():
    request, _, _ = prepared()
    request, _ = bom_evidence(request)
    with pytest.raises(ValueError, match="mapped occurrences"):
        request.bom.validated_replace(mappings=(*request.bom.mappings, request.bom.mappings[0].validated_replace(mapping_id="second")))


def test_bom_source_in_the_shared_intake_context_is_not_misclassified_as_cad():
    content = b"BOM"
    bom_source = SourceBinding(source_id="bom", revision="B", content_sha256=sha256(content).hexdigest())
    adapter_request, originals = native.request()
    captured = adapter_request.intake.request
    captured = captured.validated_replace(context=captured.context.validated_replace(sources=(*captured.context.sources, bom_source)))
    import cad_intake_validation as intake
    intake_package = intake.validate_cad_intake(captured, originals, inspectors={"synthetic-reader": native.inspect})
    adapted = native.run(adapter_request.validated_replace(intake=intake_package.result), originals)
    tree_request = structure.StructureRequest(record_id="tree", revision="1", adapter=adapted.result, world_frame_id="assembly")
    parent = structure.build_assembly_structure(tree_request, adapted)
    request = catalog.CatalogRequest(record_id="catalog", revision="1", structure=parent.result)
    bom = catalog.BomEvidence(record_id="bom", revision="1", sources=(bom_source,), rows=())
    request = request.validated_replace(bom=bom, current_context=context(request, bom.as_reference(), sources=(bom_source,)))
    assert catalog.build_part_catalog(request, parent, bom_originals={"bom": content}).result.catalog.coverage.bom_association_status == "partial"


@pytest.mark.parametrize("converted", [False, True])
def test_geometry_descriptions_use_local_bounds_exact_links_and_preserved_source_lineage(converted):
    request, parent, _ = prepared()
    request, report, _ = geometry_evidence(request, converted=converted)
    package = catalog.build_part_catalog(request, parent)
    entry = package.result.catalog.definitions[0]
    assert entry.quantity.total == 2  # Interpreter count 999 is not the structure inventory.
    assert entry.original_name == parent.result.structure.definitions[0].source.display_name
    assert entry.geometry.bounds.size == (10., 20., 30.)
    assert "10 x 20 x 30 mm" in entry.geometry.text and "definition-local-frame" in entry.geometry.text
    assert entry.geometry.report == report.as_reference()
    assert entry.geometry.description_basis == "supplied_geometry_observations"
    assert entry.geometry.interpreter_name == "source-file_1"
    assert package.result.request.interpreter_reports[0].source == entry.definition.source.source
    assert catalog.reload_part_catalog(package.result.model_dump_json(), request, parent).result == package.result


def test_filename_fallback_names_remain_separate_from_source_names():
    request, parent, _ = prepared()
    request, _, _ = geometry_evidence(request, import_mode="single_part_geometry; names derived from filename")
    entry = catalog.build_part_catalog(request, parent).result.catalog.definitions[0]
    assert entry.geometry.naming_basis == "filename_derived"
    assert entry.geometry.interpreter_name == "source-file_1" and entry.original_name == "Same display name"


def test_unlinked_interpreter_parts_are_retained_as_gaps_not_name_matched():
    request, parent, _ = prepared()
    request, report, _ = geometry_evidence(request)
    request = request.validated_replace(geometry_links=())
    data = catalog.build_part_catalog(request, parent).result.catalog
    assert data.definitions[0].geometry is None
    assert data.coverage.unlinked_interpreter_parts == ((report.record_id, "upstream-part"),)
    assert data.coverage.status == "partial"


@pytest.mark.parametrize("geometry", [
    {"status": "requires_geometry_review", "interpretation_status": "failed", "geometry_class": "unresolved"},
    {"status": "requires_geometry_review", "interpretation_status": "partial_geometry_observations", "bounds_local_mm": {"min": [0.,0.,0.], "max": [1.,2.,3.], "size": [1.,2.,3.]}},
])
def test_missing_or_partial_geometry_does_not_become_complete(geometry):
    request, parent, _ = prepared()
    request, _, _ = geometry_evidence(request, geometry=geometry)
    data = catalog.build_part_catalog(request, parent).result.catalog
    description = data.definitions[0].geometry
    assert description.issues and data.coverage.status == "partial"
    if geometry["interpretation_status"] == "failed":
        assert description.text is None and description.bounds is None


@pytest.mark.parametrize("change", ["schema", "units", "hash", "duplicate_part", "unknown_part", "bounds", "nan", "overflow", "missing_geometry_status"])
def test_invalid_interpreter_json_is_rejected(change):
    request, _, _ = prepared()
    _, report, _ = geometry_evidence(request)
    doc = json.loads(report.report_json)
    if change == "schema": doc["schema_version"] = "old"
    elif change == "units": doc["units"]["length"] = "inch"
    elif change == "hash": doc["source"]["sha256"] = "0"*64
    elif change == "duplicate_part": doc["parts"].append(doc["parts"][0])
    elif change == "unknown_part": doc["instances"][0]["part_id"] = "missing"
    elif change == "bounds": doc["parts"][0]["geometry"]["bounds_local_mm"]["size"][0] = 99.
    elif change == "missing_geometry_status": del doc["parts"][0]["geometry"]["interpretation_status"]
    elif change == "nan": doc["parts"][0]["geometry"]["bounds_local_mm"]["min"][0] = float("nan")
    else:
        with pytest.raises(ValueError, match="Nonfinite"):
            report.validated_replace(report_json=report.report_json.replace('999', '1e999'))
        return
    with pytest.raises(ValueError):
        report.validated_replace(report_json=json.dumps(doc))


def test_duplicate_json_key_is_rejected():
    request, _, _ = prepared()
    _, report, _ = geometry_evidence(request)
    with pytest.raises(ValueError, match="Duplicate interpreter JSON"):
        report.validated_replace(report_json=report.report_json.replace('"length": "mm"', '"length": "mm", "length": "inch"'))


@pytest.mark.parametrize("change", ["definition", "part", "report", "evidence", "duplicate_definition", "duplicate_part", "artifact"])
def test_geometry_mapping_must_be_exact_and_current(change):
    request, _, _ = prepared()
    request, report, link = geometry_evidence(request, converted=change == "artifact")
    if change == "artifact":
        artifact = report.input_artifact.validated_replace(artifact_id="absent")
        report = report.validated_replace(input_artifact=artifact)
        link = link.validated_replace(report=report.as_reference())
        with pytest.raises(ValueError, match="artifact"):
            request.validated_replace(interpreter_reports=(report,), geometry_links=(link,),
                current_context=context(request, report.as_reference(), *link.evidence))
        return
    changed = {"definition": {"definition_id": "unknown"}, "part": {"interpreter_part_id": "unknown"},
        "report": {"report": link.report.validated_replace(revision="old")},
        "evidence": {"evidence": (native.source_samples.ref("absent"),)}}
    links = (link.validated_replace(**changed[change]),) if change in changed else (link, link)
    with pytest.raises(ValueError):
        request.validated_replace(geometry_links=links)


@pytest.mark.parametrize("change", ["quantity", "identity", "name", "hierarchy", "coverage", "description", "metadata", "bom"])
def test_catalogue_snapshot_is_recomputed_and_tamper_checked(change):
    request, parent, props = prepared(with_metadata=True)
    request, originals = bom_evidence(request)
    built = catalog.build_part_catalog(request, parent, props, originals)
    payload = built.result.model_dump(mode="json")
    data = payload["catalog"]
    if change == "quantity": data["definitions"][0]["quantity"]["total"] = 999
    elif change == "identity": data["definitions"][0]["definition"]["definition_id"] = "other"
    elif change == "name": data["definitions"][0]["original_name"] = "Invented bracket"
    elif change == "hierarchy": data["groups"] = []
    elif change == "coverage": data["coverage"]["status"] = "unavailable"
    elif change == "description":
        next(o for o in data["occurrences"] if o["bom_descriptions"])["bom_descriptions"][0]["text"] = "changed"
    elif change == "metadata": data["metadata"] = None
    else: data["bom_rows"] = []
    with pytest.raises(ValueError, match="snapshot differs"):
        catalog.reload_part_catalog(json.dumps(payload), request, parent, props, originals)


@pytest.mark.parametrize("which", ["cad", "geometry", "bom", "missing_bom", "extra_bom"])
def test_actual_parent_and_bom_bytes_are_checked(which):
    request, parent, _ = prepared()
    request, originals = bom_evidence(request)
    if which == "cad": parent = replace(parent, source=replace(parent.source, originals={"model": b"changed"}))
    elif which == "geometry": parent = replace(parent, source=replace(parent.source, artifacts={"normalized-geometry": b"changed"}))
    elif which == "bom": originals = {"bom": b"changed"}
    elif which == "missing_bom": originals = {}
    else: originals = {**originals, "extra": b"additional"}
    with pytest.raises(ValueError):
        catalog.build_part_catalog(request, parent, bom_originals=originals)


def test_metadata_must_use_the_same_adapter_and_runtime_package():
    request, parent, props = prepared(with_metadata=True)
    other_request, _, other_props = prepared()
    with pytest.raises(ValueError, match="different adapter"):
        other_request.validated_replace(metadata=props.result)
    with pytest.raises(ValueError, match="runtime package"):
        catalog.build_part_catalog(request, parent)
    with pytest.raises(ValueError, match="runtime package"):
        catalog.build_part_catalog(request.validated_replace(metadata=None), parent, props)


def test_roundtrip_staleness_and_explicit_budget():
    request, parent, _ = prepared()
    built = catalog.build_part_catalog(request, parent)
    assert catalog.reload_part_catalog(built.result.model_dump_json(), request, parent).result == built.result
    built.assert_current(request)
    with pytest.raises(ValueError, match="Stale"):
        built.assert_current(request.validated_replace(revision="2"))
    with pytest.raises(ValueError, match="budget"):
        request.validated_replace(max_records=1)


def test_interpreter_reference_is_computed_once_for_multiple_definition_links(monkeypatch):
    def reader(call):
        report = native.semantics(call)
        other = report.entities[0].validated_replace(entity_id="other-definition")
        return report.validated_replace(entities=(*report.entities, other))
    request, _, _ = prepared(reader)
    request, report, first = geometry_evidence(request)
    doc = json.loads(report.report_json)
    doc["parts"].append({**doc["parts"][0], "id": "other-part"})
    report = report.validated_replace(report_json=json.dumps(doc))
    first = first.validated_replace(report=report.as_reference())
    other_definition = next(d for d in request.structure.structure.definitions if d.definition_id != first.definition_id)
    second = first.validated_replace(definition_id=other_definition.definition_id, interpreter_part_id="other-part", local_frame_id="other-local")
    request = request.validated_replace(interpreter_reports=(report,), geometry_links=(first, second),
        current_context=context(request, report.as_reference(), *first.evidence))
    original = catalog.InterpreterEvidence.as_reference
    calls = []
    def counted(self):
        calls.append(self.record_id)
        return original(self)
    monkeypatch.setattr(catalog.InterpreterEvidence, "as_reference", counted)
    catalog.CatalogRequest.model_validate(request)
    assert calls == [report.record_id]


def test_schema_index_and_unavailable_example():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root / "docs/PART_LIST_AND_DESCRIPTIONS_INDEX.json").read_text(encoding="utf-8"))
    for item in index["schemas"]:
        assert json.loads((root / item["path"]).read_text(encoding="utf-8")) == getattr(catalog, item["class_name"]).model_json_schema()
    entry = index["examples"][0]
    request = catalog.CatalogRequest.model_validate_json((root / entry["path"]).read_text(encoding="utf-8"))
    original = (root / entry["original"]).read_bytes()
    adapter_request = request.structure.request.adapter.request
    package = adapters.reload_adapted_package(request.structure.request.adapter.model_dump_json(), adapter_request, {"model": original}, {})
    parent = structure.reload_assembly_structure(request.structure.model_dump_json(), request.structure.request, package)
    data = catalog.build_part_catalog(request, parent).result.catalog
    assert data.coverage.status == "unavailable" and not data.occurrences
