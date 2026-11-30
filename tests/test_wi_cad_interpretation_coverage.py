"""Coverage boundaries; generated STEP is real geometry, native semantics are fixtures."""
from dataclasses import replace
import json
from pathlib import Path

import pytest
import cad_interpretation_coverage as coverage
import cad_feature_recognition as features
import cad_metadata_pmi as metadata
import cad_fastener_locations as locations
import cad_fastener_recognition as fasteners
import cad_mating_analysis as mates
import cad_physical_properties as properties
from work_instruction.assembly_contracts import RecordReference


def request(**kwargs):
    return coverage.CoverageRequest(record_id="coverage",revision="1",owner_sha256=coverage.owner_stamp(),**kwargs)


def build(req,*packages):
    return coverage.build_interpretation_coverage(req,coverage.CoverageRuntime(packages))


def channel(result,name):
    return [r for r in result.coverage.rows if r.channel==name]


def test_absent_owners_are_not_failed_or_complete_empty_assembly():
    result=build(request(consumers=(coverage.ConsumerQuery(consumer_id="scene"),))).result
    assert result.coverage.inventory_status=="not_assessed"
    assert result.coverage.source_assembly_completeness=="not_established"
    assert len(result.coverage.owners)==10 and all(r.result is None and r.status=="not_supplied" for r in result.coverage.owners)
    assert all(r.state=="not_assessed" for r in result.coverage.rows)
    assert result.coverage.consumers[0].status=="no_known_population"


def test_reference_alone_does_not_establish_execution():
    ref=RecordReference(record_id="known-feature",revision="1",record_sha256="a"*64)
    result=build(request(expected_owners=(coverage.ExpectedOwner(owner="features",reference=ref),))).result
    row=next(o for o in result.coverage.owners if o.owner=="features")
    assert row.result is None and row.status=="reference_only" and row.expected_reference==ref


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    pytest.importorskip("cadquery")
    import test_wi_cad_mating_analysis as samples
    return samples.prepared(tmp_path_factory.mktemp("coverage-box"))


@pytest.fixture(scope="module")
def result(data):
    _,fp,mp=data
    return build(request(features=fp.result,metadata=mp.result,consumers=(coverage.ConsumerQuery(consumer_id="scene"),)),fp,mp).result


def test_full_embedded_parents_are_discovered_once(data,result):
    _,fp,mp=data
    owners={o.owner:o for o in result.coverage.owners}
    assert owners["features"].origins==("explicit",)
    assert owners["catalogue"].origins==("embedded:features",)
    assert owners["adapters"].origins==("embedded:metadata","embedded:structure")
    assert owners["intake"].result==fp.catalog.structure.source.result.request.intake.as_reference()
    assert owners["properties"].result is None


def test_shared_definition_kept_once_and_occurrences_remain_separate(result):
    assert len(result.coverage.definitions)==1 and len(result.coverage.occurrences)==2
    assert len(channel(result,"definition_features"))==1
    geometry=channel(result,"geometry")
    assert len(geometry)==2 and geometry[0].related_rows==geometry[1].related_rows
    assert geometry[0].scope.occurrence_ids!=geometry[1].scope.occurrence_ids
    assert len(channel(result,"face_roles"))==6
    assert not channel(result,"edge_roles")


def test_zero_holes_do_not_become_absence_or_complete_feature_recovery(result):
    definition=json.loads(channel(result,"definition_features")[0].evidence_json)
    assert not [f for f in definition['features'] if f['family']=='hole']
    assert definition['complete_feature_recovery'] is False
    assert all(r.state!="not_present" for r in channel(result,"features"))
    assert all(r.scope.definition_id==definition['definition_id'] for r in channel(result,"face_roles"))


def test_optional_mass_does_not_block_geometry_inputs(result):
    ready=result.coverage.consumers[0]
    assert ready.status in {"inputs_available","inputs_available_with_limitations"}
    assert {i.input for i in ready.inputs}=={"inventory","hierarchy","units","placement","geometry"}
    assert all(r.state=="not_assessed" for r in channel(result,"mass"))
    assert result.coverage.source_assembly_completeness!="complete"


