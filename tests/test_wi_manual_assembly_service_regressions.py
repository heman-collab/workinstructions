"""Focused regressions for generated recipe origin and final-check cancellation."""
import json
from pathlib import Path

import pytest

import test_wi_manual_assembly_service as fixtures
from work_instruction import manual_assembly_service as service, plan
from run_records import RunStore


def generation(tmp_path, monkeypatch, mutation=None):
    req = fixtures.generation_request(tmp_path)
    owners = fixtures.workflow_tests.Owners(monkeypatch)
    def authored(call, response):
        handoff = response.result.recipe
        reference = req.snapshot.as_reference()
        if mutation in {"record_id", "revision", "record_sha256"}:
            reference = reference.validated_replace(**{mutation: "f" * 64 if mutation == "record_sha256" else "different"})
        recipe = handoff.recipe.validated_replace(origin_record=reference,
            origin="manual_recipe" if mutation == "origin" else "manual_worksheet")
        return plan.OwnerResponse(response.result.validated_replace(recipe=handoff.validated_replace(recipe=recipe)), response.artifact_bytes)
    owners.changes["wi_manual_adapter"] = authored
    return req, owners


@pytest.mark.parametrize("mutation", ["record_id", "revision", "record_sha256", "origin"])
def test_generate_rejects_wrong_recipe_origin_before_rendering_and_publication(tmp_path, monkeypatch, mutation):
    req, owners = generation(tmp_path, monkeypatch, mutation)
    result = service.execute(req, services=service.ManualServices(workflow=owners.services))
    assert result.outcome == "failed"
    assert result.workflow is not None and result.workflow.package is None
    assert not any(c.owner_id in {"wi_illustrations", "wi_generate"} for c in owners.calls)
    assert any(s.owner_id == "wi_manual_adapter" and s.outcome == "failed" for s in result.workflow.stages)
    assert any("worksheet authorship" in i.message for i in result.workflow.issues)
    receipt = RunStore(req.generation.instruction.output.destination).read_publication(
        req.generation.instruction.run_id, result.workflow.publication.publication_id)
    assert receipt.produced_profile == "diagnostic" and not result.workflow.output_scope.release_authorized
    artifact = Path(req.generation.instruction.output.destination) / "runs" / req.generation.instruction.run_id / "publications" / receipt.publication_id / "artifacts/09_work_instructions.json"
    assert json.loads(artifact.read_text())["profile"] == "diagnostic"


def test_current_recipe_uses_same_workflow_without_mutating_supplied_owner_bindings(tmp_path, monkeypatch):
    req, owners = generation(tmp_path, monkeypatch)
    supplied = owners.services
    original = supplied.owners["wi_manual_adapter"]
    result = service.execute(req, services=service.ManualServices(workflow=supplied))
    assert result.outcome == "succeeded"
    assert result.workflow.package.recipe.recipe.origin_record == req.snapshot.as_reference()
    assert result.workflow.output_scope.produced_profile == "authored_manual_draft"
    assert result.workflow.output_scope.validation_scope == "unassessed"
    assert supplied.owners["wi_manual_adapter"] is original
    assert service.ManualResult.model_validate_json(result.model_dump_json()) == result


def interrupt_final_check(path, monkeypatch):
    original_read = Path.read_bytes
    original_execute = service.execute
    reads, completed = [], []
    def read(file):
        if file.resolve() == path.resolve():
            reads.append(file)
            if len(reads) == 2:
                raise KeyboardInterrupt("Cancelled during final request verification")
        return original_read(file)
    def execute(*args, **kwargs):
        result = original_execute(*args, **kwargs)
        completed.append(result)
        return result
    monkeypatch.setattr(Path, "read_bytes", read)
    monkeypatch.setattr(service, "execute", execute)
    return completed


@pytest.mark.parametrize("operation", ["edit", "compile"])
def test_final_check_cancellation_retains_completed_work_and_closes_run(tmp_path, monkeypatch, capsys, operation):
    path = fixtures.command_file(tmp_path, fixtures.request(operation))
    owners = fixtures.Owners(monkeypatch)
    completed = interrupt_final_check(path, monkeypatch)
    output = tmp_path / "report"
    code = service.main(["--request", str(path), "--output", str(output), "--run-id", "cancelled-final-check"], services=owners.services)
    captured = capsys.readouterr()
    assert code == 130 and captured.err == ""
    delivery = service.CommandDelivery.model_validate_json(captured.out)
    assert delivery.result.outcome == "cancelled" and delivery.receipt is not None
    assert delivery.result.reports == completed[0].reports and delivery.result.calls == completed[0].calls
    assert delivery.result.proposed_snapshot == completed[0].proposed_snapshot
    assert delivery.result.recipe == completed[0].recipe
    assert not delivery.result.edit_accepted and not delivery.output_scope.release_authorized
    assert any(i.code == "request_verification_cancelled" for i in delivery.result.issues)
    report = RunStore(output).read_report("cancelled-final-check")
    finishes = [e.event for e in report.events if e.event.kind == "stage_finished"]
    outcomes = [e.event.output_scope for e in report.events if e.event.kind == "run_outcome"]
    assert len(finishes) == 1 and finishes[0].outcome == "cancelled"
    assert outcomes and all(s.command_outcome == "cancelled" and s.requested_completion == "incomplete" for s in outcomes)
    artifact = output / "runs/cancelled-final-check/publications/manual-result/artifacts/manual_worksheet_result.json"
    assert service.ManualResult.model_validate_json(artifact.read_bytes()) == delivery.result


def test_final_check_cancellation_retains_available_results_when_publication_fails(tmp_path, monkeypatch):
    path = fixtures.command_file(tmp_path, fixtures.request("edit"))
    owners = fixtures.Owners(monkeypatch)
    completed = interrupt_final_check(path, monkeypatch)
    def fail(*args, **kwargs): raise OSError("Publication unavailable")
    monkeypatch.setattr(RunStore, "publish", fail)
    try:
        delivery = service.run_command(path, tmp_path / "report", "cancelled-final-check", services=owners.services)
    except KeyboardInterrupt:
        pytest.fail("Final request verification escaped without returning the completed diagnostic work")
    assert delivery.exit_code == 130 and delivery.output_scope.publication == "failed" and delivery.receipt is None
    assert delivery.result.proposed_snapshot == completed[0].proposed_snapshot and delivery.result.reports == completed[0].reports
    report = RunStore(tmp_path / "report").read_report("cancelled-final-check")
    assert [e.event.output_scope for e in report.events if e.event.kind == "run_outcome"][-1].command_outcome == "cancelled"
