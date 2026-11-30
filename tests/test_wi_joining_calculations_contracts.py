"""Portable artifact and exact consumer handoff checks; no CAD runtime required."""
import json
from pathlib import Path

import pytest
import joining_engineering_calculations as owner


def example():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root/'docs/JOINING_ENGINEERING_CALCULATIONS_INDEX.json').read_text())
    request = owner.CalculationRequest.model_validate_json((root/index['examples'][0]['path']).read_text())
    return root, index, request


def test_exported_calculation_schemas_match_implemented_contracts():
    root, index, _ = example()
    for schema in index['schemas']:
        assert json.loads((root/schema['path']).read_text()) == getattr(owner,schema['class_name']).model_json_schema()


def test_offline_calculations_and_both_consumer_handoffs_preserve_original_inputs(monkeypatch):
    from work_instruction import assembly_interfaces, assembly_scene_adapter, assembly_joining_proposals
    def forbidden(*args, **kwargs):
        raise AssertionError('Calculation cannot rebuild source CAD evidence')
    for module,names in ((assembly_interfaces,('query_connections',)),
                         (assembly_scene_adapter,('build_scene','reload_scene')),
                         (assembly_joining_proposals,('propose_joining',))):
        for name in names: monkeypatch.setattr(module,name,forbidden)
    request = example()[2]
    result = owner.calculate_joining(request)
    assert result.coverage.calculated_jobs == 6
    for consumer in ('Joining specification validator','Joining tooling requirements'):
        handoff = owner.calculation_handoff(result,request,consumer)
        assert handoff.result == result
        assert tuple(row.original for row in handoff.result.results) == request.jobs
        assert owner.reload_handoff(handoff.model_dump_json(),request,consumer) == handoff


def test_exported_snapshot_cannot_alter_calculated_values_or_hide_limits():
    request = example()[2]
    result = owner.calculate_joining(request)
    data = result.model_dump(mode='json')
    data['results'][0]['assessment']['values'][0]['quantity']['value'] += 1
    with pytest.raises(ValueError): owner.reload_calculations(json.dumps(data),request)
    data = result.model_dump(mode='json');data['limitations'] = []
    with pytest.raises(ValueError): owner.reload_calculations(json.dumps(data),request)


def test_exported_handoff_is_bound_to_the_requested_consumer():
    request = example()[2];result = owner.calculate_joining(request)
    handoff = owner.calculation_handoff(result,request,'Joining tooling requirements')
    with pytest.raises(ValueError):
        owner.reload_handoff(handoff.model_dump_json(),request,'Joining specification validator')
