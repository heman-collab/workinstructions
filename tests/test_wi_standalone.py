"""Standalone transport and real graph/converter/renderer integration regressions."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from work_instruction import standalone as app


@pytest.fixture
def cad_case(tmp_path):
    source=tmp_path/'source.step'
    source.write_bytes(b'ISO-10303-21; test fixture; END-ISO-10303-21;')
    matrix=[[1.,0.,0.,0.],[0.,1.,0.,0.],[0.,0.,1.,0.],[0.,0.,0.,1.]]
    cad={'source':{'sha256':sha256(source.read_bytes()).hexdigest()},
        'parts':[{'id':'part-a','geometry':{'status':'measured','issues':[]}}],
        'instances':[{'id':'occ-a','name':'Frame <A>','part_id':'part-a','placement_world':matrix}]}
    data={'record_id':'authoring-test','revision':'1','title':'QA <draft>', 'author':'Test author',
          'scope':'One synthetic fixture occurrence', 'source_notes':'Test-only declaration; no production approval',
          'scope_occurrence_ids':['occ-a'],'confirm_authored_order':True,'text_only':True,
          'steps':[{'title':'Inspect frame','kind':'inspect','method':'Inspect <frame> per authored test criteria',
                    'occurrences':[{'occurrence_id':'occ-a','role':'reference'}],
                    **{c:{'disposition':'supplied','text':'Test authored '+c} for c in app.CATEGORIES if c!='method'}}]}
    return source,cad,data


def test_native_end_to_end_and_exact_provenance(tmp_path,cad_case):
    source,cad,data=cad_case
    out=tmp_path/'revision';out.mkdir()
    result=app.compile_authored(cad,source,out,data)
    assert result['status']=='draft_pending_checks' and result['profile']=='authored_manual_draft'
    assert result['preview_only'] and result['coordinator_scope']['requested_completion']=='blocked'
    assert result['release_authorized'] is False
    recipe=app.read_json(out/'recipe.json')
    assert recipe['request']['graph']['status']=='valid'
    assert recipe['handoff']['recipe']['origin']=='manual_worksheet'
    occurrence=recipe['handoff']['catalogue']['model']['inputs']['occurrences'][0]
    assert occurrence['occurrence_id']=='occ-a' and occurrence['placement']['matrix'][0]==1.
    page=(out/'instructions.html').read_text(encoding='utf-8')
    assert '&lt;frame&gt;' in page and '<frame>' not in page
    assert 'Selected CAD parts: Frame &lt;A&gt; [reference]' in page
    assert 'Test authored acceptance' in page and 'not supplied' in page
    assert (out/'authoring.json').is_file() and (out/'render-result.json').is_file()


@pytest.mark.parametrize('defect',['missing','blank-not-required','unknown-occurrence','double-consumption','omitted-scope'])
def test_native_gates_block_incomplete_or_conflicting_drafts(tmp_path,cad_case,defect):
    source,cad,data=cad_case
    if defect=='missing': data['steps'][0]['tools']['disposition']='missing'
    if defect=='blank-not-required': data['steps'][0]['tools']={'disposition':'not_required','text':''}
    if defect=='unknown-occurrence': data['steps'][0]['occurrences'][0]['occurrence_id']='invented'
    if defect=='double-consumption':
        data['steps'][0]['occurrences'][0]['role']='introduced'
        data['steps'].append(json.loads(json.dumps(data['steps'][0])))
    if defect=='omitted-scope':
        cad['instances'].append({**cad['instances'][0],'id':'occ-b'})
        data['scope_occurrence_ids'].append('occ-b')
    out=tmp_path/'revision';out.mkdir()
    result=app.compile_authored(cad,source,out,data)
    assert result['status']=='blocked' and result['issues']
    if defect=='missing': assert any('missing tools' in issue for issue in result['issues'])
    assert not (out/'instructions.html').exists()


def test_changed_source_and_unconfirmed_scope_reject(tmp_path,cad_case):
    source,cad,data=cad_case
    out=tmp_path/'revision';out.mkdir()
    source.write_bytes(b'changed')
    with pytest.raises(ValueError,match='changed'):app.compile_authored(cad,source,out,data)
    data['confirm_authored_order']=False
    with pytest.raises(ValueError,match='Confirm'):app.compile_authored(cad,source,out,data)


def test_scope_subset_preserves_excluded_parts_as_known_gap(tmp_path,cad_case):
    source,cad,data=cad_case
    cad['instances'].append({**cad['instances'][0],'id':'occ-b'})
    out=tmp_path/'revision';out.mkdir()
    assert app.compile_authored(cad,source,out,data)['status']=='draft_pending_checks'
    assert '1 CAD occurrences excluded' in (out/'instructions.html').read_text(encoding='utf-8')


@pytest.fixture
def server(tmp_path):
    store=app.Store(tmp_path/'runs')
    server=app.Server(('127.0.0.1',0),store)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield server,store
    server.shutdown();server.server_close();thread.join();store.executor.shutdown(wait=True)


def request(server,path,body=None,headers=None):
    url=f'http://127.0.0.1:{server.server_port}'+path
    try:
        with urlopen(Request(url,data=body,headers=headers or {}),timeout=15) as response:
            return response.status,response.read(),dict(response.headers)
    except HTTPError as exc:
        with exc:return exc.code,exc.read(),dict(exc.headers)


def test_local_transport_origin_token_paths_and_assets(server):
    service,store=server
    assert request(service,'/')[0]==200
    assert request(service,'/app.js')[0]==200
    status,body,_=request(service,'/api/workflow/joining-drafts/schema')
    assert status==200 and 'scopes' in json.loads(body)['properties']
    assert request(service,'/../../workinstruction.md')[0]==404
    assert request(service,'/api/bootstrap',headers={'Host':'attacker.invalid'})[0]==403
    assert request(service,'/api/bootstrap',headers={'Origin':'https://attacker.invalid'})[0]==403
    assert request(service,'/api/import/path',b'{}')[0]==403
    headers={'X-Local-Token':service.token,'Content-Type':'application/json'}
    assert request(service,'/api/import/path',b'{}',headers)[0]==400
    assert request(service,'/api/import/path',b'{}',{**headers,'Origin':'https://attacker.invalid'})[0]==403
    assert request(service,'/api/import/upload',b'asm',{'X-Local-Token':service.token,'X-Filename':'assembly.asm'})[0]==400
    assert store.jobs()==[]


def test_failed_upload_and_interrupted_run_are_retained(tmp_path):
    store=app.Store(tmp_path)
    with pytest.raises(ValueError,match='interrupted'):store.create('assembly.step',BytesIO(b'abc'),9)
    job=store.jobs()[0]
    assert job['status']=='failed'
    store.update(job['id'],status='running')
    store.executor.shutdown(wait=True)
    restarted=app.Store(tmp_path)
    assert restarted.get(job['id'])['status']=='interrupted'
    restarted.executor.shutdown(wait=True)


def test_import_uses_real_kernel_and_keeps_source(tmp_path):
    cq=pytest.importorskip('cadquery')
    shape=cq.Workplane('XY').box(10,20,30)
    assembly=cq.Assembly(name='test-assembly').add(shape,name='block')
    source=tmp_path/'test.step'
    assembly.export(str(source),exportType='STEP')
    store=app.Store(tmp_path/'runs')
    with source.open('rb') as stream:job=store.create(source.name,stream,source.stat().st_size)
    store.executor.shutdown(wait=True)
    result=store.detail(job['id'])
    assert result['status']=='ready',result
    assert result['summary']['instance_count']==1
    assert (store.folder(job['id'])/'source.step').read_bytes()==source.read_bytes()
    assert result['instances'][0]['name']=='block'


def test_revision_history_and_download_survive_restart(tmp_path,cad_case):
    source,cad,data=cad_case
    key='a'*32;directory=tmp_path/key;directory.mkdir()
    (directory/'source.step').write_bytes(source.read_bytes())
    app.write_json(directory/'cad-interpretation.json',cad)
    app.write_json(directory/'job.json',{'id':key,'status':'ready','created':'2026-01-01','revisions':[],
        'cad_report_sha256':sha256((directory/'cad-interpretation.json').read_bytes()).hexdigest()})
    store=app.Store(tmp_path)
    result=store.generate(key,data)
    again=store.generate(key,{**data,'title':'Another draft'})
    assert result['id']!=again['id'] and result['status']==again['status']=='draft_pending_checks'
    store.executor.shutdown(wait=True)
    restarted=app.Store(tmp_path)
    assert len(restarted.get(key)['revisions'])==2
    assert (directory/result['id']/'instructions.html').is_file()
    cad['instances'][0]['name']='Changed report'
    app.write_json(directory/'cad-interpretation.json',cad)
    with pytest.raises(ValueError,match='report changed'):restarted.generate(key,data)
    restarted.executor.shutdown(wait=True)


def test_second_launcher_cannot_take_over_live_saved_runs(tmp_path):
    with app.data_lock(tmp_path):
        with pytest.raises(ValueError,match='already open'):
            with app.data_lock(tmp_path):pytest.fail('Second launcher acquired the same data directory')
    with app.data_lock(tmp_path):pass


def test_occupied_port_does_not_mark_live_job_interrupted(tmp_path):
    directory=tmp_path/('a'*32);directory.mkdir()
    app.write_json(directory/'job.json',{'id':'a'*32,'status':'running','created':'2026-01-01','revisions':[]})
    server=app.Server(('127.0.0.1',0),None)
    try:
        with pytest.raises(SystemExit):app.main(['--port',str(server.server_port),'--data-dir',str(tmp_path),'--no-browser'])
        assert app.read_json(directory/'job.json')['status']=='running'
    finally:server.server_close()


def test_authored_ui_uses_single_coordinator_and_retains_native_run_records(tmp_path,cad_case,monkeypatch):
    from work_instruction import plan
    from work_instruction.manual_assembly_service import ManualResult
    source,cad,data=cad_case;out=tmp_path/'revision';out.mkdir()
    calls=[];original=plan.plan_instructions
    def observed(request,**kwargs):
        calls.append(request)
        return original(request,**kwargs)
    monkeypatch.setattr(plan,'plan_instructions',observed)
    result=app.compile_authored(cad,source,out,data)
    assert result['status']=='draft_pending_checks' and len(calls)==1
    assert calls[0].instruction.mode_inputs.mode=='manual_worksheet'
    saved=ManualResult.model_validate_json((out/'manual-service.json').read_text(encoding='utf-8'))
    assert saved.workflow.request==calls[0]
    rendered=app.read_json(out/'render-result.json')
    assert rendered['package']['recipe']['recipe']['origin_record']==saved.request.snapshot.as_reference().model_dump(mode='json')
    assert saved.workflow.output_scope.requested_completion=='blocked'
    assert saved.workflow.output_scope.produced_profile=='diagnostic'
    assert not saved.workflow.gate_report.integrity_ready
    assert saved.workflow.output_scope.publication=='complete'
    assert saved.workflow.output_scope.validation_scope=='unassessed'
    assert not saved.workflow.output_scope.release_authorized
    owners={s.owner_id for s in saved.workflow.stages if s.outcome=='succeeded'}
    assert {'wi_manual_graph','wi_manual_adapter','wi_output','wi_illustrations','wi_generate'}<=owners
    assert result['workflow_artifact']=='wi_plan.json'


def test_authored_ui_does_not_expose_instructions_after_publication_failure(tmp_path,cad_case,monkeypatch):
    from run_records import RunStore
    def fail(*args,**kwargs):raise OSError('Test publication failure')
    monkeypatch.setattr(RunStore,'publish',fail)
    source,cad,data=cad_case;out=tmp_path/'revision';out.mkdir()
    result=app.compile_authored(cad,source,out,data)
    assert result['status']=='blocked'
    assert result['coordinator_scope']['publication']=='failed'
    assert (out/'render-result.json').is_file()
    assert (out/'wi_plan.json').is_file()
    assert not (out/'instructions.html').exists()
    assert not (out/'instructions.json').exists()
