"""Node 1 static-import edges must bind to the actual shared contract objects.

These checks verify dependency edges only. They do not claim engineering-owner
algorithms or any other connection passed.
"""
import ast
import importlib
from pathlib import Path
import pytest
from tools import build_work_instruction_integration_ledger as inventory
from work_instruction import assembly_contracts as contracts

ROOT=Path(__file__).resolve().parents[1]
LEDGER=inventory.build()
NODES={n['id']:n for n in LEDGER['nodes']}
EDGES=[e for e in LEDGER['connections'] if e['target']=='wi_contracts' and e['architecture'].get('kind')=='dependency']


@pytest.mark.parametrize('edge',EDGES,ids=[e['id'] for e in EDGES])
def test_dependency_edge_imports_actual_shared_contract_objects(edge):
    found=[]
    for file in NODES[edge['source']]['implementation_files']:
        if not file.endswith('.py'):continue
        tree=ast.parse((ROOT/file).read_text(encoding='utf-8-sig'))
        imports=[node for node in ast.walk(tree) if isinstance(node,ast.ImportFrom)
                 and node.module and node.module.endswith('assembly_contracts')]
        if not imports:continue
        module=importlib.import_module(file.removesuffix('.py').replace('/','.'))
        for node in imports:
            for alias in node.names:
                assert alias.name!='*', 'Audit each imported contract explicitly'
                assert getattr(module,alias.asname or alias.name) is getattr(contracts,alias.name)
                found.append(alias.name)
    assert found, edge['id']+' lacks its declared shared-contract import'


@pytest.mark.parametrize('kind,value,unit,target,expected',[
    ('length',1,'m','mm',1000),
    ('angle',180,'degree','radian',3.141592653589793),
    ('duration',2,'minute','s',120),
])
def test_sharedscope_unit_vocabulary_calls_existing_measurement_owner(monkeypatch,kind,value,unit,target,expected):
    from backend.app.core import measurements
    original=measurements.normalize_measurement
    calls=[]
    def observed(*args,**kwargs):
        calls.append((args,kwargs))
        return original(*args,**kwargs)
    monkeypatch.setattr(measurements,'normalize_measurement',observed)
    supplied=contracts.Quantity(value=value,unit=unit,quantity_kind=kind)
    result=contracts.normalize_quantity(supplied,target)
    assert len(calls)==1
    assert result.original==supplied
    assert result.normalized.value==pytest.approx(expected)
    assert result.normalized.quantity_kind==kind
    assert result.validation_scope=='units_only'
