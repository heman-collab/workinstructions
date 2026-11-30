"""Real STEP/kernel mating checks; native declarations/semantics use explicit fixtures."""
from dataclasses import replace
import json
from pathlib import Path

import pytest
cq = pytest.importorskip("cadquery")

import cad_mating_analysis as mating
import cad_feature_recognition as features
import cad_metadata_pmi as metadata
import cad_format_adapters as adapters
import cad_assembly_structure as structure
import cad_part_catalog as catalog
import test_wi_cad_feature_recognition as feature_samples
import test_wi_cad_format_adapters as native
import test_wi_cad_assembly_structure as tree
from work_instruction.assembly_contracts import Quantity


def policy(**changes):
    return mating.MatingSettings(contact_tolerance_mm=0.001,proximity_mm=0.5,angular_tolerance_deg=0.1,
        axis_tolerance_mm=0.001,radial_clearance_max_mm=0.2,penetration_volume_tolerance_mm3=0.000001,
        minimum_overlap_mm=0.01,max_instance_pairs=100,max_face_pairs=10000).validated_replace(**changes)


def prepared(tmp_path, shape=None, translations=((0.,0.,0.),(0.,0.,10.)), *, settings=None, states=None, mapping_shift=(0.,0.,0.), rotated=False, declarations=False, nested=False, participant_kind="occurrence", direct=False):
    shape = shape if shape is not None else cq.Workplane().box(10,10,10)
    fr, parent, actual = feature_samples.prepared(tmp_path,shape,translations=translations,states=states,
        geometry_shift=mapping_shift,rotated=rotated,direct=direct)
    if declarations or nested:
        source = parent.structure.source
        report = source.result.semantics
        entities = list(report.entities)
        mate_entity = entities[0].validated_replace(entity_id="mate",kind="mate")
        occ = sorted((e for e in entities if e.kind == "occurrence"),key=lambda e:e.entity_id)
        participants = tuple(occ) if participant_kind=="occurrence" else (entities[0],occ[-1])
        mate = adapters.DeclaredMate(subject=mate_entity,participants=participants,mate_type="declared-fixed",
            source_statement="Synthetic native declaration; actual CAD geometry does not prove this joint")
        instances = report.instances
        if nested:
            first,second = instances
            second=second.validated_replace(parent=first.occurrence,instance_path=(*first.instance_path,*second.instance_path),
                local_transform=second.local_transform.validated_replace(parent_frame_id=first.local_transform.child_frame_id))
            instances=(first,second)
        report = report.validated_replace(entities=(*entities,mate_entity) if declarations else tuple(entities),mates=(mate,) if declarations else (),instances=instances,
            fields=tree.field_status(report,declared_mates="recognized" if declarations else "not_present"))
        geo = source.result.geometry.validated_replace(semantics=report.as_reference())
        result = adapters._result(source.result.request,source.result.selection,report,geo)
        source = replace(source,result=result)
        sr = parent.structure.result.request.validated_replace(adapter=result)
        structured = structure.build_assembly_structure(sr,source)
        cr = parent.result.request
        dependencies = tuple(structured.result.as_reference() if r.record_id==cr.structure.record_id else r for r in cr.current_context.dependencies)
        cr = cr.validated_replace(structure=structured.result,current_context=cr.current_context.validated_replace(dependencies=dependencies))
        parent = catalog.build_part_catalog(cr,structured)
        fr = fr.validated_replace(catalog=parent.result)
    feature_package = features.build_part_features(fr,parent)
    mr = metadata.MetadataRequest(record_id="metadata",revision="1",adapter=parent.structure.source.result)
    properties = metadata.build_cad_metadata(mr,parent.structure.source)
    request = mating.MatingRequest(record_id="mating",revision="1",features=feature_package.result,metadata=properties.result,
        engine=mating.engine_stamp(),settings=settings or policy())
    return request,feature_package,properties


def build(sample):
    return mating.build_mating_analysis(*sample)


def kinds(result):
    return {kind for connection in result.mating.geometric_connections for kind in connection.observation.relations}


