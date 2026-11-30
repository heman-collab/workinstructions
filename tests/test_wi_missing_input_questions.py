"""Missing-input questions stay scoped to their saved native revision."""
import pytest
from work_instruction import standalone as app
from test_wi_standalone_workflow import imported


def test_questions_retain_native_scope_and_scene_details_without_approving(tmp_path):
    store=app.Store(tmp_path)
    try:
        key=imported(store);revision='c'*32;directory=store.folder(key)/revision;directory.mkdir()
        question={'question_id':'material','revision':'r1','requesting_owner':'plan_contract','question':'Which temper?',
            'acceptance_basis':'Supply a source','expected_type':'text','source_bindings':[{'source_id':'cad'}]}
        store.update(key,revisions=[{'id':revision,'mode':'native','status':'needs_information'}])
        app.write_json(directory/'workflow-status.json',{'information':[{'state':'open','question':question},{'state':'superseded','question':question}],
            'stages':[{'owner':'ops_context','status':'reported','native_status':'needs_information'},
                {'owner':'wi_scene','status':'needs_information','issues':['Generic finding']},
                {'owner':'wi_generate','status':'waiting_for_upstream'}]})
        app.write_json(directory/'wi_scene.json',{'availability':[{'issues':['Exact occurrence is unmatched']}]})
        result=store.workflow_questions(key,revision)
        assert result['questions'][0]['native_question']==question
        assert len(result['questions'])==3 and result['release_authorized'] is False
        assert result['questions'][-1]['details']==['Exact occurrence is unmatched']
        assert result['can_revise']
        with pytest.raises(ValueError,match='does not belong'):store.workflow_questions(key,'d'*32)
        assert store.get(key)['revisions'][0]['status']=='needs_information'
    finally:store.executor.shutdown(wait=True)


def test_running_questions_do_not_offer_a_concurrent_revision(tmp_path):
    store=app.Store(tmp_path)
    try:
        key=imported(store);revision='c'*32
        store.update(key,revisions=[{'id':revision,'mode':'native','status':'running','stages':[
            {'owner':'cad_task_mates','status':'running'},
            {'owner':'cad_task_mates','status':'needs_information','missing':['Supply settings']}]}])
        result=store.workflow_questions(key,revision)
        assert not result['can_revise'] and len(result['questions'])==1
    finally:store.executor.shutdown(wait=True)

def test_native_worker_preserves_open_information_in_revision(tmp_path,monkeypatch):
    from work_instruction import workflow_runtime
    store=app.Store(tmp_path)
    try:
        key=imported(store)
        information=[{'state':'open','question':{'question_id':'q','revision':'1','question':'Which source?'}}]
        report={'status':'needs_information','stages':[],'missing':[],'information':information,'coordinator_scope':{'publication':'complete'}}
        monkeypatch.setattr(workflow_runtime.NativeRun,'run',lambda self:report)
        monkeypatch.setattr(workflow_runtime,'schemas',lambda:{})
        revision=store.start_workflow(key,{})
        store.executor.submit(lambda:None).result(timeout=30)
        assert store.get(key)['revisions'][0]['id']==revision['id']
        assert store.get(key)['revisions'][0]['information']==information
    finally:store.executor.shutdown(wait=True)
