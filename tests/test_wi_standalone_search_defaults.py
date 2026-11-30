from work_instruction.standalone_search_defaults import with_search_defaults
from work_instruction.planning_settings import SettingsRequest,resolve_settings
from work_instruction.cad_sequence_proposal import resolved_policy

def test_geometry_derived_defaults_resolve_native_proposal_policy():
    cad={'units':{'length':'mm'},'instances':[{'bounds_world_mm':{'min':[0,0,0],'max':[3,4,0]}}]}
    inputs,record=with_search_defaults({'title':'preserve'},cad)
    policy=resolved_policy(resolve_settings(SettingsRequest.model_validate(inputs['settings'])))
    assert policy.travel_mm==10 and policy.time_seconds==30
    assert inputs['title']=='preserve' and record.authority.startswith('computational')

def test_existing_overrides_and_explicit_disabled_are_preserved():
    from work_instruction.assembly_contracts import VersionedRecord
    original={'settings':{'project_source':VersionedRecord(record_id='user',revision='1').as_reference().model_dump(mode='json'),'overrides':[{'key':'search.travel_bound','selection':{'state':'set','value':{'value':7,'unit':'mm','quantity_kind':'length'}}},{'key':'search.time_budget','selection':{'state':'disabled'}}]}}
    result,record=with_search_defaults(original,{})
    assert result==original and record is None

def test_partial_override_retains_original_source_and_unset_intent():
    from work_instruction.assembly_contracts import VersionedRecord
    original={'settings':{'project_source':VersionedRecord(record_id='user',revision='1').as_reference().model_dump(mode='json'),'overrides':[{'key':'search.travel_bound','selection':{'state':'unset'}}]}}
    result,record=with_search_defaults(original,{})
    assert result['settings']['overrides'][0]==original['settings']['overrides'][0]
    assert record.original_settings==original['settings']
    assert list(record.generated)==['search.time_budget']
