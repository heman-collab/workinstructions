"""Cross-owner contract acceptance; no planner, renderer or CAD kernel is mocked as implemented."""
import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from work_instruction.assembly_contracts import (
    ActionCatalogue, ActionCondition, ActionProgress, ActionStepMapping, ArtifactReference,
    AssemblyAction, AssemblyModel, AssemblyState, CandidatePlan, CanonicalRecipe,
    ContractContext, CoverageAssessment, CoverageRequest, CoverageResult, DeduplicationEntry,
    DiagnosticEnvelope, DocumentIntegrityReport, EvidenceRecord, IllustrationAsset,
    IllustrationManifest, IllustrationRequest, InstructionPackage, InstructionPage,
    MotionRequest, MotionSegment, RecipeHandoff, RecordReference, RevisionChange, ReviewDecision, SearchCheckpoint,
    SearchResult, SettingsDependency, SourcedQuantity, StateCheckpoint, TransitionRecord,
    TransitionRequest, UnresolvedQuantity, ValidationBundle, ValidationReceipt, ValidationRequest,
)
from work_instruction.planning_settings import bind_result, resolve_settings


def ref(name, revision="1", digest="a"):
    return RecordReference(record_id=name, revision=revision, record_sha256=digest * 64)


def context():
    return ContractContext(assembly_id="motor-module", assembly_revision="A", request=ref("instruction-request"),
        sources=[dict(source_id=s, revision="A", content_sha256="a"*64) for s in ("bom", "cad")],
        settings=[dict(consumer_id="wi_execution", snapshot_sha256="a"*64, relevant_settings_sha256="b"*64)],
        dependencies=[ref("engineering-specifications")])


def bound(name, revision="1"):
    return dict(record_id=name, revision=revision, context=context())


def target(kind="action", identity="position"):
    return dict(kind=kind, target_id=identity)


def pose(child):
    return dict(parent_frame_id="world", child_frame_id=child, matrix=[1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1])


def model():
    inputs = dict(sources=[dict(source_id=s, revision="A", kind=s, declared_format="csv" if s=="bom" else "step",
        location=f"example.{s}", availability="available", content_sha256="a"*64) for s in ("bom", "cad")],
        occurrences=[dict(occurrence_id=o, definition_id=o, source_id="cad", geometry_reference=f"solid:{o}", placement=pose(o))
                     for o in ("base", "motor")])
    return AssemblyModel(**bound("assembly-model"), inputs=inputs,
        frames=[dict(frame_id="world"), *[dict(frame_id=o, parent_frame_id="world", placement=pose(o)) for o in ("base", "motor")]],
        groups=[dict(group_id="unit", occurrence_ids=["base", "motor"], rigidity="declared_rigid")],
        joints=[dict(joint_id="J1", occurrence_ids=["base", "motor"], connection_evidence=[ref("connection")], specification=ref("joint-spec"))])


def action(name, kind=None, depends=()):
    return AssemblyAction(record_id=name, revision="1", kind=kind or name,
        occurrences=[dict(occurrence_id="motor", role="reference")], joint_ids=["J1"], depends_on=depends,
        method=f"Supplied {name} method", tools=[ref("socket-tool")],
        parameters=[dict(name="specified_torque", value=dict(value=12, unit="N*m", quantity_kind="torque"), sources=[ref("joint-spec")])],
        authored_by="engineering-owner", provenance="owner_defined")


def catalogue():
    return ActionCatalogue(**bound("catalogue"), model=model(), actions=[
        action("position"), action("tighten", depends=["position"]), action("inspect", depends=["tighten"])])


def state(cat, revision="1", completed=()):
    return AssemblyState(**bound("state", revision), catalogue=cat.as_reference(),
        occurrences=[dict(occurrence_id=o, installation="positioned" if completed else "uninstalled",
                          attachment="held" if o=="motor" else "resting", placement=pose(o)) for o in ("base", "motor")],
        joints=[dict(joint_id="J1", connection="loose", inspection="unassessed")], groups=cat.model.groups,
        progress=[dict(action_id=a.record_id, status="completed" if a.record_id in completed else "pending",
                       completion_record=ref(f"completion-{a.record_id}") if a.record_id in completed else None) for a in cat.actions])


def checkpoint():
    cat=catalogue(); initial=state(cat); final=state(cat,"2",["position"])
    request=TransitionRequest(**bound("transition-request"), idempotency_key="operation-1", catalogue=cat.as_reference(),
                              action_id="position", expected_state=initial.as_reference())
    outcome=TransitionRecord(**bound("transition"), request=request, outcome="accepted", resulting_state=final.as_reference(),
                             validation_receipts=[ref("validation")], reason="Recorded state-owner outcome")
    pending=TransitionRequest(**bound("pending-request"), idempotency_key="operation-2", catalogue=cat.as_reference(),
                              action_id="tighten", expected_state=final.as_reference())
    return StateCheckpoint(**bound("state-checkpoint"), catalogue=cat, states=[initial,final], initial_state=initial.as_reference(),
        accepted_state=final.as_reference(), history=[outcome], pending=[pending], deduplication=[
            DeduplicationEntry(idempotency_key=request.idempotency_key, request=request.as_reference(), outcome=outcome.as_reference())])


