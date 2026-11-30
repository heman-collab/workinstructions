"""Focused frozen-graph handoff checks for audit nodes 30 through 39."""
from copy import deepcopy
from hashlib import sha256
import json
import pytest
from app.services.bom_parser import parse_bom


def parse_rows(tmp_path, rows, **kwargs):
    path = tmp_path / 'bom.json'
    path.write_text(json.dumps(rows), encoding='utf-8')
    return parse_bom(path, use_configured_model=False, **kwargs)


def test_node30_semantics_preserves_source_measurements_and_gaps(tmp_path):
    parsed = parse_rows(tmp_path, [{'id':'A', 'description':'unknown custom part', 'mass':'5 lbf', 'qty':2}])
    row = parsed['rows'][0]
    semantic = row['description_understanding']
    assert semantic['source_reference'] == row['evidence_reference']
    assert parsed['source_sha256'] == sha256((tmp_path/'bom.json').read_bytes()).hexdigest()
    assert semantic['quantity_context']['normalized'] == row['measurements']['normalized']
    assert semantic['quantity_context']['gaps'] == row['gaps']
    assert row['stated_mass_kg'] is None and row['gaps']
    assert semantic['semantic_interpretation']['status'] == 'model_not_configured'


def test_node31_parser_description_evidence_and_conflict(tmp_path):
    row = parse_rows(tmp_path, [{'description':'aluminum thickness 2 mm', 'specification':'thickness 3 mm', 'qty':2}])['rows'][0]
    result = row['description_interpretation']
    assert result['dimension_constraints_mm'] == {}
    assert any('Conflicting' in issue for issue in result['issues'])
    for item in result['attributes'] + result['measurements']:
        evidence = item['evidence']
        assert evidence['reference'] == row['evidence_reference']
        start, end = evidence['span']
        assert result['inputs'][evidence['field']][start:end] == evidence['text']


def test_node32_measurement_owner_keeps_quantity_basis_and_original(tmp_path):
    row = parse_rows(tmp_path, [{'description':'plate', 'Qty / assembly':2, 'Thickness':'0.125 inch', 'mass':'5 lbf'}])['rows'][0]
    value = row['measurements']['normalized']['thickness']
    assert value['value'] == pytest.approx(0.003175)
    assert value['original']['source']['reference'] == row['evidence_reference']
    assert row['quantity_basis']['basis'] == 'per_assembly'
    assert row['stated_mass_kg'] is None
    assert row['raw_fields']['Thickness'] == '0.125 inch'


def test_node33_fallback_candidates_do_not_become_primary_values(tmp_path):
    row = parse_rows(tmp_path, [{'description':'plate', 'Thickness':'1-2 mm', 'Length (mm)':10}])['rows'][0]
    physical = row['measurements']
    assert 'thickness' not in physical['normalized']
    assert physical['normalized']['length']['value'] == pytest.approx(.01)
    candidate = next(c for c in physical['fallback']['candidates'] if c['pattern']=='range')
    assert candidate['review_required'] and candidate['nominal'] is None
    assert candidate['source']['reference'] == row['evidence_reference']
    assert 'Length (mm)' not in physical['fallback']['attempted_columns']

class DescriptionFixture:
    identity = {'provider':'fixture', 'model':'source-quote-test'}
    def __init__(self): self.calls = []
    def interpret(self, payload):
        self.calls.append(deepcopy(payload))
        return {'meaning':'candidate', 'claims':[{'attribute':'material', 'value':'aluminum',
            'basis':'stated', 'field':'description', 'quote':payload['text_fields']['description'],
            'explanation':'Source quote only'}], 'quantity_interpretation':'No allocation', 'ambiguities':[]}


def test_node34_semantics_dispatches_through_meter_and_validates_quotes(tmp_path):
    from model_metering import MeteredModel
    model = DescriptionFixture()
    meter = MeteredModel(model, tmp_path/'meter')
    result = parse_rows(tmp_path, [{'description':'aluminum plate', 'qty':2}], description_model=meter)
    semantic = result['rows'][0]['description_understanding']['semantic_interpretation']
    assert semantic['status']=='model_candidate' and semantic['review_required']
    assert model.calls[0]['text_fields']=={'description':'aluminum plate'}
    assert meter.ledger.rows[0]['stage']=='description' and meter.ledger.calls==1
    assert semantic['model']==model.identity
    model.interpret = lambda payload: {'meaning':'bad', 'claims':[], 'quantity_interpretation':'', 'ambiguities':[], 'stated_mass_kg':99}
    result = parse_rows(tmp_path, [{'description':'different plate', 'qty':2}], description_model=meter)
    assert result['rows'][0]['description_understanding']['semantic_interpretation']['status']=='model_output_rejected'
    assert result['rows'][0]['stated_mass_kg'] is None


