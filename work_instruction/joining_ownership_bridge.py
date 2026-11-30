"""Return native subassembly ownership findings to joining engineering."""
from . import subassembly_planner as units


def ownership_feedback(result, current_request, validation):
    result = units.reload_subassemblies(result.model_dump_json(), current_request)
    result = units.verified_result(result)
    previous = result.request.joining.validation.request
    current = (previous.connections.as_reference() == validation.connections.as_reference()
               and previous.specifications == validation.specifications)
    selected = set(result.request.selected_scope_ids)
    rows = [{"scope_id": c.scope_id, "target": c.target.as_reference().model_dump(mode="json"),
             "internal_joint_ids": list(c.internal_joint_ids), "boundary_joint_ids": list(c.boundary_joint_ids),
             "selected": c.scope_id in selected, "ownership_conflicts": list(c.ownership_conflicts)}
            for c in result.candidates]
    return {"source": result.as_reference().model_dump(mode="json"),
            "validation_request": validation.as_reference().model_dump(mode="json"),
            "status": "current" if current else "superseded_requires_new_subassembly_pass",
            "scopes": rows,
            "blocking_findings": [f for row in rows if current and row["selected"]
                                  for f in row["ownership_conflicts"]]}
