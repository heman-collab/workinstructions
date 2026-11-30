import pytest
from work_instruction import support_prerequisite_bridge as bridge
import test_wi_action_program_samples as sample
import test_wi_base_selection as base_sample

def request():
    result=bridge.selection.select_base(base_sample.request())
    return bridge.HandoffRequest(record_id='base-prereq-test',revision='1',selection=result,plan=sample.plan(),mappings=(),evidence=(),owner_sha256=bridge.owner_stamp())

def test_missing_mappings_stay_unresolved_without_invented_actions():
    req=request(); result=bridge.handoff_prerequisites(req)
    assert result.requirements
    assert all(r.before is None and r.after is None for r in result.requirements)
    assert any(r.status=='unresolved' for r in result.requirements)
    assert req.plan.catalogue==sample.plan().catalogue

def test_no_base_selection_support_or_joining_redispatch(monkeypatch):
    req=request()
    def fail(*a,**k): raise AssertionError('Forbidden physical owner dispatch')
    monkeypatch.setattr(bridge.selection,'_derive',fail)
    monkeypatch.setattr(bridge.selection.physics,'_derive',fail)
    monkeypatch.setattr(bridge.catalogue.joining.validator,'_derive',fail)
    assert bridge.handoff_prerequisites(req).requirements

def test_unknown_action_mapping_retains_precise_gap():
    req=request(); selected=req.selection.selected_candidate
    mapping=bridge.BaseActionMapping(candidate=selected,positioning=(sample.refs.ref('missing-action'),),completion=(),dependent_actions=(),evidence=(sample.refs.ref('mapping-source'),))
    result=bridge.handoff_prerequisites(req.validated_replace(mappings=(mapping,),evidence=mapping.evidence))
    assert any('Unknown/stale canonical' in r.reason for r in result.requirements)

def test_stale_base_result_rejects_without_recalculation():
    req=request(); raw=req.model_dump(mode='json'); raw['selection']['status']='blocked'
    with pytest.raises(ValueError,match='Unverified'): bridge.HandoffRequest.model_validate(raw)
