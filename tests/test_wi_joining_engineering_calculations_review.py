"""Independent boundary and cancellation regressions; no CAD execution."""
import pytest

import test_wi_joining_engineering_calculations as samples

calc = samples.calc


@pytest.fixture(scope="module")
def calculation_request():
    return samples.prepared_request()


@pytest.mark.parametrize("selected,method", [
    ("welding", "welding_current_from_geometry/1"),
    ("adhesive_bonding", "adhesive_joint_strength/1"),
    ("interference_fit", "interference_contact_pressure/1"),
])
def test_explicit_unimplemented_joining_method_reports_missing_capability(calculation_request, selected, method):
    original = calculation_request.jobs[0]
    job = original.validated_replace(selected_method=selected, case=original.case.validated_replace(method=method))
    result = calc.calculate_joining(calculation_request.validated_replace(jobs=(job,)))
    item = result.results[0]
    assert item.status == "unsupported"
    assert item.assessment is not None and item.assessment.status == "unsupported"
    assert not item.assessment.values
    assert item.original == job
    assert result.coverage.unsupported_jobs == 1


def test_known_fastening_equation_cannot_be_applied_to_selected_welding(calculation_request):
    job = calculation_request.jobs[0].validated_replace(selected_method="welding")
    item = calc.calculate_joining(calculation_request.validated_replace(jobs=(job,))).results[0]
    assert item.status == "unresolved"
    assert item.assessment is None or not item.assessment.values


def axial_job(calculation_request, *, fraction, preload, load):
    job = next(j for j in calculation_request.jobs if j.case.method == "axial_bolt_load/1")
    case = samples.case("axial_bolt_load/1", hardware=job.case.hardware_occurrence_id,
        load_fraction=(fraction, "dimensionless", "ratio"), preload=(preload, "N", "force"),
        external_tension=(load, "N", "force"))
    return job.validated_replace(case=case)


@pytest.mark.parametrize("fraction,preload", [(.9, 1.), (.8, 2.)])
def test_float_cancellation_cannot_turn_nominal_separation_into_closed_joint(calculation_request, fraction, preload):
    # Fpre=(1-C)*P exactly for these supplied decimal values. A positive binary
    # cancellation residue cannot establish that the closed-joint model applies.
    job = axial_job(calculation_request, fraction=fraction, preload=preload, load=10.)
    item = calc.calculate_joining(calculation_request.validated_replace(jobs=(job,))).results[0]
    assert item.status in {"outside_applicability", "unresolved"}
    assert item.assessment is not None and not item.assessment.values
    assert item.assessment.criterion == "not_assessed"


@pytest.mark.parametrize("load,expected", [(9.9, "calculated"), (10.1, "outside_applicability")])
def test_numerical_separation_handling_preserves_clearly_closed_and_separated_controls(calculation_request, load, expected):
    job = axial_job(calculation_request, fraction=.9, preload=1., load=load)
    item = calc.calculate_joining(calculation_request.validated_replace(jobs=(job,))).results[0]
    assert item.status == expected
    if expected == "calculated":
        assert samples.quantities(item.assessment) == pytest.approx({
            "bolt_load_increment": 8.91, "bolt_load": 9.91, "remaining_clamp_force": .01})
    else:
        assert not item.assessment.values


@pytest.mark.parametrize("role", ["diameter", "member_thickness"])
def test_bearing_inputs_keep_their_distinct_hardware_and_member_subjects(calculation_request, role):
    job = next(j for j in calculation_request.jobs if j.case.method == "side_bearing_pressure/1")
    wrong_subject = job.case.member_occurrence_id if role == "diameter" else job.case.hardware_occurrence_id
    parameters = tuple(p.validated_replace(attribution=p.attribution.validated_replace(subject_id=wrong_subject))
        if p.attribution.role == role else p for p in job.case.parameters)
    changed = job.validated_replace(case=job.case.validated_replace(parameters=parameters))
    item = calc.calculate_joining(calculation_request.validated_replace(jobs=(changed,))).results[0]
    assert item.status == "unresolved" and not item.assessment.values
    assert item.original == changed
    assert any("subject mismatch" in issue for issue in item.assessment.issues)


