import cadquery as cq
import pytest

from universal_cad_interpreter import interpret_geometry, interpret_cad


def holes(shape):
    result = interpret_geometry(shape.val() if isinstance(shape, cq.Workplane) else shape)
    assert result['interpretation_status'] != 'failed', result
    return result['hole_features']


def test_through_hole():
    features = holes(cq.Workplane().box(20,20,10).faces('>Z').workplane().hole(4))
    assert len(features) == 1
    assert features[0]['classification'] == 'through'
    assert features[0]['depth_mm'] == pytest.approx(10)


def test_flat_blind_hole():
    features = holes(cq.Workplane().box(20,20,10).faces('>Z').workplane().hole(4, 6))
    assert features[0]['classification'] == 'blind'
    assert features[0]['depth_mm'] == pytest.approx(6)


def test_conical_blind_hole():
    block = cq.Workplane().box(20,20,12).val()
    cutter = cq.Solid.makeCylinder(2,4,cq.Vector(0,0,2)).fuse(
        cq.Solid.makeCone(0,2,2,cq.Vector(0,0,0)))
    features = holes(block.cut(cutter))
    assert features[0]['classification'] == 'blind', features
    assert features[0]['depth_mm'] == pytest.approx(6)
    assert any(e['type'] == 'conical_bottom' for e in features[0]['ends'])


def test_separate_holes_not_combined():
    features = holes(cq.Workplane().box(30,20,10).faces('>Z').workplane().pushPoints([(-6,0),(6,0)]).hole(4))
    assert len(features) == 2
    assert all(h['classification'] == 'through' for h in features)
    assert features[0]['id'] != features[1]['id']


def test_opposite_coaxial_blind_holes_not_combined():
    block = cq.Workplane().box(20,20,20).val()
    top = cq.Solid.makeCylinder(2,5,cq.Vector(0,0,5))
    bottom = cq.Solid.makeCylinder(2,5,cq.Vector(0,0,-10))
    features = holes(block.cut(top).cut(bottom))
    assert len(features) == 2
    assert all(h['classification'] == 'blind' for h in features)


def test_counterbore_is_one_through_feature():
    features = holes(cq.Workplane().box(20,20,10).faces('>Z').workplane().cboreHole(4,8,3))
    assert len(features) == 1, features
    assert features[0]['classification'] == 'through', features
    assert features[0]['profile_type'] == 'counterbore'
    entrance=features[0]['entrance_features'][0]
    assert entrance['diameter_mm'] == pytest.approx(8)
    assert entrance['axial_depth_mm'] == pytest.approx(3)


def test_intersecting_holes_unresolved():
    block = cq.Workplane().box(20,20,20).val()
    a = cq.Solid.makeCylinder(3,20,cq.Vector(0,0,-10))
    b = cq.Solid.makeCylinder(3,20,cq.Vector(-10,0,0),cq.Vector(1,0,0))
    features = holes(block.cut(a).cut(b))
    assert features and all(h['classification'] == 'unresolved' for h in features)


def test_partial_open_slot_unresolved():
    block = cq.Workplane().box(20,20,10).val()
    features = holes(block.cut(cq.Solid.makeCylinder(3,10,cq.Vector(10,0,-5))))
    assert features[0]['classification'] == 'unresolved'


def test_rotation_and_step_roundtrip(tmp_path):
    shape = cq.Workplane().box(20,20,10).faces('>Z').workplane().hole(4,6)
    shape = shape.rotate((0,0,0),(1,1,0),37).translate((40,-20,70))
    path = tmp_path/'rotated.step'
    cq.exporters.export(shape,str(path))
    result = interpret_cad(path)
    feature = result['parts'][0]['geometry']['hole_features'][0]
    assert feature['classification'] == 'blind'
    assert feature['depth_mm'] == pytest.approx(6)


def test_tube_bore_is_geometry_not_drilling():
    features = holes(cq.Workplane().circle(6).circle(4).extrude(20))
    assert features[0]['classification'] == 'through'
    assert features[0]['manufacturing_process'] is None


def test_enclosed_void_unresolved():
    block = cq.Workplane().box(20,20,20).val()
    features = holes(block.cut(cq.Solid.makeCylinder(2,5,cq.Vector(0,0,-2))))
    assert features[0]['classification'] == 'unresolved'
    assert 'Enclosed' in features[0]['reason']


def test_two_cylindrical_faces_form_one_hole():
    block = cq.Workplane().box(20,20,10).val()
    a = cq.Solid.makeCylinder(2,5,cq.Vector(0,0,-5))
    b = cq.Solid.makeCylinder(2,5,cq.Vector(0,0,0))
    features = holes(block.cut(a).cut(b))
    assert len(features) == 1
    assert len(features[0]['face_ids']) == 2
    assert features[0]['classification'] == 'through'
    assert features[0]['depth_mm'] == pytest.approx(10)


