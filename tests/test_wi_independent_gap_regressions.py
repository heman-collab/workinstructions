"""Counterexamples from the independent reviews of Programs 2-5."""
import json
from functools import lru_cache

import pytest
import joining_tooling_requirements as tools
import joining_engineering_calculations as calc
from work_instruction import assembly_joint_rules as rules, reviewed_joining_bridge as bridge, joining_support_bridge as base
from work_instruction.assembly_measurements import QuantityTarget
import test_wi_joining_tooling_requirements as tool_samples
import test_wi_assembly_joint_rules as joint_samples
import test_wi_reviewed_joining_bridge as handoff_samples
import test_wi_joining_support_bridge as base_samples
import test_wi_workplace_context as workplace_samples


@pytest.mark.parametrize("field", ["minimum", "maximum", "maximum_absolute_error"])
def test_rating_cannot_borrow_breakaway_torque_semantics(field):
    combo = tool_samples.combination()
    rating = combo.ratings[0]
    observation = getattr(rating, field)
    changed = observation.validated_replace(attribution=observation.attribution.validated_replace(role="breakaway_torque"))
    combo = combo.validated_replace(ratings=(rating.validated_replace(**{field:changed}),))
    row = tool_samples.assessment(tool_samples.request(combos=(combo,))).candidates[0]
    assert row.capability == "unknown" and row.rank is None
    assert any("engineering role" in reason for reason in row.reasons)


@pytest.mark.parametrize("coverage,expected", [("unsupported","unknown"),("partial","blocked"),("complete","blocked")])
def test_obstruction_requires_supported_access_evidence(coverage, expected):
    req = tool_samples.request()
    response = tool_samples.feedback(req, status="blocked", coverage=coverage)
    row = tool_samples.assessment(tool_samples.update(req, feedback=(response,))).candidates[0]
    assert row.access == expected
    assert (row.rank is None) == (expected == "blocked")


def test_identical_physical_asset_chain_cannot_gain_two_ranks_through_aliases():
    first, second = tool_samples.combination("a"), tool_samples.combination("b", high=30.)
    alias = second.tool.validated_replace(asset=first.tool.asset, geometry=first.tool.geometry)
    second = second.validated_replace(tool=alias, ports=(second.ports[0].validated_replace(device=alias.as_reference()),))
    with pytest.raises(ValueError, match="physical asset chains"):
        tool_samples.request(combos=(first,second))


def test_same_tool_with_different_actual_adapters_remains_distinct():
    first, second = tool_samples.combination("a",adapter=True), tool_samples.combination("b",adapter=True)
    second = second.validated_replace(tool=first.tool, ports=(second.ports[0].validated_replace(device=first.tool.as_reference()),second.ports[1]))
    assert len(tool_samples.assessment(tool_samples.request(combos=(first,second))).candidates) == 2


def test_one_physical_adapter_cannot_appear_twice_under_record_aliases():
    combo = tool_samples.combination(adapter=True)
    adapter = combo.adapters[0]
    alias = adapter.validated_replace(record_id="same-adapter-alias")
    first = combo.ports[1].validated_replace(output_interface="square-drive-1/2-in")
    last = combo.ports[1].validated_replace(device=alias.as_reference())
    with pytest.raises(ValueError,match="physical assets within"):
        combo.validated_replace(adapters=(adapter,alias),ports=(combo.ports[0],first,last))


def welding_process_request(joint_process, procedure_process):
    req = joint_samples.request(tool=False, transform=joint_samples.welding)
    spec = req.specifications[0]
    evidence = spec.evidence
    field = rules.SpecificationField(record_id="joint-process", revision="1", name="process", text=joint_process,
        status="declared", basis="Explicit joint procedure requirement", evidence=evidence)
    requirement = rules.RequiredSpecification(name="process", kind="text", expected_text=joint_process, evidence=evidence)
    procedure = spec.procedure.validated_replace(fields=tuple(f.validated_replace(text=procedure_process) if f.name=="process" else f for f in spec.procedure.fields))
    return joint_samples.update(req, specifications=(spec.validated_replace(fields=(field,),requirements=(requirement,),procedure=procedure),))


def test_conflicting_joint_and_wps_processes_cannot_be_complete():
    row = joint_samples.row(welding_process_request("GMAW","GTAW"))
    assert row.status == "conflicting" and not row.eligible_hardware
    assert any(f.code == "joint_procedure_conflict" for f in row.findings)


def test_matching_joint_and_wps_processes_remain_complete():
    assert joint_samples.row(welding_process_request("GMAW","GMAW")).status == "complete"


