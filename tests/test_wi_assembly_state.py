import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from work_instruction import assembly_state as state
import test_wi_action_program_samples as sample

def test_accept_commit_duplicate_retry_exactly_once():
    initial=sample.journal(); packet=sample.packet(initial)
    updated,event=state.transition(initial,packet)
    assert event.outcome.outcome=='accepted'
    assert updated.accepted!=initial.accepted and len(updated.events)==1
    retry,repeated=state.transition(updated,packet)
    assert retry==updated and repeated==event
    assert initial.accepted==initial.initial

@pytest.mark.parametrize('progress',['failed','blocked','interrupted'])
def test_failed_partial_work_never_promotes_effects(progress):
    initial=sample.journal(); packet=sample.packet(initial,progress=progress)
    updated,event=state.transition(initial,packet)
    assert updated.accepted==initial.accepted and event.outcome.outcome=='rejected'
    assert event.packet.intent.progress==progress
    assert all(j.connection=='open' for j in updated.accepted.joints)

def test_native_failure_missing_checks_and_stale_receipts():
    initial=sample.journal(); good=sample.packet(initial)
    for packet,expected in ((sample.packet(initial,outcome='failed'),'rejected'),(good.validated_replace(validation=None),'unresolved'),
                            (good.validated_replace(conditions=()),'unresolved')):
        updated,event=state.transition(initial,packet)
        assert event.outcome.outcome==expected and updated.accepted==initial.accepted
    report=good.conditions[0].validated_replace(before_state=sample.refs.ref('old-state'))
    updated,event=state.transition(initial,good.validated_replace(conditions=(report,)))
    assert event.outcome.outcome=='rejected' and updated.accepted==initial.accepted

def test_conflicting_updates_and_payload_reuse():
    initial=sample.journal(); first=sample.packet(initial); second=sample.packet(initial,key='competitor')
    updated,_=state.transition(initial,first)
    conflicted,event=state.transition(updated,second)
    assert event.outcome.outcome=='conflict' and conflicted.accepted==updated.accepted
    with pytest.raises(ValueError,match='different payload'): state.transition(updated,first.validated_replace(revision='different'))

def test_join_not_ready_before_introductions_then_joins_without_inspection():
    journal=sample.journal(); join=next(a for a in journal.plan.catalogue.actions if a.kind=='join')
    unresolved,event=state.transition(journal,sample.packet(journal,join.record_id,'early'))
    assert event.outcome.outcome=='unresolved' and unresolved.accepted==journal.accepted
    for index,a in enumerate(journal.plan.catalogue.actions):
        if a.kind in {'position','insert'}: journal,event=state.transition(journal,sample.packet(journal,a.record_id,'position-'+str(index)))
    journal,event=state.transition(journal,sample.packet(journal,join.record_id,'joining'))
    assert event.outcome.outcome=='accepted'
    assert all(j.connection=='joined' and j.inspection=='unassessed' for j in journal.accepted.joints)

def test_atomic_checkpoint_reload_corruption_and_idempotency(tmp_path):
    initial=sample.journal(); store=state.JournalStore(tmp_path/'state.json'); store.initialize(initial)
    packet=sample.packet(initial); store.save_pending(packet.intent)
    assert store.load(initial.plan,initial.constraints).accepted==initial.accepted
    updated,event=store.commit(packet)
    assert not updated.pending
    loaded=state.JournalStore(store.path).load(initial.plan,initial.constraints)
    assert loaded==updated
    assert store.commit(packet)==(updated,event)
    document=json.loads(store.path.read_text()); document['journal']['accepted']['revision']='forged'
    store.path.write_text(json.dumps(document))
    with pytest.raises(ValueError,match='checksum'): store.load(initial.plan,initial.constraints)

def test_checkpoint_recomputed_checksum_cannot_promote_candidate(tmp_path):
    initial=sample.journal(); packet=sample.packet(initial,outcome='failed'); updated,event=state.transition(initial,packet)
    with pytest.raises(ValueError,match='accepted state'): updated.validated_replace(accepted=event.candidate)

def test_atomic_competing_store_updates(tmp_path):
    initial=sample.journal(); store=state.JournalStore(tmp_path/'state.json'); store.initialize(initial)
    packets=(sample.packet(initial,key='one'),sample.packet(initial,key='two'))
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(store.commit,packets))
    assert sorted(e.outcome.outcome for _,e in results)==['accepted','conflict']
    assert len(store.load(initial.plan,initial.constraints).events)==2

def test_crash_before_replace_preserves_old_atomic_document(tmp_path,monkeypatch):
    initial=sample.journal(); store=state.JournalStore(tmp_path/'state.json'); store.initialize(initial)
    original=store.path.read_bytes()
    def crash(*args): raise OSError('simulated crash')
    monkeypatch.setattr(state.os,'replace',crash)
    with pytest.raises(OSError,match='simulated'): store.commit(sample.packet(initial))
    assert store.path.read_bytes()==original and not list(tmp_path.glob('*.pending'))
