"""Workflow acceptance with explicit owner test doubles, not physics implementations."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

import test_wi_complete_contracts as samples
from work_instruction import plan as workflow
from work_instruction.plan import (
    AnswerDecision, CONTEXT_OWNERS, Continuation, OwnerBinding, OwnerResponse, OwnerResult,
    QuantityBasis, RunControl, WorkflowRequest, WorkflowResult, WorkflowServices,
    adapt_prepared_bom, instruction_reference, plan_instructions, record_reference,
)
from work_instruction.assembly_contracts import (
    ArtifactReference, CoverageAssessment, DocumentIntegrityReport, InformationAnswer, InformationRequest,
    InstructionPackage, InstructionPage, InstructionRequest, RecipeHandoff, RequirementRecord,
    ReviewDecision, SearchCheckpoint, SearchResult,
)
from run_records import CheckpointReference, RunStore


def request(tmp_path, mode="prepared_candidate", profile=None, **changes):
    sources = []
    for identity, kind in [("bom","bom"),("cad","cad"),("prepared","prepared_input"),("authored",mode if mode.startswith("manual") else "manual_recipe")]:
        path = tmp_path / f"{identity}.txt"
        data = f"Test source {identity}".encode()
        path.write_bytes(data)
        sources.append(dict(source_id=identity, revision="A", kind=kind, declared_format="test-fixture", location=str(path),
            availability="available", content_sha256=hashlib.sha256(data).hexdigest()))
    inputs = (dict(mode=mode,bom_source_id="bom",cad_source_ids=["cad"]) if mode=="cad_bom" else
        dict(mode=mode,authored_source_id="authored",authored_record=samples.ref("authored")) if mode.startswith("manual") else
        dict(mode=mode,prepared_source_id="prepared",prepared_record=samples.ref("prepared")))
    instruction = InstructionRequest(request_id="instruction",revision="1",run_id="run-1",attempt=0,assembly_id="motor-module",
        assembly_revision="A",build_quantity=3,scope="Declared test assembly",inputs=dict(sources=sources),mode_inputs=inputs,
        output=dict(profile=profile or ("authored_manual_draft" if mode.startswith("manual") else "validated_planning_draft"),
            destination=str(tmp_path / "output"),collision_policy="new_run_directory"),limits={})
    return WorkflowRequest(record_id="workflow-request",revision="1",instruction=instruction,
        settings=dict(consumers=[dict(consumer_id=c) for c in ("wi_plan","wi_run_records","wi_cad_entry","wi_search_bridge","wi_sequence","wi_execution")]),**changes)


def answer(question, **changes):
    return InformationAnswer(answer_id="answer-1",question_id=question.question_id,question_revision=question.revision,
        request=question.request,source_bindings=question.source_bindings,value=12.0,unit="N*m",provider_id="engineer",
        evidence_references=[samples.ref("supplied-specification")]).validated_replace(**changes)


class Owners:
    """Small deterministic implementations of owner *contracts* for dispatch tests."""
    def __init__(self, monkeypatch):
        self.current = None
        self.calls = []
        self.changes = {}
        self.artifacts = {}
        monkeypatch.setattr(samples,"context",lambda:self.current.context)
        def model():
            return samples.AssemblyModel(**samples.bound("assembly-model"),inputs=dict(sources=self.current.instruction.inputs.sources,
                occurrences=[dict(occurrence_id=o,definition_id=o,source_id="cad",geometry_reference=f"solid:{o}",placement=samples.pose(o)) for o in ("base","motor")]),
                frames=[dict(frame_id="world"),*[dict(frame_id=o,parent_frame_id="world",placement=samples.pose(o)) for o in ("base","motor")]],
                groups=[dict(group_id="unit",occurrence_ids=["base","motor"],rigidity="declared_rigid")],
                joints=[dict(joint_id="J1",occurrence_ids=["base","motor"],connection_evidence=[samples.ref("connection")],specification=samples.ref("joint-spec"))])
        monkeypatch.setattr(samples,"model",model)
        self.bindings = {owner:OwnerBinding("test-owner-1",self.run) for owner in workflow.OWNER_NAMES
            if owner not in {"wi_plan","wi_settings","wi_run_records","plan_contract"}}

    @property
    def services(self): return WorkflowServices(self.bindings)

    def response(self, call, **products):
        if products.get("context_ready") or products.get("content_ready"):
            products["payloads"]=[dict(record_id=f"payload:{call.record_id}",revision="1",owner_schema="workflow-test-owner/1",
                data_json='{"basis":"Explicit test fixture","scope":"Declared test assembly"}',evidence=[samples.ref("test-owner-evidence")])]
        return OwnerResponse(OwnerResult(record_id=f"result:{call.record_id}",revision="1",owner_id=call.owner_id,
            operation=call.operation,call=call.as_reference(),context=call.context,outcome="succeeded",**products))

    def run(self, invocation):
        c = self.current = invocation.call
        self.calls.append(c)
        response = self.base(c)
        change = self.changes.get((c.owner_id,c.operation)) or self.changes.get(c.owner_id)
        return change(c,response) if change else response

    def base(self,c):
        if c.owner_id in CONTEXT_OWNERS: return self.response(c,context_ready=True)
        if c.owner_id == "parse":
            source=next(s for s in c.instruction.inputs.sources if s.source_id=="bom")
            return self.response(c,bom=adapt_prepared_bom({"source_sha256":source.content_sha256,"rows":[]},source))
        if (c.owner_id,c.operation) in {("wi_search_bridge","prepare"),("wi_cad_entry","prepare")}:
            return self.response(c,catalogue=samples.catalogue())
        if c.owner_id in {"wi_execution","wi_sequence"} or (c.owner_id,c.operation)==("wi_cad_entry","plan"):
            cat = next(d.catalogue for d in c.dependencies if d.catalogue)
            candidate = samples.candidate(cat)
            bundles=[]
            for index, step in enumerate(candidate.steps):
                bundle=samples.validation_bundle()
                vr=bundle.request.validated_replace(record_id=f"validation-request-{index}",action=step.action,before_state=step.before_state,proposed_state=step.after_state)
                receipts=[r.validated_replace(record_id=f"receipt-{index}",validation_request=vr.as_reference()) for r in bundle.receipts]
                bundles.append(bundle.validated_replace(record_id=f"bundle-{index}",request=vr,receipts=receipts))
            candidate=candidate.validated_replace(steps=[s.validated_replace(validation=b.as_reference()) for s,b in zip(candidate.steps,bundles)])
            products=dict(catalogue=cat,candidate=candidate,validation_bundles=bundles)
            if c.owner_id in {"wi_sequence","wi_cad_entry"}:
                checkpoint=SearchCheckpoint(**samples.bound("search-checkpoint"),catalogue=cat.as_reference(),initial_state=candidate.initial_state,
                    objective_policy=samples.ref("objective"),engine_revision="test-search-1",frontier=[],incumbent=candidate,
                    explored=3,unresolved_branch_ids=[],unassessed_branch_count=1)
                products["search"]=SearchResult(**samples.bound("search-result"),checkpoint=checkpoint,termination="found_candidate",quality="best_complete_unproven")
            return self.response(c,**products)
        if c.owner_id=="wi_review":
            candidate=next(d.candidate for d in c.dependencies if d.candidate)
            cat=next(d.catalogue for d in c.dependencies if d.catalogue)
            coverage=samples.coverage(cat,candidate)
            cr=coverage.request.validated_replace(requirements=[record_reference(r,r.requirement_id,r.revision) for r in c.requirements],
                validation_bundles=[s.validation for s in candidate.steps])
            coverage=CoverageAssessment(request=cr,result=coverage.result.validated_replace(coverage_request=cr.as_reference()))
            assessments=[dict(requirement=record_reference(r,r.requirement_id,r.revision),owner_id=r.owner_id,outcome="satisfied",report=samples.ref("requirement-check")) for r in c.requirements]
            return self.response(c,coverage=coverage,requirements_complete=True,requirement_assessments=assessments)
        if c.owner_id=="wi_output": return self.response(c,content_ready=True)
        if c.owner_id=="wi_adapter":
            candidate=next(d.candidate for d in c.dependencies if d.candidate)
            cat=next(d.catalogue for d in c.dependencies if d.catalogue)
            coverage=next(d.coverage for d in c.dependencies if d.coverage)
            return self.response(c,recipe=RecipeHandoff(catalogue=cat,recipe=samples.recipe(cat,candidate),candidate=candidate,coverage=coverage))
        if c.owner_id=="wi_manual_graph": return self.response(c,structure_ready=True)
        if c.owner_id=="wi_manual_adapter" or c.operation=="validate_authored_recipe":
            cat=samples.catalogue()
            return self.response(c,recipe=RecipeHandoff(catalogue=cat,recipe=samples.recipe(cat,origin=c.instruction.mode_inputs.mode)))
        if c.owner_id=="wi_illustrations":
            hand=next(d.recipe for d in c.dependencies if d.recipe)
            images=samples.manifest(hand.recipe)
            result=self.response(c,illustrations=images,artifacts=[a.artifact for a in images.assets])
            return OwnerResponse(result.result,{a.artifact.artifact_id:b"illustrative artifact bytes, not a generated CAD image" for a in images.assets})
        if c.owner_id=="wi_generate":
            hand=next(d.recipe for d in c.dependencies if d.recipe); images=next(d.illustrations for d in c.dependencies if d.illustrations)
            data=b"<!doctype html><html><body>Owner test fixture</body></html>"
            artifact=ArtifactReference(artifact_id="page-html",location="09_work_instructions.html",media_type="text/html",content_sha256=hashlib.sha256(data).hexdigest(),byte_count=len(data))
            page=InstructionPage(record_id="page",revision="1",recipe=hand.recipe.as_reference(),step_ids=[s.step_id for s in hand.recipe.steps],assets=[a.as_reference() for a in images.assets],artifact=artifact)
            integrity=DocumentIntegrityReport(**samples.bound("integrity"),recipe=hand.recipe.as_reference(),illustration_manifest=images.as_reference(),pages=[page.as_reference()],
                checks=[dict(check=k,outcome="passed",owner_report=samples.ref(k),explanation="Owner test evidence") for k in ("identity","units_and_content","asset_links","screen_layout","print_layout","callout_legibility")])
            package=InstructionPackage(**samples.bound("package"),recipe=hand,illustrations=images,pages=[page],integrity=integrity,status="delivery_ready_draft")
            return OwnerResponse(self.response(c,package=package,artifacts=[artifact]).result,{"page-html":data})
        return self.response(c)


@pytest.fixture
def owners(monkeypatch): return Owners(monkeypatch)


@pytest.mark.parametrize("mode",["cad_bom","prepared_search","prepared_candidate","manual_recipe","manual_worksheet"])
def test_five_modes_share_entry_and_exact_current_owner_contracts(tmp_path,owners,mode):
    req=request(tmp_path,mode)
    result=plan_instructions(req,services=owners.services)
    assert result.output_scope.requested_completion=="complete", '\n'.join(i.message for i in result.issues)
    assert result.output_scope.publication=="complete"
    assert result.output_scope.review=="pending"
    assert result.output_scope.release_authorized is False
    assert result.output_scope.validation_scope==("unassessed" if mode.startswith("manual") else "declared_model")
    assert {s.bubble_name for s in result.stages}=={workflow.OWNER_NAMES[s.owner_id] for s in result.stages}
    assert all(c.settings.fingerprint()==result.settings.fingerprint() for c in owners.calls)
    folder=Path(req.instruction.output.destination)/"runs"/"run-1"/"publications"/result.publication.publication_id/"artifacts"
    assert all((folder/f).is_file() for f in ("09_assembly_planning.json","09_work_instructions.json","09_work_instructions.html"))
    assert WorkflowResult.model_validate_json(result.model_dump_json())==result


def test_missing_owners_publishes_diagnostics_without_claiming_requested_plan(tmp_path):
    req=request(tmp_path)
    result=plan_instructions(req)
    assert result.output_scope.requested_completion=="blocked"
    assert result.output_scope.produced_profile=="diagnostic"
    assert result.publication.requested_completion=="blocked"
    assert any(i.code=="owner_unavailable" for i in result.issues)
    assert result.package is None


def test_diagnostic_profile_completes_independently_of_engineering(tmp_path):
    result=plan_instructions(request(tmp_path,profile="diagnostic"))
    assert result.output_scope.requested_completion=="complete"
    assert result.output_scope.engineering_completeness=="incomplete"
    assert result.output_scope.publication=="complete"


def test_exact_retry_reads_verified_publication_without_repeat_owner_calls(tmp_path,owners):
    req=request(tmp_path)
    first=plan_instructions(req,services=owners.services); count=len(owners.calls)
    second=plan_instructions(req,services=owners.services)
    assert first==second and len(owners.calls)==count
    changed=req.validated_replace(max_dispatches=2)
    with pytest.raises(ValueError,match="different invocation"): plan_instructions(changed,services=owners.services)


@pytest.mark.parametrize("change",["hash","missing"])
def test_selected_source_preflight_stops_owner_dispatch(tmp_path,owners,change):
    req=request(tmp_path)
    path=Path(req.instruction.inputs.sources[2].location)
    path.write_bytes(b"changed") if change=="hash" else path.unlink()
    result=plan_instructions(req,services=owners.services)
    assert not owners.calls and result.output_scope.requested_completion=="blocked"


def test_source_change_during_run_cannot_publish_current_validated_instructions(tmp_path,owners):
    req=request(tmp_path)
    def change(c,r):
        Path(req.instruction.inputs.sources[2].location).write_text("changed",encoding="utf-8")
        return r
    owners.changes["wi_decisions"]=change
    result=plan_instructions(req,services=owners.services)
    assert result.termination=="failed" and result.output_scope.produced_profile=="diagnostic"


@pytest.mark.parametrize("owner",["wi_review","wi_output","wi_adapter","wi_illustrations","wi_generate"])
def test_missing_required_output_owner_blocks_completion(tmp_path,owners,owner):
    del owners.bindings[owner]
    result=plan_instructions(request(tmp_path),services=owners.services)
    assert result.output_scope.requested_completion=="blocked"
    assert result.output_scope.produced_profile=="diagnostic"


def test_invalid_owner_call_fingerprint_is_rejected(tmp_path,owners):
    owners.changes["wi_execution"]=lambda c,r:OwnerResponse(r.result.validated_replace(call=samples.ref("other-call")))
    result=plan_instructions(request(tmp_path),services=owners.services)
    assert result.best_candidate is None
    assert any(i.code=="owner_contract_or_runtime_failure" for i in result.issues)


def test_complete_candidate_without_transition_receipts_does_not_pass_gate(tmp_path,owners):
    owners.changes["wi_execution"]=lambda c,r:OwnerResponse(r.result.validated_replace(validation_bundles=()))
    result=plan_instructions(request(tmp_path),services=owners.services)
    assert result.best_candidate.completion=="complete_candidate"
    assert result.output_scope.engineering_completeness=="incomplete"
    assert result.output_scope.requested_completion=="blocked"


def test_budget_limited_search_preserves_best_complete_without_claiming_optimality(tmp_path,owners):
    owners.changes["wi_sequence"]=lambda c,r:OwnerResponse(r.result.validated_replace(outcome="budget_limited",search=r.result.search.validated_replace(termination="budget_limited")))
    result=plan_instructions(request(tmp_path,"prepared_search"),services=owners.services)
    assert result.output_scope.command_outcome=="budget_limited"
    assert result.output_scope.search_quality=="best_complete_unproven"
    assert result.best_candidate.completion=="complete_candidate"


def test_partial_candidate_is_retained_but_not_rendered(tmp_path,owners):
    owners.changes["wi_execution"]=lambda c,r:OwnerResponse(r.result.validated_replace(candidate=r.result.candidate.validated_replace(completion="partial",achieved_goals=[])))
    result=plan_instructions(request(tmp_path),services=owners.services)
    assert result.best_candidate.completion=="partial" and result.package is None
    assert not any(c.owner_id=="wi_generate" for c in owners.calls)


@pytest.mark.parametrize("stop",["cancel","budget"])
def test_workflow_stop_prevents_all_owner_calls(tmp_path,owners,stop):
    control=RunControl(cancelled=lambda:stop=="cancel",clock=lambda:10,deadline=5 if stop=="budget" else None)
    result=plan_instructions(request(tmp_path),services=owners.services,control=control)
    assert not owners.calls
    assert result.termination==("cancelled" if stop=="cancel" else "budget_limited")


def test_context_boundary_reenters_only_after_current_owner_context(tmp_path,owners):
    seen=[]
    def prepare(c,r):
        seen.append(c)
        if len(seen)==1:
            return OwnerResponse(r.result.validated_replace(context_needs=[dict(owner_id="handling_context",reason="Canonical fixture action now exists",dependencies=[r.result.catalogue.as_reference()])]))
        assert any(d.operation=="state_context" for d in c.dependencies)
        return r
    owners.changes[("wi_search_bridge","prepare")]=prepare
    result=plan_instructions(request(tmp_path),services=owners.services)
    assert result.output_scope.requested_completion=="complete" and len(seen)==2
    for call in owners.calls:
        if call.owner_id in {"wi_execution","wi_review","wi_output","wi_adapter"}:
            handling=[d for d in call.dependencies if d.owner_id=="handling_context"]
            assert len(handling)==1 and handling[0].operation=="state_context"


def test_unbounded_context_requests_hit_explicit_limit(tmp_path,owners):
    owners.changes["wi_search_bridge"]=lambda c,r:OwnerResponse(r.result.validated_replace(context_needs=[dict(owner_id="handling_context",reason="Unresolved fixture",dependencies=[])]))
    result=plan_instructions(request(tmp_path,max_context_rounds=1),services=owners.services)
    assert result.termination=="budget_limited"
    assert any(i.code=="context_round_limit" for i in result.issues)


def requirement(phase="planning",status="verified"):
    return RequirementRecord(requirement_id="torque",revision="1",owner_id="wi_execution",affected=[dict(kind="joint",object_id="J1")],
        applicability="applicable",applicability_basis="Supplied scope",required_for=phase,due_stage="validation",acceptance_basis="Source specification",
        evidence_state=status,evidence_references=[samples.ref("spec")],blocking_scope="J1",unresolved_reason="Classification unknown" if phase=="unresolved" or status=="unresolved" else None)


@pytest.mark.parametrize("phase,status",[("planning","failed"),("both","unresolved"),("unresolved","supplied")])
def test_planning_phase_failures_cannot_pass_complete_coverage_label(tmp_path,owners,phase,status):
    result=plan_instructions(request(tmp_path,requirements=[requirement(phase,status)]),services=owners.services)
    assert result.output_scope.requested_completion=="blocked"
    assert any(i.code=="planning_requirement_unresolved" for i in result.issues)


def test_execution_only_conditions_remain_unperformed_and_open(tmp_path,owners):
    result=plan_instructions(request(tmp_path,requirements=[requirement("execution","required")]),services=owners.services)
    assert result.output_scope.requested_completion=="complete"
    assert result.output_scope.open_execution_requirement_ids==("torque",)


def test_required_review_uses_exact_current_package(tmp_path,owners):
    def review(c,r):
        package=next(d.package for d in c.dependencies if d.package)
        decision=ReviewDecision(**samples.bound("review"),reviewer_id="engineer",scope="engineering",outcome="accepted",targets=[package.as_reference()],evidence=[samples.ref("review-check")],explanation="Owner review")
        return OwnerResponse(r.result.validated_replace(reviews=[decision]))
    owners.changes["wi_decisions"]=review
    result=plan_instructions(request(tmp_path,required_reviews=["engineering"]),services=owners.services)
    assert result.output_scope.review=="current" and result.output_scope.requested_completion=="complete"


def test_required_missing_review_blocks_output(tmp_path,owners):
    result=plan_instructions(request(tmp_path,required_reviews=["engineering"]),services=owners.services)
    assert result.output_scope.review=="pending" and result.output_scope.requested_completion=="blocked"


def questioning(owners,accept=True):
    def missing(c,r):
        if c.accepted_declarations: return r
        q=InformationRequest(question_id="torque-question",revision=c.instruction.revision,request=c.context.request,
            source_bindings=c.context.sources,requesting_owner="wi_execution",stage="validate_candidate",affected=[dict(kind="joint",object_id="J1")],
            question="Supply specified torque",expected_type="number",expected_unit="N*m",acceptance_basis="Source-backed torque",blocking_scope="J1 planning")
        return OwnerResponse(r.result.validated_replace(outcome="needs_information",questions=[q]))
    owners.changes["wi_execution"]=missing
    def validate(q,a,c):
        return AnswerDecision(owner_id="wi_execution",accepted=accept,reason="Specialist specification check",evidence=[samples.ref("owner-answer-check")],affected_owners=["wi_execution"])
    owners.bindings["wi_execution"]=replace(owners.bindings["wi_execution"],validate_answer=validate)


def test_accepted_answer_creates_revision_and_affected_descendant_invalidation(tmp_path,owners):
    questioning(owners)
    req=request(tmp_path)
    first=plan_instructions(req,services=owners.services)
    q=next(e.question for e in first.information if e.state=="open")
    next_result=plan_instructions(req,services=owners.services,continuation=Continuation(previous=first,answers=[answer(q)]))
    assert next_result.output_scope.requested_completion=="complete", next_result.issues
    assert next_result.request.instruction.parent_request==first.context.request
    assert next_result.request.instruction.revision!=first.request.instruction.revision
    assert next_result.revision_count==1
    assert {"wi_execution","wi_review","wi_output","wi_adapter","wi_illustrations","wi_generate","wi_decisions"}<=set(next_result.invalidated_owners)
    assert "ops_context" not in next_result.invalidated_owners
    assert next_result.information[-1].state=="accepted"
    report=RunStore(req.instruction.output.destination).read_report(req.instruction.run_id)
    assert report.current_context==next_result.context
    assert any(e.event.kind=="request_revised" for e in report.events)


@pytest.mark.parametrize("kind",["wrong_question","stale_request","stale_source","type","rejected"])
def test_invalid_or_owner_rejected_answers_leave_original_blocker_open(tmp_path,owners,kind):
    questioning(owners,accept=kind!="rejected")
    req=request(tmp_path); first=plan_instructions(req,services=owners.services)
    q=first.information[0].question
    a=answer(q)
    if kind=="wrong_question": a=a.validated_replace(question_id="wrong")
    if kind=="stale_request": a=a.validated_replace(request=samples.ref("old"))
    if kind=="stale_source": a=a.validated_replace(source_bindings=[])
    if kind=="type": a=a.validated_replace(value="not numeric")
    result=plan_instructions(req,services=owners.services,continuation=Continuation(previous=first,answers=[a]))
    assert result.context==first.context and result.revision_count==0
    assert any(e.state=="open" and e.question==q for e in result.information)
    assert result.output_scope.requested_completion=="blocked"
    assert result.submitted_answers==(a,)


def test_answer_needs_engineering_declarations_owner(tmp_path,owners):
    questioning(owners); req=request(tmp_path); first=plan_instructions(req,services=owners.services)
    del owners.bindings["plan_intent"]
    result=plan_instructions(req,services=owners.services,continuation=Continuation(previous=first,answers=[answer(first.information[0].question)]))
    assert result.revision_count==0 and result.output_scope.requested_completion=="blocked"


def test_prepared_bom_quantity_is_never_multiplied_or_assumed(tmp_path):
    req=request(tmp_path,"cad_bom"); source=req.instruction.inputs.sources[0]
    parsed={"source_sha256":source.content_sha256,"rows":[dict(component_id="bolt",evidence_reference=f"sha256:{source.content_sha256}:row:2",measurements={"normalized":{"quantity":{"value":6,"unit":"piece"}}})]}
    unknown=adapt_prepared_bom(parsed,source)
    assert unknown.rows[0].quantity.basis=="unresolved" and unknown.issues
    bases=(QuantityBasis(source_row_id="row:2",basis="run_total",evidence=samples.ref("basis"),explanation="BOM covers the entire build"),)
    prepared=adapt_prepared_bom(parsed,source,bases)
    assert prepared.rows[0].quantity.value==6 and prepared.rows[0].quantity.basis=="run_total"
    result=plan_instructions(parsed,req.validated_replace(quantity_bases=bases))
    parse=next(s.result for s in result.stages if s.owner_id=="parse")
    assert parse.bom==prepared


def test_publication_failure_remains_distinct_from_engineering_result(tmp_path,owners,monkeypatch):
    def failure(*args,**kwargs): raise OSError("simulated disk failure")
    monkeypatch.setattr(RunStore,"publish",failure)
    result=plan_instructions(request(tmp_path),services=owners.services)
    assert result.termination=="publication_failed"
    assert result.output_scope.engineering_completeness=="complete"
    assert result.output_scope.publication=="failed" and result.publication is None
    assert result.output_scope.requested_completion=="incomplete"


def test_cli_missing_owners_is_structured_and_main_runner_is_not_imported(tmp_path,monkeypatch,capsys):
    req=request(tmp_path); path=tmp_path/"request.json"; path.write_text(req.model_dump_json(),encoding="utf-8")
    monkeypatch.setitem(sys.modules,"run_workflow",None)
    assert workflow.main(["--request",str(path)])==3
    output=json.loads(capsys.readouterr().out)
    assert output["bubble"]=="Work-instruction workflow" and output["output_scope"]["publication"]=="complete"


def test_cli_invalid_request_has_no_fake_planning_envelope(tmp_path,capsys):
    path=tmp_path/"bad.json"; path.write_text('{"old_unknown_mode":true}',encoding="utf-8")
    assert workflow.main(["--request",str(path)])==2
    output=json.loads(capsys.readouterr().out)
    assert output["command_outcome"]=="invalid_input" and "output_scope" not in output


def test_cancelled_search_retains_owner_established_best_complete(tmp_path,owners):
    owners.changes["wi_sequence"]=lambda c,r:OwnerResponse(r.result.validated_replace(outcome="cancelled",search=r.result.search.validated_replace(termination="cancelled")))
    result=plan_instructions(request(tmp_path,"prepared_search"),services=owners.services)
    assert result.termination=="cancelled"
    assert result.best_candidate.completion=="complete_candidate"
    assert result.output_scope.search_quality=="best_complete_unproven"
    assert not any(c.owner_id=="wi_review" for c in owners.calls)


@pytest.mark.parametrize("approved",[True,False])
def test_resume_requires_original_owner_compatibility(tmp_path,owners,approved):
    def checkpoint(c,r):
        return OwnerResponse(r.result.validated_replace(outcome="budget_limited",checkpoint=CheckpointReference(kind="search",owner_id="wi_sequence",
            checkpoint=r.result.search.checkpoint.as_reference(),owner_validation=samples.ref("checkpoint-check"),context=c.context)))
    owners.changes["wi_sequence"]=checkpoint
    req=request(tmp_path,"prepared_search"); first=plan_instructions(req,services=owners.services)
    saved=next(s.result.checkpoint for s in first.stages if s.owner_id=="wi_sequence" and s.result)
    owners.changes.pop("wi_sequence")
    owners.changes["wi_sequence"] = lambda c, r: OwnerResponse(r.result.validated_replace(consumed_resume=c.resume))
    def validate(old,c):
        return old.validated_replace(context=c.context,owner_validation=samples.ref("resume-check")) if approved else None
    owners.bindings["wi_sequence"]=replace(owners.bindings["wi_sequence"],validate_resume=validate)
    result=plan_instructions(req,services=owners.services,continuation=Continuation(previous=first,resume=saved))
    assert result.output_scope.requested_completion==("complete" if approved else "blocked")
    assert any(c.resume is not None for c in owners.calls)==approved


def test_unaffected_reuse_requires_explicit_compatibility_and_current_rebinding(tmp_path,owners):
    questioning(owners); req=request(tmp_path); first=plan_instructions(req,services=owners.services)
    reuse_calls=[]
    def reuse(old,call):
        reuse_calls.append((old,call)); owners.current=call
        return owners.response(call,context_ready=True)
    owners.bindings["ops_context"]=replace(owners.bindings["ops_context"],approve_reuse=reuse)
    continuation=Continuation(previous=first,answers=[answer(first.information[0].question)])
    second=plan_instructions(req,services=owners.services,continuation=continuation)
    assert len(reuse_calls)==1
    stage=next(s for s in second.stages if s.owner_id=="ops_context")
    assert stage.outcome=="reused" and stage.result.context==second.context
    count=len(owners.calls)
    assert plan_instructions(req,services=owners.services,continuation=continuation)==second
    assert len(owners.calls)==count


def test_stale_reuse_is_rejected_even_with_owner_hook(tmp_path,owners):
    questioning(owners); req=request(tmp_path); first=plan_instructions(req,services=owners.services)
    owners.bindings["ops_context"]=replace(owners.bindings["ops_context"],approve_reuse=lambda old,c:OwnerResponse(old))
    result=plan_instructions(req,services=owners.services,continuation=Continuation(previous=first,answers=[answer(first.information[0].question)]))
    assert result.output_scope.requested_completion=="blocked"
    assert any(i.owner_id=="ops_context" and i.code=="owner_contract_or_runtime_failure" for i in result.issues)


def test_tampered_previous_result_is_not_a_valid_continuation(tmp_path,owners):
    questioning(owners); req=request(tmp_path); first=plan_instructions(req,services=owners.services)
    altered=first.validated_replace(evaluation=9)
    with pytest.raises(ValueError,match="committed record"):
        plan_instructions(req,services=owners.services,continuation=Continuation(previous=altered,answers=[answer(first.information[0].question)]))


def test_conflicting_answers_cannot_silently_select_one(tmp_path,owners):
    questioning(owners); req=request(tmp_path); first=plan_instructions(req,services=owners.services)
    a=answer(first.information[0].question)
    result=plan_instructions(req,services=owners.services,continuation=Continuation(previous=first,answers=[a,a.validated_replace(answer_id="answer-2",value=14.0)]))
    assert result.revision_count==0 and result.output_scope.requested_completion=="blocked"
    assert len(result.submitted_answers)==2


def test_answer_owner_cannot_defer_failed_planning_requirement_to_execution(tmp_path,owners):
    questioning(owners); req=request(tmp_path,requirements=[requirement("planning","failed")]); first=plan_instructions(req,services=owners.services)
    def validate(q,a,c):
        return AnswerDecision(owner_id="wi_execution",accepted=True,reason="Try to defer",evidence=[samples.ref("decision")],affected_owners=["wi_execution"],
            requirements=[requirement("execution","required").validated_replace(revision="2")])
    owners.bindings["wi_execution"]=replace(owners.bindings["wi_execution"],validate_answer=validate)
    result=plan_instructions(req,services=owners.services,continuation=Continuation(previous=first,answers=[answer(first.information[0].question)]))
    assert result.revision_count==0 and result.output_scope.requested_completion=="blocked"


def test_revision_limit_stops_reentry(tmp_path,owners):
    questioning(owners); req=request(tmp_path,max_revisions=0); first=plan_instructions(req,services=owners.services)
    result=plan_instructions(req,services=owners.services,continuation=Continuation(previous=first,answers=[answer(first.information[0].question)]))
    assert result.termination=="budget_limited" and result.revision_count==0


def test_unresolved_declared_settings_stop_dependent_owner(tmp_path,owners):
    req=request(tmp_path)
    settings=req.settings.validated_replace(consumers=[c.validated_replace(required_settings=["search.objective_policy"]) if c.consumer_id=="wi_execution" else c for c in req.settings.consumers])
    result=plan_instructions(req.validated_replace(settings=settings),services=owners.services)
    assert not any(c.owner_id=="wi_execution" for c in owners.calls)
    assert result.output_scope.requested_completion=="blocked"


def test_unknown_legacy_mapping_and_bare_validator_are_explicitly_rejected(tmp_path):
    req=request(tmp_path,"cad_bom")
    with pytest.raises(ValueError,match="bind the selected BOM"): plan_instructions({"parts":[]},req)
    with pytest.raises(ValueError,match="wi_execution"): plan_instructions(req,transition_validator=lambda *args:True)


@pytest.mark.parametrize("kind",["wrong_coverage","missing_asset_bytes","wrong_review"])
def test_cross_owner_stale_or_missing_output_evidence_blocks_publication_profile(tmp_path,owners,kind):
    if kind=="wrong_coverage":
        def change(c,r):
            coverage=r.result.coverage
            cr=coverage.request.validated_replace(candidate=samples.ref("different-candidate"))
            coverage=CoverageAssessment(request=cr,result=coverage.result.validated_replace(coverage_request=cr.as_reference()))
            return OwnerResponse(r.result.validated_replace(coverage=coverage))
        owners.changes["wi_review"]=change
    elif kind=="missing_asset_bytes":
        owners.changes["wi_illustrations"]=lambda c,r:OwnerResponse(r.result,{})
    else:
        def change(c,r):
            review=ReviewDecision(**samples.bound("review"),reviewer_id="engineer",scope="engineering",outcome="accepted",targets=[samples.ref("other-package")],evidence=[samples.ref("review")],explanation="Stale review")
            return OwnerResponse(r.result.validated_replace(reviews=[review]))
        owners.changes["wi_decisions"]=change
    result=plan_instructions(request(tmp_path,required_reviews=["engineering"] if kind=="wrong_review" else []),services=owners.services)
    assert result.output_scope.produced_profile=="diagnostic" and result.output_scope.requested_completion=="blocked"


def test_owner_runtime_failure_is_not_reported_as_successful_diagnostic_command(tmp_path,owners):
    def fail(c,r): raise RuntimeError("owner failed")
    owners.changes["wi_search_bridge"]=fail
    result=plan_instructions(request(tmp_path,profile="diagnostic"),services=owners.services)
    assert result.output_scope.command_outcome=="failed"
    assert result.output_scope.requested_completion=="blocked"


def test_no_publication_still_has_one_recorded_run_identity(tmp_path,owners):
    req=request(tmp_path,publish=False)
    result=plan_instructions(req,services=owners.services)
    assert result.output_scope.publication=="not_requested" and result.publication is None
    with pytest.raises(ValueError,match="explicit continuation"): plan_instructions(req,services=owners.services)


def test_source_revision_cannot_be_hidden_as_editorial_change(tmp_path,owners):
    req=request(tmp_path); first=plan_instructions(req,services=owners.services)
    changed=req.instruction.validated_replace(revision="2",attempt=1,parent_request=first.context.request,build_quantity=4)
    revised=req.validated_replace(revision="2",instruction=changed)
    with pytest.raises(ValueError,match="editorial"):
        plan_instructions(revised,services=owners.services,continuation=Continuation(previous=first,revised_request=revised,changed_owners=["wi_generate"],change_classification="editorial"))


def test_explicit_engineering_revision_invalidates_outputs_and_increases_attempt(tmp_path,owners):
    req=request(tmp_path); first=plan_instructions(req,services=owners.services)
    changed=req.instruction.validated_replace(revision="2",attempt=1,parent_request=first.context.request,build_quantity=4)
    revised=req.validated_replace(revision="2",instruction=changed)
    result=plan_instructions(revised,services=owners.services,continuation=Continuation(previous=first,revised_request=revised,changed_owners=["wi_cad_entry"]))
    assert result.output_scope.requested_completion=="complete"
    assert result.request.instruction.build_quantity==4 and result.revision_count==1
    assert "wi_generate" in result.invalidated_owners


def test_raw_parser_binding_and_prepared_bridge_use_identical_quantity_mapping(tmp_path,owners):
    req=request(tmp_path,"cad_bom")
    source=req.instruction.inputs.sources[0]
    prepared={"source_sha256":source.content_sha256,"rows":[dict(component_id="bolt",evidence_reference=f"sha256:{source.content_sha256}:row:2",
        measurements={"normalized":{"quantity":{"value":6,"unit":"piece"}}})]}
    basis=QuantityBasis(source_row_id="row:2",basis="run_total",evidence=samples.ref("basis"),explanation="Explicit run total")
    req=req.validated_replace(quantity_bases=[basis])
    seen=[]
    def parser(path):
        assert path.name==Path(source.location).name
        assert path.read_bytes()==Path(source.location).read_bytes()
        seen.append(path)
        return prepared
    owners.bindings["parse"]=workflow.bind_bom_parser(parser,implementation_revision="source-parser-test-1")
    result=plan_instructions(req,services=owners.services)
    handoff=next(s.result.bom for s in result.stages if s.owner_id=="parse")
    assert handoff==adapt_prepared_bom(prepared,source,(basis,))
    assert handoff.rows[0].quantity.value==6 and not seen[0].exists()


def test_explicit_revision_cannot_drop_prior_failed_requirement(tmp_path,owners):
    req=request(tmp_path,requirements=[requirement("planning","failed")])
    first=plan_instructions(req,services=owners.services)
    revised=req.validated_replace(revision="2",instruction=req.instruction.validated_replace(revision="2",attempt=1,parent_request=first.context.request),requirements=[])
    with pytest.raises(ValueError,match="retain previously established requirements"):
        plan_instructions(revised,services=owners.services,continuation=Continuation(previous=first,revised_request=revised,changed_owners=["wi_execution"]))


def test_context_content_payload_is_immutable_canonical_owner_data():
    payload=workflow.OwnerPayload(record_id="facts",revision="1",owner_schema="owner-facts/1",data_json='{"value":1}',evidence=[samples.ref("fact")])
    assert workflow.OwnerPayload.model_validate_json(payload.model_dump_json())==payload
    with pytest.raises(ValidationError): payload.data_json='{"value":2}'
    with pytest.raises(ValidationError): payload.validated_replace(data_json='{"value": 1}')


def test_exported_workflow_schemas_and_examples_match_implemented_contracts():
    root=Path(workflow.__file__).resolve().parents[1]
    index=json.loads((root/"docs/WORK_INSTRUCTION_WORKFLOW_INDEX.json").read_text(encoding="utf-8"))
    assert index["name"]=="Work-instruction workflow"
    for item in index["schemas"]:
        assert json.loads((root/item["path"]).read_text(encoding="utf-8"))==getattr(workflow,item["class_name"]).model_json_schema()
    for item in index["examples"]:
        getattr(workflow,item["class_name"]).model_validate_json((root/item["path"]).read_bytes())
