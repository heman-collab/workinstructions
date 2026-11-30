import json
import pytest
from app.services.bom_parser import parse_bom
from app.services import measurement_fallback as fallback

def parse(tmp_path,extra):
    path=tmp_path/'bom.json';path.write_text(json.dumps([{'id':'A','description':'panel','material':'steel',**extra}]))
    return parse_bom(path)['rows'][0]['measurements']

def test_success_does_not_invoke_extractor(tmp_path,monkeypatch):
    monkeypatch.setattr(fallback,'extract_field',lambda *a:pytest.fail('Unnecessary fallback'))
    result=parse(tmp_path,{'mass_kg':1,'thickness_mm':2})
    assert result['fallback']['invoked'] is False

@pytest.mark.parametrize('text,pattern',[('100 × 50 × 2 mm','dimension_vector'),('2–4 mm','range'),('3 ± 0.2 mm','tolerance')])
def test_rich_patterns_preserve_interpretation(tmp_path,text,pattern):
    result=parse(tmp_path,{'thickness':text})
    candidate=result['fallback']['candidates'][0]
    assert candidate['pattern']==pattern
    assert candidate['review_required']
    assert 'thickness' not in result['normalized']

def test_explicit_axes_and_unlabelled_dimensions(tmp_path):
    c=parse(tmp_path,{'size':'L x W x T: 100 x 50 x 2 mm'})['fallback']['candidates'][0]
    assert c['axis_assignment']=='explicit'
    assert c['components'][2]['axis']=='thickness'
    assert c['components'][2]['measurement']['value']==pytest.approx(.002)

def test_unhandled_text_and_primary_preserved(tmp_path):
    result=parse(tmp_path,{'mass_kg':1,'notes':'power: 2 kW; duration: 30 min'})
    assert result['stated_mass_kg']=='1'
    assert len(result['fallback']['candidates'])==2
    assert result['fallback']['attempted_columns']==['notes']
    for candidate in result['fallback']['candidates']:
        assert 'sha256:' in candidate['source']['reference']

@pytest.mark.parametrize('value',['2 kg','3 ± 4 mm','=2+3','5 mysteryunits','2,5 mm'])
def test_no_unsafe_promotion(tmp_path,value):
    result=parse(tmp_path,{'thickness':value})
    assert result['fallback']['invoked']
    assert not result['fallback']['candidates']

def test_missing_units_not_invented(tmp_path):
    result=parse(tmp_path,{'mass':5})
    assert result['stated_mass_kg'] is None
    assert result['fallback']['unresolved']
