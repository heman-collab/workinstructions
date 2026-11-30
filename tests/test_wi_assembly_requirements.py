"""Acceptance cases for the frozen plan_contract work-instruction boundary."""
from copy import deepcopy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from work_instruction.assembly_contracts import ContractContext, InformationAnswer, InformationRequest, RecordReference, SourceBinding
from work_instruction.assembly_requirements import (
    HistoricalConflict, RequirementAnswerRequest, RequirementAnswerResult, RequirementObservation,
    RequirementSource, RequirementsRequest, RequirementsResult, ResolutionDeclaration,
    handoff_status, reconcile_requirements, validate_requirement_answer,
)


def ref(name="cad-evidence", revision="A", digest="a"):
    return RecordReference(record_id=name, revision=revision, record_sha256=digest*64)


def source(name="cad", **updates):
    data=dict(record=ref(f"{name}-evidence"), binding=SourceBinding(source_id=name,revision="A",content_sha256="b"*64),
              kind=name if name in {"cad","bom","engineering","inference"} else "engineering",locator="property:diameter")
    data.update(updates)
    return RequirementSource(**data)


def obs(name="cad-diameter", value=16, unit="mm", kind="length", **updates):
    data=dict(record_id=name,revision="1",owner_id="shaft",property="diameter",quantity_kind=kind,
              value=value,unit=unit,status="measured",purpose="physical_value",basis="per part definition",
              sources=[source("cad")])
    data.update(updates)
    return RequirementObservation(**data)


def context(records=(), resolutions=(), **updates):
    sources={s.binding.source_id:s.binding for o in records for s in o.sources}
    deps={s.record.record_id:s.record for o in records for s in o.sources}
    for o in records:
        if o.verification_report: deps[o.verification_report.record_id]=o.verification_report
    for d in resolutions:
        sources.update({s.source_id:s for s in d.source_bindings})
        deps.update({r.record_id:r for r in d.evidence_references})
    data=dict(assembly_id="assembly",assembly_revision="A",request=ref("instruction-request"),
              sources=list(sources.values()),settings=[],dependencies=list(deps.values()))
    data.update(updates)
    return ContractContext(**data)


def req(*records, **updates):
    data=dict(record_id="shaft-requirements",revision="1",part_id="shaft",part_revision="A",observations=records)
    data.update(updates)
    if "context" not in data: data["context"]=context(records,data.get("resolutions",()))
    return RequirementsRequest(**data)


def resolution(records, selected=None, **updates):
    data=dict(record_id="engineering-resolution",revision="1",owner_id=records[0].owner_id,property=records[0].property,
              considered_observations=[o.as_reference() for o in records],selected_observation=(selected or records[0]).as_reference(),
              source_bindings=list({s.binding for o in records for s in o.sources}),evidence_references=[ref("resolution-evidence")],
              provider_id="engineer",rationale="Explicit engineering declaration identifying the controlling drawing")
    data.update(updates)
    return ResolutionDeclaration(**data)


def group(*records, **updates):
    return reconcile_requirements(req(*records,**updates)).requirements[0]


def answer_request(*records, value=16, **changes):
    declaration=obs("answer-observation",value,status="declared",sources=[source("engineering")])
    current=context((*records,declaration))
    previous=reconcile_requirements(req(*records,context=current))
    question=InformationRequest(question_id="diameter-question",revision="1",request=current.request,source_bindings=current.sources,
        requesting_owner="plan_contract",stage="requirements",affected=[dict(kind="part",object_id="shaft",field="diameter")],
        question="What is the declared diameter?",expected_type="number",expected_unit="mm",acceptance_basis="Engineering specification",blocking_scope="diameter")
    answer=InformationAnswer(answer_id="diameter-answer",question_id=question.question_id,question_revision=question.revision,
        request=current.request,source_bindings=current.sources,value=value,unit="mm",provider_id="engineer",evidence_references=[source("engineering").record])
    data=dict(record_id="answer-validation",revision="1",reconciliation=previous,current_context=current,
        question=question,answer=answer,declaration=declaration,proposed_revision="2")
    data.update(changes)
    return RequirementAnswerRequest(**data)


