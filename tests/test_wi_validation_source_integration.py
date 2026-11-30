"""Actual source owners connected to native exact-state validation and prerequisites."""
from functools import lru_cache
from types import SimpleNamespace
import pytest
from work_instruction import validation_source_bridge as bridge
from work_instruction import prerequisite_source_bridge as prerequisites
from work_instruction import validation_settings_bridge as policies
from work_instruction import planning_settings as settings
import test_wi_validation_programs as native


def test_runtime_captures_safety_and_rejects_verification_without_original(tmp_path):
    import osha_safety_bridge as safety
    from test_wi_nodes_60_69_integration import runtime
    from work_instruction.workflow_runtime import BY_ID
    req=native.verification_request()
    run=runtime(tmp_path,'wi_execution',req.execution)
    source=safety.evaluate_safety(safety_request())
    run.products['cad_osha']=source
    _,execution,_=run.request_for(BY_ID['wi_execution'])
    assert execution.source_context[0].load()==source
    assert execution.source_context[0].reference in execution.dependencies
    run.inputs['owners']['wi_native']={'request':req.model_dump(mode='json')}
    with pytest.raises(ValueError,match='context source'):
        run.request_for(BY_ID['wi_native'])
    run.inputs['owners']['wi_native']['request']=req.validated_replace(execution=execution,payloads=(native.original(execution),)).model_dump(mode='json')
    _,verified_request,_=run.request_for(BY_ID['wi_native'])
    assert native.native.verify_evidence(verified_request).status=='verified'


def test_cad_validation_stage_routes_original_bundle_and_requires_verification(tmp_path):
    from test_wi_nodes_60_69_integration import runtime
    from work_instruction.workflow_bindings import CadBindings
    req=native.verification_request()
    run=runtime(tmp_path,'wi_execution',req.execution)
    result=native.execution.check_state_execution(req.execution,specialists={})
    run.products['wi_execution']=result
    call=SimpleNamespace(record_id='validation-call',stage_id='validation',owner_id='wi_execution',
        context=req.execution.journal.accepted.context,as_reference=lambda:native.ref('validation-call'))
    response=CadBindings(run,None).run(SimpleNamespace(call=call))
    assert response.result.validation_bundles==(result.bundle,)
    assert response.result.outcome=='needs_information'
    assert 'native_handoff_unresolved' not in [i.code for i in response.result.findings]


def test_compiled_unit_requirements_and_original_membership_reach_state():
    sample=native.source
    compiled=sample.compiler.compile_subassemblies(sample.compiler_request())
    plan=sample.actions.build_catalogue(sample.raw_request().validated_replace(compilation=compiled))
    constraints=sample.precedence.normalize_plan(plan,compilation=compiled)
    journal=sample.state.new_journal(plan,constraints)
    assert journal.plan.compilation==compiled.as_reference()
    assert journal.constraints==constraints and constraints.constraints
    assert not journal.accepted.milestones  # Definitions are not physical completion.
    assert not journal.events
    action=next(a for a in plan.catalogue.actions if a.group_ids)
    original=bridge.capture('wi_independent',compiled.request.units)
    proxy=SimpleNamespace(journal=journal,environment=SimpleNamespace(action=action.as_reference()),
        source_context=(original,),dependencies=(original.reference,))
    assert not bridge.source_findings(proxy)
    group=next(g for g in journal.accepted.groups if g.group_id in action.group_ids)
    proxy.journal=SimpleNamespace(plan=plan,accepted=SimpleNamespace(context=journal.accepted.context,
        groups=(group.validated_replace(occurrence_ids=group.occurrence_ids[:-1]),)))
    with pytest.raises(ValueError,match='membership'):
        bridge.source_findings(proxy)


def test_tool_envelope_missing_phases_never_becomes_passed_motion():
    req=native.motion_request()
    result=native.engine.evaluate_motion(req.validated_replace(motion=req.motion.validated_replace(tools=(native.ref('physical-tool'),))))
    assert result.assessment.receipt.outcome=='unresolved'
    assert any('engagement/working/withdrawal' in s for s in result.limitations)


