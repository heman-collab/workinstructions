import json

import cadquery as cq
import pytest

from universal_cad_interpreter import interpret_cad, interpret_geometry


@pytest.mark.parametrize('shape,category', [
    (cq.Vertex.makeVertex(1, 2, 3), 'point'),
    (cq.Edge.makeSpline([cq.Vector(0,0,0), cq.Vector(2,3,1), cq.Vector(5,0,2)]), 'curve'),
    (cq.Workplane().rect(4, 3).val(), 'curve'),
    (cq.Workplane().box(5,4,3).faces('>Z').val(), 'surface'),
    (cq.Solid.makeSphere(4), 'solid'),
    (cq.Solid.makeTorus(5, 1), 'solid'),
    (cq.Solid.makeCone(4, 2, 6), 'solid'),
])
def test_general_geometry(shape, category):
    result = interpret_geometry(shape)
    assert result['geometry_class'] == category
    assert result['interpretation_status'] != 'failed'
    if category != 'solid':
        assert result['net_volume_mm3'] is None
    else:
        assert result['net_volume_mm3'] > 0
    json.dumps(result, allow_nan=False)


def test_freeform_step_surface(tmp_path):
    grid = [[cq.Vector(x, y, .1*x*x + .2*y*y) for y in range(4)] for x in range(4)]
    surface = cq.Face.makeSplineApprox(grid)
    path = tmp_path / 'freeform.step'
    cq.exporters.export(surface, str(path))
    result = interpret_cad(path)
    geometry = result['parts'][0]['geometry']
    assert geometry['geometry_class'] == 'surface'
    face = geometry['faces'][0]
    assert face['surface'] == 'BSPLINE'
    assert face['spline']['u_degree'] >= 1
    assert face['boundary_loops']
    assert geometry['net_volume_mm3'] is None


def test_wire_step(tmp_path):
    path = tmp_path / 'wire.step'
    cq.exporters.export(cq.Workplane().rect(4,3).val(), str(path))
    result = interpret_cad(path)
    geometry = result['parts'][0]['geometry']
    assert geometry['geometry_class'] == 'curve'
    assert sum(e['length_mm'] for e in geometry['edges']) == pytest.approx(14)


def test_mixed_solid_and_curve_has_no_complete_volume():
    shape = cq.Compound.makeCompound([cq.Workplane().box(2,2,2).val(),
                                     cq.Edge.makeLine((10,0,0), (12,0,0))])
    result = interpret_geometry(shape)
    assert result['geometry_class'] == 'mixed'
    assert result['geometry_categories'] == ['solid', 'curve']
    assert result['net_volume_mm3'] is None
    assert result['loose_edge_count'] == 1


def test_unsupported_format_is_explicit(tmp_path):
    path = tmp_path / 'part.stl'
    path.write_text('mesh')
    with pytest.raises(ValueError, match='Unsupported CAD format'):
        interpret_cad(path)


def test_failure_is_not_success():
    result = interpret_geometry(None)
    assert result['interpretation_status'] == 'failed'
    assert result['issues']
    assert result['net_volume_mm3'] is None
