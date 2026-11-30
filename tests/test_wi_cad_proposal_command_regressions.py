"""Regressions limited to final reporting and command-result provenance."""
import json
from pathlib import Path
import sys

import pytest

import run_cad_assembly_proposal as command
import test_wi_cad_proposal_command as fixtures
from run_records import RunStore
from work_instruction.assembly_contracts import RecordReference


def last_scope(result):
    report = RunStore(result.request.instruction.output.destination).read_report(result.request.instruction.run_id)
    return [e.event.output_scope for e in report.events if e.event.kind == "run_outcome"][-1]


@pytest.mark.parametrize("exception,expected_outcome,expected_exit", [(OSError, "failed", 1), (KeyboardInterrupt, "cancelled", 130)])
def test_render_failure_retains_proposal_and_records_actual_outcome(tmp_path, monkeypatch, capsys, exception, expected_outcome, expected_exit):
    data = fixtures.inputs(tmp_path, monkeypatch)
    calls = []
    def fail(result):
        calls.append(result)
        raise exception("Reporting interrupted after completed diagnostic work")
    monkeypatch.setattr(command, "render_text", fail)
    code = command.main(["--bom", str(data[2]), "--config", str(data[3])], services=data[4])
    output = capsys.readouterr()
    assert code == expected_exit
    status = json.loads(output.out or output.err)
    assert status["command_outcome"] == expected_outcome
    journal = RunStore(data[1].instruction.output.destination).read_report(data[1].instruction.run_id)
    scopes = [e.event.output_scope for e in journal.events if e.event.kind == "run_outcome"]
    assert scopes[-1].command_outcome == expected_outcome
    assert not any(s.command_outcome == "succeeded" for s in scopes)
    root = Path(status["artifact_directory"])
    saved = command.CommandResult.model_validate_json((root / "automatic_sequence_proposal.json").read_bytes())
    assert saved.proposal == calls[0].proposal and saved.reports == calls[0].reports
    assert saved.decision.outcome == expected_outcome and saved.output_scope.requested_completion == "incomplete"
    assert saved.output_scope.release_authorized is False and len(calls) == 1
    assert (root.parent / "COMPLETE.json").exists()
    assert "fallback" in (root / "automatic_sequence_proposal.txt").read_text().lower()
    assert sum(e.event.kind == "stage_finished" and e.event.owner_id == "wi_auto_cli" for e in journal.events) == 1


def test_serialization_failure_has_one_bounded_fallback(tmp_path, monkeypatch):
    data = fixtures.inputs(tmp_path, monkeypatch)
    original = command.CommandResult.model_dump_json
    calls = []
    def fail_once(result, *args, **kwargs):
        calls.append(result)
        if len(calls) == 1: raise ValueError("Diagnostic serialization failed")
        return original(result, *args, **kwargs)
    monkeypatch.setattr(command.CommandResult, "model_dump_json", fail_once)
    result = fixtures.run(data)
    assert result.exit_code == 1 and result.proposal is not None
    assert result.output_scope.publication == "complete" and len(calls) == 2
    assert last_scope(result).command_outcome == "failed"


def test_publication_uses_the_appended_event_head_without_unprotected_reread(tmp_path, monkeypatch):
    data = fixtures.inputs(tmp_path, monkeypatch)
    original = RunStore.read_report
    def fail_command_reread(store, *args, **kwargs):
        if sys._getframe(1).f_code.co_name == "run_command":
            raise OSError("Publication journal reread is unavailable")
        return original(store, *args, **kwargs)
    monkeypatch.setattr(RunStore, "read_report", fail_command_reread)
    result = fixtures.run(data)
    assert result.exit_code == 0 and result.publication is not None
    receipt = RunStore(result.request.instruction.output.destination).read_publication(result.request.instruction.run_id, result.publication.publication_id)
    assert receipt == result.publication


def test_failed_fallback_publication_returns_available_results(tmp_path, monkeypatch):
    data = fixtures.inputs(tmp_path, monkeypatch)
    def render_failure(result): raise OSError("Readable output failed")
    def publication_failure(*args, **kwargs): raise OSError("Store cannot publish")
    monkeypatch.setattr(command, "render_text", render_failure)
    monkeypatch.setattr(RunStore, "publish", publication_failure)
    result = fixtures.run(data)
    assert result.exit_code == 5 and result.proposal is not None and result.reports
    assert result.publication is None and result.output_scope.publication == "failed"
    assert last_scope(result).command_outcome == "failed"
    assert not list(Path(result.request.instruction.output.destination).rglob("COMPLETE.json"))


