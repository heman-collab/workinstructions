"""Concrete native bindings for plan -> cad_entry -> specialist owners.

The coordinator owns order and gates. This module transports original products;
it does not supply engineering declarations, passed checks or review decisions.
"""
from hashlib import sha256
from pathlib import Path
import json
import re

from . import cad_entry as cad, plan
from .assembly_contracts import (AssemblyGroup, AssemblyJoint, SearchCheckpoint,
    SearchResult, VersionedRecord)
from .contract_core import canonical_json_bytes


def stamp():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def connection_manifest(session):
    """Account for the frozen view without treating every link as an execution."""
    from .workflow_runtime import BY_ID, SOURCE_OWNERS
    path=Path(__file__).resolve().parents[1]/'Full_Process_Mindmap.html'
    data=json.loads(re.search(r'const D=(.*?);\s*\n',path.read_text(encoding='utf-8')).group(1))
    ids=set(data['work_instruction_view']['node_ids'])
    bindings={key:('native_owner',owner.module+'.'+owner.method) for key,owner in BY_ID.items()}
    bindings.update({key:('source_pipeline','work_instruction.step_runtime.prepare_step') for key in SOURCE_OWNERS})
    bindings.update({
        'bom':('input','Captured BOM source and explicit quantity bases'),
        'parse':('native_owner','backend.app.services.bom_parser.parse_bom'),
        'sem':('shared_library','backend.app.services.bom_semantics'),
        'ai':('optional_helper','backend.app.services.description_model; disabled in offline standalone parsing'),
        'meter':('optional_helper','model_metering.py; applicable only to configured model calls'),
        'intake':('scoped_command','run_description_understanding.py'),
        'parsed':('data_handoff','plan.BomPreparation'),
        'module_29':('shared_library','backend.app.core.measurements'),
        'module_31':('shared_library','backend.app.services.bom_description'),
        'module_32':('shared_library','backend.app.services.bom_measurements'),
        'module_39':('shared_library','backend.app.services.measurement_fallback'),
        'module_53':('interpreter_internal','cad_external_forms.py'),
        'module_54':('interpreter_internal','cad_hole_recognition.py'),
        'module_56':('interpreter_internal','cad_surface_features.py'),
        'module_61':('source_pipeline','universal_cad_interpreter.interpret_cad'),
        'cad_source':('input','Captured STEP source'), 'cad_output':('data_handoff','Source-hashed interpreter observations'),
        'plan_intent':('input','work_instruction.assembly_contracts.InstructionRequest'),
        'plan_contract':('shared_contract','work_instruction.assembly_requirements.reconcile_requirements'),
        'wi_recipe':('data_handoff','work_instruction.assembly_contracts.RecipeHandoff'),
        'wi_pages':('output','Native rendered HTML, JSON and source-bound illustrations'),
        'wi_plan':('coordinator','work_instruction.plan.plan_instructions'),
        'wi_cad_entry':('coordinator','work_instruction.cad_entry.AssemblyPlanningCoordinator'),
        'wi_contracts':('shared_contract','work_instruction.assembly_contracts'),
        'wi_sequence':('native_owner','work_instruction.assembly_sequence_planner.search through cad_sequence_bridge.run_search'),
        'wi_decisions':('review_feedback','work_instruction.assembly_review.record_decision / classify_edit'),
        'wi_independent_graph':('data_handoff','subassembly_planner requirements -> assembly_loop mappings -> assembly_precedence'),
        'wi_independent_gap':('integration_boundary','Selected units -> native fragments -> canonical catalogue -> state search -> whole-plan coverage'),
        'wi_auto_cli':('scoped_command','run_cad_assembly_proposal.py'),
        'wi_settings':('shared_library','work_instruction.planning_settings.resolve_settings'),
        'wi_manual_editor':('optional_manual_path','work_instruction.manual_assembly_worksheet / standalone two-tab UI'),
        'wi_manual_graph':('optional_manual_path','work_instruction.manual_assembly_graph.validate_graph'),
        'wi_manual_adapter':('optional_manual_path','work_instruction.manual_assembly_adapter'),
        'wi_manual_service':('scoped_command','work_instruction.manual_assembly_service'),
        'joining_spec_input':('input','Explicit source-bound joining specifications'),
        'wi_run_records':('shared_library','run_records.RunStore'),
    })
    if ids-bindings.keys():raise ValueError('Unaccounted frozen mindmap nodes: '+', '.join(sorted(ids-bindings.keys())))
    observed={row['owner']:row for row in session.stages}
    nodes=[{'id':identity,'name':data['nodes'][identity]['name'],'role':bindings[identity][0],
            'binding':bindings[identity][1],'run_status':observed.get(identity,{}).get('status','not_separately_dispatched')}
           for identity in data['work_instruction_view']['node_ids']]
    links=[{**link,'source_binding':bindings[link['source']][1],'target_binding':bindings[link['target']][1],
            'execution_claim':'Architecture relationship; see native stage reports for actual assessed scope.'}
           for link in data['links'] if link['source'] in ids and link['target'] in ids]
    return dict(schema_version='native-workflow-connections/1',mindmap_sha256=sha256(path.read_bytes()).hexdigest(),
        entry_point='wi_plan',cad_delegate='wi_cad_entry',nodes=nodes,links=links,
        validation_scope='Node routing inventory, not a claim that all conditional paths or engineering capabilities passed.')