def test_changed_applicability_evidence_is_rejected_against_current_context(calculation_request):
    job = calculation_request.jobs[0]
    first, *others = job.case.applicability
    first = first.validated_replace(evidence=(first.evidence[0].validated_replace(revision="different"),))
    job = job.validated_replace(case=job.case.validated_replace(applicability=(first, *others)))
    with pytest.raises(ValueError, match="evidence is absent/stale"):
        calculation_request.validated_replace(jobs=(job,))


def test_overflow_after_intermediate_area_does_not_publish_partial_candidate_values():
    case = samples.case("side_bearing_pressure/1", diameter=(1e-150, "m", "length"),
        member_thickness=(1e-150, "m", "length"), bearing_load=(1e100, "N", "force"))
    result = calc.evaluate_case(case)
    assert result.status == "unresolved" and not result.values
    assert len(result.conversions) == 3
    assert any("Numerical calculation unavailable" in issue for issue in result.issues)


def test_candidate_handoff_cannot_be_relabelled_as_the_other_consumer(calculation_request):
    current = calculation_request.validated_replace(jobs=(calculation_request.jobs[0],))
    result = calc.calculate_joining(current)
    handoff = calc.calculation_handoff(result, current, "Joining specification validator")
    with pytest.raises(ValueError, match="another consumer"):
        calc.reload_handoff(handoff.model_dump_json(), current, "Joining tooling requirements")


@pytest.mark.parametrize("usable,required", [
    ((.7, "m", "length"), (70., "cm", "length")),
    ((3., "in", "length"), (76.2, "mm", "length")),
])
def test_equivalent_engagement_units_cannot_create_a_definite_shortfall(usable, required):
    result = calc.evaluate_case(samples.case("full_thread_engagement/1",
        usable_engagement=usable, required_engagement=required))
    assert result.criterion != "not_satisfied"
    if result.status == "calculated":
        assert result.criterion == "satisfied"
        assert samples.quantities(result)["engagement_margin"] == 0.
    else:
        assert result.status == "unresolved" and result.criterion == "not_assessed"


def test_a_small_real_engagement_shortfall_is_not_accepted_as_numerical_tolerance():
    result = calc.evaluate_case(samples.case("full_thread_engagement/1",
        usable_engagement=(7.999999999, "mm", "length"), required_engagement=(8., "mm", "length")))
    assert result.criterion != "satisfied"
    if result.status == "calculated":
        assert result.criterion == "not_satisfied"
        assert samples.quantities(result)["engagement_margin"] < 0


def test_equivalent_annular_diameters_cannot_create_positive_bearing_area():
    result = calc.evaluate_case(samples.case("annular_bearing_pressure/1",
        contact_diameter=(70., "cm", "length"), hole_diameter=(.7, "m", "length")))
    assert result.status in {"outside_applicability", "unresolved"}
    assert not result.values


def test_real_positive_annular_area_control_preserves_supplied_units():
    original = samples.case("annular_bearing_pressure/1",
        contact_diameter=(71., "cm", "length"), hole_diameter=(.7, "m", "length"))
    result = calc.evaluate_case(original)
    assert result.status == "calculated" and result.original == original
    assert samples.quantities(result)["projected_bearing_area"] == pytest.approx(.003525*samples.pi)


def test_axial_unit_conversion_residue_cannot_establish_remaining_clamp():
    # C=0 reduces the nominal separation boundary to equal preload/tension.
    # Unit normalization maps 700 mN to 0.7000000000000001 N in binary floats.
    original = samples.case("axial_bolt_load/1", preload=(700., "mN", "force"),
        load_fraction=(0., "dimensionless", "ratio"), external_tension=(.7, "N", "force"))
    result = calc.evaluate_case(original)
    assert result.status in {"outside_applicability", "unresolved"}
    assert not result.values


def test_axial_fraction_unit_conversion_residue_is_propagated_through_external_load():
    # The percent-to-ratio conversion residue is amplified by external tension;
    # examining only force-output spacing misses this nominal separation case.
    original = samples.case("axial_bolt_load/1", preload=(1., "N", "force"),
        load_fraction=(99.9, "percent", "ratio"), external_tension=(1000., "N", "force"))
    result = calc.evaluate_case(original)
    assert result.status in {"outside_applicability", "unresolved"}
    assert not result.values
