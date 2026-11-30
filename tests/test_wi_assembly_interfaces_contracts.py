"""Offline evidence retrieval/schema controls; no CAD runtime is required."""
from hashlib import sha256
import json
from pathlib import Path

import pytest
from work_instruction import assembly_interfaces as query


def example():
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/ASSEMBLY_CONNECTION_QUERY_INDEX.json').read_text())
    entry=index['examples'][0]
    request=query.ConnectionRequest.model_validate_json((root/entry['path']).read_text())
    return root,index,entry,request


def test_exported_connection_schemas_match_current_contracts():
    root,index,_,_=example()
    for item in index['schemas']:
        assert json.loads((root/item['path']).read_text())==getattr(query,item['class_name']).model_json_schema()


def test_captured_example_binds_actual_original_source_bytes():
    root,_,entry,request=example()
    bindings={s.source_id:s for s in request.context.sources}
    assert sha256((root/entry['cad_original']).read_bytes()).hexdigest()==bindings['model'].content_sha256
    assert sha256((root/entry['bom_original']).read_bytes()).hexdigest()==bindings['bom'].content_sha256
    assert request.owner_sha256==query.owner_stamp()


def test_offline_query_reuses_captured_evidence_without_runtime_materialization(monkeypatch):
    import universal_cad_interpreter as interpreter
    import cad_mating_analysis as mating
    import cad_feature_recognition as features
    def forbidden(*args,**kwargs): raise AssertionError('Offline retrieval cannot execute CAD analysis')
    for owner,names in ((interpreter,('interpret_cad','interpret_geometry')),(mating,('build_mating_analysis','reload_mating_analysis','_read_step_shapes')),
            (features,('build_part_features','reload_part_features')),(query.scene_owner,('build_scene','reload_scene'))):
        for name in names: monkeypatch.setattr(owner,name,forbidden)
    request=example()[3]; result=query.query_connections(request)
    assert result.answers[0].geometric_connections
    assert not result.coverage.budget_exhausted
    assert result.owner_coverage[1].result is None
    assert query.reload_connections(result.model_dump_json(),request)==result


def test_offline_payload_retains_missing_fields_and_rejects_tampering():
    request=example()[3];result=query.query_connections(request)
    restored=query.ConnectionResult.model_validate_json(query.owner_payload(result,request).data_json)
    assert restored==result
    assert next(f for f in restored.answers[0].fields if f.field=='locations').status=='not_supplied'
    data=result.model_dump(mode='json');data['coverage']['complete_connection_recovery']=True
    with pytest.raises(ValueError): query.reload_connections(json.dumps(data),request)
