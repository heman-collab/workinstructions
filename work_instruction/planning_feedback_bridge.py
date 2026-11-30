"""Version-bound downstream evidence transport, without recasting native verdicts."""
from .assembly_contracts import RecordReference, VersionedRecord, ValidationBundle, ContractContext

SOURCES={
    'wi_selection': {'wi_independent','wi_state_support','wi_review','wi_search_bridge'},
    'wi_independent': {'wi_execution','wi_state_support','wi_attach','wi_state','wi_search_bridge','handling_context'},
}


def records(value):
    if hasattr(type(value),'model_fields'):
        yield value
        for name in type(value).model_fields:
            yield from records(getattr(value,name))
    elif isinstance(value,(tuple,list)):
        for child in value:yield from records(child)
    elif isinstance(value,dict):
        for child in value.values():yield from records(child)


def consume(owner, request, source_owner, source, source_reference, target_reference, native=None):
    """Attach original evidence; only an unchanged scoped bundle may affect readiness.

    Action/state results are not candidate/unit certificates. When the source
    did not perform the consumer's scoped check, retain the whole original and
    ask for that check rather than rewrite its action or state identity.
    """
    if source_owner not in SOURCES.get(owner,set()):raise ValueError('Unsupported planning feedback route')
    if not isinstance(source,VersionedRecord):raise ValueError('Feedback requires an original native result')
    if source.as_reference()!=RecordReference.model_validate(source_reference):raise ValueError('Stale feedback source')
    if request.as_reference()!=RecordReference.model_validate(target_reference):raise ValueError('Stale feedback target request')
    parent=(request.support.request.inventory.request.inputs.request.context if owner=='wi_selection'
            else request.joining.request.context)
    contexts=[v for v in records(source) if isinstance(v,ContractContext)]
    if not contexts:raise ValueError('Feedback source has no assembly context')
    from .assembly_interfaces import _same_context_inputs
    _same_context_inputs(contexts[0],parent)
    ref=source.as_reference()
    evidence={r.record_id:r for r in request.evidence}
    if ref.record_id in evidence and evidence[ref.record_id]!=ref:raise ValueError('Conflicting feedback revision')
    evidence[ref.record_id]=ref
    changes={'evidence':tuple(evidence.values())}
    status='needs_scoped_native_check'
    if native is not None:
        from .base_selection import DownstreamFeedback, CandidateState
        from .subassembly_planner import UnitFeedback
        feedback=(DownstreamFeedback if owner=='wi_selection' else UnitFeedback).model_validate(native)
        bundles=[v for v in records(source) if isinstance(v,ValidationBundle)]
        if not any(v==feedback.validation for v in bundles):
            raise ValueError('Feedback changed or invented the original validation bundle')
        changes['feedback']=(*request.feedback,feedback)
        if owner=='wi_selection':
            state=CandidateState(candidate=feedback.candidate,phase=feedback.phase,
                before_state=feedback.validation.request.before_state,proposed_state=feedback.validation.request.proposed_state)
            changes['states']=tuple(s for s in request.states if (s.candidate,s.phase)!=(state.candidate,state.phase))+(state,)
        status='native_bundle_forwarded'
    updated=request.validated_replace(**changes)
    return updated,dict(source_owner=source_owner,source=source.model_dump(mode='json'),
        target=request.as_reference().model_dump(mode='json'),status=status,
        explanation='Original source evidence retained. Only exact consumer-scoped native validation may establish readiness.')