@pytest.fixture
def sample(tmp_path):
    return prepared(tmp_path)


def test_touching_planes_create_scoped_candidates_not_joints(sample):
    request,fp,mp = sample
    result = build(sample).result
    assert "opposed_planar_candidate" in kinds(result)
    assert {"parallel_planes","perpendicular_planes","coincident_supporting_planes","plane_offset","plane_angular"} <= kinds(result)
    assert result.mating.coverage.visited_instance_pairs==1 and result.mating.coverage.evaluated_face_pairs==36
    for connection in result.mating.geometric_connections:
        assert connection.request == request.as_reference() and connection.feature_result == fp.result.as_reference()
        assert connection.authority=="geometric_candidate_only" and connection.motion=="unknown_not_inferred"
        assert connection.joint_type=="not_established" and len(connection.world_geometry_poses)==2
    assert not result.mating.coverage.complete_mate_recovery


def test_separated_planes_retain_offsets_without_contact(tmp_path):
    result = build(prepared(tmp_path,translations=((0.,0.,0.),(0.,0.,10.2)))).result
    assert "plane_offset" in kinds(result) and "opposed_planar_candidate" not in kinds(result)
    assert all("boundary_proximity" not in c.observation.relations for c in result.mating.geometric_connections)
    offsets = [m.value for c in result.mating.geometric_connections for m in c.observation.measurements if m.path=="supporting_plane_offset"]
    assert any(v==pytest.approx(0.2) for v in offsets)


def test_intersecting_solids_are_unresolved_not_mates(tmp_path):
    result = build(prepared(tmp_path,translations=((0.,0.,0.),(0.,0.,9.)))).result
    assert result.kernel.pairs[0].status=="intersecting" and result.kernel.pairs[0].intersection_volume_mm3==pytest.approx(100)
    assert not result.mating.geometric_connections
    assert result.mating.coverage.unvisited_face_pairs_in_visited_instances==36


def test_far_pair_is_screened_not_exhaustively_analyzed(tmp_path):
    result = build(prepared(tmp_path,translations=((0.,0.,0.),(0.,0.,30.)))).result
    assert result.kernel.pairs[0].status=="screened_out" and not result.mating.geometric_connections
    assert result.mating.coverage.evaluated_face_pairs==0 and result.mating.coverage.unvisited_face_pairs_in_visited_instances==36
    assert not result.mating.coverage.budget_exhausted


def pin_and_hole(radius=2.9,offset=0.,angle=0.,z=-5.):
    body = cq.Workplane().box(20,20,20).faces(">Z").workplane().hole(6).val()
    pin = cq.Solid.makeCylinder(radius,10,cq.Vector(offset,0,z))
    if angle:
        pin=pin.rotate((0,0,0),(0,1,0),angle)
    return cq.Compound.makeCompound([body,pin])


def test_pin_hole_uses_actual_cylinders_and_clearance(tmp_path):
    result = build(prepared(tmp_path,pin_and_hole(),translations=((0.,0.,0.),(0.,0.,0.)))).result
    records=[c for c in result.mating.geometric_connections if "opposed_coaxial_candidate" in c.observation.relations]
    assert len(records)==1
    values={d.path:d.value for d in records[0].observation.measurements}
    assert values["radial_clearance"]==pytest.approx(0.1) and values["axial_interval_overlap"]==pytest.approx(10.)
    assert records[0].supporting_feature_ids


@pytest.mark.parametrize("options,settings", [({"offset":0.05},{}),({"radius":2.5},{"proximity_mm":1.}),
    ({"radius":1.,"angle":5.},{"proximity_mm":3.,"radial_clearance_max_mm":3.}),({"z":11.},{"proximity_mm":2.})])
def test_nonqualifying_pin_hole_does_not_invent_coaxial_interface(tmp_path,options,settings):
    result=build(prepared(tmp_path,pin_and_hole(**options),translations=((0.,0.,0.),(0.,0.,0.)),settings=policy(**settings))).result
    assert "opposed_coaxial_candidate" not in kinds(result)