@pytest.mark.parametrize("procedure_value,unmatched,expected", [(24.,False,"complete"),(25.,False,"joint_procedure_conflict"),(24.,True,"tooling_setting_conflict")])
def test_equivalent_sourced_observations_remain_distinct_but_usable(procedure_value,unmatched,expected):
    tool_request = tool_samples.request()
    original = joint_samples.specification(tool_request)
    spec = joint_samples.welding(original).validated_replace(fields=original.fields,requirements=original.requirements,tooling=original.tooling)
    procedure_field = original.fields[0].validated_replace(record_id="wps:torque", measurement=original.fields[0].measurement.validated_replace(
        record_id="wps:required-torque",value=procedure_value))
    spec = spec.validated_replace(procedure=spec.procedure.validated_replace(fields=(*spec.procedure.fields,procedure_field)))
    job = tool_request.jobs[0].validated_replace(specification=spec.as_reference(),method="welding")
    if unmatched:
        requirement = job.operating_requirements[0]
        job = job.validated_replace(operating_requirements=(requirement.validated_replace(setting=requirement.setting.validated_replace(record_id="unmatched-setting")),))
    combo = tool_request.combinations[0].validated_replace(functions=("welding",))
    tool_request = tool_samples.update(tool_request,jobs=(job,),combinations=(combo,))
    handoff = tools.tooling_handoff(tools.suggest_tools(tool_request),tool_request,rules.BUBBLE_NAME)
    context = tool_samples.context_for(tool_request.context,tool_request.connections,handoff,spec)
    req = rules.ValidationRequest(record_id="equivalent-sources",revision="1",context=context,connections=tool_request.connections,
        specifications=(spec,),tooling=handoff,settings=tool_request.connections.request.settings,engine=rules.engine_stamp())
    row = joint_samples.row(req)
    if expected == "complete":
        assert row.status == "complete", row.findings
    else:
        assert row.status == "conflicting" and any(f.code == expected for f in row.findings)
    assert row.original.fields[0].measurement.record_id != row.original.procedure.fields[-1].measurement.record_id


@lru_cache(maxsize=1)
def calculation_request():
    return joint_samples.request(tool=False, calculations=True)


def link_calculation(req, handoff, method, output_role, *, member=False):
    spec = req.specifications[0]
    result = next(r for r in handoff.result.results if r.original.case.method == method)
    value = next(v.quantity for v in result.assessment.values if v.role == output_role)
    subject = result.original.case.member_occurrence_id if member else result.original.case.hardware_occurrence_id
    field = rules.SpecificationField(record_id="linked-field", revision="1", name=output_role,
        measurement=tool_samples.measurement("linked-value",subject,value.value,role=output_role,unit=value.unit,kind=value.quantity_kind),
        status="declared", basis="Supplied value agreeing with the linked calculation", evidence=spec.evidence)
    requirement = rules.RequiredSpecification(name=output_role,kind="quantity",target=QuantityTarget(unit=value.unit,quantity_kind=value.quantity_kind),
        calculation_job=result.original.as_reference(),calculation_role=output_role,evidence=spec.evidence)
    spec = spec.validated_replace(fields=(field,),requirements=(requirement,),tooling=spec.tooling.validated_replace(required=False))
    return joint_samples.update(req,calculations=handoff,specifications=(spec,))


def test_failed_required_engagement_withholds_hardware_even_when_margin_matches():
    req = calculation_request()
    original = req.calculations.result.request
    jobs = tuple(job.validated_replace(case=job.case.validated_replace(parameters=tuple(
        p.validated_replace(value=12.) if p.attribution.role == "required_engagement" else p for p in job.case.parameters)))
        if job.case.method == "full_thread_engagement/1" else job for job in original.jobs)
    original = original.validated_replace(jobs=jobs)
    handoff = calc.calculation_handoff(calc.calculate_joining(original),original,rules.BUBBLE_NAME)
    row = joint_samples.row(link_calculation(req,handoff,"full_thread_engagement/1","engagement_margin"))
    assert row.status == "conflicting" and not row.eligible_hardware
    assert any(f.code == "failed_calculation_criterion" for f in row.findings)


@pytest.mark.parametrize("method", ["side_bearing_pressure/1","annular_bearing_pressure/1"])
@pytest.mark.parametrize("role", ["average_bearing_pressure","projected_bearing_area"])
def test_member_bearing_outputs_bind_to_the_member(method, role):
    req = calculation_request()
    assert joint_samples.row(link_calculation(req,req.calculations,method,role,member=True)).status == "complete"
    wrong = joint_samples.row(link_calculation(req,req.calculations,method,role,member=False))
    assert any(f.code == "calculation_scope" for f in wrong.findings)


@pytest.mark.parametrize("dependency", ["pint_version","measurement_code"])
def test_stale_physical_dependency_is_rejected(dependency):
    req = base_samples.request(properties=True)
    original = req.properties.request
    changes = {"pint_version":"0.0-stale"} if dependency == "pint_version" else {"measurement_code":tuple(
        c.validated_replace(sha256="0"*64) for c in original.engine.measurement_code)}
    original = original.validated_replace(engine=original.engine.validated_replace(**changes))
    properties = req.properties.validated_replace(request=original,properties=base.physical_owner._derive(original,req.properties.kernel))
    context = tool_samples.context_for(req.context,properties)
    with pytest.raises(ValueError, match="Stale physical-property"):
        req.validated_replace(properties=properties,context=context)


