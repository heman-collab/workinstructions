"""Offline source-owner fixtures shared by Programs 11-15 acceptance tests."""
from functools import lru_cache
from work_instruction import assembly_action_plan as actions, assembly_loop as compiler, assembly_precedence as precedence, assembly_state as state
from work_instruction.assembly_contracts import ActionCondition, AssemblyJoint, OccurrenceState, JointState, RequiredCheck, TransitionRequest, ValidationRequest, ValidationReceipt, ValidationBundle
import test_wi_subassembly_planner as unit_samples
import test_wi_geometry_actions as geometry_samples
import test_wi_joining_tooling_requirements as refs

@lru_cache(maxsize=1)
def unit_result(): return compiler.units.plan_subassemblies(unit_samples.request())

def compiler_request():
    result=unit_result()
    return compiler.CompilerRequest(record_id='compiler-test',revision='1',units=result,selected_scope_ids=(result.candidates[0].scope_id,),owner_sha256=compiler.owner_stamp())

@lru_cache(maxsize=1)
def raw_request():
    base=unit_samples.request()
    handoff=actions.joining.prepare_joining_handoff(base.joining.request.validated_replace(consumer=actions.BUBBLE_NAME))
    geometry=actions.geometry.generate_geometry_actions(geometry_samples.request(handoff.validation.request.connections))
    model=base.scene.model.validated_replace(context=handoff.request.context,joints=tuple(AssemblyJoint(joint_id=s.joint_id,
        occurrence_ids=s.occurrence_ids,connection_evidence=(handoff.validation.request.connections.as_reference(),),specification=s.as_reference()) for s in handoff.validation.request.specifications))
    return actions.CatalogueRequest(record_id='catalogue-test',revision='1',model=model,geometry=geometry,joining=handoff,owner_sha256=actions.owner_stamp())

def definition(fragment,model,phase='planning'):
    evidence=(refs.ref('supplied-action-method'),)
    condition=ActionCondition(condition_id=fragment.semantic_key+':complete',description='Supplied test acceptance criterion',required_for=phase,evidence=evidence,status='required')
    occ=tuple(OccurrenceState(occurrence_id=o,installation='positioned',attachment='resting',
        placement=next(x.placement for x in model.inputs.occurrences if x.occurrence_id==o)) for o in fragment.occurrence_ids) if fragment.kind in {'position','insert'} else ()
    joints=tuple(JointState(joint_id=j,connection='joined',inspection='unassessed') for j in fragment.joint_ids) if fragment.kind=='join' else ()
    check=RequiredCheck(check_id=fragment.semantic_key+':native',owner_id='wi_state_support',required_basis='native_check',
        scope=dict(targets=tuple(dict(kind='occurrence',target_id=o) for o in fragment.occurrence_ids),phases=(fragment.kind,),geometry_basis='nominal_only'))
    return actions.ActionDefinition(record_id=fragment.semantic_key+':definition',revision='1',semantic_key=fragment.semantic_key,
        effects=actions.ActionEffects(record_id=fragment.semantic_key+':effects',revision='1',occurrences=occ,joints=joints),
        completion_conditions=(condition,),checks=(check,),evidence=evidence)

@lru_cache(maxsize=1)
def request():
    raw=raw_request()
    definitions=tuple(definition(f,raw.model) for f in actions._fragments(raw))
    return raw.validated_replace(definitions=definitions,evidence=(refs.ref('supplied-action-method'),))

@lru_cache(maxsize=1)
def plan(): return actions.build_catalogue(request())

def constraints(plan=None,rules=(),evidence=()):
    plan=plan or globals()['plan']()
    return precedence.normalize_constraints(precedence.ConstraintRequest(record_id='constraints-test',revision='1',catalogue=plan.catalogue,
        rules=rules,evidence=evidence,owner_sha256=precedence.owner_stamp()))

def journal(): return state.new_journal(plan(),constraints())

def intent(journal,action_id=None,key='request-1',progress='completed'):
    action_id=action_id or next(a.record_id for a in journal.plan.catalogue.actions if a.kind in {'position','insert'})
    req=TransitionRequest(record_id=key,revision='1',context=journal.accepted.context,idempotency_key=key,
        catalogue=journal.plan.catalogue.as_reference(),action_id=action_id,expected_state=journal.accepted.as_reference())
    return state.TransitionIntent(record_id=key+':intent',revision='1',request=req,progress=progress,reason='Synthetic progress test' if progress in {'failed','blocked','interrupted'} else None)

def packet(journal,action_id=None,key='request-1',outcome='passed',progress='completed'):
    step=intent(journal,action_id,key,progress); candidate=state.propose(journal.plan,journal.accepted,step)
    action=next(a for a in journal.plan.catalogue.actions if a.record_id==step.request.action_id)
    semantics=next(s for s in journal.plan.semantics if s.action==action.as_reference())
    validation=ValidationRequest(record_id=key+':validation',revision='1',context=journal.accepted.context,action=action.as_reference(),
        before_state=journal.accepted.as_reference(),proposed_state=candidate.as_reference(),checks=semantics.checks,tools=action.tools)
    receipts=tuple(ValidationReceipt(record_id=key+':'+c.check_id,revision='1',context=validation.context,validation_request=validation.as_reference(),
        check_id=c.check_id,owner_id=c.owner_id,basis=c.required_basis,outcome=outcome,coverage='full_requested_scope',scope=c.scope,
        original_artifacts=(),evidence=(refs.ref('native-synthetic-report'),),explanation='Synthetic specialist report; tests structure, not physical qualification') for c in semantics.checks)
    bundle=ValidationBundle(record_id=key+':bundle',revision='1',context=validation.context,request=validation,receipts=receipts,
        status='complete' if outcome=='passed' else 'blocked')
    conditions=tuple(state.ConditionEvidence(record_id=key+':condition:'+c.condition_id,revision='1',condition_id=c.condition_id,
        owner_id=semantics.checks[0].owner_id,action=action.as_reference(),before_state=journal.accepted.as_reference(),proposed_state=candidate.as_reference(),
        requirements=c.evidence,evidence=(refs.ref('condition-owner-report'),),status='passed') for c in (*action.preconditions,*action.completion_conditions))
    return state.TransitionPacket(record_id=key+':packet',revision='1',intent=step,validation=bundle,conditions=conditions)
