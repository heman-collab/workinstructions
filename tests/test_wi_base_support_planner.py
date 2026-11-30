from functools import lru_cache
import json
import pytest
from work_instruction import base_support_planner as support
import test_wi_structural_base_planner as source
import test_wi_joining_tooling_requirements as samples


def policy(margin=1.):
    return support.AcceptancePolicy(record_id="support-policy", revision="1", minimum_margin_mm=margin,
        minimum_normal_n=.01, zero_torsion_tolerance_n_mm=1e-8, evidence=(samples.ref("policy-source"),))


def contact(**changes):
    values = dict(record_id="contact", revision="1", frame_id="world", model="convex_planar", plane_z_mm=0.,
        polygon_mm=((-10.,-10.),(10.,-10.),(10.,10.),(-10.,10.)), friction_coefficient=.5,
        normal_capacity_n=200., geometry=samples.ref("geometry"), qualification=samples.ref("qualified-contact-model"),
        applicability="Rigid, planar, static engineering reference case", evidence=(samples.ref("contact-source"),))
    values.update(changes)
    return support.ContactModel(**values)


def load(force=(0.,0.,-100.), point=(0.,0.,10.), couple=(0.,0.,0.), name="load"):
    return support.AppliedLoad(record_id=name, revision="1", frame_id="world", force_n=force,
        point_mm=point, couple_n_mm=couple, evidence=(samples.ref("load-source"),))


def check(result, kind):
    return next(c for c in result.checks if c.kind == kind)


def test_central_gravity_reference():
    result = support.evaluate_static(contact(), policy(), (load(),))
    assert result.status == "passed_under_stated_conditions"
    assert result.centre_of_pressure_mm == (0.,0.)
    assert check(result,"tipping_overturning").value == 10.
    assert check(result,"sliding").value == 50.
    assert check(result,"contact_capacity").value == 100.


@pytest.mark.parametrize("offset,margin,status", [(9.,1.,"passed_under_stated_conditions"),(9.0001,1.,"failed"),(10.,0.,"passed_under_stated_conditions"),(11.,0.,"failed")])
def test_threshold_and_eccentric_gravity(offset, margin, status):
    result = support.evaluate_static(contact(), policy(margin), (load(point=(offset,0.,10.)),))
    assert check(result,"tipping_overturning").status == status
    assert result.centre_of_pressure_mm[0] == pytest.approx(offset)


def test_horizontal_force_overturning_sliding_and_units():
    result = support.evaluate_static(contact(), policy(), (load(),load((60.,0.,0.),(0.,0.,20.),name="tool")))
    assert result.centre_of_pressure_mm == (12.,0.)
    assert check(result,"tipping_overturning").value == -2.
    assert check(result,"sliding").value == -10.
    assert result.status == "failed"


def test_applied_couple_and_nonzero_support_plane():
    result = support.evaluate_static(contact(plane_z_mm=5.), policy(),
        (load(),load((20.,0.,0.),(0.,0.,15.),couple=(100.,0.,0.),name="tool")))
    assert result.centre_of_pressure_mm == (2.,-1.)


def test_flat_circle_is_supported_without_polygon_approximation():
    result = support.evaluate_static(contact(model="flat_circular", polygon_mm=(),centre_mm=(0.,0.),radius_mm=10.),
        policy(), (load(point=(3.,4.,10.)),))
    assert check(result,"tipping_overturning").value == 5.


@pytest.mark.parametrize("model", ["curved","rolling","compliant","unknown"])
def test_unsupported_contact_does_not_become_a_planar_pass(model):
    result = support.evaluate_static(contact(model=model,polygon_mm=()),policy(),(load(),))
    assert result.status == "unresolved"
    assert check(result,"tipping_overturning").status == "unresolved"


def test_missing_friction_capacity_and_qualification_remain_unknown():
    result = support.evaluate_static(contact(friction_coefficient=None,normal_capacity_n=None,qualification=None),policy(),(load(),))
    assert result.status == "unresolved"
    assert {c.kind for c in result.checks if c.status == "unresolved"} == {"sliding","contact_capacity","contact_qualification"}


def test_torsion_and_dynamic_regimes_are_not_implicitly_qualified():
    result = support.evaluate_static(contact(),policy(),(load(couple=(0.,0.,1.)),),"dynamic")
    assert check(result,"torsion").status == check(result,"regime").status == "unresolved"


def test_torsion_is_about_resultant_pressure_centre():
    result = support.evaluate_static(contact(),policy(),(load((10.,0.,-100.),(0.,2.,10.)),))
    assert check(result,"torsion").value == 0.


def test_uplift_and_over_capacity_fail():
    assert support.evaluate_static(contact(),policy(),(load((0.,0.,10.)),)).status == "failed"
    result = support.evaluate_static(contact(normal_capacity_n=50.),policy(),(load(),))
    assert check(result,"contact_capacity").status == "failed"


