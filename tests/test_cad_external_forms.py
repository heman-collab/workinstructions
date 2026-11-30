import cadquery as cq
import pytest
from universal_cad_interpreter import interpret_geometry,interpret_cad


def run(shape):
    r=interpret_geometry(shape.val() if isinstance(shape,cq.Workplane) else shape)
    assert r['interpretation_status']!='failed',r
    assert sum(r['feature_coverage']['counts'].values())==len(r['faces'])
    return r


def forms(r,kind):return [f for f in r['external_forms'] if f['kind']==kind and f['status']=='recognized']


def screw(offset=0):
    head=cq.Workplane().polygon(6,10).extrude(4).val()
    return head.fuse(cq.Solid.makeCylinder(2,12,cq.Vector(offset,0,-12)))


def test_hex_head_and_shoulder():
    r=run(screw())
    h=forms(r,'hex_head');s=forms(r,'shoulder')
    assert len(h)==len(s)==1,r['external_forms']
    assert h[0]['across_flats_mm']==pytest.approx(5*3**.5)
    assert h[0]['height_mm']==pytest.approx(4)
    assert len(h[0]['side_face_ids'])==6
    assert s[0]['form']=='hex_head_to_shank'
    assert s[0]['inner_diameter_mm']==pytest.approx(4)


def test_external_cylinder():
    r=run(cq.Workplane().circle(3).extrude(20))
    f=forms(r,'external_cylinder')[0]
    assert f['diameter_mm']==pytest.approx(6)
    assert f['axial_extent_mm']==pytest.approx(20)
    assert f['form']=='complete_external_cylinder'


def test_step_shoulder():
    shape=cq.Solid.makeCylinder(5,5).fuse(cq.Solid.makeCylinder(2,10,cq.Vector(0,0,5)))
    f=forms(run(shape),'shoulder')
    assert len(f)==1,f
    assert f[0]['outer_diameter_mm']==pytest.approx(10)


def test_washer_end_is_not_shoulder():
    r=run(cq.Workplane().circle(5).circle(2).extrude(1))
    assert not forms(r,'shoulder')


def test_offset_shank_not_hex_head():
    r=run(screw(1))
    assert not forms(r,'hex_head')
    assert any(f['kind']=='hex_head' and f['status']=='unresolved' for f in r['external_forms'])


def test_plain_hex_prism_not_head():
    assert not forms(run(cq.Workplane().polygon(6,10).extrude(4)),'hex_head')


def l_shape():
    return cq.Workplane().polyline([(0,0),(20,0),(20,3),(3,3),(3,30),(0,30)]).close().extrude(40)


def test_l_profile():
    f=forms(run(l_shape()),'L_profile')
    assert len(f)==1,f
    assert f[0]['extrusion_length_mm']==pytest.approx(40)
    assert sorted(f[0]['section_leg_extents_mm'])==pytest.approx([20,30])
    assert f[0]['section_leg_thicknesses_mm']==pytest.approx([3,3])
    assert f[0]['manufacturing_process'] is None


def test_box_not_l_profile():
    r=run(cq.Workplane().box(20,30,40))
    assert not forms(r,'L_profile')
    assert r['feature_coverage']['counts']=={'boundary_labeled':6}
    assert not r['feature_coverage']['complete_role_assignment']


def test_rotated_l_step(tmp_path):
    p=tmp_path/'L.step'
    cq.exporters.export(l_shape().rotate((0,0,0),(1,2,3),37).translate((40,-20,60)),str(p))
    r=interpret_cad(p)['parts'][0]['geometry']
    f=forms(r,'L_profile')
    assert len(f)==1,f
    assert f[0]['extrusion_length_mm']==pytest.approx(40)


def test_open_face_not_exterior_solid():
    r=run(cq.Workplane().box(10,10,10).faces('>Z').val())
    assert r['feature_coverage']['counts']=={'unclassified_feature_role':1}
