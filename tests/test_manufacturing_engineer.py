import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest
from copy import deepcopy
import manufacturing_engineer as m

TEXT='Novel Works ZX-47 is a thread rolling machine. Cold forms external threads by rolling.'
class Web:
 def __init__(self,text=TEXT):self.text=text;self.queries=[];self.fetches=[]
 def search(self,q):self.queries.append(q);return {'urls':['https://novel.example/products/zx47'],'provider':'fixture','status':'results'}
 def fetch(self,url):self.fetches.append(url);return {'text':self.text,'final_url':url,'sha256':'fixture-hash','evidence':{'fetched_at_utc':'fixture'}}
class Model:
 identity={'provider':'fixture'}
 def __init__(self,**overrides):self.overrides=overrides;self.calls=0
 def structured(self,payload,schema,instructions):
  self.calls+=1
  return {'candidates':[dict(manufacturer='Novel Works',model='ZX-47',model_scope='specific_model',manufacturer_quote='Novel Works ZX-47 is a thread rolling machine.',model_quote='ZX-47 is a thread rolling machine.',capability_quote='Cold forms external threads by rolling.',applicability='candidate',rationale='Rolling matches the requested operation.',unresolved=['Dimensions unknown'],**{})|self.overrides]}
def source():return {'operations':[{'operation_id':'o1','name':'Roll thread','part_id':'p1','route_id':'r1','dependencies':None,'subsequence':3,'requirements':{'material':'Steel'},'equipment_families':[{'name':'Thread rolling machine','rationale':'Form threads without cutting.','required_capability':'External thread rolling'}]}]}
def test_new_model_no_catalog_and_provenance(tmp_path):
 web=Web();model=Model();d=source();snapshot=deepcopy(d)
 r=m.Discovery(tmp_path,model,web).run(d)
 c=r['operations'][0]['family_results'][0]['candidates'][0]
 assert c['manufacturer']=='Novel Works' and c['model']=='ZX-47'
 assert c['evidence'][0]['document_sha256']=='fixture-hash'
 assert web.queries[0]=='metal Thread rolling machine'
 assert r['operations'][0]['dependencies'] is None and d==snapshot
 assert c['requirements_for_review']=={'material':'Steel'}
 assert c['source_kind']=='publisher_authority_unverified'

def test_reject_hallucinated_model(tmp_path):
 r=m.Discovery(tmp_path,Model(model='ZX-99'),Web()).run(source())
 assert r['summary']['candidate_records']==0
 assert r['operations'][0]['family_results'][0]['rejected']

def test_reject_hallucinated_quote(tmp_path):
 r=m.Discovery(tmp_path,Model(capability_quote='Made up capacity'),Web()).run(source())
 assert r['summary']['candidate_records']==0

def test_unsuitable_not_proposed(tmp_path):
 r=m.Discovery(tmp_path,Model(applicability='unsuitable'),Web()).run(source())
 assert r['summary']['with_candidates']==0

def test_no_family_no_guess_no_call(tmp_path):
 d=source();d['operations'][0]['equipment_families']=[];model=Model();web=Web()
 r=m.Discovery(tmp_path,model,web).run(d)
 assert r['operations'][0]['status']=='unresolved' and not web.queries and model.calls==0

def test_parameter_search_and_previously_considered_model_exclusion(tmp_path):
 d=source();family=d['operations'][0]['equipment_families'][0]
 family['required_parameters']=['rated_input_power','mass_rate']
 family['excluded_model_identities']=[{'manufacturer':'Novel Works','model':'ZX-47'}]
 web=Web();r=m.Discovery(tmp_path,Model(),web).run(d)
 assert 'rated input power' in m.queries(d['operations'][0],family)[2]
 assert r['summary']['candidate_records']==0
 assert 'excluded' in str(r['operations'][0]['family_results'][0]['rejected'])

def test_cache_exact_context_and_input_scoping(tmp_path):
 model=Model();web=Web();service=m.Discovery(tmp_path,model,web)
 service.run(source());service.run(source());assert model.calls==1 and len(web.fetches)==1
 d=source();d['operations'][0]['requirements']['material']='Titanium';service.run(d);assert model.calls==2
 with pytest.raises(ValueError):service.run(d,['missing'])

