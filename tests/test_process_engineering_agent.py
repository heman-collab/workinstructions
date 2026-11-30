import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest
from copy import deepcopy
import process_engineering_agent as m
from route_reader import normalize_route

class Fake:
    identity={'provider':'test_fixture','model':'not_live'}
    def __init__(self):self.calls=0
    def expand(self,payload):
        self.calls+=1
        return {'operations':[child('prepare',[]),child('execute',[0])]}
def child(name,deps):
    return {'name':name,'intended_transformation':None,'depends_on':deps,'basis':'inferred','source_quote':None,
            'assumptions':['Engineering decomposition proposed for review.'],
            'equipment_families':[{'name':'Test family','required_capability':'Test capability','rationale':'Test only',
                                   'assumptions':['Material suitability unresolved.']}],'unresolved':[]}
def document():
    return {'operations':[{'operation_id':'a','route_id':'r','part_id':'p','part_name':'part','process_name':'thread rolling',
                           'dependencies':[],'requirements':{'quantity':{'value':10,'unit':'pcs','quantity_kind':'count'}}},
                          {'operation_id':'b','route_id':'r','part_id':'p','part_name':'part','process_name':'inspection','dependencies':['a']}]}

def test_expansion_preserves_dependencies_quantities_and_identity():
    source=normalize_route(document());snapshot=deepcopy(source);result=m.engineer_route(source,Fake());ops=result['operations']
    assert len(ops)==4
    assert ops[2]['dependencies']==[ops[1]['operation_id']]
    assert ops[3]['dependencies']==[ops[2]['operation_id']]
    assert ops[0]['requirements']==source['operations'][0]['requirements']
    assert [o['source_operation_id'] for o in ops]==['a','a','b','b']
    assert source==snapshot
    assert ops[0]['equipment_families'][0]['status']=='inferred_candidate_not_verified'

def test_unknown_dependency_stays_unknown():
    d=document();d['operations'][0]['dependencies']=None
    assert m.engineer_route(d,Fake())['operations'][0]['dependencies'] is None

def test_parallel_exits_all_feed_successor():
    class Parallel(Fake):
        def expand(self,payload):return {'operations':[child('one',[]),child('two',[])]}
    ops=m.engineer_route(document(),Parallel())['operations']
    assert set(ops[2]['dependencies'])=={ops[0]['operation_id'],ops[1]['operation_id']}
    assert ops[3]['dependencies']==ops[2]['dependencies']

def test_no_model_no_fabrication():
    r=m.engineer_route(document())
    assert r['status']=='model_not_configured' and not r['operations']

def test_structured_transport_schema_once_and_diagnostics(monkeypatch):
    import json
    captured={}
    class Reply:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def read(self,*a):return json.dumps(dict(done=True,message={'content':'{"ready":true}'},prompt_eval_duration=123,eval_count=4)).encode()
    def open_request(req,timeout):captured.update(json.loads(req.data));return Reply()
    monkeypatch.setattr(m,'urlopen',open_request)
    client=m.OllamaProcessModel('fixture')
    schema={'type':'object','properties':{'ready':{'type':'boolean'}}}
    assert client.structured({'task':'ping'},schema,'JSON only.')=={'ready':True}
    assert captured['format']==schema and captured['messages'][0]['content']=='JSON only.'
    assert client.last_metrics['prompt_eval_duration']==123
    def deadline(*a,**kw):raise TimeoutError()
    monkeypatch.setattr(m,'urlopen',deadline)
    with pytest.raises(RuntimeError,match='inference deadline'):client.structured({},schema,'JSON only.')

@pytest.mark.parametrize('deps',[[0],[-1],[1]])
def test_reject_invalid_internal_edges(deps):
    with pytest.raises(ValueError):m.validate_expansion({'operations':[child('x',deps)]},'source')

def test_reject_unattributed_claim_and_assumption():
    c=child('x',[]);c['basis']='stated';c['source_quote']='not in source'
    with pytest.raises(ValueError):m.validate_expansion({'operations':[c]},'source')
    c=child('x',[]);c['assumptions']=[]
    with pytest.raises(ValueError):m.validate_expansion({'operations':[c]},'source')

def test_reject_bad_source_before_call():
    d=document();d['operations'][0]['dependencies']=['b'];model=Fake()
    with pytest.raises(ValueError):m.engineer_route(d,model)
    assert model.calls==0