def test_ranked_tool_original_rejects_selected_device_outside_its_inventory():
    original=bridge.capture('joining_tooling',native.source.request().joining.validation.request.tooling.result)
    exe=next(v.request.execution for v in native.complete_coverage_request().evidence if v.request.execution.tool_selection)
    bound=bridge.bind_sources(exe,(original,))
    assert bound.source_context[0].load()==original.load()
    with pytest.raises(ValueError,match='outside original tooling inventory'):
        bridge.source_findings(bound)
    unselected=bound.validated_replace(tool_selection=None,selected_devices=())
    findings=bridge.source_findings(unselected)
    assert 'Ranked tools require an explicit physical selection' in findings
    assert 'Suggested tooling is not a reviewed selection' in findings


def test_joining_original_bound_to_execution_rejects_different_plan_revision():
    req=native.verification_request().execution
    result=native.source.request().joining
    original=bridge.capture('wi_reviewed_joining',result)
    bound=bridge.bind_sources(req,(original,))
    bridge.source_findings(bound)
    changed=SimpleNamespace(catalogue=bound.journal.plan.catalogue,joining_validation=native.ref('other-validation'))
    proxy=SimpleNamespace(journal=SimpleNamespace(plan=changed,accepted=bound.journal.accepted),
        environment=bound.environment,source_context=bound.source_context,dependencies=bound.dependencies)
    with pytest.raises(ValueError,match='canonical plan validation'):
        bridge.source_findings(proxy)


def test_editor_exposes_source_mapping_and_full_planning_state():
    from work_instruction.workflow_runtime import schemas
    result=schemas()
    assert result['wi_precedence']['source_mapping_schema']['title']=='RuleMapping'
    assert result['cad_osha']['planning_state_schema']['title']=='PlanningState'
    assert result['handling_context']['planning_state_schema']['title']=='PlanningState'


