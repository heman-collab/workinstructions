"""Whole-joint declaration validation against stored current owner evidence."""
import json
from pathlib import Path

import pytest
import joining_engineering_calculations as calc
import joining_tooling_requirements as tooling
from work_instruction import assembly_joint_rules as rules
from work_instruction.assembly_measurements import QuantityTarget
import test_wi_joining_tooling_requirements as samples
import test_wi_joining_engineering_calculations as arithmetic


def specification(base):
    job = base.jobs[0]
    observation = job.operating_requirements[0].setting
    source = next(s for s in base.context.sources if s.source_id == "engineering-source")
    return rules.JoiningSpecification(record_id="specification", revision="1", joint_id=job.joint_id,
        query_ids=job.query_ids, occurrence_ids=job.occurrence_ids, method="mechanical_fastening", method_status="declared",
        source_bindings=(source,), evidence=(samples.ref("engineering-record"),), intended_behavior="detachable",
        behavior_evidence=(samples.ref("engineering-record"),), hardware=(rules.HardwareAllocation(occurrence_id=job.occurrence_ids[0],
            role="bolt", evidence=(samples.ref("engineering-record"),)),),
        fields=(rules.SpecificationField(record_id="torque-field", revision="1", name="torque", measurement=observation,
            status="declared", basis="Supplied torque specification", evidence=(samples.ref("engineering-record"),)),),
        requirements=(rules.RequiredSpecification(name="torque", kind="quantity", tool_setting=True, target=QuantityTarget(unit="N*m", quantity_kind="torque"), evidence=(samples.ref("engineering-record"),)),),
        requirements_complete=True, requirements_basis=(samples.ref("engineering-record"),),
        tooling=rules.ToolingAcceptance(required=True, selected_tool_required=False, access_required_now=False,
            availability_required_now=True, calibration_required_now=True, evidence=(samples.ref("engineering-record"),)))


def request(*, tool=True, transform=None, calculations=False):
    base = samples.request(calculations=calculations)
    spec = specification(base)
    if transform: spec = transform(spec)
    job = base.jobs[0].validated_replace(specification=spec.as_reference(), joint_id=spec.joint_id,
        query_ids=spec.query_ids, occurrence_ids=spec.occurrence_ids, method=spec.method,
        operating_requirements=tuple(r.validated_replace(setting=next(f.measurement for f in spec.fields if f.name == r.role)) for r in base.jobs[0].operating_requirements) if spec.fields and any(f.name == "torque" and f.measurement for f in spec.fields) else ())
    base = samples.update(base, jobs=(job,))
    tools = tooling.tooling_handoff(tooling.suggest_tools(base), base, rules.BUBBLE_NAME) if tool else None
    calculated = calc.calculation_handoff(base.calculations.result, base.calculations.result.request, rules.BUBBLE_NAME) if calculations else None
    parent = tools.result.request.context if tools else base.connections.request.context
    # Engineering package bindings are retained even without a tooling parent.
    parent = parent.validated_replace(sources=base.context.sources, dependencies=base.context.dependencies)
    context = samples.context_for(parent, base.connections, tools, calculated, spec)
    return rules.ValidationRequest(record_id="joining-validation", revision="1", context=context, connections=base.connections,
        specifications=(spec,), calculations=calculated, tooling=tools, settings=base.connections.request.settings, engine=rules.engine_stamp())


def update(req, **changes):
    data = {**req.model_dump(mode="python"), **changes}
    data["context"] = samples.context_for(req.context, data["specifications"], data["tooling"], data["calculations"])
    return rules.ValidationRequest.model_validate(data)


def row(req):
    return rules.validate_joining(req).specifications[0]


def test_complete_declaration_preserves_originals_without_claiming_physical_approval():
    req = request()
    result = rules.validate_joining(req)
    result_row = result.specifications[0]
    assert result_row.status == "complete", result_row.findings
    assert result_row.original == req.specifications[0]
    assert result_row.eligible_hardware == (req.specifications[0].hardware[0].occurrence_id,)
    assert result_row.tooling_job and result_row.conversions
    assert "not_physical" in result.authority


def test_ranked_tool_cannot_satisfy_required_reviewed_selection():
    req = request(transform=lambda spec: spec.validated_replace(tooling=spec.tooling.validated_replace(selected_tool_required=True)))
    result = row(req)
    assert result.status == "incomplete" and not result.eligible_hardware
    assert any(f.code == "missing_reviewed_tool" for f in result.findings)


def test_tooling_cannot_be_waived_when_operating_settings_are_required():
    req = request(tool=False, transform=lambda spec: spec.validated_replace(tooling=spec.tooling.validated_replace(required=False)))
    assert any(f.code == "tooling_requirement_conflict" for f in row(req).findings)


