import pytest
from work_instruction.proposal_input_bridge import proposal_inputs
from work_instruction.cad_sequence_proposal import ProposalRequest,propose_sequence
from test_wi_assembly_interfaces import prepared,settings
from work_instruction.assembly_interfaces import query_connections
import cad_physical_properties as physical

@pytest.fixture(scope='module')
def sample(tmp_path_factory):
    data=prepared(tmp_path_factory.mktemp('proposal-bridge'),with_mating=False,snapshot=settings(diagnostic=True))
    request=physical.PropertyRequest(record_id='physical',revision='1',features=data.features.result,metadata=data.metadata.result,engine=physical.engine_stamp())
    measured=physical.build_physical_properties(request,data.features,data.metadata).result
    return data,measured,query_connections(data.request)

def test_exact_world_boxes_and_hypotheses_reach_native_proposal(sample):
    data,measured,connections=sample
    values=proposal_inputs(data.scene.result,measured,connections)
    assert len(values['envelopes'])==2 and len(values['units'])==2
    assert all(u.status=='hypothesis' for u in values['units'])
    assert {o for u in values['units'] for o in u.occurrence_ids}==data.scene.result.model.occurrence_ids()
    for box in values['envelopes']:
        original=next(p for p in measured.properties.occurrences if p.occurrence_id==box.occurrence_id)
        assert box.bounds.minimum==original.world_envelope.minimum_mm
        assert box.bounds.maximum==original.world_envelope.maximum_mm
    request=ProposalRequest(record_id='derived-proposal',revision='1',context=data.scene.result.model.context,
        model=data.scene.result.model,settings=data.request.settings,**values)
    result=propose_sequence(request)
    assert result.request==request
    assert not request.fixed_base_units

def test_foreign_connection_scene_is_rejected(sample):
    from types import SimpleNamespace as N
    data,measured,connections=sample
    foreign=N(request=N(scene=N(as_reference=lambda:'foreign')))
    with pytest.raises(ValueError,match='different scene'):
        proposal_inputs(data.scene.result,measured,foreign)


def test_envelope_diagnostic_retains_unavailable_solid_without_fabricating_geometry(sample):
    from types import SimpleNamespace as N
    from work_instruction.proposal_input_bridge import envelope_model
    data,measured,connections=sample
    scene=data.scene.result
    unavailable=scene.occurrences[0].validated_replace(geometry_reference=None,issues=('Live registry unavailable',))
    diagnostic=N(model=None,request=scene.request,record_id=scene.record_id,revision=scene.revision,
        occurrences=(unavailable,*scene.occurrences[1:]),as_reference=scene.as_reference)
    model=envelope_model(diagnostic)
    assert len(model.inputs.occurrences)==len(scene.occurrences)
    assert model.inputs.occurrences[0].geometry_reference is None
    values=proposal_inputs(diagnostic,measured,connections)
    request=ProposalRequest(record_id='envelope-only',revision='1',context=model.context,model=model,
        settings=data.request.settings,**values)
    result=propose_sequence(request)
    assert result.physical_validation=='not_assessed' and not result.release_authorized
