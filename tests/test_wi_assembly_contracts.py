"""Acceptance checks for the new contracts, independent of the legacy WI code."""
import hashlib
import json

import pytest
from pydantic import ValidationError

from work_instruction.assembly_contracts import (
    BomQuantity, InformationAnswer, InformationExchange, InformationRequest,
    InputSnapshot, InstructionRequest, OutputScope, Quantity, RequirementRecord,
    RecordReference, RigidPose, check_answer_binding, normalize_quantity,
)
from work_instruction.contract_core import canonical_json_bytes

A = "a"*64
B = "b"*64


def reference(record_id="request-1", revision="1", fingerprint=A):
    return dict(record_id=record_id,revision=revision,record_sha256=fingerprint)


def binding(source_id="bom-1", revision="A", content_sha256=A):
    return dict(source_id=source_id,revision=revision,content_sha256=content_sha256)


def source(source_id="bom-1", kind="bom"):
    return dict(source_id=source_id,revision="A",kind=kind,declared_format="csv" if kind=="bom" else "step",
                location=source_id,availability="available",content_sha256=A)


def pose(child="part-1"):
    return dict(parent_frame_id="world",child_frame_id=child,
                matrix=[1,0,0,10, 0,1,0,20, 0,0,1,30, 0,0,0,1])


def request_data():
    return dict(request_id="request-1",revision="1",run_id="run-1",attempt=0,
                assembly_id="assembly-1",assembly_revision="A",build_quantity=2,scope="Full supplied assembly",
                inputs=dict(sources=[source(),source("cad-1","cad")]),
                mode_inputs=dict(mode="cad_bom",bom_source_id="bom-1",cad_source_ids=["cad-1"]),
                output=dict(profile="diagnostic",destination="output/run-1",collision_policy="new_run_directory"),
                limits={})


def snapshot_data():
    return dict(sources=[source(),source("cad-1","cad")],
        bom_rows=[dict(row_id="row-1",source_id="bom-1",source_row_id="2",part_id="bolt",
                       quantity=dict(value=2,unit="piece",basis="run_total"))],
        occurrences=[dict(occurrence_id=f"bolt-{i}",definition_id="bolt",source_id="cad-1",
                          geometry_reference=f"solid-{i}",placement=pose(f"bolt-{i}")) for i in (1,2)],
        mappings=[dict(mapping_id=f"map-{i}",status="matched",occurrence_id=f"bolt-{i}",bom_row_ids=["row-1"],
                       source_bindings=[binding(),binding("cad-1")]) for i in (1,2)])


def question_data():
    return dict(question_id="question-1",revision="1",request=reference(),source_bindings=[binding()],
                requesting_owner="joining-specification",stage="joining",affected=[dict(kind="joint",object_id="joint-1")],
                question="Supply the specified tightening torque",expected_type="number",expected_unit="N*m",
                acceptance_basis="Applicable source-backed specification",blocking_scope="joint-1 planning")


def answer_data():
    return dict(answer_id="answer-1",question_id="question-1",question_revision="1",request=reference(),
                source_bindings=[binding()],value=12.0,unit="N*m",provider_id="provider-1",
                evidence_references=[reference("specification-1")])


def verdict(outcome="accepted"):
    return dict(owner_id="joining-specification",outcome=outcome,reason="Owner records its source check",
                evidence_references=[reference("owner-check")],
                revised_request=reference(revision="2",fingerprint=B) if outcome=="accepted" else None)


def output_data():
    return dict(request=reference(),requested_profile="validated_planning_draft",produced_profile="diagnostic",
                requested_completion="blocked",command_outcome="needs_information",engineering_completeness="incomplete",
                validation_scope="unassessed",search_quality="no_complete_candidate",coverage="blocked",
                document_integrity="passed",review="pending",publication="complete")