def workplace_request(*, requirements=True):
    req = base_samples.request()
    original = workplace_samples.request()
    original = original.validated_replace(context=req.context,inputs=tuple(i.validated_replace(sources=req.context.sources) for i in original.inputs))
    record = original.records[0]
    need = base.workplace_owner.RequiredFact(category=record.details.category,property=record.details.property,subject=record.details.subject,
        condition_basis=record.condition_basis,condition_scope=record.condition_scope)
    original = original.validated_replace(required_facts=(need,) if requirements else ())
    workplace = base.workplace_owner.normalize_workplace_context(original)
    declaration = base.BaseWorkplaceRequirements(record_id="base-workplace-requirements",revision="1",scope=original.scope,
        applicability="required",required_facts=(need,),basis="Explicit engineering base-context requirement",evidence=(tool_samples.ref("base-context-source"),))
    context = tool_samples.context_for(req.context,workplace,declaration)
    return req.validated_replace(workplace=workplace,workplace_requirements=declaration,context=context)


def test_normalized_workplace_cannot_hide_undeclared_requirements():
    req = workplace_request()
    req = req.validated_replace(workplace_requirements=None)
    assert any(i.code == "workplace_context" for i in base.prepare_base_inputs(req).issues)


def test_workplace_owner_must_check_the_exact_required_facts():
    req = workplace_request(requirements=False)
    assert req.workplace.status == "normalized"
    assert any(i.code == "workplace_required_facts" for i in base.prepare_base_inputs(req).issues)
    good = base.prepare_base_inputs(workplace_request())
    assert not any(i.code.startswith("workplace") for i in good.issues)


def test_same_parent_context_does_not_establish_correct_workplace_scope():
    req = workplace_request()
    declared = req.workplace_requirements.validated_replace(scope=req.workplace_requirements.scope.validated_replace(
        station=workplace_samples.entity("station","station-2")))
    req = req.validated_replace(workplace_requirements=declared,context=tool_samples.context_for(req.context,declared))
    assert any(i.code == "workplace_scope" for i in base.prepare_base_inputs(req).issues)


def test_sourced_workplace_nonrequirement_is_explicit():
    req = workplace_request()
    declared = req.workplace_requirements.validated_replace(applicability="not_required",required_facts=())
    req = req.validated_replace(workplace=None,workplace_requirements=declared,context=tool_samples.context_for(req.context,declared))
    assert not any(i.code.startswith("workplace") for i in base.prepare_base_inputs(req).issues)


def test_verified_handoff_and_base_consumers_never_rederive_declarations(monkeypatch):
    req = base_samples.request()
    handoff = req.joining
    def forbidden(*args,**kwargs): raise AssertionError("Consumer repeated declaration validation")
    monkeypatch.setattr(rules,"_derive",forbidden)
    assert base.prepare_base_inputs(req).request == req
    assert bridge.reload_joining_handoff(handoff.model_dump_json(),handoff.request,"Base planning input handoff") == handoff
    forged = handoff.model_dump(mode="json")
    forged["validation"]["specifications"][0]["eligible_hardware"] = []
    with pytest.raises(ValueError,match="not owner-verified"):
        bridge.reload_joining_handoff(json.dumps(forged),handoff.request,"Base planning input handoff")


def test_cold_or_evicted_result_requires_explicit_owner_verification(monkeypatch):
    handoff = bridge.prepare_joining_handoff(handoff_samples.request())
    serialized = handoff.model_dump_json()
    original = rules._derive
    calls=[]
    def counted(req):
        calls.append(req.as_reference())
        return original(req)
    monkeypatch.setattr(rules,"_derive",counted)
    with rules._VERIFIED_LOCK: rules._VERIFIED_RESULTS.clear()
    with pytest.raises(ValueError,match="not owner-verified"):
        bridge.reload_joining_handoff(serialized,handoff.request,"Base planning input handoff")
    assert calls == []
    rules.reload_validation(handoff.validation.model_dump_json(),handoff.validation.request)
    assert len(calls) == 1
    assert bridge.reload_joining_handoff(serialized,handoff.request,"Base planning input handoff") == handoff
    assert len(calls) == 1


def test_explicit_validator_evaluates_once(monkeypatch):
    req = joint_samples.request(tool=False)
    original = rules._derive
    calls=[]
    def counted(value):
        calls.append(value.as_reference())
        return original(value)
    monkeypatch.setattr(rules,"_derive",counted)
    result = rules.validate_joining(req)
    assert calls == [req.as_reference()]
    assert rules.ValidationResult.model_validate_json(result.model_dump_json()) == result
    assert len(calls) == 1


def test_cached_result_does_not_bypass_current_engine_binding(monkeypatch):
    handoff = bridge.prepare_joining_handoff(handoff_samples.request())
    changed = rules.engine_stamp().validated_replace(owner_sha256="0"*64)
    monkeypatch.setattr(rules,"engine_stamp",lambda:changed)
    def forbidden(*args,**kwargs): raise AssertionError("No consumer semantic fallback")
    monkeypatch.setattr(rules,"_derive",forbidden)
    with pytest.raises(ValueError,match="Stale joining handoff"):
        bridge.reload_joining_handoff(handoff.model_dump_json(),handoff.request,"Base planning input handoff")
