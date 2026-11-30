"""Lossless transport from native unresolved requirements to workflow questions.

The reconciliation owner still decides validity. Questions do not approve a
proposed value or choose a winner between conflicting source observations.
"""
from hashlib import sha256
from .assembly_contracts import InformationRequest, Quantity, normalize_quantity
from .contract_core import canonical_json_bytes


def questions_for_reconciliations(results, context, stage):
    questions=[]
    for result in results:
        result.request.context.assert_extension_of(context)
        for item in result.requirements:
            if item.status=='resolved': continue
            identity=sha256(canonical_json_bytes([result.request.record_id,item.owner_id,item.property])).hexdigest()
            units={o.normalized_unit for o in item.observations if o.normalized_unit is not None}
            unit=item.unit or (next(iter(units)) if len(units)==1 else None)
            if unit is None and item.quantity_kind not in {None,'text'} and not item.kind_conflict:
                original_units={o.original.unit for o in item.observations if o.original.unit is not None}
                if len(original_units)==1:
                    candidate=next(iter(original_units))
                    try:
                        # Unit-only probe; no measurement is added to source evidence.
                        normalize_quantity(Quantity(value=1,unit=candidate,quantity_kind=item.quantity_kind),candidate)
                        unit=candidate
                    except ValueError:
                        pass
            numeric=item.quantity_kind not in {None,'text'} and unit is not None and not item.kind_conflict
            questions.append(InformationRequest(question_id='requirement:'+identity,revision=result.fingerprint(),
                request=context.request,source_bindings=context.sources,requesting_owner='plan_contract',stage=stage,
                affected=({'kind':'part' if item.owner_id==result.request.part_id else 'input_field',
                    'object_id':item.owner_id,'field':item.property},),
                question='Supply an evidenced '+item.property+' for '+item.owner_id+'. Current reconciliation status: '+item.status+'.',
                expected_type='number' if numeric else 'text',expected_unit=unit if numeric else None,
                acceptance_basis='Original requirement owner must validate the source-bound declaration against reconciliation '+result.as_reference().record_id+
                    ' revision '+result.as_reference().revision+'; proposals remain provisional and source conflicts require explicit resolution.',
                blocking_scope='requirement:'+item.owner_id+':'+item.property))
    if len({q.question_id for q in questions})!=len(questions):
        raise ValueError('Duplicate requirement question identities; reconcile the source request scopes first')
    return tuple(questions)