def test_minimum_request_has_no_manufacturing_route_machine_or_cost_dependency():
    data=request_data()
    request=InstructionRequest.model_validate(data)
    assert request.build_quantity==2
    assert request.limits.elapsed_seconds is None
    assert request.settings_input is None
    assert InstructionRequest.model_validate_json(request.model_dump_json())==request
    assert not any(key in request.model_dump() for key in ["routes","machines","costs"])


@pytest.mark.parametrize("change",[
    {"schema_version":"work-instruction-contracts/2"}, {"build_quantity":True},
    {"build_quantity":0},{"build_quantity":"2"},{"assembly_inputs":{}},
    {"attempt":-1},{"revision":" "},
])
def test_invalid_or_unknown_request_contract_is_rejected(change):
    with pytest.raises(ValidationError):InstructionRequest.model_validate({**request_data(),**change})


def test_modes_cannot_be_silently_mixed_or_fallback_to_different_sources():
    data=request_data();data["mode_inputs"]["prepared_source_id"]="prepared-1"
    with pytest.raises(ValidationError):InstructionRequest.model_validate(data)
    data=request_data();data["mode_inputs"]["cad_source_ids"]=["bom-1"]
    with pytest.raises(ValidationError):InstructionRequest.model_validate(data)


@pytest.mark.parametrize("mode",["prepared_search","prepared_candidate","manual_recipe","manual_worksheet"])
def test_non_cad_modes_keep_explicit_source_and_revision(mode):
    data=request_data();kind="prepared_input" if mode.startswith("prepared_") else mode
    data["inputs"]={"sources":[source("input-1",kind)]}
    data["mode_inputs"]=(dict(mode=mode,prepared_source_id="input-1",prepared_record=reference("prepared-1"))
                         if kind=="prepared_input" else dict(mode=mode,authored_source_id="input-1",authored_record=reference("authored-1")))
    record=InstructionRequest.model_validate(data)
    assert record.mode_inputs.mode==mode
    if kind!="prepared_input":
        data["output"]["profile"]="validated_planning_draft"
        with pytest.raises(ValidationError):InstructionRequest.model_validate(data)


def test_unreadable_sources_are_representable_without_fabricated_hashes():
    data=request_data();data["inputs"]["sources"][1].update(availability="unavailable",content_sha256=None,issue="Missing package file")
    record=InstructionRequest.model_validate(data)
    assert record.inputs.sources[1].content_sha256 is None
    data["inputs"]["sources"][1].pop("issue")
    with pytest.raises(ValidationError):InstructionRequest.model_validate(data)


def test_record_hash_is_deterministic_order_sensitive_and_distinct_from_source_hash():
    data=request_data()
    first=InstructionRequest.model_validate(data)
    reordered=InstructionRequest.model_validate(dict(reversed(list(data.items()))))
    assert first.fingerprint()==reordered.fingerprint()
    assert first.fingerprint()==InstructionRequest.model_validate_json(first.model_dump_json()).fingerprint()
    assert first.fingerprint()!=hashlib.sha256(first.model_dump_json().encode()).hexdigest()
    data["inputs"]["sources"][0]["content_sha256"]=B
    assert first.fingerprint()!=InstructionRequest.model_validate(data).fingerprint()
    assert canonical_json_bytes({"a":-0.0})==canonical_json_bytes({"a":0.0})
    assert canonical_json_bytes([1,2])!=canonical_json_bytes([2,1])
    with pytest.raises(ValueError):canonical_json_bytes({"value":float("nan")})


def test_record_reference_requires_explicit_digest_and_known_encoding():
    with pytest.raises(ValidationError):RecordReference(record_id="record",revision="1")
    with pytest.raises(ValidationError):RecordReference(**reference(),fingerprint_version="unknown/9")
    ref=RecordReference.model_validate(reference())
    assert ref.record_sha256==A and callable(ref.fingerprint)


def test_records_and_nested_collections_do_not_mutate_supplied_inputs():
    data=request_data();record=InstructionRequest.model_validate(data)
    original=record.fingerprint()
    data["inputs"]["sources"][0]["revision"]="changed externally"
    assert record.fingerprint()==original
    assert isinstance(record.inputs.sources,tuple)
    with pytest.raises(ValidationError):record.build_quantity=9
    with pytest.raises(ValidationError):record.inputs.sources[0].revision="changed"
    with pytest.raises(ValidationError):record.validated_replace(build_quantity=0)
    assert record.validated_replace(revision="2").fingerprint()!=original


