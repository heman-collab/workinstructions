import json
import pytest
from test_wi_cad_sequence_proposal import request
from work_instruction.cad_sequence_proposal import propose_sequence
from work_instruction.review_draft import render_review, publish_review


def test_user_weld_declaration_keeps_blank_fields_without_inventing_joints():
    from work_instruction.review_declarations import ReviewDeclarations
    declaration = ReviewDeclarations(record_id='user-weld', revision='1', source='User in Codex',
        source_quote='1/4 inch fillet weld', joining_method='welding', weld_type='fillet', nominal_size_inch=.25)
    proposal = propose_sequence(request(fixed_base_units=[],base_evidence=[]))
    data, document = render_review(proposal, title='Conveyor', source_sha256='a'*64, declarations=declaration)
    assert declaration.nominal_size_mm == 6.35
    assert '6.35 mm' in document and '0.25 inch' in document
    assert all(s['tooling'] == s['support'] == s['safety'] == '' for s in data['steps'])
    assert '<th>Safety</th><td></td>' in document
    assert data['user_declaration_reference'] == declaration.as_reference().model_dump(mode='json')
    assert not data['release_authorized'] and data['physical_validation'] == 'not_assessed'
    assert 'joint locations' in ' '.join(data['unresolved_facts']).lower()
    assert 'Joining method, fastener specification' not in ' '.join(data['unresolved_facts'])


def test_native_order_and_unresolved_facts_are_preserved():
    proposal=propose_sequence(request(fixed_base_units=[],base_evidence=[]))
    data,document=render_review(proposal,title='<Conveyor>',source_sha256='a'*64)
    assert [s['unit_id'] for s in data['steps']]==list(proposal.proposed_order)
    assert not data['release_authorized']
    assert data['physical_validation']=='not_assessed'
    assert 'torque' in ' '.join(data['unresolved_facts'])
    assert '&lt;Conveyor&gt;' in document and '<Conveyor>' not in document
    assert 'NOT RELEASED FOR PRODUCTION' in document


def test_publication_rejects_corrupt_proposal_and_preserves_other_outputs(tmp_path):
    path=tmp_path/'wi_auto.json'
    proposal=propose_sequence(request())
    path.write_text(proposal.model_dump_json())
    publish_review(path,tmp_path)
    data=json.loads((tmp_path/'instructions.json').read_text())
    assert data['profile']=='engineering_review_draft'
    (tmp_path/'instructions.json').write_text('{"profile":"validated"}')
    with pytest.raises(ValueError,match='Refusing'):
        publish_review(path,tmp_path)
    raw=json.loads(path.read_text());raw['proposed_order']=[]
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError):publish_review(path,tmp_path/'new')


def test_blocked_core_is_not_replaced_by_an_invented_sequence():
    req=request(fixed_base_units=[],base_evidence=[])
    box=req.envelopes[0].bounds
    req=req.validated_replace(envelopes=[e.validated_replace(bounds=box) for e in req.envelopes])
    proposal=propose_sequence(req)
    data,document=render_review(proposal,title='Blocked example',source_sha256='b'*64)
    assert proposal.unresolved_core
    assert data['steps']==[]
    assert 'No assembly steps have been invented' in document
    assert data['unresolved_core']==list(proposal.unresolved_core)


def test_review_survives_production_gaps_but_not_changed_cad(tmp_path):
    from work_instruction.workflow_runtime import NativeRun
    run=NativeRun(tmp_path/'source.step',tmp_path,{})
    run.products['wi_auto']=object()
    manifest=tmp_path/'instructions.json';document=tmp_path/'instructions.html'
    manifest.write_text('{"profile":"engineering_review_draft"}');document.write_text('review')
    run.invalidate_consumers('workplace_context')
    assert manifest.exists() and document.exists()
    run.invalidate_consumers('wi_scene')
    assert not manifest.exists() and not document.exists()