def test_blocked_search_reported(tmp_path):
 class Blocked(Web):
  def search(self,q):return {'urls':[],'provider':'fixture','status':'empty_or_blocked'}
 r=m.Discovery(tmp_path,Model(),Blocked()).run(source())
 f=r['operations'][0]['family_results'][0]
 assert len(f['attempts'])==3 and f['status']=='unresolved'

def test_search_network_errors_are_reported(tmp_path):
 class Broken(Web):
  def search(self,q):raise ConnectionError('Offline')
 r=m.Discovery(tmp_path,Model(),Broken()).run(source())
 assert r['summary']['with_candidates']==0
 assert r['operations'][0]['family_results'][0]['attempts'][0]['error']=='Offline'

def test_no_private_source_urls(tmp_path):
 class Private(Web):
  def search(self,q):return {'urls':['http://127.0.0.1/secret'],'provider':'fixture','status':'results'}
 web=Private();m.Discovery(tmp_path,Model(),web).run(source());assert not web.fetches

def test_duplicate_operation_id_rejected(tmp_path):
 d=source();d['operations']*=2
 with pytest.raises(ValueError):m.Discovery(tmp_path,Model(),Web()).run(d)

def test_series_retained_as_lead_not_actual_model(tmp_path):
 r=m.Discovery(tmp_path,Model(model_scope='series'),Web()).run(source())
 f=r['operations'][0]['family_results'][0]
 assert not f['candidates'] and len(f['leads'])==1

def test_search_refines_when_sources_do_not_identify_models(tmp_path):
 class Changing(Web):
  def search(self,q):
   self.queries.append(q)
   return {'urls':[f'https://novel.example/page/{len(self.queries)}'],'provider':'fixture','status':'results'}
 class Empty(Model):
  def structured(self,*args):return {'candidates':[]}
 web=Changing();r=m.Discovery(tmp_path,Empty(),web,max_pages=3,max_queries=3).run(source())
 assert len(web.queries)==3 and len(web.fetches)==3
 assert r['summary']['candidate_records']==0

def test_incomplete_model_identifier_not_accepted():
 assert not m.name_in_quote('RS70','80RS70')
 assert not m.name_in_quote('ZX-4','ZX-47')
 assert m.name_in_quote('RS-02','Rotosolver RS-02 model')
 assert m.name_in_quote('Dynashear CX','Dynashear® CX')

def test_quote_substring_cannot_turn_partial_code_into_model(tmp_path):
 text='Novel Works model 80RS70. Cold forms external threads by rolling.'
 model=Model(model='RS70',manufacturer_quote='Novel Works',model_quote='RS70')
 r=m.Discovery(tmp_path,model,Web(text)).run(source())
 assert r['summary']['candidate_records']==0

def test_generic_model_and_unrelated_capability_are_leads(tmp_path):
 text='Novel Works CNC Mill. Novel Works ZX-47. Milling metal. Thread rolling attachments on request.'
 model=Model(model='Novel Works CNC',manufacturer_quote='Novel Works',model_quote='Novel Works CNC',capability_quote='Milling metal.')
 r=m.Discovery(tmp_path,model,Web(text)).run(source())
 assert r['summary']['candidate_records']==0
 assert r['operations'][0]['family_results'][0]['leads']
 good,reason=m.specific_identity_and_family(dict(manufacturer='Novel Works',model='ZX-47',capability_quote='Milling metal.'),{'name':'Thread rolling machine'})
 assert not good and 'Capability quote' in reason
 good,reason=m.specific_identity_and_family(dict(manufacturer='Timesavers LLC',model='Industrial Deburring Machines',capability_quote='Industrial Deburring Machines'),{'name':'Metal deburring machine'})
 assert not good and 'specific model' in reason
 good,reason=m.specific_identity_and_family(dict(manufacturer='LT',model='HQ600-S-7P',capability_quote='CNC Copper Busbar Punching and Shearing Machine'),{'name':'CNC busbar bending machine'})
 assert not good and 'manufacturing action' in reason

def test_timeout_circuit_and_compact_excerpts(tmp_path):
 class Timeout(Model):
  def structured(self,*args):
   self.calls+=1
   raise RuntimeError('Ollama inference deadline exceeded')
 model=Timeout();discovery=m.Discovery(tmp_path,model,Web())
 for v in ('one','two'):
  with pytest.raises(RuntimeError):discovery.extract({'source_excerpt':v})
 assert model.calls==1
 assert len(m.excerpt(TEXT*500,'thread rolling'))<=2800

