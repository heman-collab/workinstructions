"""Independent arithmetic references and offline current-parent integration."""
from hashlib import sha256
import json
from math import pi
from pathlib import Path

import pytest

import joining_engineering_calculations as calc
from work_instruction import assembly_interfaces as connections
from work_instruction import assembly_joining_proposals as proposals
from work_instruction import assembly_scene_adapter as scene
from work_instruction.assembly_contracts import RecordReference, SettingsDependency, SourceBinding
from work_instruction.assembly_measurements import MeasurementAttribution, MeasurementObservation
from work_instruction.planning_settings import ConsumerRequirements, SettingOverride, SetValue, resolve_settings


EVIDENCE = RecordReference(record_id="supplied-engineering-record",revision="1",
    record_sha256=sha256(b"explicit synthetic engineering inputs for arithmetic testing only").hexdigest())
ENGINEERING_SOURCE = SourceBinding(source_id="engineering-source",revision="1",
    content_sha256=sha256(b"synthetic engineering package bytes").hexdigest())


def observation(role,value,unit,kind,subject="bolt",*,prefix="input",status="declared",**kwargs):
    return MeasurementObservation(record_id=prefix+":"+role,revision="1",value=value,unit=unit,quantity_kind=kind,
        attribution=MeasurementAttribution(subject_id=subject,role=role,purpose="physical_value",
            basis="Explicit synthetic reference value; not an engineering default",sources=(EVIDENCE,),evidence_status=status),**kwargs)


VALUES = {
    "nut_factor":(.2,"dimensionless","ratio"),"diameter":(10.,"mm","length"),
    "preload":(12000.,"N","force"),"effective_torque":(24.,"N*m","torque"),
    "load_fraction":(.2,"dimensionless","ratio"),"external_tension":(5000.,"N","force"),
    "bearing_load":(1000.,"N","force"),"member_thickness":(5.,"mm","length"),
    "contact_diameter":(20.,"mm","length"),"hole_diameter":(10.,"mm","length"),
    "usable_engagement":(8.,"mm","length"),"required_engagement":(6.,"mm","length"),
}


def case(method,hardware="bolt",member="member",**changes):
    required,conditions,_=calc.METHODS[method]
    parameters=[]
    for role in required:
        value,unit,kind=changes.get(role,VALUES[role])
        subject=hardware if calc.PARAMETERS[role][2]=="hardware" else member
        parameters.append(observation(role,value,unit,kind,subject,prefix=method))
    return calc.CalculationCase(record_id="case:"+method,revision="1",method=method,
        hardware_occurrence_id=hardware,member_occurrence_id=member if "bearing" in method else None,
        parameters=tuple(parameters),applicability=tuple(calc.Applicability(condition=c,status="declared_applicable",
            basis="Explicit qualified fixture assumption, not a universal condition",evidence=(EVIDENCE,)) for c in conditions))


def quantities(assessment):
    return {v.role:v.quantity.value for v in assessment.values}


def dependency(snapshot,consumer):
    return SettingsDependency(consumer_id=consumer,snapshot_sha256=snapshot.fingerprint(),
        relevant_settings_sha256=snapshot.for_consumer(consumer).relevant_fingerprint())


def prepared_request(*,max_evaluations=100,joining_request=None):
    """Reuse exported actual STEP evidence; rebuild only pure owner projections.

    No CAD import/geometry recognition runs. Settings are declared for every owner
    participating in this calculation/validator fixture from its scene onward.
    """
    root=Path(__file__).resolve().parents[1]
    previous=joining_request or proposals.JoiningRequest.model_validate_json((root/"examples/work_instruction/joining-method-proposals-request.v1.json").read_text())
    settings=resolve_settings(previous.settings.request.validated_replace(
        consumers=tuple(ConsumerRequirements(consumer_id=c) for c in ("wi_interfaces","joining_calculations","wi_joint_rules")),
        overrides=(*previous.settings.request.overrides,SettingOverride(key="solver.max_evaluations",selection=SetValue(value=max_evaluations)))))
    bindings=tuple(dependency(settings,c) for c in ("wi_interfaces","joining_calculations","wi_joint_rules"))
    old_scene=previous.connections.request.scene
    scene_request=old_scene.request.validated_replace(context=old_scene.request.context.validated_replace(settings=bindings))
    current_scene=old_scene.validated_replace(request=scene_request,model=scene._model(scene_request,old_scene.occurrences))
    old_request=previous.connections.request
    refs=tuple(current_scene.as_reference() if r.record_id==old_scene.record_id else r for r in old_request.context.dependencies)
    context=old_request.context.validated_replace(settings=bindings,dependencies=refs)
    connection_request=old_request.validated_replace(scene=current_scene,context=context,settings=settings)
    connected=connections.query_connections(connection_request)
    proposal_request=previous.validated_replace(connections=connected,context=context,settings=settings,engine=proposals.engine_stamp())
    drafted=proposals.propose_joining(proposal_request)
    current_refs={r.record_id:r for r in context.dependencies}
    for ref in (connected.as_reference(),drafted.as_reference(),EVIDENCE):current_refs[ref.record_id]=ref
    context=context.validated_replace(sources=(*context.sources,ENGINEERING_SOURCE),dependencies=tuple(current_refs.values()))
    query=connected.answers[0].query
    jobs=[]
    for method in calc.METHODS:
        changes={}
        if method=="axial_bolt_load/1":changes["preload"]=(10000.,"N","force")
        if method=="annular_bearing_pressure/1":changes["bearing_load"]=(10000.,"N","force")
        job=calc.CalculationJob(record_id="job:"+method,revision="1",query_id=query.query_id,
            selected_method="mechanical_fastening",selection_status="declared",
            selection_basis="Supplied synthetic engineering method selection; CAD hypothesis remains unconfirmed",
            source_bindings=(ENGINEERING_SOURCE,),evidence=(EVIDENCE,),proposal=drafted.proposals[0].as_reference(),
            case=case(method,query.occurrence_a,query.occurrence_b,**changes))
        jobs.append(job)
    return calc.CalculationRequest(record_id="calculation-request",revision="1",context=context,
        connections=connected,proposals=drafted,settings=settings,engine=calc.engine_stamp(),jobs=tuple(jobs))


