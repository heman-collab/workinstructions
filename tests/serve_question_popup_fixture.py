"""Isolated UI test server; native execution deliberately queued, never approved."""
import sys,uuid,json,shutil,os
from pathlib import Path
from hashlib import sha256
from io import BytesIO
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from work_instruction import standalone as app
root=Path(__file__).resolve().parents[1]
store=app.Store(root/'outputs'/'question-popup-qa'/uuid.uuid4().hex)
store.executor.submit=lambda *args,**kwargs:None
key=uuid.uuid4().hex;folder=store.root/key;folder.mkdir()
active=json.loads((root/'docs/conveyor_factory_acceptance/active-run.json').read_text(encoding='utf-8'));source=Path(active['directory'])
for name in ('source.step','cad-interpretation.json'):shutil.copyfile(source/name,folder/name)
cad=app.read_json(folder/'cad-interpretation.json')
app.write_json(folder/'job.json',{'id':key,'name':'Question popup QA','status':'ready','message':'QA imported source','created':'2026-11-28T00:00:00Z','revisions':[],'summary':cad['summary'],'geometry_status':'geometry_ready','source_sha256':sha256((folder/'source.step').read_bytes()).hexdigest(),'cad_report_sha256':sha256((folder/'cad-interpretation.json').read_bytes()).hexdigest()})
b=b'Part number,Qty / assembly\npart,1\n';upload=store.capture_bom(key,'bom.csv',BytesIO(b),len(b))
fixture_inputs={'title':'Original QA inputs'}
if os.environ.get('WI_TEST_OPS_ANSWERED'):fixture_inputs['owners']={'ops_context':{'request':{'reference_documents':'unavailable_generate'}}}
r=store.start_workflow(key,{'inputs':fixture_inputs,'bom_upload_id':upload['id']})
stages=[{'owner':'cad_task_mates','status':'needs_information','missing':['Supply settings <test>']},{'owner':'ops_context','status':'reported','native_status':'needs_information'}]
if os.environ.get('WI_TEST_GENERAL'):stages=[{'owner':'workplace_context','status':'needs_information','missing':['Supply as_of']} ]
if os.environ.get('WI_TEST_OPS'):stages=[{'owner':'ops_context','status':'needs_information','missing':['Supply inputs, declarations']}]
information=[{'state':'open','question':{'question_id':'qa','revision':'1','question':'Which source confirms this value? <img src=x onerror=alert(1)>','requesting_owner':'plan_contract','acceptance_basis':'Provide original evidence','expected_type':'text'}}]
if os.environ.get('WI_TEST_OPS_ANSWERED'):information=[]
if os.environ.get('WI_TEST_CONNECTIONS'):
    stages=[{'owner':'wi_interfaces','status':'needs_information','issues':['Record reference requires a native versioned record']}];information=[]
store.revise(key,r['id'],status='running' if os.environ.get('WI_TEST_RUNNING') else 'needs_information',stages=stages,information=information)
app.write_json(folder/r['id']/'workflow-status.json',{'stages':stages,'information':information,'status':'needs_information'})
if os.environ.get('WI_TEST_REVIEW'):
    for name in ('instructions.html','instructions.json'):
        shutil.copyfile(root/'outputs'/'review-renderer-test'/name,folder/r['id']/name)
if os.environ.get('WI_TEST_LIVE'):
    import threading
    control=store.controls[(key,r['id'])]
    store.revise(key,r['id'],progress_percent=24)
    def resume_fixture():
        control.wait_for_answers('wi_interfaces' if os.environ.get('WI_TEST_CONNECTIONS') else 'ops_context' if os.environ.get('WI_TEST_OPS') else 'cad_task_mates')
        completed=[{'owner':'cad_task_mates','status':'reported'}]
        app.write_json(folder/r['id']/'workflow-status.json',{'stages':completed,'information':[],'status':'needs_information'})
        store.revise(key,r['id'],status='needs_information',stages=completed,information=[],progress_percent=28)
        control.finished=True
    threading.Thread(target=resume_fixture,daemon=True).start()
server=app.Server(('127.0.0.1',8792),store)
print('READY http://127.0.0.1:8792',flush=True)
try:server.serve_forever()
finally:server.server_close();store.executor.shutdown(wait=True)