def test_deterministic_oem_identity_bypasses_model(tmp_path):
 class Structured(Web):
  def fetch(self,url):
   page=super().fetch(url)
   page['identity_claims']=[dict(manufacturer='Novel Works',model='ZX-47',model_scope='model')]
   return page
 model=Model();r=m.Discovery(tmp_path,model,Structured()).run(source())
 assert r['summary']['candidate_records']==1 and model.calls==0

def test_prior_source_leads_are_hash_checked(tmp_path):
 import json,hashlib
 text=b'Novel Works thread rolling technical machine table.'
 (tmp_path/'source.txt').write_bytes(text)
 record={'final_url':'https://novel.example/zx47','evidence':{'text_file':'source.txt','text_sha256':hashlib.sha256(text).hexdigest()},'structure':{'pages':[{'tables':[{'rows':[]}]}]}}
 name='a'*64+'.'+'b'*64+'.'+'c'*16+'.json'
 (tmp_path/name).write_text(json.dumps(record))
 internet=m.Internet(tmp_path)
 assert internet.prior_sources({'name':'Thread rolling machine'})==['https://novel.example/zx47']
 (tmp_path/'source.txt').write_bytes(text+b'changed')
 assert internet.prior_sources({'name':'Thread rolling machine'})==[]


def test_requested_candidate_pool_continues_past_first_source(tmp_path):
 class Multi(Web):
  def search(self,q):
   return {'urls':['https://novel.example/zx'+str(i) for i in range(5)],'provider':'fixture','status':'results'}
  def fetch(self,url):
   index=url[-1];model='ZX-4'+index
   return dict(text=TEXT.replace('ZX-47',model),final_url=url,sha256='synthetic',
       identity_claims=[dict(manufacturer='Novel Works',model=model,model_scope='model')])
 d=source();family=d['operations'][0]['equipment_families'][0];family['candidate_limit']=5
 service=m.Discovery(tmp_path,Model(),Multi(),max_pages=5,max_queries=1)
 result=service.family(d['operations'][0],family)
 assert len(result['candidates'])==5
 assert result['budget']['pages_attempted']==5


# --- Finding 2 regressions: navigation labels are not a machine identity --------

NAVIGATION='Home Products Brands Wysong Apexfold Rotary Finishing Machines Press Brakes Shears Contact.'
DEBURR_PROSE='Deburring machines remove burrs and round edges on laser cut parts.'


def deburring_document():
 doc=source();op=doc['operations'][0]
 op['name']='Deburr laser-cut edges';op['requirements']={'material':'Aluminium'}
 op['equipment_families'][0]={'name':'Metal deburring machine','rationale':'Remove burrs after cutting.',
                              'required_capability':'Edge deburring'}
 return doc


def deburr_claim(model):
 return Model(manufacturer='Wysong',model=model,manufacturer_quote='Wysong',model_quote=model,
              capability_quote=DEBURR_PROSE,rationale='Deburring matches the requested operation.')


def family_result(tmp_path,model,text):
 return m.Discovery(tmp_path,deburr_claim(model),Web(text)).run(deburring_document())['operations'][0]['family_results'][0]


def test_f2_recorded_navigation_identity_rejected(tmp_path):
 r=family_result(tmp_path,'Apexfold Rotary Finishing Machines',NAVIGATION+' '+DEBURR_PROSE)
 assert not r['candidates']
 assert any('navigation' in v['reason'] for v in r['rejected'])


def test_f2_model_code_only_in_menu_rejected(tmp_path):
 text=NAVIGATION.replace('Rotary Finishing Machines','AR-200')+' '+DEBURR_PROSE
 r=family_result(tmp_path,'Apexfold AR-200',text)
 assert not r['candidates'] and any('navigation' in v['reason'] for v in r['rejected'])


def test_f2_model_in_menu_and_product_text_accepted(tmp_path):
 text=NAVIGATION.replace('Rotary Finishing Machines','AR-200')+' The Wysong Apexfold AR-200 is a deburring machine. '+DEBURR_PROSE
 r=family_result(tmp_path,'Apexfold AR-200',text)
 assert [(c['manufacturer'],c['model']) for c in r['candidates']]==[('Wysong','Apexfold AR-200')]
 assert r['candidates'][0]['evidence'][0]['capability_quote']==DEBURR_PROSE


