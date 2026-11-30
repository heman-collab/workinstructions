"""Focused command/summary tests with actual coordinator and explicit owner doubles."""
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys

import pytest

import run_cad_assembly_proposal as command
import test_wi_cad_sequence_proposal as fixtures
import test_wi_cad_sequence_proposal_regressions as regression
from work_instruction import cad_entry as cad, cad_sequence_proposal as proposal, plan
from run_records import RunStore


def inputs(tmp_path, monkeypatch):
    case = regression.case_with_policy(tmp_path, monkeypatch)
    instruction = case.request.instruction.validated_replace(run_id="command-test",
        output=case.request.instruction.output.validated_replace(destination=str(tmp_path / "command-output")))
    req = command.CommandRequest(record_id="command-request", revision="1", instruction=instruction,
        settings=case.request.settings, cad=case.config)
    config_path, bom_path = tmp_path / "command.json", tmp_path / "reconstructed-bom.json"
    config_path.write_text(req.model_dump_json(), encoding="utf-8")
    bom_path.write_text(case.bom_result.bom.model_dump_json(), encoding="utf-8")
    services = command.CommandServices(cad=cad.CadServices({k: v for k, v in case.leaves.bindings.items() if k != "wi_auto"}),
        build_proposal=fixtures.cad_request, input_adapter_revision="test-source-projection-1")
    return case, req, bom_path, config_path, services


def run(inputs, **kwargs):
    _, _, bom, config, services = inputs
    return command.run_command(bom, config, services=services, **kwargs)


def publication_root(result):
    return Path(result.request.instruction.output.destination) / "runs" / result.request.instruction.run_id / "publications" / result.publication.publication_id


def test_command_uses_existing_coordinator_and_publishes_coherent_diagnostics(tmp_path, monkeypatch):
    data = inputs(tmp_path, monkeypatch)
    result = run(data)
    assert result.exit_code == 0, result.decision.issues
    assert result.output_scope.requested_completion == "complete"
    assert result.output_scope.engineering_completeness == result.output_scope.validation_scope == "unassessed"
    assert result.output_scope.coverage == "not_checked" and not result.output_scope.release_authorized
    assert {c.call.stage_id for c in data[0].leaves.calls} == {"interpretation", "scene", "connections"}
    assert result.proposal.coverage_summary.total_occurrences == 2
    assert result.proposal.interface_assessment == "owner_records_retained"
    connection = next(s.result for s in result.reports[-1].stages if s.stage_id == "connections")
    assert result.proposal.request.interface_records == connection.payloads
    root = publication_root(result)
    assert (root / "COMPLETE.json").exists()
    published = command.CommandResult.model_validate_json((root / "artifacts/automatic_sequence_proposal.json").read_bytes())
    assert published.proposal == result.proposal and published.output_scope.publication == "pending"
    text = (root / "artifacts/automatic_sequence_proposal.txt").read_text()
    assert "not exhaustive" in text and "manufacturing feasibility is unassessed" in text
    assert connection.payloads[0].data_json in text
    receipt = RunStore(result.request.instruction.output.destination).read_publication(result.request.instruction.run_id, result.publication.publication_id)
    assert receipt == result.publication
    for path in ("summary.json", "summary.txt", "artifacts/effective_settings.json"):
        assert (root / path).is_file()


@pytest.mark.parametrize("stop", ["budget", "cancelled", "native_interrupt", "unresolved"])
def test_partial_results_and_command_exit_codes_remain_distinct(tmp_path, monkeypatch, stop):
    data = inputs(tmp_path, monkeypatch)
    case, req, bom, config, services = data
    kwargs = {}
    if stop == "budget":
        override = req.settings.overrides[0].model_validate(dict(key="search.max_expansions", selection=dict(state="set", value=1)))
        settings = req.settings.validated_replace(overrides=[*(o for o in req.settings.overrides if o.key != override.key), override])
        req = req.validated_replace(settings=settings)
        config.write_text(req.model_dump_json())
    if stop == "cancelled":
        kwargs["control"] = plan.RunControl(cancelled=lambda: True)
    if stop in {"native_interrupt", "unresolved"}:
        calls = []
        def check(query, handles, control):
            calls.append(query)
            if stop == "native_interrupt" and len(calls) == 2: raise KeyboardInterrupt()
            return fixtures.receipt(query, outcome="collision" if stop == "unresolved" else "clear")
        def build(inv):
            p = fixtures.cad_request(inv)
            scene = next(d for d in inv.call.dependencies if d.owner_id == "wi_scene")
            return p.validated_replace(directions=["-z"], motion_policy="require_scoped_solids", motion_implementation="test-motion-1",
                geometry=scene.geometry, occurrence_solids=[dict(occurrence_id=o, resource_id=o) for o in ("base", "motor")])
        services = replace(services, build_proposal=build, motion=proposal.MotionCapability("test-motion-1", case.leaves.handles, check))
    result = command.run_command(bom, config, services=services, **kwargs)
    assert result.exit_code == {"budget": 4, "cancelled": 130, "native_interrupt": 130, "unresolved": 0}[stop], result.decision.issues
    assert result.publication is not None and not result.output_scope.release_authorized
    if stop == "native_interrupt":
        assert result.proposal.proposed_order == ("base",)
        assert result.proposal.coverage_summary.motion_queries_without_receipts == 1
    if stop == "budget":
        assert result.proposal.termination == "budget_limited" and result.proposal.coverage_summary.attempted_units == 1
    if stop == "unresolved":
        assert result.proposal.termination == "unresolved_core" and result.output_scope.requested_completion == "complete"
        journal = RunStore(result.request.instruction.output.destination).read_report(result.request.instruction.run_id)
        events = [e.event for e in journal.events if e.event.owner_id == "wi_auto" and e.event.kind == "diagnostic"]
        assert events[0].diagnostics == result.proposal.diagnostics
    if stop == "cancelled":
        assert not case.leaves.calls and result.proposal is None


