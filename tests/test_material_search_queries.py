import time
import pytest
import manufacturing_engineer as m
from app.services.equipment_queries import machine_query, material_category
from app.services import machine_source_finder as finder

@pytest.mark.parametrize('material,expected',[('Aluminium 6061-T6','metal'),('stainless steel','metal'),('ABS','plastic'),('glass','nonmetal'),('unknown',''),('steel and plastic','')])
def test_category(material,expected):
    assert material_category(material)==expected

def test_both_paths_use_same_query(monkeypatch):
    recorded=[]
    def search(query,deadline):
        recorded.append(query);return [],[]
    monkeypatch.setattr(finder,'search_product_pages',search)
    finder.find_process_product_pages('laser cut',material='Aluminium 6061-T6',deadline=time.monotonic()+10)
    downstream=m.queries({'name':'laser cutting','requirements':{'material':'Aluminium','material_specification':'6061-T6'}},{'name':'laser cutting equipment'})
    assert recorded[0]==downstream[0]=='metal laser cutting machine'
    assert recorded[1]==downstream[1]=='site:directindustry.com metal laser cutting machine'
    assert machine_query('metal laser cutting machine','aluminium')=='metal laser cutting machine'