def candidate(cat=None):
    cat=cat or catalogue()
    return CandidatePlan(**bound("candidate"), catalogue=cat.as_reference(), initial_state=ref("state-0"),
        final_state=ref(f"state-{len(cat.actions)}"), initially_completed_actions=[],
        steps=[dict(action=a.as_reference(), before_state=ref(f"state-{i}"), after_state=ref(f"state-{i+1}"),
                    transition=ref(f"transition-{i}"), validation=ref(f"validation-{i}")) for i,a in enumerate(cat.actions)],
        required_goals=[target("joint","J1")], achieved_goals=[target("joint","J1")], completion="complete_candidate")


def coverage(cat=None, plan=None):
    cat=cat or catalogue(); plan=plan or candidate(cat)
    expected=[target("action",a.record_id) for a in cat.actions]+[target("occurrence",o) for o in ("base","motor")]+[target("joint","J1")]
    request=CoverageRequest(**bound("coverage-request"), candidate=plan.as_reference(), catalogue=cat.as_reference(),
        requirements=[ref("joining-requirements")], validation_bundles=[ref("validation-bundle")], expected=expected)
    result=CoverageResult(**bound("coverage-result"), coverage_request=request.as_reference(), outcome="complete_draft",
        items=[dict(target=t, outcome="covered", evidence=[ref("owner-report")], explanation="Recorded owner assessment") for t in expected], findings=[])
    return CoverageAssessment(request=request, result=result)


def recipe(cat=None, plan=None, origin="validated_plan"):
    cat=cat or catalogue(); plan=plan or candidate(cat)
    steps=[dict(step_id="S1", title="Position motor", text="Follow the sourced positioning method.", wording_provenance="template",
                actions=[dict(action_id="position",segment=1)]),
           dict(step_id="S2", title="Finish positioning", text="Confirm the specified position.", wording_provenance="authored",
                actions=[dict(action_id="position",segment=2)]),
           dict(step_id="S3", title="Tighten and inspect", text="Apply the sourced settings and inspect.", wording_provenance="model_assisted",
                actions=[dict(action_id="tighten",segment=1),dict(action_id="inspect",segment=1)])]
    return CanonicalRecipe(**bound("recipe"), catalogue=cat.as_reference(), origin=origin,
        origin_record=plan.as_reference() if origin=="validated_plan" else ref("authored-worksheet"),
        physical_scope="declared_model" if origin=="validated_plan" else "unassessed", actions=cat.actions, steps=steps,
        action_to_steps=[ActionStepMapping(action=a.as_reference(), step_ids=["S1","S2"] if a.record_id=="position" else ["S3"]) for a in cat.actions],
        status="ready_for_rendering")


def handoff():
    cat=catalogue(); plan=candidate(cat)
    return RecipeHandoff(catalogue=cat, recipe=recipe(cat,plan), candidate=plan, coverage=coverage(cat,plan))


def artifact(name):
    content=b"illustrative artifact bytes, not a generated CAD image"
    return ArtifactReference(artifact_id=name, location=f"assets/{name}.svg", media_type="image/svg+xml",
                             content_sha256=hashlib.sha256(content).hexdigest(), byte_count=len(content))


def manifest(rec=None):
    rec=rec or recipe(); actions={a.record_id:a for a in rec.actions}
    requests=[IllustrationRequest(**bound(f"image-request-{step.step_id}"), recipe=rec.as_reference(), step_id=step.step_id,
        actions=[actions[u.action_id].as_reference() for u in step.actions], occurrence_ids=["motor"], state=ref(f"state-{step.step_id}"),
        geometry=[ref("cad-geometry")], frame_id="world", depiction="static") for step in rec.steps]
    assets=[IllustrationAsset(**bound(f"image-{r.step_id}"), illustration_request=r.as_reference(), step_id=r.step_id,
        depiction="static", artifact=artifact(f"art-{r.step_id}")) for r in requests]
    return IllustrationManifest(**bound("illustration-manifest"), recipe=rec.as_reference(), requests=requests, assets=assets,
        required_request_ids=[r.record_id for r in requests], status="ready")


def package():
    hand=handoff(); rec=hand.recipe; images=manifest(rec)
    page=InstructionPage(record_id="page-1", revision="1", recipe=rec.as_reference(), step_ids=[s.step_id for s in rec.steps],
                         assets=[a.as_reference() for a in images.assets], artifact=artifact("page-artifact"))
    report=DocumentIntegrityReport(**bound("document-integrity"), recipe=rec.as_reference(), illustration_manifest=images.as_reference(),
        pages=[page.as_reference()], checks=[dict(check=c, outcome="passed", owner_report=ref(f"check-{c}"), explanation="Illustrative owner report reference")
            for c in ("identity","units_and_content","asset_links","screen_layout","print_layout","callout_legibility")])
    return InstructionPackage(**bound("instruction-package"), recipe=hand, illustrations=images, pages=[page], integrity=report, status="delivery_ready_draft")


def validation_bundle():
    scope=dict(targets=[target()], path_segments=["start","travel","finish"], phases=["installation"], geometry_basis="nominal_only")
    req=ValidationRequest(**bound("validation-request"), action=ref("position"), before_state=ref("state-0"), proposed_state=ref("state-1"),
        path=ref("path"), tools=[ref("tool")], environment=[ref("workstation")], checks=[dict(check_id="motion",owner_id="wi_motion",required_basis="native_check",scope=scope)])
    receipt=ValidationReceipt(**bound("motion-receipt"), validation_request=req.as_reference(), check_id="motion", owner_id="wi_motion",
        basis="native_check", outcome="passed", coverage="full_requested_scope", scope=scope, original_artifacts=[artifact("native-report")],
        evidence=[ref("native-result")], explanation="Owner-supplied result for this exact request, not independently verified by the schema")
    return ValidationBundle(**bound("validation-bundle"), request=req, receipts=[receipt], status="complete")