def test_equivalent_units_reuse_upstream_owner_and_preserve_inputs(monkeypatch):
    import routing_requirements
    original=routing_requirements.build_requirements
    calls=[]
    def tracked(payload):
        calls.append(deepcopy(payload))
        return original(payload)
    monkeypatch.setattr(routing_requirements,"build_requirements",tracked)
    request=req(obs(),obs("bom-diameter",1.6,"cm",status="declared",sources=[source("bom")]))
    payload=request.model_dump(mode="json"); before=deepcopy(payload)
    result=reconcile_requirements(payload); r=result.requirements[0]
    assert calls and payload==before
    assert r.status=="resolved" and r.value==16 and r.unit=="mm"
    assert r.observations[1].original.value==1.6 and r.observations[1].original.unit=="cm"
    assert r.observations[1].conversion.quantity.normalized.value==16
    assert r.observations[0].original.sources[0].binding.content_sha256=="b"*64
    assert r.observations[0].original.sources[0].record.record_sha256=="a"*64
    assert result.completeness=="not_assessed" and r.evidence_state=="supplied"


@pytest.mark.parametrize("status,mapped,group_status",[("measured","declared","resolved"),("declared","declared","resolved"),
    ("inferred","proposed","provisional"),("proposed","proposed","provisional"),("verified","verified","resolved"),
    ("conflicting","conflicting","conflict"),("rejected","rejected","unresolved")])
def test_status_mapping_never_promotes_source_evidence(status,mapped,group_status):
    o=obs(status=status,verification_report=ref("owner-verification") if status=="verified" else None)
    r=group(o)
    assert r.observations[0].handoff_status==mapped and r.status==group_status
    assert r.evidence_state!="verified"
    if status=="verified": assert r.observations[0].original.verification_report==o.verification_report


def test_unknown_and_inferred_evidence_survive_agreement_and_handoff():
    assert group(obs(),obs("inferred",status="inferred")).status=="provisional"
    unknown=obs("missing",None,status="unresolved",unresolved_reason="Dimension not supplied")
    r=group(obs(),unknown)
    assert r.status=="unresolved" and r.value is None
    assert r.observations[1].handoff_status=="unresolved"
    assert r.observations[0].normalized_value==16
    assert handoff_status("unresolved")=="unresolved"
    with pytest.raises(ValueError): handoff_status("approved")


def test_conflicts_have_no_source_or_input_order_winner():
    a,b=obs(),obs("bom-diameter",17,status="declared",sources=[source("bom")])
    for records in [(a,b),(b,a)]:
        r=group(*records)
        assert r.status=="conflict" and r.value is None
        assert {frozenset(p) for p in r.conflicting_observation_pairs}=={frozenset([a.record_id,b.record_id])}
        assert len(r.observations)==2


def test_part_feature_property_and_physical_occurrence_identity_are_distinct():
    result=reconcile_requirements(req(obs(),obs("hole",8,owner_id="hole-1"),obs("mass",1,"kg","mass",property="mass"),feature_ids=["hole-1"]))
    assert {(r.owner_id,r.property) for r in result.requirements}=={("shaft","diameter"),("hole-1","diameter"),("shaft","mass")}
    with pytest.raises(ValidationError): req(obs(owner_id="shaft-occurrence-1"))
    with pytest.raises(ValidationError): req(obs(),feature_ids=["shaft"])


def test_conversion_roundoff_does_not_hide_manufacturing_disagreement():
    assert group(obs(),obs("other",16.00001)).status=="conflict"
    assert group(obs(value=25.4),obs("inch",1,"inch")).status=="resolved"