@lru_cache(maxsize=1)
def safety_request():
    import operation_context as ops
    import workplace_context as wp
    import safety_rule_registry as registry
    import osha_safety_bridge as safety
    import test_wi_safety_rule_registry as rules
    import test_wi_safety_applicability as sample
    exe=native.verification_request().execution;cat=exe.journal.plan.catalogue;ctx=cat.context
    action=native.execution.canonical_action(exe)
    route=native.ref('source-route')
    entity=lambda kind,name,owner=route:wp.EntityReference(kind=kind,target_id=name,owner=owner)
    scope=wp.WorkplaceScope(level='task',site=entity('site','test-site'),station=entity('station','station-1'),
        task=entity('action',action.record_id,cat.as_reference()),task_phase='assembly')
    declaration=ops.OperationDeclaration(record_id='source-operation',revision='1',source=route,authorship='manual',author='test-owner',
        condition_basis='planned',condition_scope='Exact synthetic state',operation_type='position',task_phase='assembly',
        action=ops.EntityReference(**scope.task.model_dump()),station=ops.EntityReference(**scope.station.model_dump()),
        targets=[ops.EntityReference(kind='occurrence',target_id=o.occurrence_id,owner=cat.as_reference()) for o in action.occurrences])
    operations=ops.normalize_operations(ops.OperationContextRequest(record_id='source-operations',revision='1',context=ctx,
        inputs=(ops.catalogue_input(cat),ops.OperationInput(record=route,kind='manufacturing_route',sources=ctx.sources,
            entities=[dict(kind='station',target_id='station-1')])),declarations=(declaration,)))
    workplace=wp.normalize_workplace_context(wp.WorkplaceContextRequest(record_id='source-workplace',revision='1',context=ctx,
        as_of=rules.NOW,scope=scope,inputs=(wp.WorkplaceInput(record=route,kind='site_record',sources=ctx.sources,
            entities=[dict(kind='site',target_id='test-site'),dict(kind='station',target_id='station-1')]),
            wp.WorkplaceInput(record=cat.as_reference(),kind='canonical_actions',sources=ctx.sources,
            entities=[dict(kind='action',target_id=action.record_id)])),providers=(),records=(),operation_context=operations.as_reference()))
    extra=tuple(wp.WorkplaceInput(record=native.ref(k),kind='assessment',sources=ctx.sources)
        for k in ('source-hazard-report','source-hazard-review','source-site-provider'))
    assessment=wp.WorkplaceRecord(record_id='source-hazard-assessment',revision='1',source=route,provider_id='site-assessor',
        scope=scope,condition_basis='declared',condition_scope='Exact test task and station',validity=sample.validity(),
        details=wp.AssessmentDetails(assessment_type='hazard',declared_status='assessed',covered_scope=('synthetic-handling',),
            evidence=(native.ref('source-hazard-report'),),review=native.ref('source-hazard-review'),review_scope='Exact test task and station'))
    provider=wp.EvidenceProvider(provider_id='site-assessor',role='Synthetic assessment owner',record=native.ref('source-site-provider'),responsibility_scope=scope)
    workplace=wp.normalize_workplace_context(workplace.request.validated_replace(inputs=(*workplace.request.inputs,*extra),records=(assessment,),providers=(provider,)))
    registry=registry.resolve_rule_registry(rules.request(context=ctx))
    req=safety.SafetyRequest(record_id='source-safety',revision='1',context=ctx,as_of=rules.NOW,operations=operations,
        operation=declaration.as_reference(),workplace=workplace,registry=registry,catalogue=cat,state=exe.journal.accepted,
        required_hazard_topics=('synthetic-handling',),handling_applicability='not_applicable',handling_basis=(native.ref('handling-basis'),),output_profile='validated_planning_draft',
        inputs=tuple(safety.SafetyInput(record=native.ref(n),sources=ctx.sources) for n in ('handling-basis','source-safety-provider','classification','classification-review','control-report')))
    key=safety.ControlKey(source=registry.request.rules[0].as_reference(),control_id='test-control')
    fact=safety.SafetyFact(record_id='source-fact',revision='1',rule=key.source,fact_id='test-condition',
        subject=safety.Subject(kind='task',target_id=action.record_id,owner=cat.as_reference()),value=True,status='known',
        condition_basis='declared',scope=req.evidence_scope(),provider=safety.Provider(record=native.ref('source-safety-provider'),role='test-site-owner'),
        evidence=(declaration.as_reference(),),validity=sample.validity(),explanation='Synthetic explicit trigger')
    timing=safety.ControlTiming(record_id='source-timing',revision='1',control=key,scope=req.evidence_scope(),responsible_owner='wi_execution',
        required_for='planning',due_stage='physical_validation',due_action_id=action.record_id,acceptance_basis='Synthetic exact control',
        classification_evidence=(native.ref('classification'),),review=native.ref('classification-review'),validity=sample.validity())
    receipt=safety.ControlEvidence(record_id='source-control',revision='1',control=key,evidence_id='test-evidence',scope=req.evidence_scope(),
        provider=fact.provider.validated_replace(role='test-evidence-owner'),acceptance_basis=timing.acceptance_basis,outcome='verified',evidence=(native.ref('control-report'),),
        validity=sample.validity(),assessed_phases=('planning',))
    submission=safety.ControlSubmission(record_id='source-submission',revision='1',control=key,declared_state='verified',
        solution='Synthetic supplied control',receipts=(receipt,))
    return req.validated_replace(facts=(fact,),timings=(timing,),submissions=(submission,))


