"""Bind computational settings to native request budgets; retain engineering policy."""
from . import planning_settings as settings

OWNERS={'wi_start','wi_motion','wi_state_motion','wi_state_support','wi_execution','wi_search_bridge','wi_sequence'}


def bind(snapshot,owner,request):
    subset=snapshot.for_consumer(owner)
    if subset.issues:raise settings.SettingsResolutionError(subset.issues)
    values={v.key:v.selection.value for v in subset.settings if isinstance(v.selection,settings.SetValue)}
    checks=[]
    if owner in {'wi_search_bridge','wi_sequence'}:
        checks.extend((('search attempts',request.limits.max_attempts,values['search.max_expansions']),
                       ('search frontier',request.limits.max_frontier,values['search.max_candidates']),
                       ('search solutions',request.limits.max_solutions,values['search.max_candidates'])))
        if 'search.time_budget' in values:
            checks.append(('search seconds',request.limits.max_seconds,values['search.time_budget'].value))
    elif owner=='wi_start':
        checks.append(('start attempts',request.policy.max_attempts,min(values['search.max_expansions'],values['search.max_candidates'])))
        if 'search.travel_bound' in values and request.policy.maximum_travel_mm is not None:
            checks.append(('start travel',request.policy.maximum_travel_mm,values['search.travel_bound'].value*1000))
    elif owner=='wi_motion':
        checks.extend((('geometry pair evaluations',request.max_pairs,values['solver.max_evaluations']),
                       ('numerical length roundoff',request.policy.numerical_tolerance_mm,values['numerical.length_roundoff'].value*1000)))
    elif owner=='wi_state_motion':checks.append(('installation attempts',request.max_attempts,values['solver.max_evaluations']))
    elif owner=='wi_state_support':checks.append(('support cases',request.max_cases,values['solver.max_evaluations']))
    elif owner=='wi_execution':
        from .state_execution_checks import validation_request
        checks.append(('specialist dispatches',len(validation_request(request).checks),values['solver.max_evaluations']))
    for label,actual,limit in checks:
        if actual>limit:raise ValueError(f'{owner}: {label} ({actual}) exceeds effective settings limit ({limit}); revise the native request')
    # These owners have bounded native loops, but no time interrupt/refinement or
    # configurable angular/relative kernel. Do not silently ignore explicit overrides.
    unsupported={'search.time_budget','search.max_refinements','numerical.angular_roundoff','numerical.relative_roundoff'}
    if owner in {'wi_search_bridge','wi_sequence'}:
        unsupported.discard('search.time_budget')
    for override in snapshot.request.overrides:
        if override.key in unsupported and override.key in {s.key for s in subset.settings}:
            if isinstance(override.selection,settings.SetValue):
                raise ValueError(owner+': native capability does not implement explicit setting '+override.key)
    return settings.bind_result(snapshot,owner,implementation_revision='native-validation-settings-1',
                                dependencies=(request.as_reference(),))
