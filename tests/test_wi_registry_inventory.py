from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import pytest
from work_instruction import assembly_scene_adapter as scene
from work_instruction.contract_core import canonical_json_bytes


def test_registry_allows_only_side_opening_permutation(monkeypatch):
    original = {'surface_features': [{'side_openings': [
        {'wall_face_id': 'f1', 'adjacent_face_ids': ['f3'], 'area_mm2': 1.2},
        {'wall_face_id': 'f2', 'adjacent_face_ids': ['f4'], 'area_mm2': 2.3}]}], 'other': [1, 2]}
    record = SimpleNamespace(interpreter_part_id='part', registry_sha256=sha256(canonical_json_bytes(original)).hexdigest())
    current = deepcopy(original)
    current['surface_features'][0]['side_openings'].reverse()
    monkeypatch.setattr(scene.interpreter, 'interpret_geometry', lambda *args: current)
    scene._registry_check(None, record, original)
    # Different original evidence, numerical changes, missing duplicates and
    # unrelated ordered fields must still fail the source integrity gate.
    for kind in ('measurement', 'face', 'entry', 'other', 'original'):
        changed = deepcopy(current); saved = deepcopy(original)
        if kind == 'measurement': changed['surface_features'][0]['side_openings'][0]['area_mm2'] += .000001
        if kind == 'face': changed['surface_features'][0]['side_openings'][0]['wall_face_id'] = 'unknown'
        if kind == 'entry': changed['surface_features'][0]['side_openings'].pop()
        if kind == 'other': changed['other'].reverse()
        if kind == 'original': saved['other'] = [9]
        monkeypatch.setattr(scene.interpreter, 'interpret_geometry', lambda *args: changed)
        with pytest.raises(ValueError, match='differs'):
            scene._registry_check(None, record, saved)