def test_interface_uncertainty_survives_without_interpretation(tmp_path, monkeypatch):
    data = inputs(tmp_path, monkeypatch)
    uncertainty = regression.cad_tests.payload("interface-uncertainty", "test-connection-owner/1",
        data={"coverage": "partial", "interface_type": None, "status": "unassessed", "conflicts": ["Ambiguous mating evidence"]})
    data[0].leaves.changes["connections"] = lambda inv, response: cad.CadOwnerResponse(response.result.validated_replace(payloads=[uncertainty]))
    result = run(data)
    assert result.exit_code == 0 and result.proposal.request.interface_records == (uncertainty,)
    assert uncertainty.data_json in command.render_text(result)
    assert proposal.propose_sequence(fixtures.request()).interface_assessment == "unassessed"


def test_engine_rejects_substituted_interface_uncertainty(tmp_path, monkeypatch):
    data = inputs(tmp_path, monkeypatch)
    def build(inv):
        return fixtures.cad_request(inv).validated_replace(interface_records=[regression.cad_tests.payload("fake-interface")])
    result = command.run_command(data[2], data[3], services=replace(data[4], build_proposal=build))
    assert result.exit_code == 1 and result.proposal is None
    assert any("uncertainty records" in i.message for i in result.decision.issues)


@pytest.mark.parametrize("fault", ["schema", "profile", "extra_stage", "settings", "bom_schema", "source_hash", "output_overlap", "output_collision"])
def test_preflight_rejects_invalid_inputs_before_owner_work(tmp_path, monkeypatch, fault):
    data = inputs(tmp_path, monkeypatch)
    case, req, bom, config, services = data
    document = json.loads(config.read_text())
    if fault == "schema": document["schema_version"] = "cad-proposal-command/99"
    if fault == "profile": document["instruction"]["output"]["profile"] = "validated_planning_draft"
    if fault == "extra_stage": document["cad"]["stages"] = list(cad.stage_scope("search", "diagnostic_proposal"))
    if fault == "settings": document["settings"]["overrides"] = []
    if fault == "bom_schema": bom.write_text('{"schema_version":"unknown/1"}')
    if fault == "source_hash": Path(req.instruction.inputs.sources[0].location).write_bytes(b"changed")
    if fault == "output_overlap": document["instruction"]["output"]["destination"] = str(tmp_path)
    if fault == "output_collision":
        root = Path(req.instruction.output.destination); root.mkdir(); (root / "keep.txt").write_text("keep")
        document["instruction"]["output"]["collision_policy"] = "fail_if_exists"
    config.write_text(json.dumps(document))
    with pytest.raises((ValueError, OSError)):
        command.run_command(bom, config, services=services)
    assert not case.leaves.calls
    assert not (Path(req.instruction.output.destination) / "runs/command-test").exists()


