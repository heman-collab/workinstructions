"""Standalone BOM intake transport to the existing immutable run reporter."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic_ns
from uuid import uuid4

from run_records import (ArtifactCandidate, PublicationRequest, RunEvent, RunManifest, RunStore, SCHEMA)
from work_instruction.assembly_contracts import ContractContext, OutputScope, RecordReference


def publish_intake(path, output, result):
    path, output = Path(path).resolve(), Path(output).resolve()
    source_hash = sha256(path.read_bytes()).hexdigest()
    if source_hash != result['source_sha256']:
        raise ValueError('BOM source changed after parsing')
    content = (json.dumps(result, indent=2, ensure_ascii=False)+'\n').encode('utf-8')
    digest = sha256(content).hexdigest()
    request_bytes = json.dumps({'source_sha256':source_hash, 'result_sha256':digest}, sort_keys=True).encode()
    def ref(name, value):
        return RecordReference(record_id=name, revision='1', record_sha256=value)
    request = ref('bom-intake-request', sha256(request_bytes).hexdigest())
    settings = ref('bom-intake-settings', sha256(b'parser-defaults; model identity retained in result').hexdigest())
    context = ContractContext(assembly_id='bom-intake', assembly_revision=source_hash,
        request=request, sources=[dict(source_id='bom', revision=source_hash, content_sha256=source_hash)],
        settings=(), dependencies=())
    run_id = uuid4().hex
    manifest = RunManifest(run_id=run_id, invocation_id=run_id, created_at=datetime.now(timezone.utc),
        context=context, effective_settings=settings, code_revision=sha256(Path(__file__).read_bytes()).hexdigest(),
        schema_versions=[dict(component='run_records',version=SCHEMA), dict(component='bom_semantics',version='bom-semantics-1')],
        input_paths=[str(path)], requested_profile='diagnostic')
    store = RunStore(output/'run_records')
    manifest_ref = store.create_run(manifest)
    start = monotonic_ns()
    def event(identity, kind, **kwargs):
        store.append_event(RunEvent(event_id=identity, run_id=run_id, owner_id='intake', stage_id='bom_intake',
            attempt_id='attempt-1', timestamp=datetime.now(timezone.utc), clock_session_id=run_id,
            elapsed_ns=monotonic_ns()-start, context=context, kind=kind,
            message='Structured BOM intake only; engineering acceptance is unassessed', **kwargs), expected_manifest=manifest_ref)
    event('start', 'stage_started')
    event('finish', 'stage_finished', outcome='succeeded')
    scope = OutputScope(request=request, requested_profile='diagnostic', produced_profile='diagnostic',
        requested_completion='incomplete', command_outcome='succeeded', engineering_completeness='unassessed',
        validation_scope='partial', search_quality='not_run', coverage='not_checked',
        document_integrity='not_checked', review='pending', publication='pending')
    decision = ref('intake-publication-decision', scope.fingerprint())
    event('outcome', 'run_outcome', output_scope=scope, related_records=[decision])
    report = store.read_report(run_id, expected_manifest=manifest_ref)
    artifact = ArtifactCandidate(artifact_id='interpreted-bom', relative_path='interpreted_bom.json',
        record=ref('interpreted-bom',digest), content_sha256=digest, byte_count=len(content),
        media_type='application/json',profile='diagnostic',context=context)
    publication = PublicationRequest(publication_id='bom-intake',run=manifest_ref,context=context,
        event_head_sha256=report.event_head_sha256,owner_id='intake',owner_publication_decision=decision,
        output_scope=scope,artifacts=[artifact])
    return store.publish(publication, {'interpreted-bom':content})
