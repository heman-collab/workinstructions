"""Acceptance tests for local run history, status fidelity and publication."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

import run_records as rr
from work_instruction.assembly_contracts import ContractContext, InformationExchange, OutputScope, RecordReference


def ref(name="request", revision="1", digest="a"):
    return RecordReference(record_id=name,revision=revision,record_sha256=digest*64)


def context(**updates):
    data=dict(assembly_id="assembly",assembly_revision="A",request=ref(),
              sources=[dict(source_id="CAD",revision="A",content_sha256="b"*64)],settings=[],dependencies=[ref("specification")])
    data.update(updates)
    return ContractContext(**data)


def manifest(**updates):
    data=dict(run_id="run-1",invocation_id="command-1",created_at=datetime(2026,11,26,tzinfo=timezone.utc),context=context(),
              effective_settings=ref("settings"),code_revision="implementation-test-1",
              schema_versions=[dict(component="contracts",version="work-instruction-contracts/1")],
              runtime_versions=[dict(component="cad_kernel",version="not_used")],requested_profile="validated_planning_draft")
    data.update(updates)
    return rr.RunManifest(**data)


def event(name="start", kind="stage_started", **updates):
    data=dict(event_id=name,run_id="run-1",owner_id="wi_plan",stage_id="scene",attempt_id="attempt-1",
              timestamp=datetime(2026,11,26,0,0,1,tzinfo=timezone.utc),clock_session_id="process-1",elapsed_ns=1,
              context=context(),kind=kind,message="Owner event")
    data.update(updates)
    return rr.RunEvent(**data)


def scope(**updates):
    data=dict(request=ref(),requested_profile="validated_planning_draft",produced_profile="diagnostic",requested_completion="blocked",
              command_outcome="succeeded",engineering_completeness="incomplete",validation_scope="partial",search_quality="no_complete_candidate",
              coverage="blocked",document_integrity="not_checked",review="pending",publication="pending",open_execution_requirement_ids=["inspect-before-use"])
    data.update(updates)
    return OutputScope(**data)


@pytest.fixture
def store(tmp_path):
    s=rr.RunStore(tmp_path/'reports')
    s.create_run(manifest())
    return s


def append(store, e):
    return store.append_event(e,expected_manifest=manifest().as_reference())


def publication(store, name="draft-1", *, output=None, current=None, record_event=True):
    current=current or context(); output=output or scope(request=current.request)
    if record_event:
        append(store,event(f"outcome-{name}","run_outcome",context=current,output_scope=output,related_records=[ref("publish-decision")]))
    report=store.read_report("run-1")
    content=b"Diagnostic draft\n"
    artifact=rr.ArtifactCandidate(artifact_id="draft",relative_path="pages/draft.txt",record=ref("draft"),
        content_sha256=hashlib.sha256(content).hexdigest(),byte_count=len(content),media_type="text/plain",profile=output.produced_profile,context=current)
    request=rr.PublicationRequest(publication_id=name,run=manifest().as_reference(),context=current,event_head_sha256=report.event_head_sha256,
        owner_id="wi_plan",owner_publication_decision=ref("publish-decision"),output_scope=output,artifacts=[artifact])
    return request,{"draft":content}


def test_run_creation_is_immutable_exact_retry_and_reopen_preserves_manifest(store):
    expected=manifest().as_reference()
    assert store.create_run(manifest())==expected
    report=rr.RunStore(store.root).read_report("run-1",expected_manifest=expected)
    assert report.manifest==manifest() and report.events==()
    assert report.summary()["owner_output_scope"] is None
    with pytest.raises(rr.RunRecordError): store.create_run(manifest(code_revision="different"))
    with pytest.raises(rr.RunRecordError): store.read_report("run-1",expected_manifest=ref("run-1",digest="b"))


def test_parent_child_correlation_and_versions_are_retained(tmp_path):
    s=rr.RunStore(tmp_path/'records'); parent=manifest()
    parent_ref=s.create_run(parent)
    child=manifest(run_id="child",parent_run=parent_ref)
    s.create_run(child)
    loaded=s.read_report("child").manifest
    assert loaded.parent_run==parent_ref and loaded.runtime_versions==child.runtime_versions
    with pytest.raises(ValidationError): manifest(parent_run=ref("run-1"))


@pytest.mark.parametrize("bad",["../outside","a/b","C:escape","\\server",".hidden","con","NUL.txt","trailing.","space name",""])
def test_run_and_publication_storage_ids_reject_unsafe_windows_paths(bad):
    with pytest.raises(ValidationError): manifest(run_id=bad)


def test_input_collision_is_rejected_before_any_output_is_written(tmp_path):
    source=tmp_path/'source.step'; source.write_bytes(b"CAD")
    s=rr.RunStore(tmp_path)
    with pytest.raises(rr.RunRecordError,match="input"): s.create_run(manifest(input_paths=[str(source)]))
    assert source.read_bytes()==b"CAD" and not (tmp_path/'.run-records.lock').exists()
    with pytest.raises(rr.RunRecordError): rr.RunStore(source/'output').create_run(manifest(input_paths=[str(source)]))
    with pytest.raises(ValidationError): manifest(input_paths=["relative.step"])


def test_append_exact_retry_changed_retry_and_hash_chain(store):
    start=append(store,event()); assert append(store,event())==start
    finish=append(store,event("finish","stage_finished",outcome="failed",elapsed_ns=2))
    assert finish.sequence==2 and finish.previous_sha256==start.fingerprint()
    assert rr.RunStore(store.root).read_report("run-1").events==(start,finish)
    with pytest.raises(rr.RunRecordError): append(store,event(message="changed"))
    assert len(store.read_report("run-1").events)==2


@pytest.mark.parametrize("outcome",["succeeded","invalid_input","needs_information","failed","cancelled","budget_limited","skipped","not_checked","pending"])
def test_owner_stage_outcomes_are_not_promoted(outcome,store):
    append(store,event())
    append(store,event("finish","stage_finished",outcome=outcome))
    summary=store.read_report("run-1").summary()
    assert summary["stage_outcomes"][0]["outcome"]==outcome
    assert summary["owner_output_scope"] is None and summary["release_authorized"] is False


def test_skipped_stage_can_be_recorded_without_pretending_it_started(store):
    append(store,event("skip","stage_finished",outcome="not_checked"))
    assert store.read_report("run-1").summary()["stage_outcomes"][0]["outcome"]=="not_checked"


def test_open_attempts_remain_pending_and_retries_need_distinct_ids(store):
    append(store,event())
    assert store.read_report("run-1").summary()["open_attempts"][0]["outcome"]=="pending"
    with pytest.raises(rr.RunRecordError): append(store,event("duplicate-start"))
    append(store,event("failure","stage_finished",outcome="failed"))
    with pytest.raises(rr.RunRecordError): append(store,event("again"))
    append(store,event("retry",attempt_id="attempt-2"))
    append(store,event("recovered","stage_finished",attempt_id="attempt-2",outcome="succeeded"))
    assert [x["outcome"] for x in store.read_report("run-1").summary()["stage_outcomes"]]==["failed","succeeded"]


@pytest.mark.parametrize("fault",["missing_start","wrong_owner","second_finish","mixed_run","stale_source","stale_request","wrong_manifest"])
def test_invalid_stage_bindings_do_not_append(fault,store):
    if fault!="missing_start": append(store,event())
    e=event("finish","stage_finished",outcome="succeeded")
    if fault=="wrong_owner": e=e.validated_replace(owner_id="other")
    elif fault=="second_finish": append(store,e); e=e.validated_replace(event_id="finish-2")
    elif fault=="mixed_run": e=e.validated_replace(run_id="other-run")
    elif fault=="stale_source": e=e.validated_replace(context=context(sources=[]))
    elif fault=="stale_request": e=e.validated_replace(context=context(request=ref(revision="2",digest="b")))
    before=store.read_report("run-1").fingerprint()
    with pytest.raises(rr.RunRecordError):
        store.append_event(e,expected_manifest=ref("wrong") if fault=="wrong_manifest" else manifest().as_reference())
    assert store.read_report("run-1").fingerprint()==before


def test_timestamps_are_utc_and_elapsed_time_is_per_clock_session(store):
    with pytest.raises(ValidationError): event(timestamp=datetime(2026,11,26))
    with pytest.raises(ValidationError): event(timestamp="2026-11-26T00:00:00+02:00")
    append(store,event(elapsed_ns=100))
    with pytest.raises(rr.RunRecordError): append(store,event("progress","progress",elapsed_ns=99))
    append(store,event("restart-progress","progress",elapsed_ns=1,clock_session_id="process-2"))
    with pytest.raises(rr.RunRecordError): append(store,event("early","progress",timestamp="2026-11-25T00:00:00Z"))
    assert len(store.read_report("run-1").events)==2


def test_equivalent_dependency_order_does_not_break_an_open_attempt(tmp_path):
    current=context(dependencies=[ref('first'),ref('second')]); m=manifest(context=current)
    s=rr.RunStore(tmp_path/'records'); binding=s.create_run(m)
    s.append_event(event(context=current),expected_manifest=binding)
    reordered=current.validated_replace(dependencies=list(reversed(current.dependencies)))
    s.append_event(event('done','stage_finished',outcome='succeeded',context=reordered),expected_manifest=binding)
    assert s.read_report('run-1').summary()['stage_outcomes'][0]['outcome']=='succeeded'


def test_model_telemetry_retains_unknown_vs_zero_and_cache_failures(store):
    for i,(outcome,tokens) in enumerate([("response",None),("cache_hit",0),("failed",5)]):
        append(store,event(f"model-{i}","model_call",telemetry=rr.ModelTelemetry(provider="configured-provider",model_revision="explicit-version",outcome=outcome,input_tokens=tokens)))
    report=store.read_report("run-1"); metrics=report.summary()["model_metrics"]
    assert metrics["input_tokens_known_sum"]==5 and metrics["input_tokens_unknown_events"]==1
    assert metrics["output_tokens_unknown_events"]==3 and metrics["reported_model_events"]==3
    assert [e.event.telemetry.outcome for e in report.events]==["response","cache_hit","failed"]
    with pytest.raises(ValidationError): rr.ModelTelemetry(provider="x",model_revision="y",outcome="response",input_tokens=-1)


def test_checkpoint_is_only_a_bound_owner_reference_and_never_a_resume(store):
    checkpoint=rr.CheckpointReference(kind="search",owner_id="wi_sequence",checkpoint=ref("checkpoint"),owner_validation=ref("owner-check"),context=context())
    append(store,event("checkpoint","checkpoint",owner_id="wi_sequence",checkpoint=checkpoint))
    assert store.read_report("run-1").events[0].event.checkpoint==checkpoint
    with pytest.raises(ValidationError): event("checkpoint","checkpoint",checkpoint=checkpoint)
    with pytest.raises(ValidationError): event("checkpoint","checkpoint",owner_id="wi_sequence",checkpoint=checkpoint.validated_replace(context=context(sources=[])))


def test_information_events_preserve_question_answer_and_owner_verdict(store):
    from work_instruction.assembly_contracts import InformationRequest, InformationAnswer, OwnerVerdict
    q=InformationRequest(question_id="q",revision="1",request=ref(),source_bindings=context().sources,requesting_owner="plan_contract",stage="requirements",
        affected=[dict(kind="part",object_id="part",field="diameter")],question="Declare diameter",expected_type="number",expected_unit="mm",
        acceptance_basis="Drawing",blocking_scope="planning")
    answer=InformationAnswer(answer_id="a",question_id="q",question_revision="1",request=ref(),source_bindings=context().sources,value=16,unit="mm",provider_id="engineer",evidence_references=[ref("drawing")])
    exchange=InformationExchange(question=q,state="accepted",answer=answer,
        verdict=OwnerVerdict(owner_id="plan_contract",outcome="accepted",reason="Accepted declaration",evidence_references=[ref("drawing")],revised_request=ref(revision="2",digest="b")))
    append(store,event("information","information",owner_id="plan_contract",information=exchange))
    loaded=store.read_report("run-1").events[0].event.information
    assert loaded.answer.provider_id=="engineer" and loaded.verdict.revised_request==ref(revision="2",digest="b")
    assert store.read_report("run-1").current_context.request==ref()


def test_request_lineage_changes_current_context_only_with_explicit_owner_references(store):
    append(store,event())
    append(store,event("old-outcome","run_outcome",output_scope=scope()))
    revised=context(request=ref(revision="2",digest="b"))
    lineage=rr.RequestLineage(previous=ref(),revised=revised.request,owner_verdicts=[ref("verdict")],invalidation_record=ref("invalidation"))
    append(store,event("revise","request_revised",context=revised,lineage=lineage))
    report=store.read_report("run-1")
    assert report.current_context==revised and report.summary()["owner_output_scope"] is None
    with pytest.raises(rr.RunRecordError): append(store,event("stale","progress"))
    with pytest.raises(rr.RunRecordError): append(store,event("rebound-old-attempt","stage_finished",context=revised,outcome="succeeded"))
    append(store,event("new-attempt",attempt_id="attempt-2",context=revised))
    assert len(store.read_report("run-1").events)==4


def test_structured_diagnostics_keep_scope_sources_and_recovery_in_summary(store):
    d=rr.RunDiagnostic(code="missing_geometry",severity="blocker",message="Geometry not supplied",affected=[dict(kind="occurrence",target_id="part-1")],
        sources=[ref("CAD")],scope="assembly positioning",recovery="Supply source geometry")
    append(store,event("diagnostic","diagnostic",diagnostics=[d]))
    report=store.read_report("run-1")
    assert report.events[0].event.diagnostics[0]==d
    assert "missing_geometry" in report.summary_text() and "Supply source geometry" in report.summary_text()


@pytest.mark.parametrize("corruption",["tail_value","sequence_gap","wrong_chain","manifest","unknown_version"])
def test_reopen_rejects_corrupt_or_incompatible_history(corruption,store):
    append(store,event()); append(store,event("done","stage_finished",outcome="succeeded"))
    directory=store.root/'runs/run-1'
    if corruption=="manifest":
        p=directory/'manifest.json'; d=json.loads(p.read_text()); d['manifest']['code_revision']='tampered'
    else:
        p=directory/'events/000000000002.json'; d=json.loads(p.read_text())
        if corruption=="tail_value": d['entry']['event']['message']='tampered'
        elif corruption=="sequence_gap": p.rename(directory/'events/000000000003.json')
        elif corruption=="wrong_chain": d['entry']['previous_sha256']='f'*64
        else: d['entry']['event']['schema_version']='future'
    if corruption!="sequence_gap": p.write_text(json.dumps(d))
    with pytest.raises(rr.RunRecordError): rr.RunStore(store.root).read_report("run-1")


def test_event_interruption_leaves_only_pending_bytes_and_retry_is_single_commit(store,monkeypatch):
    original=rr.os.rename
    def fail(source,destination):
        if Path(source).name.startswith('.pending-event-'): raise OSError('simulated interruption')
        return original(source,destination)
    monkeypatch.setattr(rr.os,'rename',fail)
    with pytest.raises(OSError): append(store,event())
    assert store.read_report('run-1').events==() and store.incomplete_records()
    monkeypatch.setattr(rr.os,'rename',original)
    append(store,event()); append(store,event())
    assert len(store.read_report('run-1').events)==1


def test_diagnostic_publication_can_succeed_while_requested_planning_draft_stays_blocked(store):
    request,contents=publication(store)
    receipt=store.publish(request,contents)
    assert receipt.publication_status=='committed' and receipt.requested_completion=='blocked'
    assert receipt.produced_profile=='diagnostic' and receipt.release_authorized is False
    assert store.read_publication('run-1','draft-1')==receipt
    path=store.root/'runs/run-1/publications/draft-1'
    assert (path/'artifacts/pages/draft.txt').read_bytes()==contents['draft']
    summary=json.loads((path/'summary.json').read_text())
    assert summary['owner_output_scope']['coverage']=='blocked'
    assert summary['owner_output_scope']['open_execution_requirement_ids']==['inspect-before-use']
    assert summary['owner_output_scope']['publication']=='pending'  # preserved owner snapshot; receipt is separate


def test_exact_publication_retry_is_idempotent_even_after_new_events(store):
    request,contents=publication(store); receipt=store.publish(request,contents)
    append(store,event('later','progress'))
    assert store.publish(request,contents)==receipt
    assert len(list((store.root/'runs/run-1/publications').iterdir()))==1
    with pytest.raises(rr.RunRecordError): store.publish(request.validated_replace(owner_id='changed'),contents)


def test_related_artifacts_commit_as_one_checksummed_set(store):
    request,contents=publication(store)
    content=b'{"source":"owner"}\n'
    extra=request.artifacts[0].validated_replace(artifact_id='data',relative_path='data/evidence.json',record=ref('evidence-artifact'),
        content_sha256=hashlib.sha256(content).hexdigest(),byte_count=len(content),media_type='application/json')
    request=request.validated_replace(artifacts=[*request.artifacts,extra]); contents['data']=content
    receipt=store.publish(request,contents)
    assert {f.relative_path for f in receipt.files}=={'artifacts/pages/draft.txt','artifacts/data/evidence.json','publication.json','report.json','summary.json','summary.txt'}
    assert store.read_publication('run-1','draft-1')==receipt


def test_mixed_artifact_profiles_contexts_and_unsupported_overwrite_policy_are_rejected(store):
    request,_=publication(store)
    for change in [{'profile':'authored_manual_draft'},{'context':context(sources=[])}]:
        with pytest.raises(ValidationError): request.validated_replace(artifacts=[request.artifacts[0].validated_replace(**change)])
    with pytest.raises(ValidationError): request.validated_replace(collision_policy='overwrite')


@pytest.mark.parametrize('fault',['bytes','missing_bytes','extra_bytes','stale_head','stale_context','wrong_run','wrong_owner','wrong_decision','unrecorded_outcome'])
def test_publication_preflight_rejects_mixed_stale_or_unapproved_candidates(fault,store):
    request,contents=publication(store)
    if fault=='bytes': contents={'draft':b'wrong'}
    elif fault=='missing_bytes': contents={}
    elif fault=='extra_bytes': contents['extra']=b'extra'
    elif fault=='stale_head': append(store,event('later','progress'))
    elif fault=='stale_context':
        c=context(sources=[]); request=request.validated_replace(context=c,artifacts=[request.artifacts[0].validated_replace(context=c)])
    elif fault=='wrong_run': request=request.validated_replace(run=ref('run-1',digest='b'))
    elif fault=='wrong_owner': request=request.validated_replace(owner_id='different')
    elif fault=='wrong_decision': request=request.validated_replace(owner_publication_decision=ref('different'))
    else: request=request.validated_replace(output_scope=scope(command_outcome='failed'))
    with pytest.raises(ValueError): store.publish(request,contents)
    assert not list((store.root/'runs/run-1/publications').iterdir())


@pytest.mark.parametrize('path',['../escape','/absolute','C:/escape','x\\escape','x//y','x/./y','x/../y','x/CON.txt','x/trailing.','x/name:stream'])
def test_artifact_paths_cannot_escape_or_use_windows_aliases(path,store):
    request,_=publication(store)
    with pytest.raises(ValidationError): request.artifacts[0].validated_replace(relative_path=path)


@pytest.mark.parametrize('paths',[['a.txt','A.TXT'],['a','a/x.txt'],['a','a-b','a/x.txt']])
def test_case_collisions_and_file_directory_collisions_fail(paths,store):
    request,_=publication(store)
    artifacts=[request.artifacts[0].validated_replace(artifact_id=f'a{i}',record=ref(f'a{i}'),relative_path=p) for i,p in enumerate(paths)]
    with pytest.raises(ValidationError): request.validated_replace(artifacts=artifacts)


def test_prior_committed_publication_survives_partial_failure_and_retry(store,monkeypatch):
    first,contents=publication(store); prior=store.publish(first,contents)
    second,_=publication(store,'draft-2')
    original=rr._write_new
    def failing(path,content):
        if Path(path).name=='summary.txt': raise OSError('simulated disk failure')
        return original(path,content)
    monkeypatch.setattr(rr,'_write_new',failing)
    with pytest.raises(rr.PublicationError) as caught: store.publish(second,contents)
    assert caught.value.failure.publication_status=='incomplete'
    assert not (store.root/'runs/run-1/publications/draft-2').exists()
    assert store.read_publication('run-1','draft-1')==prior and store.incomplete_records()
    monkeypatch.setattr(rr,'_write_new',original)
    assert store.publish(second,contents).publication_status=='committed'
    assert store.read_publication('run-1','draft-1')==prior


def test_failure_after_atomic_rename_reports_actual_committed_set(store,monkeypatch):
    request,contents=publication(store)
    original=rr._sync_directory
    def fail_after_commit(path):
        if Path(path).name=='publications': raise OSError('interrupted after commit')
        original(path)
    monkeypatch.setattr(rr,'_sync_directory',fail_after_commit)
    receipt=store.publish(request,contents)
    assert receipt==store.read_publication('run-1','draft-1')


@pytest.mark.parametrize('fault',['changed_bytes','missing_artifact','extra_file','missing_marker','changed_receipt'])
def test_published_set_is_revalidated_on_read_and_retry(fault,store):
    request,contents=publication(store); store.publish(request,contents)
    directory=store.root/'runs/run-1/publications/draft-1'
    if fault=='changed_bytes': (directory/'artifacts/pages/draft.txt').write_bytes(b'tampered')
    elif fault=='missing_artifact': (directory/'artifacts/pages/draft.txt').unlink()
    elif fault=='extra_file': (directory/'unexpected.txt').write_text('foreign')
    elif fault=='missing_marker': (directory/'COMPLETE.json').unlink()
    else:
        p=directory/'COMPLETE.json'; d=json.loads(p.read_text()); d['requested_completion']='complete'; p.write_text(json.dumps(d))
    with pytest.raises(rr.RunRecordError): store.read_publication('run-1','draft-1')
    with pytest.raises(rr.RunRecordError): store.publish(request,contents)


def _child(code,*args,input=None):
    return subprocess.run([sys.executable,'-c',code,*map(str,args)],input=input,text=True,capture_output=True,timeout=20,
                          creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))


def test_os_lock_excludes_other_process_and_is_released_after_process_death(store):
    code="from run_records import RunStore,StoreBusyError; import sys\ntry:\n RunStore(sys.argv[1]).read_report('run-1')\nexcept StoreBusyError:\n print('busy')\n"
    with store._locked():
        result=_child(code,store.root)
        assert result.returncode==0 and result.stdout.strip()=='busy',result.stderr
    crash="from run_records import RunStore; import sys,os\nwith RunStore(sys.argv[1])._locked():\n os._exit(77)\n"
    assert _child(crash,store.root).returncode==77
    assert store.read_report('run-1').manifest.run_id=='run-1'


def test_process_crash_during_publication_never_commits_partial_files(store):
    request,contents=publication(store)
    code="""import os,sys
