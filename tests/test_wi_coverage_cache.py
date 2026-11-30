from dataclasses import dataclass
from work_instruction.coverage_cache import runtime_key
from work_instruction.assembly_contracts import VersionedRecord


@dataclass(frozen=True)
class Package:
    result: object
    originals: dict
    parent: object=None


def test_cache_binds_result_bytes_and_parent_graph():
    child=Package(VersionedRecord(record_id='source',revision='1'),{'cad':b'original'})
    owner=Package(VersionedRecord(record_id='analysis',revision='1'),{},child)
    packages={'source':child,'owner':owner}
    key=runtime_key(packages)
    assert key==runtime_key(packages)
    child.originals['cad']=b'changed'
    assert key!=runtime_key(packages)
    child.originals['cad']=b'original'
    assert key==runtime_key(packages)
    changed=Package(VersionedRecord(record_id='analysis',revision='2'),{},child)
    assert key!=runtime_key({'source':child,'owner':changed})


def test_cache_binds_current_owner_code_stamp(monkeypatch):
    import sys
    module=sys.modules[__name__]
    package=Package(VersionedRecord(record_id='test',revision='1'),{})
    monkeypatch.setattr(module,'owner_stamp',lambda:'first',raising=False)
    before=runtime_key((package,))
    monkeypatch.setattr(module,'owner_stamp',lambda:'changed')
    assert before!=runtime_key((package,))


def test_repeated_coverage_reuses_only_unchanged_validated_runtime(tmp_path,monkeypatch):
    from types import SimpleNamespace as N
    import cad_interpretation_coverage as coverage
    from work_instruction.workflow_runtime import NativeRun
    run=NativeRun(tmp_path/'source.step',tmp_path,{})
    run.write=lambda *args:None
    request=N(validated_replace=lambda **kw:kw)
    run.products['source']=N(coverage=N(result=N(request=request)))
    package=Package(VersionedRecord(record_id='catalog',revision='1'),{'cad':b'original'})
    run.products['cad_task_parts']=package
    calls=[]
    def build(request,runtime):
        calls.append(request)
        return N(result=request,runtime=runtime)
    monkeypatch.setattr(coverage,'build_interpretation_coverage',build)
    run.refresh_coverage();saved=run.products['cad_coverage']
    run.ensure('cad_coverage')
    assert len(calls)==1 and run.products['cad_coverage'] is saved
    package.originals['cad']=b'changed'
    run.ensure('cad_coverage')
    assert len(calls)==2 and run.products['cad_coverage'] is not saved
