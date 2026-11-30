"""Shared-definition parsing bound: repeated occurrences must not reparse their geometry."""
import pytest
pytest.importorskip("cadquery")
import cad_feature_recognition as features
import cad_mating_analysis as mating
from test_wi_cad_mating_analysis import prepared,build


@pytest.mark.parametrize("count",[1,4])
def test_shared_definition_geometry_parsed_once_per_derivation(tmp_path,monkeypatch,count):
    sample=prepared(tmp_path,translations=tuple((0.,0.,float(i*10)) for i in range(count)))
    result=build(sample).result
    original=features._json
    calls=[]
    def counted(text):
        value=original(text)
        if isinstance(value,dict) and "faces" in value and "hole_features" in value:
            calls.append(len(value["faces"]))
        return value
    monkeypatch.setattr(features,"_json",counted)
    assert mating._derive(sample[0],result.kernel)==result.mating
    assert calls==[6]
    calls.clear()
    loads,shapes,imports,checks=mating._load(sample[0],sample[1])
    assert len(loads)==count and imports==checks==1 and calls==[6]
