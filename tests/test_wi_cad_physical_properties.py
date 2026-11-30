"""Actual STEP/solid-integral tests; native properties are explicitly synthetic fixtures."""
from dataclasses import replace
import json
from pathlib import Path

import pytest
cq=pytest.importorskip("cadquery")
import cad_physical_properties as physical
import cad_feature_recognition as features
import cad_metadata_pmi as metadata
import cad_mating_analysis as mating
import test_wi_cad_mating_analysis as samples
import test_wi_cad_fastener_recognition as native_properties
import test_wi_cad_format_adapters as native
from work_instruction import assembly_measurements as units
from work_instruction.assembly_contracts import Quantity


def prepared(tmp_path,shape=None,**kwargs):
    mr,fp,mp=samples.prepared(tmp_path,shape if shape is not None else cq.Workplane().box(10,20,30),**kwargs)
    request=physical.PropertyRequest(record_id="physical",revision="1",features=fp.result,metadata=mp.result,engine=physical.engine_stamp())
    return request,fp,mp


def source_prepared(tmp_path,properties,*,geometry=True):
    _,fp,mp=native_properties.prepared(tmp_path,cq.Workplane().box(10,20,30),properties=properties,geometry=geometry,count=1)
    return physical.PropertyRequest(record_id="physical",revision="1",features=fp.result,metadata=mp.result,engine=physical.engine_stamp()),fp,mp


def observation(subject,role,value,unit,kind,record_id=None):
    return units.MeasurementObservation(record_id=record_id or f"{subject}:{role}",revision="1",value=value,unit=unit,quantity_kind=kind,
        attribution=units.MeasurementAttribution(subject_id=subject,role=role,purpose="physical_value",basis="Explicit synthetic physical-property declaration",
            sources=(native.source_samples.ref("physical-source"),),evidence_status="declared"))


def options(data,*,mass=None,density=None,uniform=False,gravity=None,ownership=(),per_occurrence=False):
    request,fp,mp=data
    if per_occurrence:
        subjects=[physical.Subject(kind="occurrence",target_id=o.occurrence.occurrence_id) for o in fp.catalog.result.catalog.occurrences]
    else:
        subjects=[physical.Subject(kind="definition",target_id=d.definition.definition_id) for d in fp.catalog.result.catalog.definitions]
    declarations=[];distributions=[];refs=[native.source_samples.ref("physical-source")]
    for i,subject in enumerate(subjects):
        for kind,value,unit in (("mass",mass,"kg"),("density",density,"kg/m**3")):
            if value is not None:
                actual=value[i] if isinstance(value,tuple) else value
                obs=observation(subject.target_id,kind,actual,unit,kind)
                declarations.append(physical.PhysicalDeclaration(subject=subject,observation=obs));refs.append(obs.as_reference())
        if uniform:
            distributions.append(physical.UniformDistribution(subject=subject,evidence=(refs[0],),statement="Explicit uniform-over-solid-volume test assumption"))
    g=None
    if gravity is not None:
        g=observation(fp.catalog.structure.result.request.world_frame_id,"gravity_magnitude",gravity,"m/s**2","acceleration")
        refs.append(g.as_reference())
    for item in ownership: refs.extend(item.evidence)
    context=fp.catalog.result.request.current_context
    context=context.validated_replace(dependencies=(*context.dependencies,fp.result.as_reference(),mp.result.as_reference(),*dict.fromkeys(refs)))
    request=request.validated_replace(context=context,declarations=tuple(declarations),distributions=tuple(distributions),gravity=g,hierarchy_ownership=ownership)
    return request,fp,mp


def build(data): return physical.build_physical_properties(*data)


@pytest.fixture(scope="module")
def box(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp('box'),translations=((0.,0.,0.),))


