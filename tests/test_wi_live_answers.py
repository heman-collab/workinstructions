"""Live input checkpoints retain upstream work and the same revision."""
import json
from hashlib import sha256
from threading import Event
from types import SimpleNamespace
import pytest
from work_instruction import standalone as app
from work_instruction.workflow_runtime import NativeRun, BY_ID
from work_instruction.run_control import RunStopped
from test_wi_standalone_workflow import imported


def test_answers_resume_only_blocked_owner_and_retain_revision(tmp_path,monkeypatch):
    store=app.Store(tmp_path);key=imported(store)
    calls=[];waiting=Event();done=Event();sentinel=object()
    def program(run):
        run.products['retained_upstream']=sentinel
        run.products['sources']=()
        calls.append('intake')
        def invoke_once(owner):
            calls.append(owner.id)
            value=run.inputs.get('owners',{}).get(owner.id,{}).get('request',{}).get('settings',{}).get('contact_tolerance_mm')
            run.record(owner.id,'reported' if value==0.1 else 'needs_information',missing=[] if value==0.1 else ['Supply settings'])
        run.invoke_once=invoke_once
        original=run.await_answers
        def wait(owner):
            waiting.set()
            return original(owner)
        run.await_answers=wait
        run.invoke(BY_ID['cad_task_mates'])
        assert run.products['retained_upstream'] is sentinel
        calls.append('downstream');done.set()
        return {'status':'needs_information','stages':run.stages,'missing':[]}
    monkeypatch.setattr(NativeRun,'run',program)
    monkeypatch.setattr('work_instruction.workflow_runtime.schemas',lambda:{})
    try:
        row=store.start_workflow(key,{'inputs':{'title':'Keep'}});revision=row['id']
        assert waiting.wait(5)
        control=store.controls[(key,revision)]
        with control.condition:
            # Acquiring after the callback entered the condition ensures wait publication is visible.
            assert control.waiting_owner=='cad_task_mates'
        before=(store.folder(key)/revision/'workflow-inputs.json').read_bytes()
        original_inputs=store.workflow_inputs(key,revision)['inputs']
        answers={**original_inputs,'owners':{'cad_task_mates':{'request':{'settings':{'contact_tolerance_mm':0.1}}}}}
        with pytest.raises(ValueError,match='Only answers'):
            store.submit_answers(key,revision,{'inputs':{**answers,'title':'Changed upstream'}})
        result=store.submit_answers(key,revision,{'inputs':answers})
        assert result['id']==revision
        assert done.wait(5)
        store.executor.submit(lambda:None).result(timeout=5)
        assert calls==['intake','cad_task_mates','cad_task_mates','downstream']
        assert len(store.get(key)['revisions'])==1
        assert (store.folder(key)/revision/'workflow-inputs.json').read_bytes()==before
        assert store.workflow_inputs(key,revision)['inputs']==answers
        saved=store.get(key)['revisions'][0]
        assert saved['answer_history'][0]['sha256']==sha256((store.folder(key)/revision/saved['answer_file']).read_bytes()).hexdigest()
        with pytest.raises(ValueError,match='not waiting'):store.submit_answers(key,revision,{'inputs':answers})
    finally:
        for control in store.controls.values():
            if not control.finished and not control.stopped:control.command('stop')
        store.executor.shutdown(wait=True)


def test_bad_answer_reasks_without_replaying_upstream_and_stop_wakes_wait(tmp_path):
    calls=[];inputs={'owners':{'cad_task_mates':{'request':{}}}}
    answer_file=tmp_path/'answers.json';answer_file.write_text(json.dumps(inputs))
    def wait(owner):
        calls.append('question')
        if calls.count('question')==2:raise RunStopped()
        return {'inputs':inputs,'path':str(answer_file)}
    run=NativeRun(tmp_path/'source.step',tmp_path,{},await_answers=wait)
    upstream=object();run.products['upstream']=upstream
    def failed():
        calls.append('blocked');run.record('cad_task_mates','needs_information',missing=['Supply settings'])
    with pytest.raises(RunStopped):run.retry_with_answers('cad_task_mates',failed)
    assert calls==['blocked','question','blocked','question']
    assert run.products['upstream'] is upstream

def test_stop_wakes_input_wait_and_resume_cannot_bypass_it():
    from threading import Thread
    from work_instruction.run_control import RunControl
    entered=Event();stopped=Event()
    control=RunControl(lambda status:entered.set() if status=='waiting_for_input' else None)
    def worker():
        try:control.wait_for_answers('cad_task_mates')
        except RunStopped:stopped.set()
    thread=Thread(target=worker);thread.start()
    try:
        assert entered.wait(3)
        with pytest.raises(ValueError,match='Submit answers'):control.command('resume')
        control.command('stop')
        assert stopped.wait(3)
    finally:
        if not control.stopped:control.command('stop')
        thread.join(timeout=3)

def test_no_documents_requests_native_proposal_without_reasking_for_procedure(tmp_path):
    from work_instruction.assembly_contracts import VersionedRecord
    inputs={'owners':{'ops_context':{'request':{'reference_documents':'unavailable_generate'}}}}
    def forbidden(owner):raise AssertionError('Must not demand unavailable documents again')
    run=NativeRun(tmp_path/'source.step',tmp_path,inputs,await_answers=forbidden)
    run.products['input_record']=VersionedRecord(record_id='user-answer',revision='1')
    requested=[];run.ensure=requested.append
    def normalize():
        run.record('ops_context','reported',native_status='needs_information')
        return 'unresolved context'
    assert run.retry_with_answers('ops_context',normalize)=='unresolved context'
    assert requested==['wi_auto']
    audit=json.loads((tmp_path/'operation-generation-request.json').read_text())
    assert audit['requested_action']=='generate_from_cad_bom'
    assert audit['release_authorized'] is False
    assert run.stages[-2]['native_status']=='needs_information'
    assert run.stages[-1]['status']=='generation_requested'
