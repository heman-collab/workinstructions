"""Step 3: UI settings -> existing resolver -> exact source-owner snapshots."""
import json
from hashlib import sha256
from typing import get_args

import pytest
from work_instruction import standalone as app, workflow_runtime as runtime, planning_settings as settings
from work_instruction.assembly_contracts import VersionedRecord
from test_wi_standalone import server, request
from test_wi_standalone_workflow import imported


def supplied_settings(key='search.max_expansions', value=2000):
    return {'project_source': VersionedRecord(record_id='project-policy', revision='1').as_reference().model_dump(mode='json'),
            'consumers': [{'consumer_id': key} for key in get_args(settings.ConsumerId)],
            'overrides': [{'key': key, 'selection': {'state': 'set', 'value': value}}]}


def test_invalid_settings_reject_before_durable_revision(server, monkeypatch):
    service, store = server
    key = imported(store)
    submitted = []
    monkeypatch.setattr(store.executor, 'submit', lambda *args: submitted.append(args))
    headers = {'X-Local-Token': service.token, 'Content-Type': 'application/json'}
    status, raw, _ = request(service, f'/api/jobs/{key}/workflow',
                            json.dumps({'inputs': {'settings': supplied_settings('joining.torque', 12)}}).encode(), headers)
    assert status == 400, raw
    assert 'Unsupported setting key' in json.loads(raw)['error']
    assert store.get(key)['revisions'] == []
    assert submitted == []
    assert not list(store.folder(key).glob('*/workflow-inputs.json'))


def test_ui_settings_schema_comes_from_existing_owner(server):
    service, _ = server
    status, raw, headers = request(service, '/api/workflow/settings/schema')
    assert status == 200
    assert json.loads(raw) == settings.SettingsRequest.model_json_schema()
    assert 'planning-settings-schema.json' in headers['Content-Disposition']
    _, html, _ = request(service, '/')
    assert b'/api/workflow/settings/schema' in html


def test_settings_override_and_provenance_reach_source_owners(tmp_path):
    cq = pytest.importorskip('cadquery')
    source = tmp_path/'block.step'
    cq.exporters.export(cq.Workplane('XY').box(2, 3, 4), str(source))
    given = supplied_settings()
    expected = settings.resolve_settings(given)
    session = runtime.NativeRun(source, tmp_path/'run', {'settings': given})
    session.prepare()
    actual = session.products['settings']
    assert actual == expected
    effective = next(s for s in actual.settings if s.key == 'search.max_expansions')
    assert effective.selection.value == 2000
    assert effective.provenance[-1].source == expected.request.project_source
    context = session.products['source'].intake.result.request.context
    assert context.settings
    for dependency in context.settings:
        assert dependency.snapshot_sha256 == actual.fingerprint()
        assert dependency.relevant_settings_sha256 == actual.for_consumer(dependency.consumer_id).relevant_fingerprint()
    captured = session.directory/'workflow-inputs.json'
    assert json.loads(captured.read_text(encoding='utf-8'))['settings'] == given
    assert session.products['input_record'].revision == sha256(captured.read_bytes()).hexdigest()
    assert session.products['source'].source.content_sha256 == sha256(source.read_bytes()).hexdigest()