def test_safety_originals_reach_verifier_without_becoming_physics_receipts():
    import osha_safety_bridge as safety
    result=safety.evaluate_safety(safety_request())
    source=bridge.capture('cad_osha',result)
    req=native.verification_request();exe=bridge.bind_sources(req.execution,(source,))
    assert not bridge.source_findings(exe),bridge.source_findings(exe)
    check=req.validated_replace(execution=exe,payloads=(native.original(exe),))
    verified=native.native.verify_evidence(check)
    assert verified.status=='verified',verified.findings
    assert verified.context_originals==(source,)
    assert verified.bundle.receipts==(check.payloads[0].receipt,)
    assert source.load().request.submissions==result.request.submissions
    with pytest.raises(ValueError,match='bytes'):
        source.validated_replace(payload_utf8=source.payload_utf8+' ')


def test_missing_safety_control_and_wrong_scope_cannot_be_hidden():
    import osha_safety_bridge as safety
    req=safety_request()
    result=safety.evaluate_safety(req.validated_replace(submissions=()))
    exe=bridge.bind_sources(native.verification_request().execution,(bridge.capture('cad_osha',result),))
    assert any('safety control' in s for s in bridge.source_findings(exe))
    result=native.native.verify_evidence(native.verification_request().validated_replace(execution=exe,payloads=(native.original(exe),)))
    assert result.status=='incomplete' and result.context_findings
    other=exe.environment.validated_replace(before_state=native.ref('another-state'))
    proxy=SimpleNamespace(environment=other,journal=exe.journal,source_context=exe.source_context,dependencies=exe.dependencies)
    assert any('scope' in s for s in bridge.source_findings(proxy))


def test_node61_safety_rules_preserve_phase_due_action_and_missing_mapping():
    import osha_safety_bridge as safety
    result=safety.evaluate_safety(safety_request());source=bridge.capture('cad_osha',result)
    plan=native.verification_request().execution.journal.plan
    missing,evidence=prerequisites.translate(plan,(source,))
    assert missing and all(r.status=='unresolved' for r in missing)
    control=result.controls[0];after=next(a.as_reference() for a in plan.catalogue.actions if a.record_id==control.requirement.due_action_id)
    before=next(a.as_reference() for a in plan.catalogue.actions if a.as_reference()!=after)
    rule=prerequisites.ConstraintRule(record_id='control-rule',revision='1',before=before,after=after,phase='planning',
        evidence=(source.reference,control.control.source),reason='Explicit sourced ordering mapping')
    mapping=prerequisites.RuleMapping(source=source.reference,catalogue=plan.catalogue.as_reference(),
        subject=control.requirement.requirement_id,rules=(rule,))
    rules,refs=prerequisites.translate(plan,(source,),(mapping,))
    assert rules==(rule,) and source.reference in refs
    normalized=native.source.precedence.normalize_plan(plan,rules=rules,evidence=refs)
    assert any(rule.as_reference() in r.sources for r in normalized.constraints)
    with pytest.raises(ValueError,match='phase'):
        prerequisites.translate(plan,(source,),(mapping.validated_replace(rules=(rule.validated_replace(phase='execution'),)),))
    with pytest.raises(ValueError,match='Stale'):
        prerequisites.translate(plan,(source,),(mapping.validated_replace(catalogue=native.ref('old-catalogue')),))


def test_node61_joining_process_mapping_reuses_exact_owner_originals():
    plan=native.source.plan();result=native.source.request().joining
    source=bridge.capture('wi_reviewed_joining',result)
    rows,refs=prerequisites.translate(plan,(source,))
    assert rows and all(r.status=='unresolved' for r in rows)
    mappings=tuple(prerequisites.RuleMapping(source=source.reference,catalogue=plan.catalogue.as_reference(),subject=s.original.record_id,
        rules=(),no_ordering_basis='Explicit test declaration: all ordering is already in canonical action conditions') for s in result.validation.specifications)
    assert prerequisites.translate(plan,(source,),mappings)[0]==()
    with pytest.raises(ValueError,match='no-ordering'):
        prerequisites.translate(plan,(source,),(mappings[0].validated_replace(no_ordering_basis=None),))


