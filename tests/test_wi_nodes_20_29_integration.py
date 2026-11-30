"""Real source-to-owner handoffs for frozen integration nodes 20 through 29."""
from hashlib import sha256
import json

import pytest


@pytest.fixture
def step_path(tmp_path):
    cq = pytest.importorskip('cadquery')
    path = tmp_path / 'part.step'
    cq.exporters.export(cq.Workplane().box(20, 20, 10).faces('>Z').workplane().hole(4), str(path))
    return path


def test_node20_surface_owner_receives_actual_topology(step_path, monkeypatch):
    import cad_surface_features as surfaces
    from work_instruction.step_runtime import prepare_step
    calls = []
    original = surfaces.recognize_surface_features

    def observed(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append((args, result))
        return result

    monkeypatch.setattr(surfaces, 'recognize_surface_features', observed)
    package = prepare_step(step_path)
    assert len(calls) >= 2  # source interpretation and verified-byte feature execution
    assert all(args and args[0] for args, _ in calls)
    assert package.features.result.features.definitions
    assert not package.features.result.features.definitions[0].complete_feature_recovery


def test_node21_catalog_retains_interpreter_and_structure_identity(step_path):
    from work_instruction.step_runtime import prepare_step
    package = prepare_step(step_path)
    request = package.catalog.result.request
    assert request.structure == package.structured.result
    assert request.metadata == package.metadata.result
    report, = request.interpreter_reports
    assert json.loads(report.report_json) == package.interpretation
    assert report.source.content_sha256 == sha256(step_path.read_bytes()).hexdigest()
    assert {link.interpreter_part_id for link in request.geometry_links} == {
        part['id'] for part in package.interpretation['parts']}
    assert {item.occurrence.occurrence_id for item in package.catalog.result.catalog.occurrences} == {
        item.occurrence_id for item in package.structured.result.structure.occurrences}


def test_node22_features_use_current_catalog_and_reject_changed_bytes(step_path):
    from dataclasses import replace
    import cad_feature_recognition as features
    from work_instruction.step_runtime import prepare_step
    package = prepare_step(step_path)
    request = package.features.result.request
    assert request.catalog == package.catalog.result
    assert request.placements == package.placements
    assert {item.definition_id for item in package.features.result.features.definitions} == {
        item.definition.definition_id for item in package.catalog.result.catalog.definitions}
    parent = package.catalog.structure.source
    corrupt = replace(parent, originals={key: value + b'changed' for key, value in parent.originals.items()})
    catalog = replace(package.catalog, structure=replace(package.catalog.structure, source=corrupt))
    with pytest.raises(ValueError):
        features.build_part_features(request, catalog)


def test_node23_saved_observations_roundtrip_and_stale_source_rejected(step_path, tmp_path, monkeypatch):
    import universal_cad_interpreter as interpreter
    from work_instruction.step_runtime import prepare_step
    output = tmp_path / 'observations.json'
    monkeypatch.setattr('sys.argv', ['interpreter', str(step_path), '--output', str(output)])
    interpreter.main()
    report = json.loads(output.read_text(encoding='utf-8'))
    assert report['source']['sha256'] == sha256(step_path.read_bytes()).hexdigest()
    package = prepare_step(step_path, interpretation=report)
    assert package.interpretation == report
    report['source']['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='captured STEP bytes'):
        prepare_step(step_path, interpretation=report)


@pytest.fixture
def native_session(step_path, tmp_path):
    from work_instruction.workflow_runtime import NativeRun
    from test_wi_cad_mating_analysis import policy
    session = NativeRun(step_path, tmp_path / 'run', {'owners': {
        'cad_task_mates': {'request': {'settings': policy().model_dump(mode='json')}}}})
    session.prepare()
    return session


def test_node24_coverage_refresh_contains_actual_later_owners(native_session):
    session = native_session
    initial = session.products['cad_coverage'].result
    for owner in ('cad_task_mates', 'cad_task_fasteners', 'cad_task_properties', 'cad_task_fastener_locations'):
        session.ensure(owner)
        assert owner in session.products, session.stages[-1]
    session.ensure('cad_coverage')
    current = session.products['cad_coverage'].result
    assert current.revision != initial.revision
    for field, owner in (('mates', 'cad_task_mates'), ('fasteners', 'cad_task_fasteners'),
                         ('properties', 'cad_task_properties'), ('locations', 'cad_task_fastener_locations')):
        assert getattr(current.request, field) == session.products[owner].result
        assert next(row for row in current.coverage.owners if row.owner == field).result == session.products[owner].result.as_reference()
    assert current.coverage.source_assembly_completeness != 'complete'
    assert json.loads((session.directory / 'cad_coverage.json').read_text()) == current.model_dump(mode='json')


def test_node24_missing_and_rejected_evidence_cannot_reuse_old_coverage(native_session):
    from dataclasses import replace
    session = native_session
    session.ensure('cad_coverage')
    current = session.products['cad_coverage'].result
    assert next(row for row in current.coverage.owners if row.owner == 'mates').status == 'not_supplied'
    original = session.products['cad_native_adapter']
    session.products['cad_native_adapter'] = replace(original, originals={key: value + b'changed' for key, value in original.originals.items()})
    session.ensure('cad_coverage')
    assert 'cad_coverage' not in session.products
    assert session.stages[-1]['owner'] == 'cad_coverage'
    assert session.stages[-1]['status'] == 'needs_information'


def test_node25_mating_dispatch_preserves_features_metadata_and_policy(native_session):
    session = native_session
    session.ensure('cad_task_mates')
    package = session.products['cad_task_mates']
    assert package.features.result == session.products['cad_task_features'].result
    assert package.metadata.result == session.products['cad_metadata'].result
    assert package.result.request.features == package.features.result
    assert package.result.request.metadata == package.metadata.result
    assert package.result.request.settings.model_dump(mode='json') == session.inputs['owners']['cad_task_mates']['request']['settings']
    assert not package.result.mating.coverage.complete_mate_recovery


def test_node25_missing_mating_policy_stays_explicit(native_session):
    session = native_session
    session.inputs['owners'].pop('cad_task_mates')
    session.ensure('cad_task_mates')
    assert 'cad_task_mates' not in session.products
    assert session.stages[-1]['status'] == 'needs_information'
    assert any('settings' in message for message in session.stages[-1]['missing'])


def test_node26_fasteners_receive_current_catalog_features_and_metadata(native_session):
    session = native_session
    session.ensure('cad_task_fasteners')
    package = session.products['cad_task_fasteners']
    assert package.result.request.features == session.products['cad_task_features'].result
    assert package.result.request.features.request.catalog == session.products['cad_task_parts'].result
    assert package.result.request.metadata == session.products['cad_metadata'].result
    assert {row.occurrence_id for row in package.result.fasteners.occurrences} == {
        row.occurrence.occurrence_id for row in session.products['cad_task_parts'].result.catalog.occurrences}
    assert not package.result.fasteners.coverage.complete_hardware_identification


def test_node27_properties_preserve_geometry_without_inventing_mass(native_session):
    session = native_session
    session.ensure('cad_task_properties')
    result = session.products['cad_task_properties'].result
    assert result.request.features == session.products['cad_task_features'].result
    assert result.request.features.request.catalog == session.products['cad_task_parts'].result
    assert result.request.metadata == session.products['cad_metadata'].result
    assert result.properties.definitions[0].geometry.volume_mm3 > 0
    assert all(row.properties.mass is None and row.properties.mass_basis == 'unresolved'
               for row in result.properties.occurrences)


def test_node28_locations_receive_matching_owner_records_and_source_poses(native_session):
    session = native_session
    session.ensure('cad_task_fastener_locations')
    result = session.products['cad_task_fastener_locations'].result
    assert result.request.identification == session.products['cad_task_fasteners'].result
    assert result.request.mating == session.products['cad_task_mates'].result
    occurrences = {row.occurrence_id: row for row in session.products['cad_structure'].result.structure.occurrences}
    assert {row.occurrence_id for row in result.locations.occurrences} == set(occurrences)
    for row in result.locations.occurrences:
        assert row.placement.world_occurrence_pose == occurrences[row.occurrence_id].world_transform
        assert row.installed_engagement == 'not_established'
    assert not result.locations.coverage.complete_fastener_association


def test_node28_missing_mating_blocks_location_instead_of_empty_success(native_session):
    session = native_session
    session.inputs['owners'].pop('cad_task_mates')
    session.ensure('cad_task_fastener_locations')
    assert 'cad_task_fastener_locations' not in session.products
    assert session.stages[-1]['status'] == 'waiting_for_upstream'
    assert 'cad_task_mates' in session.stages[-1]['missing']


def test_node29_cli_and_workflow_share_parser_and_preserve_source(tmp_path, monkeypatch):
    from app.services import bom_parser
    import run_description_understanding as cli
    from work_instruction.workflow_runtime import NativeRun
    directory = tmp_path / 'run'
    directory.mkdir()
    path = directory / 'bom.csv'
    path.write_text('id,description,Qty / assembly,unit,Thickness\nA,Aluminum plate,2,ea,0.125 inch\n', encoding='utf-8')
    original_bytes = path.read_bytes()
    monkeypatch.setattr(bom_parser, 'configured_model', lambda: None)
    output = tmp_path / 'intake'
    monkeypatch.setattr('sys.argv', ['intake', '--bom', str(path), '--output', str(output)])
    cli.main()
    parsed = json.loads((output / 'interpreted_bom.json').read_text(encoding='utf-8'))
    assert cli.parse_bom is bom_parser.parse_bom
    assert parsed['source_sha256'] == sha256(original_bytes).hexdigest()

    def forbidden():
        raise AssertionError('Native workflow must not discover a configured model')

    monkeypatch.setattr(bom_parser, 'configured_model', forbidden)
    session = NativeRun(tmp_path / 'unused.step', directory, {'bom': {'path': str(path)}})
    session.products['sources'] = ()
    session.prepare_bom()
    prepared = session.products['parse']
    assert json.loads(prepared.original_json) == parsed
    assert prepared.source.content_sha256 == parsed['source_sha256']
    assert prepared.rows[0].quantity.value == 2
    assert prepared.bases[0].basis == 'per_assembly'
    assert session.products['bom_originals']['bom'] == original_bytes == path.read_bytes()


def test_node29_malformed_bom_rejected_by_both_entrypoints(tmp_path, monkeypatch):
    import run_description_understanding as cli
    from work_instruction.workflow_runtime import NativeRun
    directory = tmp_path / 'run'
    directory.mkdir()
    path = directory / 'bom.csv'
    path.write_text('id,id,qty\nA,B,2\n', encoding='utf-8')
    output = tmp_path / 'intake'
    monkeypatch.setattr('sys.argv', ['intake', '--bom', str(path), '--output', str(output)])
    with pytest.raises(ValueError, match='Duplicate BOM headers'):
        cli.main()
    assert not (output / 'interpreted_bom.json').exists()
    session = NativeRun(tmp_path / 'unused.step', directory, {'bom': {'path': str(path)}})
    session.products['sources'] = ()
    with pytest.raises(ValueError, match='Duplicate BOM headers'):
        session.prepare_bom()
    assert 'parse' not in session.products
