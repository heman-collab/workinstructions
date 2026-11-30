import pytest

from app.core.measurements import MeasurementError, normalize_measurement, calculate_measurements

from app.services.machine_intelligence import extract_machine_specs

@pytest.mark.parametrize('value,unit,target,expected', [
    (1000,'g','kg',1), (1,'kwh','J',3600000), (550,'W','kW',.55),
    (.16,'inch','mm',4.064), (1,'L','m3',.001),
    (120,'kg/hour','kg/s',1/30), (60,'pcs/min','pieces/hour',3600),
    (1,'kWh/kg','J/g',3600), (20,'°C','K',293.15),
    (32,'degF','degC',0), (10,'delta_degC','delta_degF',18),
    (1,'MW','kW',1000), (1,'mW','W',.001), (50,'%','dimensionless',.5),
    (1,'m²','cm2',10000), (1,'bar','Pa',100000),
    (1,'Ah','coulomb',3600),
])
def test_physical_conversions(value,unit,target,expected):
    assert normalize_measurement({'value':value,'unit':unit},target)['value']==pytest.approx(expected)

@pytest.mark.parametrize('record,target', [
    ({'value':1,'unit':'kg'},'kWh'),
    ({'value':1,'unit':'kW'},'kWh'),
    ({'value':1,'unit':'pcs'},'kg'),
    ({'value':1,'unit':'kg','quantity_kind':'power'},None),
    ({'value':1,'unit':'mystery_units'},None),
    ({'value':True,'unit':'kg'},None),
    ({'value':float('inf'),'unit':'kg'},None),
    ({'value':-274,'unit':'degC'},None),
    ({'value':10,'unit':'degC','quantity_kind':'temperature_difference'},None),
    ({'value':10,'unit':'K','quantity_kind':'temperature_difference'},'degC'),
    ({'value':10,'unit':'degC'},'delta_degC'),
    ({'value':1,'unit':'m**999999'},None),
    ({'value':1,'unit':'('},None),
    ({'value':1,'unit':'m..s'},None),
    ({'value':1,'unit':'kVA'},'kW'),
    ({'value':1,'unit':'kW'},'kVA'),
])
def test_incompatible_or_invalid_inputs(record,target):
    with pytest.raises(ValueError): normalize_measurement(record,target)

def test_energy_and_runtime_dimensional_calculations():
    runtime=calculate_measurements({'value':10,'unit':'kg'}, {'value':20,'unit':'kg/hour'},
        operation='divide',target_unit='hour',result_kind='duration')
    assert runtime['value']==pytest.approx(.5)
    energy=calculate_measurements({'value':4,'unit':'kW','role':'electrical_input'},
        {'value':runtime['value'],'unit':runtime['unit']},operation='multiply',target_unit='kWh',result_kind='energy')
    assert energy['value']==pytest.approx(2)
    assert energy['calculation']['operands'][0]['original']['role']=='electrical_input'
    with pytest.raises(MeasurementError):
        calculate_measurements({'value':1,'unit':'kg'},{'value':0,'unit':'s'},operation='divide')

def test_semantic_ambiguity_and_attribution_retained():
    result=normalize_measurement({'value':10,'unit':'N*m','source':{'page':3},'subject_id':'M1'})
    assert result['quantity_kind'] is None
    assert set(result['possible_quantity_kinds'])=={'torque','energy'}
    assert result['original']['source']=={'page':3}
    assert normalize_measurement({'value':5,'unit':'kVA'})['quantity_kind']=='apparent_power'
    with pytest.raises(MeasurementError):
        calculate_measurements({'value':1,'unit':'kW','role':'motor_output'},
            {'value':1,'unit':'kW','role':'electrical_input'},operation='add')

def test_brochure_candidates_use_shared_measurements():
    fields=extract_machine_specs('Installed power 550 W\nThroughput 120 kg/h\nBatch size 20 kg','MODEL-1','OEM.pdf')['extracted_fields']
    power=fields['power'][0]['measurement']
    assert power['value']==pytest.approx(.55)
    assert power['quantity_kind']=='power'
    assert power['original']['source']['reference']=='OEM.pdf'
    assert power['original']['source']['attribution']=='document_candidate_unverified'
    assert fields['throughput'][0]['measurement']['quantity_kind']=='mass_flow'
