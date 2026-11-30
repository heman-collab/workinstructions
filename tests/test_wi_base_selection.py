from functools import lru_cache
import json
import pytest
from work_instruction import base_selection as selection
from work_instruction.assembly_contracts import ValidationBundle, ValidationRequest, ValidationReceipt
import test_wi_base_support_planner as source
import test_wi_joining_tooling_requirements as samples


@lru_cache(maxsize=1)
def request():
    support = source.support.evaluate_support(source.request())
    policy = selection.RankingPolicy(record_id="ranking",revision="1",preferences=("fewer_members","fewer_fixtures"),
        max_attempts=2,evidence=(samples.ref("ranking-source"),))
    return selection.SelectionRequest(record_id="selection",revision="1",support=support,policy=policy,
        evidence=policy.evidence,owner_sha256=selection.owner_stamp())


def feedback(req, candidate, phase, outcome="passed"):
    context = samples.context_for(req.support.request.inventory.request.inputs.request.context,req.support,candidate)
    owner = "wi_state_support" if phase == "intermediate_support" else "wi_sequence"
    scope = dict(targets=tuple(dict(kind="occurrence",target_id=o) for o in candidate.occurrence_ids),
        phases=(phase,),geometry_basis="nominal_only")
    validation = ValidationRequest(record_id=phase+":request",revision="1",context=context,
        action=candidate.as_reference(),before_state=samples.ref("before"),proposed_state=samples.ref("after"),
        checks=(dict(check_id=phase,owner_id=owner,required_basis="native_check",scope=scope),))
    receipt = ValidationReceipt(record_id=phase+":receipt",revision="1",context=context,
        validation_request=validation.as_reference(),check_id=phase,owner_id=owner,basis="native_check",outcome=outcome,
        coverage="full_requested_scope",scope=scope,original_artifacts=(),evidence=(samples.ref("owner-evidence"),),
        explanation="Synthetic owner report for ranking reference test; not actual physical validation")
    bundle = ValidationBundle(record_id=phase+":bundle",revision="1",context=context,request=validation,receipts=(receipt,),
        status="complete" if outcome == "passed" else "blocked" if outcome == "failed" else "partial")
    f = selection.DownstreamFeedback(record_id=phase+":feedback",revision="1",candidate=candidate.as_reference(),
        support=req.support.as_reference(),phase=phase,validation=bundle)
    state = selection.CandidateState(candidate=candidate.as_reference(),phase=phase,before_state=validation.before_state,proposed_state=validation.proposed_state)
    return f,state


def test_missing_physics_is_provisional_and_ties_are_explicit():
    result = selection.select_base(request())
    assert result.status == "provisional"
    assert result.ranked[0].tie and result.ranked[0].rank == result.ranked[1].rank == 1
    assert all(r.physics_status == "unresolved" for r in result.ranked)
    assert len(result.reevaluation) == 2


def test_attempt_ledger_prevents_unchanged_retries():
    req = request()
    result = selection.select_base(req)
    resumed = selection.select_base(req.validated_replace(attempted_fingerprints=result.attempted_fingerprints))
    assert not resumed.reevaluation
    assert resumed.status == "provisional"
    assert len(resumed.attempted_fingerprints) == 2


def test_failed_downstream_is_distinct_from_unresolved_and_alternative_is_chosen():
    req = request(); candidate = req.support.request.inventory.candidates[0]
    failed,state = feedback(req,candidate,"starting_group_build","failed")
    result = selection.select_base(req.validated_replace(feedback=(failed,),states=(state,)))
    assert result.selected_candidate != candidate.as_reference()
    assert next(r for r in result.ranked if r.candidate == candidate.as_reference()).eligibility == "blocked"
    unresolved,_ = feedback(req,candidate,"starting_group_build","unresolved")
    assert selection.feedback_status(unresolved) == "unresolved"


def test_stale_or_wrong_phase_feedback_is_rejected():
    req = request(); candidate = req.support.request.inventory.candidates[0]
    f,state = feedback(req,candidate,"starting_group_build")
    with pytest.raises(ValueError): req.validated_replace(feedback=(f,),states=())
    with pytest.raises(ValueError): req.validated_replace(feedback=(f.validated_replace(support=samples.ref("other")),),states=(state,))
    wrong = f.validated_replace(phase="sequence")
    with pytest.raises(ValueError): req.validated_replace(feedback=(wrong,),states=(state.validated_replace(phase="sequence"),))


def test_physics_pass_is_not_buildability_and_fixture_candidate_can_qualify():
    req = request(); inventory = req.support.request.inventory.candidates
    # Pure ranking reference: do not present these synthetic outcomes as an
    # owner-validated SupportResult or serialize them as production evidence.
    rows = tuple(r.validated_replace(status="passed_under_stated_conditions") for r in req.support.candidates)
    partial = selection.rank_candidates(inventory,rows,(),(),req.policy)
    assert all(r.eligibility == "provisional" for r in partial)
    returned = tuple(feedback(req,inventory[0],p)[0] for p in selection.PHASES)
    full = selection.rank_candidates(inventory,rows,(),returned,req.policy)
    assert full[0].eligibility == "eligible" and full[0].candidate == inventory[0].as_reference()
    # The ranking layer never excludes an otherwise eligible candidate merely
    # because the support owner used a fixture; availability/capacity is there.
    assert full[0].physics_status == "passed_under_stated_conditions"


def test_changed_selection_invalidates_old_prerequisites_and_actions():
    req = request(); old = selection.select_base(req)
    prior = selection.PreviousSelection(selection=old.as_reference(),candidate=old.selected_candidate,
        support=req.support.as_reference(),dependent_prerequisites_and_actions=(samples.ref("old-prerequisite"),samples.ref("old-action")))
    selected = next(c for c in req.support.request.inventory.candidates if c.as_reference() == old.selected_candidate)
    f,state = feedback(req,selected,"sequence","failed")
    changed = selection.select_base(req.validated_replace(previous=prior,feedback=(f,),states=(state,)))
    assert changed.invalidated_dependencies == prior.dependent_prerequisites_and_actions


def test_replay_and_tampering():
    req = request(); result = selection.select_base(req)
    assert selection.reload_selection(result.model_dump_json(),req) == result
    data = result.model_dump(mode="json"); data["status"] = "selected_under_stated_conditions"
    with pytest.raises(ValueError): selection.SelectionResult.model_validate_json(json.dumps(data))