def test_f2_category_label_outside_navigation_is_only_a_lead(tmp_path):
 text='Wysong offers Apexfold Rotary Finishing Machines for sheet metal. '+DEBURR_PROSE
 r=family_result(tmp_path,'Apexfold Rotary Finishing Machines',text)
 assert not r['candidates'] and any('category' in v['reason'] for v in r['leads'])


def parse_html(monkeypatch,html,url='https://oem.example/products/ar-200'):
 import urllib.request
 from app.services import brochure_pipeline
 class Response:
  def __init__(self):self.body=html.encode()
  def __enter__(self):return self
  def __exit__(self,*a):return False
  def geturl(self):return url
  def read(self,n):chunk,self.body=self.body[:n],self.body[n:];return chunk
 class Opener:
  def open(self,request,timeout=None):return Response()
 monkeypatch.setattr(urllib.request,'build_opener',lambda *a:Opener())
 return brochure_pipeline.fetch_brochure_text(url)


MENU_HTML='''<html><body><header><nav><ul>
  <li><a href="/">Home</a></li>
  <li><a href="/products">Products</a></li>
  <li><a href="/brands/wysong">Wysong</a></li>
  <li><a href="/brands/apexfold">Apexfold</a></li>
  <li><a href="/rotary">Rotary Finishing Machines</a></li>
  <li><a href="/contact">Contact</a></li>
</ul></nav></header>
<main><h1>Wysong Apexfold AR-200 deburring machine</h1>
<p>Deburring machines remove burrs and round edges on laser cut parts.</p></main></body></html>'''


def test_f2_html_navigation_landmarks_recorded_and_used(monkeypatch):
 page=parse_html(monkeypatch,MENU_HTML)
 assert page['navigation_text']==['Home','Products','Wysong','Apexfold','Rotary Finishing Machines','Contact']
 assert 'Wysong Apexfold Rotary Finishing Machines' in ' '.join(page['text'].split())  # the flattening
 assert m.navigation_identity({'model':'Apexfold Rotary Finishing Machines'},page)
 assert not m.navigation_identity({'model':'Apexfold AR-200'},page)


def test_f2_multiline_menu_without_landmarks_rejected(tmp_path):
 # Real pages put each menu item on its own line; no nav markup survives.
 menu='\n'.join(['Home','Products','Brands','Wysong','Apexfold','Rotary Finishing Machines','Press Brakes','Contact'])
 r=family_result(tmp_path,'Apexfold Rotary Finishing Machines',menu+'\n'+DEBURR_PROSE)
 assert not r['candidates'] and any('navigation' in v['reason'] for v in r['rejected'])


def test_f2_tooling_offered_on_machine_page_is_not_a_machine():
 from engineering_evidence import machine_entity_check
 page='Thread rolling machines and circular thread rolling dies.'
 for model in ('Circular Thread Rolling Dies','Flat Die','Carbide Inserts','Tool Holder'):
  assert machine_entity_check({'model':model,'capability_quote':page})['status']=='contradicted',model
 for model in ('Thread Rolling Die Machine','Model 200E','TR-40 Press'):
  assert machine_entity_check({'model':model,'capability_quote':page})['status']!='contradicted',model


def test_f2_web_tools_and_documents_are_not_machines():
 from engineering_evidence import machine_entity_check
 for model in ('Laser Cutting Power Calculator','Machine Configurator','Deburring Selection Guide','DualCut Brochure','HST Datasheet'):
  assert machine_entity_check({'model':model})['status']=='contradicted',model
 for model in ('USA-HST-6000W-3015','DMV1000','Guide Rail Press 200'):
  assert machine_entity_check({'model':model})['status']!='contradicted',model


def test_f2_singular_product_type_without_model_code_is_a_lead_not_a_model():
 family={'name':'Laser cutting machine'}
 quote='Fiber laser cutting machine for sheet metal cutting.'
 good,reason=m.specific_identity_and_family(dict(manufacturer='Prakash Laser',model='Fiber Laser Cutting Machine',capability_quote=quote),family)
 assert not good and 'product type' in reason
 for model in ('LC-1325','TruLaser 3030 Machine'):
  assert m.specific_identity_and_family(dict(manufacturer='OEM',model=model,capability_quote=quote),family)[0],model


