"""Portable joining draft contracts and explicit source artifact examples."""
from hashlib import sha256
import json
from pathlib import Path
import pytest
from work_instruction import assembly_joining_proposals as joining


def example():
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/JOINING_METHOD_PROPOSALS_INDEX.json').read_text())
    entry=index['examples'][0]
    return root,index,entry,joining.JoiningRequest.model_validate_json((root/entry['path']).read_text())


def test_exported_joining_schemas_match_current_contracts():
    root,index,_,_=example()
    for item in index['schemas']:
        assert json.loads((root/item['path']).read_text())==getattr(joining,item['class_name']).model_json_schema()


def test_current_bom_example_binds_original_sources_without_inventing_hardware():
    root,_,entry,request=example();sources={s.source_id:s for s in request.context.sources}
    assert sha256((root/entry['cad_original']).read_bytes()).hexdigest()==sources['model'].content_sha256
    assert sha256((root/entry['bom_original']).read_bytes()).hexdigest()==sources['bom'].content_sha256
    result=joining.propose_joining(request)
    known={o.original.occurrence_id for o in request.connections.request.scene.occurrences}
    assert result.proposals and all(h.occurrence_id in known for p in result.proposals for h in p.hardware)
    assert all(h.status=='unconfirmed' for p in result.proposals for h in p.hypotheses)
    assert not result.coverage.complete_assembly_joining


def test_offline_draft_generation_and_handoff_do_not_execute_recognition(monkeypatch):
    import universal_cad_interpreter as interpreter
    import cad_feature_recognition as features
    import cad_mating_analysis as mating
    def forbidden(*args,**kwargs): raise AssertionError('Joining drafts cannot execute CAD recognition')
    for owner,names in ((interpreter,('interpret_cad','interpret_geometry')),(features,('build_part_features','reload_part_features')),
            (mating,('build_mating_analysis','reload_mating_analysis','_read_step_shapes')),(joining.scene_owner,('build_scene','reload_scene'))):
        for name in names:monkeypatch.setattr(owner,name,forbidden)
    request=example()[3];result=joining.propose_joining(request)
    assert joining.reload_joining(result.model_dump_json(),request)==result
    for consumer in ('Joining specification validator','Joining engineering calculations','Joining tooling requirements','Base planning input handoff','Base-to-prerequisite handoff'):
        handoff=joining.joining_handoff(result,request,consumer)
        assert handoff.proposals==result.proposals and handoff.coverage==result.coverage
        assert handoff.unassigned_native==result.unassigned_native
        assert all(p.selected_method is None and not p.engineering_validated for p in handoff.proposals)


def test_portable_snapshot_cannot_promote_a_hypothesis_or_hide_shared_questions():
    request=example()[3];result=joining.propose_joining(request)
    data=result.model_dump(mode='json');data['proposals'][0]['selected_method']='mechanical_fastening'
    with pytest.raises(ValueError):joining.reload_joining(json.dumps(data),request)
    data=result.model_dump(mode='json');data['proposals'][0]['unresolved_specifications']=[]
    with pytest.raises(ValueError):joining.reload_joining(json.dumps(data),request)
