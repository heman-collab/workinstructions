"""Explicitly scoped draft transport; no method selection or hardware allocation."""
from pydantic import Field
from typing import Annotated
from .assembly_contracts import ContractContext, RecordReference, VersionedRecord
from .contract_core import ContractModel, Identifier, unique


class DraftScope(ContractModel):
    proposal: RecordReference
    joint_id: Identifier
    hypothesis: RecordReference | None = None


class DraftJoiningInput(VersionedRecord):
    proposals: RecordReference
    scopes: Annotated[tuple[DraftScope,...],Field(min_length=1)]

    def current(self,result):
        if self.proposals!=result.as_reference():raise ValueError('Stale joining proposal input')
        unique((s.joint_id for s in self.scopes),'draft joint scopes')
        by_id={p.as_reference():p for p in result.proposals}
        for scope in self.scopes:
            if scope.proposal not in by_id:raise ValueError('Unknown/stale draft proposal')
            proposal=by_id[scope.proposal]
            if scope.hypothesis is not None and scope.hypothesis not in {h.as_reference() for h in proposal.hypotheses}:
                raise ValueError('Draft hypothesis does not belong to its exact proposal')
        return by_id


def draft_specifications(result,current_request,supplied):
    from .assembly_joining_proposals import reload_joining
    from .assembly_joint_rules import JoiningSpecification
    result=reload_joining(result.model_dump_json(),current_request)
    supplied=DraftJoiningInput.model_validate(supplied)
    proposals=supplied.current(result)
    rows=[]
    for scope in supplied.scopes:
        proposal=proposals[scope.proposal]
        hypothesis=next((h for h in proposal.hypotheses if h.as_reference()==scope.hypothesis),None)
        rows.append(JoiningSpecification(record_id='draft-spec:'+supplied.fingerprint()+':'+scope.joint_id,
            revision=supplied.revision,joint_id=scope.joint_id,query_ids=proposal.query_ids,
            occurrence_ids=hypothesis.occurrence_ids if hypothesis else proposal.pair_occurrence_ids,
            method=hypothesis.method if hypothesis else None,method_status='proposed' if hypothesis else 'unresolved',
            source_bindings=result.request.context.sources,evidence=(supplied.as_reference(),result.as_reference(),proposal.as_reference()),
            intended_behavior='unresolved',behavior_evidence=(),requirements_complete=None,requirements_basis=(),tooling=None))
    return tuple(rows)


def draft_tooling_jobs(result,current_request,supplied):
    from joining_tooling_requirements import ToolingJob
    specifications=draft_specifications(result,current_request,supplied)
    return tuple(ToolingJob(record_id=s.record_id+':tools',revision=s.revision,joint_id=s.joint_id,
        query_ids=s.query_ids,occurrence_ids=s.occurrence_ids,specification=s.as_reference(),method=s.method,
        method_status=s.method_status,evidence=s.evidence) for s in specifications),specifications


def draft_context(context,result,supplied,specifications):
    """Extend evidence only; reject conflicting identities rather than overwrite."""
    context=ContractContext.model_validate(context)
    from .assembly_interfaces import _same_context_inputs
    _same_context_inputs(result.request.context,context)
    refs={r.record_id:r for r in context.dependencies}
    if any(refs.get(r.record_id)!=r for r in result.request.context.dependencies):
        raise ValueError('Draft context omits current proposal dependencies')
    for record in (result,supplied,*result.proposals,*specifications):
        ref=record.as_reference()
        if ref.record_id in refs and refs[ref.record_id]!=ref:raise ValueError('Conflicting draft source revision')
        refs[ref.record_id]=ref
    return context.validated_replace(dependencies=tuple(refs.values()))
