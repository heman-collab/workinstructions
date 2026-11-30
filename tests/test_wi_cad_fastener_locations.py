"""Actual STEP/kernel associations; native semantics are explicitly synthetic fixtures."""
from dataclasses import replace
import json
from pathlib import Path

import pytest
cq = pytest.importorskip("cadquery")
import cad_fastener_locations as locations
import cad_fastener_recognition as identification
import cad_feature_recognition as features
import cad_mating_analysis as mating
import cad_metadata_pmi as metadata
import test_wi_cad_mating_analysis as samples
import test_wi_cad_fastener_recognition as fastener_samples
import test_wi_cad_format_adapters as native


def prepared(tmp_path, shape=None, *, identification_settings=None, mating_scope=None, location_scope=None, **kwargs):
    shape = shape if shape is not None else samples.pin_and_hole()
    kwargs.setdefault("translations", ((0.,0.,0.), (0.,0.,0.)))
    mr, fp, mp = samples.prepared(tmp_path, shape, **kwargs)
    if mating_scope is not None:
        ids = tuple(p.occurrence_id for p in fp.result.request.placements)
        mr = mr.validated_replace(occurrence_ids=tuple(ids[i] for i in mating_scope))
    recognized = identification.identify_fasteners(identification.FastenerRequest(record_id="identify",revision="1",
        features=fp.result,metadata=mp.result,owner_sha256=identification.owner_stamp(),
        settings=identification_settings or identification.FastenerSettings()), fp, mp)
    connections = mating.build_mating_analysis(mr, fp, mp)
    request = locations.LocationRequest(record_id="locations",revision="1",identification=recognized.result,
        mating=connections.result,owner_sha256=locations.owner_stamp())
    if location_scope is not None:
        request = request.validated_replace(occurrence_ids=location_scope)
    return request, recognized, connections


def build(data):
    return locations.locate_fasteners(*data)


def hardware(result):
    return [r for r in result.locations.occurrences if r.identification.candidates]


def pin(result):
    return next(r for r in hardware(result) if any(c.category == "pin" for c in r.identification.candidates))


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return prepared(tmp_path_factory.mktemp("pin-hole"))


@pytest.fixture(scope="module")
def package(sample):
    return build(sample)


def test_real_pin_hole_preserves_mating_evidence_without_engagement(package):
    row = pin(package.result)
    assert row.status == "associated_candidates" and len(row.counterparts) == 1
    association = row.counterparts[0]
    assert any(h.relation == "opposed_coaxial_candidate" for h in association.candidate_holes)
    assert all(h.engagement == "not_established" for h in association.candidate_holes)
    original = {c.as_reference() for c in package.mating.result.mating.geometric_connections}
    assert all(r in original for r in association.geometric_connections)
    assert not association.boundary_contact_connections  # .1mm radial clearance, not contact.
    assert row.contact_stack.ordered_member_ids is row.contact_stack.retained_part_ids is None
    assert row.installed_engagement == "not_established" and row.assembly_direction == row.torque == "not_inferred"
    assert row.coverage.visited_pairs == 1 and row.coverage.pair_status_counts == {"assessed":1}
    assert not package.result.locations.coverage.complete_fastener_association


def test_each_occurrence_retains_identification_and_source_placement(package):
    occurrences = {o.occurrence_id:o for o in package.identification.features.catalog.structure.result.structure.occurrences}
    for row in package.result.locations.occurrences:
        original = occurrences[row.occurrence_id]
        assert row.placement.source_local_pose == original.source_local_transform
        assert row.placement.world_occurrence_pose == original.world_transform
        assert row.identification in package.identification.result.fasteners.occurrences
    unknown = next(r for r in package.result.locations.occurrences if not r.identification.candidates)
    assert unknown.status == "not_identified_as_hardware" and not unknown.counterparts and not unknown.axes


