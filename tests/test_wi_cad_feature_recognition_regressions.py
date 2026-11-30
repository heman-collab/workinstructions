"""Independent-review regressions for shared-input parsing and per-definition failures."""
import json
import pytest
cq = pytest.importorskip("cadquery")
import cad_feature_recognition as features
import universal_cad_interpreter as interpreter
from test_wi_cad_feature_recognition import prepared


def multiple(tmp_path, count):
    shape = cq.Compound.makeCompound([cq.Workplane().box(10+i, 10, 10).val().translate((i*20,0,0)) for i in range(count)])
    return prepared(tmp_path, shape)


@pytest.mark.parametrize("count", [1, 4])
def test_input_part_list_parse_count_is_constant_not_per_definition(tmp_path, monkeypatch, count):
    request, package, actual = multiple(tmp_path, count)
    assert len(actual["parts"]) == count
    calls = []
    original = features._json
    def observed(text):
        value = original(text)
        if isinstance(value, list) and value and isinstance(value[0], dict) and "geometry" in value[0]:
            calls.append(len(value))
        return value
    monkeypatch.setattr(features, "_json", observed)
    result = features.build_part_features(request, package).result
    assert len(result.features.definitions) == count
    # Execution boundary, first derivation, result boundary, result rederivation.
    assert calls == [count] * 4


def test_failed_definition_preserves_other_completed_definitions(tmp_path, monkeypatch):
    request, package, actual = multiple(tmp_path, 3)
    failed_id = actual["parts"][1]["id"]
    original = interpreter.interpret_geometry
    def one_failure(shape, identity="geometry"):
        if identity == failed_id:
            return {"status":"requires_geometry_review", "interpretation_status":"failed", "net_volume_mm3":None,
                "geometry_class":"unresolved", "issues":[{"entity_id":identity, "measurement":"geometry", "reason":"explicit test failure"}]}
        return original(shape, identity)
    monkeypatch.setattr(interpreter, "interpret_geometry", one_failure)
    result = features.build_part_features(request, package).result
    assert result.executions[0].status == "executed"
    assert result.features.coverage.reported_definitions == 2
    assert result.features.coverage.unavailable_definitions == 1
    failed = next(d for d in result.features.definitions if d.interpreter_part_id == failed_id)
    assert failed.status == "unavailable" and not failed.features
    assert "explicit test failure" in failed.issues[0]
    assert json.loads(failed.geometry_json)["interpretation_status"] == "failed"


def test_open_face_retains_geometry_without_solid_or_complete_feature_claim(tmp_path):
    request, package, _ = prepared(tmp_path, cq.Workplane().box(10,10,10).faces(">Z").val())
    definition = features.build_part_features(request, package).result.features.definitions[0]
    raw = json.loads(definition.geometry_json)
    assert raw["net_volume_mm3"] is None and raw["geometry_class"] == "surface"
    assert definition.face_count == 1 and not definition.complete_feature_recovery