def test_node35_meter_cache_budget_and_provider_failure(tmp_path):
    from model_metering import MeteredModel
    model = DescriptionFixture()
    meter = MeteredModel(model, tmp_path/'meter', max_calls=1)
    payload = {'text_fields':{'description':'aluminum'}}
    first = meter.interpret(payload)
    assert meter.interpret(payload)==first and len(model.calls)==1
    assert meter.ledger.rows[-1]['outcome']=='cache_hit'
    with pytest.raises(RuntimeError, match='budget exhausted'):
        meter.interpret({'text_fields':{'description':'steel'}})
    assert meter.ledger.rows[-1]['outcome']=='budget_exhausted'
    assert len(model.calls)==1
    model.interpret = lambda payload: (_ for _ in ()).throw(OSError('offline'))
    failed = MeteredModel(model, tmp_path/'failed')
    with pytest.raises(OSError): failed.interpret(payload)
    assert failed.ledger.rows[-1]['outcome']=='error'
    assert not list((tmp_path/'failed'/'responses').glob('*.json'))


def test_node36_cli_returns_immutable_receipt_and_source_bound_report(tmp_path, monkeypatch):
    import run_description_understanding as cli
    from run_records import RunStore
    monkeypatch.setenv('STONAIR_DESCRIPTION_MODEL','none')
    path = tmp_path/'bom.csv'
    path.write_text('id,description,Qty / assembly\nA,plate,2\n')
    output = tmp_path/'output'
    monkeypatch.setattr('sys.argv', ['intake','--bom',str(path),'--output',str(output)])
    receipt = cli.main()
    store = RunStore(output/'run_records')
    assert store.read_publication(receipt.run.record_id,receipt.publication_id)==receipt
    report = store.read_report(receipt.run.record_id)
    assert report.manifest.context.sources[0].content_sha256==sha256(path.read_bytes()).hexdigest()
    assert report.summary()['stage_outcomes'][0]['outcome']=='succeeded'
    assert not receipt.release_authorized and receipt.produced_profile=='diagnostic'
    published = output/'run_records'/'runs'/receipt.run.record_id/'publications'/receipt.publication_id/'artifacts'/'interpreted_bom.json'
    assert json.loads(published.read_text())==json.loads((output/'interpreted_bom.json').read_text())
    second = cli.main()
    assert second.run.record_id != receipt.run.record_id
    assert store.read_publication(receipt.run.record_id,receipt.publication_id)==receipt


def test_node36_publication_failure_does_not_emit_legacy_success(tmp_path, monkeypatch):
    import run_description_understanding as cli
    from run_records import RunStore
    monkeypatch.setenv('STONAIR_DESCRIPTION_MODEL','none')
    path=tmp_path/'bom.json'; path.write_text('[{"description":"plate"}]')
    output=tmp_path/'output'
    monkeypatch.setattr('sys.argv',['intake','--bom',str(path),'--output',str(output)])
    def fail(*args, **kwargs): raise OSError('publication unavailable')
    monkeypatch.setattr(RunStore,'publish',fail)
    with pytest.raises(OSError, match='publication unavailable'): cli.main()
    assert not (output/'interpreted_bom.json').exists()


def test_node36_changed_source_and_source_collision_rejected(tmp_path, monkeypatch):
    import run_description_understanding as cli
    from work_instruction.bom_intake_reporting import publish_intake
    result=parse_rows(tmp_path,[{'description':'plate'}])
    path=tmp_path/'bom.json'
    path.write_text('[{"description":"changed"}]')
    with pytest.raises(ValueError,match='changed'): publish_intake(path,tmp_path/'output',result)
    path=tmp_path/'interpreted_bom.json'; path.write_text('[{"description":"plate"}]')
    original=path.read_bytes()
    monkeypatch.setattr('sys.argv',['intake','--bom',str(path),'--output',str(tmp_path)])
    with pytest.raises(ValueError,match='overwrite'): cli.main()
    assert path.read_bytes()==original


def test_node37_prepared_bom_roundtrip_preserves_boundary_and_rejects_stale_source(tmp_path):
    from work_instruction import plan
    from work_instruction.workflow_runtime import NativeRun
    from work_instruction.assembly_contracts import SourceRecord
    path=tmp_path/'bom.json'; path.write_text('[{"id":"A","description":"plate","qty":2}]')
    session=NativeRun(tmp_path/'unused.step',tmp_path,{'bom':{'path':str(path)}})
    session.products['sources']=()
    session.prepare_bom()
    prepared=plan.BomPreparation.model_validate_json((tmp_path/'parse.json').read_text())
    assert prepared==session.products['parse']
    parsed=json.loads(prepared.original_json)
    assert prepared.rows[0].quantity.basis=='unresolved' and prepared.issues
    assert parsed['rows'][0]['raw_fields']['qty']==2
    source=SourceRecord(source_id='bom',revision=prepared.source.revision,kind='bom',declared_format='json',
        location=str(path),availability='available',content_sha256=prepared.source.content_sha256)
    assert plan.adapt_prepared_bom(parsed,source)==prepared
    with pytest.raises(ValueError,match='source hash'):
        plan.adapt_prepared_bom(parsed,source.validated_replace(content_sha256='0'*64))

