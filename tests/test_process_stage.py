import json
import os
import subprocess
import sys
from pathlib import Path
from app.services.bom_parser import parse_bom
from domain_packs.mechanical.reconstruction import reconstruct

def test_process_stage_preserves_facts_and_defers_machines(tmp_path):
    path=tmp_path/'bom.json'
    path.write_text(json.dumps([{'id':'box','description':'sheet metal enclosure','material':'aluminum','mass kg':1,'qty':3,'specification':'0.16 inch thick'}]))
    parsed=parse_bom(path);before=json.dumps(parsed,sort_keys=True)
    result=reconstruct(parsed,prepare_discovery=False)
    assert json.dumps(parsed,sort_keys=True)==before
    assert result['stage']=='manufacturing_process_reconstruction'
    assert result['machine_discovery_executed'] is False
    assert 'process_machine_requests' not in result
    assert result['summary']['source_mapping_complete']
    component=result['components'][0]
    assert component['capability_candidates']
    assert float(component['retained_mass_kg'])==1
    assert float(component['quantity_as_stated'])==3
    assert all(not s.get('machines') and not s.get('candidates') for r in component['capability_candidates'] for s in r['steps'])

def test_fresh_stage2_imports_no_parser_or_machine_discovery():
    backend=Path(__file__).resolve().parents[1]/'backend'
    code='''import sys
from domain_packs.mechanical.reconstruction import reconstruct
for name in ['app.services.bom_parser','domain_packs.mechanical.machine_workflow','domain_packs.mechanical.process_machine_lookup','app.services.brochure_discovery','app.services.description_model']:
    assert name not in sys.modules,name
'''
    result=subprocess.run([sys.executable,'-c',code],env={**os.environ,'PYTHONPATH':str(backend)},capture_output=True,text=True)
    assert result.returncode==0,result.stderr

def test_unknown_process_not_forced_from_bom_activity_text(tmp_path):
    path=tmp_path/'bom.json';path.write_text(json.dumps([{'id':'x','description':'mystery widget','material':'unobtainium','process':'laser cutting'}]))
    result=reconstruct(parse_bom(path),prepare_discovery=False)
    assert result['components'][0]['status']=='unresolved'
    assert not result['components'][0]['capability_candidates']
    assert not result['components'][0]['reference_candidates']
