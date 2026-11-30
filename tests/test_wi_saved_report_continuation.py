from hashlib import sha256
import pytest
from work_instruction.assembly_contracts import SourceRecord
from work_instruction.saved_report_continuation import SavedReportRun, retained_originals


def source(path, data):
    path.write_bytes(data)
    return SourceRecord(source_id='cad', revision='1', kind='cad', declared_format='STEP',
        location=str(path), availability='available', content_sha256=sha256(data).hexdigest())


def test_checkpoint_rejects_changed_original_bytes(tmp_path):
    path = tmp_path/'source.step'
    record = source(path, b'original')
    assert retained_originals(tmp_path, [record]) == {'cad': b'original'}
    path.write_bytes(b'changed')
    with pytest.raises(ValueError, match='bytes changed'):
        retained_originals(tmp_path, [record])


def test_checkpoint_rejects_external_original(tmp_path):
    directory = tmp_path/'run';directory.mkdir()
    record = source(tmp_path/'outside.step', b'original')
    with pytest.raises(ValueError, match='outside'):
        retained_originals(directory, [record])


def test_continuation_cannot_restart_intake_or_fabricate_coverage(tmp_path):
    run = SavedReportRun(tmp_path/'source.step', tmp_path/'continuation')
    with pytest.raises(RuntimeError, match='must not restart'):
        run.run()
    with pytest.raises(ValueError, match='coverage is required'):
        run.refresh_coverage()
    saved = object()
    run.products['cad_coverage'] = saved
    run.refresh_coverage()
    assert run.products['cad_coverage'] is saved