def test_plane_cylinder_tangency_has_bounded_distance_evidence(tmp_path):
    box=cq.Workplane().box(10,10,10).val()
    cylinder=cq.Solid.makeCylinder(2,10,cq.Vector(7,0,-5))
    result=build(prepared(tmp_path,cq.Compound.makeCompound([box,cylinder]),translations=((0.,0.,0.),(0.,0.,0.)))).result
    tangent=[c for c in result.mating.geometric_connections if "plane_cylinder_tangent_candidate" in c.observation.relations]
    assert tangent
    for record in tangent:
        values={m.path:m.value for m in record.observation.measurements}
        assert values["surface_distance"]<=0.001 and values["axis_to_plane_angle"]<=0.1
        assert values["axis_origin_to_plane_distance"]==pytest.approx(values["cylinder_radius"])


def test_separated_plane_cylinder_is_not_tangent_contact(tmp_path):
    shapes=cq.Compound.makeCompound([cq.Workplane().box(10,10,10).val(),cq.Solid.makeCylinder(2,10,cq.Vector(7.2,0,-5))])
    result=build(prepared(tmp_path,shapes,translations=((0.,0.,0.),(0.,0.,0.)))).result
    assert "plane_cylinder_tangent_candidate" not in kinds(result) and "axis_plane_angular" in kinds(result)


def test_nonorthogonal_plane_angle_is_reported(tmp_path):
    a=cq.Workplane().box(10,10,10).val()
    b=a.rotate((0,0,0),(0,0,1),30).translate((0,0,10))
    result=build(prepared(tmp_path,cq.Compound.makeCompound([a,b]),translations=((0.,0.,0.),(0.,0.,0.)))).result
    angles=[m.value for c in result.mating.geometric_connections for m in c.observation.measurements if m.path=="supporting_plane_acute_angle"]
    assert any(v==pytest.approx(30.) for v in angles)


def test_unsupported_curved_contact_is_preserved(tmp_path):
    shapes=cq.Compound.makeCompound([cq.Workplane().box(10,10,10).val(),cq.Solid.makeSphere(2,cq.Vector(7,0,0))])
    result=build(prepared(tmp_path,shapes,translations=((0.,0.,0.),(0.,0.,0.)))).result
    assert result.kernel.pairs[0].status=="partial"
    assert any(c.observation.analytic_status=="unsupported" for c in result.mating.geometric_connections)
    assert "plane_cylinder_tangent_candidate" not in kinds(result)


@pytest.mark.parametrize("state",["suppressed","unresolved"])
def test_nonactive_occurrence_is_preserved_without_geometry_claim(tmp_path,state):
    result=build(prepared(tmp_path,states=("active",state))).result
    assert result.kernel.pairs[0].status=="unavailable" and not result.mating.geometric_connections
    assert any(load.status==("suppressed" if state=="suppressed" else "configuration_unresolved") for load in result.kernel.loads)


def test_open_surface_is_not_promoted_to_solid_mating(tmp_path):
    shape=cq.Workplane().box(10,10,10).faces(">Z").val()
    result=build(prepared(tmp_path,shape)).result
    assert all(load.status=="non_solid" for load in result.kernel.loads)
    assert not result.mating.geometric_connections


def test_repeated_definitions_import_and_verify_once(tmp_path,monkeypatch):
    data=prepared(tmp_path,translations=((0.,0.,0.),(0.,0.,10.),(0.,0.,20.)))
    calls=[]
    original=mating._read_step_shapes
    def counted(content):
        calls.append(len(content));return original(content)
    monkeypatch.setattr(mating,"_read_step_shapes",counted)
    result=build(data).result
    assert len(calls)==1 and result.kernel.input_imports==1 and result.kernel.definition_registries_checked==1
    assert result.mating.coverage.total_instance_pairs==3


def test_rotated_geometry_mapping_is_applied_once(tmp_path):
    result=build(prepared(tmp_path,translations=((0.,0.,0.),(0.,0.,10.)),mapping_shift=(3.,7.,2.),rotated=True)).result
    assert "opposed_planar_candidate" in kinds(result)
    positions=[tuple(l.world_geometry_pose.matrix[i] for i in (3,7,11)) for l in result.kernel.loads]
    assert set(positions)=={(-7.,3.,2.),(-7.,3.,12.)}