def review_products(session, call):
    """Record supplied decisions and edits against the actual rendered revision."""
    from . import assembly_review as review
    from .assembly_contracts import ReviewDecision
    rendered=session.products['wi_generate']
    package=rendered.package
    config=session.inputs.get('review',{})
    if set(config)-{'decisions','edit'}:raise ValueError('Review accepts supplied decisions and an optional exact before/after edit')
    snapshot=review.ReviewSnapshot(record_id='review-snapshot:'+session.run_id,revision=package.fingerprint(),
        context=package.context,recipe=package.recipe.recipe,declarations=rendered.request.declarations,
        coverage=tuple(r.as_reference() for r in (session.products.get('wi_review'),) if r is not None),
        geometry=(package.recipe.catalogue.model.as_reference(),),
        assets=tuple(a.as_reference() for a in package.illustrations.assets),
        pages=tuple(p.as_reference() for p in package.pages),
        integrity=(package.integrity.as_reference(),) if package.integrity else ())
    session.products['review_snapshot']=snapshot
    log=review.ReviewLog(record_id='review-log:'+session.run_id,revision='1')
    for supplied in config.get('decisions',()):
        decision=ReviewDecision.model_validate(session.resolve(supplied))
        decision.assert_current(package.context,(package.as_reference(),),decision.scope)
        log=review.record_decision(log,decision)
    session.products['wi_decisions']=log
    session.write('review-snapshot',snapshot);session.write('wi_decisions',log)
    fields=dict(reviews=log.decisions,payloads=(payload(log,call.record_id),))
    safety=session.products.get('cad_osha')
    if safety is not None:
        fields['payloads']=(*fields['payloads'],payload(safety,call.record_id+':safety'))
        if safety.review_tasks:
            fields['findings']=tuple(plan.WorkflowIssue(code='source_review_required',owner_id='wi_decisions',stage='review',
                message=t.responsible_owner+': '+t.reason) for t in safety.review_tasks)
    if config.get('edit'):
        data=session.resolve(config['edit']);data.setdefault('owner_sha256',review.owner_stamp())
        request=review.EditRequest.model_validate(data)
        if request.after!=snapshot:raise ValueError('Edit must target the exact newly rendered review snapshot')
        edit=review.classify_edit(request)
        session.write('review-edit',edit)
        fields['payloads']=(*fields['payloads'],payload(edit,call.record_id+':edit'))
        fields['findings']=(*fields.get('findings',()),plan.WorkflowIssue(code='revision_review_required',owner_id='wi_decisions',stage='review',
            message='Recorded '+edit.change.classification+' edit requires the original owners and affected review scopes: '+', '.join(edit.change.required_reviews)),)
    session.record('wi_decisions','reported',native_status='recorded' if log.decisions else 'pending',artifact='wi_decisions.json')
    return fields,not bool(fields.get('findings'))


