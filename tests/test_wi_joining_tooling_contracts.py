"""Exported public contracts, evidence integrity and review-gap regressions."""
from datetime import timedelta
import json
from pathlib import Path

import pytest
import joining_tooling_requirements as tooling
import test_wi_joining_tooling_requirements as samples


def test_exported_contracts_and_offline_example():
    root = Path(__file__).resolve().parents[1]
    index = json.loads((root/"docs/JOINING_TOOLING_REQUIREMENTS_INDEX.json").read_text())
    for item in index["schemas"]:
        assert json.loads((root/item["path"]).read_text()) == getattr(tooling, item["class_name"]).model_json_schema()
    req = tooling.ToolingRequest.model_validate_json((root/index["examples"][0]["path"]).read_text())
    assert tooling.suggest_tools(req).jobs[0].suggested


def test_access_budget_prioritizes_preference_over_alphabetical_id():
    req = samples.request(combos=(samples.combination("a", adapter=True), samples.combination("z")))
    req = samples.update(req, policy=req.policy.validated_replace(max_access_attempts=1))
    rows = samples.assessment(req).candidates
    assert rows[0].rank == 2 and rows[0].access_request is None
    assert rows[1].rank == 1 and rows[1].access_request is not None


def test_distinct_unit_boundary_is_not_silently_treated_as_engineering_acceptance():
    combo = samples.combination(high=24.)
    rating = combo.ratings[0]
    rating = rating.validated_replace(maximum=rating.maximum.validated_replace(value=24000., unit="N*mm"))
    combo = combo.validated_replace(ratings=(rating,))
    row = samples.assessment(samples.request(combos=(combo,))).candidates[0]
    assert row.capability == "unknown" and any("resolution" in reason for reason in row.reasons)


def test_declared_same_unit_boundaries_remain_exact():
    row = samples.assessment(samples.request(combos=(samples.combination(low=24., high=24., error=1.),))).candidates[0]
    assert row.capability == "eligible"


def test_negative_accuracy_and_wrong_subject_are_unresolved():
    for rating_changes in (dict(maximum_absolute_error=samples.measurement("negative", "combination-a", -.1, purpose="uncertainty")),
                           dict(maximum=samples.measurement("wrong-subject", "another-combination", 40.))):
        combo = samples.combination()
        combo = combo.validated_replace(ratings=(combo.ratings[0].validated_replace(**rating_changes),))
        assert samples.assessment(samples.request(combos=(combo,))).candidates[0].capability == "unknown"


def test_unknown_date_interval_cannot_establish_status():
    assert samples.dated(valid_until=None).at(samples.NOW) == "unknown"
    assert samples.dated(valid_from=samples.NOW+timedelta(hours=1)).at(samples.NOW) == "unknown"
    with pytest.raises(ValueError): samples.dated(valid_until=samples.NOW.replace(tzinfo=None))
    with pytest.raises(ValueError): samples.dated(evidence=())


def test_interface_evidence_does_not_hide_a_stale_device_revision():
    combo = samples.combination()
    with pytest.raises(ValueError): combo.validated_replace(tool=combo.tool.validated_replace(revision="2"))


def test_embedded_job_cannot_keep_an_old_context_fingerprint():
    req = samples.request()
    changed = req.jobs[0].validated_replace(settings_basis="Revised engineering basis")
    with pytest.raises(ValueError): req.validated_replace(jobs=(changed,))


def test_duplicate_combination_cannot_change_ranking_by_aliasing():
    combo = samples.combination()
    alias = combo.validated_replace(record_id="alias")
    with pytest.raises(ValueError): samples.request(combos=(combo, alias))


def test_record_budget_rejects_input_without_truncation():
    with pytest.raises(ValueError): samples.request(max_records=1)


def test_unavailable_and_failed_calibration_do_not_change_capability_but_withhold_rank():
    for combo in (samples.combination(availability="negative"), samples.combination().validated_replace(calibration=samples.dated("negative"))):
        row = samples.assessment(samples.request(combos=(combo,))).candidates[0]
        assert row.capability == "eligible" and row.rank is None


def test_access_pose_frame_is_checked():
    req = samples.request()
    with pytest.raises(ValueError): req.jobs[0].access_scope.validated_replace(frame_id="different-frame")


def test_calibration_nonrequirement_requires_declaration_and_preserves_status():
    req = samples.request()
    job = req.jobs[0].validated_replace(calibration_required=False)
    row = samples.assessment(samples.update(req, jobs=(job,))).candidates[0]
    assert row.calibration == "not_required"
    with pytest.raises(ValueError): job.validated_replace(calibration_required="false")
