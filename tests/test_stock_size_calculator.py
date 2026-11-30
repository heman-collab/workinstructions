from copy import deepcopy
from math import pi
import pytest
from cad_feature_adapter import adapt_part
from stock_size_calculator import calculate_stock_size
from stock_state_planner import plan_stock_state


def mm(v):return dict(value=v,unit='mm')


def part():
    return adapt_part(dict(id='p',geometry=dict(valid=True,closed_solids=True,solid_count=1,
        net_volume_mm3=pi*8**2*532,bounds_local_mm=dict(min=[-8,-8,0],max=[8,8,532]),
        faces=[dict(id='wall'),dict(id='end1'),dict(id='end2')],face_labels=[{},{}],
        external_forms=[dict(id='c',kind='external_cylinder',status='recognized',face_ids=['wall'],
            form='complete_external_cylinder',diameter_mm=16,axial_extent_mm=532,axis_direction=[0,0,1])])),source_reference='shaft.step')


def request(form='round_bar',**kwargs):
    keys=('radial','start','end') if form=='round_bar' else ('x_minus','x_plus','y_minus','y_plus','z_minus','z_plus')
    return dict(scenario_id='sizing1',form=form,allowances={k:mm(1) for k in keys},
        material='Steel',basis='Explicit test allowances, not production rules',
        evidence=[dict(source='engineering',reference='test policy')],**kwargs)


def test_shaft_uses_explicit_radial_and_each_end_allowance():
    p=part();r=request();before=deepcopy((p,r));result=calculate_stock_size(p,r)
    assert result['minimum_dimensions_mm']==dict(diameter=18,length=534)
    assert result['enclosure_basis']=='verified_single_solid_cylinder'
    assert result['mass'] is None and result['scenario']['status']=='proposed'
    assert (p,r)==before
    assert plan_stock_state(p,[result['scenario']])['scenarios'][0]['status']=='unresolved'


def test_box_asymmetric_allowance_and_workholding():
    r=request('box',workholding=dict(z_plus=mm(10)));r['allowances']['x_minus']=mm(2)
    result=calculate_stock_size(part(),r)
    assert result['minimum_dimensions_mm']==dict(x=19,y=18,z=544)
    assert result['placement']['min_mm']==[-10,-9,-1]
    assert result['scenario']['width']==mm(19)
    assert plan_stock_state(part(),[result['scenario']])['scenarios'][0]['normalized_stock_dimensions_mm']['width']==19


def test_round_asymmetric_end_padding_preserves_target_position():
    r=request(workholding=dict(end=mm(10)))
    result=calculate_stock_size(part(),r)
    assert result['minimum_dimensions_mm']['length']==544
    assert result['placement']['target_envelope_center_mm']==[0,0,266]
    assert result['placement']['blank_center_mm']==[0,0,271]


def test_envelope_does_not_require_feature_recognition():
    p=part();p['features']=[dict(id='unknown',status='unresolved',kind='freeform')]
    r=calculate_stock_size(p,request('box'))
    assert r['status']=='proposed' and r['minimum_dimensions_mm']==dict(x=18,y=18,z=534)


def test_catalog_tolerance_and_minimum_volume_selection():
    r=request(available_sizes=[dict(id='small',dimensions=dict(diameter=mm(18),length=mm(535)),minus_tolerance=dict(diameter=mm(.1))),
        dict(id='fits',dimensions=dict(diameter=mm(19),length=mm(535))),
        dict(id='larger',dimensions=dict(diameter=mm(20),length=mm(550)))])
    result=calculate_stock_size(part(),r)
    assert result['selected_stock_id']=='fits'
    assert result['selected_dimensions_mm']==dict(diameter=19,length=535)


def test_undersized_catalog_does_not_fall_back_to_unsupplied_size():
    r=request(available_sizes=[dict(id='too-small',dimensions=dict(diameter=mm(17),length=mm(550)))])
    result=calculate_stock_size(part(),r)
    assert result['status']=='no_available_size' and result['scenario'] is None


def test_units_density_quantity_and_kerf_separate_from_blank():
    r=request(density=dict(value=7.85,unit='g/cm**3'),quantity=3,kerf=mm(2),cut_count=3)
    r['allowances']['radial']=dict(value=.1,unit='cm')
    result=calculate_stock_size(part(),r);m=result['mass']
    assert m['finished_part_kg']==pytest.approx(.8396748313549884)
    assert m['blank_per_part_kg']==pytest.approx(pi*9**2*534*7850/1e9)
    assert m['kerf_loss_kg']==pytest.approx(pi*9**2*2*3*7850/1e9)
    assert m['total_material_kg']==pytest.approx(3*m['blank_per_part_kg']+m['kerf_loss_kg'])