@pytest.mark.parametrize("field,value",[("basis","per batch"),("purpose","required_clearance"),("purpose","numerical_roundoff"),("purpose","manufacturing_tolerance")])
def test_equal_numbers_with_different_quantity_basis_or_purpose_remain_unresolved(field,value):
    r=group(obs(),obs("other",**{field:value}))
    assert r.status=="unresolved" and r.value is None
    assert any(i.code=="incompatible_comparison_basis" for i in r.issues)


@pytest.mark.parametrize("kind,unit",[("force","N"),("pressure","Pa"),("torque","N*m"),("temperature","K"),("friction","dimensionless"),(None,"mm")])
def test_unsupported_reconciliation_kinds_are_retained_with_explicit_diagnostics(kind,unit):
    original=obs(kind=kind,unit=unit)
    r=group(original)
    assert r.status=="unresolved" and r.value is None and r.observations[0].original==original
    assert any(i.code=="unsupported_reconciliation_kind" for i in r.issues)


@pytest.mark.parametrize("update,code",[({"unit":None},"missing_unit"),({"unit":"unknown"},"unit_conversion_error"),
    ({"value":0},"unsupported_upstream_value"),({"value":-1},"unsupported_upstream_value"),
    ({"value":None},"missing_value"),({"quantity_kind":"count","unit":"piece","value":1.5},"unsupported_upstream_value")])
def test_invalid_or_missing_claim_does_not_disappear_or_make_valid_peer_resolved(update,code):
    r=group(obs(),obs("bad",**update))
    assert r.status in {"unresolved","conflict"} and r.value is None and len(r.observations)==2
    assert any(i.code==code for i in r.issues)


@pytest.mark.parametrize("representation",["range","uncertainty","unsupported"])
def test_non_scalar_claims_preserve_original_expression(representation):
    o=obs(value=None,representation=representation,supplied_expression="15..17 mm",unresolved_reason="Bounds require domain semantics")
    r=group(o)
    assert r.status=="unresolved" and r.observations[0].original==o
    assert r.observations[0].normalized_value is None


def test_text_comparison_preserves_original_and_never_guesses_material_aliases():
    a=obs(kind="text",value=" Steel ",unit=None,property="material")
    b=obs("other",kind="text",value="Steel",unit=None,property="material",status="declared")
    r=group(a,b)
    assert r.status=="resolved" and r.value=="Steel" and r.observations[0].original.value==" Steel "
    assert group(a,b.validated_replace(value="AISI 304 Steel")).status=="conflict"


@pytest.mark.parametrize("change",["source_revision","content_hash","missing_source","record_revision","record_hash","missing_record","verification_report"])
def test_stale_source_and_record_dependencies_block_handoff(change):
    o=obs(status="verified",verification_report=ref("verification")) if change=="verification_report" else obs()
    c=context([o]); sources=list(c.sources); deps=list(c.dependencies)
    if change=="source_revision": sources[0]=sources[0].validated_replace(revision="B")
    elif change=="content_hash": sources[0]=sources[0].validated_replace(content_sha256="c"*64)
    elif change=="missing_source": sources=[]
    elif change=="record_revision": deps[0]=deps[0].validated_replace(revision="B")
    elif change=="record_hash": deps[0]=deps[0].validated_replace(record_sha256="c"*64)
    elif change=="missing_record": deps=[]
    else: deps=deps[:1]
    r=group(o,context=c.validated_replace(sources=sources,dependencies=deps))
    assert r.status=="unresolved" and r.value is None
    assert any(i.code.startswith("stale_or_missing") for i in r.issues)


def test_explicit_current_resolution_retains_conflict_and_never_verifies_a_declaration():
    records=[obs(),obs("bom",17,status="declared",sources=[source("bom")])]
    decision=resolution(records,records[1]); r=group(*records,resolutions=[decision])
    assert r.status=="resolved" and r.value==17 and r.comparison_status=="conflict"
    assert r.conflicting_observation_pairs and len(r.observations)==2
    assert r.resolutions[0].status=="accepted_declaration" and r.evidence_state=="supplied"
    inferred=records[1].validated_replace(status="inferred")
    assert group(records[0],inferred,resolutions=[resolution([records[0],inferred],inferred)]).status=="provisional"