@pytest.mark.parametrize("kind,value,unit,target,expected",[
    ("length",2.0,"inch","mm",50.8),("force",1.0,"kN","N",1000.0),
    ("pressure",1.0,"bar","Pa",100000.0),("torque",2.0,"N*m","N*m",2.0),
    ("temperature",0.0,"degC","K",273.15),("friction",0.25,"1","dimensionless",0.25),
])
def test_unit_conversion_reuses_upstream_owner_and_retains_meaning(kind,value,unit,target,expected):
    original=Quantity(value=value,unit=unit,quantity_kind=kind)
    normalized=normalize_quantity(original,target)
    assert normalized.original==original
    assert normalized.normalized.value==pytest.approx(expected)
    assert normalized.normalized.quantity_kind==kind
    assert normalized.validation_scope=="units_only"


@pytest.mark.parametrize("value",[True,float("inf"),float("nan"),"2"])
def test_quantity_rejects_booleans_nonfinite_values_and_implicit_string_numbers(value):
    with pytest.raises(ValidationError):Quantity(value=value,unit="mm",quantity_kind="length")


def test_incompatible_units_do_not_become_engineering_values():
    with pytest.raises(ValueError):normalize_quantity(Quantity(value=3.0,unit="kg",quantity_kind="length"),"mm")
    with pytest.raises(ValueError):normalize_quantity(Quantity(value=3.0,unit="unknown_unit",quantity_kind="length"))


def test_total_run_quantities_are_not_scaled_and_unknown_basis_stays_explicit():
    data=request_data();data["inputs"]=snapshot_data()
    record=InstructionRequest.model_validate(data)
    assert record.build_quantity==2
    assert record.inputs.bom_rows[0].quantity.value==2
    unknown=BomQuantity(value=None,unit=None,basis="unresolved",issue="Quantity not supplied")
    assert unknown.value is None
    with pytest.raises(ValidationError):BomQuantity(value=None,unit=None,basis="unresolved")


def test_identical_fasteners_keep_separate_occurrence_ids_and_shared_bom_row():
    snapshot=InputSnapshot.model_validate(snapshot_data())
    assert [x.occurrence_id for x in snapshot.occurrences]==["bolt-1","bolt-2"]
    assert {x.definition_id for x in snapshot.occurrences}=={"bolt"}
    assert len(snapshot.mappings)==2


@pytest.mark.parametrize("fault",["duplicate_occurrence","missing_parent","cycle","unknown_row","duplicate_mapping","stale_hash","missing_cad_binding","missing_source_dependency"])
def test_scene_reference_and_stale_mapping_errors_are_not_silently_repaired(fault):
    data=snapshot_data()
    if fault=="duplicate_occurrence":data["occurrences"][1]["occurrence_id"]="bolt-1"
    elif fault=="missing_parent":data["occurrences"][0]["parent_occurrence_id"]="missing"
    elif fault=="cycle":
        data["occurrences"][0]["parent_occurrence_id"]="bolt-2";data["occurrences"][1]["parent_occurrence_id"]="bolt-1"
    elif fault=="unknown_row":data["mappings"][0]["bom_row_ids"]=["missing"]
    elif fault=="duplicate_mapping":data["mappings"][1]["occurrence_id"]="bolt-1"
    elif fault=="stale_hash":data["mappings"][0]["source_bindings"][0]["content_sha256"]=B
    elif fault=="missing_cad_binding":data["mappings"][0]["source_bindings"]=[binding()]
    else:data["sources"][0]["dependency_source_ids"]=["missing"]
    with pytest.raises(ValidationError):InputSnapshot.model_validate(data)