@pytest.mark.parametrize('owner,factory,field',[('wi_start',lambda:__import__('test_wi_start_position_planner').request(),'search.max_expansions'),
    ('wi_motion',native.motion_request,'solver.max_evaluations'),('wi_state_motion',native.installation_sample.request,'solver.max_evaluations'),
    ('wi_state_support',lambda:native.support_request(True),'solver.max_evaluations'),('wi_execution',lambda:native.verification_request().execution,'solver.max_evaluations')])
def test_effective_settings_bind_each_owner_and_reject_excess_budget(owner,factory,field):
    request=factory();snapshot=settings.resolve_settings({'consumers':[{'consumer_id':owner}]})
    binding=policies.bind(snapshot,owner,request)
    assert binding.dependencies==(request.as_reference(),)
    changed=settings.resolve_settings({'consumers':[{'consumer_id':owner}],'project_source':native.ref('limits').model_dump(),
        'overrides':[{'key':field,'selection':{'state':'set','value':1}},*([{'key':'search.max_candidates','selection':{'state':'set','value':1}}] if owner=='wi_start' else [])]})
    if owner=='wi_execution':
        assert policies.bind(changed,owner,request).relevant_settings_sha256!=binding.relevant_settings_sha256
    else:
        with pytest.raises(ValueError,match='exceeds'):policies.bind(changed,owner,request)


def test_explicit_unsupported_time_setting_is_reported_not_ignored():
    snapshot=settings.resolve_settings({'consumers':[{'consumer_id':'wi_motion'}],'project_source':native.ref('limits').model_dump(),
        'overrides':[{'key':'search.time_budget','selection':{'state':'set','value':{'value':1.,'unit':'s','quantity_kind':'duration'}}}]})
    with pytest.raises(ValueError,match='does not implement'):policies.bind(snapshot,'wi_motion',native.motion_request())


def test_workplace_geometry_is_transported_without_inventing_a_pose():
    import workplace_context as wp
    import test_wi_safety_applicability as sample
    req=safety_request().workplace.request;ctx=req.context;route=req.inputs[0].record
    geometry=native.ref('station-geometry')
    env=wp.EntityReference(kind='environment',target_id='station-envelope',owner=route)
    record=wp.WorkplaceRecord(record_id='station-envelope-record',revision='1',source=route,provider_id='site-owner',scope=req.scope,
        condition_basis='declared',condition_scope='Synthetic world-space equipment',validity=sample.validity(),
        details=wp.GeometryDetails(environment=env,geometry=geometry,availability='available'))
    inputs=(req.inputs[0].validated_replace(entities=(*req.inputs[0].entities,wp.EntityKey(kind='environment',target_id='station-envelope'))),
        *req.inputs[1:],wp.WorkplaceInput(record=geometry,kind='engineering',sources=ctx.sources),
        wp.WorkplaceInput(record=native.ref('site-provider'),kind='engineering',sources=ctx.sources))
    provider=wp.EvidenceProvider(provider_id='site-owner',role='Synthetic site geometry',record=native.ref('site-provider'),responsibility_scope=req.scope)
    result=wp.normalize_workplace_context(req.validated_replace(inputs=inputs,records=(record,),providers=(provider,)))
    original=bridge.capture('workplace_context',result)
    exe=bridge.bind_sources(native.verification_request().execution,(original,))
    transported=next(o for o in exe.environment.objects if o.source==record.as_reference())
    assert transported.geometry==geometry and transported.placement is None and transported.disposition=='unavailable'
    assert bridge.source_findings(exe)
    pose=exe.journal.plan.orientation.validated_replace(child_frame_id='station-envelope')
    resolved=transported.validated_replace(placement=pose,disposition='included',reason='Explicit supplied world-space placement')
    exe=exe.validated_replace(environment=exe.environment.validated_replace(objects=tuple(resolved if o==transported else o for o in exe.environment.objects)))
    assert not bridge.source_findings(exe),bridge.source_findings(exe)
    assert bridge.bind_sources(exe,(original,))==exe


