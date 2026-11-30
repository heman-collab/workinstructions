"""Real metadata handoff contracts with explicitly synthetic native readers."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

import cad_metadata_pmi as metadata
import cad_format_adapters as adapters
import test_wi_cad_format_adapters as native
import test_wi_assembly_requirements as requirements
from work_instruction.assembly_contracts import ContractContext, Quantity


def semantics(call):
    report = native.semantics(call)
    subject = report.entities[0]
    props = tuple(adapters.SourceProperty(subject=subject, field=field, property_id=key, name=name, value=value)
        for key, field, name, value in (
            ("material", "material_assignments", "material", "Aluminium 6061"),
            ("grade", "metadata", "grade", "T6"),
            ("tol", "semantic_pmi", "tolerance", Quantity(value=.1, unit="mm", quantity_kind="length")),
            ("finish", "metadata", "surface_finish", "Ra 1.6 um"),
            ("thread", "metadata", "thread", "M6 x 1"),
            ("note", "graphical_annotations", "annotation", "Torque 25 N.m per drawing"),
        ))
    return with_properties(report, props)


def with_properties(report, props):
    counts = {field: sum(p.field == field for p in props) for field in adapters.PropertyKind.__args__}
    fields = tuple(f.validated_replace(status="recognized" if counts[f.field] else "not_present")
                   if f.field in counts else f for f in report.fields)
    return report.validated_replace(properties=tuple(props), fields=fields)


def prepared(reader=semantics, *, basis="original", geometry_reader=native.geometry):
    request, originals = native.request(basis=basis)
    spec = request.registry.adapters[0]
    spec = spec.validated_replace(fields=tuple(f.validated_replace(supported=True) for f in spec.fields))
    request = request.validated_replace(registry=request.registry.validated_replace(adapters=(spec,)), runtimes=(native.runtime(spec),))
    package = native.run(request, originals, semantic_reader=reader, geometry_reader=geometry_reader)
    return metadata.MetadataRequest(record_id="metadata-request", revision="1", adapter=package.result), package


def build(**kwargs):
    request, package = prepared(**kwargs)
    return metadata.build_cad_metadata(request, package)


def by_name(data):
    return {fact.original.name: fact for fact in data.facts}


def evidence_context(request, *references, observations=()):
    sources = {s.source_id: s for s in request.adapter.request.intake.request.context.sources}
    dependencies = {r.record_id: r for r in (request.adapter.as_reference(), *references)}
    for obs in observations:
        dependencies[obs.record_id] = obs.as_reference()
        for source in obs.sources:
            sources[source.binding.source_id] = source.binding
            dependencies[source.record.record_id] = source.record
        if obs.verification_report:
            dependencies[obs.verification_report.record_id] = obs.verification_report
    return ContractContext(assembly_id="assembly", assembly_revision="A", request=native.source_samples.ref("wi-request"),
        sources=tuple(sources.values()), settings=(), dependencies=tuple(dependencies.values()))


def mapped_request():
    request, package = prepared()
    prop = next(p for p in request.adapter.semantics.properties if p.name == "grade")
    reference = native.source_samples.ref("classification-evidence")
    classification = metadata.PropertyClassification(property=prop, category="grade", evidence=(reference,))
    return request.validated_replace(classifications=(classification,), current_context=evidence_context(request, reference)), package


def discrepancy_request(status="declared"):
    request, package = prepared()
    prop = next(p for p in request.adapter.semantics.properties if p.name == "material")
    observation = requirements.obs("bom-material", "Steel", None, "text", property="material", status=status,
        sources=(requirements.source("bom"),))
    reference = native.source_samples.ref("explicit-cad-bom-association")
    discrepancy = metadata.SuppliedDiscrepancy(discrepancy_id="material-conflict", subject=prop.subject,
        cad_properties=(prop,), other_observations=(observation,), association_evidence=(reference,),
        detail="Supplied BOM/CAD material disagreement; no source winner selected")
    request = request.validated_replace(discrepancies=(discrepancy,),
        current_context=evidence_context(request, reference, observations=(observation,)))
    return request, package


def test_source_metadata_pmi_annotations_and_declared_constraints_remain_distinct():
    package = build()
    data = package.result.metadata
    facts = by_name(data)
    assert len(data.facts) == 6 and data.coverage.retained_constraints == 1
    assert {f.original for f in data.facts} == set(package.source.result.semantics.properties)
    assert facts["material"].category == "material" and facts["grade"].original.value == "T6"
    assert facts["tolerance"].representation == "semantic_pmi"
    assert facts["tolerance"].original.value == Quantity(value=.1, unit="mm", quantity_kind="length")
    assert facts["annotation"].representation == "graphical_annotations"
    assert facts["annotation"].original.value == "Torque 25 N.m per drawing"
    assert all(f.evidence_status == "source_declared" and f.engineering_suitability == "not_assessed" for f in data.facts)
    assert data.declared_constraints == package.source.result.semantics.mates
    assert not any(f.category in {"torque", "fit"} for f in data.facts)
    assert package.source.originals == {"model": b"SYNTHETIC NATIVE INPUT"}


@pytest.mark.parametrize("name", ["torque", "material", "Torque"])
def test_graphical_labels_and_explicit_mapping_never_promote_evidence(name):
    def reader(call):
        report = semantics(call)
        prop = report.properties[-1].validated_replace(name=name, value="25 N.m (graphic text)")
        return with_properties(report, (prop,))
    request, package = prepared(reader)
    prop = request.adapter.semantics.properties[0]
    reference = native.source_samples.ref("annotation-topic")
    mapping = metadata.PropertyClassification(property=prop, category="torque", evidence=(reference,))
    request = request.validated_replace(classifications=(mapping,), current_context=evidence_context(request, reference))
    fact = metadata.build_cad_metadata(request, package).result.metadata.facts[0]
    assert fact.category == "torque" and fact.classification_basis == "explicit_mapping"
    assert fact.representation == "graphical_annotations" and fact.evidence_status == "source_declared"
    assert fact.original.value == "25 N.m (graphic text)" and fact.issues


@pytest.mark.parametrize("label", ["Material", "PTC_MATERIAL_NAME", "USER_PROPERTY"])
def test_unknown_labels_and_value_text_do_not_invent_property_meaning(label):
    def reader(call):
        report = semantics(call)
        prop = report.properties[0].validated_replace(name=label, value="steel torque fit 30 N.m")
        return with_properties(report, (prop,))
    fact = build(reader=reader).result.metadata.facts[0]
    assert fact.category == "unclassified" and fact.classification_basis == "unclassified"
    assert fact.original.name == label and fact.original.value == "steel torque fit 30 N.m"


def test_known_quantity_kind_conflict_is_preserved_as_an_issue():
    def reader(call):
        report = semantics(call)
        prop = report.properties[2].validated_replace(name="torque", value=Quantity(value=1., unit="kg", quantity_kind="mass"))
        return with_properties(report, (prop,))
    data = build(reader=reader).result.metadata
    assert data.facts[0].original.value.unit == "kg" and data.facts[0].category == "torque"
    assert any("quantity kind" in issue for issue in data.facts[0].issues)
    assert data.coverage.status == "partial"


def test_explicit_classification_keeps_original_property_and_evidence():
    request, package = mapped_request()
    built = metadata.build_cad_metadata(request, package)
    fact = by_name(built.result.metadata)["grade"]
    assert fact.original == request.classifications[0].property
    assert fact.classification_basis == "explicit_mapping" and built.result.request == request


@pytest.mark.parametrize("change", ["value", "subject", "missing_context", "evidence", "adapter", "cad_source", "duplicate"])
def test_invalid_or_stale_classification_context_rejected(change):
    request, _ = mapped_request()
    mapping = request.classifications[0]
    context = request.current_context
    updates = {}
    if change == "value":
        updates["classifications"] = (mapping.validated_replace(property=mapping.property.validated_replace(value="Changed")),)
    elif change == "subject":
        prop = mapping.property.validated_replace(subject=mapping.property.subject.validated_replace(entity_id="missing"))
        updates["classifications"] = (mapping.validated_replace(property=prop),)
    elif change == "missing_context":
        updates["current_context"] = None
    elif change in {"evidence", "adapter"}:
        removed = mapping.evidence[0].record_id if change == "evidence" else request.adapter.record_id
        updates["current_context"] = context.validated_replace(dependencies=tuple(r for r in context.dependencies if r.record_id != removed))
    elif change == "cad_source":
        updates["current_context"] = context.validated_replace(sources=tuple(s.validated_replace(revision="other") for s in context.sources))
    else:
        updates["classifications"] = (mapping, mapping.validated_replace(category="material"))
    with pytest.raises(ValueError):
        request.validated_replace(**updates)


@pytest.mark.parametrize("values,expected", [(("Steel", "Aluminium"), 1), (("Steel", "Steel"), 0),
    ((Quantity(value=1., unit="cm", quantity_kind="length"), Quantity(value=10., unit="mm", quantity_kind="length")), 1)])
def test_distinct_raw_values_are_alternatives_without_physical_conflict_claim(values, expected):
    def reader(call):
        report = semantics(call)
        first = report.properties[0].validated_replace(value=values[0])
        second = first.validated_replace(property_id="second-source-declaration", value=values[1])
        return with_properties(report, (first, second))
    data = build(reader=reader).result.metadata
    assert len(data.facts) == 2 and len(data.alternatives) == expected
    if expected:
        assert data.alternatives[0].assessment == "distinct_raw_values_not_reconciled"
        assert set(data.alternatives[0].fact_ids) == {f.fact_id for f in data.facts}
    assert not data.discrepancies


@pytest.mark.parametrize("status", ["declared", "inferred", "proposed", "conflicting"])
def test_supplied_bom_cad_discrepancies_preserve_both_claims_and_statuses(status):
    request, package = discrepancy_request(status)
    built = metadata.build_cad_metadata(request, package)
    discrepancy = built.result.metadata.discrepancies[0]
    assert discrepancy == request.discrepancies[0] and discrepancy.resolution == "unresolved"
    assert discrepancy.cad_properties[0].value == "Aluminium 6061"
    assert discrepancy.other_observations[0].value == "Steel"
    assert discrepancy.other_observations[0].status == status
    assert built.result.metadata.coverage.status == "partial"
    assert any(d.code == "cad_metadata_discrepancy" for d in built.result.metadata.diagnostics)
    assert metadata.reload_cad_metadata(built.result.model_dump_json(), request, package).result == built.result


@pytest.mark.parametrize("change", ["observation_value", "source_revision", "missing_observation", "missing_source_record", "missing_association", "cad_value", "wrong_subject"])
def test_discrepancy_requires_exact_current_external_and_cad_evidence(change):
    request, _ = discrepancy_request()
    discrepancy = request.discrepancies[0]
    observation = discrepancy.other_observations[0]
    context = request.current_context
    updates = {}
    if change == "observation_value":
        updates["discrepancies"] = (discrepancy.validated_replace(other_observations=(observation.validated_replace(value="Copper"),)),)
    elif change == "source_revision":
        updates["current_context"] = context.validated_replace(sources=tuple(s.validated_replace(revision="new") if s.source_id == "bom" else s for s in context.sources))
    elif change.startswith("missing_"):
        removed = {"missing_observation": observation.record_id,
            "missing_source_record": observation.sources[0].record.record_id,
            "missing_association": discrepancy.association_evidence[0].record_id}[change]
        updates["current_context"] = context.validated_replace(dependencies=tuple(r for r in context.dependencies if r.record_id != removed))
    elif change == "cad_value":
        updates["discrepancies"] = (discrepancy.validated_replace(cad_properties=(discrepancy.cad_properties[0].validated_replace(value="other"),)),)
    else:
        with pytest.raises(ValueError, match="exact subject"):
            discrepancy.validated_replace(subject=discrepancy.subject.validated_replace(entity_id="another"))
        return
    with pytest.raises(ValueError):
        request.validated_replace(**updates)


def test_original_semantics_and_conversion_losses_remain_separate():
    data = build(basis="translated").result.metadata
    assert data.facts and data.declared_constraints
    assert next(e for e in data.translation_effects if e.field == "metadata").status == "lost"
    assert next(f for f in data.coverage.fields if f.field == "metadata").status == "recognized"
    assert any(d.code == "adapter_translation_effect" for d in data.diagnostics)


def test_semantics_survive_geometry_failure():
    def failed(call):
        raise RuntimeError("Synthetic geometry phase failed")
    package = build(geometry_reader=failed)
    assert package.source.result.failure.phase == "geometry"
    assert len(package.result.metadata.facts) == 6


@pytest.mark.parametrize("status", ["partial", "not_present", "not_assessed"])
def test_empty_field_retains_original_extraction_status(status):
    def reader(call):
        report = semantics(call)
        report = with_properties(report, ())
        return report.validated_replace(fields=tuple(f.validated_replace(status=status) if f.field == "metadata" else f for f in report.fields))
    data = build(reader=reader).result.metadata
    assert not data.facts and next(f for f in data.coverage.fields if f.field == "metadata").status == status
    assert data.coverage.assembly_coverage == "not_established"
    if status != "not_present":
        assert data.coverage.status == "partial"


def test_missing_adapter_report_does_not_establish_empty_metadata():
    root = Path(__file__).resolve().parents[1]
    request = adapters.AdapterRequest.model_validate_json((root / "examples/work_instruction/cad-format-adapters-request.v1.json").read_text(encoding="utf-8"))
    package = adapters.adapt_cad(request, {"model": (root / "examples/work_instruction/cad-intake-tetra.v1.stl").read_bytes()})
    request = metadata.MetadataRequest(record_id="missing", revision="1", adapter=package.result)
    data = metadata.build_cad_metadata(request, package).result.metadata
    assert data.coverage.status == "unavailable" and not data.facts
    assert any("does not establish absence" in s for s in data.limitations)


def test_budget_rejects_silent_truncation():
    request, _ = prepared()
    with pytest.raises(ValueError, match="budget"):
        request.validated_replace(max_records=1)


@pytest.mark.parametrize("change", ["value", "category", "representation", "evidence", "constraint", "coverage", "diagnostic", "discrepancy"])
def test_derived_snapshot_tampering_is_rejected(change):
    request, package = discrepancy_request()
    payload = metadata.build_cad_metadata(request, package).result.model_dump(mode="json")
    data = payload["metadata"]
    fact = data["facts"][0]
    if change == "value": fact["original"]["value"] = "invented"
    elif change == "category": fact["category"] = "fit" if fact["category"] != "fit" else "torque"
    elif change == "representation": fact["representation"] = "feature_history"
    elif change == "evidence": fact["evidence_status"] = "verified"
    elif change == "constraint": data["declared_constraints"] = []
    elif change == "coverage": data["coverage"]["retained_properties"] = 0
    elif change == "diagnostic": data["diagnostics"] = []
    else: data["discrepancies"] = []
    with pytest.raises(ValueError):
        metadata.reload_cad_metadata(json.dumps(payload), request, package)


@pytest.mark.parametrize("which", ["original", "artifact"])
def test_parent_byte_integrity_is_checked(which):
    request, package = prepared()
    package = replace(package, **({"originals": {"model": b"changed"}} if which == "original" else {"artifacts": {"normalized-geometry": b"changed"}}))
    with pytest.raises(ValueError):
        metadata.build_cad_metadata(request, package)


def test_valid_parent_report_cannot_substitute_a_different_one():
    request, _ = prepared()
    def another(call):
        return semantics(call).validated_replace(limitations=("Different native source report",))
    _, package = prepared(another)
    with pytest.raises(ValueError, match="exact adapter report"):
        metadata.build_cad_metadata(request, package)


def test_roundtrip_and_current_request_validation():
    request, package = mapped_request()
    built = metadata.build_cad_metadata(request, package)
    restored = metadata.reload_cad_metadata(built.result.model_dump_json(), request, package)
    assert restored.result == built.result
    restored.assert_current(request)
    with pytest.raises(ValueError, match="Stale"):
        restored.assert_current(request.validated_replace(revision="2"))


def test_reordering_input_properties_keeps_fact_identities_and_source_values():
    original = build().result.metadata
    def reversed_report(call):
        report = semantics(call)
        return report.validated_replace(properties=tuple(reversed(report.properties)))
    reordered = build(reader=reversed_report).result.metadata
    assert original.facts == reordered.facts and original.declared_constraints == reordered.declared_constraints


def test_schema_index_and_unavailable_input_example():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root / "docs/CAD_METADATA_AND_PMI_INDEX.json").read_text(encoding="utf-8"))
    for item in index["schemas"]:
        assert json.loads((root / item["path"]).read_text(encoding="utf-8")) == getattr(metadata, item["class_name"]).model_json_schema()
    example = index["examples"][0]
    request = metadata.MetadataRequest.model_validate_json((root / example["path"]).read_text(encoding="utf-8"))
    original = (root / example["original"]).read_bytes()
    package = adapters.reload_adapted_package(request.adapter.model_dump_json(), request.adapter.request, {"model": original}, {})
    assert metadata.build_cad_metadata(request, package).result.metadata.coverage.status == "unavailable"