def test_real_axis_coordinates_have_exact_feature_and_frame_ownership(package):
    row = pin(package.result)
    assert len(row.axes) == 1
    axis = row.axes[0]
    definition = next(d for d in package.identification.features.result.features.definitions if d.definition_id == row.identification.definition_id)
    source = next(f for f in definition.features if f.feature_id == axis.feature_id)
    raw = json.loads(source.observations_json)
    assert axis.geometry_local.origin_mm == tuple(raw['axis_origin_mm'])
    assert axis.geometry_local.direction == tuple(raw['axis_direction'])
    assert axis.world.frame_id == row.placement.world_geometry_pose.parent_frame_id
    assert axis.occurrence_local.frame_id == row.placement.geometry_mapping.occurrence_from_geometry.parent_frame_id
    assert axis.face_ids == source.face_ids


def test_fastener_spanning_two_plates_preserves_both_hole_candidates(tmp_path):
    plate = cq.Workplane().box(20,20,4).faces('>Z').workplane().hole(6).val()
    shapes = cq.Compound.makeCompound([plate, plate.translate((0,0,4)), cq.Solid.makeCylinder(2.9,12,cq.Vector(0,0,-3))])
    result = build(prepared(tmp_path, shapes, translations=((0.,0.,0.),)*3)).result
    row = pin(result)
    assert len(row.counterparts) == 2
    assert all(any(h.relation == "opposed_coaxial_candidate" for h in c.candidate_holes) for c in row.counterparts)
    assert len(row.contact_stack.candidate_member_ids) == 3
    assert len(row.contact_stack.contact_edges) == 1  # plate-plate contact, pin clearance.
    assert row.occurrence_id not in row.contact_stack.contact_edges[0].occurrence_ids
    assert row.contact_stack.ordered_member_ids is None
    assert any('Multiple counterpart' in a for a in row.ambiguities)


def test_head_washer_plate_contacts_are_graph_membership_not_confirmed_clamped_stack(tmp_path):
    bolt = fastener_samples.head_shape()
    # Head occupies z=0..4; shank extends downward to -12 in this fixture.
    ring = cq.Workplane().circle(7).circle(3.2).extrude(1).translate((0,0,-1)).val()
    plate = cq.Workplane().box(30,30,4).faces('>Z').workplane().hole(6.4).translate((0,0,-3)).val()
    shapes = cq.Compound.makeCompound([bolt,ring,plate])
    result = build(prepared(tmp_path,shapes,translations=((0.,0.,0.),)*3,settings=samples.policy(radial_clearance_max_mm=0.3))).result
    rows = hardware(result)
    assert len(rows) == 2
    assert any(r.contact_stack.contact_edges for r in rows)
    for row in rows:
        assert row.contact_stack.ordered_member_ids is row.contact_stack.retained_part_ids is None
        assert row.installed_engagement == "not_established"


def test_aligned_hole_beyond_tip_is_not_contact_or_engagement(tmp_path):
    result = build(prepared(tmp_path,samples.pin_and_hole(z=11.),settings=samples.policy(proximity_mm=2.))).result
    row = pin(result)
    assert any(h.relation == "coaxial_alignment_only" for c in row.counterparts for h in c.candidate_holes)
    assert not row.contact_stack.contact_edges
    assert all(not c.boundary_contact_connections for c in row.counterparts)


def test_repeated_fasteners_keep_distinct_world_poses_and_associations(tmp_path):
    shape = cq.Solid.makeCylinder(2,5)
    result = build(prepared(tmp_path,shape,translations=((0.,0.,0.),(0.,0.,5.),(0.,0.,30.)))).result
    rows = hardware(result)
    assert len(rows) == 3 and len({r.occurrence_id for r in rows}) == 3
    by_z = {r.placement.world_occurrence_pose.matrix[11]:r for r in rows}
    assert {c.occurrence_id for c in by_z[0.].counterparts} == {by_z[5.].occurrence_id}
    assert {c.occurrence_id for c in by_z[5.].counterparts} == {by_z[0.].occurrence_id}
    assert not by_z[30.].counterparts
    assert len({r.axes[0].feature_id for r in rows}) == 1  # shared definition, not shared placement.


