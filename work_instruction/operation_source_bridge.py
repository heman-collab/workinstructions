"""Source-owned artifacts to operation facts, without creating engineering actions."""
import operation_context as ops
from .assembly_contracts import ActionCatalogue, RecipeHandoff
from .contract_core import canonical_json_bytes


def project_operations(*, context, catalogue=None, graph=None, recipe=None, joining=None,
                       joining_request=None, invocation=None):
    """Retain exact artifacts and explicit identities; absent site facts stay absent.

    Joining specifications are retained losslessly as declared conditions. Their
    engineering fields are not reinterpreted as process settings by this adapter.
    """
    source = None
    kind = 'canonical_actions'
    steps = ()
    if graph is not None:
        from .manual_assembly_graph import verified_graph
        graph = verified_graph(graph.model_dump(mode='json'))
        if graph.status != 'valid' or graph.catalogue is None:
            raise ValueError('Operation projection requires a structurally valid manual graph')
        catalogue = graph.catalogue
        source, kind, steps = graph, 'manual_worksheet', graph.document.steps
    if recipe is not None:
        recipe = RecipeHandoff.model_validate(recipe)
        if recipe.recipe.origin not in {'manual_recipe', 'manual_worksheet'}:
            raise ValueError('Authored operation projection requires an authored recipe')
        if catalogue is not None and catalogue.as_reference() != recipe.catalogue.as_reference():
            raise ValueError('Recipe and graph use different current catalogues')
        catalogue = recipe.catalogue
        source, kind, steps = recipe.recipe, recipe.recipe.origin, recipe.recipe.steps
    inputs, declarations = {}, []

    def add(record, kind, entities=()):
        ref = record.as_reference()
        value = ops.OperationInput(record=ref, kind=kind, sources=context.sources, entities=entities)
        if ref in inputs and inputs[ref] != value:
            raise ValueError('Conflicting operation source inventory')
        inputs[ref] = value
        return ref

    def entity(kind, identity, owner):
        return ops.EntityReference(kind=kind, target_id=identity, owner=owner)

    if catalogue is not None:
        catalogue = ActionCatalogue.model_validate(catalogue)
        context.assert_extension_of(catalogue.context)
        native_input = ops.catalogue_input(catalogue)
        if kind != 'canonical_actions':
            native_input = native_input.validated_replace(kind=kind)
        inputs[native_input.record] = native_input
        catref = native_input.record
        source = source or catalogue
        source_ref = catref if source is catalogue else add(source, kind,
            tuple(ops.EntityKey(kind='step',target_id=s.step_id) for s in steps))
        for action in catalogue.actions:
            parameters=[]
            for supplied in action.parameters:
                from .assembly_measurements import MeasurementObservation, QuantityTarget
                for evidence in supplied.sources:
                    inputs.setdefault(evidence,ops.OperationInput(record=evidence,kind='engineering',sources=context.sources))
                observation=MeasurementObservation.from_sourced_quantity(supplied,
                    record_id='action-parameter:'+action.fingerprint()+':'+supplied.name,revision=action.revision,
                    subject_id=action.record_id,role=supplied.name,purpose='physical_value',
                    basis='Original canonical action parameter',
                    evidence_status='proposed' if action.provenance=='generated_proposal' else 'declared')
                parameters.append(ops.OperationParameter(subject=entity('action',action.record_id,catref),
                    observation=observation,target=QuantityTarget(quantity_kind=supplied.value.quantity_kind,unit=supplied.value.unit)
                    if supplied.value.quantity_kind is not None and supplied.value.unit is not None else None))
            original = ops.ConditionDeclaration(name='original_action',
                value=canonical_json_bytes(action.model_dump(mode='json')).decode(), sources=(source_ref,))
            declarations.append(ops.OperationDeclaration(record_id='operation:'+source.fingerprint()+':'+action.record_id,
                revision=action.revision, source=source_ref,
                authorship='manual' if kind != 'canonical_actions' or action.provenance == 'authored' else 'automatic',
                author=action.authored_by, condition_basis='declared' if action.provenance=='authored' else 'planned',
                condition_scope='Source action declaration; engineering and site suitability not established',
                operation_type=action.original_action_kind or action.kind, process=action.method, task_phase=None,
                action=entity('action',action.record_id,catref),
                targets=tuple(entity('occurrence',o.occurrence_id,catref) for o in action.occurrences),
                dependencies=tuple(entity('action',a,catref) for a in action.depends_on),
                presentation_steps=tuple(entity('step',s.step_id,source_ref) for s in steps
                    if any(a.action_id==action.record_id for a in s.actions)),
                parameters=tuple(parameters),conditions=(original,),
                missing_facts=(action.unsupported_reason,) if action.unsupported_reason else ()))
    if joining is not None:
        from .reviewed_joining_bridge import reload_joining_handoff
        if joining_request is None:
            raise ValueError('Joining operation projection requires the current owner request')
        joining = reload_joining_handoff(joining.model_dump_json(), joining_request, joining_request.consumer)
        context.assert_extension_of(joining.request.context)
        specs = joining.validation.request.specifications
        keys = {('joint',s.joint_id) for s in specs} | {('occurrence',o) for s in specs for o in s.occurrence_ids}
        ref = add(joining,'reviewed_joining',tuple(ops.EntityKey(kind=k,target_id=i) for k,i in sorted(keys)))
        for spec, row in zip(specs,joining.joints):
            linked = [a for a in catalogue.actions if spec.joint_id in a.joint_ids] if catalogue else []
            for action in linked or [None]:
                missing = list(row.unresolved)
                if spec.method_status != 'declared': missing.append('Joining method remains '+spec.method_status)
                if row.review_status != 'accepted_provenance': missing.append('Joining review scope: '+row.review_status)
                declarations.append(ops.OperationDeclaration(record_id='joining-operation:'+joining.fingerprint()+':'+spec.record_id+(':'+action.record_id if action else ''),
                    revision=spec.revision,source=ref,authorship='automatic',author='wi_reviewed_joining',
                    condition_basis='declared',condition_scope=joining.authority,operation_type='join',process=spec.method,
                    task_phase=None,action=entity('action',action.record_id,catref) if action else None,
                    targets=(entity('joint',spec.joint_id,ref),*(entity('occurrence',o,ref) for o in spec.occurrence_ids)),
                    review_evidence=(ref,),review_scope=joining.authority+': '+row.review_status,
                    conditions=(ops.ConditionDeclaration(name='original_joining_specification',value=spec.model_dump_json(),sources=(ref,)),
                        ops.ConditionDeclaration(name='original_joining_review',value=row.model_dump_json(),sources=(ref,))),
                    missing_facts=tuple(missing)))
    identity = invocation.record_sha256 if invocation else (source.fingerprint() if source else joining.fingerprint() if joining else context.fingerprint())
    return ops.OperationContextRequest(record_id='source-operations:'+identity,revision='1',context=context,
        invocation=invocation,inputs=tuple(inputs.values()),declarations=tuple(declarations))
