"""Read-only CAD proposal inputs; units remain explicit, unapproved hypotheses."""
from .cad_sequence_proposal import Bounds, OccurrenceEnvelope, UnitHypothesis
from .plan import OwnerPayload
from .contract_core import canonical_json_bytes
from .assembly_contracts import AssemblyModel,InputSnapshot,Occurrence,FrameDefinition


def envelope_model(scene):
    """Inventory/placements for envelope diagnostics; never claim missing solids loaded."""
    if scene.model is not None:return scene.model
    world=scene.request.catalog.request.structure.request.world_frame_id
    frames={world:FrameDefinition(frame_id=world)};occurrences=[]
    for item in scene.occurrences:
        original=item.original;pose=original.world_transform
        if original.definition_id is None or original.parent_status=='unresolved' or pose is None:
            raise ValueError('Envelope proposal requires known CAD identities, hierarchy and world placements')
        frames[pose.child_frame_id]=FrameDefinition(frame_id=pose.child_frame_id,parent_frame_id=world,placement=pose)
        issues=tuple(dict.fromkeys((*original.issues,*item.issues,
            'Envelope-only diagnostic inventory; live solid verification is incomplete')))
        occurrences.append(Occurrence(occurrence_id=original.occurrence_id,definition_id=original.definition_id,
            source_id=original.source.source.source_id,parent_occurrence_id=original.parent_occurrence_id,
            geometry_reference=item.geometry_reference,placement=pose,issues=issues))
    return AssemblyModel(record_id=scene.record_id+':envelope-model',revision=scene.revision,context=scene.request.context,
        inputs=InputSnapshot(sources=scene.request.sources,bom_rows=scene.request.matching.request.bom.rows,
            occurrences=tuple(occurrences),mappings=scene.request.matching.matching.mappings),frames=tuple(frames.values()))


def proposal_inputs(scene, properties, connections):
    model=envelope_model(scene)
    if properties.request.features.request.catalog.as_reference()!=scene.request.catalog.as_reference():
        raise ValueError('Proposal bounds belong to a different CAD catalogue')
    if properties.request.features.request.placements!=scene.request.placements:
        raise ValueError('Proposal bounds use different occurrence placements')
    if connections.request.scene.as_reference()!=scene.as_reference():
        raise ValueError('Proposal connections belong to a different scene')
    frame=scene.request.catalog.request.structure.request.world_frame_id
    known=model.occurrence_ids()
    measured={p.occurrence_id:p for p in properties.properties.occurrences}
    envelopes=[]
    for identity in sorted(known):
        item=measured.get(identity);box=item.world_envelope if item else None
        if box is not None and box.frame_id!=frame:
            raise ValueError('Proposal bounds are not in the assembly world frame')
        envelopes.append(OccurrenceEnvelope(occurrence_id=identity,
            bounds=Bounds(minimum=box.minimum_mm,maximum=box.maximum_mm) if box else None,
            evidence=properties.as_reference(),unresolved_reason=None if box else 'No measured world envelope retained for this occurrence'))
    units=tuple(UnitHypothesis(unit_id='candidate:'+identity,occurrence_ids=(identity,),
        evidence=(model.as_reference(),),assumption='Diagnostic candidate: treat this physical occurrence as one unit; not an approved subassembly or handling method') for identity in sorted(known))
    payload=OwnerPayload(record_id='proposal-connections:'+connections.record_id,revision=connections.revision,
        owner_schema=connections.schema_version,data_json=canonical_json_bytes(connections.model_dump(mode='json')).decode(),
        evidence=(connections.as_reference(),))
    return dict(frame_id=frame,envelopes=tuple(envelopes),units=units,
        interfaces=(connections.as_reference(),),interface_records=(payload,))
