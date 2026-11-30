import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from engineering_evidence import MachineEvidence, compatibility
from app.services.specification_attribution import attribute_specifications

def parse(value, label='Max. Working Area', model='ST-FC3030'):
    return attribute_specifications(selected_model='ST-FC3030', pages=[{
        'page':1, 'tables':[{'rows':[['Parameter',model],[label,value]]}]}])

@pytest.mark.parametrize('value,label', [('300mm x 200mm','Max. Working Area'),
    ('300 × 200 mm','Max. Cutting Area'),('300 x 200','Max. Working Area (mm)')])
def test_area_dimensions(value,label):
    specs=parse(value,label)['specifications']
    assert {s['role']:s['measurement']['value'] for s in specs} == {'workpiece_length':.3,'workpiece_width':.2}
    assert all(s['quote']==f'{label}: {value}' for s in specs)

@pytest.mark.parametrize('value,label,model', [
    ('300mm x 200mm','Machine dimensions','ST-FC3030'),
    ('300mm x 200mm optional','Max. Working Area','ST-FC3030'),
    ('300mm x 200mm','Max. Working Area','ST-FC9999'),
    ('300 x 200','Max. Working Area','ST-FC3030')])
def test_do_not_invent_envelope(value,label,model):
    assert not parse(value,label,model)['specifications']

@pytest.mark.parametrize('text,config,expected', [
    ('ST-FC3030 supported materials: aluminum',None,'supported'),
    ('ST-FC9999 supported materials: aluminum',None,'unresolved'),
    ('ST-FC3030\nSupported materials: aluminum',None,'unresolved'),
    ('ST-FC3030 supported materials: aluminum','other','unresolved'),
    ('ST-FC3030 not suitable for aluminum',None,'contradicted')])
def test_material_handoff_without_numeric_parameters(tmp_path,text,config,expected):
    machine={'manufacturer':'STYLECNC','model':'ST-FC3030','technical_sources':[
        {'text':text,'configuration':config,'source':{'url':'https://oem.example/model'}}]}
    params,gaps,sources=MachineEvidence(tmp_path,allow_network=False).parameters(machine)
    operation={'requirements':{'material':'Aluminium'}}
    checks=compatibility(operation,machine,params,technical_evidence=sources)
    material=next(c for c in checks if c['requirement']=='material')
    assert material['status']==expected
    if expected in ('supported','contradicted'):
        assert material['evidence'][0]['url']=='https://oem.example/model'

def test_working_range_and_power_variants(tmp_path):
    rows=[['','ENSIS-3015RIe'],['Laser power (W)','3000','6000','9000'],
          ['Working range X x Y (mm)','3070 x 1550'],
          ['Material thickness (max.)**:','','',''],['- Aluminium (mm)','12','25','25'],
          ['- Mild steel (mm)','25','25','25']]
    machine={'manufacturer':'AMADA','model':'ENSIS-3015RIe','technical_sources':[
        {'text':'ENSIS-3015RIe','pages':[{'page':1,'tables':[{'rows':rows}]}],
         'configuration':None,'source':{'url':'https://oem.example/spec'}}]}
    params,_,sources=MachineEvidence(tmp_path,allow_network=False).parameters(machine)
    assert params['max_length']['value']==pytest.approx(3.07)
    assert params['max_width']['value']==pytest.approx(1.55)
    assert 'max_thickness' not in params
    for material,thickness,expected in [('Aluminium',4,'indicated'),('Aluminium',20,'unresolved'),('Copper',4,'unresolved')]:
        op={'requirements':{'material':material,'dimensions':{'thickness':{'value':thickness,'unit':'mm'}}}}
        check=next(c for c in compatibility(op,machine,params,sources) if c['requirement']=='thickness')
        assert check['status']==expected
        if expected=='indicated':
            assert [(v['laser_power_w'],v['value']) for v in check['configuration_limits']]==[(3000,12),(6000,25),(9000,25)]

def test_sentence_scope_does_not_inherit_model():
    from app.services.machine_suitability import text_compatibility
    tail=' Unrelated catalogue descriptions.'*100
    assert text_compatibility('ST-FC3030','aluminum',['ST-FC3030 supported materials: aluminum.'+tail],{})['status']=='supported'
    assert text_compatibility('ST-FC3030','aluminum',['ST-FC3030 specifications. Supported materials: aluminum.'+tail],{})['status']=='unresolved'