@pytest.mark.parametrize("fault",["observation_revision","observation_hash","omitted_observation","source_revision","evidence_hash","missing_source","bad_selection"])
def test_stale_or_incomplete_resolution_cannot_silently_choose_a_winner(fault):
    records=[obs(),obs("bom",17,sources=[source("bom")])]
    d=resolution(records); c=context(records,[d])
    if fault=="observation_revision": records[1]=records[1].validated_replace(revision="2")
    elif fault=="observation_hash": records[1]=records[1].validated_replace(value=18)
    elif fault=="omitted_observation": d=d.validated_replace(considered_observations=[records[0].as_reference()])
    elif fault=="source_revision": d=d.validated_replace(source_bindings=[s.validated_replace(revision="B") for s in d.source_bindings])
    elif fault=="evidence_hash": d=d.validated_replace(evidence_references=[ref("resolution-evidence",digest="c")])
    elif fault=="missing_source": d=d.validated_replace(source_bindings=[records[0].sources[0].binding])
    else:
        records[0]=records[0].validated_replace(value=None)
        d=resolution(records)
    r=group(*records,resolutions=[d],context=c)
    assert r.status!="resolved" and r.value is None and r.resolutions[0].status=="unresolved"


def test_competing_current_resolutions_are_a_conflict_not_latest_wins():
    records=[obs(),obs("bom",17,sources=[source("bom")])]
    a=resolution(records); b=resolution(records,records[1],record_id="other-decision")
    r=group(*records,resolutions=[a,b])
    assert r.status=="conflict" and r.value is None
    assert any(i.code=="conflicting_resolutions" for i in r.issues)


def test_resolution_cannot_relabel_quantity_kind_or_basis():
    records=[obs(),obs("wrong",16,"kg","mass")]
    assert group(*records,resolutions=[resolution(records)]).status=="conflict"
    records=[obs(),obs("wrong",basis="per batch")]
    assert group(*records,resolutions=[resolution(records)]).status=="conflict"


def test_new_revision_retains_historical_conflict_with_original_source_bindings():
    old=reconcile_requirements(req(obs(),obs("bom",17,sources=[source("bom")])))
    records=[obs(),obs("bom",16,sources=[source("bom",binding=source("bom").binding.validated_replace(revision="B"))],revision="2")]
    new=reconcile_requirements(req(*records,revision="2",history=old.conflict_history()))
    assert new.requirements[0].status=="resolved"
    history=new.request.history[0]
    assert history.prior_result==old.as_reference() and history.observations[1].value==17
    assert history.observations[1].sources[0].binding.revision=="A"
    assert history.conflicting_observation_pairs


def test_empty_input_is_not_complete_and_does_not_fabricate_requirements():
    result=reconcile_requirements(req())
    assert result.requirements==() and result.completeness=="not_assessed"


def test_removed_features_keep_their_historical_conflicts_without_becoming_current_requirements():
    old=reconcile_requirements(req(obs(owner_id="old-hole"),obs("other",17,owner_id="old-hole"),feature_ids=["old-hole"]))
    result=reconcile_requirements(req(obs(),revision="2",history=old.conflict_history()))
    assert all(r.owner_id=="shaft" for r in result.requirements)
    assert result.request.history[0].owner_id=="old-hole"
    assert result.request.history[0].part_id=="shaft"
    with pytest.raises(ValidationError): req(obs(),history=[old.conflict_history()[0].validated_replace(part_id="other-part")])


