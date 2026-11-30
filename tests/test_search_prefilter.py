"""Deterministic search prefilter regressions; no network or local AI required."""
import pytest
import manufacturing_engineer as m
from test_manufacturing_engineer import Web, Model, source, TEXT


def test_queries_normalize_all_fields_without_mutation():
    family={'name':' dimensional_measurement_equipment  ',
            'required_capability':'measure_hole_diameter', 'required_parameters':['accuracy_mm']}
    operation={'name':'inspect_finished_part'}
    queries=m.queries(operation,family)
    assert all('_' not in q for q in queries)
    assert queries[0]=='dimensional measurement machine'
    assert queries[1]=='site:directindustry.com dimensional measurement machine'
    assert 'measure hole diameter' in queries[2]
    assert 'accuracy mm' in queries[2]
    assert family['name']==' dimensional_measurement_equipment  '
    assert m.queries({'name':'Roll thread'},{'name':'Thread rolling machine'})[0].startswith('Thread rolling machine')


@pytest.mark.parametrize('text',[
    'Dimensional Fund Advisors offers investment strategies and portfolio measurement.',
    'Dimensional measurement of investment risk using financial models.',
    'Measurement of returns. Our dimensional approach helps investors.',
])
def test_financial_pages_make_no_ai_calls(tmp_path,text):
    doc=source(); doc['operations'][0]['equipment_families'][0]['name']='dimensional_measurement_equipment'
    model=Model()
    result=m.Discovery(tmp_path,model,Web(text)).run(doc)
    assert model.calls==0
    assert result['summary']['candidate_records']==0
    assert any(a.get('status')=='off_topic' for a in result['operations'][0]['family_results'][0]['attempts'])


@pytest.mark.parametrize('text',[
    'MX-500 is a coordinate measuring machine for inspecting machined parts.',
    'The QX-300 CMM measures part geometry.',
    'Dimensional inspection equipment for manufacturing.',
    'Optical metrology scanner for workpieces.',
])
def test_measurement_equipment_synonyms_pass_prefilter(text):
    assert m.extraction_page_on_topic('dimensional_measurement_equipment',text)


def test_unrelated_equipment_footer_does_not_rescue_finance_text():
    text='Dimensional measurement of investment returns. '+('Financial portfolio data. '*100)+' CNC machines.'
    assert not m.extraction_page_on_topic('dimensional_measurement_equipment',text)


@pytest.mark.parametrize('url',[
    'https://en.wikipedia.org/wiki/Laser_cutting',
    'https://reference.example/dictionary/thread-rolling',
    'https://oem.example/images/thread-rolling.PNG',
])
def test_rejected_urls_never_fetch_or_extract(tmp_path,url):
    class BadSource(Web):
        def search(self,q):return {'urls':[url],'provider':'fixture','status':'results'}
    model=Model();web=BadSource()
    result=m.Discovery(tmp_path,model,web).run(source())
    assert not web.fetches and model.calls==0
    assert any(a.get('status')=='filtered_source' for a in result['operations'][0]['family_results'][0]['attempts'])


def test_redirect_is_filtered_before_extraction(tmp_path):
    class Redirect(Web):
        def fetch(self,url):return {'text':TEXT,'final_url':'https://en.wikipedia.org/wiki/Thread_rolling'}
    model=Model()
    result=m.Discovery(tmp_path,model,Redirect()).run(source())
    assert model.calls==0 and result['summary']['candidate_records']==0


def test_good_product_after_irrelevant_page_reaches_model(tmp_path):
    class Mixed(Web):
        def search(self,q):return {'urls':['https://finance.example/returns','https://novel.example/products/zx47'], 'provider':'fixture','status':'results'}
        def fetch(self,url):
            return {'text':'Rolling financial returns and cutting costs.' if 'finance' in url else TEXT,'final_url':url}
    model=Model()
    result=m.Discovery(tmp_path,model,Mixed(),max_pages=1,max_queries=1).run(source())
    assert model.calls==1 and result['summary']['candidate_records']==1


def test_technical_pdf_and_product_catalogue_remain_eligible():
    assert m.source_rejection('https://oem.example/specifications/zx47.pdf') is None
    assert m.source_rejection('https://catalogue.example/industrial-manufacturer/thread-rolling') is None
    assert m.source_rejection('https://wikipedia.org.oem.example/products/zx47') is None
