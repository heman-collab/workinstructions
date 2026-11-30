"""Exact handoffs for the next sequential frozen-graph integration batch."""
from hashlib import sha256
import pytest


def test_node11_manual_adapter_returns_existing_recipe_boundary():
    import test_wi_manual_programs as manual
    from work_instruction.assembly_contracts import RecipeHandoff
    result = manual.conversion()
    assert isinstance(result.handoff, RecipeHandoff)
    assert result.handoff.recipe.origin_record == result.request.graph.request.snapshot.as_reference()
    assert result.handoff.recipe.origin == 'manual_worksheet'
    assert not result.release_authorized


def test_node12_editor_preserves_cad_and_bom_input_registry():
    import test_wi_assembly_contracts as contracts
    from work_instruction import manual_assembly_worksheet as worksheet
    # The existing snapshot fixture carries source-bound physical occurrences.
    from work_instruction.assembly_contracts import InputSnapshot
    inputs = InputSnapshot.model_validate(contracts.snapshot_data())
    snap = worksheet.new_worksheet(inputs, assembly_id='audit', assembly_revision='1',
        worksheet_id='audit-worksheet', revision='1', author='audit')
    assert snap.inputs == inputs
    assert {b.occurrence_id for b in worksheet.document(snap).boxes} == {o.occurrence_id for o in inputs.occurrences}
    assert snap.inputs.bom_rows == inputs.bom_rows


def test_nodes13_to19_actual_source_and_recognizer_handoffs(tmp_path, monkeypatch):
    cq = pytest.importorskip('cadquery')
    from work_instruction import step_runtime
    import cad_intake_validation as intake
    import cad_format_adapters as adapter
    import cad_assembly_structure as structure
    import cad_metadata_pmi as metadata
    import universal_cad_interpreter as interpreter
    import cad_hole_recognition as holes
    import cad_external_forms as exterior
    calls = []
    for module, method in ((intake,'validate_cad_intake'),(adapter,'adapt_cad'),
        (structure,'build_assembly_structure'),(metadata,'build_cad_metadata'),
        (interpreter,'interpret_cad'),(holes,'recognize_holes'),(exterior,'recognize_external_forms')):
        original = getattr(module,method)
        def wrapped(*args, original=original, method=method, **kwargs):
            calls.append(method)
            return original(*args,**kwargs)
        monkeypatch.setattr(module,method,wrapped)
    path = tmp_path/'part.step'
    cq.exporters.export(cq.Workplane().box(20,20,10).faces('>Z').workplane().hole(4),str(path))
    result = step_runtime.prepare_step(path)
    assert result.source.content_sha256 == sha256(path.read_bytes()).hexdigest()
    assert result.structured.result.request.adapter == result.adapted.result
    assert result.metadata.result.request.adapter == result.adapted.result
    assert all(name in calls for name in ('validate_cad_intake','adapt_cad','build_assembly_structure','build_cad_metadata'))
    # Initial capture and feature-owner re-execution both call actual recognizers.
    assert calls.count('interpret_cad') >= 2
    assert calls.count('recognize_holes') >= 2 and calls.count('recognize_external_forms') >= 2
    assert result.features.result.features.definitions[0].features
