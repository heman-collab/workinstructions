import json
import pytest
import app.services.description_model as module

def response():
    return {'meaning':'test','claims':[],'quantity_interpretation':'no supplied mass','ambiguities':[]}

class HTTPResponse:
    def __init__(self,data):self.data=json.dumps(data).encode()
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self,size):return self.data[:size]

def test_openai_request_and_response(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','test-only-never-live')
    def transport(req,timeout):
        assert req.full_url=='https://api.openai.com/v1/responses'
        data=json.loads(req.data)
        assert data['store'] is False
        assert data['text']['format']['strict'] is True
        assert data['text']['format']['schema']['additionalProperties'] is False
        return HTTPResponse({'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':json.dumps(response())}]}]})
    monkeypatch.setattr(module,'urlopen',transport)
    model=module.OpenAIDescriptionModel('fixture-model')
    assert model.interpret({'text_fields':{}})==response()
    assert 'test-only' not in json.dumps(model.identity)

@pytest.mark.parametrize('body',[
    {'status':'incomplete','output':[]},
    {'status':'completed','output':[{'type':'message','content':[{'type':'refusal','refusal':'test'}]}]},
    {'status':'completed','output':[]}])
def test_incomplete_or_refusal_not_accepted(monkeypatch,body):
    monkeypatch.setenv('OPENAI_API_KEY','test-only')
    monkeypatch.setattr(module,'urlopen',lambda *a,**k:HTTPResponse(body))
    with pytest.raises(ValueError):module.OpenAIDescriptionModel('fixture-model').interpret({})

def test_missing_key_never_sends(monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    def forbidden(*a,**k):raise AssertionError('Network attempted')
    monkeypatch.setattr(module,'urlopen',forbidden)
    with pytest.raises(ConnectionError):module.OpenAIDescriptionModel('fixture-model').interpret({})

def test_configured_provider_defaults_to_openai(monkeypatch):
    monkeypatch.setenv('STONAIR_DESCRIPTION_MODEL','fixture-model')
    monkeypatch.delenv('STONAIR_DESCRIPTION_PROVIDER',raising=False)
    assert isinstance(module.configured_model(),module.OpenAIDescriptionModel)
