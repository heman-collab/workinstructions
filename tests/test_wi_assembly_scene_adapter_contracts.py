"""Portable scene contracts/example: no CAD runtime is required for absent geometry."""
import json
from pathlib import Path

import pytest
import cad_format_adapters as adapters
import cad_assembly_structure as structure
import cad_part_catalog as catalogue
from work_instruction import assembly_scene_adapter as scene, cad_bom_matcher as matching


def sample():
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/PLANNING_SCENE_ADAPTER_INDEX.json').read_text())
    example=index['examples'][0]
    request=scene.SceneRequest.model_validate_json((root/example['path']).read_text())
    mr=request.matching.request.validated_replace(engine=matching.engine_stamp())
    ar=mr.structure.request.adapter
    source=adapters.reload_adapted_package(ar.model_dump_json(),ar.request,{'model':(root/example['cad_original']).read_bytes()}, {})
    sp=structure.reload_assembly_structure(mr.structure.model_dump_json(),mr.structure.request,source)
    cp=catalogue.reload_part_catalog(request.catalog.model_dump_json(),request.catalog.request,sp)
    mp=matching.build_matching(mr,sp,None,{mr.bom.source.source_id:(root/example['bom_original']).read_bytes()})
    refs={r.record_id:r for r in request.context.dependencies}; refs[mp.result.record_id]=mp.result.as_reference()
    # Explicit new runtime request; never accept an old engine-bound result as current.
    request=request.validated_replace(engine=scene.engine_stamp(),matching=mp.result,context=request.context.validated_replace(dependencies=tuple(refs.values())))
    return request,scene.SceneRuntime(cp,mp)


def test_exported_scene_schemas_match_current_contracts():
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/PLANNING_SCENE_ADAPTER_INDEX.json').read_text())
    for item in index['schemas']:
        assert json.loads((root/item['path']).read_text())==getattr(scene,item['class_name']).model_json_schema()


def test_unavailable_source_has_no_fabricated_model_and_roundtrips():
    req,runtime=sample()
    package=scene.build_scene(req,runtime)
    assert package.result.model is None and not package.geometry and not package.result.occurrences
    assert package.result.availability[0].status=='missing_inputs'
    assert package.result.request.matching.request.bom.rows
    assert scene.reload_scene(package.result.model_dump_json(),req,runtime).result==package.result


def test_unavailable_scene_handoff_is_explicit_and_unknown_consumer_rejected():
    req,runtime=sample();package=scene.build_scene(req,runtime)
    handoff=scene.scene_handoff(package,req,'planning')
    assert handoff.availability.status=='missing_inputs' and handoff.model is None
    with pytest.raises(ValueError,match='consumer'): scene.scene_handoff(package,req,'not-requested')


def test_serialized_unavailable_scene_cannot_hide_model_or_readiness_gap():
    req,runtime=sample();package=scene.build_scene(req,runtime)
    data=package.result.model_dump(mode='json');data['availability'][0]['status']='inputs_available'
    with pytest.raises(ValueError,match='snapshot'): scene.reload_scene(json.dumps(data),req,runtime)