@pytest.mark.parametrize("fault",["value","status","source_mapping","drop_conflict","version","completeness"])
def test_saved_reconciliation_is_recomputed_and_rejects_tampering(fault):
    result=reconcile_requirements(req(obs(),obs("other",17)))
    data=result.model_dump(mode="json")
    if fault=="value": data["requirements"][0]["value"]=999
    elif fault=="status": data["requirements"][0]["status"]="resolved"
    elif fault=="source_mapping": data["requirements"][0]["observations"][0]["handoff_status"]="verified"
    elif fault=="drop_conflict": data["requirements"][0]["conflicting_observation_pairs"]=[]
    elif fault=="version": data["schema_version"]="work-instruction-requirements/99"
    else: data["completeness"]="complete"
    with pytest.raises(ValidationError): RequirementsResult.model_validate(data)


@pytest.mark.parametrize("field,value",[("value",True),("value","16"),("value",float("nan")),("value",float("inf")),("revision",""),("status","approved")])
def test_observation_types_and_versions_are_strict(field,value):
    with pytest.raises(ValidationError): obs(**{field:value})


def test_immutable_roundtrip_and_stale_snapshot_rejection():
    request=req(obs()); result=reconcile_requirements(request)
    restored=RequirementsResult.model_validate_json(result.model_dump_json())
    assert restored.fingerprint()==result.fingerprint()
    restored.assert_current(request)
    with pytest.raises(ValueError): restored.assert_current(request.validated_replace(observations=[obs(value=17)]))
    with pytest.raises(ValueError): restored.assert_current(request.validated_replace(revision="2"))
    with pytest.raises(ValidationError): result.request.observations[0].value=17


def test_question_bound_declaration_is_accepted_without_becoming_verified_or_executing_workflow():
    request=answer_request(obs())
    result=validate_requirement_answer(request)
    assert result.verdict=="accepted" and result.evidence_status=="declared"
    assert result.question_id==request.question.question_id and result.owner_id=="plan_contract"
    assert result.evaluation.request.revision=="2"
    assert result.evaluation.request.context.request==request.question.request
    assert result.evaluation.requirements[0].evidence_state=="supplied"
    assert request.reconciliation.as_reference() in result.affected_dependencies
    assert request.declaration.as_reference() in result.affected_dependencies
    assert request.reconciliation.request.revision=="1" and len(request.reconciliation.request.observations)==1


def test_conflicting_answer_is_rejected_and_both_claims_are_retained_in_evaluation():
    result=validate_requirement_answer(answer_request(obs(),value=17))
    assert result.verdict=="rejected"
    assert result.evaluation.requirements[0].status=="conflict"
    assert len(result.evaluation.requirements[0].observations)==2


def test_missing_fact_needs_explicit_bound_resolution_without_erasing_the_unknown():
    missing=obs(value=None,status="unresolved",unresolved_reason="No declared dimension")
    request=answer_request(missing)
    assert validate_requirement_answer(request).verdict=="rejected"
    declared=request.declaration
    d=resolution([missing,declared],declared,evidence_references=request.answer.evidence_references)
    result=validate_requirement_answer(request.validated_replace(resolution_declaration=d))
    assert result.verdict=="accepted" and result.evaluation.requirements[0].value==16
    assert result.evaluation.requirements[0].observations[0].original.status=="unresolved"
    assert result.evaluation.requirements[0].comparison_status=="unresolved"


def test_explicit_answer_resolution_retains_all_conflicting_claims_and_previous_decisions():
    records=[obs(),obs("bom",17,sources=[source("bom")])]
    request=answer_request(*records,value=18)
    declaration=request.declaration
    decision=resolution([*records,declaration],declaration,evidence_references=request.answer.evidence_references)
    result=validate_requirement_answer(request.validated_replace(resolution_declaration=decision))
    assert result.verdict=="accepted" and result.evaluation.requirements[0].value==18
    r=result.evaluation.requirements[0]
    assert r.comparison_status=="conflict" and len(r.conflicting_observation_pairs)==3
    assert len(r.observations)==3 and r.observations[-1].handoff_status=="declared"
    assert result.evaluation.request.history[0].conflicting_observation_pairs


