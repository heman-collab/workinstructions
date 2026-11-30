"""Current physical handoff, evidence replay and consumer integration regressions."""
from dataclasses import replace
import pytest
import cad_physical_properties as physical
import cad_feature_recognition as features
import test_wi_cad_physical_properties as samples
import test_wi_cad_format_adapters as native


@pytest.fixture(scope='module')
def data(tmp_path_factory):
    return samples.options(samples.prepared(tmp_path_factory.mktemp('physical-current'),translations=((0.,0.,0.),)),mass=2.,density=1000.,uniform=True,gravity=9.8)


@pytest.fixture(scope='module')
def package(data): return samples.build(data)


def test_current_snapshot_reloads_and_stale_assumption_scope_policy_is_rejected(data,package):
    assert physical.reload_physical_properties(package.result.model_dump_json(),*data).result==package.result
    request=data[0].validated_replace(distributions=())
    with pytest.raises(ValueError,match='Stale physical'):
        physical.reload_physical_properties(package.result.model_dump_json(),request,*data[1:])


@pytest.mark.parametrize('field',['mass','volume','frame','tensor','scope','coverage'])
def test_derived_snapshot_tampering_fails(data,package,field):
    blob=package.result.model_dump(mode='json')
    row=blob['properties']['occurrences'][0]
    if field=='mass': row['properties']['mass']['value']=999
    elif field=='volume': blob['properties']['definitions'][0]['geometry']['volume_mm3']=999
    elif field=='frame': row['world_centre_of_mass']['frame_id']='wrong-world'
    elif field=='tensor': row['world_inertia']['matrix'][0]=999
    elif field=='scope': blob['properties']['assemblies'][0]['contributors']=[]
    else: blob['properties']['coverage']['selected_occurrences']=999
    with pytest.raises(ValueError,match='Physical snapshot'): physical.PropertyResult.model_validate(blob)


def test_self_consistent_forged_geometric_integral_fails_public_replay(data,package):
    original=package.result.kernel.definitions[0]
    altered=original.validated_replace(centroid_mm=(100.,200.,300.))
    kernel=package.result.kernel.validated_replace(definitions=(altered,))
    forged=package.result.validated_replace(kernel=kernel,properties=physical._derive(data[0],kernel))
    with pytest.raises(ValueError,match='actual current byte/kernel'):
        physical.reload_physical_properties(forged.model_dump_json(),*data)


def test_changed_source_bytes_fail_before_physical_properties(data):
    request,fp,mp=data
    source=replace(fp.catalog.structure.source,artifacts={'real-step':b'tampered'})
    changed=replace(fp,catalog=replace(fp.catalog,structure=replace(fp.catalog.structure,source=source)))
    with pytest.raises(ValueError): samples.build((request,changed,mp))


def test_stale_owner_or_measurement_code_is_rejected(data,monkeypatch):
    actual=physical.engine_stamp()
    monkeypatch.setattr(physical,'engine_stamp',lambda:actual.validated_replace(owner_sha256='0'*64))
    with pytest.raises(ValueError,match='runtime/measurement/owner'): samples.build(data)


def test_external_declaration_and_distribution_need_exact_current_evidence(data):
    request=data[0]
    declaration=request.declarations[0]
    changed=declaration.validated_replace(observation=declaration.observation.validated_replace(value=999.))
    with pytest.raises(ValueError,match='Missing/stale physical'): request.validated_replace(declarations=(changed,*request.declarations[1:]))
    distribution=request.distributions[0].validated_replace(evidence=(native.source_samples.ref('absent'),))
    with pytest.raises(ValueError,match='Missing/stale physical'): request.validated_replace(distributions=(distribution,))


def test_shared_definition_imports_and_registry_checks_are_not_repeated_per_occurrence(tmp_path,monkeypatch):
    data=samples.options(samples.prepared(tmp_path,translations=((0.,0.,0.),(40.,0.,0.),(80.,0.,0.),(120.,0.,0.))),mass=2.,uniform=True)
    calls=[];original=physical._read_shapes
    def counted(content): calls.append(len(content));return original(content)
    monkeypatch.setattr(physical,'_read_shapes',counted)
    result=samples.build(data).result
    assert len(calls)==1 and result.kernel.input_imports==result.kernel.definition_registries_checked==1
    assert result.properties.assemblies[0].mass.value==8