def test_rotated_and_offset_geometry_is_composed_once(tmp_path):
    shape = cq.Solid.makeCylinder(2,5,cq.Vector(0,0,0),cq.Vector(1,0,0))
    result = build(prepared(tmp_path,shape,translations=((10.,20.,30.),),rotated=True,mapping_shift=(3.,7.,2.))).result
    row = hardware(result)[0]
    assert tuple(row.placement.world_geometry_pose.matrix[i] for i in (3,7,11)) == (3.,23.,32.)
    axis = row.axes[0]
    assert axis.world.direction == pytest.approx((0.,1.,0.))
    assert axis.world.origin_mm == pytest.approx((3.,23.,32.))
    assert axis.occurrence_local.origin_mm == pytest.approx((3.,7.,2.))


def test_nested_occurrence_location_preserves_source_local_and_world_coordinates(tmp_path):
    result = build(prepared(tmp_path,cq.Solid.makeCylinder(2,5),translations=((5.,6.,7.),(0.,0.,5.)),nested=True)).result
    positions = {tuple(r.placement.world_occurrence_pose.matrix[i] for i in (3,7,11)) for r in hardware(result)}
    assert positions == {(5.,6.,7.),(5.,6.,12.)}
    assert any(tuple(r.placement.source_local_pose.matrix[i] for i in (3,7,11)) == (0.,0.,5.) for r in hardware(result))


def test_ring_axes_are_alternatives_not_arbitrary_single_direction(tmp_path):
    result = build(prepared(tmp_path,cq.Workplane().circle(6).circle(3).extrude(2),translations=((0.,0.,0.),))).result
    row = hardware(result)[0]
    assert len(row.axes) == 2
    assert {a.axis_role for a in row.axes} == {'recognized_hole_axis','recognized_external_cylinder_axis'}
    assert any('Multiple feature axes' in a for a in row.ambiguities)


@pytest.mark.parametrize('order',[False,True])
def test_pair_order_preserves_hole_face_and_occurrence_ownership(tmp_path,order):
    shape = samples.pin_and_hole()
    if order: shape = cq.Compound.makeCompound(list(reversed(shape.Solids())))
    package = build(prepared(tmp_path,shape))
    row = pin(package.result)
    definitions = {d.definition_id:d for d in package.identification.features.result.features.definitions}
    occurrences = {o.occurrence_id:o for o in package.identification.features.catalog.structure.result.structure.occurrences}
    for c in row.counterparts:
        other = definitions[occurrences[c.occurrence_id].definition_id]
        for h in c.candidate_holes:
            f = next(f for f in other.features if f.feature_id == h.feature_id)
            assert set(h.matched_face_ids) <= set(f.face_ids)
            assert h.counterpart_occurrence_id != row.occurrence_id


@pytest.mark.parametrize('state',['suppressed','unresolved'])
def test_nonactive_configuration_keeps_pose_but_cannot_associate(tmp_path,state):
    result = build(prepared(tmp_path,cq.Solid.makeCylinder(2,5),states=('active',state))).result
    row = next(r for r in result.locations.occurrences if r.identification.configuration_state == state)
    assert row.status == 'unassessed' and not row.axes and not row.counterparts
    assert row.identification.configuration_state == state


def test_native_only_multi_part_constraint_retains_original_not_pairwise_joint(tmp_path):
    package = build(prepared(tmp_path,cq.Solid.makeCylinder(2,5),translations=((0.,0.,0.),(0.,0.,5.),(0.,0.,10.)),declarations=True,mating_scope=()))
    declaration = package.mating.result.mating.declared_connections[0]
    assert len(declaration.participants) == 3
    for row in hardware(package.result):
        assert row.native_connections == (declaration.as_reference(),)
        assert len(row.counterparts) == 2 and not row.contact_stack.contact_edges
        assert not row.coverage.geometry_in_scope
        assert all(c.declared_connections == (declaration.as_reference(),) and not c.geometric_connections for c in row.counterparts)
    assert not package.result.locations.coverage.unassigned_native_connections


