from copy import deepcopy
import pytest
from cad_feature_adapter import adapt_part, adapt_matched_cad
from routing_requirements import build_requirements


def part():
    return dict(id='p', geometry=dict(valid=True, faces=[{'id':'f1'},{'id':'f2'}],
        bounds_local_mm={'size':[532,16,16]}, face_labels=[{'face_id':'f2','role':'support'}],
        feature_candidates=[{'kind':'cylindrical_cavity_surface','hole_feature_id':'h'}],
        hole_features=[dict(id='h', classification='through', face_ids=['f1'],
                            diameters_mm=[8], depth_mm=6, axis_direction=[0,0,1])],
        external_forms=[dict(id='c', kind='external_cylinder', status='recognized',
                            face_ids=['f2'], diameter_mm=16, axial_extent_mm=532,
                            axis_direction=[1,0,0], axis_origin_mm=[-266,0,0])],
        surface_features=[]))


def adapted(p=None):
    return adapt_part(p or part(), source_reference='model.step#sha256:test')


def test_feature_ownership_dimensions_and_evidence():
    p=part(); original=deepcopy(p); out=adapted(p)
    assert p == original
    assert len(out['features']) == 2
    req={ (r['owner_id'],r['property']):r for r in out['requirements']['requirements'] }
    assert req['h','diameters_mm[0]']['value'] == 8
    assert req['c','diameter_mm']['value'] == 16
    assert req['c','axial_extent_mm']['value'] == 532
    assert req['h','depth_mm']['observations'][0]['evidence'][0]['reference'] == 'model.step#sha256:test'
    assert build_requirements(out['requirements_input']) == out['requirements']
    assert all(f['manufacturing_process'] is None for f in out['features'])


def test_rotation_changes_axis_not_diameter_or_axial_length():
    a=part(); b=deepcopy(a)
    b['geometry']['bounds_local_mm']['size']=[387.5,387.5,16]
    b['geometry']['external_forms'][0]['axis_direction']=[.7071067811865476,.7071067811865476,0]
    b['geometry']['external_forms'][0]['axis_origin_mm']=[-188,-188,0]
    assert adapted(a)['requirements'] == adapted(b)['requirements']
    assert adapted(b)['features'][1]['source_record']['axis_direction'][0] == pytest.approx(.70710678)


def test_two_holes_stay_separate_and_candidates_not_counted_again():
    p=part(); g=p['geometry']; g['hole_features'].append(dict(g['hole_features'][0],id='h2',diameters_mm=[10]))
    out=adapted(p)
    assert len(out['features']) == 3
    assert [r['value'] for r in out['requirements']['requirements'] if r['property']=='diameters_mm[0]'] == [8,10]
    assert out['geometry_context']['feature_candidates'] == g['feature_candidates']


def test_counterbore_profile_measurements_keep_segment_ownership():
    p=part(); h=p['geometry']['hole_features'][0]
    h.update(classification='blind',profile_type='counterbore',diameters_mm=[8,12],
             segments=[{'kind':'cylinder','diameter_start_mm':12,'diameter_end_mm':12,'z_min_mm':-4,'z_max_mm':0}],
             entrance_features=[{'type':'counterbore','diameter_mm':12,'axial_depth_mm':4,'face_ids':['f1']}])
    out=adapted(p)
    props={r['property']:r['value'] for r in out['requirements']['requirements']}
    assert props['segments[0].diameter_start_mm'] == 12
    assert props['entrance_features[0].axial_depth_mm'] == 4
    assert 'segments[0].z_min_mm' not in props
    assert out['features'][0]['source_record']['segments'][0]['z_min_mm'] == -4


@pytest.mark.parametrize('kind',['pocket','slot','rectangular_channel','fillet','chamfer','hex_head','shoulder','L_profile'])
def test_supported_roles_remain_geometry_not_manufacturing(kind):
    p=part(); p['geometry']['surface_features']=[dict(id='s',kind=kind,status='recognized',face_ids=['f1'],width_mm=4)]
    f=adapted(p)['features'][1]
    assert f['status']=='adapted'
    assert f['kind']==kind
    assert f['manufacturing_process'] is None