def test_late_journal_failure_returns_proposal_and_corrects_run_outcome(tmp_path, monkeypatch):
    data = fixtures.inputs(tmp_path, monkeypatch)
    original = RunStore.append_event
    failed = []
    def fail_once(store, event, **kwargs):
        if event.kind == "run_outcome" and not failed:
            failed.append(event)
            raise OSError("Late journal write failed")
        return original(store, event, **kwargs)
    monkeypatch.setattr(RunStore, "append_event", fail_once)
    result = fixtures.run(data)
    assert result.exit_code == 5 and result.proposal is not None
    assert result.output_scope.publication == "failed" and last_scope(result).command_outcome == "failed"


def test_unavailable_serialization_returns_proposal_without_claiming_delivery(tmp_path, monkeypatch):
    data = fixtures.inputs(tmp_path, monkeypatch)
    calls = []
    def fail(result, *args, **kwargs):
        calls.append(result)
        raise ValueError("Serialization unavailable")
    monkeypatch.setattr(command.CommandResult, "model_dump_json", fail)
    result = fixtures.run(data)
    assert len(calls) == 2 and result.proposal == calls[0].proposal
    assert result.exit_code == 5 and result.publication is None
    assert last_scope(result).command_outcome == "failed"


def test_unavailable_final_journal_returns_proposal_and_discloses_recording_failure(tmp_path, monkeypatch):
    data = fixtures.inputs(tmp_path, monkeypatch)
    original = RunStore.append_event
    def fail(store, event, **kwargs):
        if event.kind == "run_outcome": raise OSError("Final journal unavailable")
        return original(store, event, **kwargs)
    monkeypatch.setattr(RunStore, "append_event", fail)
    result = fixtures.run(data)
    assert result.exit_code == 5 and result.proposal is not None and result.publication is None
    assert "final journal outcome not confirmed" in result.publication_error


@pytest.mark.parametrize("mutation", ["request_evidence", "request_revision", "input_hash", "input_path", "input_size", "input_removed"])
def test_serialized_result_rejects_request_or_input_metadata_outside_bound_context(tmp_path, monkeypatch, mutation):
    result = fixtures.run(fixtures.inputs(tmp_path, monkeypatch))
    document = result.model_dump(mode="json")
    if mutation.startswith("request"):
        changes = (dict(evidence=[RecordReference(record_id="different-policy", revision="B", record_sha256="f" * 64)])
                   if mutation == "request_evidence" else dict(revision="2"))
        request = result.request.validated_replace(**changes)
        decision = result.decision.validated_replace(request=request.as_reference())
        document.update(request=request.model_dump(mode="json"), decision=decision.model_dump(mode="json"),
            output_scope=result.output_scope.validated_replace(gate_report=decision.as_reference()).model_dump(mode="json"))
    elif mutation == "input_removed":
        document["inputs"] = document["inputs"][1:]
    else:
        field, value = {"input_hash": ("content_sha256", "f" * 64), "input_path": ("location", str(tmp_path / "unrelated.json")),
                        "input_size": ("byte_count", document["inputs"][0]["byte_count"] + 1)}[mutation]
        document["inputs"][0][field] = value
    with pytest.raises(ValueError): command.CommandResult.model_validate_json(json.dumps(document))


@pytest.mark.parametrize("mutation", ["source", "settings", "dependencies"])
def test_blocked_results_still_validate_full_provenance(tmp_path, monkeypatch, mutation):
    data = fixtures.inputs(tmp_path, monkeypatch)
    result = command.run_command(data[2], data[3])
    assert not result.reports and result.proposal is None
    document = result.model_dump(mode="json")
    if mutation == "source": document["context"]["sources"][0]["revision"] = "different"
    elif mutation == "settings":
        for item in document["context"]["settings"]: item["snapshot_sha256"] = "f" * 64
    else: document["context"]["dependencies"] = document["context"]["dependencies"][1:]
    with pytest.raises(ValueError): command.CommandResult.model_validate_json(json.dumps(document))


def test_valid_result_roundtrip_allows_equivalent_context_binding_order(tmp_path, monkeypatch):
    result = fixtures.run(fixtures.inputs(tmp_path, monkeypatch))
    assert command.CommandResult.model_validate_json(result.model_dump_json()) == result
    context = result.context.validated_replace(sources=tuple(reversed(result.context.sources)),
        settings=tuple(reversed(result.context.settings)), dependencies=tuple(reversed(result.context.dependencies)))
    reordered = result.validated_replace(context=context)
    assert reordered.proposal == result.proposal
