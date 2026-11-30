"""Offline canonical fixtures for Programs 16-20; no physical approval claimed."""
from functools import lru_cache
from work_instruction import cad_sequence_bridge as bridge
import test_wi_action_program_samples as source


@lru_cache(maxsize=1)
def request():
    journal = source.journal()
    ranking = bridge.RankingPolicy(record_id='objective', revision='1', handling_weight=2., reorientation_weight=3.,
        tool_change_weight=5., handling_unit='normalized_handling_points', score_unit='weighted_points', initial_tools=(),
        initial_tool_convention='charge_change_from_declared_initial_set',
        tool_change_convention='one_per_change_of_nonempty_physical_tool_set_keep_on_toolless_action',
        reorientation_semantics='Declared count of changes of assembly orientation per action',
        tie_break='canonical_action_history_lexicographic', evidence=(source.refs.ref('scoring-method'),))
    tool=source.refs.device('combination-a:tool')
    selections=tuple(bridge.ToolSelection(record_id=a.record_id+':physical-selection',revision='1',action=a.as_reference(),
        source_packages=a.tools,devices=(tool.as_reference(),),evidence=(source.refs.ref('supplied-selected-combination'),))
        for a in journal.plan.catalogue.actions if a.tools)
    costs = tuple(bridge.ActionCost(record_id=a.record_id+':cost', revision='1', action=a.as_reference(), handling=1.,
        handling_unit=ranking.handling_unit, reorientations=0, tools=(tool.as_reference(),) if a.tools else (), evidence=ranking.evidence) for a in journal.plan.catalogue.actions)
    return bridge.SearchInput(record_id='search-test', revision='1', journal=journal,
        goals=tuple(bridge.SearchGoal(kind='action',target_id=a.record_id,value='completed',evidence=ranking.evidence) for a in journal.plan.catalogue.actions),
        ranking=ranking, costs=costs,tool_inventory=(tool,),tool_selections=selections,limits=bridge.SearchLimits(max_attempts=100,max_depth=20,max_frontier=100,max_solutions=20,
            max_seconds=120.,max_checkpoint_bytes=50_000_000), scene=journal.plan.scene, connections=journal.plan.connections,
        validation_policy=source.refs.ref('validation-policy'),validation_dependencies=(source.refs.ref('workplace-source'),tool.as_reference(),*(s.as_reference() for s in selections)),
        owner_sha256=bridge.owner_stamp())


def validate(journal, intent, proposed):
    packet = source.packet(journal, intent.request.action_id, intent.request.idempotency_key)
    # Tests use the same canonical intent builder as the engine.
    assert packet.intent == intent
    return bind_packet(packet)


def bind_packet(packet, req=None):
    req=req or request()
    v=packet.validation.request.validated_replace(environment=(req.validation_policy,*req.validation_dependencies))
    receipts=tuple(r.validated_replace(validation_request=v.as_reference()) for r in packet.validation.receipts)
    return packet.validated_replace(validation=packet.validation.validated_replace(request=v,receipts=receipts))
