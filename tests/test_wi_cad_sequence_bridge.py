import pytest
from work_instruction import cad_sequence_bridge as bridge
import test_wi_search_program_samples as sample


def test_ranking_and_provenance_round_trip():
    req=sample.request()
    loaded=bridge.SearchInput.model_validate_json(req.model_dump_json())
    assert loaded==req
    assert (loaded.ranking.handling_weight,loaded.ranking.reorientation_weight,loaded.ranking.tool_change_weight)==(2.,3.,5.)
    assert loaded.journal.plan.catalogue==req.journal.plan.catalogue


def test_stale_action_scene_or_units_rejected():
    req=sample.request(); cost=req.costs[0]
    for change in ({'scene':sample.source.refs.ref('wrong-scene')},
                   {'costs':(cost.validated_replace(action=sample.source.refs.ref('unknown-action')),)},
                   {'costs':(cost.validated_replace(handling_unit='seconds'),)},
                   {'owner_sha256':'0'*64}):
        with pytest.raises(ValueError): req.validated_replace(**change)


def test_missing_costs_remain_missing_and_negative_weights_rejected():
    req=sample.request()
    assert req.validated_replace(costs=()).costs==()
    with pytest.raises(ValueError): req.ranking.validated_replace(tool_change_weight=-1.)
    with pytest.raises(ValueError): req.costs[0].validated_replace(handling=None)
    missing=req.costs[0].validated_replace(handling=None,limitation='No sourced handling metric')
    assert missing.handling is None


def test_scoring_cannot_substitute_unknown_tool_or_completion_goal():
    req=sample.request()
    cost=req.costs[0].validated_replace(tools=(sample.source.refs.ref('invented-tool'),))
    with pytest.raises(ValueError,match='physical selection'): req.validated_replace(costs=(cost,))
    with pytest.raises(ValueError): req.validated_replace(goals=(req.goals[0].validated_replace(value='positioned'),))
