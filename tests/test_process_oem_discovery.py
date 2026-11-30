import hashlib

import json

from collections import OrderedDict

from concurrent.futures import ThreadPoolExecutor

from threading import Event

from app.services import brochure_discovery as bd, machine_source_finder as finder

def markup(manufacturer_url='https://novel-oem.example', model='ZX-900'):
    return '<html><script type="application/ld+json">'+json.dumps({
        '@context':'https://schema.org','@type':'Product','name':'Precision laser cutter',
        'model':model,'manufacturer':{'@type':'Organization','name':'Novel Tools','url':manufacturer_url}
    })+'</script><body>Novel Tools ZX-900 precision laser cutting machine<a href="https://documents.example/ZX900.pdf">Brochure</a></body></html>'

def test_new_manufacturer_and_model_need_no_catalog_entry():
    result=finder.extract_oem_product_claims(markup(),'https://novel-oem.example/products/zx900')
    assert result[0]['manufacturer']=='Novel Tools' and result[0]['model']=='ZX-900'
    assert result[0]['model_scope']=='model'

def test_dealer_and_brand_only_markup_do_not_pass_oem_gate():
    assert not finder.extract_oem_product_claims(markup(),'https://dealer.example/products/zx900')
    assert not finder.extract_oem_product_claims(markup().replace('"manufacturer"','"brand"'),'https://novel-oem.example/products/zx900')

def test_brand_requires_matching_site_publisher_and_url():
    data={'@graph':[{'@type':'ProductModel','name':'AB-7','brand':{'name':'New OEM','url':'https://new.example'}},
                   {'@type':'WebSite','publisher':{'@type':'Organization','name':'New OEM','url':'https://new.example'}}]}
    raw='<script type="application/ld+json">'+json.dumps(data)+'</script>'
    assert finder.extract_oem_product_claims(raw,'https://new.example/product')
    assert not finder.extract_oem_product_claims(raw,'https://dealer.example/product')

def test_process_stemming_and_negative_evidence():
    assert finder.process_text_evidence('laser cutting','Laser cut sheet metal')['matched']
    assert not finder.process_text_evidence('laser cutting','Not suitable for laser cutting.')['matched']

def test_schema_reference_resolution_and_malformed_data():
    data={'@graph':[{'@type':'Organization','@id':'#maker','name':'New OEM','url':'https://new-oem.example'},
                    {'@type':'ProductModel','name':'RX-7','manufacturer':{'@id':'#maker'}},
                    {'@type':[{},'Other']}]}
    raw='<script type="application/ld+json">'+json.dumps(data)+'</script>'
    assert finder.extract_oem_product_claims(raw,'https://new-oem.example/product')[0]['model']=='RX-7'
    assert finder.extract_oem_product_claims('<script type="application/ld+json">bad json</script>','https://new-oem.example')==[]

def fixture_fetch(monkeypatch,tmp_path,pdf_text='Novel Tools ZX-900 precision laser cutting 5 kW',product_page=None):
    from app.services import brochure_pipeline, knowledge_loader
    raw=markup() if product_page is None else product_page
    page_path=tmp_path/'page.html';page_path.write_text(raw)
    def fetch(url,**kwargs):
        if url.endswith('.pdf'):
            return {'url':url,'final_url':url,'format':'pdf','text':pdf_text,
                'sha256':hashlib.sha256(pdf_text.encode()).hexdigest(),
                'evidence':{'raw_file':'fixture.pdf','text_file':'fixture.txt'},'extraction_limits':{'max_pages':40}}
        return {'url':url,'final_url':url,'format':'html','text':'Novel Tools ZX-900 precision laser cutting machine',
                'evidence':{'raw_file':str(page_path)},'linked_pdf_urls':['https://documents.example/ZX900.pdf']}
    monkeypatch.setattr(brochure_pipeline,'fetch_brochure_text',fetch)
    monkeypatch.setattr(finder,'find_process_product_pages',lambda *a,**k:(['https://novel-oem.example/products/zx900'],[]))
    monkeypatch.setattr(knowledge_loader,'load_machine_identities',lambda:(_ for _ in ()).throw(AssertionError('Catalog must not be consulted')),raising=False)

