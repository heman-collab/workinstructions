"""Preserve the state owner's richer planning state at generic context boundaries."""


def validate_state(value,handler):
    if isinstance(value,dict) and 'constraints' in value or hasattr(value,'constraints'):
        # Lazy import avoids the existing state -> catalogue -> handling cycle.
        from .assembly_state import PlanningState
        return PlanningState.model_validate(value)
    return handler(value)
