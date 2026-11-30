import json
import pytest
from app.services.bom_parser import parse_bom
from app.core.measurements import normalize_measurement
from domain_packs.mechanical.machine_workflow import _constraints

def row(tmp_path, **fields):
    path=tmp_path/'bom.json'
    path.write_text(json.dumps([{'id':'A','description':'enclosure','material':'aluminum',**fields}]))
    return parse_bom(path)['rows'][0]

@pytest.mark.parametrize('field,value,expected',[
    ('Weight (lb)',2,0.90718474), ('mass_mg',1000,.001),
    ('Mass [tonne]',1,1000), ('mass','2.2 lb',.997903214),
    ('weight','1/2 kg',.5), ('weight','1 1/2 kg',1.5),
    ('weight','5e2 g',.5),
])
def test_mass_units_in_headers_or_values(tmp_path,field,value,expected):
    result=row(tmp_path,**{field:value})
    assert float(result['stated_mass_kg'])==pytest.approx(expected)
    assert result['raw_fields'][field]==value
    assert result['measurements']['normalized']['mass']['dimensions']=={'mass':1}

def test_units_in_separate_columns_and_downstream_dimensions(tmp_path):
    result=row(tmp_path,weight=2,**{'mass unit':'lb','Thickness':'0.16 inch','Length (cm)':25})
    assert float(result['stated_mass_kg'])==pytest.approx(.90718474)
    assert _constraints(result)['thickness_mm']==pytest.approx(4.064)
    assert _constraints(result)['length_mm']==pytest.approx(250)
    assert 'sha256:' in result['measurements']['normalized']['thickness']['original']['source']['reference']

def test_per_item_mass_times_count_and_total_not_multiplied_again(tmp_path):
    result=row(tmp_path,**{'Unit mass (oz)':4,'Quantity':'3 pcs'})
    assert float(result['stated_mass_kg'])==pytest.approx(.3401942775)
    assert result['measurements']['mass_derivation']['calculation']['operation']=='multiply'
    total=row(tmp_path,**{'Total mass (lb)':2,'Quantity':10})
    assert float(total['stated_mass_kg'])==pytest.approx(.90718474)

def test_incompatible_mass_force_and_missing_units_remain_unresolved(tmp_path):
    for values in [{'mass':'5 lbf'},{'mass':5},{'mass':'1 ton'}, {'mass':'1,5 kg'}, {'mass':True}]:
        result=row(tmp_path,**values)
        assert result['stated_mass_kg'] is None
        assert result['measurements']['issues']

def test_equivalent_mass_columns_and_conflicts(tmp_path):
    result=row(tmp_path,**{'mass_kg':1,'weight_g':1000})
    assert float(result['stated_mass_kg'])==1
    assert not result['measurements']['issues']
    result=row(tmp_path,**{'mass_kg':1,'weight_lb':3})
    assert result['stated_mass_kg'] is None
    assert 'conflicting_mass_fields' in result['gaps']
    result=row(tmp_path,**{'mass_kg':'1 lb'})
    assert result['stated_mass_kg'] is None

def test_count_is_distinct_from_physical_quantity(tmp_path):
    result=row(tmp_path,**{'Unit mass (kg)':2,'Quantity':'3 m'})
    assert result['stated_mass_kg'] is None
    assert result['measurements']['normalized']['quantity']['quantity_kind']=='length'
    assert 'unit_mass_requires_quantity' in result['gaps']

def test_quantity_uom_does_not_override_explicit_mass_header(tmp_path):
    result=row(tmp_path,mass_kg=1,qty=2,unit='each')
    assert float(result['stated_mass_kg'])==1
    assert result['measurements']['normalized']['quantity']['value']==2

def test_area_volume_density_temperature_and_prefix_case(tmp_path):
    result=row(tmp_path,**{'Area (cm²)':100,'Volume (L)':2,'Density (g/cm3)':2.7,
        'Temperature (°C)':-5,'Pressure (MPa)':1,'Power (mW)':1})
    p=result['measurements']['normalized']
    assert p['area']['value']==pytest.approx(.01)
    assert p['volume']['value']==pytest.approx(.002)
    assert p['density']['value']==pytest.approx(2700)
    assert p['temperature']['value']==pytest.approx(268.15)
    assert p['pressure']['value']==pytest.approx(1e6)
    assert p['power']['value']==pytest.approx(1e-6)
    assert 'M^' in p['density']['dimension_formula']

def test_bad_dimension_not_reinterpreted_by_downstream(tmp_path):
    result=row(tmp_path,**{'thickness_mm':'2 kg'})
    with pytest.raises(ValueError):_constraints(result)

def test_no_energy_from_mass_and_no_mass_from_volume_without_density(tmp_path):
    result=row(tmp_path,**{'Volume (L)':3})
    assert result['stated_mass_kg'] is None
    with pytest.raises(ValueError):normalize_measurement({'value':3,'unit':'kg'},'kWh')

def test_xlsx_uses_same_unit_path_and_flags_formula(tmp_path):
    from openpyxl import Workbook
    book=Workbook();sheet=book.active
    sheet.append(['id','description','Weight (lb)','Thickness (inch)'])
    sheet.append(['P1','panel',2,.16]);sheet.append(['P2','panel','=2+2',.2])
    path=tmp_path/'bom.xlsx';book.save(path)
    rows=parse_bom(path)['rows']
    assert float(rows[0]['stated_mass_kg'])==pytest.approx(.90718474)
    assert rows[1]['stated_mass_kg'] is None
    assert rows[1]['measurements']['issues']