def test_known_box_integrals_are_geometric_until_mass_distribution_supplied(box):
    result=build(box).result
    geometry=result.kernel.definitions[0]
    assert geometry.status=='measured' and geometry.volume_mm3==pytest.approx(6000)
    assert geometry.centroid_mm==pytest.approx((0,0,0),abs=1e-10)
    assert tuple(geometry.central_geometric_inertia_mm5[i] for i in (0,4,8))==pytest.approx((650000,500000,250000))
    assert geometry.local_bounds.size_mm==pytest.approx((10,20,30))
    row=result.properties.occurrences[0]
    assert row.properties.mass is None and row.world_centre_of_mass is None and row.world_inertia is None
    assert result.properties.assemblies[0].mass is None


def test_density_mass_does_not_implicitly_supply_uniform_distribution(box):
    result=build(options(box,density=1000.)).result
    p=result.properties.occurrences[0].properties
    assert p.mass.value==pytest.approx(.006) and p.mass_basis=='volume_times_declared_density'
    assert p.volume_density_calculation.request.target.unit=='kg'
    assert p.local_centre_of_mass is None and p.local_inertia is None
    assert result.properties.assemblies[0].mass.value==pytest.approx(.006)


def test_source_mass_preferred_with_density_alternative_and_consistent_scaled_tensor(box):
    result=build(options(box,mass=3.,density=1000.,uniform=True,gravity=9.8)).result
    p=result.properties.occurrences[0].properties
    assert p.mass.value==3 and p.mass_basis=='source_declared' and p.volume_density_calculation.quantity.value==pytest.approx(.006)
    assert p.discrepancies and p.weight_calculation.quantity.value==pytest.approx(29.4)
    assert tuple(p.local_inertia.matrix[i] for i in (0,4,8))==pytest.approx((.000325,.00025,.000125))
    assert p.local_inertia.unit=='kg*m**2'


def test_sourced_mass_without_distribution_has_no_inferred_com_or_inertia(box):
    result=build(options(box,mass=3.)).result
    p=result.properties.occurrences[0].properties
    assert p.mass.value==3 and p.local_inertia is p.local_centre_of_mass is None
    assert p.weight_calculation is None


def test_source_units_normalized_once_and_original_property_units_retained(tmp_path):
    data=source_prepared(tmp_path,(("definition","mass",Quantity(value=3000.,unit='g',quantity_kind='mass'),'metadata'),
        ("definition","density",Quantity(value=1.,unit='g/cm**3',quantity_kind='density'),'metadata')))
    result=build(data).result
    p=result.properties.occurrences[0].properties
    assert p.mass.value==3 and p.density.value==pytest.approx(1000.)
    assert {e.observation.unit for e in p.evidence}=={'g','g/cm**3'}
    assert result.kernel.definitions[0].volume_mm3==pytest.approx(6000.)
    assert result.properties.source_units and result.properties.source_units[0].evidence


@pytest.mark.parametrize('property_value',[Quantity(value=2.,unit='kg',quantity_kind='mass'),'2 kg'])
def test_source_mass_survives_unavailable_geometry_but_untyped_text_is_not_parsed(tmp_path,property_value):
    result=build(source_prepared(tmp_path,((0,'mass',property_value,'metadata'),),geometry=False)).result
    p=result.properties.occurrences[0].properties
    assert (p.mass.value==2) if isinstance(property_value,Quantity) else p.mass is None
    assert p.local_centre_of_mass is None and result.kernel.definitions[0].volume_mm3 is None


def test_conflicting_source_masses_do_not_get_overwritten_by_density_fallback(tmp_path):
    data=source_prepared(tmp_path,((0,'mass',Quantity(value=2.,unit='kg',quantity_kind='mass'),'metadata'),
        (0,'mass',Quantity(value=3.,unit='kg',quantity_kind='mass'),'metadata'),
        (0,'density',Quantity(value=1000.,unit='kg/m**3',quantity_kind='density'),'metadata')))
    p=build(data).result.properties.occurrences[0].properties
    assert p.mass is None and p.volume_density_calculation.quantity.value==pytest.approx(.006)
    assert any('Conflicting source mass' in i for i in p.issues)


