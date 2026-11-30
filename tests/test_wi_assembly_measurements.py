"""Acceptance tests for the WI boundary of the existing unit engine."""
import json
import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from work_instruction.assembly_contracts import RecordReference, SourcedQuantity, UnresolvedQuantity
from work_instruction.assembly_measurements import (
    ArithmeticRequest, ArithmeticResult, ConversionRequest, ConversionResult,
    MeasurementAttribution, MeasurementObservation, PoseConversionResult, QuantityTarget,
    SourcePose, assembly_target, calculate_measurement, convert_measurement, normalize_pose_units,
)


def reference(name="source-specification", revision="A", digest="a"):
    return RecordReference(record_id=name, revision=revision, record_sha256=digest*64)


def attribution(**updates):
    data=dict(subject_id="motor-1", role="declared_dimension", purpose="physical_value",
              basis="One supplied occurrence", sources=[reference()], evidence_status="declared")
    data.update(updates)
    return MeasurementAttribution(**data)


def observation(value=1, unit="inch", kind="length", **updates):
    data=dict(record_id="observation-1", revision="1", value=value, unit=unit, quantity_kind=kind,
              attribution=attribution())
    data.update(updates)
    return MeasurementObservation(**data)


def request(value=1, unit="inch", kind="length", target_unit="mm", **updates):
    return ConversionRequest(record_id="conversion-1", revision="1", observation=observation(value,unit,kind,**updates),
                             target=QuantityTarget(quantity_kind=kind or "length", unit=target_unit))


def arithmetic(left=None, right=None, operation="add", kind="length", unit="mm", **updates):
    data=dict(record_id="calculation-1", revision="1", left=left or observation(1,"m"),
              right=right or observation(200,"mm",record_id="observation-2"), operation=operation,
              target=QuantityTarget(quantity_kind=kind,unit=unit), result_subject_id="motor-1",
              result_role="declared_dimension", result_purpose="physical_value", result_basis="One supplied occurrence")
    data.update(updates)
    return ArithmeticRequest(**data)


def source_pose(unit="inch", **updates):
    data=dict(record_id="source-pose-1", revision="1", parent_frame_id="world", child_frame_id="motor-frame",
              supplied_translation_unit=unit, matrix=[0,-1,0,1, 1,0,0,2, 0,0,1,-3, 0,0,0,1], attribution=attribution())
    data.update(updates)
    return SourcePose(**data)


@pytest.mark.parametrize("kind,value,unit,target,expected",[
    ("length",1,"inch","mm",25.4), ("length",25.4,"mm","m",0.0254),
    ("angle",math.pi,"radian","degree",180), ("duration",2,"minute","s",120),
    ("force",1,"kN","N",1000), ("pressure",1,"bar","Pa",100000),
    ("temperature",32,"degF","degC",0), ("temperature_difference",10,"delta_degC","delta_degF",18),
    ("friction",25,"%","dimensionless",0.25), ("ratio",50,"%","dimensionless",0.5),
    ("torque",1000,"N*mm","N*m",1), ("energy",1,"kWh","J",3600000),
    ("count",2,"pcs","piece",2), ("mass",1000,"g","kg",1),
    ("area",1,"m**2","mm**2",1000000), ("volume",1,"L","mm**3",1000000),
    ("density",1,"g/cm**3","kg/m**3",1000), ("speed",1,"m/s","mm/s",1000),
    ("acceleration",1,"m/s**2","mm/s**2",1000),
])
def test_explicit_conversion_preserves_quantity_meaning_and_originals(kind,value,unit,target,expected):
    req=request(value,unit,kind,target)
    result=convert_measurement(req)
    assert result.status=="normalized" and not result.issues
    assert result.quantity.normalized.value==pytest.approx(expected)
    assert result.quantity.normalized.quantity_kind==kind
    assert result.quantity.original.value==value and result.quantity.original.unit==unit
    assert result.request.observation.attribution==req.observation.attribution
    assert result.quantity.conversion_schema=="stonair-measurements-2"
    assert result.validation_scope=="units_only" and result.engineering_suitability=="not_assessed"