def payload(value, identity, evidence=()):
    from .workflow_runtime import serializable
    value = getattr(value, 'result', value)
    refs = (value.as_reference(),) if isinstance(value, VersionedRecord) else tuple(evidence)
    if not refs:
        raise ValueError('Native payload requires its original evidence')
    return plan.OwnerPayload(record_id='native-payload:'+identity, revision='1',
        owner_schema=getattr(value, 'schema_version', 'native-owner-payload/1'),
        data_json=canonical_json_bytes(serializable(value)).decode(), evidence=refs)


def configuration(session):
    from .assembly_scene_adapter import engine_stamp
    engine = engine_stamp()
    interpreter = next(c.sha256 for c in engine.geometry.code if c.module == 'universal_cad_interpreter')
    targets = ['search']
    if 'wi_action_motion' in session.inputs.get('owners', {}): targets.append('standalone_motion')
    if 'wi_auto' in session.inputs.get('owners', {}): targets.append('diagnostic_proposal')
    return cad.CadConfiguration(record_id='native-cad-configuration', revision=stamp(),
        stages=cad.stage_scope(*targets), policy_references=(),
        runtime_versions=(cad.VersionBinding(component='interpreter', version='sha256:'+interpreter),
                          cad.VersionBinding(component='kernel', version=engine.kernel_version)),
        interpretation_schema=session.products['source'].interpretation['schema_version'])


def common_search(request, outcome):
    """Transport native search claims, including every stopping limitation."""
    cat = request.journal.plan.catalogue
    remaining = (*outcome.snapshot.frontier, *outcome.snapshot.deferred)
    # This common checkpoint is a summary, never a resumable native snapshot.
    # Native frontier/costs remain in the exact original payload on the stage.
    termination = ('exhausted' if outcome.termination == 'exhausted' else
                   'cancelled' if outcome.termination == 'cancelled' else
                   'found_candidate' if outcome.termination == 'solution_limit' and outcome.incumbent else 'budget_limited')
    unresolved = tuple(a.record_id for a in outcome.snapshot.attempts
                       if a.status in {'unresolved', 'missing_cost', 'validation_error'})
    checkpoint = SearchCheckpoint(record_id=outcome.snapshot.record_id+':summary', revision=outcome.fingerprint(),
        context=cat.context, catalogue=cat.as_reference(), initial_state=request.journal.accepted.as_reference(),
        objective_policy=request.ranking.as_reference(), engine_revision=outcome.snapshot.owner_sha256,
        frontier=(), incumbent=outcome.incumbent, explored=len(outcome.snapshot.attempts),
        unresolved_branch_ids=unresolved, unassessed_branch_count=len(remaining))
    return SearchResult(record_id=outcome.record_id+':handoff', revision=outcome.fingerprint(), context=cat.context,
        checkpoint=checkpoint, termination=termination, quality=outcome.quality, optimality_evidence=outcome.proof)