@pytest.mark.parametrize("limit",[0,1])
def test_face_budget_marks_partial_pair_and_remaining_work(tmp_path,limit):
    result=build(prepared(tmp_path,settings=policy(max_face_pairs=limit))).result
    pair=result.kernel.pairs[0]
    assert pair.status=="partial" and pair.evaluated_face_pairs==limit
    assert result.mating.coverage.unvisited_face_pairs_in_visited_instances==36-limit
    assert result.mating.coverage.budget_exhausted


def test_instance_budget_retains_total_and_unvisited_scope(tmp_path):
    result=build(prepared(tmp_path,translations=((0.,0.,0.),(0.,0.,10.),(0.,0.,20.)),settings=policy(max_instance_pairs=1))).result
    assert result.mating.coverage.total_instance_pairs==3 and result.mating.coverage.visited_instance_pairs==1
    assert result.mating.coverage.unvisited_instance_pairs==2 and result.mating.coverage.budget_exhausted


def test_kernel_failure_keeps_checked_work_and_issue(sample,monkeypatch):
    def fail(*args):raise RuntimeError("controlled distance failure")
    monkeypatch.setattr(mating,"_observe",fail)
    result=build(sample).result
    assert result.kernel.pairs[0].status=="failed"
    assert "controlled distance failure" in result.kernel.pairs[0].issues[0]
    assert result.mating.coverage.partial_instance_pairs==1


def test_live_definition_registry_drift_is_not_attached_by_similarity(sample,monkeypatch):
    original=mating._read_step_shapes
    def changed(content):
        shapes=original(content)
        return {identity:cq.Workplane().box(11,10,10).val() for identity in shapes}
    monkeypatch.setattr(mating,"_read_step_shapes",changed)
    result=build(sample).result
    assert all(load.status=="failed" for load in result.kernel.loads)
    assert not result.mating.geometric_connections


def test_native_declarations_remain_distinct_and_unknown_state_is_not_guessed(tmp_path):
    data=prepared(tmp_path,declarations=True)
    result=build(data).result
    declared=result.mating.declared_connections[0]
    assert declared.original==data[2].result.metadata.declared_constraints[0]
    assert declared.suppression==declared.health=="unknown" and declared.details is None
    assert len(declared.participants)==2 and all(p.basis=="exact_source_occurrence" for p in declared.participants)
    assert result.mating.geometric_connections and all(c.motion=="unknown_not_inferred" for c in result.mating.geometric_connections)


def supplemental_context(request,*references):
    context=request.features.request.catalog.request.current_context
    return context.validated_replace(dependencies=(*context.dependencies,request.features.as_reference(),request.metadata.as_reference(),*references))


def test_native_suppression_broken_status_and_motion_require_current_evidence(tmp_path):
    request,fp,mp=prepared(tmp_path,declarations=True)
    declaration=mp.result.metadata.declared_constraints[0]
    evidence=native.source_samples.ref("native-state-and-motion")
    detail=mating.NativeConstraintDetails(declaration=declaration,suppression="suppressed",health="broken",
        allowed_motion=("Source-declared translation along native datum A",),restricted_motion=("Source-declared rotation about datum A",),
        quantities=(mating.NativeQuantity(name="source_offset",quantity=Quantity(value=2.,unit="mm",quantity_kind="length")),),
        evidence=(evidence,),statement="Synthetic additional source fields, not inferred from geometry")
    request=request.validated_replace(context=supplemental_context(request,evidence),native_details=(detail,))
    result=build((request,fp,mp)).result
    native_result=result.mating.declared_connections[0]
    assert native_result.details==detail and native_result.suppression=="suppressed" and native_result.health=="broken"
    assert result.mating.geometric_connections  # Native and geometric evidence retained without choosing a winner.
    with pytest.raises(ValueError,match="stale supplemental"):
        request.validated_replace(native_details=(detail.validated_replace(evidence=(native.source_samples.ref("absent"),)),))


