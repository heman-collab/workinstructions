from pathlib import Path
import json, sys, time
from hashlib import sha256
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from work_instruction.standalone import Store, read_json, write_json
root=Path(__file__).resolve().parents[1]
cad=Path('C:/Users/himan/Downloads/Stonair/CAD/Roller conveyor/Rev. 1A/Creo/step/assyconveyora_asm.stp')
bom=root/'Conveyor_A_Mechanical_BOM.xlsx'
inputs=root/'Conveyor_A_Engineering_Inputs.json'
evidence=root/'docs'/'conveyor_factory_acceptance'
evidence.mkdir(exist_ok=True)
store=Store(root/'outputs'/'conveyor-factory-acceptance')
try:
    with cad.open('rb') as stream: job=store.create(cad.name,stream,cad.stat().st_size)
    write_json(evidence/'active-run.json',{'job_id':job['id'],'store':str(store.root)})
    store.executor.submit(lambda:None).result()
    imported=store.get(job['id'])
    print('IMPORT',json.dumps(imported),flush=True)
    assert imported['status']=='ready',imported
    assert imported['summary']['instance_count']==9
    with bom.open('rb') as stream: upload=store.capture_bom(job['id'],bom.name,stream,bom.stat().st_size)
    revision=store.start_workflow(job['id'],{'bom_upload_id':upload['id'],'inputs':read_json(inputs)})
    target=store.folder(job['id'])/revision['id']
    write_json(evidence/'active-run.json',{'job_id':job['id'],'revision_id':revision['id'],'directory':str(target)})
    print('WORKFLOW',str(target),flush=True)
    store.executor.submit(lambda:None).result()
    final=store.get(job['id'])['revisions'][-1]
    report=read_json(target/'workflow-status.json')
    result={'schema_version':'conveyor-factory-acceptance/1','scope':'Fresh actual STEP upload, matching BOM capture and supplied engineering inputs through standalone Store and native coordinator; no browser automation or physical factory trial.', 'job_id':job['id'],'revision_id':revision['id'],'directory':str(target),'sources':{p.name:sha256(p.read_bytes()).hexdigest() for p in (cad,bom,inputs)},'instance_count':imported['summary']['instance_count'],'status':report['status'],'coordinator_scope':report.get('coordinator_scope'),'artifact':report.get('artifact'),'release_authorized':report['release_authorized'],'blockers':report.get('missing',[]),'issues':report.get('issues',[]),'stages':report['stages']}
    write_json(evidence/'acceptance-result.json',result)
    print('RESULT',json.dumps(result),flush=True)
finally:
    store.executor.shutdown(wait=True)
