"""Transport exact, uncommitted execution evidence to the tooling owner."""
def access_feedback(access, execution, result, combination):
    from joining_tooling_requirements import AccessRequest, AccessFeedback, ToolCombination
    from .state_execution_checks import CheckExecutionRequest, ExecutionResult, validation_request
    access=AccessRequest.model_validate(access)
    execution=CheckExecutionRequest.model_validate(execution)
    result=ExecutionResult.model_validate(result)
    combination=ToolCombination.model_validate(combination)
    expected=validation_request(execution)
    if result.request!=execution.as_reference() or result.bundle.request!=expected or result.environment!=execution.environment:
        raise ValueError('Tool feedback belongs to another execution proposal')
    if result.applicability!=execution.applicability or result.conditions!=execution.conditions:
        raise ValueError('Tool feedback changed execution applicability or conditions')
    receipts={r.as_reference():r for r in result.bundle.receipts}
    if any(r.as_reference() not in receipts for r in result.original_receipts):
        raise ValueError('Tool feedback original receipts differ from its bundle')
    if (access.scope.action,access.scope.state)!=(expected.action,expected.before_state):
        raise ValueError('Tool access action/state differs from execution')
    if access.combination!=combination.as_reference():raise ValueError('Tool access combination is stale')
    geometry=tuple(dict.fromkeys(g for d in (combination.tool,*combination.adapters) for g in d.geometry))
    if access.geometry!=geometry:raise ValueError('Tool access geometry is stale')
    # ExecutionResult carries action validation, not an AccessFeedback verdict
    # for this exact AccessRequest. Retain it for the responsible owner without
    # inventing a rule that converts generic action/motion success into access.
    return AccessFeedback(record_id=access.record_id+':execution:'+result.fingerprint(),revision='1',request=access,
        status='unknown',coverage='partial',
        evidence=(execution.as_reference(),result.as_reference(),result.bundle.as_reference(),
                  *(r.as_reference() for r in result.original_receipts)),
        reason='Original proposal-bound execution bundle retained; exact native access verdict not supplied. No state transition committed.')