def test_process_discovers_unseen_model_and_oem_linked_cdn(monkeypatch,tmp_path):
    fixture_fetch(monkeypatch,tmp_path)
    result=bd._discover_process_machines({'process':'laser cutting','constraints':{'thickness_mm':4}})
    assert result['status']=='oem_brochure_candidates'
    machine=result['machines'][0]
    assert machine['model']=='ZX-900' and machine['id'].startswith('OEM-')
    assert machine['brochure']['document_sha256']
    assert machine['source_url']=='https://documents.example/ZX900.pdf'
    assert machine['constraints_for_review']=={'thickness_mm':4}
    assert machine['adoption']['sales_rank_verified'] is False
    assert machine['model_specifications']['selected_model']=='ZX-900'
    assert machine['model_specifications']['source']['document_sha256']==machine['brochure']['document_sha256']

def test_wrong_model_or_unrelated_process_is_not_recommended(monkeypatch,tmp_path):
    fixture_fetch(monkeypatch,tmp_path,pdf_text='Novel Tools ZX-910 precision laser cutting 5 kW')
    assert not bd._discover_process_machines({'process':'laser cutting'})['machines']
    fixture_fetch(monkeypatch,tmp_path)
    assert not bd._discover_process_machines({'process':'rubber injection molding'})['machines']

def test_brand_mismatch_rejected_even_for_linked_pdf(monkeypatch,tmp_path):
    fixture_fetch(monkeypatch,tmp_path,pdf_text='Other Company ZX-900 laser cutting 5 kW')
    assert not bd._discover_process_machines({'process':'laser cutting'})['machines']

def test_category_page_follows_same_site_child_product(monkeypatch,tmp_path):
    from app.services import brochure_pipeline
    fixture_fetch(monkeypatch,tmp_path)
    original=brochure_pipeline.fetch_brochure_text
    category=tmp_path/'category.html';category.write_text('<html>Laser cutting machines</html>')
    def fetch(url,**kwargs):
        if url=='https://novel-oem.example/products':
            return {'final_url':url,'format':'html','text':'Laser cutting machines',
                    'evidence':{'raw_file':str(category)},
                    'linked_page_urls':['https://novel-oem.example/products/zx900']}
        return original(url,**kwargs)
    monkeypatch.setattr(brochure_pipeline,'fetch_brochure_text',fetch)
    monkeypatch.setattr(finder,'find_process_product_pages',lambda *a,**k:(['https://novel-oem.example/products'],[]))
    result=bd._discover_process_machines({'process':'laser cutting'})
    assert result['machines'][0]['model']=='ZX-900'
    assert result['attempts'][0]['followed_product_pages']==['https://novel-oem.example/products/zx900']


def test_model_arrays_preserve_each_identity_and_authority():
    raw=markup(model=['ZX-900',{'name':'ZX-901'},'ZX-900',None,42])
    claims=finder.extract_oem_product_claims(raw,'https://novel-oem.example/products/laser')
    assert [c['model'] for c in claims]==['ZX-900','ZX-901']
    assert all(c['manufacturer']=='Novel Tools' for c in claims)
    assert not finder.extract_oem_product_claims(raw,'https://dealer.example/products/laser')


def test_model_array_reaches_pdf_and_keeps_wrong_model_rejected(monkeypatch,tmp_path):
    fixture_fetch(monkeypatch,tmp_path,product_page=markup(model=['ZX-900','ZX-901']))
    result=bd._discover_process_machines({'process':'laser cutting'})
    assert [m['model'] for m in result['machines']]==['ZX-900']
    assert result['attempts'][0]['documents'][0]['accepted_models']==['ZX-900']


def test_multiword_owner_and_manufacturing_statement_are_required():
    raw='<footer>Copyright 2026 Novel Tools. All rights reserved.</footer><p>We specialize in manufacturing laser machines.</p><h1>ZX-900</h1>'
    assert finder.extract_oem_product_claims(raw,'https://noveltools.example/product')[0]['manufacturer']=='Novel Tools'
    assert not finder.extract_oem_product_claims(raw,'https://noveltoolsdealer.example/product')
    assert not finder.extract_oem_product_claims(raw.replace('We specialize in manufacturing laser machines.','We sell laser machines.'),'https://noveltools.example/product')
    assert not finder.extract_oem_product_claims(raw+'<p>Authorized reseller</p>','https://noveltools.example/product')
    category=raw.replace('<h1>ZX-900</h1>','<h1>Waterjet machines</h1><h2>No payment for 3 months</h2><h2>8 years of service</h2>')
    assert not finder.extract_oem_product_claims(category,'https://noveltools.example/product')