@pytest.fixture
def bom_session(tmp_path):
    cq=pytest.importorskip('cadquery')
    from work_instruction.workflow_runtime import NativeRun
    path=tmp_path/'part.step'; cq.exporters.export(cq.Workplane().box(20,20,10),str(path))
    directory=tmp_path/'run'; directory.mkdir()
    bom=directory/'bom.csv'; bom.write_text('id,description,Qty / assembly\nA,unknown plate,1\n')
    session=NativeRun(path,directory,{'bom':{'path':str(bom)}})
    session.prepare()
    return session


def test_node38_runtime_matcher_uses_exact_bom_and_structure(bom_session):
    session=bom_session
    session.ensure('plan_matcher')
    assert 'plan_matcher' in session.products, session.stages[-1]
    request=session.products['plan_matcher'].result.request
    assert request.bom==session.products['parse']
    assert request.structure==session.products['cad_structure'].result
    assert request.metadata==session.products['cad_metadata'].result
    assert json.loads(request.bom.original_json)['source_sha256']==sha256(session.products['bom_originals']['bom']).hexdigest()


def test_node38_changed_bom_blocks_runtime_matcher(bom_session):
    session=bom_session
    session.products['bom_originals']['bom']+=b'changed'
    session.ensure('plan_matcher')
    assert 'plan_matcher' not in session.products
    assert session.stages[-1]['status']=='needs_information'


def test_node39_runtime_scene_reuses_matching_and_current_coverage(bom_session):
    session=bom_session
    session.ensure('wi_scene')
    assert 'wi_scene' in session.products, session.stages[-1]
    package=session.products['wi_scene']
    request=package.result.request
    assert request.matching==session.products['plan_matcher'].result
    assert request.catalog==session.products['cad_task_parts'].result
    assert request.coverage==session.products['cad_coverage'].result
    assert request.placements==session.products['placements']
    assert {o.original.occurrence_id for o in package.result.occurrences}=={
        o.occurrence_id for o in session.products['cad_structure'].result.structure.occurrences}
    assert json.loads((session.directory/'wi_scene.json').read_text())==package.result.model_dump(mode='json')


def test_node39_relocated_dependencies_use_shared_scene_contracts():
    from work_instruction import assembly_scene_adapter as scene, assembly_contracts as contracts
    from work_instruction import assembly_motion_validator as motion, start_position_planner as start
    from work_instruction import geometry_actions as actions, cad_entry, workflow_bindings
    assert motion.RigidPose is start.RigidPose is scene.RigidPose is contracts.RigidPose
    assert motion.RecordReference is start.RecordReference is scene.RecordReference is contracts.RecordReference
    assert actions.queries.scene_owner is scene
    assert scene.cad_entry is cad_entry
    assert workflow_bindings.cad is cad_entry
    assert scene.matching_owner.__name__=='work_instruction.cad_bom_matcher'


def test_node39_scene_retains_unit_conversion_and_reconciliation_evidence(tmp_path):
    import test_wi_assembly_scene_adapter as samples
    from test_wi_assembly_scene_adapter_review import _with_matching
    request,runtime=samples.prepared(tmp_path)
    package=runtime.matching
    data=(package.result.request,package.structure,package.metadata,package.bom_originals)
    observations=(
        samples.matching_samples.observed(data,'occurrence',0,'length',25.4,'mm','length',name='cad-length'),
        samples.matching_samples.observed(data,'bom_row',0,'length',1.,'inch','length',name='bom-length'))
    request,runtime=_with_matching(request,runtime,samples.matching_samples.updates(data,observations=observations))
    package=samples.scene.build_scene(request,runtime)
    handoff=samples.scene.scene_handoff(package,request,'planning')
    comparison,=handoff.matching.matching.property_comparisons
    assert comparison.status=='resolved' and comparison.originals==observations
    assert comparison.reconciliation==request.matching.matching.property_comparisons[0].reconciliation
    quantity=handoff.matching.matching.quantities[0]
    assert quantity.conversion.quantity.normalized.unit=='stonair_piece'
    assert quantity.conversion.quantity.original.unit=='each'
    assert quantity.original_quantity==request.matching.request.bom.rows[0].quantity
    assert all(g.length_unit=='mm' for g in handoff.geometry)


def test_node39_explicit_stale_coverage_context_is_rejected(bom_session):
    from work_instruction.workflow_runtime import BY_ID
    session=bom_session
    session.ensure('plan_matcher')
    previous=session.products['cad_coverage'].result.as_reference()
    assert previous not in session.products['plan_matcher'].result.request.context.dependencies
    session.ensure('cad_coverage')
    current=session.products['cad_coverage'].result.as_reference()
    assert current!=previous
    stale=session.context().validated_replace(dependencies=tuple(previous if r.record_id==current.record_id else r for r in session.context().dependencies))
    with pytest.raises(ValueError,match='scene parent evidence'):
        session.request_for(BY_ID['wi_scene'],{'request':{'context':stale}})