# --- Finding 3: discovery sources, catalogues and ranking -------------------

CATALOGUE='Novel Works thread rolling machine range: ZX-41, ZX-42 and ZX-43. Cold forms external threads by rolling.'

class Catalogue(Web):
 def fetch(self,url):
  self.fetches.append(url)
  return dict(text=CATALOGUE,final_url=url,sha256='synthetic',identity_claims=[
   dict(manufacturer='Novel Works',model='ZX-4'+str(i),model_scope='model') for i in (1,2,3)])

def catalogue_request(limit,excluded=()):
 d=source();family=d['operations'][0]['equipment_families'][0];family['candidate_limit']=limit
 family['excluded_model_identities']=[{'manufacturer':'Novel Works','model':v} for v in excluded]
 return d['operations'][0],family

def page_read(result):return [a for a in result['attempts'] if a.get('status')=='read'][0]

def test_f3_catalogue_page_yields_each_stated_model_with_own_evidence(tmp_path):
 web=Catalogue();model=Model();op,family=catalogue_request(5)
 r=m.Discovery(tmp_path,model,web,max_pages=1,max_queries=1).family(op,family)
 assert [c['model'] for c in r['candidates']]==['ZX-41','ZX-42','ZX-43'] and model.calls==1
 assert len(web.fetches)==1 and r['budget']['pages_attempted']==1
 for c in r['candidates']:
  assert c['model'] in c['evidence'][0]['model_quote']
  assert c['applicability']=='uncertain'
  assert any('page-level' in u for u in c['unresolved'])
 assert len({c['evidence'][0]['model_quote'] for c in r['candidates']})==3
 page=page_read(r)
 assert page['new_candidates']==3 and page['claims_not_evaluated']==0

def test_f3_catalogue_respects_requested_pool_and_reports_unevaluated_claims(tmp_path):
 op,family=catalogue_request(2)
 r=m.Discovery(tmp_path,Model(),Catalogue(),max_pages=1,max_queries=1).family(op,family)
 assert [c['model'] for c in r['candidates']]==['ZX-41','ZX-42']
 page=page_read(r)
 assert page['new_candidates']==2 and page['claims_not_evaluated']==1

def test_f3_excluded_model_does_not_hide_other_models_on_same_page(tmp_path):
 op,family=catalogue_request(1,excluded=['ZX-41'])
 r=m.Discovery(tmp_path,Model(),Catalogue(),max_pages=1,max_queries=1).family(op,family)
 assert [c['model'] for c in r['candidates']]==['ZX-42']
 assert 'excluded' in str(r['rejected'])

def reads(r):return [a for a in r['attempts'] if a.get('status')=='read']

def test_f3_catalogue_links_followed_to_model_pages(tmp_path):
 class Linked(Web):
  def search(self,q):self.queries.append(q);return {'urls':['https://novel.example/thread-rolling'],'provider':'fixture','status':'results'}
  def fetch(self,url):
   self.fetches.append(url)
   if url.endswith('/thread-rolling'):
    return dict(text='Novel Works thread rolling machines for external threads.',final_url=url,sha256='cat',
                linked_page_urls=['https://novel.example/thread-rolling/zx41','https://novel.example/thread-rolling/zx42','https://novel.example/about'])
   model='ZX-4'+url[-1]
   return dict(text=TEXT.replace('ZX-47',model),final_url=url,sha256=model,identity_claims=[dict(manufacturer='Novel Works',model=model,model_scope='model')])
 class Silent(Model):
  def structured(self,*a):self.calls+=1;return {'candidates':[]}
 web=Linked();d=source();family=d['operations'][0]['equipment_families'][0];family['candidate_limit']=2
 r=m.Discovery(tmp_path,Silent(),web,max_pages=3,max_queries=1).family(d['operations'][0],family)
 assert [c['model'] for c in r['candidates']]==['ZX-41','ZX-42']
 assert 'https://novel.example/about' not in web.fetches
 assert all(a['origin']=='link' and 'linked from' in a['rank_reason'] for a in reads(r)[1:])
 assert r['budget']['links_queued']==2 and r['budget']['pages_with_new_candidates']==2