class CadBindings:
    def __init__(self, session, config):
        self.session, self.config = session, config

    def bind(self):
        names = {cad.STAGES[s].owner for s in self.config.stages} - {'plan_contract'}
        services = cad.CadServices({name: cad.CadOwnerBinding(stamp(), self.run,
            runtime_versions=self.config.runtime_versions if name in {'module_61', 'wi_scene'} else ()) for name in names})
        return cad.AssemblyPlanningCoordinator(self.config, services).bind()

    def run(self, invocation):
        from .workflow_runtime import MissingInput
        s, call = self.session, invocation.call
        s.record('wi_cad_entry', 'running', stage=call.stage_id)
        stage = call.stage_id
        fields, handles, actual = {}, {}, None
        ready = False
        try:
            if stage == 'interpretation':
                actual = s.products['source'].interpretation
                source = s.products['source'].source
                if sha256(invocation.source_bytes[source.source_id]).hexdigest() != source.content_sha256:
                    raise ValueError('Interpretation differs from the coordinator-captured source')
                fields['interpretation'] = payload(actual, call.record_id, (self.config.as_reference(),))
                fields['interpretation'] = fields['interpretation'].validated_replace(owner_schema=self.config.interpretation_schema)
                ready = True
            elif stage == 'scene':
                s.ensure('wi_scene'); actual = s.products.get('wi_scene')
                if actual:
                    r = actual.result
                    fields['scene'] = r.model
                    fields['reconciliation_requests'] = s.requirement_requests(call.context)
                    fields['geometry'] = tuple(cad.GeometryBinding(resource_id=g.resource_id, source=g.source,
                        geometry_reference=g.geometry_reference, kernel_version=g.kernel_version,
                        owner_validation=r.geometry_receipt.as_reference()) for g in r.geometry if g.status == 'loaded')
                    handles = actual.geometry
                    available = [a for a in r.availability if {'geometry','mapping','quantity'} <= set(a.query.inputs)
                        and (a.query.occurrence_ids is None or set(a.query.occurrence_ids) == {o.original.occurrence_id for o in r.occurrences})]
                    ready = r.model is not None and bool(available) and all(a.status == 'inputs_available' for a in available)
            elif stage == 'connections':
                actual = s.connection_evidence('wi_cad_entry')
                if actual:
                    ready = not actual.coverage.budget_exhausted
                    self.connection_model(call, actual, fields)
            elif stage == 'joining':
                s.ensure('wi_reviewed_joining'); actual = s.products.get('wi_reviewed_joining')
                if actual:
                    ready = all(j.validation_status == 'complete' and j.review_status not in {'revision_requested','conflicting_reviews'} for j in actual.joints)
                    if ready: self.joining_model(call, actual, fields)
            elif stage == 'independent':
                s.ensure('wi_independent'); actual = s.products.get('wi_independent')
                if actual:
                    # The native catalogue compiler adds precisely these selected
                    # group identities; establish them in the owner handoff first.
                    s.ensure('wi_loop')
                    compiled = s.products.get('wi_loop')
                    ready = compiled is not None
                    if compiled:
                        from .assembly_action_plan import compiled_groups
                        self.update_model(call, actual, fields, groups=compiled_groups(call.planning_model,compiled))
            elif stage in {'catalogue_proposal', 'catalogue'}:
                if stage == 'catalogue_proposal':
                    s.planning_model = call.planning_model
                    s.ensure('wi_action_plan')
                actual = s.products.get('wi_action_plan')
                if actual:
                    fields['catalogue'] = actual.catalogue
                    ready = not actual.issues
            elif stage == 'state':
                s.ensure('wi_state'); actual = s.products.get('wi_state')
                if actual: fields['state'] = actual.accepted; ready = True
            elif stage == 'search_request':
                if 'wi_start' in s.inputs.get('owners',{}):s.ensure('wi_start')
                from .workflow_runtime import BY_ID
                _, actual, _ = s.request_for(BY_ID['wi_search_bridge'])
                # Check the dispatcher configuration here; execution happens for
                # each exact proposed state inside the native search adapter.
                s.search_arguments()
                s.products['prepared_search'] = actual
                s.write('wi_search_bridge-request', actual)
                ready = True
            elif stage == 'search':
                s.ensure('wi_search_bridge'); actual = s.products.get('search_outcome')
                if actual:
                    result = common_search(s.products['requests']['wi_search_bridge'], actual)
                    fields.update(search=result, candidate=actual.incumbent)
                    journal = s.products.get('selected_journal')
                    fields['validation_bundles'] = tuple(e.packet.validation for e in journal.events
                        if e.outcome.outcome == 'accepted' and e.packet.validation) if journal else ()
                    ready = actual.incumbent is not None
            elif stage == 'validation':
                s.ensure('wi_execution'); actual = s.products.get('wi_execution')
                if actual:
                    fields['validation_bundles'] = (actual.bundle,)
                    s.ensure('wi_native')
                    verified = s.products.get('wi_native')
                    ready = (verified is not None and verified.status == 'verified'
                             and verified.bundle.request == actual.bundle.request
                             and verified.bundle.receipts == actual.bundle.receipts
                             and actual.bundle.status == 'complete')
            else:
                identity = {'joining_proposals':'wi_proposals', 'support_input':'wi_support_bridge',
                    'base':'wi_selection', 'geometry_actions':'wi_geometry_actions',
                    'base_requirements':'wi_prereq_bridge', 'unit_requirements':'wi_loop',
                    'prerequisites':'wi_precedence', 'standalone_motion':'wi_action_motion',
                    'diagnostic_proposal':'wi_auto'}[stage]
                s.ensure(identity); actual = s.products.get(identity)
                ready = actual is not None
                if actual is not None and stage=='support_input':ready=actual.status=='inputs_available'
                if actual is not None and stage=='base':ready=actual.status=='selected_under_stated_conditions'
                if actual is not None and stage=='prerequisites':ready=not actual.issues
                if actual is not None and stage=='base_requirements':ready=not any(r.status=='unresolved' for r in actual.requirements)
            feedback_owner='wi_selection' if stage=='base' else call.owner_id
            if any(r['status']=='needs_scoped_native_check' for r in getattr(s,'feedback_reports',{}).get(feedback_owner,())):
                ready=False
            if actual is not None and stage != 'interpretation':
                fields['payloads'] = (payload(actual, call.record_id),)
            outcome = 'succeeded' if ready else 'needs_information'
            if fields.get('search') and fields['search'].termination in {'cancelled','budget_limited'}:
                outcome = fields['search'].termination
            findings = () if ready else (plan.WorkflowIssue(code='native_inputs_unresolved', owner_id=call.owner_id,
                stage=stage, message='Native owner has missing or unresolved inputs; see the retained owner report.'),)
        except (ValueError, KeyError, TypeError, MissingInput) as exc:
            outcome = 'needs_information'
            findings = (plan.WorkflowIssue(code='native_handoff_unresolved', owner_id=call.owner_id,
                stage=stage, message=str(exc)),)
        result = cad.CadOwnerResult(record_id='native-cad:'+call.record_id, revision='1', stage_id=stage,
            owner_id=call.owner_id, call=call.as_reference(), context=call.context,
            outcome=outcome, findings=findings, **fields)
        s.write('cad-stage-'+stage, result)
        s.record(call.owner_id, 'reported' if ready else 'needs_information', native_status=outcome,
            stage=stage, artifact='cad-stage-'+stage+'.json', issues=[f.message for f in findings])
        return cad.CadOwnerResponse(result, handles)

    def update_model(self, call, native, fields, **changes):
        base = call.planning_model
        context = self.session.context()
        # Context includes the actual upstream owner records. No physical state
        # or evidence is changed when producing the enriched model revision.
        model = base.validated_replace(record_id=base.record_id+':'+call.stage_id,
            revision=native.fingerprint(), context=context, **changes)
        fields['model_update'] = cad.CadModelUpdate(record_id='model-update:'+call.record_id, revision='1',
            base_model=base.as_reference(), model=model, evidence=(native.as_reference(),))

    def connection_model(self, call, connections, fields):
        # Joint IDs/membership are supplied design declarations, never inferred
        # from incidental touching faces. They must target queried native pairs.
        supplied = self.session.inputs.get('owners', {}).get('wi_joint_rules', {}).get('request', {}).get('specifications', ())
        specs = self.session.resolve(supplied)
        pairs = {frozenset((r.query.occurrence_a, r.query.occurrence_b)) for r in connections.answers}
        joints = list(call.planning_model.joints)
        for spec in specs:
            data = spec.model_dump() if hasattr(spec, 'model_dump') else spec
            members = tuple(data['occurrence_ids'])
            if not any(pair <= set(members) for pair in pairs):
                raise ValueError('Declared joint has no current connection query evidence')
            joint = AssemblyJoint(joint_id=data['joint_id'], occurrence_ids=members,
                connection_evidence=(connections.as_reference(),), specification=None,
                unresolved_reason='Joining specification has not yet passed the joining-owner handoff.')
            old = next((j for j in joints if j.joint_id == joint.joint_id), None)
            if old and old != joint: raise ValueError('Conflicting declared joint identity')
            if old is None: joints.append(joint)
        self.update_model(call, connections, fields, joints=tuple(joints))

    def joining_model(self, call, joining, fields):
        specs = {s.joint_id:s for s in joining.validation.request.specifications}
        joints = call.planning_model.joints
        if set(specs) != {j.joint_id for j in joints}: raise ValueError('Joining specifications differ from declared connection joints')
        self.update_model(call, joining, fields, joints=tuple(j.validated_replace(specification=specs[j.joint_id].as_reference(),unresolved_reason=None) for j in joints))