def test_required_mass_names_missing_input(data):
    _,fp,_=data
    result=build(request(features=fp.result,consumers=(coverage.ConsumerQuery(consumer_id="load",inputs=("geometry","mass")),)),fp).result
    assert result.coverage.consumers[0].status=="missing_inputs"
    assert [i.status for i in result.coverage.consumers[0].inputs if i.input=="mass"]==["not_assessed","not_assessed"]


def test_raw_adapter_semantics_does_not_mean_metadata_owner_ran(data):
    _,fp,_=data
    source=fp.catalog.structure.source
    result=build(request(adapters=source.result),source).result
    assert next(o for o in result.coverage.owners if o.owner=="metadata").status=="not_supplied"
    assert not result.coverage.occurrences
    assert channel(result,"source_entity")
    assert any(r.state=="not_present" for r in result.coverage.rows if r.channel.startswith("source_field:"))


def test_explicit_embedded_conflict_rejected(data):
    _,fp,_=data
    source=fp.catalog.structure.source
    import cad_assembly_structure as structure
    other=structure.build_assembly_structure(fp.catalog.structure.result.request.validated_replace(record_id="other-structure"),source)
    with pytest.raises(ValueError,match="Contradictory"):
        request(features=fp.result,structure=other.result)


def test_expected_reference_must_match_full_embedded_owner(data):
    _,fp,_=data
    ref=fp.result.as_reference().validated_replace(record_sha256="b"*64)
    with pytest.raises(ValueError,match="Expected owner"):
        request(features=fp.result,expected_owners=(coverage.ExpectedOwner(owner="features",reference=ref),))


def test_missing_runtime_and_unrelated_runtime_rejected(data):
    _,fp,mp=data
    with pytest.raises(ValueError,match="Live packages"):
        build(request(features=fp.result))
    with pytest.raises(ValueError,match="runtime owner"):
        build(request(features=fp.result),fp,mp)


@pytest.mark.parametrize("missing",[False,True])
def test_duplicate_runtime_cannot_hide_tampered_bytes(data,missing):
    _,fp,_=data
    source=fp.catalog.structure.source
    originals={} if missing else {k:v+b'changed' for k,v in source.originals.items()}
    bad=replace(source,originals=originals)
    with pytest.raises(ValueError,match="runtime byte|hash|bytes|fingerprint"):
        build(request(features=fp.result),fp,bad)


def test_current_reload_rejects_changed_scope_and_tampered_summary(data,result):
    _,fp,mp=data
    runtime=coverage.CoverageRuntime((fp,mp))
    assert coverage.reload_interpretation_coverage(result.model_dump_json(),result.request,runtime).result.as_reference()==result.as_reference()
    changed=result.request.validated_replace(consumers=())
    with pytest.raises(ValueError,match="Stale coverage"):
        coverage.reload_interpretation_coverage(result.model_dump_json(),changed,runtime)
    payload=result.model_dump(mode="json")
    payload['coverage']['rows'][0]['state']='not_present'
    with pytest.raises(ValueError,match="snapshot differs"):
        coverage.CoverageResult.model_validate(payload)


def test_unknown_scope_empty_scope_and_output_budget(data):
    _,fp,_=data
    with pytest.raises(ValueError,match="unknown canonical"):
        request(features=fp.result,consumers=(coverage.ConsumerQuery(consumer_id="scene",occurrence_ids=("unknown",)),))
    result=build(request(features=fp.result,consumers=(coverage.ConsumerQuery(consumer_id="scene",occurrence_ids=()),)),fp).result
    assert result.coverage.consumers[0].status=="no_known_population"
    with pytest.raises(ValueError,match="record limit"):
        build(request(features=fp.result,max_records=2),fp)