def test_conflicting_association_is_retained_with_its_issue():
    data=snapshot_data();data["mappings"][0].update(status="conflicting",issue="CAD quantity disagrees with BOM")
    record=InputSnapshot.model_validate(data)
    assert record.mappings[0].status=="conflicting"
    assert record.mappings[0].issue=="CAD quantity disagrees with BOM"


@pytest.mark.parametrize("fault",["scale","reflection","projective","wrong_unit","wrong_frame","nonfinite"])
def test_pose_checks_reject_incompatible_frames_without_moving_geometry(fault):
    data=pose()
    if fault=="scale":data["matrix"][0]=2
    elif fault=="reflection":data["matrix"][0]=-1
    elif fault=="projective":data["matrix"][15]=0
    elif fault=="wrong_unit":data["translation_unit"]="m"
    elif fault=="wrong_frame":data["child_frame_id"]="world"
    else:data["matrix"][3]=float("nan")
    with pytest.raises(ValidationError):RigidPose.model_validate(data)


def test_pose_roundtrip_preserves_mm_translation_and_column_vector_convention():
    record=RigidPose.model_validate(pose())
    assert tuple(record.matrix[i] for i in (3,7,11))==(10,20,30)
    assert record.translation_unit=="mm"
    assert RigidPose.model_validate_json(record.model_dump_json())==record


def test_answer_submission_stays_pending_and_cannot_supply_approval_fields():
    question=question_data();answer=answer_data()
    exchange=InformationExchange(question=question,state="answered_pending_validation",answer=answer)
    assert exchange.verdict is None
    answer["verified"]=True
    with pytest.raises(ValidationError):InformationAnswer.model_validate(answer)
    with pytest.raises(ValidationError):InformationExchange(question=question,state="accepted",answer=answer_data())


@pytest.mark.parametrize("fault",["question","request_revision","source_hash","unit","type"])
def test_stale_or_incompatible_answers_cannot_enter_accepted_or_pending_state(fault):
    answer=answer_data()
    if fault=="question":answer["question_id"]="other"
    elif fault=="request_revision":answer["request"]["revision"]="old"
    elif fault=="source_hash":answer["source_bindings"][0]["content_sha256"]=B
    elif fault=="unit":answer["unit"]="kg"
    else:answer["value"]=True
    for state in ["answered_pending_validation","accepted"]:
        with pytest.raises(ValidationError):
            InformationExchange(question=question_data(),state=state,answer=answer,verdict=verdict() if state=="accepted" else None)
    rejected=InformationExchange(question=question_data(),state="rejected",answer=answer,verdict=verdict("rejected"))
    assert rejected.state=="rejected"


def test_accepted_answer_requires_original_owner_and_new_request_revision():
    exchange=InformationExchange(question=question_data(),state="accepted",answer=answer_data(),verdict=verdict())
    assert exchange.question.request.revision=="1"
    assert exchange.verdict.revised_request.revision=="2"
    for updates in [dict(owner_id="renderer"),dict(revised_request=reference()),dict(revised_request=reference("other-request","2",B))]:
        with pytest.raises(ValidationError):
            InformationExchange(question=question_data(),state="accepted",answer=answer_data(),verdict={**verdict(),**updates})


def test_equivalent_supplied_units_are_checked_without_rewriting_the_answer():
    q=question_data();q["expected_unit"]="mm";a=answer_data();a.update(value=2.0,unit="cm")
    answer=InformationAnswer.model_validate(a)
    check_answer_binding(InformationRequest.model_validate(q),answer)
    assert answer.value==2 and answer.unit=="cm"


def test_superseded_question_retains_successor_reference():
    with pytest.raises(ValidationError):InformationExchange(question=question_data(),state="superseded")
    record=InformationExchange(question=question_data(),state="superseded",superseding_question=reference("question-1","2",B))
    assert record.superseding_question.revision=="2"
    with pytest.raises(ValidationError):
        InformationExchange(question=question_data(),state="superseded",superseding_question=reference("question-1"))
    with pytest.raises(ValidationError):
        InformationExchange(question=question_data(),state="superseded",verdict=verdict(),
                            superseding_question=reference("question-1","2",B))