def revision_change(classification="editorial"):
    scopes=["content","visual"] if classification=="editorial" else ["engineering","content","visual"]
    revised=ref("recipe","2","b")
    decisions=[ReviewDecision(**bound(f"review-{s}"), reviewer_id="reviewer", scope=s, outcome="accepted", targets=[revised],
        evidence=[ref("review-evidence")], explanation="Recorded scoped decision; no release authentication") for s in scopes]
    return RevisionChange(**bound("revision-change"), classification=classification,
        changed_fields=["wording"] if classification=="editorial" else ["setting"], records=[dict(before=ref("recipe"),after=revised)],
        required_reviews=scopes, invalidations=[] if classification=="editorial" else [dict(owner_id="wi_execution",targets=[ref("old-validation")],reason="Changed settings")],
        resolution="reviewed", decisions=decisions)


def test_connected_example_covers_planning_checkpoint_recipe_and_output_boundaries():
    saved=checkpoint(); plan=candidate(saved.catalogue); plan.assert_catalogue(saved.catalogue)
    result=package()
    assert result.recipe.recipe.steps[0].actions[0].action_id=="position"
    assert result.recipe.recipe.steps[1].actions[0].segment==2
    assert result.recipe.recipe.actions[1].parameters[0].value.unit=="N*m"
    assert result.release_authorized is False
    assert result.recipe.candidate.execution_scope=="planning_simulation"
    assert saved.states[1].occurrences[1].installation=="positioned"
    assert saved.states[1].joints[0].connection=="loose"
    assert saved.states[1].joints[0].inspection=="unassessed"


@pytest.mark.parametrize("factory",[model,catalogue,checkpoint,candidate,validation_bundle,coverage,recipe,handoff,manifest,package,revision_change])
def test_roundtrip_immutability_and_unknown_version(factory):
    record=factory(); restored=type(record).model_validate_json(record.model_dump_json())
    assert restored.fingerprint()==record.fingerprint()
    data=record.model_dump(mode="json"); data["schema_version"]="work-instruction-contracts/99"
    with pytest.raises(ValidationError): type(record).model_validate(data)
    with pytest.raises(ValidationError): record.schema_version="work-instruction-contracts/99"


@pytest.mark.parametrize("field",["assembly_id","assembly_revision","request","sources","settings","dependencies"])
def test_changed_context_rejects_stale_source_settings_and_evidence(field):
    before=context(); data=before.model_dump(mode="json")
    if field in {"assembly_id","assembly_revision"}: data[field]="changed"
    elif field=="request": data[field]["revision"]="2"
    elif field=="sources": data[field][0]["content_sha256"]="b"*64
    elif field=="settings": data[field][0]["relevant_settings_sha256"]="c"*64
    else: data[field][0]["record_sha256"]="b"*64
    with pytest.raises(ValueError,match="Stale"):
        before.assert_current(ContractContext.model_validate(data))


def test_same_relevant_settings_can_explicitly_reuse_but_handoffs_stay_coherent():
    old=context(); data=old.model_dump(mode="json"); data["settings"][0]["snapshot_sha256"]="d"*64
    current=ContractContext.model_validate(data)
    with pytest.raises(ValueError): old.assert_current(current)
    old.assert_current(current,allow_equivalent_settings=True)
    data["settings"].append(dict(data["settings"][0],consumer_id="wi_motion",snapshot_sha256="f"*64))
    with pytest.raises(ValidationError,match="mix settings"):
        ContractContext.model_validate(data)


def test_settings_resolver_binding_reuses_the_existing_contract_without_cycle():
    snapshot=resolve_settings(dict(consumers=[dict(consumer_id="wi_execution")]))
    result=bind_result(snapshot,"wi_execution",implementation_revision="1",dependencies=())
    shared=SettingsDependency.from_result_binding(result)
    assert shared.snapshot_sha256==snapshot.fingerprint()
    assert shared.relevant_settings_sha256==result.relevant_settings_sha256


@pytest.mark.parametrize("source,status",[("inferred","proposed"),("declared","declared"),("proposed","proposed"),("conflicting","conflicting"),("unresolved","unresolved")])
def test_evidence_mapping_preserves_original_claim_and_never_promotes(source,status):
    record=EvidenceRecord(**bound("evidence"),source_status=source,handoff_status=status,claim="Supplied observation",targets=[target()],original_records=[ref("original")],owner_id="source-owner")
    assert record.source_status==source
    with pytest.raises(ValidationError,match="promote"):
        record.validated_replace(handoff_status="verified",verification_report=ref("receipt"))


def test_verified_evidence_requires_supplied_verification_report_and_does_not_authenticate():
    data=dict(**bound("evidence"),source_status="verified",handoff_status="verified",claim="Supplied verified label",targets=[target()],original_records=[ref("source")],owner_id="owner")
    with pytest.raises(ValidationError): EvidenceRecord(**data)
    assert EvidenceRecord(**data,verification_report=ref("verification")).handoff_status=="verified"