def test_explicit_empty_scope_and_record_limit(data):
    request,fp,mp=data
    result=samples.build((request.validated_replace(occurrence_ids=()),fp,mp)).result
    assert not result.properties.occurrences
    assert result.properties.assemblies[0].mass is None and not result.properties.assemblies[0].complete_for_requested_population
    with pytest.raises(ValueError,match='record limit'):
        samples.build((request.validated_replace(settings=physical.PropertySettings(max_records=1)),fp,mp))


def context_with_input(base,handoff):
    bindings={s.source_id:s for s in base.sources}
    for source in handoff.safety_input.sources:
        assert source.source_id not in bindings or bindings[source.source_id]==source
        bindings[source.source_id]=source
    return base.validated_replace(sources=tuple(bindings.values()),dependencies=(*base.dependencies,handoff.safety_input.record))


def test_handling_handoff_consumed_by_actual_handling_contract(data,package):
    import handling_fixture_context as handling
    import workplace_context as workplace
    import test_wi_handling_fixture_context as hs
    handoff=physical.physical_handoff(package,data[0],occurrence_id=package.result.properties.occurrences[0].occurrence_id)
    base=hs.request()
    ctx=context_with_input(base.context,handoff)
    evidence=workplace.normalize_workplace_context(base.evidence.request.validated_replace(context=ctx,
        inputs=(*base.evidence.request.inputs,handoff.workplace_input),operation_context=None))
    task=handling.HandlingTask(record_id='physical-handling-task',revision='1',operation=None,operations=None,workplace=None,scope=base.task.scope,mode='manual_lifting',load=handoff.load)
    request=handling.HandlingContextRequest(record_id='physical-handling',revision='1',context=ctx,task=task,evidence=evidence)
    result=handling.normalize_handling_context(request)
    mass=next(m.conversion.quantity.normalized for m in result.measurements if m.conversion.request.observation.record_id==handoff.load.mass.observation.record_id)
    assert mass.value==2 and result.suitability=='not_assessed'
    assert all(f.observation.attribution.subject_id==handoff.load.record_id for f in (handoff.load.mass,handoff.load.weight_force,*handoff.load.dimensions,*handoff.load.centre_of_mass.coordinates))
    assert handoff.load.mass.observation.attribution.evidence_status=='declared'
    assert handoff.load.centre_of_mass.coordinates[0].observation.attribution.evidence_status=='inferred'


@pytest.mark.parametrize('subject_kind,expected',[('task','applicable'),('occurrence','insufficient_information')])
def test_safety_requires_explicit_caller_task_scope_beyond_registering_physical_input(data,package,subject_kind,expected):
    import osha_safety_bridge as safety
    import safety_rule_registry as registry
    import test_wi_safety_applicability as ss
    import test_wi_complete_contracts as shared
    handoff=physical.physical_handoff(package,data[0],occurrence_id=package.result.properties.occurrences[0].occurrence_id)
    cat=shared.catalogue();ctx=context_with_input(cat.context,handoff)
    cat=cat.validated_replace(context=ctx,model=cat.model.validated_replace(context=ctx))
    request=ss.request(cat)
    rule=request.registry.request.rules[0]
    rule=rule.validated_replace(required_facts=(rule.required_facts[0].validated_replace(subject_kind=subject_kind,value_kind='quantity',quantity_kind='mass',
        description='Synthetic caller-scoped physical mass; no mapping or safety rule inferred by CAD property owner'),),
        applicability=registry.Predicate(fact_id='test-condition',operator='at_least',expected=safety.Quantity(value=1.,unit='kg',quantity_kind='mass')))
    request=ss.rebind_rule(request,rule)
    subject=request.facts[0].subject if subject_kind=='task' else safety.Subject(kind='occurrence',target_id=handoff.load.occurrence_ids[0],owner=handoff.safety_input.record)
    fact=request.facts[0].validated_replace(subject=subject,
        value=safety.Quantity(value=handoff.load.mass.observation.value,unit=handoff.load.mass.observation.unit,quantity_kind='mass'),
        evidence=(handoff.safety_input.record,),explanation='Synthetic reviewed rule and explicit caller-scoped physical measurement')
    request=request.validated_replace(inputs=(*request.inputs,handoff.safety_input),facts=(fact,))
    result=safety.evaluate_safety(request)
    assert result.findings[0].applicability==expected, (result.findings,result.issues)
    assert result.physical_verification=='not_performed' and result.live_execution_authorization=='not_granted'


