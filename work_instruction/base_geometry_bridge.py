"""Selected base orientation to existing geometry-action input, without rotation math."""
from . import base_selection as bases, geometry_actions as geometry


def orientation_from_selection(selection, connections):
    selection=bases.verified_result(selection)
    inventory=selection.request.support.request.inventory
    if inventory.request.inputs.request.scene.as_reference()!=connections.request.scene.as_reference():
        raise ValueError('Selected orientation belongs to another scene')
    candidate=next((c for c in inventory.candidates if c.as_reference()==selection.selected_candidate),None)
    if candidate is None:raise ValueError('Base selection has no current orientation candidate')
    return geometry.OrientationInput(record_id=selection.record_id+':orientation',revision=selection.fingerprint(),
        scene=connections.request.scene.as_reference(),pose=candidate.orientation,
        evidence=(selection.as_reference(),candidate.as_reference()))
