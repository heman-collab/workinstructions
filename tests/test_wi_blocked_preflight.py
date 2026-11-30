import pytest
from work_instruction.workflow_runtime import NativeRun, BY_ID, MissingInput


@pytest.mark.parametrize('owner,missing', [('joining_calculations','jobs'), ('joining_tooling','combinations, policy, as_of')])
def test_missing_explicit_facts_do_not_replay_connections(tmp_path, monkeypatch, owner, missing):
    run = NativeRun(tmp_path/'source.step', tmp_path/'output')
    def forbidden(*args):
        pytest.fail('Blocked stage must not replay connection evidence')
    monkeypatch.setattr(run, 'connection_evidence', forbidden)
    with pytest.raises(MissingInput, match=missing):
        run.native_defaults(BY_ID[owner], {'connections': object()}, {})