@pytest.mark.parametrize("kind",["force","pressure","temperature","temperature_difference","friction","torque","energy","angle","count"])
def test_specialist_quantities_keep_meaning_and_original_units(kind):
    units=dict(force="N",pressure="Pa",temperature="K",temperature_difference="delta_degC",friction="dimensionless",torque="N*m",energy="J",angle="degree",count="piece")
    record=SourcedQuantity(name="quantity",value=dict(value=1,unit=units[kind],quantity_kind=kind),sources=[ref("spec")])
    assert record.value.quantity_kind==kind and record.value.unit==units[kind]


@pytest.mark.parametrize("representation",["range","uncertainty","unsupported"])
def test_nonscalar_inputs_remain_explicit_and_cannot_become_scalar_defaults(representation):
    value=UnresolvedQuantity(representation=representation,quantity_kind="length",unit="mm",supplied_expression="10 +/- 0.5",unresolved_reason="Scalar-only conversion does not assess this interval")
    assert SourcedQuantity(name="clearance",value=value,sources=[ref("spec")]).value.resolution=="unresolved"
    with pytest.raises(ValidationError): value.validated_replace(value=10)


@pytest.mark.parametrize("fault",["frame","frame_cycle","joint_member","group_member","stale_source","action_member","unknown_dependency","cycle","duplicate_action"])
def test_scene_and_catalogue_reference_integrity(fault):
    data=catalogue().model_dump(mode="json")
    if fault=="frame": data["model"]["inputs"]["occurrences"][0]["placement"]["parent_frame_id"]="unknown"
    elif fault=="frame_cycle":
        data["model"]["frames"][0].update(parent_frame_id="base",placement=dict(pose("world"),parent_frame_id="base"))
    elif fault=="joint_member": data["model"]["joints"][0]["occurrence_ids"][0]="unknown"
    elif fault=="group_member": data["model"]["groups"][0]["occurrence_ids"][0]="unknown"
    elif fault=="stale_source": data["model"]["context"]["sources"][0]["revision"]="B"
    elif fault=="action_member": data["actions"][0]["occurrences"][0]["occurrence_id"]="unknown"
    elif fault=="unknown_dependency": data["actions"][0]["depends_on"]=["unknown"]
    elif fault=="cycle": data["actions"][0]["depends_on"]=["inspect"]
    else: data["actions"].append(data["actions"][0])
    with pytest.raises(ValidationError): ActionCatalogue.model_validate(data)


@pytest.mark.parametrize("kind",["position","insert","fasten","tighten","join","inspect","transfer","reorient","fixture_add","fixture_remove","hold","release","cure","wait","readiness_check","remove","loosen","replace","group_build","group_mount","group_finish"])
def test_action_vocabulary_preserves_distinct_semantics_without_execution(kind):
    record=action(kind)
    assert AssemblyAction.model_validate_json(record.model_dump_json()).kind==kind


def test_unknown_action_is_rejected_or_preserved_explicitly_as_unsupported():
    with pytest.raises(ValidationError): action("unimplemented-weld-path")
    proposed=action("position")
    unsupported=proposed.validated_replace(kind="unsupported",original_action_kind="custom_path",unsupported_reason="No owner implementation")
    assert unsupported.original_action_kind=="custom_path"
    with pytest.raises(ValidationError): proposed.validated_replace(kind="unsupported")


@pytest.mark.parametrize("status",["blocked","failed","interrupted"])
def test_incomplete_progress_cannot_claim_completion(status):
    with pytest.raises(ValidationError): ActionProgress(action_id="position",status=status)
    record=ActionProgress(action_id="position",status=status,reason="Owner reports incomplete work")
    with pytest.raises(ValidationError): record.validated_replace(completion_record=ref("completion"))


@pytest.mark.parametrize("fault",["duplicate_history","duplicate_key","ledger_missing","ledger_wrong_payload","stale_pending","pending_committed","current_state_wrong","state_missing","physical_execution","unaccepted_state","history_pending"])
def test_checkpoint_rejects_corrupt_replay_stale_and_conflicting_updates(fault):
    data=checkpoint().model_dump(mode="json")
    if fault=="duplicate_history": data["history"].append(data["history"][0])
    elif fault=="duplicate_key": data["deduplication"].append(data["deduplication"][0])
    elif fault=="ledger_missing": data["deduplication"]=[]
    elif fault=="ledger_wrong_payload": data["deduplication"][0]["request"]["record_sha256"]="b"*64
    elif fault=="stale_pending": data["pending"][0]["expected_state"]=data["initial_state"]
    elif fault=="pending_committed": data["pending"][0]["idempotency_key"]="operation-1"
    elif fault=="current_state_wrong": data["accepted_state"]=data["initial_state"]
    elif fault=="state_missing": data["states"]=data["states"][:1]
    elif fault=="physical_execution": data["states"][0]["execution_scope"]="physical_execution"
    elif fault=="unaccepted_state": data["history"][0]["outcome"]="rejected"
    else: data["history"][0].update(outcome="pending",resulting_state=None)
    with pytest.raises(ValidationError): StateCheckpoint.model_validate(data)


def test_checkpoint_resume_checks_current_catalogue_and_sources():
    saved=checkpoint(); saved.assert_current(context(),saved.catalogue.as_reference())
    with pytest.raises(ValueError,match="stale catalogue"): saved.assert_current(context(),ref("changed-catalogue"))
    with pytest.raises(ValueError): saved.assert_current(context().validated_replace(assembly_revision="B"),saved.catalogue.as_reference())