@pytest.fixture(scope="module")
def current_request():
    return prepared_request()


@pytest.mark.parametrize("method,expected",[
    ("nut_factor_torque/1",{"effective_torque":24.}),
    ("nut_factor_preload/1",{"preload":12000.}),
    ("axial_bolt_load/1",{"bolt_load_increment":1000.,"bolt_load":13000.,"remaining_clamp_force":8000.}),
    ("side_bearing_pressure/1",{"projected_bearing_area":.00005,"average_bearing_pressure":20_000_000.}),
    ("annular_bearing_pressure/1",{"projected_bearing_area":75*pi/1_000_000,"average_bearing_pressure":1_000_000*40/(3*pi)}),
    ("full_thread_engagement/1",{"engagement_margin":.002}),
])
def test_independently_checkable_reference_cases(method,expected):
    result=calc.evaluate_case(case(method))
    assert result.status=="calculated"
    assert quantities(result)==pytest.approx(expected,rel=1e-12)
    assert all(c.status=="normalized" for c in result.conversions)
    assert result.authority=="candidate_calculation_not_joint_validation_or_production_approval"


def test_mixed_compatible_units_and_effective_torque_meaning():
    result=calc.evaluate_case(case("nut_factor_torque/1",diameter=(.01,"m","length"),preload=(12.,"kN","force")))
    assert quantities(result)==pytest.approx({"effective_torque":24.})
    raw=case("nut_factor_preload/1")
    total=raw.parameters[-1].validated_replace(attribution=raw.parameters[-1].attribution.validated_replace(role="applied_torque"))
    result=calc.evaluate_case(raw.validated_replace(parameters=(*raw.parameters[:-1],total)))
    assert result.status=="unresolved" and not result.values
    assert any("effective_torque" in issue for issue in result.issues)


@pytest.mark.parametrize("method,role,value,unit,kind",[
    ("nut_factor_torque/1","nut_factor",0.,"dimensionless","ratio"),
    ("nut_factor_preload/1","effective_torque",-1.,"N*m","torque"),
    ("axial_bolt_load/1","load_fraction",1.,"dimensionless","ratio"),
    ("side_bearing_pressure/1","member_thickness",0.,"mm","length"),
    ("annular_bearing_pressure/1","contact_diameter",10.,"mm","length"),
    ("full_thread_engagement/1","required_engagement",-1.,"mm","length"),
    ("nut_factor_torque/1","diameter",10.,"N","length"),
])
def test_invalid_domains_and_dimensions_never_emit_candidates(method,role,value,unit,kind):
    result=calc.evaluate_case(case(method,**{role:(value,unit,kind)}))
    assert result.status in {"unresolved","outside_applicability"}
    assert not result.values and result.issues


@pytest.mark.parametrize("load",[12500.,15000.])
def test_closed_joint_method_stops_at_separation(load):
    result=calc.evaluate_case(case("axial_bolt_load/1",preload=(10000.,"N","force"),external_tension=(load,"N","force")))
    assert result.status=="outside_applicability" and not result.values


@pytest.mark.parametrize("preload,external",[
    ((700.,"mN","force"),(.7,"N","force")),
    ((.7,"N","force"),(700.,"mN","force")),
])
def test_axial_conversion_residue_cannot_establish_either_side_of_separation(preload,external):
    result=calc.evaluate_case(case("axial_bolt_load/1",preload=preload,external_tension=external,
        load_fraction=(0.,"dimensionless","ratio")))
    assert result.status=="unresolved" and not result.values
    assert any("unit-conversion resolution" in issue for issue in result.issues)


