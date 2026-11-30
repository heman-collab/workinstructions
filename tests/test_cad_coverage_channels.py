import cadquery as cq
import pytest
from universal_cad_interpreter import interpret_geometry, interpret_cad


def geometry(shape):
    r=interpret_geometry(shape.val() if isinstance(shape,cq.Workplane) else shape)
    assert r['interpretation_status']!='failed',r
    return r


def test_rectangular_channel_two_ends_one_feature():
    r=geometry(cq.Workplane().rect(20,30).rect(14,24).extrude(100))
    features=[f for f in r['surface_features'] if f['kind']=='rectangular_channel']
    assert len(features)==1,features
    f=features[0]
    assert f['status']=='recognized',f
    assert (f['cross_section_width_mm'],f['cross_section_height_mm'],f['axial_length_mm'])==pytest.approx((14,24,100))
    assert len(f['mouth_face_ids'])==f['end_opening_count']==2
    assert f['manufacturing_process'] is None
    assert not any(f['kind'] in {'slot','pocket'} and f['status']=='recognized' for f in r['surface_features'])


def test_perforated_channel_preserves_side_ports():
    tube=cq.Workplane().rect(20,30).rect(14,24).extrude(100).val()
    tube=tube.cut(cq.Solid.makeCylinder(2,30,cq.Vector(-15,0,50),cq.Vector(1,0,0)))
    r=geometry(tube)
    f=next(f for f in r['surface_features'] if f['kind']=='rectangular_channel')
    assert f['status']=='recognized',f
    assert len(f['side_openings'])==2
    assert len(r['hole_features'])==2


def test_blind_rectangular_cavity_stays_pocket():
    r=geometry(cq.Workplane().box(30,30,20).faces('>Z').workplane().rect(10,8).cutBlind(-5))
    assert any(f['kind']=='pocket' and f['status']=='recognized' for f in r['surface_features'])
    assert not any(f['kind']=='rectangular_channel' and f['status']=='recognized' for f in r['surface_features'])


def test_open_side_channel_not_confirmed():
    tube=cq.Workplane().rect(20,30).rect(14,24).extrude(100).val()
    tube=tube.cut(cq.Workplane().box(10,5,120).translate((10,0,50)).val())
    r=geometry(tube)
    assert not any(f['kind']=='rectangular_channel' and f['status']=='recognized' for f in r['surface_features'])


def test_rotated_channel_step(tmp_path):
    shape=cq.Workplane().rect(20,30).rect(14,24).extrude(100).rotate((0,0,0),(1,2,3),38)
    p=tmp_path/'channel.step';cq.exporters.export(shape,str(p))
    r=interpret_cad(p)
    f=next(f for f in r['parts'][0]['geometry']['surface_features'] if f['kind']=='rectangular_channel')
    assert f['status']=='recognized',f
    assert f['axial_length_mm']==pytest.approx(100)


def test_plain_box_zero_candidates_does_not_mean_complete():
    r=geometry(cq.Workplane().box(10,10,10))
    assert not r['surface_features'] and not r['hole_features']
    c=r['feature_coverage']
    assert c['counts']=={'boundary_labeled':6}
    assert not c['complete_role_assignment']


def test_coverage_partition_and_primary_faces():
    r=geometry(cq.Workplane().box(20,20,10).faces('>Z').workplane().hole(4))
    c=r['feature_coverage']
    assert sum(c['counts'].values())==len(r['faces'])==c['total_faces']
    assert len({f['face_id'] for f in c['faces']})==c['total_faces']
    assert c['counts']['recognized_feature']==1
    assert c['counts']['boundary_labeled']==6


def test_torus_candidates_have_coverage():
    r=geometry(cq.Solid.makeTorus(5,1))
    assert r['feature_coverage']['counts']['unresolved_candidate']>=1


@pytest.mark.parametrize('offset',[0,5])
def test_revolution_description_is_not_a_fillet(offset):
    import math
    from OCP.Geom import Geom_Circle, Geom_SurfaceOfRevolution
    from OCP.gp import gp_Ax1,gp_Ax2,gp_Pnt,gp_Dir
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    circle=Geom_Circle(gp_Ax2(gp_Pnt(offset,0,0),gp_Dir(0,1,0)),3)
    surface=Geom_SurfaceOfRevolution(circle,gp_Ax1(gp_Pnt(0,0,0),gp_Dir(0,0,1)))
    face=cq.Face(BRepBuilderAPI_MakeFace(surface,0,math.pi/2,.1,1.4,1e-7).Face())
    r=geometry(face)
    f=next(f for f in r['surface_features'] if f['kind']=='revolved_surface')
    assert f['status']=='recognized'
    assert f['generating_radius_mm']==pytest.approx(3)
    assert f['geometric_role']==('spherical_patch' if offset==0 else 'surface_of_revolution')
    assert f['manufacturing_process'] is None
    assert r['feature_coverage']['counts']=={'geometry_description_only':1}
    assert not r['feature_coverage']['complete_role_assignment']
    assert not any(f['kind']=='fillet' and f['status']=='recognized' for f in r['surface_features'])
