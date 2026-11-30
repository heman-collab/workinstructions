from copy import deepcopy
import pytest
from domain_packs.mechanical.process_requirements import (
    NUMERIC_FIELDS, validate_constraints, validate_feature_constraints,
)


def observation(**kw):
    o=dict(observation_id='hole1-diameter',owner_id='hole1',property='diameters_mm[0]',
           quantity_kind='length',value=8,unit='mm',status='measured',
           evidence=[dict(source='cad',reference='model.step',locator='face:1')])
    o.update(kw);return o


def payload(*obs):
    return dict(part_id='part',revision='A',feature_ids=['hole1','hole2'],observations=list(obs))


def test_two_holes_and_part_envelope_remain_separate():
    p=payload(observation(),observation(observation_id='hole2-diameter',owner_id='hole2',value=10))
    before=deepcopy(p)
    r=validate_feature_constraints(p,part_constraints={'width_mm':200},part_constraints_reference='BOM row 2')
    assert r['feature_constraints']['hole1']['diameters_mm[0]']['value']==8
    assert r['feature_constraints']['hole2']['diameters_mm[0]']['value']==10
    assert r['part_constraints']['width_mm']['value']==200
    assert p==before and r['revision']=='A'
    assert r['feature_constraints']['hole1']['diameters_mm[0]']['observations'][0]['evidence'][0]['locator']=='face:1'


def test_material_grade_retained_without_family_reduction_or_inheritance():
    r=validate_feature_constraints(payload(observation()),part_constraints={
        'material':'Aluminium 6061-T6','strength_grade':'6061-T6'},part_constraints_reference='BOM')
    assert r['part_constraints']['material']['value']=='Aluminium 6061-T6'
    assert r['part_constraints']['strength_grade']['value']=='6061-T6'
    assert 'material' not in r['feature_constraints']['hole1']


def test_legacy_and_structured_same_property_conflict_not_overwritten():
    p=payload(observation(owner_id='part',property='width_mm',value=100))
    r=validate_feature_constraints(p,part_constraints={'width_mm':200},part_constraints_reference='BOM')
    record=r['part_constraints']['width_mm']
    assert record['status']=='conflict' and record['value'] is None
    assert len(record['observations'])==2 and len(r['issues'])==1


def test_material_conflict_preserved():
    p=payload(observation(owner_id='part',property='material',value='Steel',unit=None,quantity_kind='text'))
    r=validate_feature_constraints(p,part_constraints={'material':'Aluminium'},part_constraints_reference='BOM')
    assert r['part_constraints']['material']['status']=='conflict'


@pytest.mark.parametrize('status,value,basis,expected',[
    ('unresolved',None,'not supplied','unresolved'),('inferred',8,'description only','provisional')])
def test_unknown_and_inferred_stay_unconfirmed(status,value,basis,expected):
    r=validate_feature_constraints(payload(observation(status=status,value=value,basis=basis)))
    x=r['feature_constraints']['hole1']['diameters_mm[0]']
    assert x['status']==expected and x['value'] is None


def test_cm_to_mm_and_same_owner_equivalent_observations():
    r=validate_feature_constraints(payload(observation(),observation(observation_id='bom',value=.8,unit='cm',status='declared')))
    x=r['feature_constraints']['hole1']['diameters_mm[0]']
    assert x['value']==8 and x['unit']=='mm' and len(x['observations'])==2


@pytest.mark.parametrize('prop',[
    'segments[0].diameter_start_mm','segments[1].diameter_end_mm',
    'entrance_features[0].axial_depth_mm','section_leg_extents_mm[0]',
    'section_leg_thicknesses_mm[1]', 'axial_extent_mm','depth_mm'])
def test_adapter_property_paths_supported(prop):
    r=validate_feature_constraints(payload(observation(property=prop)))
    assert r['feature_constraints']['hole1'][prop]['value']==8


def test_countersink_angle_typed_separately():
    prop='entrance_features[0].included_angle_degrees'
    r=validate_feature_constraints(payload(observation(property=prop,quantity_kind='angle',unit='degree',value=90)))
    assert r['feature_constraints']['hole1'][prop]['quantity_kind']=='angle'


@pytest.mark.parametrize('changes',[
    {'value':0},{'value':-1},{'value':True},{'value':float('inf')},
    {'owner_id':'foreign'}, {'quantity_kind':'mass','unit':'kg'},
    {'property':'material','quantity_kind':'length','unit':'mm'},
    {'property':'strength_grade','quantity_kind':'length','unit':'mm'},
    {'property':'segments[-1].diameter_start_mm'}, {'property':'segments[0].z_min_mm'},
    {'property':'mystery_mm'}, {'evidence':[]}])
def test_invalid_structured_constraints_rejected(changes):
    with pytest.raises(ValueError):validate_feature_constraints(payload(observation(**changes)))


def test_empty_features_explicit_not_complete():
    r=validate_feature_constraints(payload())
    assert r['empty_feature_ids']==['hole1','hole2']
    assert r['completeness']=='not_assessed'


def test_generated_legacy_observation_ids_do_not_overwrite():
    p=payload(observation(observation_id='legacy-part-constraint:width_mm',owner_id='part',property='width_mm'))
    r=validate_feature_constraints(p,part_constraints={'width_mm':8},part_constraints_reference='BOM')
    obs=r['part_constraints']['width_mm']['observations']
    assert len({o['observation_id'] for o in obs})==2


def test_original_flat_function_preserved_for_every_field():
    data={key:12.5 for key in NUMERIC_FIELDS}
    data.update(material=' Steel ',strength_grade='AISI 304')
    assert validate_constraints(data)==data
    assert validate_constraints(data) is not data
    assert validate_constraints(None)=={}
    assert validate_constraints({})=={}


@pytest.mark.parametrize('data',[{'depth_mm':5},{'length_mm':0},{'length_mm':True},{'material':' '},{'length_mm':float('nan')}])
def test_legacy_rejections_unchanged(data):
    with pytest.raises(ValueError):validate_constraints(data)


def test_flat_bridge_requires_evidence():
    with pytest.raises(ValueError):validate_feature_constraints(payload(),part_constraints={'material':'Steel'})


def test_precomputed_output_cannot_bypass_revalidation():
    from routing_requirements import build_requirements
    with pytest.raises(ValueError):validate_feature_constraints(build_requirements(payload(observation())))
