"""Controls stop at safe boundaries, retain source bytes and never claim completion."""
from io import BytesIO
import threading
import pytest
from work_instruction.run_control import RunControl,RunStopped
from work_instruction import standalone as app
from test_wi_standalone_workflow import imported


def test_pause_resume_stop_checkpoint_and_finished_rejection():
    states=[];entered=threading.Event();done=threading.Event()
    control=RunControl(lambda state:(states.append(state),entered.set() if state=='paused' else None))
    control.command('pause')
    thread=threading.Thread(target=lambda:(control.checkpoint(),done.set()));thread.start()
    assert entered.wait(3) and not done.is_set()
    control.command('resume');assert done.wait(3);thread.join()
    control.command('stop')
    with pytest.raises(RunStopped):control.checkpoint()
    published=[]
    with pytest.raises(RunStopped):control.finish(lambda:published.append(True))
    assert not published
    completed=RunControl(lambda _:None);completed.finish(lambda:None)
    with pytest.raises(ValueError,match='finished'):completed.command('pause')


def test_import_stop_preserves_source_and_rerun_creates_new_job(tmp_path,monkeypatch):
    from work_instruction import import_progress
    entered=threading.Event();release=threading.Event()
    def interpret(path,*,progress):
        progress('component 1',1,2);entered.set();assert release.wait(5)
        progress('component 2',2,2)
        raise AssertionError('Stop must exit before completion')
    monkeypatch.setattr(import_progress,'interpret_with_progress',interpret)
    store=app.Store(tmp_path);source=b'fixture source'
    try:
        job=store.create('fixture.step',BytesIO(source),len(source));assert entered.wait(5)
        assert store.get(job['id'])['progress_percent']==47
        store.control_process(job['id'],None,'stop');release.set()
        store.executor.submit(lambda:None).result(timeout=5)
        assert store.get(job['id'])['status']=='stopped'
        assert not (store.folder(job['id'])/'cad-interpretation.json').exists()
        assert (store.folder(job['id'])/'source.step').read_bytes()==source
        monkeypatch.setattr(store.executor,'submit',lambda *args:None)
        again=store.control_process(job['id'],None,'rerun')
        assert again['id']!=job['id'] and again['status']=='queued'
        assert (store.folder(again['id'])/'source.step').read_bytes()==source
    finally:release.set();store.executor.shutdown(wait=True)


def test_workflow_stop_retracts_aliases_and_rerun_keeps_parent(tmp_path,monkeypatch):
    from work_instruction import workflow_runtime
    entered=threading.Event();release=threading.Event()
    def run(runtime):
        runtime.progress({'owner':'wi_generate','status':'running'})
        (runtime.directory/'instructions.html').write_text('partial')
        entered.set();assert release.wait(5)
        runtime.progress({'owner':'wi_generate','status':'reported'})
        raise AssertionError('Stopped worker cannot complete')
    monkeypatch.setattr(workflow_runtime.NativeRun,'run',run);monkeypatch.setattr(workflow_runtime,'schemas',lambda:{})
    store=app.Store(tmp_path)
    try:
        key=imported(store);row=store.start_workflow(key,{})
        assert entered.wait(5)
        store.control_process(key,row['id'],'stop');release.set()
        store.executor.submit(lambda:None).result(timeout=5)
        saved=store.get(key)['revisions'][0]
        assert saved['status']=='stopped' and saved['progress_percent']<100
        assert not (store.folder(key)/row['id']/'instructions.html').exists()
        assert app.read_json(store.folder(key)/row['id']/'workflow-status.json')['artifact'] is None
        monkeypatch.setattr(store.executor,'submit',lambda *args:None)
        again=store.control_process(key,row['id'],'rerun')
        assert again['parent_revision_id']==row['id'] and again['id']!=row['id']
        with pytest.raises(ValueError):store.control_process(key,'f'*32,'stop')
    finally:release.set();store.executor.shutdown(wait=True)


def test_paused_import_recovers_as_interrupted(tmp_path):
    store=app.Store(tmp_path);key=imported(store);store.update(key,status='paused');store.executor.shutdown(wait=True)
    resumed=app.Store(tmp_path)
    try:assert resumed.get(key)['status']=='interrupted'
    finally:resumed.executor.shutdown(wait=True)

def test_actual_cad_observer_preserves_report_and_restores_thread_hook(tmp_path):
    import cadquery as cq
    import sys
    from work_instruction.import_progress import interpret_with_progress
    from universal_cad_interpreter import interpret_cad
    path=tmp_path/'real.step';cq.exporters.export(cq.Workplane().box(2,3,4),str(path))
    previous=sys.getprofile();events=[]
    result=interpret_with_progress(path,progress=lambda *args:events.append(args))
    assert sys.getprofile() is previous
    assert result==interpret_cad(path)
    assert events[0][0]=='Loading STEP assembly'
    assert events[-1][1]==events[-1][2]
    def stop(*args):
        if args[0].startswith('Recognizing'):raise RunStopped()
    with pytest.raises(RunStopped):interpret_with_progress(path,progress=stop)
    assert sys.getprofile() is previous