def test_repeated_run_never_overwrites_or_implicitly_resumes(tmp_path, monkeypatch):
    data = inputs(tmp_path, monkeypatch)
    first = run(data)
    root = publication_root(first)
    before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    with pytest.raises(ValueError, match="Run ID already exists"): run(data)
    assert before == {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("fault", ["owner_failure", "changed_input", "publication_failure"])
def test_failures_retain_diagnostics_and_do_not_claim_success(tmp_path, monkeypatch, fault):
    data = inputs(tmp_path, monkeypatch)
    if fault == "owner_failure":
        def fail(inv, response): raise RuntimeError("scene owner failed")
        data[0].leaves.changes["scene"] = fail
    if fault == "changed_input":
        def mutate(inv, response):
            data[3].write_text(data[3].read_text() + "\n")
            return response
        data[0].leaves.changes["connections"] = mutate
    if fault == "publication_failure":
        def fail(*args, **kwargs): raise OSError("publication failure")
        monkeypatch.setattr(command.RunStore, "publish", fail)
    result = run(data)
    assert result.exit_code == (5 if fault == "publication_failure" else 1)
    assert result.output_scope.requested_completion == "incomplete"
    if fault == "publication_failure":
        assert result.publication is None and result.output_scope.publication == "failed"
        assert not list(Path(result.request.instruction.output.destination).rglob("COMPLETE.json"))
    else:
        assert result.publication is not None
    journal = RunStore(result.request.instruction.output.destination).read_report(result.request.instruction.run_id)
    assert any(e.event.kind == "run_outcome" for e in journal.events)


def test_cli_is_runnable_and_missing_owners_are_explicit(tmp_path, monkeypatch):
    data = inputs(tmp_path, monkeypatch)
    completed = subprocess.run([sys.executable, "-B", str(Path(command.__file__)), "--bom", str(data[2]), "--config", str(data[3])], capture_output=True, text=True)
    assert completed.returncode == 3, completed.stderr
    status = json.loads(completed.stdout)
    assert status["command_outcome"] == "needs_information" and status["publication"] == "complete"
    result = command.CommandResult.model_validate_json((Path(status["artifact_directory"]) / "automatic_sequence_proposal.json").read_bytes())
    assert result.proposal is None and any(i.owner_id == "wi_scene" for i in result.decision.issues)


def test_cli_success_and_invalid_input_status(tmp_path, monkeypatch, capsys):
    data = inputs(tmp_path, monkeypatch)
    assert command.main(["--bom", str(data[2]), "--config", str(data[3])], services=data[4]) == 0
    assert json.loads(capsys.readouterr().out)["publication"] == "complete"
    assert command.main(["--bom", "missing.json", "--config", str(data[3])]) == 2
    assert json.loads(capsys.readouterr().err)["command_outcome"] == "invalid_input"


def test_coverage_separates_targets_obstacles_fixed_bases_and_partial_checks():
    req = fixtures.request()
    p = proposal.propose_sequence(req)
    c = p.coverage_summary
    assert (c.total_units, c.total_occurrences, c.attempted_units, c.attempted_occurrences, c.obstacle_only_occurrences) == (2, 2, 1, 1, 1)
    assert c.fixed_base_units == ("base",) and c.removal_hypotheses_occurrences == 1
    req = fixtures.request(fixtures.settings(**{"query.max_evaluations": 1}), directions=["-z", "+z"])
    p = proposal.propose_sequence(req)
    assert p.coverage_summary.complete_envelope_trials == p.coverage_summary.partial_envelope_trials == 1
    assert p.termination == "budget_limited" and not p.coverage_summary.exhaustive_analysis


def test_coverage_retains_unattempted_units_and_missing_bounds():
    req = fixtures.request(fixed_base_units=[], base_evidence=[])
    missing = req.envelopes[0].validated_replace(bounds=None, unresolved_reason="Missing source bounds")
    p = proposal.propose_sequence(req.validated_replace(envelopes=[missing, req.envelopes[1]]))
    assert p.coverage_summary.missing_bounds_occurrences == ("base",)
    assert p.coverage_summary.unattempted_movable_units == ("base", "motor") and p.coverage_summary.attempted_units == 0


def test_coverage_does_not_count_a_multi_occurrence_unit_as_one_occurrence():
    req = fixtures.request(fixed_base_units=[], base_evidence=[])
    req = req.validated_replace(units=[dict(unit_id="combined", occurrence_ids=["base", "motor"],
        evidence=[req.model.as_reference()], assumption="Explicit rigid-unit hypothesis")])
    c = proposal.propose_sequence(req).coverage_summary
    assert (c.total_units, c.total_occurrences, c.attempted_units, c.attempted_occurrences) == (1, 2, 1, 2)
    assert (c.removal_hypotheses_units, c.removal_hypotheses_occurrences) == (1, 2)


@pytest.mark.parametrize("scope,coverage,code", [(None, "full_requested_scope", "envelope_motion_scope_unconfirmed"),
    ("same", "full_requested_scope", "envelope_motion_disagreement"), ("different", "full_requested_scope", "envelope_motion_scope_unconfirmed"),
    ("same", "partial", "envelope_motion_scope_unconfirmed")])
def test_disagreement_requires_comparable_declared_scope(scope, coverage, code):
    comparison = None if scope is None else dict(contact_rule="separating_initial_contact_allowed", clearance_mm=0,
        tolerance_mm=0 if scope == "same" else 0.01, evidence=[fixtures.samples.ref("scope-evidence")])
    req, capability = fixtures.solids(fixtures.request(), lambda q, h, c: fixtures.receipt(q, outcome="collision", coverage=coverage, comparison_scope=comparison))
    result = proposal.propose_sequence(req, motion=capability)
    assert result.diagnostics[0].code == code and not result.proposed_order
    assert result.trials[0].motion_receipt.as_reference() in result.diagnostics[0].sources
    with pytest.raises(ValueError): result.validated_replace(diagnostics=[])


def test_expected_solid_refinement_is_not_a_conflict():
    req = fixtures.request()
    req = req.validated_replace(envelopes=[req.envelopes[0], req.envelopes[1].validated_replace(bounds=proposal.Bounds(minimum=(5, 0, 5), maximum=(15, 10, 15)))])
    req, capability = fixtures.solids(req, lambda q, h, c: fixtures.receipt(q, comparison_scope=dict(contact_rule="separating_initial_contact_allowed",
        clearance_mm=0, tolerance_mm=0, evidence=[fixtures.samples.ref("scope")])))
    result = proposal.propose_sequence(req, motion=capability)
    assert result.diagnostics[0].code == "envelope_refined_by_solids" and result.proposed_order


def test_summary_cannot_be_fabricated_or_marked_exhaustive():
    result = proposal.propose_sequence(fixtures.request())
    with pytest.raises(ValueError): result.validated_replace(coverage_summary=result.coverage_summary.validated_replace(attempted_occurrences=99))
    with pytest.raises(ValueError): result.coverage_summary.validated_replace(exhaustive_analysis=True)


def test_cancel_before_service_factory_prevents_owner_initialization(tmp_path, monkeypatch):
    data = inputs(tmp_path, monkeypatch)
    def forbidden(request): pytest.fail("Cancelled command must not initialize domain owners")
    result = command.run_command(data[2], data[3], services=forbidden, control=plan.RunControl(cancelled=lambda: True))
    assert result.exit_code == 130 and not data[0].leaves.calls


def test_command_result_cannot_promote_engineering_status(tmp_path, monkeypatch):
    result = run(inputs(tmp_path, monkeypatch))
    with pytest.raises(ValueError, match="cannot promote"):
        result.validated_replace(output_scope=result.output_scope.validated_replace(engineering_completeness="complete"))


def test_command_schema_and_example_exports():
    root = Path(command.__file__).resolve().parent
    index = json.loads((root / "docs/CAD_PROPOSAL_COMMAND_INDEX.json").read_text())
    assert index["name"] == "CAD proposal command" and index["implementation_revision"] == command.IMPLEMENTATION
    for item in index["schemas"]:
        assert json.loads((root / item["path"]).read_text()) == getattr(command, item["class_name"]).model_json_schema()
    for item in index["examples"]:
        getattr(command, item["class_name"]).model_validate_json((root / item["path"]).read_bytes())


def test_legacy_proposal_records_require_explicit_regeneration():
    root = Path(command.__file__).resolve().parent
    for name, cls in [("request", proposal.ProposalRequest), ("result", proposal.ProposalResult)]:
        legacy = (root / f"examples/work_instruction/diagnostic-cad-proposal-{name}.v1.json").read_bytes()
        assert json.loads(legacy)["schema_version"] == "diagnostic-cad-proposals/1"
        with pytest.raises(ValueError): cls.model_validate_json(legacy)


@pytest.mark.parametrize("committed", [False, True])
def test_interrupted_publication_verifies_whether_commit_happened(tmp_path, monkeypatch, committed):
    data = inputs(tmp_path, monkeypatch)
    publish = command.RunStore.publish
    def interrupt(store, request, contents):
        if committed: publish(store, request, contents)
        raise KeyboardInterrupt("Interrupted around publication")
    monkeypatch.setattr(command.RunStore, "publish", interrupt)
    result = run(data)
    assert result.exit_code == (0 if committed else 130)
    assert result.output_scope.publication == ("complete" if committed else "failed")
    assert bool(result.publication) == committed


def test_journal_io_failure_is_runtime_failure_not_invalid_input(tmp_path, monkeypatch, capsys):
    data = inputs(tmp_path, monkeypatch)
    def fail(*args, **kwargs): raise OSError("Cannot write journal")
    monkeypatch.setattr(command.RunStore, "append_event", fail)
    assert command.main(["--bom", str(data[2]), "--config", str(data[3])], services=data[4]) == 1
    assert json.loads(capsys.readouterr().err)["command_outcome"] == "failed"