@pytest.mark.parametrize("kind,unit",[("length","mm"),("angle","degree"),("duration","s")])
def test_assembly_targets_are_explicit_versioned_conventions(kind,unit):
    target=assembly_target(kind)
    assert target.unit==unit and target.convention=="assembly-mm-degree-second/1"
    with pytest.raises(ValidationError): target.validated_replace(unit="kg")


def test_no_new_specialist_target_or_engineering_value_is_guessed():
    with pytest.raises(ValueError,match="explicit QuantityTarget"): assembly_target("torque")
    with pytest.raises(ValidationError): ConversionRequest(record_id="x",revision="1",observation=observation())


@pytest.mark.parametrize("field,code",[("value","missing_value"),("unit","missing_unit"),("quantity_kind","missing_quantity_kind")])
def test_missing_inputs_are_unresolved_and_never_filled_from_target(field,code):
    req=request().validated_replace(observation=observation().validated_replace(**{field:None}))
    result=convert_measurement(req)
    assert result.status=="unresolved" and result.quantity is None
    assert result.issues[0].code==code


def test_all_missing_scalar_fields_are_reported_together():
    result=convert_measurement(request(None,None,None))
    assert {i.code for i in result.issues}=={"missing_value","missing_unit","missing_quantity_kind"}
    assert result.quantity is None


@pytest.mark.parametrize("source_kind,target_kind,unit",[("torque","energy","N*m"),("ratio","angle","dimensionless"),
    ("angle","ratio","degree"),("count","ratio","piece"),("temperature","temperature_difference","K"),("friction","ratio","dimensionless")])
def test_equal_dimensions_do_not_allow_quantity_meanings_to_be_renamed(source_kind,target_kind,unit):
    req=request(1,unit,source_kind,unit).validated_replace(target=QuantityTarget(quantity_kind=target_kind,unit=unit))
    result=convert_measurement(req)
    assert result.quantity is None and result.issues[0].code=="incompatible_meaning"


@pytest.mark.parametrize("kind,unit,target,value",[("length","kg","mm",1),("length","unknown_units","mm",1),
    ("temperature_difference","degC","K",1),("temperature","K","delta_degC",1),("count","dimensionless","piece",1),
    ("temperature","degC","K",-274),("length","km","mm",1e308),("length","m**99999","mm",1)])
def test_invalid_units_offsets_dimensions_and_overflow_return_diagnostics(kind,unit,target,value):
    result=convert_measurement(request(value,unit,kind,target))
    assert result.status=="unresolved" and result.quantity is None
    assert result.issues[0].code=="unit_conversion_error"


@pytest.mark.parametrize("bad",[True,"1",float("nan"),float("inf")])
def test_scalar_types_remain_strict(bad):
    with pytest.raises(ValidationError): observation(value=bad)


@pytest.mark.parametrize("representation",["range","uncertainty","unsupported"])
def test_ranges_and_uncertainty_are_preserved_without_scalar_reduction(representation):
    original=observation(value=None,representation=representation,supplied_expression="10 +/- 0.5 mm",unresolved_reason="Tolerance distribution is unspecified")
    result=convert_measurement(request().validated_replace(observation=original))
    assert result.issues[0].code=="unsupported_representation" and result.quantity is None
    assert result.request.observation.supplied_expression=="10 +/- 0.5 mm"
    assert result.request.observation.unresolved_reason=="Tolerance distribution is unspecified"
    with pytest.raises(ValidationError): original.validated_replace(value=10)


@pytest.mark.parametrize("purpose",["physical_value","numerical_roundoff","manufacturing_tolerance","required_clearance","uncertainty"])
def test_numerical_roundoff_tolerance_and_clearance_keep_their_distinct_roles(purpose):
    result=convert_measurement(request(attribution=attribution(purpose=purpose)))
    assert result.request.observation.attribution.purpose==purpose
    assert result.engineering_suitability=="not_assessed"


@pytest.mark.parametrize("status",["inferred","proposed","declared","verified","conflicting","unresolved","rejected"])
def test_unit_conversion_does_not_upgrade_evidence_status(status):
    attr=attribution(evidence_status=status,verification_report=reference("owner-report") if status=="verified" else None)
    result=convert_measurement(request(attribution=attr))
    assert result.status=="normalized"
    assert result.request.observation.attribution.evidence_status==status
    assert result.validation_scope=="units_only"


