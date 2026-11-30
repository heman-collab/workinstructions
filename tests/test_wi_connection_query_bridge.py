from types import SimpleNamespace as N
import pytest
from work_instruction.connection_query_bridge import scene_queries
from work_instruction.workflow_runtime import NativeRun,BY_ID

def scene(ids):
    return N(occurrences=[N(original=N(occurrence_id=i)) for i in ids],request=N(catalog=N(request=N(structure=N(request=N(world_frame_id='assembly-world'))))))

def test_exact_occurrences_are_queried_once_in_saved_world_frame(tmp_path):
    value=scene(['c','a','b'])
    queries=scene_queries(value)
    assert [(q.occurrence_a,q.occurrence_b) for q in queries]==[('a','b'),('a','c'),('b','c')]
    assert len({q.query_id for q in queries})==3
    assert all(q.frame_id=='assembly-world' for q in queries)
    assert queries==scene_queries(scene(['b','c','a']))
    runtime=NativeRun(tmp_path/'x.step',tmp_path/'run')
    request={'scene':value}
    runtime.native_defaults(BY_ID['wi_interfaces'],request,{})
    assert request['queries']==queries
    explicit={'scene':value,'queries':(queries[0],)}
    runtime.native_defaults(BY_ID['wi_interfaces'],explicit,{})
    assert len(explicit['queries'])==1

def test_pair_budget_and_invalid_identity_do_not_silently_drop_queries():
    with pytest.raises(ValueError,match='budget'):scene_queries(scene(['a','b','c']),2)
    with pytest.raises(ValueError,match='duplicate'):scene_queries(scene(['a','a']))
    with pytest.raises(ValueError,match='two physical'):scene_queries(scene(['a']))

def test_generated_queries_are_accepted_by_native_connection_owner(tmp_path):
    from test_wi_assembly_interfaces import prepared
    from work_instruction.assembly_interfaces import ConnectionRequest,query_connections
    sample=prepared(tmp_path,with_mating=False)
    data=sample.request.model_dump();data['queries']=scene_queries(sample.scene.result)
    request=ConnectionRequest.model_validate(data)
    result=query_connections(request)
    assert len(result.answers)==1
    assert result.answers[0].query==request.queries[0]

def test_runtime_does_not_mix_derived_coverage_revisions_into_connections(tmp_path):
    from test_wi_assembly_interfaces import prepared
    from work_instruction.assembly_contracts import VersionedRecord
    (tmp_path/'cad').mkdir()
    sample=prepared(tmp_path/'cad')
    coverage_id=sample.scene.result.request.coverage.record_id
    context=sample.request.context.validated_replace(dependencies=tuple(
        r for r in sample.request.context.dependencies if r.record_id!=coverage_id)+(VersionedRecord(record_id=coverage_id,revision='new-summary').as_reference(),))
    runtime=NativeRun(tmp_path/'x.step',tmp_path/'run')
    runtime.products.update(settings=sample.request.settings,wi_scene=sample.scene,
        cad_coverage=N(result=N(record_id=coverage_id)),cad_task_mates=sample.mating)
    runtime.context=lambda:context
    _,request,_=runtime.request_for(BY_ID['wi_interfaces'])
    assert all(r.record_id!=coverage_id for r in request.context.dependencies)
    assert request.scene==sample.scene.result and request.mating==sample.mating.result
    assert request.context.sources==context.sources