def test_engagement_comparison_has_no_automatic_minimum_or_strength_claim():
    result=calc.evaluate_case(case("full_thread_engagement/1",required_engagement=(9.,"mm","length")))
    assert result.criterion=="not_satisfied" and quantities(result)["engagement_margin"]==pytest.approx(-.001)
    original=case("full_thread_engagement/1")
    result=calc.evaluate_case(original.validated_replace(parameters=original.parameters[:1]))
    assert result.status=="unresolved" and result.criterion=="not_assessed"
    result=calc.evaluate_case(case("full_thread_engagement/1",required_engagement=(8.,"mm","length")))
    assert result.criterion=="satisfied" and quantities(result)=={"engagement_margin":0.}


@pytest.mark.parametrize("change",["missing_basis","conflicting","range","duplicate_role","wrong_subject","wrong_purpose"])
def test_unsupported_or_uncertain_inputs_are_retained_without_estimates(change):
    original=case("nut_factor_torque/1")
    if change=="missing_basis":original=original.validated_replace(applicability=())
    else:
        first,*others=original.parameters
        if change=="conflicting":first=first.validated_replace(attribution=first.attribution.validated_replace(evidence_status="conflicting"))
        if change=="range":first=first.validated_replace(value=None,representation="range",supplied_expression="0.15-0.25")
        if change=="wrong_subject":first=first.validated_replace(attribution=first.attribution.validated_replace(subject_id="another-bolt"))
        if change=="wrong_purpose":first=first.validated_replace(attribution=first.attribution.validated_replace(purpose="numerical_roundoff"))
        if change=="duplicate_role":others.append(first.validated_replace(record_id="competing-nut-factor",value=.3))
        original=original.validated_replace(parameters=(first,*others))
    result=calc.evaluate_case(original)
    assert result.original==original and result.status=="unresolved" and not result.values


@pytest.mark.parametrize("method,changes",[
    ("nut_factor_preload/1",dict(nut_factor=(1e200,"dimensionless","ratio"),diameter=(1e200,"m","length"))),
    ("nut_factor_torque/1",dict(nut_factor=(1e-200,"dimensionless","ratio"),preload=(1e-200,"N","force"))),
    ("side_bearing_pressure/1",dict(diameter=(1e200,"m","length"),member_thickness=(1e200,"m","length"))),
    ("axial_bolt_load/1",dict(preload=(1.7e308,"N","force"),external_tension=(1.7e308,"N","force"))),
])
def test_numerical_failure_cannot_become_a_valid_zero_or_engineering_conclusion(method,changes):
    result=calc.evaluate_case(case(method,**changes))
    assert result.status=="unresolved" and not result.values
    assert any("Numerical calculation unavailable" in i for i in result.issues)


def test_offline_batch_binds_actual_parent_graph_and_preserves_unconfirmed_proposals(current_request,monkeypatch):
    request=current_request
    def forbidden(*args,**kwargs):raise AssertionError("Calculation must not rerun CAD/recognition")
    import universal_cad_interpreter as interpreter
    import cad_feature_recognition as features
    monkeypatch.setattr(interpreter,"interpret_cad",forbidden)
    monkeypatch.setattr(features,"build_part_features",forbidden)
    monkeypatch.setattr(scene,"build_scene",forbidden)
    result=calc.calculate_joining(request)
    assert result.coverage.calculated_jobs==6 and result.coverage.evaluated_jobs==6
    assert quantities(result.results[2].assessment)["bolt_load"]==11000.
    assert quantities(result.results[4].assessment)["average_bearing_pressure"]==pytest.approx(42_441_318.15783876)
    assert result.request.proposals==request.proposals
    assert all(p.selected_method is None for p in result.request.proposals.proposals)
    assert not result.coverage.complete_joint_validation
    assert calc.reload_calculations(result.model_dump_json(),request)==result


def with_jobs(request,*jobs):
    return request.validated_replace(jobs=jobs)


def test_missing_selection_blocks_only_affected_job(current_request):
    request=current_request
    first=request.jobs[0].validated_replace(selected_method=None,selection_status="unresolved",selection_basis=None)
    result=calc.calculate_joining(with_jobs(request,first,request.jobs[1]))
    assert [r.status for r in result.results]==["unresolved","calculated"]
    assert result.results[0].original==first


def test_budgets_retain_every_unchecked_job_and_parent_coverage():
    request=prepared_request(max_evaluations=2)
    result=calc.calculate_joining(request)
    assert result.coverage.evaluated_jobs==2 and result.coverage.budget_exhausted
    assert result.coverage.unevaluated_job_ids==tuple(j.record_id for j in request.jobs[2:])
    assert [r.status for r in result.results]==["calculated","calculated",*(["not_evaluated"]*4)]
    assert result.coverage.parent_query_coverage==request.connections.coverage
    assert all(r.assessment is None for r in result.results[2:])


