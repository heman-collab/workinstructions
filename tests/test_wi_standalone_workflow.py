"""Standalone native workflow transport, source isolation and crash recovery."""
from hashlib import sha256
from io import BytesIO
import json
import pytest
from work_instruction import standalone as app
from test_wi_standalone import server, request


def imported(store,key='a'*32):
    directory=store.root/key;directory.mkdir()
    source=b'ISO-10303-21; source fixture'
    (directory/'source.step').write_bytes(source)
    app.write_json(directory/'cad-interpretation.json',{'source':{'sha256':sha256(source).hexdigest()}})
    app.write_json(directory/'job.json',{'id':key,'name':'test.step','status':'ready','created':'2026-11-28',
        'revisions':[],'source_sha256':sha256(source).hexdigest(),
        'cad_report_sha256':sha256((directory/'cad-interpretation.json').read_bytes()).hexdigest()})
    return key


def test_workflow_transport_requires_local_token_and_assembly_owned_bom(server,monkeypatch):
    service,store=server;key=imported(store);other=imported(store,'b'*32)
    monkeypatch.setattr(store.executor,'submit',lambda *a:None)
    headers={'X-Local-Token':service.token,'Content-Type':'application/json'}
    endpoint=f'/api/jobs/{key}/workflow'
    assert request(service,endpoint,b'{}')[0]==403
    assert request(service,endpoint,b'{}',{**headers,'Origin':'https://example.invalid'})[0]==403
    assert request(service,endpoint,json.dumps({'inputs':{'bom':{'path':'C:/private/bom.csv'}}}).encode(),headers)[0]==400
    captured=store.capture_bom(other,'BOM.csv',BytesIO(b'Part number,Qty\np,1\n'),20)
    assert request(service,endpoint,json.dumps({'bom_upload_id':captured['id']}).encode(),headers)[0]==400
    status,raw,_=request(service,endpoint,b'{}',headers)
    assert status==202,raw
    row=json.loads(raw);directory=store.folder(key)/row['id']
    assert row['mode']=='native' and row['status']=='queued'
    assert (directory/'source.step').read_bytes()==(store.folder(key)/'source.step').read_bytes()
    assert request(service,endpoint,b'{}',headers)[0]==400
    assert request(service,f'/files/{key}/{row["id"]}/workflow-inputs.json')[0]==200


def test_bom_is_immutable_and_changed_cad_or_report_blocks_run(tmp_path,monkeypatch):
    store=app.Store(tmp_path);key=imported(store)
    monkeypatch.setattr(store.executor,'submit',lambda *a:None)
    data=b'Part number,Qty\np,1\n'
    upload=store.capture_bom(key,'..\\bom.csv',BytesIO(data),len(data))
    result=store.start_workflow(key,{'bom_upload_id':upload['id']})
    target=store.folder(key)/result['id']
    assert (target/'bom.csv').read_bytes()==data
    inputs=app.read_json(target/'workflow-inputs.json')
    assert inputs['bom']['path']==str(target/'bom.csv')
    store.revise(key,result['id'],status='needs_information')
    original=store.folder(key)/'supporting'/upload['id']/upload['filename']
    original.write_bytes(b'changed')
    with pytest.raises(ValueError,match='BOM changed'):store.start_workflow(key,{'bom_upload_id':upload['id']})
    (store.folder(key)/'source.step').write_bytes(b'changed')
    with pytest.raises(ValueError,match='source/report changed'):store.start_workflow(key,{})
    store.executor.shutdown(wait=True)


def test_interrupted_native_revision_does_not_discard_its_evidence(tmp_path):
    store=app.Store(tmp_path);key=imported(store)
    store.update(key,revisions=[{'id':'c'*32,'mode':'native','status':'running','stages':[{'owner':'cad_task_parts','status':'reported'}]}])
    store.executor.shutdown(wait=True)
    resumed=app.Store(tmp_path)
    row=resumed.get(key)['revisions'][0]
    assert row['status']=='interrupted' and row['stages']
    assert resumed.get(key)['status']=='ready'
    resumed.executor.shutdown(wait=True)


def test_failed_native_worker_retains_a_final_failure_report(tmp_path,monkeypatch):
    from work_instruction.workflow_runtime import NativeRun
    def fail(run):raise RuntimeError('Deliberate native failure')
    monkeypatch.setattr(NativeRun,'run',fail)
    store=app.Store(tmp_path);key=imported(store)
    row=store.start_workflow(key,{})
    store.executor.submit(lambda:None).result(timeout=60)
    store.executor.shutdown(wait=True)
    final=store.get(key)['revisions'][0]
    assert final['status']=='failed'
    report=app.read_json(store.folder(key)/row['id']/'workflow-status.json')
    assert report['status']=='failed' and report['artifact'] is None
    assert report['issues']==final['issues']


def test_real_new_upload_waits_at_missing_stage_without_running_downstream(tmp_path):
    import time
    cq=pytest.importorskip('cadquery')
    source=tmp_path/'new-part.step';cq.exporters.export(cq.Workplane('XY').box(11,22,33),str(source))
    store=app.Store(tmp_path/'runs')
    try:
        with source.open('rb') as stream:job=store.create(source.name,stream,source.stat().st_size)
        store.executor.submit(lambda:None).result(timeout=90)
        assert store.get(job['id'])['status']=='ready'
        row=store.start_workflow(job['id'],{})
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            result=store.get(job['id'])['revisions'][0]
            if result['status'] in {'waiting_for_input','failed'}:break
            time.sleep(.05)
        assert result['status']=='waiting_for_input',result
        assert result['waiting_owner']=='cad_task_mates'
        owners={s['owner'] for s in result['stages']}
        assert 'cad_task_features' in owners and 'cad_task_properties' not in owners
        assert result['progress_percent']>0
        assert not (store.folder(job['id'])/row['id']/'instructions.html').exists()
    finally:
        for control in store.controls.values():
            if not control.finished and not control.stopped:control.command('stop')
        store.executor.shutdown(wait=True)


