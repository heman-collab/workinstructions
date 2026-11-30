"""Carry the selection owner's bounded retry into the candidate owner."""
from hashlib import sha256
from . import base_selection as selection
from .contract_core import canonical_json_bytes


def bind_retry(request, result, current_request, attempt):
    result=selection.reload_selection(result.model_dump_json(),current_request)
    if attempt not in {r.attempt_sha256 for r in result.reevaluation}:
        raise ValueError('Unknown, stale or exhausted base reevaluation')
    previous=result.request.support.request.inventory.request
    if request.inputs.as_reference()!=previous.inputs.as_reference():
        raise ValueError('Base retry uses different source inputs')
    for field in ('max_scopes','max_members_per_scope','max_candidates','max_axis_orientations'):
        if getattr(request.policy,field)>getattr(previous.policy,field):
            raise ValueError('Base retry exceeds original candidate budget')
    refs={r.record_id:r for r in request.evidence}
    for record in (result,result.request.support):
        ref=record.as_reference()
        if ref.record_id in refs and refs[ref.record_id]!=ref:raise ValueError('Stale retry evidence')
        refs[ref.record_id]=ref
    revision=sha256(canonical_json_bytes({'request':request.as_reference().model_dump(mode='json'),
        'selection':result.as_reference().model_dump(mode='json'),'attempt':attempt})).hexdigest()
    return request.validated_replace(revision=revision,evidence=tuple(refs.values()))