def test_verified_label_needs_its_original_owner_report():
    with pytest.raises(ValidationError,match="verification report"): attribution(evidence_status="verified")


def test_sourced_contract_adapter_preserves_field_sources_and_unresolved_details():
    scalar=SourcedQuantity(name="clearance",value=dict(value=2,unit="mm",quantity_kind="length"),sources=[reference()])
    args=dict(record_id="observed-clearance",revision="1",subject_id="motor-1",role="installation_clearance",
              purpose="required_clearance",basis="Supplied installation specification",evidence_status="declared")
    result=MeasurementObservation.from_sourced_quantity(scalar,**args)
    assert result.source_field=="clearance" and result.attribution.sources==scalar.sources
    unresolved=scalar.validated_replace(value=UnresolvedQuantity(representation="range",quantity_kind="length",unit="mm",
        supplied_expression="1..3",unresolved_reason="Owner must resolve the required range semantics"))
    result=MeasurementObservation.from_sourced_quantity(unresolved,**args)
    assert result.value is None and result.supplied_expression=="1..3"
    assert result.unresolved_reason==unresolved.value.unresolved_reason


def test_repeat_conversion_uses_the_original_and_does_not_rescale_normalized_results():
    req=request(); first=convert_measurement(req); second=convert_measurement(req)
    assert first.fingerprint()==second.fingerprint()
    assert second.quantity.normalized.value==pytest.approx(25.4)
    with pytest.raises(ValidationError): req.validated_replace(observation=first.quantity.normalized)
    with pytest.raises(ValidationError): req.validated_replace(observation=first.model_dump(mode="json"))


@pytest.mark.parametrize("operation,expected",[("add",1200),("subtract",800)])
def test_addition_subtraction_delegate_to_upstream_with_matching_attribution(operation,expected):
    result=calculate_measurement(arithmetic(operation=operation))
    assert result.quantity.value==pytest.approx(expected)
    assert result.quantity.quantity_kind=="length"
    assert result.evidence_status=="derived_unverified" and result.unit_engine_version=="stonair-measurements-2"


def test_explicit_multiplication_and_division_preserve_operands_and_declared_result_kind():
    left=observation(10,"N","force",attribution=attribution(role="force"))
    right=observation(2,"m","length",record_id="distance",attribution=attribution(role="distance"))
    result=calculate_measurement(arithmetic(left,right,"multiply","energy","J",result_role="work",result_basis="Explicit supplied dimensional operation"))
    assert result.quantity.value==20 and result.quantity.quantity_kind=="energy"
    assert result.request.left.attribution.role=="force" and result.request.right.attribution.role=="distance"
    speed=calculate_measurement(arithmetic(observation(10,"m"),observation(2,"s","duration",record_id="duration"),"divide","speed","m/s"))
    assert speed.quantity.value==5
    assert speed.validation_scope=="dimensional_arithmetic_only"


@pytest.mark.parametrize("field",["subject_id","role","purpose","basis"])
def test_addition_rejects_mismatched_or_relabeled_measurement_roles(field):
    value="numerical_roundoff" if field=="purpose" else "different"
    right=observation(1,"m",attribution=attribution(**{field:value}))
    result=calculate_measurement(arithmetic(right=right))
    assert result.quantity is None and any(i.code=="metadata_mismatch" for i in result.issues)
    result=calculate_measurement(arithmetic(**{f"result_{field}":value}))
    assert result.quantity is None and any(i.code=="metadata_mismatch" for i in result.issues)


def test_arithmetic_cannot_conflate_friction_ratio_or_torque_energy():
    result=calculate_measurement(arithmetic(observation(0.1,"dimensionless","friction"),observation(0.2,"dimensionless","ratio"),"add","friction","dimensionless"))
    assert result.quantity is None and any(i.code=="incompatible_meaning" for i in result.issues)
    result=calculate_measurement(arithmetic(observation(1,"N*m","torque"),observation(2,"J","energy"),"add","torque","N*m"))
    assert result.quantity is None