def test_scene_handoff_validates_current_actual_source(data,result):
    _,fp,mp=data
    package=coverage.CoveragePackage(result,coverage.CoverageRuntime((fp,mp)))
    handoff=coverage.scene_evidence_handoff(package,result.request,"scene")
    assert handoff.coverage_result==result.as_reference() and handoff.consumer=="Planning scene adapter"
    assert handoff.authority=="evidence_reference_not_a_planning_scene_or_acceptance"
    assert handoff.sources==result.coverage.sources
    with pytest.raises(ValueError,match="explicit consumer"):
        coverage.scene_evidence_handoff(package,result.request,"missing")
    source=fp.catalog.structure.source
    bad=replace(source,originals={k:v+b'changed' for k,v in source.originals.items()})
    bad_fp=replace(fp,catalog=replace(fp.catalog,structure=replace(fp.catalog.structure,source=bad)))
    with pytest.raises(ValueError):
        coverage.scene_evidence_handoff(replace(package,runtime=coverage.CoverageRuntime((bad_fp,mp))),result.request,"scene")


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    pytest.importorskip("cadquery")
    import test_wi_cad_fastener_locations as samples
    return samples.build(samples.prepared(tmp_path_factory.mktemp("coverage-locations")))


def test_only_nested_location_result_carries_all_real_parents(full):
    result=build(request(locations=full.result),full).result
    assert len(result.coverage.occurrences)==2
    assert all(o.status=="result_supplied" for o in result.coverage.owners if o.owner!="properties")
    assert channel(result,"geometric_pair") and channel(result,"locations")


def test_bounded_mating_keeps_counts_and_declared_scope_independent(tmp_path):
    pytest.importorskip("cadquery")
    import test_wi_cad_mating_analysis as samples
    req,fp,mp=samples.prepared(tmp_path,declarations=True,settings=samples.policy(max_face_pairs=0))
    package=mates.build_mating_analysis(req,fp,mp)
    result=build(request(mates=package.result),package).result
    scope=json.loads(channel(result,"mating_scope")[0].evidence_json)
    assert scope['budget_exhausted'] and scope['unvisited_face_pairs_in_visited_instances']==36
    assert channel(result,"declared_connection")
    package=mates.build_mating_analysis(req.validated_replace(occurrence_ids=()),fp,mp)
    result=build(request(mates=package.result),package).result
    assert all(r.state=="partial" and r.original_status=="native_evidence_outside_geometric_scope" for r in channel(result,"mates"))
    assert channel(result,"declared_connection")


def test_fastener_budget_and_location_scope_are_not_absence(full):
    fp=full.identification.features; mp=full.identification.metadata
    original=full.identification.result.request
    limited=fasteners.identify_fasteners(original.validated_replace(settings=original.settings.validated_replace(max_occurrences_evaluated=0)),fp,mp)
    result=build(request(fasteners=limited.result),limited).result
    assert all(r.state=="not_assessed" for r in channel(result,"fasteners"))
    scoped=locations.locate_fasteners(full.result.request.validated_replace(occurrence_ids=()),full.identification,full.mating)
    result=build(request(locations=scoped.result),scoped).result
    assert all(r.state=="outside_scope" for r in channel(result,"locations"))


def test_physical_incomplete_totals_are_not_complete_mass(data):
    _,fp,mp=data
    pp=properties.build_physical_properties(properties.PropertyRequest(record_id="physical",revision="1",features=fp.result,metadata=mp.result,engine=properties.engine_stamp()),fp,mp)
    result=build(request(properties=pp.result,consumers=(coverage.ConsumerQuery(consumer_id="load",inputs=("mass",)),)),pp).result
    assert next(o for o in result.coverage.owners if o.owner=="features").status=="result_supplied"
    assemblies=channel(result,"assembly_properties")
    assert assemblies and all(r.state=="partial" for r in assemblies)
    assert json.loads(assemblies[0].evidence_json)['mass'] is None
    assert all(r.state=="partial" for r in channel(result,"mass"))
    assert result.coverage.consumers[0].status=="missing_inputs"
    assert all(i.status=="unavailable" for i in result.coverage.consumers[0].inputs)


def test_suppressed_and_unresolved_occurrences_stay_in_inventory(tmp_path):
    pytest.importorskip("cadquery")
    import test_wi_cad_mating_analysis as samples
    _,fp,mp=samples.prepared(tmp_path,states=("suppressed","unresolved"))
    result=build(request(features=fp.result,metadata=mp.result),fp,mp).result
    assert {o.effective_configuration_state for o in result.coverage.occurrences}=={"suppressed","unresolved"}
    assert len(channel(result,"inventory"))==2