@pytest.mark.parametrize('bad',[True,-1,float('inf'),float('nan'),'1'])
def test_invalid_allowance_rejected(bad):
    r=request();r['allowances']['radial']=mm(bad)
    with pytest.raises(ValueError):calculate_stock_size(part(),r)


@pytest.mark.parametrize('case',['missing','unknown','wrong_unit','density','kerf','cuts','catalog','axis','quantity'])
def test_invalid_request_rejected(case):
    r=request()
    if case=='missing':del r['allowances']['end']
    if case=='unknown':r['allowances']['surprise']=mm(1)
    if case=='wrong_unit':r['allowances']['radial']=dict(value=1,unit='kg')
    if case=='density':r['density']=dict(value=0,unit='kg/m**3')
    if case=='kerf':r['kerf']=mm(2)
    if case=='cuts':r['cut_count']=1
    if case=='catalog':r['available_sizes']=[dict(id='x',dimensions={'x':mm(10)})]
    if case=='axis':r=request('box',axis='x')
    if case=='quantity':r['quantity']=True
    with pytest.raises(ValueError):calculate_stock_size(part(),r)


@pytest.mark.parametrize('field,value',[('valid',False),('closed_solids',False),('net_volume_mm3',None),('bounds_local_mm',{})])
def test_unusable_geometry_returns_unresolved(field,value):
    p=part();p['geometry_context'][field]=value
    r=calculate_stock_size(p,request())
    assert r['status']=='unresolved' and r['scenario'] is None


def test_general_round_envelope_requires_axis_and_contains_box():
    p=part();p['features']=[]
    assert calculate_stock_size(p,request())['status']=='unresolved'
    r=calculate_stock_size(p,request(axis='z'))
    assert r['minimum_dimensions_mm']['diameter']==pytest.approx((16**2+16**2)**.5+2)


@pytest.mark.parametrize('shape',['box','sphere','cone','pocket','hollow','l_profile','rotated'])
def test_real_cad_arbitrary_solids_box_enclosure(shape):
    import cadquery as cq
    from universal_cad_interpreter import interpret_geometry
    if shape=='box':s=cq.Workplane().box(40,30,20).val()
    elif shape=='sphere':s=cq.Workplane().sphere(20).val()
    elif shape=='cone':s=cq.Solid.makeCone(20,5,40)
    elif shape=='pocket':s=cq.Workplane().box(40,30,20).faces('>Z').workplane().rect(10,10).cutBlind(-5).val()
    elif shape=='hollow':s=cq.Workplane().circle(20).circle(10).extrude(40).val()
    elif shape=='l_profile':s=cq.Workplane().polyline([(0,0),(30,0),(30,5),(5,5),(5,20),(0,20)]).close().extrude(50).val()
    else:s=cq.Workplane().box(40,20,10).rotate((0,0,0),(1,1,1),33).val()
    adapted=adapt_part(dict(id=shape,geometry=interpret_geometry(s,shape)),source_reference='generated-test-shape')
    result=calculate_stock_size(adapted,request('box'))
    assert result['status']=='proposed',result
    assert result['blank_volume_mm3']>=s.Volume()
    b=s.BoundingBox()
    assert result['minimum_dimensions_mm']==pytest.approx(dict(x=b.xlen+2,y=b.ylen+2,z=b.zlen+2))


def test_workflow_optional_sizing_does_not_authorize_route(tmp_path):
    from test_optional_cad_reconstruction import fixture
    from domain_packs.mechanical.reconstruction import reconstruct
    from run_workflow import select_routes
    bom,inputs=fixture(tmp_path);entry=inputs['P1'][0]
    entry['adapted_part']=part();del entry['stock_scenarios'];entry['stock_sizing']=request()
    result=reconstruct(bom,cad_inputs=inputs)
    c=result['components'][0];s=c['cad_planning'][0]['stock_sizing']
    assert s['minimum_dimensions_mm']==dict(diameter=18,length=534)
    assert c['cad_planning'][0]['capabilities']['scenarios'][0]['stock']['scenario']['status']=='proposed'
    assert 'P1' not in select_routes(result['components'])[0]