@pytest.mark.parametrize("fault",["stale_request","wrong_owner","missing_check","partial_path","proposal_pass","no_evidence","unknown_geometry","failed_check","different_tool","different_state"])
def test_validation_receipts_cannot_claim_omitted_or_stale_physical_scope(fault):
    data=validation_bundle().model_dump(mode="json"); receipt=data["receipts"][0]
    if fault=="stale_request": receipt["validation_request"]["revision"]="2"
    elif fault=="wrong_owner": receipt["owner_id"]="other"
    elif fault=="missing_check": data["receipts"]=[]
    elif fault=="partial_path": receipt["scope"]["path_segments"]=["finish"]
    elif fault=="proposal_pass": receipt["basis"]="proposal"
    elif fault=="no_evidence": receipt.update(original_artifacts=[],evidence=[])
    elif fault=="unknown_geometry": receipt["scope"].update(geometry_basis="unresolved",limitations=["Missing fixture geometry"])
    elif fault=="failed_check": receipt["outcome"]="failed"
    elif fault=="different_tool": data["request"]["tools"][0]["record_sha256"]="b"*64
    else: data["request"]["before_state"]["record_sha256"]="b"*64
    with pytest.raises(ValidationError): ValidationBundle.model_validate(data)


def test_partial_and_not_applicable_receipts_remain_distinct():
    data=validation_bundle().model_dump(mode="json"); data["status"]="partial"
    data["receipts"][0].update(coverage="partial",outcome="unresolved")
    data["receipts"][0]["scope"]["path_segments"]=["finish"]
    assert ValidationBundle.model_validate(data).status=="partial"
    full=validation_bundle(); receipt=full.receipts[0].validated_replace(outcome="not_applicable",explanation="Sourced applicability determination")
    assert full.validated_replace(receipts=(receipt,)).status=="complete"


@pytest.mark.parametrize("fault",["missing_target","duplicate_target","missing_evidence","stale_candidate","stale_requirements","stale_settings","unresolved_target","blocker"])
def test_coverage_cannot_drop_requirements_or_reuse_stale_results(fault):
    data=coverage().model_dump(mode="json")
    if fault=="missing_target": data["result"]["items"].pop()
    elif fault=="duplicate_target": data["result"]["items"].append(data["result"]["items"][0])
    elif fault=="missing_evidence": data["result"]["items"][0]["evidence"]=[]
    elif fault=="stale_candidate": data["request"]["candidate"]["revision"]="2"
    elif fault=="stale_requirements": data["request"]["requirements"][0]["record_sha256"]="b"*64
    elif fault=="stale_settings": data["result"]["context"]["settings"][0]["relevant_settings_sha256"]="c"*64
    elif fault=="unresolved_target": data["result"]["items"][0]["outcome"]="unresolved"
    else: data["result"]["findings"]=[dict(code="missing_condition",severity="blocker",message="Missing readiness",affected=[target()])]
    with pytest.raises(ValidationError): CoverageAssessment.model_validate(data)


def test_search_retains_best_complete_candidate_on_budget_termination_and_checks_resume():
    cat=catalogue(); plan=candidate(cat)
    checkpoint=SearchCheckpoint(**bound("search-checkpoint"),catalogue=cat.as_reference(),initial_state=plan.initial_state,
        objective_policy=ref("objective"),engine_revision="search/1",frontier=[],incumbent=plan,explored=10,
        unresolved_branch_ids=["branch-unknown"],unassessed_branch_count=1)
    result=SearchResult(**bound("search-result"),checkpoint=checkpoint,termination="budget_limited",quality="best_complete_unproven")
    assert result.checkpoint.incumbent==plan
    with pytest.raises(ValidationError): result.validated_replace(quality="no_complete_candidate")
    with pytest.raises(ValidationError): result.validated_replace(quality="optimal_declared_model",optimality_evidence=ref("proof"))
    checkpoint.assert_current(context(),cat.as_reference(),plan.initial_state,ref("objective"),"search/1")
    with pytest.raises(ValueError,match="scoring"):
        checkpoint.assert_current(context(),cat.as_reference(),plan.initial_state,ref("objective","2"),"search/1")


@pytest.mark.parametrize("fault",["discontinuity","duplicate_action","missing_goal","already_completed","changed_action","dependency_order"])
def test_candidate_sequence_preserves_canonical_actions_and_history(fault):
    cat=catalogue(); data=candidate(cat).model_dump(mode="json")
    if fault=="discontinuity": data["steps"][1]["before_state"]=data["initial_state"]
    elif fault=="duplicate_action": data["steps"][1]["action"]=data["steps"][0]["action"]
    elif fault=="missing_goal": data["achieved_goals"]=[]
    elif fault=="already_completed": data["initially_completed_actions"]=["position"]
    elif fault=="changed_action": data["steps"][0]["action"]["record_sha256"]="b"*64
    else: data["steps"][0]["action"],data["steps"][1]["action"]=data["steps"][1]["action"],data["steps"][0]["action"]
    with pytest.raises(ValueError): CandidatePlan.model_validate(data).assert_catalogue(cat)