def test_distinct_solids_keep_distinct_holes():
    part = cq.Workplane().box(20,20,10).faces('>Z').workplane().hole(4).val()
    features = holes(cq.Compound.makeCompound([part,part.translate((0,0,20))]))
    assert len(features) == 2
    assert all(f['classification'] == 'through' for f in features)


def test_countersink_not_mislabeled_blind():
    features = holes(cq.Workplane().box(20,20,10).faces('>Z').workplane().cskHole(4,8,82))
    assert features[0]['classification'] == 'through', features
    assert features[0]['profile_type'] == 'countersink'
    assert features[0]['entrance_features'][0]['included_angle_degrees'] == pytest.approx(82)


def test_open_cylindrical_face_not_confirmed():
    solid = cq.Workplane().box(20,20,10).faces('>Z').workplane().hole(4).val()
    face = next(f for f in solid.Faces() if f.geomType() == 'CYLINDER')
    features = holes(face)
    assert features[0]['classification'] == 'unresolved'
    assert 'No unique owning solid' in features[0]['reason']


def test_blind_counterbore():
    features=holes(cq.Workplane().box(20,20,15).faces('>Z').workplane().cboreHole(4,8,3,depth=9))
    f=features[0]
    assert f['classification']=='blind',features
    assert f['profile_type']=='counterbore'
    assert f['depth_mm']==pytest.approx(9)


def test_blind_countersink():
    f=holes(cq.Workplane().box(20,20,15).faces('>Z').workplane().cskHole(4,8,90,depth=9))[0]
    assert f['classification']=='blind',f
    assert f['profile_type']=='countersink'
    assert f['depth_mm']==pytest.approx(9)


def test_three_diameter_stepped_hole():
    block=cq.Workplane().box(30,30,20).val()
    for radius,z,height in [(2,-10,20),(4,0,10),(6,5,5)]:
        block=block.cut(cq.Solid.makeCylinder(radius,height,cq.Vector(0,0,z)))
    features=holes(block)
    assert len(features)==1
    assert features[0]['classification']=='through',features
    assert features[0]['profile_type']=='stepped'
    assert features[0]['diameters_mm']==pytest.approx([4,8,12])
    assert len(features[0]['segments'])==3


def test_rotated_counterbore_roundtrip(tmp_path):
    shape=cq.Workplane().box(20,20,15).faces('>Z').workplane().cboreHole(4,8,3)
    path=tmp_path/'counterbore.step'
    cq.exporters.export(shape.rotate((0,0,0),(1,2,3),43).translate((70,-30,12)),str(path))
    f=interpret_cad(path)['parts'][0]['geometry']['hole_features'][0]
    assert f['classification']=='through',f
    assert f['profile_type']=='counterbore'
    assert f['entrance_features'][0]['axial_depth_mm']==pytest.approx(3)


def test_intersected_counterbore_unresolved():
    block=cq.Workplane().box(20,20,15).faces('>Z').workplane().cboreHole(4,8,4).val()
    block=block.cut(cq.Solid.makeCylinder(2,20,cq.Vector(-10,0,5),cq.Vector(1,0,0)))
    features=holes(block)
    assert features and all(f['classification']=='unresolved' for f in features),features


def test_off_axis_step_unresolved():
    block=cq.Workplane().box(20,20,10).val()
    block=block.cut(cq.Solid.makeCylinder(2,10,cq.Vector(0,0,-5)))
    block=block.cut(cq.Solid.makeCylinder(4,3,cq.Vector(1,0,2)))
    assert all(f['classification']=='unresolved' for f in holes(block))


def test_counterbore_with_conical_blind_bottom():
    block=cq.Workplane().box(20,20,20).val()
    cutter=cq.Solid.makeCylinder(4,3,cq.Vector(0,0,7)).fuse(
        cq.Solid.makeCylinder(2,7,cq.Vector(0,0,0)),cq.Solid.makeCone(0,2,2,cq.Vector(0,0,-2)))
    f=holes(block.cut(cutter))[0]
    assert f['classification']=='blind',f
    assert f['profile_type']=='counterbore'
    assert f['depth_mm']==pytest.approx(12)


def test_double_ended_counterbore():
    block=cq.Workplane().box(20,20,20).val()
    for radius,z,height in [(2,-10,20),(4,7,3),(4,-10,3)]:
        block=block.cut(cq.Solid.makeCylinder(radius,height,cq.Vector(0,0,z)))
    f=holes(block)[0]
    assert f['classification']=='through',f
    assert len(f['entrance_features'])==2
    assert all(e['type']=='counterbore' for e in f['entrance_features'])