def test_editable_inputs_round_trip_keeps_evidence_bom_and_revision_history(server, monkeypatch):
    service, store = server
    key = imported(store)
    other = imported(store, 'b'*32)
    monkeypatch.setattr(store.executor, 'submit', lambda *a: None)
    headers = {'X-Local-Token': service.token, 'Content-Type': 'application/json'}
    data = b'Part number,Qty\np,1\n'
    upload = store.capture_bom(key, 'BOM.csv', BytesIO(data), len(data))
    from work_instruction.assembly_contracts import VersionedRecord
    evidence = VersionedRecord(record_id='engineering-source', revision='1').as_reference().model_dump(mode='json')
    inputs = {'title': 'Original', 'evidence': [evidence], 'bom': {'quantity_bases': [{
        'source_row_id': 'row:2', 'basis': 'run_total', 'evidence': evidence,
        'explanation': 'Explicit test build quantity.'}]}}
    first = store.start_workflow(key, {'inputs': inputs, 'bom_upload_id': upload['id']})
    target = store.folder(key)/first['id']
    original = (target/'workflow-inputs.json').read_bytes()
    assert first['inputs_sha256'] == sha256(original).hexdigest()
    store.revise(key, first['id'], status='needs_information')
    endpoint = f'/api/jobs/{key}/revisions/{first["id"]}/inputs'
    status, raw, _ = request(service, endpoint)
    assert status == 200, raw
    reusable = json.loads(raw)
    assert {k:v for k,v in reusable['inputs'].items() if k!='settings'} == inputs
    assert (target/'search-policy.json').is_file()
    inputs={**inputs,'settings':reusable['inputs']['settings']}
    assert reusable == {'inputs': inputs, 'bom_upload_id': upload['id'], 'parent_revision_id': first['id']}
    status, raw, response_headers = request(service, endpoint+'?download=1')
    assert status == 200 and json.loads(raw) == inputs
    assert 'engineering-inputs.json' in response_headers['Content-Disposition']
    assert request(service, endpoint, headers={'Origin': 'https://example.invalid'})[0] == 403
    assert request(service, f'/api/jobs/{other}/revisions/{first["id"]}/inputs')[0] == 404
    reusable['inputs']['title'] = 'Revised'
    status, raw, _ = request(service, f'/api/jobs/{key}/workflow', json.dumps(reusable).encode(), headers)
    assert status == 202, raw
    second = json.loads(raw)
    assert second['id'] != first['id'] and second['parent_revision_id'] == first['id']
    assert second['bom_upload_id'] == upload['id'] and second['release_authorized'] is False
    assert (target/'workflow-inputs.json').read_bytes() == original
    revised = app.read_json(store.folder(key)/second['id']/'workflow-inputs.json')
    assert revised['evidence'] == inputs['evidence']
    assert revised['bom']['quantity_bases'] == inputs['bom']['quantity_bases']
    assert revised['bom']['path'] != app.read_json(target/'workflow-inputs.json')['bom']['path']
    store.revise(key, second['id'], status='needs_information')
    assert request(service, f'/api/jobs/{other}/workflow', json.dumps({'parent_revision_id': first['id']}).encode(), headers)[0] == 400


def test_legacy_input_reopen_uses_bom_bytes_and_rejects_changed_sources(tmp_path, monkeypatch):
    store = app.Store(tmp_path)
    try:
        key = imported(store)
        monkeypatch.setattr(store.executor, 'submit', lambda *a: None)
        data = b'Part number,Qty\np,1\n'
        upload = store.capture_bom(key, 'BOM.csv', BytesIO(data), len(data))
        row = store.start_workflow(key, {'bom_upload_id': upload['id']})
        legacy = {k: v for k, v in row.items() if k not in {'inputs_sha256', 'bom_upload_id', 'parent_revision_id'}}
        store.update(key, revisions=[legacy])
        assert store.workflow_inputs(key, row['id'])['bom_upload_id'] == upload['id']
        captured = store.folder(key)/row['id']/'bom.csv'
        captured.write_bytes(b'changed')
        with pytest.raises(ValueError, match='Captured BOM changed'):
            store.workflow_inputs(key, row['id'])
    finally:
        store.executor.shutdown(wait=True)


def test_changed_engineering_inputs_reject_before_native_execution(tmp_path, monkeypatch):
    store = app.Store(tmp_path)
    try:
        key = imported(store)
        monkeypatch.setattr(store.executor, 'submit', lambda *a: None)
        row = store.start_workflow(key, {})
        target = store.folder(key)/row['id']
        app.write_json(target/'workflow-inputs.json', {'title': 'Changed after capture'})
        with pytest.raises(ValueError, match='inputs changed'):
            store.workflow_inputs(key, row['id'])
        from work_instruction import workflow_runtime
        def forbidden(*args):
            raise AssertionError('Changed inputs must not reach the native workflow')
        monkeypatch.setattr(workflow_runtime.NativeRun, 'run', forbidden)
        store.run_workflow(key, row['id'])
        final = store.get(key)['revisions'][0]
        assert final['status'] == 'failed'
        assert 'inputs changed before execution' in final['issues'][0]
        assert not (target/'instructions.html').exists()
    finally:
        store.executor.shutdown(wait=True)
