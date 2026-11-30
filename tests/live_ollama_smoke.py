import sys,json,time
from pathlib import Path
sys.path.insert(0,str(Path('giga factory 6').resolve()))
import process_engineering_agent as m
source={'operations':[{'operation_id':'sheet-1','part_id':'panel-1','part_name':'Sheet panel','process_name':'Laser cut outline, then deburr edges','dependencies':[],'requirements':{'material':'Aluminum 6061','dimensions':{'thickness':{'value':1.5,'unit':'mm','quantity_kind':'length'}},'quantity':{'value':10,'unit':'pcs','quantity_kind':'count'}}}]}
model=m.configured_model();start=time.perf_counter();r=m.engineer_route(source,model)
folder=Path('giga factory 6/outputs/ollama-smoke');folder.mkdir(parents=True,exist_ok=True)
(folder/'plan.json').write_text(json.dumps(r,indent=2),encoding='utf-8')
print(json.dumps({'status':r['status'],'seconds':round(time.perf_counter()-start,2),'operations':[(x['name'],[f['name'] for f in x['equipment_families']]) for x in r['operations']],'metrics':model.last_metrics}))
