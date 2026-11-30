"""Manual service acceptance with explicit graph/conversion owner doubles."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

import test_wi_complete_contracts as samples
import test_wi_workflow as workflow_tests
from work_instruction import manual_assembly_service as service, plan
from work_instruction.assembly_contracts import RecipeHandoff
from work_instruction.contract_core import canonical_json_bytes
from run_records import RunStore


def request(operation="validate", **changes):
    snapshot = service.WorksheetSnapshot(record_id="worksheet", revision="A", assembly_id="motor-module", assembly_revision="A",
        inputs=samples.model().inputs, graph_schema="test-manual-graph/1", authored_by="author-1",
        graph_json=canonical_json_bytes({"boxes": [{"id": "motor", "x": 10, "part": "motor"}], "links": [], "draft_note": "unresolved tooling"}).decode())
    args = dict(record_id="manual-request", revision="1", operation=operation, snapshot=snapshot, expected_snapshot=snapshot.as_reference())
    if operation == "edit":
        args.update(edits=[dict(operation="replace", path=["boxes", 0, "x"], value_json="25")], new_revision="B", authored_by="author-2")
    args.update(changes)
    return service.ManualRequest(**args)


class Owners:
    def __init__(self, monkeypatch):
        self.calls = []
        self.status = "valid"
        self.change = None
        self.current = None
        monkeypatch.setattr(samples, "context", lambda: self.current.context if self.current else original_context())

    def invoke(self, call):
        self.calls.append(call)
        self.current = call
        recipe = None
        if call.owner_id == "wi_manual_adapter" and self.status == "valid":
            cat = samples.catalogue()
            recipe = RecipeHandoff(catalogue=cat, recipe=samples.recipe(cat, origin="manual_worksheet").validated_replace(origin_record=call.snapshot.as_reference()))
        report = service.ManualOwnerReport(record_id=f"report:{call.record_id}", revision="1", owner_id=call.owner_id,
            call=call.as_reference(), context=call.context, snapshot=call.snapshot.as_reference(), status=self.status, recipe=recipe,
            issues=[] if self.status == "valid" else [service._issue("graph_gap", "Supplied owner diagnostic", call.owner_id)])
        return self.change(call, report) if self.change else report

    @property
    def services(self):
        return service.ManualServices(graph=service.ManualOwnerBinding("graph-test-1", self.invoke),
            compiler=service.ManualOwnerBinding("converter-test-1", self.invoke))


original_context = samples.context


@pytest.fixture
def owners(monkeypatch):
    return Owners(monkeypatch)


def test_schema_boundary_has_no_graph_rules_or_execution():
    result = service.handle_json('{"operation":"schema"}')
    assert set(result["schemas"]) == {"WorksheetSnapshot", "WorksheetEdit", "ManualRequest", "ManualOwnerCall", "ManualOwnerReport", "ManualResult"}
    assert result["release_authorized"] is False


def test_exported_schemas_and_example_match_current_boundary():
    root = Path(service.__file__).resolve().parent.parent
    index = json.loads((root / "docs/MANUAL_WORKSHEET_EDIT_SERVICE_INDEX.json").read_text())
    assert index["name"] == "Manual worksheet edit service" and index["implementation_revision"] == service.IMPLEMENTATION
    for item in index["schemas"]:
        assert json.loads((root / item["path"]).read_text()) == getattr(service, item["class_name"]).model_json_schema()
    for item in index["examples"]:
        getattr(service, item["class_name"]).model_validate_json((root / item["path"]).read_bytes())


@pytest.mark.parametrize("document", ['{', '[]', '{"operation":"unknown"}', '{"operation":"schema","operation":"schema"}', '{"x":NaN}'])
def test_invalid_transport_requests_preserve_structured_errors(document):
    result = service.handle_json(document)
    assert result["outcome"] == "invalid_input" and result["release_authorized"] is False


def test_validation_delegates_exact_snapshot_and_cannot_approve_physics(owners):
    req = request()
    result = service.execute(req, services=owners.services)
    assert result.outcome == "succeeded" and result.snapshot == req.snapshot
    assert len(owners.calls) == 1 and owners.calls[0].snapshot == req.snapshot
    assert result.validation_scope == "unassessed" and not result.release_authorized
    assert result.persistence == "not_committed_to_worksheet_store"
    assert service.ManualResult.model_validate_json(result.model_dump_json()) == result


def test_atomic_edit_keeps_input_immutable_and_preserves_revision_lineage(owners):
    req = request("edit", edits=[dict(operation="add", path=["boxes", 1], value_json='{"id":"base"}'),
        dict(operation="replace", path=["boxes", 0, "x"], value_json="25"), dict(operation="remove", path=["draft_note"])])
    before = req.snapshot.model_dump_json()
    result = service.execute(req, services=owners.services)
    assert result.outcome == "succeeded" and result.edit_accepted
    assert req.snapshot.model_dump_json() == before
    assert json.loads(result.snapshot.graph_json) == {"boxes": [{"id": "motor", "x": 25, "part": "motor"}, {"id": "base"}], "links": []}
    assert result.snapshot.previous_snapshot == req.snapshot.as_reference()
    assert result.snapshot.edit_request == req.as_reference() and result.snapshot.authored_by == "author-2"
    assert result.snapshot.inputs == req.snapshot.inputs and result.snapshot.graph_schema == req.snapshot.graph_schema
    assert result.calls[0].snapshot == result.snapshot and result.snapshot.validation_scope == "unassessed"
    assert service.ManualResult.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("edit", [
    dict(operation="replace", path=["missing"], value_json="0"),
    dict(operation="add", path=["links"], value_json="[]"),
    dict(operation="remove", path=["boxes", 9]),
    dict(operation="replace", path=["boxes", "0", "x"], value_json="0"),
    dict(operation="add", path=["boxes", 0, "x", "member"], value_json="0"),
])
def test_failed_later_edit_rolls_back_whole_batch_without_owner_call(owners, edit):
    req = request("edit")
    req = req.validated_replace(edits=[*req.edits, edit])
    result = service.execute(req, services=owners.services)
    assert result.outcome == "invalid_input" and not result.edit_accepted and result.proposed_snapshot is None
    assert result.snapshot == req.snapshot and not owners.calls


@pytest.mark.parametrize("field,value", [("revision", "old"), ("record_sha256", "f" * 64), ("record_id", "another-worksheet")])
def test_expected_snapshot_checks_full_identity_before_editing(owners, field, value):
    req = request("edit")
    req = req.validated_replace(expected_snapshot=req.expected_snapshot.validated_replace(**{field: value}))
    result = service.execute(req, services=owners.services)
    assert result.outcome == "conflict" and result.snapshot == req.snapshot and not owners.calls


@pytest.mark.parametrize("status,accepted,outcome", [("incomplete", True, "needs_information"), ("invalid", False, "invalid_input")])
def test_owner_decides_structural_acceptance_and_incomplete_drafts_survive(owners, status, accepted, outcome):
    owners.status = status
    req = request("edit")
    result = service.execute(req, services=owners.services)
    assert result.outcome == outcome and result.edit_accepted is accepted
    assert result.proposed_snapshot is not None and result.reports[0].issues == result.issues
    assert result.snapshot == (result.proposed_snapshot if accepted else req.snapshot)
    assert not result.release_authorized


@pytest.mark.parametrize("operation", ["validate", "edit", "compile"])
def test_missing_graph_owner_is_explicit_and_does_not_fabricate_success(operation):
    req = request(operation)
    result = service.execute(req)
    assert result.outcome == "needs_information" and result.snapshot == req.snapshot and not result.edit_accepted
    assert result.issues[0].owner_id == "wi_manual_graph" and not result.reports


def test_compile_uses_graph_report_and_existing_canonical_recipe(owners):
    result = service.execute(request("compile"), services=owners.services)
    assert result.outcome == "succeeded" and result.recipe is not None
    assert [c.owner_id for c in owners.calls] == ["wi_manual_graph", "wi_manual_adapter"]
    assert owners.calls[1].structural_report == result.reports[0].as_reference()
    assert result.recipe.recipe.origin == "manual_worksheet" and result.recipe.recipe.origin_record == result.snapshot.as_reference()
    assert result.recipe.recipe.physical_scope == "unassessed" and result.recipe.candidate is None and result.recipe.coverage is None


@pytest.mark.parametrize("status", ["incomplete", "invalid"])
def test_compile_cannot_bypass_current_graph_owner(owners, status):
    owners.status = status
    result = service.execute(request("compile"), services=owners.services)
    assert result.outcome != "succeeded" and len(owners.calls) == 1 and result.recipe is None


def test_missing_converter_retains_current_structural_report(owners):
    result = service.execute(request("compile"), services=replace(owners.services, compiler=None))
    assert result.outcome == "needs_information" and len(result.reports) == 1 and result.recipe is None
    assert result.issues[-1].owner_id == "wi_manual_adapter"


@pytest.mark.parametrize("mutation", ["call", "snapshot", "context", "recipe_origin"])
def test_stale_or_substituted_owner_results_are_rejected(owners, mutation):
    def change(call, report):
        if mutation == "recipe_origin" and report.recipe:
            return report.validated_replace(recipe=report.recipe.validated_replace(recipe=report.recipe.recipe.validated_replace(origin_record=samples.ref("unrelated"))))
        if mutation == "call": return report.validated_replace(call=samples.ref("old-call"))
        if mutation == "snapshot": return report.validated_replace(snapshot=samples.ref("old-snapshot"))
        if mutation == "context": return report.validated_replace(context=report.context.validated_replace(assembly_revision="stale"))
        return report
    owners.change = change
    result = service.execute(request("compile"), services=owners.services)
    assert result.outcome == "failed" and not result.edit_accepted and result.recipe is None


@pytest.mark.parametrize("exception,expected", [(OSError, "failed"), (KeyboardInterrupt, "cancelled")])
def test_failed_or_cancelled_owner_never_accepts_partial_edits(owners, exception, expected):
    def fail(call, report): raise exception("Owner interrupted")
    owners.change = fail
    req = request("edit")
    result = service.execute(req, services=owners.services)
    assert result.outcome == expected and not result.edit_accepted and result.snapshot == req.snapshot
    assert result.proposed_snapshot is not None and not result.reports


def test_supplied_bom_reuses_shared_source_and_quantity_validation(owners):
    req = request("compile")
    source = next(s for s in req.snapshot.inputs.sources if s.kind == "bom")
    bom = plan.adapt_prepared_bom({"source_sha256": source.content_sha256, "rows": []}, source)
    result = service.execute(req.validated_replace(bom=bom), services=owners.services)
    assert result.outcome == "succeeded" and all(c.bom == bom for c in result.calls)
    with pytest.raises(ValueError): req.validated_replace(bom=bom.validated_replace(source=bom.source.validated_replace(revision="stale")))


@pytest.mark.parametrize("mutation", ["request", "context", "candidate", "status", "acceptance"])
def test_serialized_results_revalidate_request_candidate_and_owner_bindings(owners, mutation):
    result = service.execute(request("edit"), services=owners.services)
    document = result.model_dump(mode="json")
    if mutation == "request": document["request"]["revision"] = "2"
    elif mutation == "context": document["context"]["sources"][0]["content_sha256"] = "f" * 64
    elif mutation == "candidate": document["proposed_snapshot"]["graph_json"] = '{}'
    elif mutation == "status": document["outcome"] = "invalid_input"
    else: document["edit_accepted"] = False
    with pytest.raises(ValueError): service.ManualResult.model_validate(document)


def generation_request(tmp_path):
    generation = workflow_tests.request(tmp_path, mode="manual_worksheet")
    snapshot = request().snapshot.validated_replace(inputs=generation.instruction.inputs.validated_replace(
        sources=[s for s in generation.instruction.inputs.sources if s.source_id != "authored"]))
    path = tmp_path / "worksheet.json"
    data = snapshot.model_dump_json().encode()
    path.write_bytes(data)
    source = next(s for s in generation.instruction.inputs.sources if s.source_id == "authored").validated_replace(
        location=str(path), content_sha256=hashlib.sha256(data).hexdigest(), declared_format=service.VERSION)
    generation = generation.validated_replace(instruction=generation.instruction.validated_replace(
        inputs=snapshot.inputs.validated_replace(sources=[*snapshot.inputs.sources, source]),
        mode_inputs=dict(mode="manual_worksheet", authored_source_id=source.source_id, authored_record=snapshot.as_reference())))
    return service.ManualRequest(record_id="generate-request", revision="1", operation="generate", snapshot=snapshot,
        expected_snapshot=snapshot.as_reference(), settings=generation.settings, generation=generation)


def test_generate_delegates_to_real_single_workflow_and_preserves_missing_owners(tmp_path, monkeypatch):
    req = generation_request(tmp_path)
    original = plan.plan_instructions
    calls = []
    def tracked(request, **kwargs):
        calls.append(request)
        return original(request, **kwargs)
    monkeypatch.setattr(plan, "plan_instructions", tracked)
    result = service.execute(req)
    assert calls == [req.generation] and result.workflow is not None and not result.calls
    assert result.workflow.output_scope.produced_profile == "diagnostic" and result.workflow.package is None
    assert result.outcome == result.workflow.output_scope.command_outcome and result.outcome != "succeeded"
    assert not result.release_authorized


def test_generate_keeps_authorship_and_uses_existing_recipe_renderer_pipeline(tmp_path, monkeypatch):
    req = generation_request(tmp_path)
    owners = workflow_tests.Owners(monkeypatch)
    def authored(call, response):
        handoff = response.result.recipe
        handoff = handoff.validated_replace(recipe=handoff.recipe.validated_replace(origin_record=req.snapshot.as_reference()))
        return plan.OwnerResponse(response.result.validated_replace(recipe=handoff))
    owners.changes["wi_manual_adapter"] = authored
    result = service.execute(req, services=service.ManualServices(workflow=owners.services))
    assert result.outcome == "succeeded" and not result.calls
    assert result.workflow.package.recipe.recipe.origin_record == req.snapshot.as_reference()
    assert result.workflow.output_scope.produced_profile == "authored_manual_draft"
    assert result.workflow.output_scope.validation_scope == "unassessed"
    assert not result.workflow.output_scope.release_authorized
    assert {c.owner_id for c in owners.calls} >= {"wi_manual_graph", "wi_manual_adapter", "wi_illustrations", "wi_generate"}


@pytest.mark.parametrize("mutation", ["saved_bytes", "source_hash", "snapshot_reference", "assembly", "source_revision", "settings"])
def test_generate_rejects_stale_snapshot_or_source_handoffs_before_workflow(tmp_path, monkeypatch, mutation):
    req = generation_request(tmp_path)
    generation = req.generation
    i = generation.instruction
    if mutation == "saved_bytes": (tmp_path / "worksheet.json").write_text('{}')
    elif mutation == "source_hash":
        i = i.validated_replace(inputs=i.inputs.validated_replace(sources=[s.validated_replace(content_sha256="f" * 64) if s.source_id == "authored" else s for s in i.inputs.sources]))
    elif mutation == "snapshot_reference": i = i.validated_replace(mode_inputs=i.mode_inputs.validated_replace(authored_record=samples.ref("old")))
    elif mutation == "assembly": i = i.validated_replace(assembly_revision="stale")
    elif mutation == "source_revision":
        i = i.validated_replace(inputs=i.inputs.validated_replace(sources=[s.validated_replace(revision="stale") if s.source_id == "cad" else s for s in i.inputs.sources]))
    else: req = req.validated_replace(settings=service.ManualRequest.model_fields["settings"].default_factory())
    req = req.validated_replace(generation=generation.validated_replace(instruction=i))
    def forbidden(*args, **kwargs): pytest.fail("Workflow must not run for a stale handoff")
    monkeypatch.setattr(plan, "plan_instructions", forbidden)
    result = service.execute(req)
    assert result.outcome == "failed" and result.workflow is None


def command_file(tmp_path, req=None):
    path = tmp_path / "request.json"
    path.write_text((req or request()).model_dump_json(), encoding="utf-8")
    return path


def test_command_publishes_shared_diagnostics_without_saving_worksheet(tmp_path, owners):
    path = command_file(tmp_path, request("edit"))
    before = path.read_bytes()
    delivery = service.run_command(path, tmp_path / "report", "manual-1", services=owners.services)
    assert delivery.exit_code == 0 and path.read_bytes() == before
    assert delivery.receipt == RunStore(tmp_path / "report").read_publication("manual-1", "manual-result")
    artifact = tmp_path / "report/runs/manual-1/publications/manual-result/artifacts/manual_worksheet_result.json"
    saved = service.ManualResult.model_validate_json(artifact.read_bytes())
    assert saved == delivery.result and saved.edit_accepted and saved.persistence == "not_committed_to_worksheet_store"
    assert service.CommandDelivery.model_validate_json(delivery.model_dump_json()) == delivery
    with pytest.raises(ValueError, match="already exists"):
        service.run_command(path, tmp_path / "report", "manual-1", services=owners.services)


def test_conflict_is_published_as_conflict_without_owner_execution(tmp_path, owners):
    req = request("edit")
    req = req.validated_replace(expected_snapshot=samples.ref("stale"))
    def forbidden(request): pytest.fail("A conflicting request must not initialize owner services")
    delivery = service.run_command(command_file(tmp_path, req), tmp_path / "report", "manual-1", services=forbidden)
    assert delivery.exit_code == 6 and delivery.result.outcome == "conflict" and delivery.receipt is not None and not owners.calls


@pytest.mark.parametrize("committed", [False, True])
def test_interrupted_publication_verifies_shared_commit(tmp_path, owners, monkeypatch, committed):
    original = RunStore.publish
    def interrupt(store, request, payloads):
        if committed: original(store, request, payloads)
        raise KeyboardInterrupt("Interrupted publication")
    monkeypatch.setattr(RunStore, "publish", interrupt)
    delivery = service.run_command(command_file(tmp_path), tmp_path / "report", "manual-1", services=owners.services)
    assert delivery.exit_code == (0 if committed else 130)
    assert (delivery.receipt is not None) == committed
    assert delivery.result.reports and not delivery.output_scope.release_authorized


@pytest.mark.parametrize("fault", ["serialization", "journal", "publication", "factory", "request_removed"])
def test_runtime_reporting_failures_keep_outcomes_and_available_work(tmp_path, owners, monkeypatch, fault):
    path = command_file(tmp_path)
    services = owners.services
    def fail(*args, **kwargs): raise OSError("Injected failure")
    if fault == "serialization": monkeypatch.setattr(service.ManualResult, "model_dump_json", fail)
    elif fault == "publication": monkeypatch.setattr(RunStore, "publish", fail)
    elif fault == "journal":
        original = RunStore.append_event
        def late(store, event, **kwargs):
            if event.kind == "run_outcome": raise OSError("Final journal unavailable")
            return original(store, event, **kwargs)
        monkeypatch.setattr(RunStore, "append_event", late)
    elif fault == "factory": services = fail
    else:
        def remove(call, report):
            path.unlink()
            return report
        owners.change = remove
    delivery = service.run_command(path, tmp_path / "report", "manual-1", services=services)
    assert delivery.exit_code == (1 if fault in {"factory", "request_removed"} else 5)
    assert delivery.output_scope.command_outcome == "failed"
    if fault != "factory": assert delivery.result.reports
    if fault == "journal": assert "not confirmed" in delivery.publication_error


def test_cli_schema_invalid_request_and_missing_owner(tmp_path):
    schema = subprocess.run([sys.executable, "-B", "-m", "work_instruction.manual_assembly_service", "--schema"], capture_output=True, text=True)
    assert schema.returncode == 0 and "ManualRequest" in json.loads(schema.stdout)
    path = command_file(tmp_path)
    args = [sys.executable, "-B", "-m", "work_instruction.manual_assembly_service", "--request", str(path), "--output", str(tmp_path / "report"), "--run-id", "manual-cli"]
    result = subprocess.run(args, capture_output=True, text=True)
    assert result.returncode == 3, result.stderr
    assert json.loads(result.stdout)["result"]["outcome"] == "needs_information"
    path.write_text('{"bad":true}')
    invalid = subprocess.run(args, capture_output=True, text=True)
    assert invalid.returncode == 2 and json.loads(invalid.stderr)["outcome"] == "invalid_input"


def test_cli_rejects_output_overlap_and_records_initial_io_failure(tmp_path, owners, monkeypatch, capsys):
    path = command_file(tmp_path)
    with pytest.raises(ValueError, match="overlap"): service.run_command(path, tmp_path, "manual-1")
    def fail(*args, **kwargs): raise OSError("Journal unavailable")
    monkeypatch.setattr(RunStore, "append_event", fail)
    code = service.main(["--request", str(path), "--output", str(tmp_path / "report"), "--run-id", "manual-1"], services=owners.services)
    assert code == 1 and json.loads(capsys.readouterr().err)["outcome"] == "failed"