def test_aggregate_handoff_does_not_assign_total_mass_to_each_occurrence(tmp_path):
    data=samples.options(samples.prepared(tmp_path),mass=2.)
    package=samples.build(data)
    handoff=physical.physical_handoff(package,data[0],assembly_id='requested-assembly')
    assert handoff.load.mass.observation.value==4 and len(handoff.load.occurrence_ids)==2
    assert len(handoff.safety_input.entities)==2
    assert handoff.load.mass.observation.attribution.subject_id==handoff.load.record_id
    assert handoff.load.centre_of_mass is None


@pytest.mark.parametrize('kind',['mass','density'])
def test_explicit_metadata_discrepancy_is_preserved_and_unusable_for_physical_selection(tmp_path,kind):
    import cad_metadata_pmi as metadata
    import test_wi_cad_metadata_pmi as ms
    from work_instruction.assembly_contracts import Quantity
    unit='kg' if kind=='mass' else 'kg/m**3'
    _,fp,mp=samples.native_properties.prepared(tmp_path,properties=((0,kind,Quantity(value=2.,unit=unit,quantity_kind=kind),'metadata'),),count=1,include_metadata=False)
    prop=mp.result.metadata.facts[0].original
    external=ms.requirements.obs('external-physical',3.,unit,kind,property=kind,sources=(ms.requirements.source('bom'),))
    association=native.source_samples.ref('explicit-physical-association')
    discrepancy=metadata.SuppliedDiscrepancy(discrepancy_id='physical-conflict',subject=prop.subject,cad_properties=(prop,),
        other_observations=(external,),association_evidence=(association,),detail='Supplied CAD/external physical value conflict; owner must not choose a winner')
    mr=mp.result.request.validated_replace(discrepancies=(discrepancy,),current_context=ms.evidence_context(mp.result.request,association,observations=(external,)))
    mp=metadata.build_cad_metadata(mr,fp.catalog.structure.source)
    request=physical.PropertyRequest(record_id='physical',revision='1',features=fp.result,metadata=mp.result,engine=physical.engine_stamp())
    result=samples.build((request,fp,mp)).result
    p=result.properties.occurrences[0].properties
    assert p.evidence[0].metadata_discrepancies==(discrepancy,) and not p.evidence[0].usable
    assert p.mass is None and any('physical-conflict' in d for d in p.discrepancies)
    if kind=='density': assert p.density is None
    assert result.properties.assemblies[0].mass is None


@pytest.mark.parametrize('status',['inferred','proposed','unresolved','conflicting','rejected'])
def test_lower_or_unresolved_declaration_evidence_is_never_upgraded_to_source_declared(data,status):
    request,fp,mp=data
    item=request.declarations[0]
    changed=item.observation.validated_replace(attribution=item.observation.attribution.validated_replace(evidence_status=status))
    refs=tuple(changed.as_reference() if r.record_id==changed.record_id else r for r in request.context.dependencies)
    request=request.validated_replace(context=request.context.validated_replace(dependencies=refs),
        declarations=(item.validated_replace(observation=changed),*request.declarations[1:]))
    p=samples.build((request,fp,mp)).result.properties.occurrences[0].properties
    assert p.mass is None and p.mass_basis=='unresolved'
    assert next(e for e in p.evidence if e.observation.quantity_kind=='mass').observation.attribution.evidence_status==status


def test_zero_mass_does_not_hide_negative_gravity_as_negative_zero(tmp_path):
    data=samples.options(samples.prepared(tmp_path,translations=((0.,0.,0.),)),mass=0.,gravity=-9.81)
    result=samples.build(data).result
    assert result.properties.occurrences[0].properties.mass.value==0
    assert result.properties.occurrences[0].properties.weight_calculation is None
    assert result.properties.assemblies[0].weight_calculation is None