def test_handling_preserves_full_native_state_and_gates_support_source_evidence():
    import handling_fixture_context as hc
    import workplace_context as wp
    import test_wi_handling_fixture_context as sample
    spec=sample.shared.ref('spec')
    safety=safety_request();exe=native.verification_request().execution
    cat=exe.journal.plan.catalogue;action=native.execution.canonical_action(exe)
    members=tuple(o.occurrence_id for o in action.occurrences)
    load=hc.LoadProperties(record_id='load',revision='1',occurrence_ids=members,sources=(spec,),
        mass=sample.fact('mass'),centre_of_mass=hc.CentreOfMass(frame_id=exe.journal.plan.orientation.parent_frame_id,
            coordinates=tuple(sample.fact('com-'+a,value=0.,unit='mm',meaning='length') for a in 'xyz')),geometry=(native.ref('geometry'),))
    evidence=wp.normalize_workplace_context(safety.workplace.request.validated_replace(record_id='equipment-source',
        inputs=(*safety.workplace.request.inputs,*(wp.WorkplaceInput(record=spec if k=='spec' else native.ref(k),kind='engineering',sources=cat.context.sources) for k in ('spec','geometry')))))
    task=hc.HandlingTask(record_id='handling-task',revision='1',operation=safety.operation,scope=safety.workplace.request.scope,
        mode='manual_lifting',load=load,operations=safety.operations.as_reference(),workplace=safety.workplace.as_reference(),
        before_state=exe.journal.accepted,after_state=exe.proposed,poses=tuple(dict(occurrence_id=o.occurrence_id,placement=o.placement)
            for o in exe.proposed.occurrences if o.occurrence_id in members),
        conditions=tuple(hc.TaskCondition(name=n,value='Explicit synthetic condition',sources=(spec,)) for n in ('grip','reach','posture','frequency')))
    result=hc.normalize_handling_context(hc.HandlingContextRequest(record_id='handling-source',revision='1',context=cat.context,
        task=task,catalogue=cat,operations=safety.operations,workplace=safety.workplace,evidence=evidence))
    original=bridge.capture('handling_context',result)
    loaded=original.load()
    assert loaded.request.task.before_state.as_reference()==exe.journal.accepted.as_reference()
    assert loaded.request.task.after_state.as_reference()==exe.proposed.as_reference()
    exe=bridge.bind_sources(exe,(original,))
    assert not bridge.source_findings(exe),bridge.source_findings(exe)
    phase=native.support_request(True).phases[0]
    proxy=SimpleNamespace(execution=exe,phases=(phase,))
    assert bridge.support_findings(proxy)
    proxy.phases=(phase.validated_replace(mass_com_evidence=(*phase.mass_com_evidence,load.as_reference())),)
    assert not bridge.support_findings(proxy)


def test_node61_search_obstruction_feedback_uses_original_attempt_and_current_catalogue():
    import test_wi_assembly_sequence_planner as search
    req=search.single_goal().validated_replace(costs=())
    outcome=search.search.search(req,search.sample.validate)
    original=bridge.capture('wi_search_bridge',outcome,req)
    rules,refs=prerequisites.translate(req.journal.plan,(original,))
    assert rules and all(r.status=='unresolved' for r in rules)
    attempt=outcome.snapshot.attempts[0]
    action=next(a for a in req.journal.plan.catalogue.actions if a.as_reference()!=attempt.action)
    rule=prerequisites.ConstraintRule(record_id='access-before-obstruction',revision='1',before=action.as_reference(),after=attempt.action,
        phase='planning',evidence=(original.reference,attempt.as_reference()),reason='Explicit source-bound access mapping')
    mapping=prerequisites.RuleMapping(source=original.reference,catalogue=req.journal.plan.catalogue.as_reference(),subject=attempt.record_id,rules=(rule,))
    mapped,refs=prerequisites.translate(req.journal.plan,(original,),(mapping,))
    assert rule in mapped and original.reference in refs
    with pytest.raises(ValueError,match='Unknown/stale'):
        prerequisites.translate(req.journal.plan,(original,),(mapping.validated_replace(subject='invented-attempt'),))