def test_unknown_observation_and_resolution_versions_and_duplicate_ids_are_rejected():
    with pytest.raises(ValidationError): obs(schema_version="work-instruction-requirements/2")
    with pytest.raises(ValidationError): req(obs(),obs())
    records=[obs()]
    with pytest.raises(ValidationError): req(*records,resolutions=[resolution(records,record_id=records[0].record_id)])
    with pytest.raises(ValidationError): resolution(records,schema_version="unsupported")


@pytest.mark.parametrize("fault",["question_id","question_revision","answer_request","source_revision","answer_value","answer_unit","answer_evidence", "wrong_owner","wrong_scope","stale_context","omitted_sources","verified","same_observation","same_revision","supersedes","boolean","wrong_resolution_provider"])
def test_invalid_answer_bindings_are_owner_rejections(fault):
    r=answer_request(obs())
    if fault=="question_id": r=r.validated_replace(answer=r.answer.validated_replace(question_id="other"))
    elif fault=="question_revision": r=r.validated_replace(answer=r.answer.validated_replace(question_revision="99"))
    elif fault=="answer_request": r=r.validated_replace(answer=r.answer.validated_replace(request=ref("other")))
    elif fault=="source_revision": r=r.validated_replace(answer=r.answer.validated_replace(source_bindings=[s.validated_replace(revision="B") for s in r.answer.source_bindings]))
    elif fault=="answer_value": r=r.validated_replace(answer=r.answer.validated_replace(value=17))
    elif fault=="answer_unit": r=r.validated_replace(answer=r.answer.validated_replace(unit="cm"))
    elif fault=="answer_evidence": r=r.validated_replace(answer=r.answer.validated_replace(evidence_references=[ref("other")]))
    elif fault=="wrong_owner": r=r.validated_replace(question=r.question.validated_replace(requesting_owner="wi_scene"))
    elif fault=="wrong_scope": r=r.validated_replace(question=r.question.validated_replace(affected=[dict(kind="part",object_id="other",field="diameter")]))
    elif fault=="stale_context": r=r.validated_replace(current_context=r.current_context.validated_replace(assembly_revision="B"))
    elif fault=="omitted_sources":
        r=r.validated_replace(question=r.question.validated_replace(source_bindings=[]),answer=r.answer.validated_replace(source_bindings=[]))
    elif fault=="verified": r=r.validated_replace(declaration=r.declaration.validated_replace(status="verified",verification_report=ref("owner-report")))
    elif fault=="same_observation": r=r.validated_replace(declaration=r.declaration.validated_replace(record_id="cad-diameter"))
    elif fault=="same_revision": r=r.validated_replace(proposed_revision="1")
    elif fault=="supersedes": r=r.validated_replace(answer=r.answer.validated_replace(supersedes_answer_id="missing-answer"))
    elif fault=="boolean": r=r.validated_replace(answer=r.answer.validated_replace(value=True))
    else:
        d=resolution([*r.reconciliation.request.observations,r.declaration],r.declaration,provider_id="other",evidence_references=r.answer.evidence_references)
        r=r.validated_replace(resolution_declaration=d)
    result=validate_requirement_answer(r)
    assert result.verdict=="rejected" and result.issues and result.evaluation is None
    assert result.request.answer==r.answer


def test_answer_result_roundtrip_and_tampered_verdict_detection():
    result=validate_requirement_answer(answer_request(obs(),value=17))
    assert RequirementAnswerResult.model_validate_json(result.model_dump_json()).fingerprint()==result.fingerprint()
    with pytest.raises(ValidationError): result.validated_replace(verdict="accepted",issues=[])


def test_shipped_requirements_schemas_and_examples():
    import work_instruction.assembly_requirements as module
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/"docs/ASSEMBLY_REQUIREMENTS_INDEX.json").read_text())
    for item in index["schemas"]:
        assert json.loads((root/item["path"]).read_text())==getattr(module,item["class"]).model_json_schema()
    for item in index["examples"]:
        record=getattr(module,item["class"]).model_validate_json((root/item["path"]).read_text())
        assert record.fingerprint()==item["record_sha256"]