@pytest.mark.parametrize('field',['graphical_annotations','feature_history'])
def test_nonsemantic_mass_annotation_never_becomes_sourced_mass(tmp_path,field):
    p=build(source_prepared(tmp_path,((0,'mass',Quantity(value=2.,unit='kg',quantity_kind='mass'),field),))).result.properties.occurrences[0].properties
    assert p.mass is None and not p.evidence[0].usable


def test_material_name_does_not_supply_default_density(tmp_path):
    p=build(source_prepared(tmp_path,((0,'material','steel','material_assignments'),))).result.properties.occurrences[0].properties
    assert p.material_fact_ids and p.density is p.mass is None


def test_rotated_translated_tensor_and_distinct_oriented_world_envelopes(tmp_path):
    result=build(options(prepared(tmp_path,translations=((40.,50.,60.),),rotated=True),mass=3.,uniform=True)).result
    row=result.properties.occurrences[0]
    assert row.world_centre_of_mass.coordinates_mm==pytest.approx((40,50,60))
    assert tuple(row.world_inertia.matrix[i] for i in (0,4,8))==pytest.approx((.00025,.000325,.000125))
    assert row.oriented_envelope.local_box.size_mm==pytest.approx((10,20,30))
    assert row.world_envelope.size_mm==pytest.approx((20,10,30))
    assert row.world_envelope.basis=='transformed_local_box_conservative'


def test_different_component_masses_use_parallel_axis_aggregation(tmp_path):
    data=options(prepared(tmp_path,translations=((0.,0.,0.),(100.,0.,0.))),mass=(1.,3.),uniform=True,per_occurrence=True)
    result=build(data).result
    rows=result.properties.occurrences
    expected=[sum(r.properties.mass.value*r.world_centre_of_mass.coordinates_mm[j] for r in rows)/4 for j in range(3)]
    aggregate=result.properties.assemblies[0]
    assert aggregate.mass.value==4 and aggregate.centre_of_mass.coordinates_mm==pytest.approx(expected)
    assert aggregate.inertia.matrix[0]==pytest.approx(4*(20**2+30**2)/12*1e-6)
    assert aggregate.inertia.matrix[4]==pytest.approx(4*(10**2+30**2)/12*1e-6+.0075)
    assert len(aggregate.contributors)==2


def test_different_component_densities_need_no_uniform_assembly_density(tmp_path):
    result=build(options(prepared(tmp_path,translations=((0.,0.,0.),(100.,0.,0.))),density=(1000.,2000.),uniform=True,per_occurrence=True)).result
    aggregate=result.properties.assemblies[0]
    assert aggregate.mass.value==pytest.approx(.018) and aggregate.centre_of_mass is not None
    assert set(round(r.properties.mass.value,6) for r in result.properties.occurrences)=={.006,.012}


def test_missing_distribution_prevents_complete_assembly_inertia_not_mass(tmp_path):
    request,fp,mp=options(prepared(tmp_path),mass=2.,uniform=True,per_occurrence=True)
    request=request.validated_replace(distributions=request.distributions[:1])
    aggregate=build((request,fp,mp)).result.properties.assemblies[0]
    assert aggregate.mass.value==4 and aggregate.centre_of_mass is aggregate.inertia is None


def test_parent_leaf_default_keeps_parent_material_uncertainty(tmp_path):
    result=build(options(prepared(tmp_path,nested=True),mass=2.)).result
    aggregate=result.properties.assemblies[0]
    assert len(aggregate.contributors)==1 and len(aggregate.unresolved_ownership)==1
    assert aggregate.known_mass_subtotal_kg==2 and aggregate.mass is None


