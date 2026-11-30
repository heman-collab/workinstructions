import json
import pytest
from app.services.bom_description import parse_description
from app.services.bom_parser import parse_bom
from domain_packs.mechanical.description_inference import interpret_description

def test_evidence_and_physics_units():
    p=parse_description('sheet metal enclosure','aluminum','cold rolled T6061 0.16 inch thick',reference='row:2')
    assert p['dimension_constraints_mm']['thickness_mm']==pytest.approx(4.064)
    assert any('T6061' in issue for issue in p['issues'])
    assert not any(a['kind']=='temper' for a in p['attributes'])
    for a in p['attributes']:
        e=a['evidence']; start,end=e['span']
        assert p['inputs'][e['field']][start:end]==e['text']

@pytest.mark.parametrize('description,material',[('optical window','glass'),('pump diaphragm','PTFE'),('custom ZX91 widget','unobtainium'),('electrode powder','LiFePO4')])
def test_no_required_family(description,material):
    p=parse_description(description,material)
    assert p['part_label']==description and p['inputs']['material']==material
    assert 'part_family' not in p
    assert p['assessment']['probability'] is None

def test_negation_and_no_manufacturing_assertion():
    p=parse_description('plate without through-hole; not coated','steel')
    assert all(a['polarity']=='negated' for a in p['attributes'] if a['kind'] in {'geometry','finish'})
    r=interpret_description('plate without through-hole','steel')
    assert not any(f['kind']=='through_hole' for f in r['features'])

@pytest.mark.parametrize('text',['thickness 1-2 mm','thickness 1 ± 0.2 mm','1/16 inch thick','100 x 50 x 2 mm'])
def test_no_scalar_from_compound(text):
    assert not parse_description(text)['dimension_constraints_mm']

def test_conflicts_and_thread():
    p=parse_description('thickness 2 mm','', 'thickness 3 mm')
    assert not p['dimension_constraints_mm']
    assert any('Conflicting' in i for i in p['issues'])
    p=parse_description('M6x1 bolt')
    thread=next(a for a in p['attributes'] if a['kind']=='metric_thread_designation')
    assert thread['nominal_diameter_mm']==6 and thread['suffix_dimension_candidate_mm']==1
    assert 'pitch_mm' not in thread

def test_row_integration_preserves_quantity_and_context(tmp_path):
    path=tmp_path/'bom.json'
    path.write_text(json.dumps([{'id':'a','component':'optical window','material':'glass','grade':'custom','parent':'p','parent part':'sensor','mass kg':2}]))
    row=parse_bom(path)['rows'][0]
    assert float(row['stated_mass_kg'])==2
    assert row['description_interpretation']['assembly_context']['parent_id']=='p'
    assert row['description_interpretation']['inputs']['specification']=='custom'
    assert 'parent_not_in_this_file' in row['gaps']

def test_explicit_empty_features_remain_authoritative():
    assert interpret_description('sheet enclosure','aluminum',features=[])['features']==[]