@pytest.mark.parametrize("fault",["omitted_mapping","duplicate_segment","wrong_step","wrong_action_hash","dependency_order","invented_quantity","changed_unit","changed_tool","changed_evidence","omitted_action"])
def test_recipe_grouping_splitting_and_engineering_content_cannot_drift(fault):
    hand=handoff(); data=hand.recipe.model_dump(mode="json")
    if fault=="omitted_mapping": data["action_to_steps"].pop()
    elif fault=="duplicate_segment": data["steps"][1]["actions"][0]["segment"]=1
    elif fault=="wrong_step": data["action_to_steps"][0]["step_ids"]=["S1"]
    elif fault=="wrong_action_hash": data["action_to_steps"][0]["action"]["record_sha256"]="b"*64
    elif fault=="dependency_order": data["steps"]=[data["steps"][2],*data["steps"][:2]]
    elif fault=="omitted_action":
        data["actions"].pop(); data["action_to_steps"].pop(); data["steps"][2]["actions"].pop()
    else:
        a=data["actions"][0]
        if fault=="invented_quantity": a["parameters"][0]["value"]["value"]=99
        elif fault=="changed_unit": a["parameters"][0]["value"]["unit"]="N*mm"
        elif fault=="changed_tool": a["tools"][0]["record_sha256"]="b"*64
        else: a["evidence"]=[ref("invented-evidence").model_dump(mode="json")]
        data["action_to_steps"][0]["action"]=AssemblyAction.model_validate(a).as_reference().model_dump(mode="json")
    with pytest.raises(ValueError):
        changed=CanonicalRecipe.model_validate(data)
        hand.validated_replace(recipe=changed)


def test_manual_recipe_stays_authored_and_cannot_claim_physics_or_release():
    cat=catalogue(); rec=recipe(cat,origin="manual_worksheet")
    assert RecipeHandoff(catalogue=cat,recipe=rec).recipe.physical_scope=="unassessed"
    with pytest.raises(ValidationError): rec.validated_replace(physical_scope="declared_model")
    with pytest.raises(ValidationError): rec.validated_replace(release_authorized=True)


@pytest.mark.parametrize("phase,status,allowed",[("execution","required",True),("planning","required",False),("both","failed",False),("unresolved","unresolved",False)])
def test_future_execution_obligations_do_not_replace_missing_planning_requirements(phase,status,allowed):
    cat=catalogue(); a=cat.actions[0].validated_replace(completion_conditions=[ActionCondition(condition_id="readiness",description="Owner-specified condition",required_for=phase,status=status,evidence=[],unresolved_reason="Unknown" if phase=="unresolved" else None)])
    cat=cat.validated_replace(actions=(a,*cat.actions[1:])); plan=candidate(cat)
    kwargs=dict(catalogue=cat,recipe=recipe(cat,plan),candidate=plan,coverage=coverage(cat,plan))
    if allowed: assert RecipeHandoff(**kwargs).recipe.actions[0].completion_conditions[0].status=="required"
    else:
        with pytest.raises(ValidationError,match="planning requirements"): RecipeHandoff(**kwargs)


@pytest.mark.parametrize("fault",["missing_asset","stale_geometry","stale_state","wrong_step","schematic_promoted","wrong_recipe","unknown_occurrence","changed_action"])
def test_illustrations_preserve_geometry_state_step_and_claims(fault):
    rec=recipe(); data=manifest(rec).model_dump(mode="json")
    if fault=="missing_asset": data["assets"].pop()
    elif fault=="stale_geometry": data["requests"][0]["geometry"][0]["record_sha256"]="b"*64
    elif fault=="stale_state": data["requests"][0]["state"]["revision"]="2"
    elif fault=="wrong_step": data["assets"][0]["step_id"]="S2"
    elif fault=="schematic_promoted": data["assets"][0]["depiction"]="validated_motion"
    elif fault=="wrong_recipe": data["recipe"]["revision"]="2"
    elif fault=="unknown_occurrence":
        data["requests"][0]["occurrence_ids"]=["unknown"]
        data["assets"][0]["illustration_request"]=IllustrationRequest.model_validate(data["requests"][0]).as_reference().model_dump(mode="json")
    else: data["requests"][0]["actions"][0]["record_sha256"]="b"*64
    with pytest.raises(ValueError): IllustrationManifest.model_validate(data).assert_recipe(rec)


@pytest.mark.parametrize("fault",["missing_page","wrong_asset_hash","missing_integrity","failed_print","missing_check","changed_page","wrong_step","wrong_assembly"])
def test_delivery_manifest_requires_current_assets_pages_and_owner_integrity_checks(fault):
    data=package().model_dump(mode="json")
    if fault=="missing_page": data["pages"]=[]
    elif fault=="wrong_asset_hash": data["pages"][0]["assets"][0]["record_sha256"]="b"*64
    elif fault=="missing_integrity": data["integrity"]=None
    elif fault=="failed_print": next(c for c in data["integrity"]["checks"] if c["check"]=="print_layout")["outcome"]="failed"
    elif fault=="missing_check": data["integrity"]["checks"].pop()
    elif fault=="changed_page": data["pages"][0]["artifact"]["content_sha256"]="b"*64
    elif fault=="wrong_step": data["pages"][0]["step_ids"]=["unknown"]
    else: data["context"]["assembly_revision"]="B"
    with pytest.raises(ValidationError): InstructionPackage.model_validate(data)


def test_artifact_digest_checks_supplied_bytes_without_reading_a_file():
    artifact("example").assert_bytes(b"illustrative artifact bytes, not a generated CAD image")
    with pytest.raises(ValueError,match="size/hash"): artifact("example").assert_bytes(b"different file")