def multisolid_data(tmp_path,monkeypatch,offset):
    from OCP.STEPControl import STEPControl_Writer,STEPControl_AsIs
    from OCP.Interface import Interface_Static
    shape=samples.cq.Workplane().box(10,20,30).val()
    compound=samples.cq.Compound.makeCompound([shape,shape.translate((offset,0,0))])
    def export(value,path,*args,**kwargs):
        original=Interface_Static.IVal_s('write.step.assembly')
        try:
            writer=STEPControl_Writer()
            Interface_Static.SetIVal_s('write.step.assembly',0)
            writer.Transfer(value.wrapped,STEPControl_AsIs)
            writer.Write(str(path))
        finally: Interface_Static.SetIVal_s('write.step.assembly',original)
    with monkeypatch.context() as patch:
        patch.setattr(samples.cq.exporters,'export',export)
        data=samples.prepared(tmp_path,compound,translations=((0.,0.,0.),))
    assert len(data[1].result.features.definitions)==1
    return samples.options(data,density=1000.,uniform=True)


def test_actual_disjoint_multisolid_definition_uses_valid_integrals(tmp_path,monkeypatch):
    result=samples.build(multisolid_data(tmp_path,monkeypatch,40.)).result
    k=result.kernel.definitions[0]
    assert k.status=='measured' and k.solid_count==2 and k.checked_solid_pairs==k.total_solid_pairs==1
    assert k.volume_mm3==pytest.approx(12000.) and k.centroid_mm==pytest.approx((20.,0.,0.),abs=1e-9)
    assert result.properties.occurrences[0].properties.mass.value==pytest.approx(.012)


def test_actual_overlapping_multisolid_definition_is_not_summed_as_valid_material(tmp_path,monkeypatch):
    result=samples.build(multisolid_data(tmp_path,monkeypatch,5.)).result
    k=result.kernel.definitions[0]
    assert k.status=='geometry_only' and k.volume_mm3 is None
    assert any('Overlapping solids' in i for i in k.issues)
    assert result.properties.occurrences[0].properties.mass is None


def test_actual_multisolid_budget_preserves_unchecked_volume(tmp_path,monkeypatch):
    request,fp,mp=multisolid_data(tmp_path,monkeypatch,40.)
    result=samples.build((request.validated_replace(settings=physical.PropertySettings(max_solid_pairs_checked=0)),fp,mp)).result
    k=result.kernel.definitions[0]
    assert k.status=='geometry_only' and k.checked_solid_pairs==0 and k.total_solid_pairs==1 and k.volume_mm3 is None
    assert any('budget exhausted' in i for i in k.issues)


def test_schema_index_and_unavailable_example():
    import json
    from pathlib import Path
    import cad_part_catalog as catalog
    import cad_assembly_structure as structure
    import cad_format_adapters as adapters
    import cad_metadata_pmi as metadata
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/UNITS_DIMENSIONS_AND_MASS_INDEX.json').read_text(encoding='utf-8'))
    for item in index['schemas']:
        assert json.loads((root/item['path']).read_text(encoding='utf-8'))==getattr(physical,item['class_name']).model_json_schema()
    example=index['examples'][0]
    request=physical.PropertyRequest.model_validate_json((root/example['path']).read_text(encoding='utf-8'))
    cr=request.features.request.catalog.request;ar=cr.structure.request.adapter
    source=adapters.reload_adapted_package(ar.model_dump_json(),ar.request,{'model':(root/example['original']).read_bytes()},{})
    structured=structure.reload_assembly_structure(cr.structure.model_dump_json(),cr.structure.request,source)
    cp=catalog.build_part_catalog(cr,structured)
    fp=features.build_part_features(request.features.request.validated_replace(catalog=cp.result,engine=features.engine_stamp()),cp)
    mp=metadata.build_cad_metadata(request.metadata.request,source)
    request=request.validated_replace(features=fp.result,metadata=mp.result,engine=physical.engine_stamp())
    result=samples.build((request,fp,mp)).result
    assert not result.properties.occurrences and result.properties.assemblies[0].mass is None
    assert not result.properties.coverage.complete_physical_acceptance