def test_supplied_disagreement_and_roundoff_remain_visible_in_both_handoffs(current_request):
    request=current_request
    job=request.jobs[0]
    specs=tuple(observation("effective_torque",value,"N*m","torque",job.case.hardware_occurrence_id,prefix="supplied-"+str(i))
        for i,value in enumerate((30.,24.000000001,24.)))
    request=with_jobs(request,job.validated_replace(supplied_specifications=specs))
    result=calc.calculate_joining(request)
    comparisons=result.results[0].comparisons
    assert [c.status for c in comparisons]==["different_value","different_value","same_numeric_value"]
    assert comparisons[1].within_numerical_roundoff and comparisons[1].issues
    for consumer in ("Joining specification validator","Joining tooling requirements"):
        handoff=calc.calculation_handoff(result,request,consumer)
        assert handoff.result==result and handoff.result.results[0].comparisons==comparisons
        assert calc.reload_handoff(handoff.model_dump_json(),request,consumer)==handoff


@pytest.mark.parametrize("fault",["source","evidence","settings","parent","proposal","hardware","member"])
def test_stale_or_unrelated_input_bindings_fail_at_boundary(current_request,fault):
    request=current_request
    data=request.model_dump(mode="json")
    if fault=="source":data["jobs"][0]["source_bindings"][0]["revision"]="stale"
    if fault=="evidence":data["jobs"][0]["case"]["parameters"][0]["attribution"]["sources"][0]["revision"]="stale"
    if fault=="settings":data["context"]["settings"][-1]["relevant_settings_sha256"]="0"*64
    if fault=="parent":data["context"]["dependencies"]=[r for r in data["context"]["dependencies"] if r["record_id"]!=request.connections.record_id]
    if fault=="proposal":data["jobs"][0]["proposal"]["revision"]="stale"
    if fault=="hardware":data["jobs"][0]["case"]["hardware_occurrence_id"]="invented-occurrence"
    if fault=="member":data["jobs"][3]["case"]["member_occurrence_id"]="outside-query"
    with pytest.raises(ValueError):calc.CalculationRequest.model_validate(data)


def test_input_revision_invalidates_cache_and_engine_is_current(current_request):
    request=current_request
    result=calc.calculate_joining(request)
    changed=with_jobs(request,request.jobs[0].validated_replace(revision="2"),*request.jobs[1:])
    with pytest.raises(ValueError,match="Stale calculation"):calc.reload_calculations(result.model_dump_json(),changed)
    changed=request.validated_replace(engine=request.engine.validated_replace(owner_sha256="0"*64))
    with pytest.raises(ValueError,match="implementation is stale"):calc.calculate_joining(changed)


@pytest.mark.parametrize("fault",["value","coverage","input","comparison","authority"])
def test_immutable_snapshot_rejects_result_and_provenance_tampering(current_request,fault):
    request=current_request
    result=calc.calculate_joining(request)
    data=result.model_dump(mode="json")
    if fault=="value":data["results"][0]["assessment"]["values"][0]["quantity"]["value"]=99.
    if fault=="coverage":data["coverage"]["calculated_jobs"]=0
    if fault=="input":data["results"][0]["original"]["selection_basis"]="changed"
    if fault=="comparison":data["results"][0]["issues"]=["hidden/replaced diagnostic"]
    if fault=="authority":data["authority"]="approved"
    with pytest.raises(ValueError):calc.reload_calculations(json.dumps(data),request)


def test_unsupported_methods_do_not_invent_welding_or_fit_settings(current_request):
    request=current_request
    job=request.jobs[0]
    unsupported=job.validated_replace(case=job.case.validated_replace(method="welding_current_from_geometry/1"))
    result=calc.calculate_joining(with_jobs(request,unsupported))
    assert result.results[0].status=="unsupported" and not result.results[0].assessment.values


def test_scalar_range_and_conflicting_specification_preserved(current_request):
    request=current_request
    job=request.jobs[0]
    spec=observation("effective_torque",None,"N*m","torque",job.case.hardware_occurrence_id,
        prefix="supplied",representation="range",supplied_expression="20-30 N*m")
    request=with_jobs(request,job.validated_replace(supplied_specifications=(spec,)))
    result=calc.calculate_joining(request)
    assert result.results[0].status=="calculated"
    comparison=result.results[0].comparisons[0]
    assert comparison.status=="unresolved" and comparison.original==spec


def test_input_record_limit_rejects_without_truncating(current_request):
    request=current_request
    with pytest.raises(ValueError,match="record budget"):request.validated_replace(max_records=1)