def test_f3_empty_search_is_retried_not_reused(tmp_path):
 class Flaky(Web):
  def search(self,q):
   self.queries.append(q)
   if len(self.queries)==1:return {'urls':[],'provider':'fixture','status':'empty_or_blocked'}
   return {'urls':['https://novel.example/products/zx47'],'provider':'fixture','status':'results'}
 web=Flaky();service=m.Discovery(tmp_path,Model(),web,max_queries=1)
 assert not service.run(source())['summary']['candidate_records']
 assert service.run(source())['summary']['candidate_records']==1 and len(web.queries)==2

def test_f3_excluded_model_is_named_to_the_model_and_rejected_once(tmp_path):
 class Recording(Model):
  payloads=[]
  def structured(self,payload,schema,instructions):self.payloads.append(payload);return super().structured(payload,schema,instructions)
 class TwoPages(Web):
  def search(self,q):return {'urls':['https://novel.example/a','https://novel.example/b'],'provider':'fixture','status':'results'}
 model=Recording();d=source();family=d['operations'][0]['equipment_families'][0]
 family['excluded_model_identities']=[{'manufacturer':'Novel Works','model':'ZX-47'}]
 r=m.Discovery(tmp_path,model,TwoPages(),max_pages=2,max_queries=1).family(d['operations'][0],family)
 assert all(p['already_considered']==['novel works zx-47'] for p in model.payloads)
 assert sum('excluded' in v['reason'] for v in r['rejected'])==1 and not r['candidates']

def test_f3_failed_pages_do_not_use_the_read_budget(tmp_path):
 class Flaky(Web):
  def search(self,q):return {'urls':['https://dead.example/a','https://dead.example/b','https://novel.example/zx47'],'provider':'fixture','status':'results'}
  def fetch(self,url):
   self.fetches.append(url)
   return {'error':'HTTP 404'} if 'dead' in url else super().fetch(url)
 r=m.Discovery(tmp_path,Model(),Flaky(),max_pages=1,max_queries=1).run(source())['operations'][0]['family_results'][0]
 assert [c['model'] for c in r['candidates']]==['ZX-47']
 assert r['budget']['pages_failed']==2 and r['budget']['pages_read']==1

def test_f3_full_width_and_curly_characters_do_not_break_exact_quotes(tmp_path):
 page='Small Belt Deburring \uff06 Brushed Finish Machine (LJA RS450) \u2013 removes burrs from laser\u2011cut parts. LJA\u2019s deburring machines.'
 claim=Model(manufacturer='LJA',model='RS450',manufacturer_quote='Small Belt Deburring & Brushed Finish Machine (LJA RS450)',
             model_quote='Small Belt Deburring & Brushed Finish Machine (LJA RS450)',capability_quote="LJA's deburring machines.",
             rationale='Deburring matches.')
 r=m.Discovery(tmp_path,claim,Web(page)).run(deburring_document())['operations'][0]['family_results'][0]
 assert [(c['manufacturer'],c['model']) for c in r['candidates']]==[('LJA','RS450')], r['rejected']
 assert m.plain('A \uff06 B \u2013 C\u2019s') == "A & B - C's"

def test_f3_language_copies_are_one_page():
 key=m.same_page_key
 assert key('https://www.evotecgroup.com/de/deburring/') == key('https://evotecgroup.com/deburring')
 assert key('https://oem.example/en-us/products/rs450') == key('https://oem.example/products/rs450')
 assert key('https://oem.example/products/ab') != key('https://oem.example/products/cd')

def laser_document():
 doc=source();op=doc['operations'][0]
 op['name']='Laser cut';op['requirements']={'material':'Aluminium'}
 op['equipment_families'][0]={'name':'laser cutting equipment','rationale':'Cut the plate outline.','required_capability':'Fibre laser cutting'}
 return doc

def test_f3_no_recovery_without_a_sentence_naming_model_and_action(tmp_path):
 page='HSG G3015H fibre laser. Laser cutting for sheet metal. GH series can be combined with 3-60KW power.'
 weak=Model(manufacturer='HSG',model='G3015H',manufacturer_quote='HSG G3015H fibre laser.',model_quote='HSG G3015H fibre laser.',
            capability_quote='GH series can be combined with 3-60KW power.',rationale='Fibre laser.')
 r=m.Discovery(tmp_path,weak,Web(page)).run(laser_document())['operations'][0]['family_results'][0]
 assert not r['candidates'] and any('Capability quote' in v['reason'] for v in r['leads'])

