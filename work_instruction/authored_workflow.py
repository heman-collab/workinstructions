"""Standalone worksheet transport through the existing single workflow owner."""
from hashlib import sha256
from pathlib import Path
from typing import get_args

from . import plan, manual_assembly_service as service
from . import manual_assembly_graph as graph, manual_assembly_adapter as adapter, generate as renderer
from .assembly_contracts import IllustrationManifest, InstructionRequest, SourceRecord
from .cad_instruction_illustrations import AssetDeclaration
from .planning_settings import ConsumerId, SettingsRequest
from .workflow_bindings import payload


def generate_snapshot(snapshot, document, directory, title, *, source_context=()):
    directory=Path(directory).resolve()
    def save(name, value):
        (directory/(name+'.json')).write_text(value.model_dump_json(indent=2),encoding='utf-8')
    path=directory/'worksheet.json'
    source=SourceRecord(source_id='worksheet-snapshot',revision=snapshot.revision,kind='manual_worksheet',
        declared_format=service.VERSION,location=str(path),availability='available',content_sha256=sha256(path.read_bytes()).hexdigest())
    settings=SettingsRequest(consumers=[{'consumer_id':c} for c in get_args(ConsumerId)])
    instruction=InstructionRequest(request_id=snapshot.record_id+':generation',revision=snapshot.revision,
        run_id='authored-'+snapshot.fingerprint()[:24],attempt=0,assembly_id=snapshot.assembly_id,
        assembly_revision=snapshot.assembly_revision,build_quantity=1,scope=document.scope_description,
        inputs=snapshot.inputs.validated_replace(sources=(*snapshot.inputs.sources,source)),
        mode_inputs={'mode':'manual_worksheet','authored_source_id':source.source_id,'authored_record':snapshot.as_reference()},
        output={'profile':'authored_manual_draft','destination':str(directory/'workflow'),'collision_policy':'new_run_directory'},limits={})
    generation=plan.WorkflowRequest(record_id=instruction.request_id+':envelope',revision=snapshot.revision,
        instruction=instruction,settings=settings,evidence=(snapshot.as_reference(),))
    save('wi_plan-request',generation)
    products={}
    def operation_projection(invocation):
        from .operation_source_bridge import project_operations
        actual=graph.validate_graph(graph.GraphRequest(record_id=invocation.call.record_id+':graph',revision='1',
            snapshot=snapshot,context=invocation.call.context,owner_sha256=graph.owner_stamp()))
        if actual.status!='valid':
            import operation_context as operations
            return operations.OperationContextRequest(record_id=invocation.call.record_id+':operations',revision='1',
                context=invocation.call.context,invocation=invocation.call.as_reference(),inputs=(),declarations=())
        projected=project_operations(context=invocation.call.context,graph=actual,invocation=invocation.call.as_reference())
        # Early manual operations have an exact graph-owned catalogue even before
        # the coordinator's subsequent structural validation stage.
        return projected
    def run(invocation):
        call=invocation.call;fields={};artifacts={};ready=False
        if call.owner_id=='wi_manual_graph':
            actual=graph.validate_graph(graph.GraphRequest(record_id=call.record_id+':graph',revision='1',
                snapshot=snapshot,context=call.context,owner_sha256=graph.owner_stamp()))
            products['graph']=actual;save('graph',actual)
            ready=actual.status=='valid';fields['structure_ready']=ready
        elif call.owner_id=='wi_manual_adapter':
            actual=adapter.convert_recipe(adapter.ManualRecipeRequest(record_id=call.record_id+':recipe',revision='1',
                graph=products['graph'],source_context=source_context,owner_sha256=adapter.owner_stamp()))
            products['recipe']=actual;save('recipe',actual)
            if actual.handoff is not None:
                import operation_context as operations
                from .operation_source_bridge import project_operations
                save('recipe-operations',operations.normalize_operations(project_operations(
                    context=call.context,recipe=actual.handoff,invocation=call.as_reference())))
            ready=actual.handoff is not None;fields['recipe']=actual.handoff
        elif call.owner_id=='wi_output':
            # For authored worksheets, content completeness belongs to the
            # native manual converter. Retain that exact result, not CAD coverage.
            actual=adapter.verified_handoff(products['recipe'].handoff)
            ready=actual.status=='ready_for_rendering'
            fields['content_ready']=ready
        elif call.owner_id=='wi_illustrations':
            recipe=products['recipe'].handoff.recipe
            from . import cad_instruction_illustrations as images
            actual=images.bind_manual_illustrations(images.ManualIllustrationRequest(record_id=call.record_id+':images',revision='1',
                recipe=products['recipe'],owner_sha256=images.owner_stamp(),assets=tuple(AssetDeclaration(step_id=s.step_id,required=False,
                    reason='Authored text-only draft; no source geometry or poses supplied.') for s in recipe.steps)))
            products['manifest']=actual.manifest;save('manual-illustrations',actual)
            ready=actual.manifest.status=='ready';fields['illustrations']=actual.manifest
        elif call.owner_id=='wi_generate':
            handoff=products['recipe'].handoff
            actual=renderer.render_instructions(renderer.RenderRequest(record_id=call.record_id+':render',revision='1',
                handoff=handoff,declarations=document.declarations,manifest=products['manifest'],images=(),title=title,
                html_location='09_work_instructions.html',
                owner_sha256=renderer.owner_stamp(),asset_declarations=tuple(AssetDeclaration(step_id=s.step_id,required=False,
                    reason='Author explicitly selected a text-only draft in the local app.') for s in handoff.recipe.steps)))
            products['render']=actual;save('render-result',actual)
            ready=actual.produced_profile=='authored_manual_draft';fields['package']=actual.package
            fields['artifacts']=tuple(p.artifact for p in actual.package.pages)
            artifacts={p.artifact.artifact_id:actual.html.encode('utf-8') for p in actual.package.pages}
        else:
            raise ValueError('Unsupported authored workflow owner')
        fields['payloads']=(payload(actual,call.record_id),)
        reasons = tuple(getattr(actual,'blockers',())) or tuple(getattr(actual,'diagnostics',())) or tuple(
            issue.location+': '+issue.message for issue in getattr(actual,'issues',()))
        findings=() if ready else tuple(plan.WorkflowIssue(code='authored_owner_incomplete',owner_id=call.owner_id,
            stage=call.operation,message=reason) for reason in (reasons or ('Authored owner did not establish its required product; see native report.',)))
        result=plan.OwnerResult(record_id=call.record_id+':result',revision='1',owner_id=call.owner_id,
            operation=call.operation,call=call.as_reference(),context=call.context,
            outcome='succeeded' if ready else 'needs_information',findings=findings,**fields)
        return plan.OwnerResponse(result,artifacts)
    stamp=sha256(Path(__file__).read_bytes()).hexdigest()
    bindings={owner:plan.OwnerBinding(stamp,run) for owner in ('wi_manual_graph','wi_manual_adapter','wi_output','wi_illustrations','wi_generate')}
    def manual_operations(invocation):
        import operation_context as operations
        response=operations.bind_operation_context(operation_projection,projection_revision=stamp).run(invocation)
        if response.result.payloads:
            save('operations',operations.OperationContextResult.model_validate_json(response.result.payloads[0].data_json))
        # This entry point requests an authored, physically unassessed preview.
        # Retain optional context diagnostics without converting site gaps into
        # a new authored-content acceptance rule. Native readiness stays false.
        return plan.OwnerResponse(response.result.validated_replace(findings=tuple(
            finding.validated_replace(blocking=False) for finding in response.result.findings)))
    bindings['ops_context']=plan.OwnerBinding(stamp,manual_operations)
    request=service.ManualRequest(record_id=snapshot.record_id+':generate',revision=snapshot.revision,operation='generate',
        snapshot=snapshot,expected_snapshot=snapshot.as_reference(),settings=settings,generation=generation)
    result=service.execute(request,services=service.ManualServices(workflow=plan.WorkflowServices(bindings)))
    save('manual-service',result)
    workflow=result.workflow
    if workflow is None:
        return {'status':'blocked','profile':'diagnostic','issues':[i.message for i in result.issues],
            'physical_validation':'unassessed','release_authorized':False}
    save('wi_plan',workflow)
    complete=workflow.output_scope.requested_completion=='complete' and workflow.output_scope.publication=='complete'
    rendered=products.get('render')
    # A reviewable preview is not a completed instruction publication. Keep
    # the native gate blocked until actual screen/print evidence is supplied.
    pending_visual = bool(rendered and rendered.produced_profile=='authored_manual_draft'
        and rendered.package.status=='draft' and workflow.output_scope.publication=='complete'
        and {i.code for i in workflow.issues if i.blocking}=={'requested_profile_blocked'}
        and all(c.outcome in {'passed','not_applicable'} or
                (c.outcome=='unassessed' and c.check in {'screen_layout','print_layout','callout_legibility'})
                for c in rendered.package.integrity.checks))
    if (complete or pending_visual) and rendered is not None:
        (directory/'instructions.html').write_text(rendered.html,encoding='utf-8')
        (directory/'instructions.json').write_text(rendered.instruction_json,encoding='utf-8')
    return {'status':'ready' if complete else 'draft_pending_checks' if pending_visual else 'blocked',
        'profile':rendered.produced_profile if pending_visual else workflow.output_scope.produced_profile,
        'preview_only':pending_visual,
        'issues':[i.message for i in workflow.issues if i.blocking]+(list(rendered.diagnostics) if rendered else [])+
            (['Screen and print inspections are unassessed; this is a preview, not a completed instruction publication.'] if pending_visual else []),
        'step_count':len(products['recipe'].handoff.recipe.steps) if products.get('recipe') and products['recipe'].handoff else 0,
        'physical_validation':'unassessed','release_authorized':False,
        'coordinator_scope':workflow.output_scope.model_dump(mode='json'),'workflow_artifact':'wi_plan.json'}
