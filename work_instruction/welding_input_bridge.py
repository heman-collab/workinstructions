"""Bind supplied weld declarations to explicitly selected current joint scopes.

This transport does not discover welds or establish procedure applicability.
The joining validator remains the owner of completeness and qualification.
"""
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .assembly_contracts import RecordReference, VersionedRecord
from .assembly_joint_rules import JoiningSpecification, ProcedureDeclaration
from .contract_core import ContractModel, Identifier, unique


class WeldScope(ContractModel):
    joint_id: Identifier
    query_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]
    occurrence_ids: Annotated[tuple[Identifier, ...], Field(min_length=2)]
    evidence: Annotated[tuple[RecordReference, ...], Field(min_length=1)]

    @model_validator(mode='after')
    def distinct(self):
        unique(self.query_ids, 'weld queries')
        unique(self.occurrence_ids, 'weld members')
        return self


class WeldingInput(VersionedRecord):
    schema_version: Literal['scoped-welding-input/1'] = 'scoped-welding-input/1'
    connections: RecordReference
    procedure_template: ProcedureDeclaration
    scopes: Annotated[tuple[WeldScope, ...], Field(min_length=1)]
    method_status: Literal['declared', 'proposed', 'unresolved', 'conflicting']

    @model_validator(mode='after')
    def distinct(self):
        unique((s.joint_id for s in self.scopes), 'weld joint IDs')
        return self


def bind_welding_input(supplied: WeldingInput, connections, context):
    """Return native specifications; reject stale or invented scope/evidence."""
    from .assembly_interfaces import _same_context_inputs
    _same_context_inputs(connections.request.context, context)
    if supplied.connections != connections.as_reference():
        raise ValueError('Welding input references stale connection evidence')
    template = supplied.procedure_template
    sources = {s.source_id: s for s in context.sources}
    refs = {r.record_id: r for r in context.dependencies}
    if not template.source_bindings or not template.evidence:
        raise ValueError('Welding input requires source-bound declaration evidence')
    for source in template.source_bindings:
        if sources.get(source.source_id) != source:
            raise ValueError('Welding declaration source is missing or stale')
    for ref in (*template.evidence, *(r for s in supplied.scopes for r in s.evidence)):
        if refs.get(ref.record_id) != ref:
            raise ValueError('Welding scope evidence is missing or stale')
    queries = {a.query.query_id: a.query for a in connections.answers}
    known = {o.original.occurrence_id for o in connections.request.scene.occurrences}
    specifications = []
    for scope in supplied.scopes:
        members = set(scope.occurrence_ids)
        if not members <= known or not members <= set(template.occurrence_ids):
            raise ValueError('Weld members are outside current scene/declaration scope')
        covered = set()
        for query_id in scope.query_ids:
            if query_id not in queries:
                raise ValueError('Unknown weld connection query')
            query = queries[query_id]
            covered.update((query.occurrence_a, query.occurrence_b))
        if covered != members:
            raise ValueError('Weld query endpoints differ from declared joint members')
        # Narrow only the target; never promote unresolved applicability or
        # assign an already-scoped procedure to a different joint.
        if template.applicable_joint_ids and scope.joint_id not in template.applicable_joint_ids:
            raise ValueError('Joint is outside supplied procedure scope')
        if not template.applicable_joint_ids and template.applicability != 'unresolved':
            raise ValueError('Unscoped procedure must retain unresolved applicability')
        identity = supplied.record_id + ':' + scope.joint_id
        evidence = tuple(dict.fromkeys((*template.evidence, *scope.evidence)))
        procedure = template.validated_replace(record_id=identity+':procedure',
            revision=supplied.fingerprint(), applicable_joint_ids=(scope.joint_id,),
            occurrence_ids=scope.occurrence_ids)
        specifications.append(JoiningSpecification(record_id=identity,
            revision=supplied.fingerprint(), joint_id=scope.joint_id,
            query_ids=scope.query_ids, occurrence_ids=scope.occurrence_ids,
            method='welding', method_status=supplied.method_status,
            source_bindings=template.source_bindings, evidence=evidence,
            intended_behavior='unresolved', behavior_evidence=(),
            requirements_complete=None, requirements_basis=(), tooling=None,
            procedure=procedure))
    return tuple(specifications)