@pytest.mark.parametrize('family,on_topic,off_topic',[
 ('Thread rolling machine','Thread rollers form external threads.','Threads lets you share posts.'),
 ('Laser cutting machine','Fibre laser for cut parts up to 25 mm.','Laser pointers for presentations.'),
 ('Metal deburring machine','Deburring machines remove burrs.','Metal roofing sheets in many colours.'),
 ('MIG welding equipment','Welders and welding wire for MIG.','Wedding planning services.'),
 ('CNC bending machine','Press brake for bending sheet metal.','Bent wood furniture.'),
 ('Hydraulic press','Hydraulic presses up to 500 t.','Press releases and news.'),
 ('CNC lathe','Turning centre and CNC lathes.','Latte art for baristas.'),
])
def test_f3_on_topic_gate_across_equipment_families(family,on_topic,off_topic):
 assert m.page_on_topic(family,on_topic)
 if family!='Hydraulic press':assert not m.page_on_topic(family,off_topic)

def test_f3_product_page_ranked_above_guide_with_reason(tmp_path):
 class Ranked(Web):
  def search(self,q):return {'urls':['https://dir.example/guide/threads','https://novel.example/thread-rolling/zx47'],'provider':'fixture','status':'results'}
 web=Ranked();r=m.Discovery(tmp_path,Model(),web,max_pages=1,max_queries=3).run(source())['operations'][0]['family_results'][0]
 assert web.fetches==['https://novel.example/thread-rolling/zx47']
 assert '2 of 2 equipment-family terms' in reads(r)[0]['rank_reason']
 assert r['budget']['searches_run']==1  # pool filled before a refined query was needed

def test_f3_weak_capability_quote_recovered_from_page_text(tmp_path):
 page=('HSG G3015H fibre laser. G3015H Technical Parameters Model Laser Power Cutting Area 3100mm*1550mm. '
       'GH series can be combined with 3-60KW power, suitable for different process.')
 weak=Model(manufacturer='HSG',model='G3015H',manufacturer_quote='HSG G3015H fibre laser.',model_quote='HSG G3015H fibre laser.',
            capability_quote='GH series can be combined with 3-60KW power, suitable for different process',rationale='Fibre laser.')
 r=m.Discovery(tmp_path,weak,Web(page)).run(laser_document())['operations'][0]['family_results'][0]
 assert [(c['manufacturer'],c['model']) for c in r['candidates']]==[('HSG','G3015H')]
 c=r['candidates'][0]
 assert 'Cutting Area' in c['evidence'][0]['capability_quote'] and c['applicability']=='uncertain'
 assert any('deterministic page search' in u for u in c['unresolved'])

def test_f3_weak_results_trigger_next_search_and_off_topic_pages_skip_the_model(tmp_path):
 class Noisy(Web):
  def search(self,q):
   self.queries.append(q)
   if len(self.queries)==1:return {'urls':['https://social.example/threads','https://howto.example/threads-in-os'],'provider':'fixture','status':'results'}
   return {'urls':['https://novel.example/thread-rolling/zx47'],'provider':'fixture','status':'results'}
  def fetch(self,url):
   self.fetches.append(url)
   if 'novel' in url:return super().fetch(url)
   return dict(text='Threads lets you share posts. Operating system threads share memory.',final_url=url,sha256='noise')
 model=Model();web=Noisy()
 r=m.Discovery(tmp_path,model,web,max_pages=1,max_queries=3).run(source())['operations'][0]['family_results'][0]
 assert [c['model'] for c in r['candidates']]==['ZX-47']
 assert web.fetches[0]=='https://novel.example/thread-rolling/zx47' and len(web.queries)==2
 assert model.calls==1  # no model call spent on the off-topic pages
 off=m.Discovery(tmp_path/'off',Model(),Noisy(),max_pages=1,max_queries=1).run(source())['operations'][0]['family_results'][0]
 assert off['budget']['pages_off_topic']==2 and off['budget']['pages_read']==0 and not off['candidates']