def test_owner_hash_change_invalidates_even_empty_handoff():
    with pytest.raises(ValueError,match="owner code"):
        build(request().validated_replace(owner_sha256="c"*64))


def test_external_discrepancy_sources_and_exact_subject_survive():
    import test_wi_cad_metadata_pmi as samples
    req,source=samples.discrepancy_request()
    mp=metadata.build_cad_metadata(req,source)
    result=build(request(metadata=mp.result),mp).result
    expected={s.source_id:s for s in req.current_context.sources}
    assert {s.source_id:s for s in result.coverage.sources}==expected
    row=channel(result,"metadata_discrepancies")[0]
    assert row.scope.native_entity==req.discrepancies[0].subject
    assert row.scope.occurrence_ids==() and row.scope.definition_id is None
    assert json.loads(row.evidence_json)==req.discrepancies[0].model_dump(mode="json")
    assert any(f.row_id==row.row_id and f.kind=="conflict" for f in result.coverage.findings)


def test_missing_geometry_mapping_is_missing_required_input(data):
    _,fp,mp=data
    changed=features.build_part_features(fp.result.request.validated_replace(placements=()),fp.catalog)
    result=build(request(features=changed.result,consumers=(coverage.ConsumerQuery(consumer_id="scene",inputs=("geometry",)),)),changed).result
    assert result.coverage.consumers[0].status=="missing_inputs"
    assert all(i.status=="unavailable" for i in result.coverage.consumers[0].inputs)


def test_native_face_properties_stay_distinct_from_executed_faces():
    import test_wi_cad_metadata_pmi as samples
    import cad_format_adapters as adapters
    def reader(call):
        report=samples.semantics(call)
        face=report.entities[0].validated_replace(kind="face",entity_id="native-face-1")
        report=report.validated_replace(entities=(*report.entities,face))
        prop=adapters.SourceProperty(subject=face,field="metadata",property_id="face-finish",name="surface_finish",value="Ra 1.6")
        return samples.with_properties(report,(*report.properties,prop))
    req,source=samples.prepared(reader=reader)
    mp=metadata.build_cad_metadata(req,source)
    result=build(request(metadata=mp.result),mp).result
    face=next(r for r in channel(result,"metadata_fact") if r.scope.native_entity.kind=="face")
    assert face.scope.native_entity.entity_id=="native-face-1"
    assert face.scope.definition_id is None and face.scope.occurrence_ids==()
    assert not channel(result,"face_roles")


def test_malformed_runtime_edge_cannot_skip_feature_replay(data,monkeypatch):
    _,fp,mp=data
    calls=[]
    original=features.reload_part_features
    def replay(*args,**kwargs):
        calls.append(1)
        return original(*args,**kwargs)
    monkeypatch.setattr(features,"reload_part_features",replay)
    req=request(features=fp.result,metadata=mp.result)
    build(req,fp,mp)
    assert len(calls)==1
    malformed=replace(fp.catalog.structure,source=fp)
    with pytest.raises(ValueError,match="runtime parent type/edge"):
        build(req,fp,mp,malformed)


def test_missing_runtime_parent_cannot_be_hidden_by_explicit_duplicate(data):
    _,fp,_=data
    malformed=replace(fp.catalog.structure,source=None)
    with pytest.raises(ValueError,match="Missing required runtime parent"):
        build(request(features=fp.result),fp,malformed)


def test_all_owners_and_explicit_identical_ancestors_are_consistent(full):
    fp=full.identification.features;mp=full.identification.metadata
    pp=properties.build_physical_properties(properties.PropertyRequest(record_id="physical",revision="1",features=fp.result,metadata=mp.result,engine=properties.engine_stamp()),fp,mp)
    result=build(request(locations=full.result,properties=pp.result),full,pp,fp,fp.catalog,fp.catalog.structure,mp).result
    assert all(o.status=="result_supplied" for o in result.coverage.owners)
    assert channel(result,"geometric_pair") and channel(result,"assembly_properties")