def requirement_data():
    return dict(requirement_id="pre-use-check",revision="1",owner_id="safety-controls",
                affected=[dict(kind="action",object_id="use-tool")],applicability="applicable",
                applicability_basis="Supplied equipment instruction",required_for="execution",due_stage="before-use",
                due_action_id="use-tool",acceptance_basis="Required recorded pre-use check",evidence_state="required",blocking_scope="physical tool use")


def test_future_condition_remains_required_instead_of_becoming_verified():
    requirement=RequirementRecord.model_validate(requirement_data())
    assert requirement.required_for=="execution" and requirement.evidence_state=="required"
    assert requirement.evidence_references==()
    with pytest.raises(ValidationError):requirement.validated_replace(evidence_state="verified")
    with pytest.raises(ValidationError):requirement.validated_replace(required_for="unresolved")
    unresolved=requirement.validated_replace(required_for="unresolved",unresolved_reason="Owner classification pending")
    assert unresolved.required_for=="unresolved"


def test_successful_diagnostic_publication_does_not_complete_validated_request():
    output=OutputScope.model_validate(output_data())
    assert output.publication=="complete" and output.requested_completion=="blocked"
    with pytest.raises(ValidationError):output.validated_replace(requested_completion="complete",gate_report=reference("gate-report"))
    assert output.release_authorized is False
    with pytest.raises(ValidationError):output.validated_replace(release_authorized=True)


def test_complete_validated_draft_keeps_pending_review_and_open_execution_conditions():
    data=output_data();data.update(produced_profile="validated_planning_draft",requested_completion="complete",
        command_outcome="budget_limited",engineering_completeness="complete",validation_scope="declared_model",
        search_quality="best_complete_unproven",coverage="complete_draft",gate_report=reference("owner-gates"),
        open_execution_requirement_ids=["pre-use-check"])
    output=OutputScope.model_validate(data)
    assert output.review=="pending" and output.open_execution_requirement_ids==("pre-use-check",)
    assert output.release_authorized is False
    for changes in [dict(coverage="blocked"),dict(document_integrity="failed"),dict(publication="failed"),
                    dict(gate_report=None),dict(search_quality="optimal_declared_model"),dict(search_quality="no_complete_candidate")]:
        with pytest.raises(ValidationError):output.validated_replace(**changes)


def test_manual_draft_preserves_unassessed_physics_and_requires_document_gate():
    data=output_data();data.update(requested_profile="authored_manual_draft",produced_profile="authored_manual_draft",
        requested_completion="complete",command_outcome="succeeded",engineering_completeness="unassessed",
        search_quality="not_run",coverage="not_checked",gate_report=reference("manual-gates"))
    output=OutputScope.model_validate(data)
    assert output.validation_scope=="unassessed" and output.coverage=="not_checked"
    with pytest.raises(ValidationError):output.validated_replace(gate_report=None)


def test_schema_is_exportable_and_does_not_import_the_manufacturing_runner():
    import os
    from pathlib import Path
    import subprocess
    import sys
    schema=InstructionRequest.model_json_schema()
    assert "discriminator" in schema["properties"]["mode_inputs"]
    json.dumps(schema,allow_nan=False)
    subprocess.run([sys.executable,"-B","-c",
        "from work_instruction.assembly_contracts import InstructionRequest; import sys; "
        "assert 'routing_requirements' not in sys.modules; assert 'run_workflow' not in sys.modules"],
        cwd=Path(__file__).resolve().parents[1],env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1"},check=True)


def test_source_owned_identifiers_keep_unicode_and_internal_spaces():
    data=snapshot_data()
    data["bom_rows"][0]["part_id"]="Boulon M6 - occurrence type"
    data["occurrences"][0]["definition_id"]="Boulon M6 - occurrence type"
    snapshot=InputSnapshot.model_validate(data)
    assert snapshot.bom_rows[0].part_id=="Boulon M6 - occurrence type"
