import cadquery as cq
import pytest
from universal_cad_interpreter import interpret_geometry, interpret_cad


def features(shape,kind):
    result=interpret_geometry(shape.val() if isinstance(shape,cq.Workplane) else shape)
    assert result['interpretation_status']!='failed',result
    return [f for f in result['surface_features'] if f['kind']==kind]


def test_rectangular_pocket():
    shape=cq.Workplane().box(30,25,15).faces('>Z').workplane().rect(12,8).cutBlind(-5)
    found=features(shape,'pocket')
    assert len(found)==1,found
    f=found[0]
    assert f['status']=='recognized',f
    assert (f['width_mm'],f['length_mm'],f['depth_mm'])==pytest.approx((8,12,5))


@pytest.mark.parametrize('through',[False,True])
def test_capsule_slot(through):
    base=cq.Workplane().box(30,25,15).faces('>Z').workplane().slot2D(14,4)
    shape=base.cutThruAll() if through else base.cutBlind(-5)
    found=features(shape,'slot')
    assert len(found)==1,found
    f=found[0]
    assert f['status']=='recognized',f
    assert f['classification']==('through' if through else 'blind')
    assert f['width_mm']==pytest.approx(4)
    assert f['length_mm']==pytest.approx(14)
    assert f['depth_mm']==pytest.approx(15 if through else 5)


def test_convex_fillet():
    shape=cq.Workplane().box(20,20,10).edges('|Z').fillet(2)
    found=features(shape,'fillet')
    assert len(found)==4,found
    assert all(f['status']=='recognized' and f['blend_type']=='convex' for f in found),found
    assert all(f['radius_mm']==pytest.approx(2) for f in found)


def test_chamfer():
    found=features(cq.Workplane().box(20,20,10).edges('|Z').chamfer(2),'chamfer')
    assert len(found)==4,found
    assert all(f['status']=='recognized' for f in found),found
    assert all(f['offsets_mm']==pytest.approx([2,2]) for f in found)


def test_plain_box_no_features():
    shape=cq.Workplane().box(20,20,10)
    for kind in ('pocket','slot','fillet','chamfer'):
        assert features(shape,kind)==[]


def test_boss_not_pocket():
    shape=cq.Workplane().box(30,25,10).faces('>Z').workplane().rect(12,8).extrude(5)
    assert not any(f['status']=='recognized' for f in features(shape,'pocket'))


def test_round_hole_not_slot():
    shape=cq.Workplane().box(30,25,10).faces('>Z').workplane().hole(4)
    assert features(shape,'slot')==[]


def test_pocket_with_island_unresolved():
    shape=cq.Workplane().box(30,25,15).faces('>Z').workplane().rect(12,8).rect(4,2).cutBlind(-5)
    found=features(shape,'pocket')
    assert found and all(f['status']=='unresolved' for f in found),found


def test_rotated_pocket_step(tmp_path):
    shape=cq.Workplane().box(30,25,15).faces('>Z').workplane().rect(12,8).cutBlind(-5)
    shape=shape.rotate((0,0,0),(1,2,3),42).translate((50,-30,70))
    path=tmp_path/'pocket.step';cq.exporters.export(shape,str(path))
    result=interpret_cad(path)
    found=[f for f in result['parts'][0]['geometry']['surface_features'] if f['kind']=='pocket']
    assert len(found)==1 and found[0]['status']=='recognized',found
    assert found[0]['depth_mm']==pytest.approx(5)


def test_torus_not_confirmed_fillet():
    found=features(cq.Solid.makeTorus(5,1),'fillet')
    assert found and all(f['status']=='unresolved' for f in found)


def test_concave_fillet():
    shape=cq.Workplane().polyline([(0,0),(10,0),(10,4),(4,4),(4,10),(0,10)]).close().extrude(8)
    shape=shape.edges(cq.selectors.NearestToPointSelector((4,4,4))).fillet(1)
    found=features(shape,'fillet')
    assert len(found)==1 and found[0]['status']=='recognized',found
    assert found[0]['blend_type']=='concave'
    assert found[0]['radius_mm']==pytest.approx(1)


def test_open_ended_slot_not_confirmed_closed():
    shape=cq.Workplane().box(30,25,15).faces('>Z').workplane().center(13,0).rect(12,4).cutBlind(-5)
    assert not any(f['status']=='recognized' for f in features(shape,'pocket')+features(shape,'slot'))


def test_floor_hole_keeps_pocket_unresolved():
    shape=cq.Workplane().box(30,25,15).faces('>Z').workplane().rect(12,8).cutBlind(-5).val()
    shape=shape.cut(cq.Solid.makeCylinder(1,20,cq.Vector(0,0,-10)))
    found=features(shape,'pocket')
    assert found and all(f['status']=='unresolved' for f in found),found


def test_two_pockets_separate():
    shape=cq.Workplane().box(50,25,15).faces('>Z').workplane().pushPoints([(-12,0),(12,0)]).rect(10,8).cutBlind(-5)
    found=[f for f in features(shape,'pocket') if f['status']=='recognized']
    assert len(found)==2
    assert found[0]['id']!=found[1]['id']


def test_rotated_chamfer_dimensions():
    shape=cq.Workplane().box(20,20,10).edges('|Z').chamfer(2)
    found=features(shape.rotate((0,0,0),(1,2,3),42),'chamfer')
    assert len(found)==4 and all(f['status']=='recognized' for f in found),found
    assert all(f['offsets_mm']==pytest.approx([2,2]) for f in found)