@pytest.mark.parametrize('change',[{'classification':'unresolved'}, {'face_ids':['foreign']},
    {'diameters_mm':[-1]}, {'depth_mm':True}, {'axis_direction':[0,0,0]},
    {'axis_direction':[float('nan'),0,1]}, {'face_ids':[]}])
def test_bad_or_ambiguous_feature_cannot_become_confirmed_requirement(change):
    p=part(); p['geometry']['hole_features'][0].update(change)
    out=adapted(p)
    assert out['features'][0]['status']=='unresolved'
    assert out['features'][0]['issues']
    assert not any(r['owner_id']=='h' for r in out['requirements']['requirements'])


def test_unknown_and_geometry_only_roles_retained():
    p=part(); g=p['geometry']
    g['surface_features']=[dict(id='s',kind='revolved_surface',status='recognized',face_ids=['f1'],generating_radius_mm=3)]
    g['external_forms'][0]['interpretation_level']='geometry_description'
    out=adapted(p)
    assert out['features'][1]['status']=='unresolved'
    assert out['features'][1]['source_record']['generating_radius_mm']==3
    assert out['features'][2]['status']=='unresolved'
    assert out['geometry_context']['face_labels']==g['face_labels']
    assert out['coverage']=='not_assessed'


def test_missing_value_stays_unresolved_not_zero():
    p=part(); p['geometry']['hole_features'][0]['depth_mm']=None
    req=next(r for r in adapted(p)['requirements']['requirements'] if r['property']=='depth_mm')
    assert req['status']=='unresolved' and req['value'] is None


def test_absent_shaft_length_does_not_fall_back_to_bounds():
    p=part(); del p['geometry']['external_forms'][0]['axial_extent_mm']
    req=next(r for r in adapted(p)['requirements']['requirements'] if r['property']=='axial_extent_mm')
    assert req['status']=='unresolved' and req['value'] is None


def test_invalid_geometry_withholds_all_features():
    p=part(); p['geometry']['valid']=False
    assert not adapted(p)['requirements']['requirements']


def documents():
    cad=dict(schema_version='stonair-universal-cad-interpretation-7',units={'length':'mm'},source={'file':'model.step'},
        parts=[part()],instances=[dict(id='i1',part_id='p',placement_world=[[1]]),dict(id='i2',part_id='p')])
    matches=dict(schema_version='stonair-cad-bom-matches-1',instances=[
        dict(instance_id=i,definition_id='p',bom_row_id='B1',status='matched') for i in ['i1','i2']])
    return cad,matches


def test_batch_adapts_definition_once_keeps_instances_and_placement():
    cad,m=documents(); out=adapt_matched_cad(cad,m)
    assert len(out['definitions'])==1 and len(out['instance_links'])==2
    assert out['instance_links'][0]['placement_world']==[[1]]


def test_unmatched_not_adapted():
    cad,m=documents()
    for r in m['instances']: r.update(status='ambiguous',bom_row_id=None)
    out=adapt_matched_cad(cad,m)
    assert out['definitions']==[] and len(out['unresolved_matches'])==2


@pytest.mark.parametrize('case',['units','schema','duplicate','wrong_definition','missing_instance'])
def test_bad_batch_handoff_rejected(case):
    cad,m=documents()
    if case=='units': cad['units']['length']='inch'
    if case=='schema': cad['schema_version']='future'
    if case=='duplicate': m['instances'].append(deepcopy(m['instances'][0]))
    if case=='wrong_definition': m['instances'][0]['definition_id']='other'
    if case=='missing_instance': m['instances'].pop()
    with pytest.raises(ValueError): adapt_matched_cad(cad,m)


def test_duplicate_feature_identity_rejected():
    p=part(); p['geometry']['external_forms'][0]['id']='h'
    with pytest.raises(ValueError): adapted(p)
