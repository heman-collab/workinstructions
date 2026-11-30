"""Fastener evidence policy with real STEP geometry and synthetic native metadata/BOM."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import pytest
cq=pytest.importorskip("cadquery")
import cad_fastener_recognition as fasteners
import cad_feature_recognition as features
import cad_metadata_pmi as metadata
import cad_part_catalog as catalog
import cad_assembly_structure as structure
import cad_format_adapters as adapters
import universal_cad_interpreter as interpreter
import test_wi_cad_metadata_pmi as meta_samples
import test_wi_cad_part_catalog as catalog_samples
import test_wi_cad_format_adapters as native
import test_wi_cad_assembly_structure as tree
from work_instruction.assembly_contracts import ArtifactReference,BomRow,BomQuantity,OccurrenceMapping,SourceBinding,Quantity


def prepared(tmp_path,shape=None,*,properties=(),descriptions=None,mapping_status="matched",states=None,count=2,geometry=True,
             bom_only=False,unmapped_bom=False,labels=None,include_metadata=True):
    shape=shape if shape is not None else cq.Workplane().box(20,20,10)
    path=tmp_path/'shape.step';cq.exporters.export(shape,str(path));content=path.read_bytes()
    actual=interpreter.interpret_cad(path)
    def semantics(call):
        original=native.semantics(call)
        definition=original.entities[0].validated_replace(display_name="Original component")
        occurrences=tuple(native.entity(call,f"occ-{i}","occurrence").validated_replace(display_name=labels[i] if labels else "Original occurrence") for i in range(count))
        instances=tuple(adapters.NativeInstance(occurrence=o,definition=definition,parent=None,instance_path=(o.entity_id,),
            configuration_state=states[i] if states else "active",local_transform=tree.matrix("assembly",f"frame-{i}"),
            issues=("Explicit fixture configuration uncertainty",) if states and states[i]=="unresolved" else ()) for i,o in enumerate(occurrences))
        rows=tuple(adapters.SourceProperty(subject=definition if subject=="definition" else occurrences[subject],property_id=f"property-{i}",
            name=name,value=value,field=field) for i,(subject,name,value,field) in enumerate(properties))
        report=original.validated_replace(entities=(definition,*occurrences),instances=instances,properties=(),mates=(),
            fields=tree.field_status(original,metadata="not_present",declared_mates="not_present",assembly_tree="partial" if states and "unresolved" in states else "recognized"))
        return meta_samples.with_properties(report,rows)
    def read_geometry(call):
        base=native.geometry(call).report
        artifact=ArtifactReference(artifact_id="step-geometry",location="artifact:step-geometry",media_type="model/step",content_sha256=sha256(content).hexdigest(),byte_count=len(content))
        asset=base.assets[0].validated_replace(artifact=artifact,format="step",frame_id="geometry-local",normalization_basis="Real generated mm STEP; synthetic native-to-geometry mapping")
        return adapters.GeometryOutput(base.validated_replace(assets=(asset,)),{artifact.artifact_id:content})
    mr,source=meta_samples.prepared(semantics,geometry_reader=read_geometry)
    mp=metadata.build_cad_metadata(mr,source)
    sr=structure.StructureRequest(record_id="structure",revision="1",adapter=source.result,world_frame_id="assembly")
    tree_package=structure.build_assembly_structure(sr,source)
    cr=catalog.CatalogRequest(record_id="catalog",revision="1",structure=tree_package.result,metadata=mp.result if include_metadata else None)
    refs=[];reports=();links=()
    if geometry:
        definition=tree_package.result.structure.definitions[0]
        report=catalog.InterpreterEvidence(record_id="interpreter",revision="1",source=definition.source.source,input_artifact=source.result.geometry.assets[0].artifact,report_json=json.dumps(actual))
        ev=native.source_samples.ref("geometry-map")
        link=catalog.DefinitionGeometryLink(definition_id=definition.definition_id,report=report.as_reference(),interpreter_part_id=actual['parts'][0]['id'],local_frame_id="geometry-local",evidence=(ev,))
        refs.extend((report.as_reference(),ev));reports=(report,);links=(link,)
    originals={};bom=None;extra_sources=()
    if descriptions is not None or bom_only or unmapped_bom:
        blob=json.dumps([descriptions,bom_only,unmapped_bom]).encode()
        bom_source=SourceBinding(source_id="bom",revision="B",content_sha256=sha256(blob).hexdigest())
        originals={"bom":blob};extra_sources=(bom_source,)
        rows=[];mappings=[]
        occurrences=sorted(tree_package.result.structure.occurrences,key=lambda o:o.source.entity_id)
        for index,values in (descriptions or {}).items():
            if isinstance(values,str):values=[values]
            ids=[]
            for i,value in enumerate(values):
                row_id=f"row-{index}-{i}";ids.append(row_id)
                rows.append(BomRow(row_id=row_id,source_id="bom",source_row_id=row_id,part_id=row_id,description=value,
                    quantity=BomQuantity(value=999.,unit="each",basis="per_assembly")))
            ev=native.source_samples.ref(f"bom-map-{index}");refs.append(ev)
            occurrence=occurrences[index]
            mappings.append(OccurrenceMapping(mapping_id=f"mapping-{index}",status=mapping_status,occurrence_id=occurrence.occurrence_id,
                bom_row_ids=tuple(ids),source_bindings=(occurrence.source.source,bom_source),evidence_references=(ev,),issue=None if mapping_status=="matched" else "Explicit unresolved fixture association"))
        if bom_only or unmapped_bom:
            rows.append(BomRow(row_id="extra-bom",source_id="bom",source_row_id="extra",part_id="extra",description="bolt M6",quantity=BomQuantity(value=500.,unit="each",basis="per_assembly")))
            if bom_only:
                ev=native.source_samples.ref("bom-only-evidence");refs.append(ev)
                mappings.append(OccurrenceMapping(mapping_id="bom-only",status="bom_only",occurrence_id=None,bom_row_ids=("extra-bom",),source_bindings=(bom_source,),evidence_references=(ev,),issue="No mapped CAD occurrence"))
        bom=catalog.BomEvidence(record_id="bom-evidence",revision="1",sources=(bom_source,),rows=tuple(rows),mappings=tuple(mappings));refs.append(bom.as_reference())
    context=catalog_samples.context(cr,*refs,sources=extra_sources)
    cr=cr.validated_replace(current_context=context,interpreter_reports=reports,geometry_links=links,bom=bom)
    cp=catalog.build_part_catalog(cr,tree_package,mp if include_metadata else None,originals)
    fr=features.FeatureRequest(record_id="features",revision="1",catalog=cp.result,engine=features.engine_stamp())
    fp=features.build_part_features(fr,cp)
    request=fasteners.FastenerRequest(record_id="fasteners",revision="1",features=fp.result,metadata=mp.result,owner_sha256=fasteners.owner_stamp())
    return request,fp,mp


def identify(sample):return fasteners.identify_fasteners(*sample)


def rows(package):
    names={o.occurrence.occurrence_id:o.occurrence.source.entity_id for o in package.features.catalog.result.catalog.occurrences}
    return {names[r.occurrence_id]:r for r in package.result.fasteners.occurrences}


def categories(record):return {c.category for c in record.candidates}


@pytest.mark.parametrize("category",["bolt","screw","nut","washer","pin","rivet"])
def test_explicit_supported_category_declaration_remains_source_evidence(tmp_path,category):
    result=identify(prepared(tmp_path,properties=(("definition","fastener_type",category,"metadata"),)))
    expected="other_hardware" if category=="rivet" else category
    assert all(categories(r)=={expected} and r.candidates[0].confidence=="source_declared" for r in result.result.fasteners.occurrences)
    assert all(r.nominal_from_geometry is False and r.engagement_or_joint=="not_assessed" for r in result.result.fasteners.occurrences)


@pytest.mark.parametrize("category",["bolt","screw","nut","washer","dowel pin"])
def test_bom_category_is_only_a_scoped_text_hypothesis(tmp_path,category):
    result=identify(prepared(tmp_path,descriptions={0:category}))
    a,b=rows(result)['occ-0'],rows(result)['occ-1']
    assert categories(a)=={"pin" if category=="dowel pin" else category}
    assert a.candidates[0].confidence=="text_hypothesis" and not b.candidates


@pytest.mark.parametrize("text",["bolt hole","bolt pattern","screw conveyor","screw compressor","screwdriver","nut pocket","coconut","washer fluid","pin hole","pin connector","not a bolt","Screw_conveyor"])
def test_lexical_false_positive_contexts_do_not_identify_hardware(tmp_path,text):
    result=identify(prepared(tmp_path,descriptions={0:text}))
    assert not rows(result)['occ-0'].candidates


def test_shared_definition_does_not_spread_occurrence_bom_descriptions(tmp_path):
    result=identify(prepared(tmp_path,descriptions={0:"bolt M6",1:"washer M8"}))
    assert categories(rows(result)['occ-0'])=={"bolt"} and categories(rows(result)['occ-1'])=={"washer"}
    assert len(result.result.fasteners.occurrences)==2
    assert {e.locator for e in rows(result)['occ-0'].evidence if e.basis=='bom_description'}=={'BOM row: row-0-0'}


@pytest.mark.parametrize("status",["ambiguous","conflicting"])
def test_unresolved_bom_mapping_is_not_upgraded_by_matching_geometry(tmp_path,status):
    result=identify(prepared(tmp_path,cq.Workplane().circle(3).extrude(20),descriptions={0:"dowel pin"},mapping_status=status))
    record=rows(result)['occ-0']
    assert record.geometry.form=='plain_cylinder' and record.status=='ambiguous'
    assert record.candidates[0].confidence=='weak_hint'
    assert any(e.association_status==status for e in record.evidence)


def test_ambiguous_mapping_and_mixed_description_preserve_all_categories(tmp_path):
    result=identify(prepared(tmp_path,descriptions={0:['bolt','nut']},mapping_status='ambiguous'))
    assert categories(rows(result)['occ-0'])=={'bolt','nut'}
    assert rows(result)['occ-0'].status=='ambiguous'
    mixed=identify(prepared(tmp_path,descriptions={0:'bolt and washer kit'}))
    assert categories(rows(mixed)['occ-0'])=={'bolt','washer'}


@pytest.mark.parametrize('bom_only',[True,False])
def test_unassociated_bom_rows_and_quantities_never_create_occurrences(tmp_path,bom_only):
    result=identify(prepared(tmp_path,bom_only=bom_only,unmapped_bom=not bom_only))
    assert len(result.result.fasteners.occurrences)==2 and all(not r.candidates for r in result.result.fasteners.occurrences)
    coverage=result.result.fasteners.coverage
    assert ('extra-bom' in coverage.bom_only_row_ids) if bom_only else ('extra-bom' in coverage.unassociated_bom_row_ids)


def head_shape():
    return cq.Workplane().polygon(6,10).extrude(4).val().fuse(cq.Solid.makeCylinder(2,12,cq.Vector(0,0,-12)))


@pytest.mark.parametrize('factory,expected,form',[
    (lambda:cq.Workplane().circle(3).extrude(20),{'pin'},'plain_cylinder'),
    (lambda:cq.Workplane().circle(5).circle(2).extrude(1),{'washer'},'annular_cylinder'),
    (lambda:cq.Workplane().circle(5).circle(2).extrude(30),{'washer'},'annular_cylinder'),
    (head_shape,{'bolt','screw'},'hex_head_and_shank'),
])
def test_real_whole_geometry_forms_only_supply_compatibility(tmp_path,factory,expected,form):
    result=identify(prepared(tmp_path,factory()))
    record=rows(result)['occ-0']
    assert categories(record)==expected and record.geometry.form==form
    assert all(c.confidence=='geometry_compatible' for c in record.candidates)
    assert record.geometry.nonhardware_alternatives and record.geometry.measured_features
    assert not record.specifications


@pytest.mark.parametrize('factory',[
    lambda:cq.Workplane().box(20,20,10),
    lambda:cq.Workplane().box(20,20,10).faces('>Z').workplane().hole(4),
    lambda:cq.Workplane().box(20,20,10).faces('>Z').workplane().circle(3).extrude(5),
])
def test_feature_inside_a_larger_part_does_not_establish_whole_hardware(tmp_path,factory):
    record=rows(identify(prepared(tmp_path,factory())))['occ-0']
    assert not record.candidates and record.geometry.status=='no_supported_whole_form'


def test_matched_pin_text_can_be_corroborated_without_nominal_specification(tmp_path):
    record=rows(identify(prepared(tmp_path,cq.Workplane().circle(3).extrude(20),descriptions={0:'Dowel pin M6'})))['occ-0']
    assert record.candidates[0].confidence=='geometry_corroborated_hypothesis'
    assert any(s.meaning=='size_or_thread_text' and s.value=='M6' and s.usability=='mention_only' for s in record.specifications)
    assert not any(s.meaning=='thread_pitch' for s in record.specifications)
    assert any(d.value==pytest.approx(6.) for f in record.geometry.measured_features for d in f.dimensions if d.path=='diameter_mm')


def test_explicit_specs_and_measured_geometry_are_separate(tmp_path):
    props=(('definition','fastener_type','screw','metadata'),('definition','thread','M6','semantic_pmi'),
        ('definition','standard','ISO 4017','metadata'),('definition','nominal_diameter',Quantity(value=6.,unit='mm',quantity_kind='length'),'metadata'),
        ('definition','thread_pitch',Quantity(value=1.,unit='mm',quantity_kind='length'),'semantic_pmi'))
    record=rows(identify(prepared(tmp_path,head_shape(),properties=props)))['occ-0']
    specs={s.meaning:s for s in record.specifications if s.usability=='source_declared'}
    assert specs['thread_designation'].value=='M6' and specs['thread_pitch'].value.value==1.
    assert specs['standard'].value=='ISO 4017'
    assert categories(record)=={'screw'} and record.geometry.categories==('bolt','screw')
    assert record.candidates[0].confidence=='source_declared'


def test_graphical_thread_or_category_never_becomes_semantic_declaration(tmp_path):
    props=(('definition','fastener_type','bolt','graphical_annotations'),('definition','thread_pitch',Quantity(value=1.,unit='mm',quantity_kind='length'),'graphical_annotations'))
    record=rows(identify(prepared(tmp_path,properties=props)))['occ-0']
    assert record.candidates[0].confidence=='weak_hint'
    assert all(s.usability=='annotation_only' for s in record.specifications)


def test_standard_mentions_do_not_establish_conformance_or_thread_pitch(tmp_path):
    record=rows(identify(prepared(tmp_path,descriptions={0:'Screw M6 per ISO 4017 and DIN 933'})))['occ-0']
    assert {s.value for s in record.specifications}=={'M6','ISO 4017','DIN 933'}
    assert all(s.usability=='mention_only' for s in record.specifications)
    assert not any(s.meaning=='thread_pitch' for s in record.specifications)


def test_conflicting_source_categories_and_raw_sizes_stay_visible(tmp_path):
    props=(('definition','fastener_type','bolt','metadata'),(0,'fastener_type','nut','metadata'),
        ('definition','nominal_size','M6','metadata'),(0,'nominal_size','M8','metadata'))
    record=rows(identify(prepared(tmp_path,properties=props)))['occ-0']
    assert categories(record)=={'bolt','nut'} and record.status=='ambiguous'
    assert record.specification_alternatives[0].meaning=='nominal_size'
    assert len(record.specification_alternatives[0].evidence_ids)==2


def test_source_and_geometry_disagreement_is_not_hidden(tmp_path):
    record=rows(identify(prepared(tmp_path,head_shape(),properties=(('definition','fastener_type','washer','metadata'),))))['occ-0']
    assert categories(record)=={'washer'} and record.geometry.categories==('bolt','screw')
    assert record.status=='ambiguous' and any('differ' in a for a in record.ambiguities)


def context(request,*extra):
    ctx=request.features.request.catalog.request.current_context
    refs={r.record_id:r for r in (*ctx.dependencies,request.features.as_reference(),request.metadata.as_reference(),*extra)}
    return ctx.validated_replace(dependencies=tuple(refs.values()))


def test_explicit_property_meaning_and_purchased_provenance_mapping(tmp_path):
    request,fp,mp=prepared(tmp_path,properties=(('definition','vendor_kind','VendorCode-42','metadata'),))
    fact=mp.result.metadata.facts[0]
    evidence=native.source_samples.ref('vendor-field-mapping')
    meaning=fasteners.PropertyMeaning(fact_id=fact.fact_id,meaning='category',declared_category='bolt',source_class='purchased_catalog_declared',evidence=(evidence,))
    request=request.validated_replace(context=context(request,evidence),property_meanings=(meaning,))
    record=rows(identify((request,fp,mp)))['occ-0']
    assert categories(record)=={'bolt'}
    ev=next(e for e in record.evidence if e.locator==fact.fact_id)
    assert ev.source_class=='purchased_catalog_declared' and ev.classification_evidence==(evidence,)
    assert ev.value=='VendorCode-42'
    with pytest.raises(ValueError,match='Missing/stale'):
        request.validated_replace(property_meanings=(meaning.validated_replace(evidence=(native.source_samples.ref('stale'),)),))


def test_generic_metadata_or_purchased_flag_is_not_supplier_provenance(tmp_path):
    record=rows(identify(prepared(tmp_path,properties=(('definition','fastener_type','bolt','metadata'),('definition','purchased','yes','metadata')))))['occ-0']
    assert all(e.source_class!='purchased_catalog_declared' for e in record.evidence)


def test_graphical_property_cannot_be_promoted_by_mapping(tmp_path):
    request,fp,mp=prepared(tmp_path,properties=(('definition','note','Bolt','graphical_annotations'),))
    ev=native.source_samples.ref('mapping')
    meaning=fasteners.PropertyMeaning(fact_id=mp.result.metadata.facts[0].fact_id,meaning='category',declared_category='bolt',evidence=(ev,))
    with pytest.raises(ValueError,match='Graphical/history'):
        request.validated_replace(context=context(request,ev),property_meanings=(meaning,))


@pytest.mark.parametrize('state',['suppressed','unresolved'])
def test_configuration_state_retained_without_active_use_authorization(tmp_path,state):
    record=rows(identify(prepared(tmp_path,states=('active',state),descriptions={1:'nut'})))['occ-1']
    assert record.configuration_state==state and categories(record)=={'nut'}
    assert any('active use' in issue for issue in record.issues)


def test_missing_geometry_retains_source_category_and_explicit_gap(tmp_path):
    record=rows(identify(prepared(tmp_path,geometry=False,descriptions={0:'washer'})))['occ-0']
    assert categories(record)=={'washer'} and record.geometry.status=='unavailable'
    assert record.candidates[0].confidence=='text_hypothesis'


def test_budget_keeps_every_unchecked_occurrence(tmp_path):
    request,fp,mp=prepared(tmp_path,descriptions={0:'bolt',1:'nut'})
    request=request.validated_replace(settings=fasteners.FastenerSettings(max_occurrences_evaluated=1))
    result=identify((request,fp,mp)).result
    assert len(result.fasteners.occurrences)==2 and result.fasteners.coverage.unassessed_occurrences==1
    assert next(r for r in result.fasteners.occurrences if r.status=='unassessed').candidates==()


def test_current_snapshot_reloads_and_rejects_stale_settings(tmp_path):
    sample=prepared(tmp_path,descriptions={0:'bolt'})
    package=identify(sample)
    assert fasteners.reload_fastener_identification(package.result.model_dump_json(),*sample).result==package.result
    changed=sample[0].validated_replace(settings=fasteners.FastenerSettings(max_occurrences_evaluated=0))
    with pytest.raises(ValueError,match='Stale'):
        fasteners.reload_fastener_identification(package.result.model_dump_json(),changed,*sample[1:])


@pytest.mark.parametrize('field',['confidence','category','occurrence','specification','coverage'])
def test_snapshot_tampering_rejected(tmp_path,field):
    result=identify(prepared(tmp_path,descriptions={0:'bolt M6',1:'nut'})).result
    data=result.model_dump(mode='json')
    row=next(r for r in data['fasteners']['occurrences'] if any(c['category']=='bolt' for c in r['candidates']))
    if field=='confidence':row['candidates'][0]['confidence']='source_declared'
    elif field=='category':row['candidates'][0]['category']='washer'
    elif field=='occurrence':row['occurrence_id']='unknown'
    elif field=='specification':row['specifications'][0]['value']='M10'
    else:data['fasteners']['coverage']['evaluated_occurrences']=100
    with pytest.raises(ValueError):fasteners.FastenerResult.model_validate(data)


def test_modified_bom_bytes_rejected_by_parent_handoff(tmp_path):
    request,fp,mp=prepared(tmp_path,descriptions={0:'bolt'})
    fp=replace(fp,catalog=replace(fp.catalog,bom_originals={'bom':b'tampered'}))
    with pytest.raises(ValueError):fasteners.identify_fasteners(request,fp,mp)


def test_display_names_are_weak_evidence_and_never_identity(tmp_path):
    package=identify(prepared(tmp_path,labels=('bolt','bolt')))
    records=package.result.fasteners.occurrences
    assert len({r.occurrence_id for r in records})==2
    assert all(r.candidates[0].confidence=='weak_hint' for r in records)


def test_empty_explicit_scope_does_not_mean_complete_identification(tmp_path):
    request,fp,mp=prepared(tmp_path)
    result=identify((request.validated_replace(occurrence_ids=()),fp,mp)).result
    assert result.fasteners.occurrences==() and not result.fasteners.coverage.complete_hardware_identification


def test_schema_index_and_unavailable_example():
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/FASTENER_IDENTIFICATION_INDEX.json').read_text(encoding='utf-8'))
    for item in index['schemas']:
        assert json.loads((root/item['path']).read_text(encoding='utf-8'))==getattr(fasteners,item['class_name']).model_json_schema()
    example=index['examples'][0]
    request=fasteners.FastenerRequest.model_validate_json((root/example['path']).read_text(encoding='utf-8'))
    cr=request.features.request.catalog.request
    ar=cr.structure.request.adapter
    source=adapters.reload_adapted_package(ar.model_dump_json(),ar.request,{'model':(root/example['original']).read_bytes()},{})
    structured=structure.reload_assembly_structure(cr.structure.model_dump_json(),cr.structure.request,source)
    cp=catalog.build_part_catalog(cr,structured)
    fr=request.features.request.validated_replace(catalog=cp.result,engine=features.engine_stamp())
    fp=features.build_part_features(fr,cp)
    mp=metadata.build_cad_metadata(request.metadata.request,source)
    request=request.validated_replace(features=fp.result,metadata=mp.result,owner_sha256=fasteners.owner_stamp())
    result=identify((request,fp,mp)).result
    assert not result.fasteners.occurrences and not result.fasteners.coverage.complete_hardware_identification
    assert result.fasteners.coverage.metadata_coverage.status=='unavailable'
