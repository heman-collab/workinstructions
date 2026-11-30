"""Publish existing compiler requirements and catalogue mappings as one boundary."""
from . import assembly_loop as compiler, assembly_action_plan as actions, assembly_precedence as precedence


def graph(compilation, plan=None):
    compilation=compiler.CompilerResult.model_validate(compilation)
    compiler.units.verified_result(compilation.request.units)
    rules=()
    mappings=()
    if plan is not None:
        plan=actions.verified_plan(plan)
        rules=precedence.rules_from_compilation(plan,compilation)
        mappings=tuple(m for m in plan.mappings if m.unit_id is not None)
    return dict(schema_version='unit-action-graph/1',
        status='mapped' if plan is not None else 'awaiting_canonical_catalogue',
        units=compilation.request.units.as_reference(),compilation=compilation.as_reference(),
        catalogue=plan.catalogue.as_reference() if plan else None,
        requirements=compilation.mappings,actions=mappings,constraints=rules,
        issues=compilation.issues,authority='planning_dependencies_not_physical_completion')