def test_native_suppressed_broken_and_unmapped_participants_remain_visible(tmp_path):
    mr,fp,mp = samples.prepared(tmp_path,cq.Solid.makeCylinder(2,5),declarations=True,participant_kind='definition')
    ev = native.source_samples.ref('native-state')
    details = mating.NativeConstraintDetails(declaration=mp.result.metadata.declared_constraints[0],suppression='suppressed',health='broken',
        evidence=(ev,),statement='Synthetic native state')
    mr = mr.validated_replace(context=samples.supplemental_context(mr,ev),native_details=(details,))
    mpkg = mating.build_mating_analysis(mr,fp,mp)
    fpkg = identification.identify_fasteners(identification.FastenerRequest(record_id='identity',revision='1',features=fp.result,metadata=mp.result,owner_sha256=identification.owner_stamp()),fp,mp)
    request = locations.LocationRequest(record_id='location',revision='1',identification=fpkg.result,mating=mpkg.result,owner_sha256=locations.owner_stamp())
    result = locations.locate_fasteners(request,fpkg,mpkg).result
    row = next(r for r in hardware(result) if r.native_connections)
    assert any('unmapped participants' in a for a in row.ambiguities)
    assert any('suppression/health' in a for a in row.ambiguities)
    assert row.native_connections == (mpkg.result.mating.declared_connections[0].as_reference(),)


@pytest.mark.parametrize('kind',['instance','face','scope'])
def test_mating_unchecked_scope_remains_explicit(tmp_path,kind):
    options = {'settings':samples.policy(max_instance_pairs=0)} if kind=='instance' else {'settings':samples.policy(max_face_pairs=1)} if kind=='face' else {'mating_scope':(0,)}
    result = build(prepared(tmp_path,**options)).result
    row = pin(result)
    assert any('absent associations are not negative' in i for i in row.issues)
    if kind=='instance': assert row.coverage.unvisited_pairs == 1
    if kind=='face': assert row.coverage.unchecked_face_pairs_in_visited_pairs > 0
    if kind=='scope': assert row.coverage.counterparts_outside_mating_scope == 1


def test_location_budget_retains_unassessed_hardware_and_known_poses(sample):
    request,ip,mp = sample
    result = build((request.validated_replace(settings=locations.LocationSettings(max_occurrences_evaluated=0)),ip,mp)).result
    row = pin(result)
    assert row.status == 'unassessed' and row.placement.world_occurrence_pose and not row.axes and not row.counterparts
    assert result.locations.coverage.budget_exhausted


def test_unassessed_identification_geometry_never_authorizes_hardware_association(tmp_path):
    result = build(prepared(tmp_path,identification_settings=identification.FastenerSettings(max_occurrences_evaluated=0))).result
    assert all(r.status=='unassessed' and not r.axes and not r.counterparts for r in result.locations.occurrences)
    assert result.locations.coverage.evaluated_hardware_occurrences == 0


def test_missing_geometry_mapping_keeps_occurrence_placement_and_local_feature_axes(tmp_path):
    mr,fp,mp = samples.prepared(tmp_path,cq.Solid.makeCylinder(2,5))
    fp = features.build_part_features(fp.result.request.validated_replace(placements=()),fp.catalog)
    mr = mr.validated_replace(features=fp.result)
    ip = identification.identify_fasteners(identification.FastenerRequest(record_id='identity',revision='1',features=fp.result,metadata=mp.result,owner_sha256=identification.owner_stamp()),fp,mp)
    mates = mating.build_mating_analysis(mr,fp,mp)
    request = locations.LocationRequest(record_id='location',revision='1',identification=ip.result,mating=mates.result,owner_sha256=locations.owner_stamp())
    result = build((request,ip,mates)).result
    for row in hardware(result):
        assert row.placement.world_occurrence_pose is not None and row.placement.world_geometry_pose is None
        assert row.axes[0].geometry_local and row.axes[0].world is None and row.axes[0].occurrence_local is None
        assert not row.counterparts