@pytest.mark.parametrize("fault",["editorial_engineering","missing_visual_review","wrong_scope","stale_target","unauthenticated_release","ambiguous_reviewed","missing_invalidation"])
def test_scoped_reviews_cannot_approve_changed_or_unreviewed_engineering(fault):
    data=revision_change("engineering" if fault=="missing_invalidation" else "editorial").model_dump(mode="json")
    if fault=="editorial_engineering": data["changed_fields"]=["setting"]
    elif fault=="missing_visual_review": data["decisions"].pop()
    elif fault=="wrong_scope": data["decisions"][0]["scope"]="engineering"
    elif fault=="stale_target": data["decisions"][0]["targets"][0]["revision"]="1"
    elif fault=="unauthenticated_release": data["decisions"][0]["release_authorized"]=True
    elif fault=="ambiguous_reviewed": data["classification"]="ambiguous"
    else: data["invalidations"]=[]
    with pytest.raises(ValidationError): RevisionChange.model_validate(data)


def test_engineering_change_requests_scoped_revalidation_but_editorial_edit_preserves_physics():
    assert not revision_change().invalidations
    engineering=revision_change("engineering")
    assert engineering.invalidations[0].owner_id=="wi_execution"
    assert {d.scope for d in engineering.decisions}=={"engineering","content","visual"}
    assert all(d.authority=="recorded_decision_only" for d in engineering.decisions)


def test_diagnostic_envelope_can_report_blocked_work_without_claiming_release():
    record=DiagnosticEnvelope(**bound("diagnostic"),owner_id="wi_plan",stage="intake",outcome="needs_information",
        findings=[dict(code="missing_source",severity="blocker",message="Supply the current CAD package",affected=[target("source","cad")])],related_records=[],artifacts=[])
    assert record.outcome=="needs_information" and record.release_authorized is False


def manual_catalogue():
    ctx=context().validated_replace(sources=[dict(source_id="worksheet",revision="A",content_sha256="a"*64)])
    scene=AssemblyModel(record_id="manual-model",revision="1",context=ctx,inputs=dict(sources=[dict(
        source_id="worksheet",revision="A",kind="manual_worksheet",declared_format="json",location="worksheet.json",availability="available",content_sha256="a"*64)]),
        authored_occurrences=[dict(occurrence_id=o,definition_id=o,source_id="worksheet") for o in ("base","motor")])
    return ActionCatalogue(record_id="manual-catalogue",revision="1",context=ctx,model=scene,
        actions=[a.validated_replace(joint_ids=()) for a in catalogue().actions])


def test_manual_path_without_cad_keeps_authored_occurrences_and_no_invented_geometry():
    cat=manual_catalogue()
    rec=recipe(cat,origin="manual_worksheet").validated_replace(context=cat.context)
    result=RecipeHandoff(catalogue=cat,recipe=rec)
    assert not result.catalogue.model.frames and not result.catalogue.model.inputs.occurrences
    assert result.catalogue.model.occurrence_ids()=={"base","motor"}
    assert all(o.evidence_status=="declared" for o in result.catalogue.model.authored_occurrences)
    assert result.recipe.physical_scope=="unassessed"


@pytest.mark.parametrize("fault",["fake_cad_source","duplicate_occurrence","unknown_parent","verified_authorship"])
def test_authored_occurrence_registry_has_real_source_and_identity_boundaries(fault):
    data=manual_catalogue().model.model_dump(mode="json")
    if fault=="fake_cad_source": data["inputs"]["sources"][0]["kind"]="cad"
    elif fault=="duplicate_occurrence": data["authored_occurrences"].append(data["authored_occurrences"][0])
    elif fault=="unknown_parent": data["authored_occurrences"][0]["parent_occurrence_id"]="unknown"
    else: data["authored_occurrences"][0]["evidence_status"]="verified"
    with pytest.raises(ValidationError): AssemblyModel.model_validate(data)


def motion_request(kind="translation"):
    cat=catalogue()
    segment=MotionSegment(segment_id="segment-1",kind=kind,moving_occurrence_ids=["motor"],frame_id="world",
        start_poses=[dict(occurrence_id="motor",placement=pose("motor"))],end_poses=[dict(occurrence_id="motor",placement=pose("motor"))],
        trajectory=ref("declared-trajectory") if kind!="translation" else None)
    return MotionRequest(**bound("motion-request"),action_id="position",catalogue=cat.as_reference(),before_state=ref("state-0"),
        segments=[segment],obstacles=[ref("base-geometry")],tools=[ref("tool-envelope")],fixtures=[ref("fixture-geometry")],
        handling_equipment=[ref("gripper")],environment_completeness="limited",limitations=["Human access not assessed"],
        clearance_requirements=[ref("clearance-specification")])


@pytest.mark.parametrize("kind",["translation","rotation","combined","transfer"])
def test_motion_representation_keeps_path_type_environment_and_sourced_clearance(kind):
    request=motion_request(kind); request.assert_catalogue(catalogue())
    assert request.segments[0].kind==kind
    assert request.environment_completeness=="limited"
    assert request.clearance_requirements[0].record_id=="clearance-specification"
    if kind!="translation":
        with pytest.raises(ValidationError,match="trajectory"):
            request.segments[0].validated_replace(trajectory=None)


