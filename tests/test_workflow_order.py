import json
from pathlib import Path
import sys

from run_workflow import run, ROOT


def test_route_selection_keeps_explicit_and_reference_priority():
    from run_workflow import select_routes
    components=[{'component_id':'P1','reference_candidates':[{}],
                 'capability_candidates':[{},{}]},
                {'component_id':'P2','reference_candidates':[], 'capability_candidates':[]}]
    chosen,basis=select_routes(components)
    assert chosen=={'P1':'P1:reference_candidates:0'}
    assert basis=={'P1':'first_reference_candidate_pending_review','P2':'no_candidate_route'}
    chosen,basis=select_routes(components,{'P1':'P1:capability_candidates:1'})
    assert chosen=={'P1':'P1:capability_candidates:1'}
    assert basis['P1']=='caller_selected'


def test_capability_only_route_reaches_flowline_without_losing_scope(tmp_path):
    from run_workflow import run_flowline
    scope={'status':'scope_incomplete','requirements':[{'kind':'material_state',
           'requirement':'T6','status':'unresolved','reason':'Incoming stock condition unknown'}]}
    component={'component_id':'PLATE','description':'Aluminium mounting plate',
               'quantity_as_stated':1,'retained_mass_kg':0.2,
               'interpretation':{'effective_material':'aluminium 6061-T6'},
               'reference_candidates':[],
               'capability_candidates':[
                   {'scope_coverage':scope,'steps':[{'step_id':'cut','process':'laser cut','requires':[],
                                                   'sequence':1}]},
                   {'steps':[{'step_id':'waterjet','process':'waterjet','requires':[],'sequence':1}]}]}
    saved={}
    result=run_flowline({'components':[component]},tmp_path,lambda name,data:saved.update({name:data}))
    document=saved['05_flowline_input.json']
    assert document['planner_input']['selected_routes']=={'PLATE':'PLATE:capability_candidates:0'}
    assert document['route_selection_basis']=={'PLATE':'first_capability_candidate_pending_review'}
    operations=document['planner_input']['process_engineering']['operations']
    assert [o['operation_id'] for o in operations]==['cut']
    assert operations[0]['route_scope']==scope
    assert len(document['operation_contracts'])==1
    assert document['planner_input']['final_demands'][0]['quantity']=={'value':0.2,'unit':'kg'}
    assert result['product_status']!='complete_product'
    assert all(h.startswith('Not a complete-product result') for h in result['headline'].values())

def test_process_first_no_operation_or_energy_side_branch(tmp_path):
    bom=tmp_path/'bom.csv'
    bom.write_text('id,description,material,mass_kg,qty\nN1,sheet metal enclosure,aluminum 6061,1,2\n')
    calls=[]
    def discover(request):
        assert request['process'] and request['source_ids']
        assert request['route_reference']['component_id']
        assert (tmp_path/'out/02_reconstructed_processes.json').exists()
        calls.append(request)
        return {'status':'no_verified_oem_brochure','machines':[], 'attempts':[]}
    result=run(bom,tmp_path/'out',live=True,discovery=discover)
    assert calls
    assert result['brochure_route_links']==0
    assert not result['energy_stage_enabled'] and not result['operation_agent_enabled']
    assert 'app.services.machine_operation_agent' not in sys.modules
    assert 'app.services.energy_physics' not in sys.modules
    assert 'app.services.government_energy' not in sys.modules
    assert not json.loads((tmp_path/'out/04_public_brochures.json').read_text())

def test_offline_never_calls_network_and_partial_scope_is_explicit(tmp_path):
    bom=tmp_path/'bom.csv'
    bom.write_text('id,description,material,mass_kg\nA,bolt,steel,1\n')
    def forbidden(_):
        raise AssertionError('Offline path attempted network discovery')
    result=run(bom,tmp_path/'out',discovery=forbidden,max_requests=1)
    assert result['submitted_route_requests']==1
    assert len(result['unsubmitted_request_ids'])==result['process_requests']-1
    rows=json.loads((tmp_path/'out/03_machine_discovery.json').read_text())
    assert rows[0]['status']=='not_run_offline'

def test_no_old_checkout_modules_are_needed():
    # The interpreter may be the old venv; application code must be Test 5 only.
    for name,module in list(sys.modules.items()):
        if name.startswith(('app.','domain_packs.')) and getattr(module,'__file__',None):
            assert Path(module.__file__).resolve().is_relative_to(ROOT/'backend'), name


BRACKETS='id,description,material,mass_kg,qty\nB1,Mounting bracket; bent sheet; 2 mm thick,carbon steel,0.35,4\nB2,Mounting bracket; bent sheet; 3 mm thick,carbon steel,0.5,\n'


def test_new_bom_runs_end_to_end_and_names_parts_without_quantity(tmp_path):
    bom=tmp_path/'bom.csv';bom.write_text(BRACKETS)
    result=run(bom,tmp_path/'out',flowline=True)
    assert [s['file'] for s in result['stages']][-2:]==['05_flowline_input.json','06_flowline_result.json']
    assert (tmp_path/'out/07_flowline_report.txt').exists()
    flow=result['flowline']
    assert flow['process_decomposition']['status']=='not_run' and flow['machine_search']=='not_run_offline'
    assert all(h.startswith('Not a complete-product result') for h in flow['headline'].values())
    assert [m['part'] for m in flow['missing_quantity']]==['Mounting bracket; bent sheet; 3 mm thick']
    demands=json.loads((tmp_path/'out/05_flowline_input.json').read_text(encoding='utf-8'))['planner_input']['final_demands']
    assert sorted(str(d['quantity']) for d in demands)==sorted([str({'value':1.4,'unit':'kg'}),'None'])


def test_live_flowline_searches_machines_and_meters_the_model(tmp_path,monkeypatch):
    import manufacturing_engineer
    bom=tmp_path/'bom.csv';bom.write_text(BRACKETS)
    asked=[]
    class Search:
        def __init__(self,folder,model=None,**kw):self.folder=folder
        def family(self,operation,family):
            asked.append(family['name']);return {'status':'unresolved','candidates':[],'attempts':[],'gaps':['stub search']}
    class Model:
        identity={'provider':'fixture','model':'stub'}
        def structured(self,payload,schema,instructions):
            return {'operations':[{'name':payload['source_process'],'intended_transformation':None,'depends_on':[],'basis':'inferred',
                'source_quote':None,'assumptions':['Kept as one step'],'unresolved':[],'equipment_families':[{'name':'Press brake',
                'required_capability':'Bend sheet','rationale':'Bending','assumptions':['Sheet within press capacity']}]}]}
    monkeypatch.setattr(manufacturing_engineer,'Discovery',Search)
    flow=run(bom,tmp_path/'out',live=True,flowline=True,process_model=Model(),
             discovery=lambda request:{'status':'no_verified_oem_brochure','machines':[],'attempts':[]})['flowline']
    assert flow['machine_search']=='live' and 'Press brake' in asked
    assert flow['model_calls']['stages']['process_engineering']['calls']>=1


def test_configured_process_model_failure_is_not_silently_replaced(tmp_path):
    import pytest
    bom=tmp_path/'bom.csv';bom.write_text(BRACKETS)
    class Broken:
        identity={'provider':'fixture','model':'broken'}
        def structured(self,payload,schema,instructions):raise RuntimeError('model unavailable')
    with pytest.raises(RuntimeError,match='model unavailable'):
        run(bom,tmp_path/'out',flowline=True,process_model=Broken())
