from route_reader import stage2_operations

def requirements(description='Aluminium plate; 200 × 100 × 4 mm; four Ø8 mm holes',specs=None):
    c={'component_id':'part','description':description,'interpretation':{'effective_material':';Aluminium'},
       'source_specifications':specs if specs is not None else [{'proposed_grade_or_spec':'6061-T6'}],
       'capability_candidates':[{'steps':[{'process':'laser cut'}]}]}
    return next(stage2_operations({'components':[c]}))['requirements']

def test_grade_and_plate_dimensions_preserve_basis():
    r=requirements()
    assert r['material']=='Aluminium'
    assert r['material_specification']=='6061-T6'
    assert r['material_condition']=='T6'
    assert {k:v['value'] for k,v in r['dimensions'].items()}=={'length':200,'width':100,'thickness':4}
    assert 'review required' in r['dimensions']['thickness']['basis']
    assert r['dimensions']['thickness']['source']['quote']=='200 × 100 × 4 mm'

def test_unknown_shape_and_conflicting_specifications_not_guessed():
    r=requirements('Component; 200 × 100 × 4 mm', [{'grade':'6061-T6'},{'grade':'7075-T6'}])
    assert r['dimensions'] is None
    assert r['material_condition'] is None
    assert 'material_specification' not in r
    assert len(r['material_specification_conflicts'])==2

def test_explicit_axes_and_ambiguous_ranges():
    assert requirements('Component; L x W x T: 200 x 100 x 4 mm')['dimensions']['width']['value']==100
    assert requirements('Plate; 200 x 100 x 4-6 mm')['dimensions'] is None