@pytest.mark.parametrize("fault",["zero_division","wrong_result_dimension","absolute_temperature","unknown_unit","unsupported_operand"])
def test_invalid_dimensional_arithmetic_is_explicitly_unresolved(fault):
    req=arithmetic()
    if fault=="zero_division": req=arithmetic(observation(1,"m"),observation(0,"s","duration"),"divide","speed","m/s")
    elif fault=="wrong_result_dimension": req=arithmetic(operation="multiply",kind="mass",unit="kg")
    elif fault=="absolute_temperature": req=arithmetic(observation(300,"K","temperature"),observation(300,"K","temperature"),kind="temperature",unit="K")
    elif fault=="unknown_unit": req=arithmetic(right=observation(1,"mystery"))
    else: req=arithmetic(right=observation(None,"mm",representation="range",supplied_expression="1..3"))
    result=calculate_measurement(req)
    assert result.status=="unresolved" and result.quantity is None and result.issues


@pytest.mark.parametrize("state",["unresolved","conflicting","rejected"])
def test_arithmetic_does_not_silently_combine_unresolved_evidence(state):
    result=calculate_measurement(arithmetic(right=observation(1,"m",attribution=attribution(evidence_status=state))))
    assert result.quantity is None and any(i.code=="unresolved_evidence" for i in result.issues)


def test_conflicting_source_revisions_block_arithmetic_without_erasing_inputs():
    right=observation(1,"m",attribution=attribution(sources=[reference(revision="B",digest="b")]))
    result=calculate_measurement(arithmetic(right=right))
    assert result.quantity is None and any(i.code=="conflicting_sources" for i in result.issues)
    assert result.request.left.attribution.sources[0].revision=="A"
    assert result.request.right.attribution.sources[0].revision=="B"


def test_verified_operands_do_not_make_the_calculated_result_verified():
    attr=attribution(evidence_status="verified",verification_report=reference("verification"))
    result=calculate_measurement(arithmetic(left=observation(1,"m",attribution=attr),right=observation(2,"m",record_id="second-observation",attribution=attr)))
    assert result.status=="calculated" and result.evidence_status=="derived_unverified"
    with pytest.raises(ValidationError): result.validated_replace(evidence_status="verified")


@pytest.mark.parametrize("unit,factor",[("inch",25.4),("m",1000),("mm",1)])
def test_pose_adapter_only_scales_translation_and_keeps_frames_rotation_and_provenance(unit,factor):
    source=source_pose(unit); result=normalize_pose_units(source)
    assert result.status=="normalized" and result.pose.translation_unit=="mm"
    assert [result.pose.matrix[i] for i in (3,7,11)]==pytest.approx([factor,2*factor,-3*factor])
    assert all(result.pose.matrix[i]==source.matrix[i] for i in range(16) if i not in (3,7,11))
    assert (result.pose.parent_frame_id,result.pose.child_frame_id)==(source.parent_frame_id,source.child_frame_id)
    assert result.source.attribution==source.attribution
    assert result.validation_scope=="translation_units_only"
    assert normalize_pose_units(source).fingerprint()==result.fingerprint()
    with pytest.raises(ValidationError): normalize_pose_units(result.pose)


@pytest.mark.parametrize("unit,code",[(None,"missing_unit"),("kg","unit_conversion_error"),("mystery","unit_conversion_error")])
def test_pose_source_units_are_never_guessed(unit,code):
    result=normalize_pose_units(source_pose(unit))
    assert result.pose is None and result.issues[0].code==code


@pytest.mark.parametrize("fault",["reflection","scale","last_row","same_frame","left_handed","clearance_role"])
def test_invalid_source_pose_is_rejected_before_conversion(fault):
    data=source_pose().model_dump(mode="json")
    if fault=="reflection": data["matrix"]=[-1,0,0,1, 0,1,0,2, 0,0,1,3, 0,0,0,1]
    elif fault=="scale": data["matrix"][1]=-2
    elif fault=="last_row": data["matrix"][15]=2
    elif fault=="same_frame": data["child_frame_id"]=data["parent_frame_id"]
    elif fault=="left_handed": data["convention"]="left_handed"
    else: data["attribution"]["purpose"]="required_clearance"
    with pytest.raises(ValidationError): SourcePose.model_validate(data)


