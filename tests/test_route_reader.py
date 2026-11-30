import importlib.util
from pathlib import Path
import pytest
spec=importlib.util.spec_from_file_location('route_reader',Path(__file__).resolve().parents[1]/'route_reader.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def op(**kw):
    return dict(operation_id='o1',part_id='p1',part_name='Part',process_name='thread_rolling',**kw)

def test_process_distinctions():
    assert m.normalize_process('roll threading')['canonical']=='thread rolling'
    assert m.normalize_process('thread_cutting')['canonical']=='thread cutting'
    assert m.normalize_process('thread grinding')['canonical']=='thread grinding'
    assert m.normalize_process('unknown future process')['canonical']=='unknown future process'

def test_units_missing_and_no_mutation():
    d={'operations':[op(requirements={'dimensions':{'thickness':{'value':0.16,'unit':'inch','quantity_kind':'length'}},'quantity':{'value':12},'production_target':{'value':4,'unit':'kg/hour','quantity_kind':'mass_flow'}})]}
    r=m.normalize_route(d)['operations'][0]
    assert r['requirements']['dimensions']['thickness']['normalized']['value']==pytest.approx(.004064)
    assert r['requirements']['quantity']['status']=='unknown'
    assert r['requirements']['material'] is None
    assert d['operations'][0]['requirements']['dimensions']['thickness']['unit']=='inch'
    assert r['dependencies'] is None

def test_unknown_units_and_wrong_dimensions():
    r=m.normalize_route({'operations':[op(requirements={'dimensions':{'width':{'value':3,'unit':'kg','quantity_kind':'length'},'other':{'value':2,'unit':'mystery_unit'}}})]})
    assert all(v['status']=='unresolved' for v in r['operations'][0]['requirements']['dimensions'].values())

def test_dependencies():
    d={'operations':[op(dependencies=['o2']),dict(operation_id='o2',dependencies=['o1'],process_name='cut')]}
    assert m.normalize_route(d)['dependency_issues'][0]['reason']=='dependency_cycle'
    assert m.normalize_route({'operations':[op(dependencies=['missing'])]})['dependency_issues'][0]['reason']=='unresolved_dependency'
    with pytest.raises(ValueError):m.normalize_route({'operations':[op(),op()]})

def test_route_scoping():
    assert len(m.normalize_route({'operations':[op(route_id='a'),op(route_id='b')]})['operations'])==2

def test_stage2_actual():
    import json
    p=Path(__file__).resolve().parents[1]/'outputs/stage2-test2/02_manufacturing_processes.json'
    d=json.loads(p.read_text(encoding='utf-8'));r=m.normalize_route(d)
    expected=sum(len(route.get('steps',[])) for c in d['components'] for key in ['reference_candidates','capability_candidates'] for route in c[key])
    assert len(r['operations'])==expected==323
    assert not r['dependency_issues']
    first=r['operations'][0]
    assert first['dependencies'] is None # ordered prose reference is not an explicit dependency DAG
    assert first['requirements']['retained_mass']['normalized']['value']==224.928
    assert first['requirements']['production_target'] is None
    assert r['source_document']==d

def test_unstructured_measurement_stays_unresolved():
    r=m.normalize_route({'operations':[op(requirements={'dimensions':{'diameter':10}})]})['operations'][0]
    assert any(g['path']=='requirements.dimensions.diameter' for g in r['unresolved'])