def test_route_alternatives_not_joined():
    d=document();alternate=deepcopy(d['operations'])
    for op in alternate:op['route_id']='alternative'
    d['operations']+=alternate
    ops=m.engineer_route(d,Fake())['operations'];lookup={o['operation_id']:o for o in ops}
    for op in ops:
        for dep in op['dependencies'] or []:assert lookup[dep]['route_id']==op['route_id']

def test_transport_contract(monkeypatch):
    import json
    captured={}
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,n):return json.dumps({'done':True,'done_reason':'stop','message':{'content':json.dumps({'operations':[child('x',[])]})}}).encode()
    def request(req,timeout):
        assert req.full_url=='http://127.0.0.1:11434/api/chat'
        assert 'Authorization' not in req.headers
        captured.update(json.loads(req.data));return Response()
    monkeypatch.setattr(m,'urlopen',request)
    r=m.OllamaProcessModel('test-model').expand({'source_process':'x'})
    assert len(r['operations'])==1
    assert captured['format']['type']=='object'
    assert captured['think'] is False and captured['stream'] is False
    assert captured['options']['temperature']==0
    assert 'tools' not in captured

@pytest.mark.parametrize('url',['https://example.com','http://127.0.0.1@evil.com','http://localhost/remote'])
def test_local_endpoint_only(url):
    with pytest.raises(ValueError):m.OllamaProcessModel('test',base_url=url)

def test_no_cloud_model():
    with pytest.raises(ValueError):m.OllamaProcessModel('test:cloud')

def test_reject_truncated_ollama_output(monkeypatch):
    import json
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,n):return json.dumps({'done':True,'done_reason':'length','message':{'content':'{}'}}).encode()
    monkeypatch.setattr(m,'urlopen',lambda *a,**kw:Response())
    with pytest.raises(ValueError,match='Incomplete'):m.OllamaProcessModel('test').expand({})

def test_ollama_failure_is_not_fabricated(monkeypatch):
    from urllib.error import URLError
    def fail(*a,**kw):raise URLError('offline')
    monkeypatch.setattr(m,'urlopen',fail)
    with pytest.raises(RuntimeError,match='unavailable'):m.OllamaProcessModel('test').expand({})


class MeteredFake:
    identity={'model':'fixture'}
    def __init__(self,fail=None):self.fail=fail or {};self.calls=0;self.timeout=300;self.options={};self.think=False
    def structured(self,payload,schema,instructions):
        self.calls+=1
        self.last_metrics={'done_reason':'stop','prompt_eval_count':10,'eval_count':5}
        if self.calls in self.fail:raise self.fail[self.calls]
        return {'echo':payload}


def test_model_calls_are_measured_by_stage_with_explicit_truncation(tmp_path):
    import json
    from model_metering import MeteredModel
    import manufacturing_engineer
    model=MeteredModel(MeteredFake(fail={2:ValueError('Incomplete Ollama response; output budget reached')}),tmp_path)
    model.structured({'a':1},{},manufacturing_engineer.PROMPT)
    with pytest.raises(ValueError):model.structured({'a':2},{},manufacturing_engineer.PROMPT)
    rows=[json.loads(l) for l in (tmp_path/'model_calls.jsonl').read_text().splitlines()]
    assert [r['outcome'] for r in rows]==['ok','truncated'] and rows[0]['completion_reason']=='stop'
    summary=json.loads((tmp_path/'model_calls_summary.json').read_text())['stages']['discovery_extraction']
    assert summary['calls']==2 and summary['outcomes']=={'ok':1,'truncated':1}


def test_stopped_model_run_resumes_without_repeating_completed_calls(tmp_path):
    import json
    from model_metering import MeteredModel
    from engineering_calculation_engine import AI_PROMPT
    model=MeteredModel(MeteredFake(fail={2:RuntimeError('connection lost')}),tmp_path)
    model.structured({'step':1},{},AI_PROMPT)
    with pytest.raises(RuntimeError):model.structured({'step':2},{},AI_PROMPT)
    second=MeteredFake();resumed=MeteredModel(second,tmp_path)
    resumed.structured({'step':1},{},AI_PROMPT);resumed.structured({'step':2},{},AI_PROMPT)
    assert second.calls==1