@pytest.mark.parametrize("fault",["lost_occurrence","wrong_frame","missing_environment_scope","discontinuous_path","unknown_action","unknown_geometry_frame"])
def test_motion_handoff_rejects_identity_and_path_scope_loss(fault):
    data=motion_request().model_dump(mode="json")
    if fault=="lost_occurrence": data["segments"][0]["end_poses"]=[]
    elif fault=="wrong_frame": data["segments"][0]["frame_id"]="other"
    elif fault=="missing_environment_scope": data["limitations"]=[]
    elif fault=="discontinuous_path":
        next_segment=json.loads(json.dumps(data["segments"][0])); next_segment["segment_id"]="segment-2"
        next_segment["start_poses"][0]["placement"]["matrix"][3]=10
        data["segments"].append(next_segment)
    elif fault=="unknown_action": data["action_id"]="unknown"
    else:
        for key in ("start_poses","end_poses"): data["segments"][0][key][0]["placement"]["child_frame_id"]="unknown"
    with pytest.raises(ValueError): MotionRequest.model_validate(data).assert_catalogue(catalogue())


def test_rotation_cannot_be_silently_relabelled_straight_translation():
    data=motion_request().segments[0].model_dump(mode="json")
    data["end_poses"][0]["placement"]["matrix"]=[0,-1,0,0, 1,0,0,0, 0,0,1,0, 0,0,0,1]
    with pytest.raises(ValidationError,match="changed orientation"): MotionSegment.model_validate(data)
    data.update(kind="combined",trajectory=ref("combined-trajectory").model_dump(mode="json"))
    assert MotionSegment.model_validate(data).kind=="combined"


def test_occurrence_identity_and_geometry_frame_identity_are_separate():
    request=motion_request(); data=request.segments[0].model_dump(mode="json")
    for key in ("start_poses","end_poses"):
        data[key][0]["placement"]["child_frame_id"]="motor-coordinate-frame"
    segment=MotionSegment.model_validate(data)
    assert segment.start_poses[0].occurrence_id=="motor"
    assert segment.start_poses[0].placement.child_frame_id=="motor-coordinate-frame"


def test_unsupported_motion_preserves_unknown_endpoints_and_reason():
    segment=MotionSegment(segment_id="unsupported-1",kind="unsupported",moving_occurrence_ids=["motor"],frame_id="world",
        start_poses=[],end_poses=[],unsupported_description="Flexible manipulation has no implemented trajectory representation")
    assert segment.kind=="unsupported" and not segment.end_poses


def test_unsupported_actions_cannot_complete_a_candidate_or_ready_recipe():
    cat=catalogue(); unknown=cat.actions[0].validated_replace(kind="unsupported",original_action_kind="custom_recovery",unsupported_reason="Await owner support")
    cat=cat.validated_replace(actions=(unknown,*cat.actions[1:]))
    with pytest.raises(ValueError,match="Unsupported actions"): candidate(cat).assert_catalogue(cat)
    with pytest.raises(ValidationError,match="Unsupported actions"): recipe(cat)


def test_motion_and_state_cannot_swap_existing_parts_coordinate_frames():
    cat=catalogue(); data=motion_request().model_dump(mode="json")
    for key in ("start_poses","end_poses"):
        data["segments"][0][key][0]["placement"]["child_frame_id"]="base"
    with pytest.raises(ValueError,match="another occurrence"):
        MotionRequest.model_validate(data).assert_catalogue(cat)
    data=state(cat).model_dump(mode="json")
    data["occurrences"][1]["placement"]["child_frame_id"]="base"
    with pytest.raises(ValueError,match="another occurrence"):
        AssemblyState.model_validate(data).assert_catalogue(cat)


def test_model_rejects_two_occurrences_sharing_the_same_coordinate_frame():
    data=model().model_dump(mode="json")
    data["inputs"]["occurrences"][1]["placement"]["child_frame_id"]="base"
    with pytest.raises(ValidationError,match="coordinate frames"):
        AssemblyModel.model_validate(data)


def test_motion_cannot_change_frame_identity_between_endpoints():
    data=motion_request().segments[0].model_dump(mode="json")
    data["end_poses"][0]["placement"]["child_frame_id"]="base"
    with pytest.raises(ValidationError,match="frame identity"):
        MotionSegment.model_validate(data)


def test_motion_cannot_move_an_unrelated_but_known_occurrence():
    cat=catalogue(); cat=cat.validated_replace(actions=(cat.actions[0].validated_replace(joint_ids=()),*cat.actions[1:]))
    data=motion_request().model_dump(mode="json"); data["catalogue"]=cat.as_reference().model_dump(mode="json")
    data["segments"][0]["moving_occurrence_ids"]=["base"]
    for key in ("start_poses","end_poses"):
        data["segments"][0][key][0]=dict(occurrence_id="base",placement=pose("base"))
    with pytest.raises(ValueError,match="outside its canonical action"):
        MotionRequest.model_validate(data).assert_catalogue(cat)


def test_shipped_contract_examples_and_schemas_are_executable():
    import work_instruction.assembly_contracts as contracts
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/"docs/ASSEMBLY_CONTRACT_INDEX.json").read_text())
    for exported in index["schemas"]:
        model=getattr(contracts,exported["class"])
        assert json.loads((root/exported["path"]).read_text())==model.model_json_schema()
    for example in index["examples"]:
        model=getattr(contracts,example["class"])
        record=model.model_validate_json((root/example["path"]).read_text())
        assert record.fingerprint()==example["record_sha256"]