def test_explicit_empty_scope_is_empty_not_full_inventory(sample):
    request,ip,mp = sample
    result = build((request.validated_replace(occurrence_ids=()),ip,mp)).result
    assert not result.locations.occurrences and result.locations.coverage.selected_occurrences == 0
    with pytest.raises(ValueError,match='retained by current identification'): request.validated_replace(occurrence_ids=('absent',))


def test_exact_parent_feature_and_metadata_results_required(sample):
    request,ip,mp = sample
    changed = mp.result.request.features.request.validated_replace(record_id='changed')
    changed_features = features.FeatureResult(record_id='changed:features',revision=changed.revision,request=changed,
        executions=mp.result.request.features.executions,features=features._derive(changed,mp.result.request.features.executions))
    mr = mp.result.request.validated_replace(features=changed_features)
    bad = mp.result.validated_replace(request=mr,mating=mating._derive(mr,mp.result.kernel))
    with pytest.raises(ValueError,match='exact same feature'): request.validated_replace(mating=bad)
    changed_metadata = metadata.build_cad_metadata(mp.result.request.metadata.request.validated_replace(record_id='changed-metadata'),mp.features.catalog.structure.source).result
    mr = mp.result.request.validated_replace(metadata=changed_metadata)
    bad = mp.result.validated_replace(request=mr,mating=mating._derive(mr,mp.result.kernel))
    with pytest.raises(ValueError,match='exact same metadata'): request.validated_replace(mating=bad)


def test_reload_replays_current_parents_and_rejects_stale_policy(package,sample):
    request,ip,mp = sample
    assert locations.reload_fastener_locations(package.result.model_dump_json(),request,ip,mp).result == package.result
    with pytest.raises(ValueError,match='Stale location'):
        locations.reload_fastener_locations(package.result.model_dump_json(),request.validated_replace(settings=locations.LocationSettings(max_occurrences_evaluated=1)),ip,mp)


@pytest.mark.parametrize('field',['pose','axis','counterpart','hole','contact','coverage','identity'])
def test_snapshot_tampering_is_rejected(package,field):
    data = package.result.model_dump(mode='json')
    row = next(r for r in data['locations']['occurrences'] if r['identification']['candidates'])
    if field=='pose': row['placement']['world_occurrence_pose']['matrix'][3] += 100
    elif field=='axis': row['axes'][0]['world']['origin_mm'][0] += 1
    elif field=='counterpart': row['counterparts'][0]['occurrence_id'] = row['occurrence_id']
    elif field=='hole': row['counterparts'][0]['candidate_holes'][0]['feature_id'] = 'wrong-feature'
    elif field=='contact': row['contact_stack']['candidate_member_ids'] = []
    elif field=='coverage': row['coverage']['visited_pairs'] = 100
    else: row['record_id'] = 'other'
    with pytest.raises(ValueError,match='Location snapshot'): locations.LocationResult.model_validate(data)


def test_self_consistent_forged_mating_evidence_rejected_at_handoff(sample):
    request,ip,mp = sample
    pair = mp.result.kernel.pairs[0]
    observation = pair.observations[0]
    fake = observation.validated_replace(measurements=(observation.measurements[0].validated_replace(value=999.),*observation.measurements[1:]))
    kernel = mp.result.kernel.validated_replace(pairs=(pair.validated_replace(observations=(fake,*pair.observations[1:])),))
    forged = mp.result.validated_replace(kernel=kernel,mating=mating._derive(mp.result.request,kernel))
    with pytest.raises(ValueError,match='actual current source/kernel'):
        build((request.validated_replace(mating=forged),ip,replace(mp,result=forged)))


