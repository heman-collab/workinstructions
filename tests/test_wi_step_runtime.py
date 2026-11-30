from pathlib import Path
import pytest
from work_instruction import step_runtime


def test_actual_step_runs_native_source_chain(tmp_path):
    cq=pytest.importorskip('cadquery')
    shape=cq.Workplane('XY').box(10,20,30)
    assembly=cq.Assembly(name='test')
    assembly.add(shape,name='part-a')
    assembly.add(shape,name='part-b',loc=cq.Location(cq.Vector(30,0,0)))
    path=tmp_path/'parts.step'
    assembly.export(str(path),exportType='STEP')
    result=step_runtime.prepare_step(path)
    assert result.adapted.result.failure is None
    assert len(result.structured.result.structure.occurrences)==2
    assert len(result.catalog.result.catalog.occurrences)==2
    assert len(result.placements)==2
    assert result.features.result.request.catalog==result.catalog.result
    assert result.coverage.result.request.features==result.features.result
    assert result.intake.result.files[0].unit_state=='known'
    assert result.intake.result.files[0].inspection.units[0].basis=='file'
    assert next(f for f in result.adapted.result.fields if f.field=='declared_mates').status=='unsupported'


def test_native_creo_bytes_are_not_claimed_as_step(tmp_path):
    path=tmp_path/'model.step';path.write_bytes(b'not step')
    with pytest.raises(ValueError,match='STEP Part 21'):step_runtime.prepare_step(path)