from pathlib import Path
import run_records as rr
request=rr.PublicationRequest.model_validate_json(sys.stdin.read())
original=rr._write_new
def crash(path,content):
 if Path(path).name=='summary.txt': os._exit(77)
 original(path,content)
rr._write_new=crash
rr.RunStore(sys.argv[1]).publish(request,{'draft':b'Diagnostic draft\\n'})
"""
    result=_child(code,store.root,input=request.model_dump_json())
    assert result.returncode==77,result.stderr
    assert store.incomplete_records() and not (store.root/'runs/run-1/publications/draft-1').exists()
    assert store.publish(request,contents).publication_status=='committed'


def test_linked_output_paths_are_rejected(tmp_path):
    actual=tmp_path/'actual'; actual.mkdir()
    link=tmp_path/'linked'
    try:
        link.symlink_to(actual,target_is_directory=True)
    except OSError:
        if os.name!='nt': raise
        # Restricted Windows accounts cannot create links. Inspect the existing
        # profile compatibility junction instead; constructor rejection occurs
        # before any file or directory can be written there.
        existing=Path.home()/'Application Data'
        if not existing.is_junction(): pytest.skip('No permission to create links and no existing profile junction')
        with pytest.raises(rr.RunRecordError): rr.RunStore(existing)
        return
    try:
        with pytest.raises(rr.RunRecordError): rr.RunStore(link)
    finally:
        assert link.absolute().is_relative_to(tmp_path.absolute())
        if link.is_symlink(): link.unlink()
        else: link.rmdir()  # Remove only the junction entry, never its target tree.
    assert actual.is_dir()


def test_manifest_and_event_serialization_are_immutable_and_versioned(store):
    e=event(); entry=append(store,e)
    assert rr.EventEntry.model_validate_json(entry.model_dump_json()).fingerprint()==entry.fingerprint()
    with pytest.raises(ValidationError): e.message='changed'
    with pytest.raises(ValidationError): e.validated_replace(schema_version='future')
    with pytest.raises(ValidationError): manifest(schema_version='future')
    with pytest.raises(ValidationError): event(kind='model_call')


def test_shipped_run_record_schemas_and_examples():
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/'docs/RUN_RECORDS_INDEX.json').read_text())
    for item in index['schemas']:
        assert json.loads((root/item['path']).read_text())==getattr(rr,item['class']).model_json_schema()
    for item in index['examples']:
        record=getattr(rr,item['class']).model_validate_json((root/item['path']).read_text())
        assert record.fingerprint()==item['record_sha256']