def test_failed_definition_evidence_does_not_drop_completed_siblings(tmp_path,monkeypatch):
    pytest.importorskip("cadquery")
    import test_wi_cad_feature_recognition_regressions as samples
    import universal_cad_interpreter as interpreter
    req,cp,actual=samples.multiple(tmp_path,3)
    failed_id=actual['parts'][1]['id']
    original=interpreter.interpret_geometry
    def one_failure(shape,identity="geometry"):
        if identity==failed_id:
            return {"status":"requires_geometry_review","interpretation_status":"failed","net_volume_mm3":None,
                "geometry_class":"unresolved","issues":[{"entity_id":identity,"measurement":"geometry","reason":"explicit test failure"}]}
        return original(shape,identity)
    monkeypatch.setattr(interpreter,"interpret_geometry",one_failure)
    fp=features.build_part_features(req,cp)
    result=build(request(features=fp.result,consumers=(coverage.ConsumerQuery(consumer_id="scene",inputs=("geometry",)),)),fp).result
    definitions=channel(result,"definition_features")
    assert len(definitions)==3 and sum(r.state=="unavailable" for r in definitions)==1
    failed=next(r for r in definitions if r.state=="unavailable")
    assert json.loads(json.loads(failed.evidence_json)['geometry_json'])['interpretation_status']=='failed'
    assert len(channel(result,"face_roles"))==12
    assert all(r.scope.definition_id!=failed.scope.definition_id for r in channel(result,"face_roles"))
    assert result.coverage.consumers[0].status=='missing_inputs'


@pytest.mark.parametrize('native',[False,True])
def test_zero_mating_budget_distinguishes_not_assessed_from_native_evidence(tmp_path,native):
    pytest.importorskip("cadquery")
    import test_wi_cad_mating_analysis as samples
    req,fp,mp=samples.prepared(tmp_path,declarations=native,settings=samples.policy(max_instance_pairs=0))
    package=mates.build_mating_analysis(req,fp,mp)
    result=build(request(mates=package.result,consumers=(coverage.ConsumerQuery(consumer_id="connections",inputs=("mates",)),)),package).result
    assert not channel(result,"geometric_pair")
    assert all(r.state==('partial' if native else 'not_assessed') for r in channel(result,"mates"))
    assert result.coverage.consumers[0].status==('inputs_available_with_limitations' if native else 'missing_inputs')


def test_native_mates_survive_outside_geometric_scope_for_consumer(tmp_path):
    pytest.importorskip("cadquery")
    import test_wi_cad_mating_analysis as samples
    req,fp,mp=samples.prepared(tmp_path,declarations=True)
    package=mates.build_mating_analysis(req.validated_replace(occurrence_ids=()),fp,mp)
    result=build(request(mates=package.result,consumers=(coverage.ConsumerQuery(consumer_id="connections",inputs=("mates",)),)),package).result
    assert result.coverage.consumers[0].status=='inputs_available_with_limitations'
    assert all(r.state=='partial' for r in channel(result,'mates'))


def test_exported_schemas_and_intake_only_example_are_current():
    import cad_intake_validation as intake
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/INTERPRETATION_COVERAGE_AND_EVIDENCE_INDEX.json').read_text())
    for entry in index['schemas']:
        assert json.loads((root/entry['path']).read_text())==getattr(coverage,entry['class_name']).model_json_schema()
    example=index['examples'][0]
    req=coverage.CoverageRequest.model_validate_json((root/example['path']).read_text())
    assert req.owner_sha256==coverage.owner_stamp()
    parent=intake.reload_cad_intake(req.intake.model_dump_json(),req.intake.request,{'model':(root/example['original']).read_bytes()})
    result=build(req,parent)
    assert result.result.coverage.inventory_status=='not_assessed'
    assert result.result.coverage.consumers[0].status=='no_known_population'
    handoff=coverage.scene_evidence_handoff(result,req,'scene')
    assert handoff.availability.status=='no_known_population'