def test_tampered_source_bytes_and_owner_code_rejected(sample,monkeypatch):
    request,ip,mp = sample
    source = replace(ip.features.catalog.structure.source,artifacts={'real-step':b'tampered'})
    fp = replace(ip.features,catalog=replace(ip.features.catalog,structure=replace(ip.features.catalog.structure,source=source)))
    with pytest.raises(ValueError): build((request,replace(ip,features=fp),mp))
    monkeypatch.setattr(locations,'owner_stamp',lambda:'0'*64)
    with pytest.raises(ValueError,match='owner code'): build(sample)


def test_record_limit_fails_without_silent_truncation(sample):
    request,ip,mp = sample
    with pytest.raises(ValueError,match='record limit'):
        build((request.validated_replace(settings=locations.LocationSettings(max_records=1)),ip,mp))


@pytest.mark.parametrize('properties,expected',[
    (((0,'fastener_type','screw','metadata'),),'no_association_in_checked_scope'),
    (((0,'nominal_size','M6','metadata'),(0,'nominal_size','M8','metadata')),'not_identified_as_hardware')])
def test_source_only_hardware_and_ambiguous_nonhardware_do_not_get_invented_axes(tmp_path,properties,expected):
    ir,fp,mp = fastener_samples.prepared(tmp_path,properties=properties,geometry=False,count=1)
    recognized = identification.identify_fasteners(ir,fp,mp)
    mates = mating.build_mating_analysis(mating.MatingRequest(record_id='mating',revision='1',features=fp.result,metadata=mp.result,
        engine=mating.engine_stamp(),settings=samples.policy()),fp,mp)
    request = locations.LocationRequest(record_id='locations',revision='1',identification=recognized.result,mating=mates.result,owner_sha256=locations.owner_stamp())
    row = build((request,recognized,mates)).result.locations.occurrences[0]
    assert row.status == expected and not row.axes and not row.counterparts
    assert row.placement.world_occurrence_pose is not None and row.placement.world_geometry_pose is None
    if expected=='not_identified_as_hardware': assert row.identification.status=='ambiguous' and not row.identification.candidates


def test_schema_index_and_unavailable_example():
    import cad_part_catalog as catalog
    import cad_assembly_structure as structure
    import cad_format_adapters as adapters
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root/'docs/FASTENER_LOCATIONS_AND_ASSOCIATIONS_INDEX.json').read_text(encoding='utf-8'))
    for item in index['schemas']:
        assert json.loads((root/item['path']).read_text(encoding='utf-8')) == getattr(locations,item['class_name']).model_json_schema()
    example = index['examples'][0]
    request = locations.LocationRequest.model_validate_json((root/example['path']).read_text(encoding='utf-8'))
    ir,mr = request.identification.request,request.mating.request
    cr = ir.features.request.catalog.request
    ar = cr.structure.request.adapter
    source = adapters.reload_adapted_package(ar.model_dump_json(),ar.request,{'model':(root/example['original']).read_bytes()},{})
    structured = structure.reload_assembly_structure(cr.structure.model_dump_json(),cr.structure.request,source)
    cp = catalog.build_part_catalog(cr,structured)
    fp = features.build_part_features(ir.features.request.validated_replace(catalog=cp.result,engine=features.engine_stamp()),cp)
    mp = metadata.build_cad_metadata(ir.metadata.request,source)
    recognized = identification.identify_fasteners(ir.validated_replace(features=fp.result,metadata=mp.result,owner_sha256=identification.owner_stamp()),fp,mp)
    mates = mating.build_mating_analysis(mr.validated_replace(features=fp.result,metadata=mp.result,engine=mating.engine_stamp()),fp,mp)
    request = request.validated_replace(identification=recognized.result,mating=mates.result,owner_sha256=locations.owner_stamp())
    result = build((request,recognized,mates)).result
    assert not result.locations.occurrences and not result.locations.coverage.complete_fastener_association
    assert result.locations.coverage.identification.metadata_coverage.status=='unavailable'
