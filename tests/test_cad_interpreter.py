import json
import math

import cadquery as cq
import pytest

from cad_interpreter import interpret_step


def test_plate_and_cavity(tmp_path):
    path = tmp_path / 'plate.step'
    cq.exporters.export(cq.Workplane().box(20, 10, 4).faces('>Z').workplane().hole(2), str(path))
    result = interpret_step(path)
    geometry = result['parts'][0]['geometry']
    assert result['status'] == 'geometry_ready'
    assert geometry['net_volume_mm3'] == pytest.approx(800 - math.pi * 4)
    assert geometry['bounds_local_mm']['size'] == pytest.approx([20, 10, 4])
    cavity = next(f for f in geometry['faces'] if f['surface'] == 'CYLINDER')
    assert cavity['diameter_mm'] == pytest.approx(2)
    assert cavity['radial_orientation'] == 'inward'
    assert len(cavity['adjacent_faces']) == 2
    assert result['parts'][0]['mass_kg'] is None
    assert result == interpret_step(path)
    json.dumps(result, allow_nan=False)


def test_external_cylinder(tmp_path):
    path = tmp_path / 'shaft.stp'
    cq.exporters.export(cq.Workplane().circle(3).extrude(10), str(path), exportType='STEP')
    geometry = interpret_step(path)['parts'][0]['geometry']
    assert geometry['feature_candidates'][0]['kind'] == 'external_cylindrical_surface'


def test_nested_repeated_assembly_and_placement(tmp_path):
    path = tmp_path / 'assembly.step'
    part = cq.Workplane().box(20, 10, 4)
    nested = cq.Assembly(name='bracket_group')
    nested.add(part, name='plate_one')
    nested.add(part, name='plate_two', loc=cq.Location(cq.Vector(50, 0, 0)))
    assembly = cq.Assembly(name='conveyor')
    assembly.add(nested, loc=cq.Location(cq.Vector(0, 100, 0)))
    assembly.export(str(path))
    result = interpret_step(path)
    assert result['summary']['instance_count'] == 2
    assert result['summary']['net_volume_sum_mm3'] == pytest.approx(1600)
    assert any(n['name'] == 'bracket_group' and n['kind'] == 'assembly' for n in result['hierarchy'])
    instances = sorted(result['instances'], key=lambda x: x['bounds_world_mm']['min'][0])
    assert instances[0]['bounds_world_mm']['min'] == pytest.approx([-10, 95, -2])
    assert instances[1]['bounds_world_mm']['min'] == pytest.approx([40, 95, -2])
    assert instances[0]['id'] != instances[1]['id']
    assert sum(p['instance_count'] for p in result['parts']) == 2


def test_inch_file_is_converted_to_mm(tmp_path):
    path = tmp_path / 'inches.step'
    assembly = cq.Assembly(cq.Workplane().box(25.4, 50.8, 2.54), name='inch_plate')
    assembly.export(str(path), unit='MM', outputUnit='INCH')
    result = interpret_step(path)
    assert result['parts'][0]['geometry']['bounds_local_mm']['size'] == pytest.approx([25.4, 50.8, 2.54])


def test_open_surface_is_not_a_solid(tmp_path):
    path = tmp_path / 'surface.step'
    face = cq.Workplane().box(20, 10, 4).faces('>Z').val()
    cq.exporters.export(face, str(path))
    result = interpret_step(path)
    assert result['status'] == 'requires_geometry_review'
    assert result['summary']['net_volume_sum_mm3'] is None


def test_invalid_file(tmp_path):
    path = tmp_path / 'invalid.step'
    path.write_text('not a STEP file')
    with pytest.raises(ValueError, match='STEP import failed|no transferable'):
        interpret_step(path)


def test_multisolid_part(tmp_path):
    path = tmp_path / 'multibody.step'
    solid = cq.Workplane().box(2, 2, 2).val()
    compound = cq.Compound.makeCompound([solid, solid.translate((5, 0, 0))])
    cq.exporters.export(compound, str(path))
    result = interpret_step(path)
    assert result['summary']['net_volume_sum_mm3'] == pytest.approx(16)
    assert sum(p['geometry']['solid_count'] * p['instance_count'] for p in result['parts']) == 2