def test_multi_part_declaration_is_not_split_into_pair_constraints(tmp_path):
    result=build(prepared(tmp_path,translations=((0.,0.,0.),(0.,0.,10.),(0.,0.,20.)),declarations=True)).result
    assert len(result.mating.declared_connections)==1 and len(result.mating.declared_connections[0].participants)==3


def test_native_mapping_cannot_select_a_different_occurrence(tmp_path):
    request,fp,mp=prepared(tmp_path,declarations=True)
    mate=mp.result.metadata.declared_constraints[0]
    occurrence=next(o.occurrence for o in fp.catalog.result.catalog.occurrences if o.occurrence.source==mate.participants[1])
    evidence=native.source_samples.ref("mapping")
    binding=mating.NativeParticipantBinding(declaration=mate.subject,participant=mate.participants[0],occurrence_id=occurrence.occurrence_id,evidence=(evidence,))
    with pytest.raises(ValueError,match="another physical occurrence"):
        request.validated_replace(context=supplemental_context(request,evidence),participant_bindings=(binding,))


def test_current_native_face_mapping_is_scoped_to_its_occurrence(tmp_path):
    request,fp,mp=prepared(tmp_path,declarations=True)
    mate=mp.result.metadata.declared_constraints[0]
    occurrence=next(o.occurrence for o in fp.catalog.result.catalog.occurrences if o.occurrence.source==mate.participants[0])
    face=json.loads(fp.result.features.definitions[0].geometry_json)["faces"][0]["id"]
    evidence=native.source_samples.ref("native-face-map")
    binding=mating.NativeParticipantBinding(declaration=mate.subject,participant=mate.participants[0],occurrence_id=occurrence.occurrence_id,
        face_ids=(face,),evidence=(evidence,))
    request=request.validated_replace(context=supplemental_context(request,evidence),participant_bindings=(binding,))
    assert build((request,fp,mp)).result.mating.declared_connections[0].participants[0].face_ids==(face,)
    with pytest.raises(ValueError,match="absent converted"):
        request.validated_replace(participant_bindings=(binding.validated_replace(face_ids=("wrong-face",)),))


def test_snapshot_reload_rechecks_actual_current_kernel(sample):
    package=build(sample)
    assert mating.reload_mating_analysis(package.result.model_dump_json(),*sample).result==package.result
    changed=sample[0].validated_replace(settings=policy(proximity_mm=1.))
    with pytest.raises(ValueError,match="Stale"):
        mating.reload_mating_analysis(package.result.model_dump_json(),changed,*sample[1:])


@pytest.mark.parametrize("field",["occurrence","face","coverage"])
def test_derived_snapshot_tampering_rejected(sample,field):
    result=build(sample).result
    data=result.model_dump(mode="json")
    if field=="occurrence":data["mating"]["geometric_connections"][0]["occurrence_ids"][0]="other"
    elif field=="face":data["mating"]["geometric_connections"][0]["face_ids"][0]="other"
    else:data["mating"]["coverage"]["evaluated_face_pairs"]=999
    with pytest.raises(ValueError):mating.MatingResult.model_validate(data)


def test_self_consistent_forged_measurement_fails_public_handoff(sample):
    result=build(sample).result
    pair=result.kernel.pairs[0]
    observation=pair.observations[0]
    fake=observation.validated_replace(measurements=(observation.measurements[0].validated_replace(value=999.),*observation.measurements[1:]))
    kernel=result.kernel.validated_replace(pairs=(pair.validated_replace(observations=(fake,*pair.observations[1:])),))
    forged=result.validated_replace(kernel=kernel,mating=mating._derive(result.request,kernel))
    with pytest.raises(ValueError,match="actual current source/kernel"):
        mating.reload_mating_analysis(forged.model_dump_json(),*sample)


def test_changed_source_bytes_rejected_before_mating(sample):
    request,fp,mp=sample
    source=replace(fp.catalog.structure.source,artifacts={"real-step":b"tampered"})
    fp=replace(fp,catalog=replace(fp.catalog,structure=replace(fp.catalog.structure,source=source)))
    with pytest.raises(ValueError):mating.build_mating_analysis(request,fp,mp)