@pytest.mark.parametrize("factory",[lambda:convert_measurement(request()),lambda:calculate_measurement(arithmetic()),lambda:normalize_pose_units(source_pose())])
def test_results_roundtrip_and_reject_tampered_values_and_versions(factory):
    result=factory(); cls=type(result)
    assert cls.model_validate_json(result.model_dump_json()).fingerprint()==result.fingerprint()
    data=result.model_dump(mode="json")
    if isinstance(result,ConversionResult): data["quantity"]["normalized"]["value"]=999
    elif isinstance(result,ArithmeticResult): data["quantity"]["value"]=999
    else: data["pose"]["matrix"][3]=999
    with pytest.raises(ValidationError): cls.model_validate(data)
    data=result.model_dump(mode="json"); data["schema_version"]="work-instruction-measurements/99"
    with pytest.raises(ValidationError): cls.model_validate(data)
    with pytest.raises(ValidationError): result.status="unresolved"


def test_pose_result_rejects_frame_and_rotation_changes_even_when_units_match():
    result=normalize_pose_units(source_pose()); data=result.model_dump(mode="json")
    data["pose"]["child_frame_id"]="other-frame"
    with pytest.raises(ValidationError,match="original frame"): PoseConversionResult.model_validate(data)


def test_valid_zero_negative_zero_and_no_mutable_nested_provenance():
    data=request(0).model_dump(mode="json"); result=convert_measurement(data)
    original=result.fingerprint(); data["observation"]["attribution"]["sources"][0]["revision"]="changed"
    assert result.fingerprint()==original and result.quantity.normalized.value==0
    minus=convert_measurement(request(-0.0))
    assert minus.fingerprint()==result.fingerprint()
    with pytest.raises(ValidationError): result.request.observation.attribution.sources[0].revision="changed"


def test_stored_observation_fingerprint_changes_with_relevant_source_and_purpose():
    source=observation(); before=source.fingerprint()
    assert source.validated_replace(attribution=attribution(sources=[reference(revision="B")])).fingerprint()!=before
    assert source.validated_replace(attribution=attribution(purpose="required_clearance")).fingerprint()!=before


def test_shipped_measurement_schemas_and_examples():
    import work_instruction.assembly_measurements as module
    root=Path(__file__).resolve().parents[1]
    index=json.loads((root/"docs/ASSEMBLY_MEASUREMENTS_INDEX.json").read_text())
    for entry in index["schemas"]:
        assert json.loads((root/entry["path"]).read_text())==getattr(module,entry["class"]).model_json_schema()
    for entry in index["examples"]:
        record=getattr(module,entry["class"]).model_validate_json((root/entry["path"]).read_text())
        assert record.fingerprint()==entry["record_sha256"]


@pytest.mark.parametrize("change",[{"value":2},{"revision":"2"},{"unit":"mm"}])
def test_arithmetic_rejects_two_definitions_of_one_observation(change):
    left=observation(1,"m")
    right=left.validated_replace(**change)
    result=calculate_measurement(arithmetic(left,right))
    assert result.status=="unresolved"
    assert any(i.code=="conflicting_sources" for i in result.issues)
    assert result.request.left==left and result.request.right==right


def test_same_observation_can_be_used_twice_when_its_full_identity_matches():
    original=observation(1,"m")
    result=calculate_measurement(arithmetic(original,original))
    assert result.quantity.value==2000


@pytest.mark.parametrize("change",[{"revision":"B"},{"record_sha256":"b"*64}])
def test_arithmetic_checks_verification_report_revisions_and_hashes(change):
    report=reference("verification")
    left=observation(1,"m",attribution=attribution(evidence_status="verified",verification_report=report))
    right=observation(2,"m",record_id="other",attribution=attribution(evidence_status="verified",verification_report=report.validated_replace(**change)))
    result=calculate_measurement(arithmetic(left,right))
    assert result.status=="unresolved" and any(i.code=="conflicting_sources" for i in result.issues)


def test_explicit_unresolved_reason_blocks_arithmetic_even_with_a_declared_scalar():
    pending=observation(1,"m",unresolved_reason="Applicability still needs owner resolution")
    assert convert_measurement(request().validated_replace(observation=pending)).status=="normalized"
    result=calculate_measurement(arithmetic(left=pending))
    assert result.status=="unresolved" and any(i.code=="unresolved_evidence" for i in result.issues)