def test_tooling_must_include_all_explicit_operating_settings():
    req = request()
    source = req.tooling.result.request
    job = source.jobs[0].validated_replace(operating_requirements=())
    source = samples.update(source, jobs=(job,))
    handoff = tooling.tooling_handoff(tooling.suggest_tools(source), source, rules.BUBBLE_NAME)
    # Build a current context, replacing the former tooling parent dependency.
    context = samples.context_for(source.context, source.connections, req.specifications, handoff)
    current = req.validated_replace(context=context, tooling=handoff)
    assert any(f.code == "missing_tooling_settings" for f in row(current).findings)


def test_missing_state_specific_access_stays_incomplete_when_required_now():
    req = request(transform=lambda spec: spec.validated_replace(tooling=spec.tooling.validated_replace(access_required_now=True)))
    assert any(f.code == "unresolved_tool_conditions" for f in row(req).findings)


@pytest.mark.parametrize("changes,code", [
    ({"method_status":"proposed"}, "missing_supported_method"),
    ({"requirements_complete":None}, "missing_requirement_scope"),
    ({"behavior_evidence":()}, "missing_behavior"),
    ({"hardware":()}, "missing_hardware"),
    ({"source_bindings":()}, "missing_specification_provenance"),
])
def test_missing_declarations_remain_incomplete(changes, code):
    req = request(tool=False, transform=lambda spec: spec.validated_replace(**changes))
    result = row(req)
    assert result.status == "incomplete" and any(f.code == code for f in result.findings)


def test_missing_required_field_and_incompatible_units_remain_explicit():
    for change, code in ((lambda spec: spec.validated_replace(fields=()), "missing_required_field"),
                         (lambda spec: spec.validated_replace(fields=(spec.fields[0].validated_replace(measurement=spec.fields[0].measurement.validated_replace(unit="mm", quantity_kind="length")),)), "invalid_required_units")):
        result = row(request(tool=False, transform=change))
        assert result.status == "incomplete" and any(f.code == code for f in result.findings)


def test_competing_values_are_retained_and_withhold_hardware_allocation():
    def changed(spec):
        second = spec.fields[0].validated_replace(record_id="alternative-torque", measurement=spec.fields[0].measurement.validated_replace(
            record_id="alternative-torque-value", value=25.))
        return spec.validated_replace(fields=(*spec.fields, second))
    result = row(request(tool=False, transform=changed))
    assert result.status == "conflicting" and len(result.original.fields) == 2
    assert not result.eligible_hardware and any(f.code == "competing_fields" for f in result.findings)


def test_hardware_cannot_be_allocated_to_two_distinct_joints():
    req = request(tool=False)
    second = req.specifications[0].validated_replace(record_id="other-spec", joint_id="other-joint")
    result = rules.validate_joining(update(req, specifications=(*req.specifications, second)))
    assert all(r.status == "conflicting" and not r.eligible_hardware for r in result.specifications)
    assert all(any(f.code == "hardware_ownership_conflict" for f in r.findings) for r in result.specifications)


def test_duplicate_hardware_inside_one_joint_is_a_conflict():
    result = row(request(tool=False, transform=lambda spec: spec.validated_replace(hardware=spec.hardware*2)))
    assert result.status == "conflicting"


def test_unknown_or_missing_joint_members_are_conflicts_not_new_occurrences():
    req = request(tool=False)
    spec = req.specifications[0].validated_replace(occurrence_ids=(*req.specifications[0].occurrence_ids, "unknown"))
    result = row(update(req, specifications=(spec,)))
    assert result.status == "conflicting" and any(f.code == "unknown_physical_occurrence" for f in result.findings)


def test_stale_tooling_specification_and_settings_are_rejected_or_reported():
    req = request()
    spec = req.specifications[0].validated_replace(revision="2")
    with pytest.raises(ValueError): update(req, specifications=(spec,))
    with pytest.raises(ValueError): req.validated_replace(context=req.context.validated_replace(settings=()))


def test_calculation_conflicts_retain_both_values():
    req = request(tool=False, calculations=True)
    original = next(r.original for r in req.calculations.result.results if r.original.case.method == "nut_factor_torque/1")
    spec = req.specifications[0]
    required = spec.requirements[0].validated_replace(calculation_job=original.as_reference(), calculation_role="effective_torque")
    field = spec.fields[0].validated_replace(measurement=spec.fields[0].measurement.validated_replace(value=25.))
    result = row(update(req, specifications=(spec.validated_replace(fields=(field,), requirements=(required,)),)))
    assert result.status == "conflicting" and any(f.code == "supplied_calculated_conflict" for f in result.findings)
    assert result.original.fields[0].measurement.value == 25.
    assert req.calculations.result.results[0].assessment is not None