def test_explicit_empty_scope_preserves_metadata_without_inference(tmp_path):
    request,fp,mp=prepared(tmp_path,declarations=True)
    result=build((request.validated_replace(occurrence_ids=()),fp,mp)).result
    assert not result.kernel.loads and not result.mating.geometric_connections
    assert len(result.mating.declared_connections)==1 and result.mating.coverage.total_instance_pairs==0


def test_nested_native_placement_uses_current_world_pose_once(tmp_path):
    result=build(prepared(tmp_path,translations=((5.,6.,7.),(0.,0.,10.)),nested=True)).result
    assert "opposed_planar_candidate" in kinds(result)
    positions={tuple(l.world_geometry_pose.matrix[i] for i in (3,7,11)) for l in result.kernel.loads}
    assert positions=={(5.,6.,7.),(5.,6.,17.)}


def test_definition_participant_requires_explicit_occurrence_mapping(tmp_path):
    request,fp,mp=prepared(tmp_path,declarations=True,participant_kind="definition")
    result=build((request,fp,mp)).result
    assert result.mating.declared_connections[0].participants[0].occurrence_id is None
    mate=mp.result.metadata.declared_constraints[0]
    occurrence=next(o.occurrence for o in fp.catalog.result.catalog.occurrences if o.occurrence.source.entity_id=="copy-0")
    evidence=native.source_samples.ref("exact-native-definition-occurrence")
    binding=mating.NativeParticipantBinding(declaration=mate.subject,participant=mate.participants[0],occurrence_id=occurrence.occurrence_id,evidence=(evidence,))
    request=request.validated_replace(context=supplemental_context(request,evidence),participant_bindings=(binding,))
    assert build((request,fp,mp)).result.mating.declared_connections[0].participants[0].occurrence_id==occurrence.occurrence_id


def test_missing_geometry_frame_binding_stays_unavailable(sample):
    request,fp,mp=sample
    changed=fp.result.request.validated_replace(placements=())
    fp=features.build_part_features(changed,fp.catalog)
    request=request.validated_replace(features=fp.result)
    result=build((request,fp,mp)).result
    assert all(l.status=="unavailable" for l in result.kernel.loads) and not result.mating.geometric_connections


def test_original_step_materialization_uses_verified_original_bytes(tmp_path):
    data=prepared(tmp_path,direct=True)
    assert data[1].result.request.catalog.request.interpreter_reports[0].input_artifact is None
    result=build(data).result
    assert all(l.status=="loaded_solid" for l in result.kernel.loads)
    assert "opposed_planar_candidate" in kinds(result)


def test_schema_index_and_unavailable_example():
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/MATING_SURFACES_AND_CONSTRAINTS_INDEX.json').read_text(encoding='utf-8'))
    for item in index['schemas']:
        assert json.loads((root/item['path']).read_text(encoding='utf-8'))==getattr(mating,item['class_name']).model_json_schema()
    example=index['examples'][0]
    request=mating.MatingRequest.model_validate_json((root/example['path']).read_text(encoding='utf-8'))
    cr=request.features.request.catalog.request
    ar=cr.structure.request.adapter
    source=adapters.reload_adapted_package(ar.model_dump_json(),ar.request,{'model':(root/example['original']).read_bytes()},{})
    structured=structure.reload_assembly_structure(cr.structure.model_dump_json(),cr.structure.request,source)
    parent=catalog.build_part_catalog(cr,structured)
    fr=request.features.request.validated_replace(catalog=parent.result,engine=features.engine_stamp())
    fp=features.build_part_features(fr,parent)
    mp=metadata.build_cad_metadata(request.metadata.request,source)
    request=request.validated_replace(features=fp.result,metadata=mp.result,engine=mating.engine_stamp())
    result=build((request,fp,mp)).result
    assert result.mating.metadata_coverage.status=='unavailable'
    assert result.mating.coverage.total_instance_pairs==0 and not result.mating.coverage.complete_mate_recovery
