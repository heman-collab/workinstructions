"""Coordinator acceptance with source/engineering owner doubles, no CAD kernel."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from types import MappingProxyType
from typing import get_args
from uuid import uuid4

import pytest
from pydantic import ValidationError

import test_wi_complete_contracts as samples
import test_wi_workflow as workflow_tests
from work_instruction import cad_entry as cad
from work_instruction import plan
from work_instruction.assembly_contracts import AssemblyModel, InformationRequest, SearchCheckpoint, SearchResult
from work_instruction.planning_settings import ConsumerId, resolve_settings
from run_records import RunManifest, RunStore, CheckpointReference


def config(*targets, **changes):
    return cad.CadConfiguration(record_id="cad-config",revision="1",stages=cad.stage_scope(*(targets or ("search",))),
        policy_references=[samples.ref("cad-policy")],runtime_versions=[dict(component="interpreter",version="test-interpreter-1"),
        dict(component="kernel",version="test-kernel-1")],interpretation_schema="test-observations/1").validated_replace(**changes)


def payload(identity, schema="test-owner-data/1", data=None):
    return plan.OwnerPayload(record_id=identity,revision="1",owner_schema=schema,
        data_json=cad.canonical_json_bytes(data or {"scope":"Explicit owner test evidence"}).decode(),evidence=[samples.ref("owner-report")])


def report(response):
    return cad.CadReport.model_validate_json(next(p.data_json for p in response.result.payloads if p.owner_schema==cad.VERSION))


class LeafOwners:
    def __init__(self, monkeypatch, request, configuration):
        self.request=request
        self.config=configuration
        self.current=None
        self.calls=[]
        self.changes={}
        self.handles={name:object() for name in ("base","motor")}
        monkeypatch.setattr(samples,"context",lambda:self.current.context)
        monkeypatch.setattr(samples,"model",self.model)
        self.bindings={owner:cad.CadOwnerBinding("test-owner-1",self.run,runtime_versions=configuration.runtime_versions)
            for owner in cad.OWNER_NAMES if owner not in {"wi_cad_entry","plan_contract"}}

    @property
    def services(self): return cad.CadServices(self.bindings)

    def model(self):
        c=self.current
        return AssemblyModel(**samples.bound("scene"),inputs=dict(sources=self.request.instruction.inputs.sources,bom_rows=c.bom.rows,
            occurrences=[dict(occurrence_id=o,definition_id=o,source_id="cad",geometry_reference=f"solid:{o}",placement=samples.pose(o)) for o in ("base","motor")]),
            frames=[dict(frame_id="world"),*[dict(frame_id=o,parent_frame_id="world",placement=samples.pose(o)) for o in ("base","motor")]],
            groups=[dict(group_id="unit",occurrence_ids=["base","motor"],rigidity="declared_rigid")],
            joints=[dict(joint_id="J1",occurrence_ids=["base","motor"],connection_evidence=[samples.ref("connection")],specification=samples.ref("joint-spec"))])

    def response(self,c,**products):
        return cad.CadOwnerResponse(cad.CadOwnerResult(record_id=f"owner:{c.record_id}",revision="1",
            stage_id=c.stage_id,owner_id=c.owner_id,call=c.as_reference(),context=c.context,outcome="succeeded",**products))

    def run(self,invocation):
        c=self.current=invocation.call
        self.calls.append(invocation)
        response=self.base(c)
        change=self.changes.get(c.stage_id)
        return change(invocation,response) if change else response

    def base(self,c):
        if c.stage_id=="interpretation":
            return self.response(c,interpretation=payload("interpretation",self.config.interpretation_schema))
        if c.stage_id=="scene":
            binding=next(s for s in c.context.sources if s.source_id=="cad")
            geometry=[cad.GeometryBinding(resource_id=o,source=binding,geometry_reference=f"solid:{o}",kernel_version="test-kernel-1",
                owner_validation=samples.ref(f"geometry-check-{o}")) for o in ("base","motor")]
            return cad.CadOwnerResponse(self.response(c,scene=self.model(),geometry=geometry).result,self.handles)
        if c.stage_id in {"catalogue_proposal","catalogue"}:
            return self.response(c,catalogue=samples.catalogue())
        if c.stage_id=="state":
            cat=next(d.catalogue for d in c.dependencies if d.catalogue)
            return self.response(c,state=samples.state(cat))
        if c.stage_id=="search":
            cat=next(d.catalogue for d in c.dependencies if d.catalogue)
            state=next(d.state for d in c.dependencies if d.state)
            candidate=samples.candidate(cat)
            steps=list(candidate.steps); steps[0]=steps[0].validated_replace(before_state=state.as_reference())
            candidate=candidate.validated_replace(initial_state=state.as_reference(),steps=steps)
            bundles=[]
            for i,step in enumerate(candidate.steps):
                bundle=samples.validation_bundle()
                request=bundle.request.validated_replace(record_id=f"request-{i}",action=step.action,before_state=step.before_state,proposed_state=step.after_state)
                bundles.append(bundle.validated_replace(record_id=f"validation-{i}",request=request,
                    receipts=[r.validated_replace(record_id=f"receipt-{i}",validation_request=request.as_reference()) for r in bundle.receipts]))
            candidate=candidate.validated_replace(steps=[s.validated_replace(validation=b.as_reference()) for s,b in zip(candidate.steps,bundles)])
            checkpoint=SearchCheckpoint(**samples.bound("search-checkpoint"),catalogue=cat.as_reference(),initial_state=state.as_reference(),
                objective_policy=samples.ref("objective"),engine_revision="test-search",frontier=[],incumbent=candidate,
                explored=3,unresolved_branch_ids=[],unassessed_branch_count=1)
            search=SearchResult(**samples.bound("search"),checkpoint=checkpoint,quality="best_complete_unproven",termination="found_candidate")
            return self.response(c,search=search,candidate=candidate,validation_bundles=bundles)
        return self.response(c,payloads=[payload(f"facts:{c.record_id}")])


class Case:
    def __init__(self,tmp_path,monkeypatch,configuration=None,*,evidence=(),requirements=()):
        self.config=configuration or config()
        self.request=workflow_tests.request(tmp_path,"cad_bom",profile="diagnostic",publish=False)
        self.request=self.request.validated_replace(instruction=self.request.instruction.validated_replace(run_id=f"cad-{uuid4().hex}"),
            evidence=(self.config.as_reference(),*evidence),requirements=requirements,
            settings=self.request.settings.validated_replace(consumers=[dict(consumer_id=c) for c in get_args(ConsumerId)]))
        self.settings=resolve_settings(self.request.settings)
        self.context=plan._context(self.request,self.settings)
        self.leaves=LeafOwners(monkeypatch,self.request,self.config)
        self.coordinator=cad.AssemblyPlanningCoordinator(self.config,self.leaves.services)
        self.sources={s.source_id:Path(s.location).read_bytes() for s in self.request.instruction.inputs.sources}
        source=self.request.instruction.inputs.sources[0]
        bom=plan.adapt_prepared_bom({"source_sha256":source.content_sha256,"rows":[]},source)
        self.bom_result=plan.OwnerResult(record_id="prepared-bom",revision="1",owner_id="parse",operation="prepare_bom",
            call=samples.ref("parse-call"),context=self.context,outcome="succeeded",bom=bom)
        self.shared=tuple(plan.OwnerResult(record_id=f"context:{o}",revision="1",owner_id=o,operation="early_context",call=samples.ref(o),
            context=self.context,outcome="succeeded",context_ready=True,payloads=[payload(o)]) for o in plan.CONTEXT_OWNERS)
        self.store=RunStore(self.request.instruction.output.destination)
        self.store.create_run(RunManifest(run_id=self.request.instruction.run_id,invocation_id=uuid4().hex,created_at=datetime.now(timezone.utc),
            context=self.context,effective_settings=plan.record_reference(self.settings,"effective-settings",self.settings.schema_version),
            code_revision="test",schema_versions=[dict(component="cad",version=cad.VERSION)],runtime_versions=self.config.runtime_versions,
            input_paths=[s.location for s in self.request.instruction.inputs.sources],requested_profile="diagnostic"))
        self.count=0
        self.caches=()

    def invocation(self,phase="prepare",previous=None,control=None,resume=None):
        self.count+=1
        call=plan.StageCall(record_id=f"parent-call-{self.count}",revision="1",instruction=self.request.instruction,context=self.context,
            settings=self.settings,owner_id="wi_cad_entry",operation=phase,dependencies=(self.bom_result,*self.shared,*((previous.result,) if previous else ())),
            requirements=self.request.requirements,resume=resume)
        return plan.Invocation(call,MappingProxyType(self.sources),control or plan.RunControl())

    def run(self,phase="prepare",previous=None,**kwargs):
        # Refresh bindings after a test installs a particular owner behavior.
        self.coordinator.services=cad.CadServices(self.leaves.bindings,self.caches)
        return self.coordinator.run(self.invocation(phase,previous,**kwargs))


def test_full_preparation_then_planning_preserves_owner_order_and_evidence(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch)
    prepared=case.run()
    assert prepared.result.outcome=="succeeded",report(prepared).findings
    result=case.run("plan",prepared)
    assert result.result.outcome=="succeeded",report(result).findings
    assert result.result.search.quality=="best_complete_unproven"
    assert result.result.candidate.completion=="complete_candidate"
    calls=[x.call.stage_id for x in case.leaves.calls]
    assert calls.index("catalogue_proposal")<calls.index("base_requirements")<calls.index("prerequisites")<calls.index("catalogue")
    assert calls.index("state")<calls.index("search_request")<calls.index("search")
    assert calls.count("scene")==1
    assert len(result.result.validation_bundles)==3
    assert all(x.call.settings.fingerprint()==case.settings.fingerprint() for x in case.leaves.calls)
    journal=case.store.read_report(case.request.instruction.run_id)
    assert not any(e.event.kind=="run_outcome" for e in journal.events)
    assert all(s.bubble_name==cad.OWNER_NAMES[cad.STAGES[s.stage_id].owner] for s in report(result).stages)
    assert result.result.recipe is None and result.result.coverage is None


def test_real_workflow_uses_cad_delegate_and_retains_coverage_rendering_ownership(tmp_path,monkeypatch):
    cfg=config()
    req=workflow_tests.request(tmp_path,"cad_bom")
    req=req.validated_replace(evidence=[cfg.as_reference()],settings=req.settings.validated_replace(consumers=[dict(consumer_id=c) for c in get_args(ConsumerId)]))
    parents=workflow_tests.Owners(monkeypatch)
    leaves=LeafOwners(monkeypatch,req,cfg)
    coordinator=cad.AssemblyPlanningCoordinator(cfg,leaves.services)
    parents.bindings["wi_cad_entry"]=coordinator.bind()
    result=plan.plan_instructions(req,services=parents.services)
    assert result.output_scope.requested_completion=="complete",'\n'.join(i.message for i in result.issues)
    assert result.output_scope.release_authorized is False
    assert any(c.owner_id=="wi_review" for c in parents.calls)
    assert any(c.owner_id=="wi_generate" for c in parents.calls)
    assert result.output_scope.publication=="complete"


def test_absent_scene_owner_blocks_dependent_stages_without_fabricated_scene(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("connections"))
    del case.leaves.bindings["wi_scene"]
    response=case.run()
    assert response.result.outcome=="needs_information"
    assert not any(x.call.stage_id=="connections" for x in case.leaves.calls)
    assert any(i.code=="owner_unavailable" for i in report(response).findings)


def test_scoped_scene_preparation_does_not_dispatch_unrequested_physics(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("scene"))
    response=case.run()
    assert response.result.outcome=="succeeded"
    assert [x.call.stage_id for x in case.leaves.calls]==["interpretation","scene"]
    assert response.result.candidate is None


@pytest.mark.parametrize("change",[
    {"stages":["search"]},{"stages":["scene","interpretation","unknown"]},
    {"max_owner_calls":True},{"schema_version":"assembly-planning-coordinator/2"},
    {"runtime_versions":[dict(component="interpreter",version="1")]},
])
def test_incompatible_scope_and_unknown_configuration_are_rejected(change):
    with pytest.raises(ValidationError): config().validated_replace(**change)


@pytest.mark.parametrize("kind",["source","configuration","settings","runtime"])
def test_preflight_rejects_stale_inputs_before_domain_dispatch(tmp_path,monkeypatch,kind):
    case=Case(tmp_path,monkeypatch,config("scene")); invocation=case.invocation()
    if kind=="source":
        invocation=replace(invocation,source_bytes={**invocation.source_bytes,"cad":b"changed"})
    elif kind=="configuration":
        invocation=replace(invocation,call=invocation.call.validated_replace(context=case.context.validated_replace(dependencies=[])))
    elif kind=="settings":
        settings=[s.validated_replace(snapshot_sha256="f"*64) for s in case.context.settings]
        invocation=replace(invocation,call=invocation.call.validated_replace(context=case.context.validated_replace(settings=settings)))
    else:
        case.leaves.bindings["wi_scene"]=replace(case.leaves.bindings["wi_scene"],runtime_versions=())
        case.coordinator.services=case.leaves.services
    if kind in {"configuration","settings"}:
        with pytest.raises(ValueError): case.coordinator.run(invocation)
    else:
        result=case.coordinator.run(invocation)
        assert result.result.outcome=="needs_information"
    assert not case.leaves.calls


@pytest.mark.parametrize("kind",["missing_handle","wrong_kernel","wrong_call","missing_occurrence","wrong_product"])
def test_scene_handoffs_cannot_hide_missing_or_stale_geometry(tmp_path,monkeypatch,kind):
    case=Case(tmp_path,monkeypatch,config("scene"))
    def change(inv,response):
        r=response.result
        if kind=="missing_handle": return cad.CadOwnerResponse(r,{})
        if kind=="wrong_kernel": return cad.CadOwnerResponse(r.validated_replace(geometry=[g.validated_replace(kernel_version="stale") for g in r.geometry]),response.geometry)
        if kind=="wrong_call": return cad.CadOwnerResponse(r.validated_replace(call=samples.ref("stale")),response.geometry)
        if kind=="missing_occurrence": return cad.CadOwnerResponse(r.validated_replace(geometry=r.geometry[:1]),{"base":response.geometry["base"]})
        return cad.CadOwnerResponse(r.validated_replace(catalogue=samples.catalogue()),response.geometry)
    case.leaves.changes["scene"]=change
    result=case.run()
    assert result.result.outcome=="failed"
    assert any(i.code=="owner_contract_or_runtime_failure" for i in report(result).findings)


def test_independent_analysis_can_run_when_base_selection_is_blocked(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("base","independent"))
    case.leaves.changes["base"]=lambda inv,r:cad.CadOwnerResponse(r.result.validated_replace(outcome="needs_information"))
    response=case.run()
    independent=next(s for s in report(response).stages if s.stage_id=="independent")
    assert independent.outcome=="succeeded" and response.result.outcome=="needs_information"


def test_context_boundary_pauses_and_accepts_current_owner_refresh(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("base"))
    def boundary(inv,response):
        if not any(c.operation=="state_context" for c in inv.call.shared_context):
            return cad.CadOwnerResponse(response.result.validated_replace(outcome="needs_information",
                context_needs=[dict(owner_id="handling_context",reason="Canonical support targets are available",dependencies=[inv.call.dependencies[0].as_reference()])]))
        return response
    case.leaves.changes["base"]=boundary
    first=case.run()
    assert first.result.context_needs and first.result.outcome=="needs_information"
    case.shared=tuple(c.validated_replace(record_id=c.record_id+":updated",operation="state_context") if c.owner_id=="handling_context" else c for c in case.shared)
    second=case.run(previous=first)
    assert second.result.outcome=="succeeded",report(second).findings
    assert case.leaves.calls[-1].call.shared_context==case.shared


@pytest.mark.parametrize("stop",["cancel","time","calls"])
def test_cad_limits_stop_further_dispatch(tmp_path,monkeypatch,stop):
    case=Case(tmp_path,monkeypatch,config("connections",max_owner_calls=1 if stop=="calls" else 64))
    control=plan.RunControl(cancelled=lambda:stop=="cancel",clock=lambda:10,deadline=1 if stop=="time" else None)
    result=case.run(control=control)
    assert result.result.outcome==("cancelled" if stop=="cancel" else "budget_limited")
    assert len(case.leaves.calls)==(1 if stop=="calls" else 0)


@pytest.mark.parametrize("outcome",["cancelled","budget_limited"])
def test_stopped_search_retains_best_complete_and_quality(tmp_path,monkeypatch,outcome):
    case=Case(tmp_path,monkeypatch)
    prepared=case.run()
    case.leaves.changes["search"]=lambda inv,r:cad.CadOwnerResponse(r.result.validated_replace(outcome=outcome,search=r.result.search.validated_replace(termination=outcome)))
    result=case.run("plan",prepared)
    assert result.result.outcome==outcome and result.result.candidate.completion=="complete_candidate"
    assert result.result.search.quality=="best_complete_unproven"


def test_diagnostic_proposals_cannot_be_promoted_to_accepted_candidates(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("diagnostic_proposal"))
    case.leaves.changes["diagnostic_proposal"]=lambda inv,r:cad.CadOwnerResponse(r.result.validated_replace(candidate=samples.candidate()))
    prepared=case.run(); response=case.run("plan",prepared)
    assert response.result.outcome=="failed" and response.result.candidate is None


def test_prepared_geometry_is_restored_by_scene_owner_after_runtime_restart(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch)
    prepared=case.run()
    case.coordinator=cad.AssemblyPlanningCoordinator(case.config,case.leaves.services)
    response=case.run("plan",prepared)
    assert response.result.outcome=="succeeded",report(response).findings
    assert any(x.call.operation=="restore_geometry" for x in case.leaves.calls)


def test_prepared_record_tampering_is_rejected_against_journal(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("scene")); first=case.run()
    saved=report(first); stages=list(saved.stages)
    stages[0]=stages[0].validated_replace(result=stages[0].result.validated_replace(record_id="fabricated"))
    saved=saved.validated_replace(stages=stages)
    replacement=first.result.payloads[0].validated_replace(data_json=cad.canonical_json_bytes(saved.model_dump(mode="json")).decode())
    tampered=plan.OwnerResponse(first.result.validated_replace(payloads=(replacement,*first.result.payloads[1:])))
    with pytest.raises(ValueError,match="not recorded"): case.run("plan",tampered)


def cache_for(case):
    result=case.run()
    key=report(result).interpretation_key
    data=payload("cached-observations",case.config.interpretation_schema)
    return cad.InterpretationCache(record_id="interpretation-cache",revision="1",key=key,payload=data,
        payload_sha256=data.fingerprint(),producer_validation=samples.ref("producer-check"))


def test_cache_reuse_requires_exact_key_and_original_owner_validation(tmp_path,monkeypatch):
    cfg=config("scene",cache_policy="require_current")
    source=Case(tmp_path,monkeypatch,cfg); saved=cache_for(source)
    case=Case(tmp_path,monkeypatch,cfg,evidence=[saved.as_reference()])
    case.caches=(saved,)
    approved=[]
    def validate(cache,call):
        approved.append((cache,call))
        return cad.CacheVerdict(accepted=True,reason="Original interpreter checked the complete key and cached schema",owner_validation=samples.ref("cache-check"))
    case.leaves.bindings["module_61"]=replace(case.leaves.bindings["module_61"],validate_cache=validate)
    result=case.run()
    assert result.result.outcome=="succeeded",report(result).findings
    assert report(result).stages[0].outcome=="reused"
    assert [i.call.stage_id for i in case.leaves.calls]==["scene"] and len(approved)==1
    assert report(result).cache==saved


@pytest.mark.parametrize("field",["source","format","interpreter","kernel","configuration","policy","settings","schema"])
def test_required_cache_rejects_every_output_affecting_binding_change(tmp_path,monkeypatch,field):
    cfg=config("scene",cache_policy="require_current")
    source=Case(tmp_path,monkeypatch,cfg); saved=cache_for(source); key=saved.key
    updates={
        "source":dict(sources=[s.validated_replace(content_sha256="f"*64) for s in key.sources]),
        "format":dict(source_formats=["stp"]),
        "interpreter":dict(interpreter_implementation="other-interpreter"),
        "kernel":dict(runtime_versions=[v.validated_replace(version="other-kernel") if v.component=="kernel" else v for v in key.runtime_versions]),
        "configuration":dict(configuration=samples.ref("other-configuration")),
        "policy":dict(policy_references=[samples.ref("other-policy")]),
        "settings":dict(relevant_settings_sha256="f"*64),
        "schema":dict(interpretation_schema="other-schema/1"),
    }[field]
    key=key.validated_replace(**updates)
    data=saved.payload.validated_replace(owner_schema=key.interpretation_schema)
    saved=saved.validated_replace(key=key,payload=data,payload_sha256=data.fingerprint())
    case=Case(tmp_path,monkeypatch,cfg,evidence=[saved.as_reference()]); case.caches=(saved,)
    def unexpected(*args): raise AssertionError("Mismatched cache must not reach semantic approval")
    case.leaves.bindings["module_61"]=replace(case.leaves.bindings["module_61"],validate_cache=unexpected)
    result=case.run()
    assert result.result.outcome=="needs_information"
    assert not case.leaves.calls
    assert any(i.code=="cache_incompatible" for i in report(result).findings)


def test_cache_digest_mismatch_is_rejected_on_deserialization(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("scene"))
    saved=cache_for(case)
    with pytest.raises(ValidationError): saved.validated_replace(payload_sha256="0"*64)


def test_prefer_current_cache_policy_explicitly_recomputes_when_unvalidated(tmp_path,monkeypatch):
    cfg=config("scene",cache_policy="prefer_current")
    source=Case(tmp_path,monkeypatch,cfg); saved=cache_for(source)
    case=Case(tmp_path,monkeypatch,cfg,evidence=[saved.as_reference()]); case.caches=(saved,)
    result=case.run()
    assert result.result.outcome=="succeeded"
    assert any(i.call.stage_id=="interpretation" for i in case.leaves.calls)
    assert any(i.code=="cache_not_reused" and not i.blocking for i in report(result).findings)


def test_unattributed_cache_is_not_silently_injected_into_the_request(tmp_path,monkeypatch):
    cfg=config("scene",cache_policy="require_current")
    source=Case(tmp_path,monkeypatch,cfg); saved=cache_for(source)
    case=Case(tmp_path,monkeypatch,cfg); case.caches=(saved,)
    case.leaves.bindings["module_61"]=replace(case.leaves.bindings["module_61"],validate_cache=lambda *args:cad.CacheVerdict(accepted=True,reason="Checked",owner_validation=samples.ref("check")))
    response=case.run()
    assert response.result.outcome=="failed" and not case.leaves.calls


def test_leaf_question_and_answer_keep_the_original_owner(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("base"))
    def ask(inv,response):
        c=inv.call
        q=InformationRequest(question_id="support-question",revision="1",request=c.context.request,source_bindings=c.context.sources,
            requesting_owner="wi_base",stage="base",affected=[dict(kind="occurrence",object_id="base")],question="Supply support capacity",
            expected_type="number",expected_unit="N",acceptance_basis="Source-backed fixture specification",blocking_scope="base planning")
        return cad.CadOwnerResponse(response.result.validated_replace(outcome="needs_information",questions=[q]))
    case.leaves.changes["base"]=ask
    response=case.run(); question=response.result.questions[0]
    assert question.requesting_owner=="wi_base"
    answer=workflow_tests.answer(question,unit="N")
    seen=[]
    def validate(q,a,context):
        seen.append((q,a,context))
        return cad.CadAnswerDecision(record_id="answer-decision",revision="1",owner_id="wi_base",accepted=True,
            reason="Owner checked specification",evidence=[samples.ref("evidence")],affected_stages=["base"])
    case.leaves.bindings["wi_base"]=replace(case.leaves.bindings["wi_base"],validate_answer=validate)
    case.coordinator.services=case.leaves.services
    verdict=case.coordinator.validate_answer(question,answer,case.context)
    assert verdict.owner_id=="wi_base" and verdict.affected_owners==("wi_cad_entry",)
    assert seen[0][0]==question
    with pytest.raises(ValueError): case.coordinator.validate_answer(question,answer.validated_replace(question_revision="old"),case.context)


@pytest.mark.parametrize("phase",["planning","both","unresolved","execution"])
def test_requirement_phase_is_preserved_without_deciding_instruction_profile(tmp_path,monkeypatch,phase):
    required=workflow_tests.requirement(phase,"required").validated_replace(owner_id="wi_base",due_stage="base")
    case=Case(tmp_path,monkeypatch,config("base"),requirements=[required])
    result=case.run(); saved=report(result)
    assert result.result.outcome==("succeeded" if phase=="execution" else "needs_information")
    assert ("torque" in saved.open_execution_requirements)==(phase in {"execution","both"})
    assert ("torque" in saved.unresolved_planning_requirements)==(phase!="execution")
    assert result.result.requirements==(required,) and result.result.coverage is None


def test_future_planning_obligations_do_not_deadlock_early_scene_preparation(tmp_path,monkeypatch):
    required=workflow_tests.requirement("planning","required")
    case=Case(tmp_path,monkeypatch,config("scene"),requirements=[required])
    result=case.run()
    assert result.result.outcome=="succeeded"
    assert report(result).unresolved_planning_requirements==("torque",)


def test_owner_cannot_reclassify_failed_planning_requirement_during_same_request(tmp_path,monkeypatch):
    required=workflow_tests.requirement("planning","failed").validated_replace(owner_id="wi_base",due_stage="base")
    case=Case(tmp_path,monkeypatch,config("base"),requirements=[required])
    case.leaves.changes["base"]=lambda inv,r:cad.CadOwnerResponse(r.result.validated_replace(requirements=[required.validated_replace(required_for="execution",revision="2")]))
    result=case.run()
    assert result.result.outcome=="failed"
    assert result.result.requirements==(required,)


def test_source_interpreter_bridge_uses_verified_snapshot_and_retains_upstream_payload(tmp_path,monkeypatch):
    cfg=config("scene")
    case=Case(tmp_path,monkeypatch,cfg)
    sources=[s.validated_replace(declared_format="step") if s.source_id=="cad" else s for s in case.request.instruction.inputs.sources]
    # Only the instruction format metadata changes; create a matching journal.
    req=case.request.validated_replace(instruction=case.request.instruction.validated_replace(inputs=case.request.instruction.inputs.validated_replace(sources=sources)))
    case.request=req; case.context=plan._context(req,case.settings)
    case.bom_result=case.bom_result.validated_replace(context=case.context)
    case.shared=tuple(r.validated_replace(context=case.context) for r in case.shared)
    case.leaves.request=req
    case.store=RunStore(tmp_path/"source-bridge-journal")
    # Bind the instruction's actual journal destination before fingerprinting.
    req=req.validated_replace(instruction=req.instruction.validated_replace(output=req.instruction.output.validated_replace(destination=str(case.store.root))))
    case.request=req; case.context=plan._context(req,case.settings); case.leaves.request=req
    case.bom_result=case.bom_result.validated_replace(context=case.context); case.shared=tuple(r.validated_replace(context=case.context) for r in case.shared)
    case.store.create_run(RunManifest(run_id=req.instruction.run_id,invocation_id=uuid4().hex,created_at=datetime.now(timezone.utc),context=case.context,
        effective_settings=plan.record_reference(case.settings,"effective-settings",case.settings.schema_version),code_revision="test",
        schema_versions=[dict(component="cad",version=cad.VERSION)],runtime_versions=cfg.runtime_versions,input_paths=[s.location for s in sources],requested_profile="diagnostic"))
    seen=[]
    def parser(path):
        seen.append(path)
        assert path.suffix==".step" and path.read_bytes()==case.sources["cad"]
        return {"schema_version":cfg.interpretation_schema,"source":{"sha256":hashlib.sha256(path.read_bytes()).hexdigest()},"native_evidence":{"retained":True}}
    case.leaves.bindings["module_61"]=cad.bind_interpreter(parser,implementation_revision="test-parser-1",runtime_versions=cfg.runtime_versions)
    response=case.run()
    assert response.result.outcome=="succeeded",report(response).findings
    interpretation=report(response).stages[0].result.interpretation
    assert json.loads(interpretation.data_json)["observations"][0]["observation"]["native_evidence"]=={"retained":True}
    assert not seen[0].exists()


@pytest.mark.parametrize("approve",[True,False])
def test_search_resume_passes_adapter_and_owner_current_prepared_checks(tmp_path,monkeypatch,approve):
    case=Case(tmp_path,monkeypatch)
    prepared=case.run()
    def stop(inv,r):
        search=r.result.search.validated_replace(termination="budget_limited")
        reference=CheckpointReference(kind="search",owner_id="wi_sequence",checkpoint=search.checkpoint.as_reference(),
            owner_validation=samples.ref("checkpoint-check"),context=inv.call.context)
        return cad.CadOwnerResponse(r.result.validated_replace(outcome="budget_limited",search=search,checkpoint=reference))
    case.leaves.changes["search"]=stop
    stopped=case.run("plan",prepared); checkpoint=stopped.result.checkpoint
    case.leaves.changes.pop("search")
    def confirm_consumption(inv,response):
        receipt=cad.CadResumeReceipt(record_id="search-resume-receipt",revision="1",
            checkpoint=inv.call.resume,status="consumed",reason="Search owner restored its approved checkpoint",
            evidence=[samples.ref("checkpoint-restoration")])
        return cad.CadOwnerResponse(response.result.validated_replace(resume_receipt=receipt))
    case.leaves.changes["search"]=confirm_consumption
    validations=[]
    def validate(saved,call):
        validations.append((call.stage_id,call.operation,bool(call.dependencies)))
        if not approve and call.stage_id=="search_request": return None
        return saved.validated_replace(context=call.context,owner_validation=samples.ref("resume-validation"))
    for owner in ("wi_search_bridge","wi_sequence"):
        case.leaves.bindings[owner]=replace(case.leaves.bindings[owner],validate_resume=validate)
    case.coordinator.services=case.leaves.services
    parent=case.invocation(resume=checkpoint)
    if not approve:
        with pytest.raises(ValueError,match="rejected"): case.coordinator.validate_resume(checkpoint,parent.call)
        return
    checked=case.coordinator.validate_resume(checkpoint,parent.call)
    preparation=case.coordinator.run(replace(parent,call=parent.call.validated_replace(resume=checked)))
    result=case.run("plan",preparation)
    assert result.result.outcome=="succeeded",report(result).findings
    assert report(result).resume_consumed is True
    assert ("search_request","plan",True) in validations
    assert ("search","plan",True) in validations
    assert all(c.call.resume.checkpoint==checkpoint.checkpoint for c in case.leaves.calls if c.call.resume)


def test_resume_is_blocked_without_original_owner_validator(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("scene"))
    checkpoint=CheckpointReference(kind="search",owner_id="wi_sequence",checkpoint=samples.ref("checkpoint"),
        owner_validation=samples.ref("old-check"),context=case.context)
    with pytest.raises(ValueError,match="outside"): case.coordinator.validate_resume(checkpoint,case.invocation().call)


def test_context_reentry_reuses_only_explicitly_owner_approved_results(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("base"))
    seen=[]
    def boundary(inv,r):
        if not seen:
            seen.append(True)
            return cad.CadOwnerResponse(r.result.validated_replace(outcome="needs_information",context_needs=[
                dict(owner_id="handling_context",reason="Resolve the canonical support target",dependencies=[])]))
        return r
    case.leaves.changes["base"]=boundary
    first=case.run(); initial=len([i for i in case.leaves.calls if i.call.stage_id=="interpretation"])
    reused=[]
    def reuse(old,call):
        reused.append(call)
        return cad.CadOwnerResponse(old.validated_replace(record_id=f"reuse:{call.record_id}",call=call.as_reference()))
    case.leaves.bindings["module_61"]=replace(case.leaves.bindings["module_61"],approve_reuse=reuse)
    second=case.run(previous=first)
    assert second.result.outcome=="succeeded"
    assert reused and len([i for i in case.leaves.calls if i.call.stage_id=="interpretation"])==initial
    assert report(second).stages[0].outcome=="reused"


def test_owner_approval_cannot_reuse_an_old_call_binding(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("scene"))
    first=case.run()
    case.leaves.bindings["module_61"]=replace(case.leaves.bindings["module_61"],approve_reuse=lambda old,call:cad.CadOwnerResponse(old))
    second=case.run(previous=first)
    assert second.result.outcome=="failed"


def test_runtime_clear_requires_verified_scene_restoration(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch)
    prepared=case.run(); case.coordinator.clear_geometry()
    def wrong(inv,r):
        if inv.call.operation=="restore_geometry":
            return cad.CadOwnerResponse(r.result.validated_replace(scene=r.result.scene.validated_replace(revision="different")),r.geometry)
        return r
    case.leaves.changes["scene"]=wrong
    response=case.run("plan",prepared)
    assert response.result.outcome=="failed" and response.result.candidate is None


def test_binding_captures_its_configuration_and_service_registration(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("scene"))
    binding=case.coordinator.bind()
    case.coordinator.services=cad.CadServices()
    response=binding.run(case.invocation())
    assert response.result.outcome=="succeeded"
    assert report(response).configuration_document==case.config
    assert all(i.call.instruction==case.request.instruction for i in case.leaves.calls)


def test_cad_schemas_and_examples_match_the_implemented_contracts():
    root=Path(cad.__file__).resolve().parents[1]
    index=json.loads((root/"docs/ASSEMBLY_PLANNING_COORDINATOR_INDEX.json").read_text(encoding="utf-8"))
    assert index["name"]=="Assembly planning coordinator"
    for item in index["schemas"]:
        assert json.loads((root/item["path"]).read_text(encoding="utf-8"))==getattr(cad,item["class_name"]).model_json_schema()
    for item in index["examples"]:
        getattr(cad,item["class_name"]).model_validate_json((root/item["path"]).read_bytes())


def test_parent_routes_native_question_answer_and_reenters_revised_cad_request(tmp_path,monkeypatch):
    cfg=config()
    req=workflow_tests.request(tmp_path,"cad_bom",publish=False)
    req=req.validated_replace(evidence=[cfg.as_reference()],settings=req.settings.validated_replace(consumers=[dict(consumer_id=c) for c in get_args(ConsumerId)]))
    parents=workflow_tests.Owners(monkeypatch)
    leaves=LeafOwners(monkeypatch,req,cfg)
    def ask(inv,r):
        c=inv.call
        if c.declarations: return r
        question=InformationRequest(question_id="support-question",revision=c.instruction.revision,request=c.context.request,source_bindings=c.context.sources,
            requesting_owner="wi_base",stage="base",affected=[dict(kind="occurrence",object_id="base")],question="Supply support capacity",
            expected_type="number",expected_unit="N",acceptance_basis="Source-backed fixture data",blocking_scope="base planning")
        return cad.CadOwnerResponse(r.result.validated_replace(outcome="needs_information",questions=[question]))
    leaves.changes["base"]=ask
    leaves.bindings["wi_base"]=replace(leaves.bindings["wi_base"],validate_answer=lambda q,a,c:cad.CadAnswerDecision(
        record_id="support-answer-verdict",revision="1",owner_id="wi_base",accepted=True,reason="Owner-checked supplied specification",
        evidence=[samples.ref("specification-check")],affected_stages=["base"]))
    parents.bindings["wi_cad_entry"]=cad.AssemblyPlanningCoordinator(cfg,leaves.services).bind()
    first=plan.plan_instructions(req,services=parents.services)
    question=next(e.question for e in first.information if e.state=="open")
    answer=workflow_tests.answer(question,unit="N")
    second=plan.plan_instructions(req,services=parents.services,continuation=plan.Continuation(previous=first,answers=[answer]))
    assert second.output_scope.requested_completion=="complete",'\n'.join(i.message for i in second.issues)
    assert second.request.instruction.parent_request==first.context.request
    assert second.information[-1].verdict.owner_id=="wi_base"
    assert "wi_cad_entry" in second.invalidated_owners
    assert any(i.call.declarations and i.call.instruction.revision!=req.instruction.revision for i in leaves.calls)


def test_owner_response_is_revalidated_into_a_frozen_snapshot(tmp_path,monkeypatch):
    case=Case(tmp_path,monkeypatch,config("connections"))
    supplied=[]
    def unsafe_copy(inv,response):
        values=list(response.result.payloads)
        supplied.append(values)
        return cad.CadOwnerResponse(response.result.model_copy(update={"payloads":values}))
    case.leaves.changes["connections"]=unsafe_copy
    result=case.run()
    assert result.result.outcome=="succeeded"
    saved=report(result)
    assert isinstance(saved.stages[-1].result.payloads,tuple)
    supplied[0].clear()
    assert saved.stages[-1].result.payloads