def test_f3_model_extraction_requests_two_identities_only_when_pool_needs_them(tmp_path):
 text='Novel Works ZX-47 is a thread rolling machine. Novel Works ZX-52 is a thread rolling machine. Cold forms external threads by rolling.'
 class Two(Model):
  def structured(self,payload,schema,instructions):
   self.requests.append((schema['properties']['candidates']['maxItems'],instructions))
   first=Model.structured(self,payload,schema,instructions)['candidates'][0]
   second=dict(first,model='ZX-52',manufacturer_quote='Novel Works ZX-52 is a thread rolling machine.',model_quote='ZX-52 is a thread rolling machine.')
   return {'candidates':[first,second][:self.requests[-1][0]]}
 d=source();family=d['operations'][0]['equipment_families'][0]
 single=Two();single.requests=[]
 r=m.Discovery(tmp_path/'one',single,Web(text),max_pages=1,max_queries=1).family(d['operations'][0],family)
 assert [c['model'] for c in r['candidates']]==['ZX-47']
 assert single.requests[0][0]==1 and 'at most one strongest exact model' in single.requests[0][1]
 family['candidate_limit']=5;pair=Two();pair.requests=[]
 r=m.Discovery(tmp_path/'two',pair,Web(text),max_pages=1,max_queries=1).family(d['operations'][0],family)
 assert [c['model'] for c in r['candidates']]==['ZX-47','ZX-52'] and pair.calls==1
 assert pair.requests[0][0]==5 and 'at most 5 distinct exact models' in pair.requests[0][1]
 assert page_read(r)['extraction_method']=='compact_local_model' and page_read(r)['new_candidates']==2

def test_f3_repeated_structured_entry_is_one_identity(tmp_path):
 class Repeated(Catalogue):
  def fetch(self,url):
   page=super().fetch(url);page['identity_claims']=page['identity_claims'][:1]*3;return page
 op,family=catalogue_request(5)
 r=m.Discovery(tmp_path,Model(),Repeated(),max_pages=1,max_queries=1).family(op,family)
 assert [c['model'] for c in r['candidates']]==['ZX-41'] and len(r['candidates'][0]['evidence'])==1
 assert not any('page-level' in u for u in r['candidates'][0]['unresolved'])
 assert page_read(r)['new_candidates']==1

def test_f3_spec_pages_rank_above_listings_and_articles(tmp_path):
 # Seen live: a used-machine category page and a 'top 15 suppliers' article were read
 # instead of specification pages; neither carries machine data.
 class Mixed(Web):
  def search(self,q):return {'urls':['https://market.example/data/category/thread-rolling-machines',
                                     'https://news.example/latest-news/top-10-thread-rolling-suppliers',
                                     'https://novel.example/thread-rolling/zx47-specifications.pdf'],'provider':'fixture','status':'results'}
 web=Mixed();r=m.Discovery(tmp_path,Model(),web,max_pages=1,max_queries=1).run(source())['operations'][0]['family_results'][0]
 assert web.fetches[0]=='https://novel.example/thread-rolling/zx47-specifications.pdf'
 assert 'specification/datasheet/catalogue address' in reads(r)[0]['rank_reason']


def test_f2_product_card_header_is_page_text(monkeypatch):
 html=('<html><body><header><nav><a href="/">Home</a><a href="/laser">Fiber Laser Cutting Machine</a></nav></header>'
       '<main><article><header><h2>KM-100NC Laser Metal Cutting Machine</h2></header><p>Cuts mild steel up to 12 mm.</p></article>'
       '</main><footer>Contact</footer></body></html>')
 page=parse_html(monkeypatch,html)
 assert page['navigation_text']==['Home','Fiber Laser Cutting Machine','Contact']
 assert not m.navigation_identity({'model':'KM-100NC'},page)


def test_f3_dated_news_address_is_a_listing_page():
 for url in ('https://emag.directindustry.com/2026/03/30/meet-ldsa-at-global-industrie','https://oem.example/2019/7/new-press'):
  assert m.LISTING_URL.search(url),url
 for url in ('https://novel.example/thread-rolling/zx47','https://oem.example/products/laser-2030/specs','https://oem.example/models/3015'):
  assert not m.LISTING_URL.search(url),url