@pytest.mark.parametrize('role,expected_contributors', [('hierarchy_container_only',1),('inclusive_subassembly',1)])
def test_explicit_hierarchy_ownership_never_counts_parent_and_descendant_together(tmp_path,role,expected_contributors):
    data=prepared(tmp_path,nested=True)
    parent=next(o.occurrence for o in data[1].catalog.result.catalog.occurrences if o.occurrence.child_occurrence_ids)
    ownership=physical.HierarchyOwnership(occurrence_id=parent.occurrence_id,role=role,evidence=(native.source_samples.ref('physical-source'),),statement='Explicit source ownership declaration')
    result=build(options(data,mass=2.,ownership=(ownership,))).result
    aggregate=result.properties.assemblies[0]
    assert len(aggregate.contributors)==expected_contributors and aggregate.mass.value==2
    assert (parent.occurrence_id in aggregate.contributors)==(role=='inclusive_subassembly')
    assert aggregate.covered_by_inclusive_parent if role=='inclusive_subassembly' else aggregate.excluded_containers


def test_overlapping_inclusive_ownership_is_rejected(tmp_path):
    data=prepared(tmp_path,nested=True)
    entries=tuple(physical.HierarchyOwnership(occurrence_id=o.occurrence.occurrence_id,role='inclusive_subassembly',evidence=(native.source_samples.ref('physical-source'),),statement='Overlapping fixture declaration') for o in data[1].catalog.result.catalog.occurrences)
    with pytest.raises(ValueError,match='Overlapping ancestor'): options(data,mass=2.,ownership=entries)


@pytest.mark.parametrize('state',['suppressed','unresolved'])
def test_configuration_states_are_not_silently_aggregated(tmp_path,state):
    aggregate=build(options(prepared(tmp_path,states=('active',state)),mass=2.)).result.properties.assemblies[0]
    assert aggregate.known_mass_subtotal_kg==2
    if state=='suppressed': assert aggregate.mass.value==2 and aggregate.excluded_suppressed
    else: assert aggregate.mass is None and aggregate.unresolved_configuration


@pytest.mark.parametrize('gravity',[0.,9.81,-9.81])
def test_weight_requires_valid_explicit_gravity_magnitude(box,gravity):
    p=build(options(box,mass=2.,gravity=gravity)).result.properties.occurrences[0].properties
    if gravity<0: assert p.weight_calculation is None
    else: assert p.weight_calculation.quantity.value==pytest.approx(2*gravity)


def test_open_geometry_has_dimensions_but_no_volume_derived_mass(tmp_path):
    data=prepared(tmp_path,cq.Workplane().box(10,20,30).faces('>Z').val(),translations=((0.,0.,0.),))
    result=build(options(data,density=1000.,uniform=True)).result
    k=result.kernel.definitions[0]
    assert k.status=='geometry_only' and k.local_bounds and k.volume_mm3 is None
    assert result.properties.occurrences[0].properties.mass is None


def test_unknown_world_geometry_pose_preserves_local_distribution(box):
    request,fp,mp=box
    fp=features.build_part_features(fp.result.request.validated_replace(placements=()),fp.catalog)
    request=request.validated_replace(features=fp.result)
    result=build(options((request,fp,mp),mass=2.,uniform=True)).result
    row=result.properties.occurrences[0]
    assert row.properties.local_centre_of_mass and row.world_centre_of_mass is None
    assert result.properties.assemblies[0].mass.value==2 and result.properties.assemblies[0].inertia is None


def test_budget_preserves_sourced_mass_and_reports_unchecked_geometry(box):
    request,fp,mp=options(box,mass=2.,uniform=True)
    request=request.validated_replace(settings=physical.PropertySettings(max_definitions_evaluated=0))
    result=build((request,fp,mp)).result
    assert result.kernel.definitions[0].status=='budget_exhausted'
    assert result.properties.occurrences[0].properties.mass.value==2
    assert result.properties.occurrences[0].world_inertia is None
