"""Independent-review regressions: artifact entity scope and external freshness."""
from hashlib import sha256

import pytest

import cad_part_catalog as catalog
import cad_assembly_structure as structure
import cad_metadata_pmi as metadata
import test_wi_cad_part_catalog as fixture
import test_wi_cad_metadata_pmi as props
import test_wi_cad_format_adapters as native


def two_designs(call):
    report = native.semantics(call)
    other = report.entities[0].validated_replace(entity_id="unrelated-design")
    subject = native.entity(call, "independent-root", "occurrence")
    instance = report.instances[0].validated_replace(occurrence=subject, definition=other,
        instance_path=("independent-root",), local_transform=fixture.tree.matrix("assembly", "independent-frame"))
    return report.validated_replace(entities=(*report.entities, other, subject), instances=(*report.instances, instance))


def test_definition_scoped_artifact_cannot_describe_a_different_design_in_same_file():
    request, _, _ = fixture.prepared(two_designs)
    request, report, link = fixture.geometry_evidence(request, converted=True)
    unrelated = next(d for d in request.structure.structure.definitions if d.source.entity_id == "unrelated-design")
    with pytest.raises(ValueError, match="artifact.*scope|scope.*artifact"):
        request.validated_replace(geometry_links=(link.validated_replace(definition_id=unrelated.definition_id),))


@pytest.mark.parametrize("scope", ["definition", "occurrence", "document", "face"])
def test_converted_artifact_supported_scope_controls(scope):
    def semantics(call):
        report = native.semantics(call)
        if scope in {"document", "face"}:
            extra = native.entity(call, "scope-subject", scope)
            report = report.validated_replace(entities=(*report.entities, extra))
        return report
    adapter_request, originals = native.request()
    def geometry(call):
        output = native.geometry(call)
        subject = next(e for e in call.semantics.entities if e.kind == scope)
        asset = output.report.assets[0].validated_replace(subject=subject)
        return native.adapters.GeometryOutput(output.report.validated_replace(assets=(asset,)), output.contents)
    adapted = native.run(adapter_request, originals, semantic_reader=semantics, geometry_reader=geometry)
    parent = structure.build_assembly_structure(structure.StructureRequest(record_id="tree", revision="1", adapter=adapted.result, world_frame_id="assembly"), adapted)
    request = catalog.CatalogRequest(record_id="catalog", revision="1", structure=parent.result)
    if scope == "face":
        with pytest.raises(ValueError, match="artifact.*scope|scope.*artifact"):
            fixture.geometry_evidence(request, converted=True)
    else:
        request, _, _ = fixture.geometry_evidence(request, converted=True)
        assert catalog.build_part_catalog(request, parent).result.catalog.definitions[0].geometry.bounds.size == (10., 20., 30.)


def same_external_evidence():
    metadata_request, adapted = props.discrepancy_request()
    parent = structure.build_assembly_structure(structure.StructureRequest(record_id="tree", revision="1", adapter=adapted.result, world_frame_id="assembly"), adapted)
    request = catalog.CatalogRequest(record_id="catalog", revision="1", structure=parent.result)
    request, originals = fixture.bom_evidence(request)
    bom = request.bom.validated_replace(record_id="catalog-bom")
    discrepancy = metadata_request.discrepancies[0]
    observation = discrepancy.other_observations[0]
    observation = observation.validated_replace(sources=(observation.sources[0].validated_replace(binding=bom.sources[0]),))
    discrepancy = discrepancy.validated_replace(other_observations=(observation,))
    metadata_request = metadata_request.validated_replace(discrepancies=(discrepancy,),
        current_context=props.evidence_context(metadata_request, *discrepancy.association_evidence, observations=(observation,)))
    package = metadata.build_cad_metadata(metadata_request, adapted)
    references = (*metadata_request.current_context.dependencies, package.result.as_reference(), bom.as_reference(),
        *bom.mappings[0].evidence_references)
    request = request.validated_replace(metadata=package.result, bom=bom,
        current_context=fixture.context(request, *references, sources=bom.sources))
    return request, parent, package, originals


def test_unchanged_external_source_and_record_context_remains_valid():
    request, parent, package, originals = same_external_evidence()
    built = catalog.build_part_catalog(request, parent, package, originals)
    assert built.result.catalog.metadata.discrepancies == package.result.metadata.discrepancies
    assert catalog.reload_part_catalog(built.result.model_dump_json(), request, parent, package, originals).result == built.result


@pytest.mark.parametrize("change", ["revision", "hash"])
def test_current_bom_source_cannot_contradict_retained_metadata(change):
    request, _, _, originals = same_external_evidence()
    bom = request.bom
    source = bom.sources[0].validated_replace(**({"revision": "newer"} if change == "revision" else {"content_sha256": sha256(b"new BOM bytes").hexdigest()}))
    mapping = bom.mappings[0].validated_replace(source_bindings=tuple(source if s.source_id == source.source_id else s for s in bom.mappings[0].source_bindings))
    bom = bom.validated_replace(sources=(source,), mappings=(mapping,))
    current = request.current_context.validated_replace(
        sources=tuple(source if s.source_id == source.source_id else s for s in request.current_context.sources),
        dependencies=tuple(bom.as_reference() if r.record_id == bom.record_id else r for r in request.current_context.dependencies))
    with pytest.raises(ValueError, match="metadata.*source|source.*metadata"):
        request.validated_replace(bom=bom, current_context=current)


@pytest.mark.parametrize("which", ["observation", "source_record", "association"])
def test_current_overlapping_evidence_reference_cannot_contradict_metadata(which):
    request, _, _, _ = same_external_evidence()
    discrepancy = request.metadata.metadata.discrepancies[0]
    observation = discrepancy.other_observations[0]
    selected = {"observation": observation.as_reference(), "source_record": observation.sources[0].record,
        "association": discrepancy.association_evidence[0]}[which]
    current = request.current_context.validated_replace(dependencies=tuple(
        r.validated_replace(record_sha256="0"*64) if r.record_id == selected.record_id else r for r in request.current_context.dependencies))
    with pytest.raises(ValueError, match="metadata.*reference|reference.*metadata"):
        request.validated_replace(current_context=current)