@pytest.mark.parametrize("vertices", [((0.,0.),(1.,1.),(0.,1.),(1.,0.)), ((0.,0.),(1.,0.),(2.,0.)), ((0.,0.),(0.,1.),(1.,0.))])
def test_bad_footprints_rejected(vertices):
    with pytest.raises(ValueError): contact(polygon_mm=vertices)


def test_frames_and_nonfinite_values_rejected():
    with pytest.raises(ValueError): support.evaluate_static(contact(),policy(),(load().validated_replace(frame_id="other"),))
    with pytest.raises(ValueError): load((float("nan"),0.,-100.))
    with pytest.raises(ValueError): contact(friction_coefficient=-.1)


def test_absent_load_case_is_unknown_not_a_demonstrated_uplift_failure():
    assert support.evaluate_static(contact(),policy(),()).status == "unresolved"


@lru_cache(maxsize=1)
def request():
    inventory = source.planner.generate_base_candidates(source.request())
    return support.SupportRequest(record_id="support-request",revision="1",inventory=inventory,analyses=(),
        policy=policy(),evidence=policy().evidence,owner_sha256=support.owner_stamp(),max_cases=10)


def test_unassessed_candidates_preserved_and_replay_tamper_rejected():
    req = request()
    result = support.evaluate_support(req)
    assert len(result.candidates) == len(req.inventory.candidates)
    assert all(c.status == "unresolved" for c in result.candidates)
    assert support.reload_support(result.model_dump_json(),req) == result
    data = result.model_dump(mode="json"); data["candidates"][0]["status"] = "passed_under_stated_conditions"
    with pytest.raises(ValueError): support.SupportResult.model_validate_json(json.dumps(data))


def test_current_scene_binding_and_missing_physics_are_enforced():
    req = request()
    scene = req.inventory.request.inputs.request.scene
    frame = req.inventory.request.inputs.request.analysis_frame_id
    c = contact(frame_id=frame,geometry=scene.as_reference())
    case = support.LoadCase(record_id="load-case",revision="1",regime="static",loads=(),
        external_load_basis="Explicit no external load reference case",evidence=(samples.ref("load-case-source"),))
    a = support.CandidateAnalysis(record_id="analysis",revision="1",candidate=req.inventory.candidates[0].as_reference(),
        contact=c,cases=(case,),evidence=(samples.ref("analysis-source"),))
    refs = (*req.evidence,*c.evidence,c.qualification,*case.evidence,*a.evidence)
    req = req.validated_replace(analyses=(a,),evidence=refs)
    result = support.evaluate_support(req)
    assert result.candidates[0].status == "unresolved"
    assert result.candidates[0].cases[0].calculations is None
    assert any("source solid" in issue for issue in result.candidates[0].issues)
    with pytest.raises(ValueError): req.validated_replace(analyses=(a.validated_replace(contact=c.validated_replace(geometry=samples.ref("unrelated"))),))


@pytest.mark.parametrize("availability,rating,verification,expected", [
    ("available",100.,True,"passed_under_stated_conditions"),
    ("available",5.,True,"failed"),
    ("unavailable",100.,True,"failed"),
    ("unknown",100.,True,"unresolved"),
    ("available",100.,False,"unresolved")])
def test_fixture_reaction_availability_verification_and_ratings(availability,rating,verification,expected):
    req=request(); scene=req.inventory.request.inputs.request.scene
    frame=req.inventory.request.inputs.request.analysis_frame_id
    c=contact(frame_id=frame,geometry=scene.as_reference())
    reaction=load((10.,0.,0.)).validated_replace(frame_id=frame)
    fixture=support.FixtureReaction(record_id="fixture",revision="1",asset=samples.ref("fixture-asset"),
        availability=availability,reaction=reaction,force_capacity_n=rating,moment_capacity_n_mm=0.,
        verification=samples.ref("fixture-qualification") if verification else None,evidence=(samples.ref("fixture-source"),))
    case=support.LoadCase(record_id="fixture-case",revision="1",regime="static",loads=(),fixtures=(fixture,),
        external_load_basis="Qualified declared fixture reaction reference",evidence=(samples.ref("case-source"),))
    a=support.CandidateAnalysis(record_id="fixture-analysis",revision="1",candidate=req.inventory.candidates[0].as_reference(),
        contact=c,cases=(case,),evidence=(samples.ref("analysis-source"),))
    refs=(*req.evidence,*c.evidence,c.qualification,*reaction.evidence,fixture.asset,*fixture.evidence,*case.evidence,*a.evidence)
    if fixture.verification: refs=(*refs,fixture.verification)
    result=support.evaluate_support(req.validated_replace(analyses=(a,),evidence=refs))
    checks=result.candidates[0].cases[0].checks
    assert next(c.status for c in checks if c.kind=="fixture")==expected
    assert result.candidates[0].status != "passed_under_stated_conditions"  # Missing source mass/solids stay unknown.