def test_same_host_organization_can_supply_owner_but_not_manufacturing_proof():
    org='<script type="application/ld+json">'+json.dumps({'@type':'Organization','name':'Novel Tools','url':'https://novel-oem.example'})+'</script>'
    raw=org+'<p>We design and manufacture laser machines.</p><h1>ZX-900</h1>'
    assert finder.extract_oem_product_claims(raw,'https://novel-oem.example/product')[0]['model']=='ZX-900'
    assert not finder.extract_oem_product_claims(org+'<h1>ZX-900</h1>','https://novel-oem.example/product')
    assert not finder.extract_oem_product_claims(raw,'https://reseller.example/product')


def test_search_filters_dictionary_and_assets_before_fetch(monkeypatch):
    import time
    urls=['https://dictionary.cambridge.org/dictionary/english/industrial',
          'https://usdictionary.com/definitions/industrial/',
          'https://oem.example/products/waterjet.webp','https://oem.example/products/waterjet/']
    monkeypatch.setattr(bd,'_ddg_candidates',lambda *a,**k:(urls,''))
    pages,_=finder.find_process_product_pages('waterjet',deadline=time.monotonic()+5)
    assert pages==[urls[-1]]


def test_catalog_referrals_keep_only_relevant_products_or_oem_link():
    raw='''<a href="/pdf/oem/punch-press/1.html">Punch press</a>
           <a href="/pdf/oem/laser-cutter/2.html">Laser cutting</a>
           <a href="https://oem.example/">Manufacturer website</a>'''
    result=finder.catalog_referrals(raw,'https://pdf.directindustry.com/pdf/oem.html','laser cutting')
    assert result==['https://pdf.directindustry.com/pdf/oem/laser-cutter/2.html','https://oem.example/']


def test_blocked_host_recovers_to_oem_and_retains_pdf_checks(monkeypatch,tmp_path):
    from app.services import brochure_pipeline
    fixture_fetch(monkeypatch,tmp_path)
    original=brochure_pipeline.fetch_brochure_text
    def fetch(url,**kw):
        if 'blocked.example' in url:return {'error':'HTTP Error 403: Forbidden'}
        return original(url,**kw)
    monkeypatch.setattr(brochure_pipeline,'fetch_brochure_text',fetch)
    monkeypatch.setattr(finder,'find_process_product_pages',lambda *a,**k:(['https://blocked.example/products/laser'],[]))
    queries=[]
    def search(query,deadline):
        queries.append(query)
        return ['https://novel-oem.example/products/zx900','https://oem.example/photo.webp'],[]
    monkeypatch.setattr(finder,'search_product_pages',search)
    result=bd._discover_process_machines({'process':'laser cutting'})
    assert [m['model'] for m in result['machines']]==['ZX-900']
    assert '-site:blocked.example' in queries[0]
    assert result['attempts'][0]['rejection']=='Page access failed'
    assert result['attempts'][0]['recovery_pages']==['https://novel-oem.example/products/zx900']


def test_category_follows_cross_path_product_but_not_image(monkeypatch,tmp_path):
    from app.services import brochure_pipeline
    fixture_fetch(monkeypatch,tmp_path)
    original=brochure_pipeline.fetch_brochure_text
    category=tmp_path/'landing.html';category.write_text('<h1>Laser cutting machines</h1>')
    def fetch(url,**kw):
        if '/solutions/' in url:return {'format':'html','final_url':url,'text':'Laser cutting machines',
             'evidence':{'raw_file':str(category)},'linked_page_urls':[
                 'https://novel-oem.example/solutions/laser.webp','https://novel-oem.example/products/zx900']}
        assert not url.endswith('.webp')
        return original(url,**kw)
    monkeypatch.setattr(brochure_pipeline,'fetch_brochure_text',fetch)
    monkeypatch.setattr(finder,'find_process_product_pages',lambda *a,**k:(['https://novel-oem.example/solutions/laser'],[]))
    result=bd._discover_process_machines({'process':'laser cutting'})
    assert [m['model'] for m in result['machines']]==['ZX-900']
    assert result['attempts'][0]['rejection']=='OEM manufacturer/model identity not established'
