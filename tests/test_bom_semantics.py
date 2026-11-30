import json
from copy import deepcopy
import pytest
from app.services.bom_parser import parse_bom
from app.services.description_model import validate_interpretation
from domain_packs.ev_battery.universal_battery import classify_battery, identify_materials

@pytest.mark.parametrize('name',['LFP','NiMH','lead-acid','sodium-ion','vanadium redox flow'])
def test_restored_chemistry(name):
    assert classify_battery(name)['status']=='classified'

def test_restored_negative_and_unknown():
    assert classify_battery('not LFP')['classification'] is None
    assert classify_battery('mystery chemistry')['classification'] is None
    assert identify_materials([{'component_id':'x','declared_material_label':'LiFePO4'}])['component_results'][0]['selected_material']

class FakeModel:
    identity={'provider':'test_fixture','model':'test_only_not_actual_ai'}
    def __init__(self):self.calls=[]
    def interpret(self,payload):
        self.calls.append(deepcopy(payload))
        text=payload['text_fields']['description']
        return {'meaning':'Model fixture interpretation','claims':[{'attribute':'assembly_role','value':'seal',
            'basis':'inferred','field':'description','quote':text,'explanation':'Fixture only'}],
            'quantity_interpretation':'Use supplied row mass; no allocation inferred','ambiguities':['Formulation unspecified']}

def parse(tmp_path, rows, model=None):
    path=tmp_path/'bom.json';path.write_text(json.dumps(rows))
    return parse_bom(path,description_model=model)

def test_general_model_path_qty_and_dedup(tmp_path):
    model=FakeModel()
    rows=[{'id':str(i),'description':'custom fluoropolymer diaphragm','material':'novel formulation','qty':2,'mass kg':3} for i in range(2)]
    parsed=parse(tmp_path,rows,model)
    assert len(model.calls)==1
    assert parsed['description_understanding_summary']['cache_hits']==1
    for row in parsed['rows']:
        assert float(row['stated_mass_kg'])==3
        assert float(row['fields']['quantity'])==2
        understanding=row['description_understanding']
        assert understanding['semantic_interpretation']['status']=='model_candidate'
        assert understanding['knowledge_support']['material']['status']=='unresolved'
        assert understanding['quantity_context']['stated_mass_kg']==row['stated_mass_kg']

def test_hallucinated_quote_rejected(tmp_path):
    class Bad(FakeModel):
        def interpret(self,p):
            r=super().interpret(p);r['claims'][0]['quote']='absent';return r
    parsed=parse(tmp_path,[{'description':'mystery','mass kg':5}],Bad())
    assert parsed['rows'][0]['description_understanding']['semantic_interpretation']['status']=='model_output_rejected'
    assert float(parsed['rows'][0]['stated_mass_kg'])==5

def test_unavailable_model_stops_repeated_calls(tmp_path):
    class Down(FakeModel):
        def interpret(self,p):self.calls.append(p);raise OSError('offline')
    model=Down()
    p=parse(tmp_path,[{'description':'a'},{'description':'b'}],model)
    assert len(model.calls)==1
    assert p['description_understanding_summary']['statuses']=={'model_unavailable':2}

def test_no_configuration_does_not_claim_ai(tmp_path,monkeypatch):
    monkeypatch.setenv('STONAIR_DESCRIPTION_MODEL','none')
    p=parse(tmp_path,[{'description':'LFP powder','material':'LiFePO4','qty':10}])
    u=p['rows'][0]['description_understanding']
    assert u['semantic_interpretation']['status']=='model_not_configured'
    assert u['quantity_context']['stated_mass_kg'] is None
    assert u['knowledge_support']['chemistry']['status']=='classified'

def test_schema_forbids_model_quantity_overwrite():
    r=FakeModel().interpret({'text_fields':{'description':'test'}})
    r['stated_mass_kg']=500
    with pytest.raises(ValueError):validate_interpretation(r,{'description':'test'})