def welding(spec):
    evidence = (samples.ref("engineering-record"),)
    procedure = rules.ProcedureDeclaration(record_id="wps", revision="A", source_bindings=spec.source_bindings,
        applicable_joint_ids=(spec.joint_id,), occurrence_ids=spec.occurrence_ids, applicability="declared_applicable", evidence=evidence,
        fields=tuple(rules.SpecificationField(record_id="wps:"+name, revision="A", name=name, text="Supplied applicable "+name,
            status="declared", basis="Explicit supplied procedure declaration", evidence=evidence) for name in rules.WELD_FIELDS),
        qualification_required=True, qualification=samples.ref("qualification"), qualification_basis=evidence)
    return spec.validated_replace(method="welding", hardware=(), fields=(), requirements=(), procedure=procedure,
        tooling=spec.tooling.validated_replace(required=False))


def test_welding_checks_applicability_completeness_and_qualification_reference_only():
    req = request(tool=False, transform=welding)
    assert row(req).status == "complete"
    spec = req.specifications[0]
    for procedure, code in ((None, "missing_wps"),
                            (spec.procedure.validated_replace(qualification=None), "missing_wps_qualification"),
                            (spec.procedure.validated_replace(applicability="not_applicable"), "wps_inapplicable"),
                            (spec.procedure.validated_replace(fields=spec.procedure.fields[:-1]), "missing_required_field"),
                            (spec.procedure.validated_replace(occurrence_ids=()), "wps_scope")):
        result = row(update(req, specifications=(spec.validated_replace(procedure=procedure),)))
        assert result.status in {"incomplete", "conflicting"} and any(f.code == code for f in result.findings)


def test_wps_process_cannot_be_waived():
    req = request(tool=False, transform=welding)
    spec = req.specifications[0]
    fields = tuple(f.validated_replace(status="not_required", text=None) if f.name == "process" else f for f in spec.procedure.fields)
    result = row(update(req, specifications=(spec.validated_replace(procedure=spec.procedure.validated_replace(fields=fields)),)))
    assert result.status == "conflicting" and any(f.code == "required_field_waived" for f in result.findings)


def test_unknown_extra_quantity_cannot_hide_outside_the_required_fields():
    req = request(tool=False)
    spec = req.specifications[0]
    extra = rules.SpecificationField(record_id="extra", revision="1", name="extra", status="declared", basis="Supplied", evidence=(samples.ref("engineering-record"),),
        measurement=samples.measurement("extra-value", spec.occurrence_ids[0], None, role="extra", unit=None))
    result = row(update(req, specifications=(spec.validated_replace(fields=(*spec.fields, extra)),)))
    assert any(f.code == "missing_field_units" for f in result.findings)


def test_budget_withholds_unassessed_records_and_checks_all_hardware_claims():
    req = request(tool=False)
    # Reuse program 1's real source/settings projection for a one-evaluation snapshot.
    current = arithmetic.prepared_request(max_evaluations=1)
    spec = req.specifications[0]
    second = spec.validated_replace(record_id="second", joint_id="second-joint")
    context = samples.context_for(current.context, current.connections, spec, second)
    req = req.validated_replace(context=context, connections=current.connections, settings=current.settings, specifications=(spec, second))
    result = rules.validate_joining(req)
    assert result.evaluated == 1 and result.coverage == "evaluation_budget_exhausted"
    assert result.specifications[1].status == "not_evaluated"
    assert any(f.code == "hardware_ownership_conflict" for f in result.specifications[0].findings)


def test_replay_and_tampering():
    req = request()
    result = rules.validate_joining(req)
    assert rules.reload_validation(result.model_dump_json(), req) == result
    changed = result.model_dump(mode="json")
    changed["specifications"][0]["eligible_hardware"] = []
    with pytest.raises(ValueError): rules.reload_validation(json.dumps(changed), req)
    with pytest.raises(ValueError): rules.reload_validation(result.model_dump_json(), req.validated_replace(revision="2"))


def test_no_recognition_calculation_or_tool_suggestion_rerun(monkeypatch):
    req = request()
    def forbidden(*args, **kwargs): raise AssertionError("Owner must not be rerun")
    monkeypatch.setattr(calc, "calculate_joining", forbidden)
    monkeypatch.setattr(tooling, "suggest_tools", forbidden)
    monkeypatch.setattr(rules.connection_owner, "query_connections", forbidden)
    assert row(req).status == "complete"
