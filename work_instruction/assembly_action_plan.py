"""Sole canonical action catalogue owner and two-phase constraint attachment."""
from __future__ import annotations
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from collections import OrderedDict
from threading import RLock
from pydantic import Field, field_validator, model_validator
from . import assembly_loop as compiler, geometry_actions as geometry, reviewed_joining_bridge as joining, base_selection as bases
from .assembly_contracts import (ActionCatalogue, ActionCondition, AssemblyAction, AssemblyGroup, AssemblyModel, JointState,
    OccurrenceState, RecordReference, RequiredCheck, RequirementPhase, RigidPose, VersionedRecord)
from .contract_core import ContractModel, FiniteNumber, Identifier, Sha256, Text, canonical_json_bytes, unique

BUBBLE_NAME="Assembly action catalogue"
OWNER_ID="wi_action_plan"
SUPPORTED=frozenset({'position','insert','fasten','tighten','join','inspect','hold','release','remove','loosen','replace','reorient','transfer','readiness_check','group_build','group_mount','group_finish','fixture_add','fixture_remove','cure','wait'})

def owner_stamp(): return sha256(Path(__file__).read_bytes()).hexdigest()
def compiled_groups(model, compilation):
    """Exact source plus explicitly selected compiler groups for CAD handoffs."""
    groups=list(model.groups)
    if compilation:
        for unit in compilation.request.units.candidates:
            if unit.scope_id not in compilation.request.selected_scope_ids: continue
            group=AssemblyGroup(group_id=unit.scope_id,occurrence_ids=unit.members,rigidity='unresolved',evidence=(unit.target.as_reference(),))
            existing=next((g for g in groups if g.group_id==group.group_id),None)
            if existing and set(existing.occurrence_ids)!=set(group.occurrence_ids): raise ValueError('Compiled unit conflicts with source group')
            if not existing: groups.append(group)
    return tuple(groups)
def digest(value): return sha256(canonical_json_bytes(value)).hexdigest()
def source_engine():
    return digest(dict(geometry=geometry.owner_stamp(),units=compiler.units.owner_stamp(),compiler=compiler.owner_stamp(),
        base=bases.owner_stamp(),support=bases.physics.owner_stamp(),candidates=bases.physics.candidates.engine_stamp().model_dump(mode='json'),
        joining=joining.engine_stamp().model_dump(mode='json'),scene=geometry.queries.scene_owner.engine_stamp().model_dump(mode='json')))
_VERIFIED_PLANS=OrderedDict()
_PLAN_LOCK=RLock()

def verified_plan(value):
    data=value.model_dump(mode='json') if hasattr(value,'model_dump') else value
    with _PLAN_LOCK: plan=_VERIFIED_PLANS.get(digest(data))
    if plan is None or plan.owner_sha256!=owner_stamp() or plan.source_engine!=source_engine(): raise ValueError('Unverified/altered/stale catalogue; explicitly reload with its owner')
    return plan

class MilestoneDefinition(VersionedRecord):
    unit_id: Identifier
    stage: Literal['candidate','internally_assembled','ready_for_transfer','ready_to_mount','mounted_and_joined','released']
    conditions: Annotated[tuple[ActionCondition,...],Field(min_length=1)]
    previous_stage: Literal['candidate','internally_assembled','ready_for_transfer','ready_to_mount','mounted_and_joined'] | None = None
    @model_validator(mode='after')
    def progression(self):
        prior={'internally_assembled':'candidate','ready_for_transfer':'internally_assembled','ready_to_mount':'ready_for_transfer','mounted_and_joined':'ready_to_mount','released':'mounted_and_joined'}
        if self.stage in prior and self.previous_stage!=prior[self.stage]: raise ValueError('Readiness milestone requires its explicit preceding stage')
        return self

class ActionEffects(VersionedRecord):
    occurrences: tuple[OccurrenceState,...] = ()
    joints: tuple[JointState,...] = ()
    milestones: tuple[MilestoneDefinition,...] = ()
    invalidates_action_keys: tuple[Identifier,...] = ()
    invalidated_unit_ids: tuple[Identifier,...] = ()
    inventory: Literal['preserve_physical_occurrence_identities'] = 'preserve_physical_occurrence_identities'

    @model_validator(mode='after')
    def distinct(self):
        unique((o.occurrence_id for o in self.occurrences),'effect occurrences')
        unique((j.joint_id for j in self.joints),'effect joints')
        unique((m.unit_id for m in self.milestones),'effect milestones')
        unique(self.invalidates_action_keys,'invalidated actions')
        unique(self.invalidated_unit_ids,'invalidated units')
        return self

class ActionDefinition(VersionedRecord):
    semantic_key: Identifier
    effects: ActionEffects
    preconditions: tuple[ActionCondition,...] = ()
    completion_conditions: Annotated[tuple[ActionCondition,...],Field(min_length=1)]
    checks: Annotated[tuple[RequiredCheck,...],Field(min_length=1)]
    evidence: Annotated[tuple[RecordReference,...],Field(min_length=1)]
    elapsed_seconds: FiniteNumber | None = None
    clock_requirement: RecordReference | None = None
    partial_progress: Literal['record_only_no_completion_effects'] = 'record_only_no_completion_effects'

    @model_validator(mode='after')
    def timing(self):
        if (self.elapsed_seconds is None)!=(self.clock_requirement is None): raise ValueError('Elapsed time requires sourced clock requirement')
        if self.elapsed_seconds is not None and self.elapsed_seconds<0: raise ValueError('Negative elapsed time')
        return self

class ActionMapping(ContractModel):
    semantic_key: Identifier
    action: RecordReference
    unit_id: Identifier | None
    issues: tuple[Text,...]

class ActionSemantics(ContractModel):
    action: RecordReference
    effects: ActionEffects | None
    checks: tuple[RequiredCheck,...]
    definition: RecordReference | None
    elapsed_seconds: FiniteNumber | None = None
    clock_requirement: RecordReference | None = None

class CanonicalPlan(VersionedRecord):
    catalogue: ActionCatalogue
    mappings: tuple[ActionMapping,...]
    semantics: tuple[ActionSemantics,...]
    sources: tuple[RecordReference,...]
    scene: RecordReference
    connections: RecordReference
    joining_validation: RecordReference
    orientation: RigidPose
    compilation: RecordReference | None = None
    selection: RecordReference | None = None
    issues: tuple[Text,...]
    invalidated_actions: tuple[RecordReference,...] = ()
    completed_work_reviews: tuple[RecordReference,...] = ()
    initial_availability: tuple[Identifier,...] = ()
    initial_evidence: tuple[RecordReference,...] = ()
    owner_sha256: Sha256
    source_engine: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256!=owner_stamp(): raise ValueError('Stale catalogue owner')
        unique((m.semantic_key for m in self.mappings),'canonical semantic keys')
        actions={a.as_reference() for a in self.catalogue.actions}
        if {m.action for m in self.mappings}!=actions or len(self.mappings)!=len(actions): raise ValueError('Catalogue mapping mismatch')
        if {s.action for s in self.semantics}!=actions or len(self.semantics)!=len(actions): raise ValueError('Catalogue semantics mismatch')
        unique(self.initial_availability,'initial available occurrences')
        if not set(self.initial_availability)<=self.catalogue.model.occurrence_ids(): raise ValueError('Unknown initial inventory')
        if self.initial_availability and not self.initial_evidence: raise ValueError('Initial availability lacks evidence')
        return self

class CatalogueRequest(VersionedRecord):
    model: AssemblyModel
    geometry: geometry.GeometryResult
    joining: joining.JoiningHandoff
    compilation: compiler.CompilerResult | None = None
    selected_base: bases.SelectionResult | None = None
    fragments: tuple[compiler.Fragment,...] = ()
    definitions: tuple[ActionDefinition,...] = ()
    evidence: tuple[RecordReference,...] = ()
    previous: CanonicalPlan | None = None
    completed_actions: tuple[RecordReference,...] = ()
    initial_availability: tuple[Identifier,...] = ()
    initial_evidence: tuple[RecordReference,...] = ()
    owner_sha256: Sha256

    @field_validator('geometry',mode='wrap')
    @classmethod
    def verified_geometry(cls,value,handler): return geometry.verified_result(value)

    @field_validator('selected_base',mode='wrap')
    @classmethod
    def verified_base(cls,value,handler): return None if value is None else bases.verified_result(value)

    @field_validator('previous',mode='wrap')
    @classmethod
    def verified_previous(cls,value,handler): return None if value is None else verified_plan(value)

    @model_validator(mode='after')
    def current(self):
        if self.owner_sha256!=owner_stamp() or self.joining.request.engine!=joining.engine_stamp(): raise ValueError('Stale catalogue/joining owner')
        if self.joining.request.consumer!=BUBBLE_NAME: raise ValueError('Joining handoff targets another consumer')
        connection=self.geometry.request.connections
        if self.joining.validation.request.connections.as_reference()!=connection.as_reference(): raise ValueError('Geometry/joining source mismatch')
        joining.validator.connection_owner._same_context_inputs(self.model.context,self.joining.request.context)
        if self.model.occurrence_ids()!={o.original.occurrence_id for o in connection.request.scene.occurrences}: raise ValueError('Canonical model changes source inventory')
        scene_model=connection.request.scene.model
        if scene_model is None or self.model.inputs!=scene_model.inputs or self.model.frames!=scene_model.frames or self.model.authored_occurrences!=scene_model.authored_occurrences:
            raise ValueError('Canonical model changes source placements, frames or occurrence identity')
        if self.model.groups not in (scene_model.groups,compiled_groups(scene_model,self.compilation)):
            raise ValueError('Grouping must come from source model or supplied unit compiler')
        if self.selected_base:
            inventory=self.selected_base.request.support.request.inventory
            if inventory.request.inputs.request.scene.as_reference()!=connection.request.scene.as_reference() or inventory.request.inputs.request.joining.validation.as_reference()!=self.joining.validation.as_reference(): raise ValueError('Selected base source mismatch')
            selected=next((c for c in inventory.candidates if c.as_reference()==self.selected_base.selected_candidate),None)
            orientation=self.geometry.request.orientation.pose
            if selected and (selected.orientation.parent_frame_id,selected.orientation.matrix)!=(orientation.parent_frame_id,orientation.matrix): raise ValueError('Selected base orientation/frame mismatch')
        specs={s.joint_id:s for s in self.joining.validation.request.specifications}
        if {j.joint_id for j in self.model.joints}!=set(specs): raise ValueError('Canonical model changes joining inventory')
        for j in self.model.joints:
            if j.specification!=specs[j.joint_id].as_reference() or set(j.occurrence_ids)!=set(specs[j.joint_id].occurrence_ids): raise ValueError('Canonical model changes joint declaration')
        if self.compilation and self.compilation.request.units.request.connections.as_reference()!=connection.as_reference(): raise ValueError('Compilation source mismatch')
        if self.compilation and self.compilation.request.units.request.joining.validation.as_reference()!=self.joining.validation.as_reference(): raise ValueError('Compilation joining revision mismatch')
        unique((d.semantic_key for d in self.definitions),'action definitions')
        unique((f.semantic_key for f in self.fragments),'explicit fragments')
        refs={r.record_id:r for r in (*self.joining.request.context.dependencies,*self.evidence)}
        unique((r.record_id for r in self.evidence),'catalogue evidence')
        for r in self.joining.request.context.dependencies:
            if refs.get(r.record_id)!=r: raise ValueError('Evidence overrides source revision')
        known_records=(self.geometry,self.joining,*self.joining.validation.request.specifications)
        for record in known_records: refs[record.record_id]=record.as_reference()
        if self.compilation:
            refs[self.compilation.record_id]=self.compilation.as_reference()
            for f in self.compilation.fragments:
                for r in f.evidence: refs[r.record_id]=r
        for fragment in self.fragments:
            required=(*fragment.evidence,*(r for c in (*fragment.preconditions,*fragment.completion_conditions) for r in c.evidence))
            if any(refs.get(r.record_id)!=r for r in required): raise ValueError('Missing/stale explicit fragment evidence')
        for definition in self.definitions:
            required=(*definition.evidence,*((definition.clock_requirement,) if definition.clock_requirement else ()),*(r for c in (*definition.preconditions,*definition.completion_conditions) for r in c.evidence),
                      *(r for m in definition.effects.milestones for c in m.conditions for r in c.evidence))
            if any(refs.get(r.record_id)!=r for r in required): raise ValueError('Missing/stale action definition evidence')
        local=(*self.fragments,*self.definitions,*(d.effects for d in self.definitions),*(m for d in self.definitions for m in d.effects.milestones))
        seen={}
        for record in local:
            reference=record.as_reference()
            if record.record_id in refs and refs[record.record_id]!=reference or record.record_id in seen and seen[record.record_id]!=reference: raise ValueError('Local action record contradicts current evidence identity')
            seen[record.record_id]=reference
        if self.initial_availability and any(refs.get(r.record_id)!=r for r in self.initial_evidence): raise ValueError('Initial availability evidence is stale/missing')
        if self.previous:
            if self.previous.catalogue.context.assembly_id!=self.model.context.assembly_id: raise ValueError('Previous catalogue belongs to another assembly')
            if not set(self.completed_actions)<={a.as_reference() for a in self.previous.catalogue.actions}: raise ValueError('Unknown completed historical action')
        elif self.completed_actions: raise ValueError('Completed history needs previous catalogue')
        return self

def _fragments(request):
    fragments=list(request.compilation.fragments if request.compilation else ())
    fragments.extend(request.fragments)
    allocated={o for f in fragments for o in f.introduced_ids}
    targets={}
    for scope in request.geometry.scopes:
        for target in scope.targets:
            previous=targets.get(target.occurrence_id)
            if previous and previous!=target: raise ValueError('Conflicting geometry target hypotheses need explicit selection')
            targets[target.occurrence_id]=target
    for oid,target in sorted(targets.items()):
        if oid in allocated or oid in request.initial_availability: continue
        poses=() if target.oriented_final_pose is None else (dict(occurrence_id=oid,placement=target.oriented_final_pose),)
        hardware=any(h.occurrence_id==oid for h in request.joining.eligible_hardware)
        fragments.append(compiler.Fragment(record_id='geometry-position:'+oid,revision=request.revision,semantic_key='position:'+oid,
            kind='insert' if hardware else 'position',occurrence_ids=(oid,),introduced_ids=(oid,),poses=poses,evidence=(request.geometry.as_reference(),),issues=target.issues))
    represented={j for f in fragments if f.kind in {'join','tighten'} for j in f.joint_ids}
    for spec in request.joining.validation.request.specifications:
        if spec.joint_id in represented: continue
        fragments.append(compiler.Fragment(record_id='joining:'+spec.joint_id,revision=request.revision,semantic_key='join:'+spec.joint_id,
            kind='join',occurrence_ids=spec.occurrence_ids,joint_ids=(spec.joint_id,),evidence=(spec.as_reference(),request.joining.as_reference())))
    unique((f.semantic_key for f in fragments),'candidate semantic keys')
    unique((o for f in fragments for o in f.introduced_ids),'canonical occurrence allocation')
    if allocated & set(request.initial_availability): raise ValueError('Already available inventory cannot be introduced again')
    return sorted(fragments,key=lambda f:f.semantic_key)

def _validate_effects(fragment,definition,model):
    effects=definition.effects
    if not {o.occurrence_id for o in effects.occurrences}<=set(fragment.occurrence_ids) or not {j.joint_id for j in effects.joints}<=set(fragment.joint_ids): raise ValueError('Effects escape action scope')
    frames={f.frame_id for f in model.frames}
    original={o.occurrence_id:o.placement for o in model.inputs.occurrences}
    for o in effects.occurrences:
        if o.placement and (not {o.placement.parent_frame_id,o.placement.child_frame_id}<=frames or original.get(o.occurrence_id) and o.placement.child_frame_id!=original[o.occurrence_id].child_frame_id): raise ValueError('Action effect changes physical frame identity')
    kind=fragment.kind
    if kind in {'position','insert','hold','release','remove','replace','loosen','reorient','transfer','fixture_add','fixture_remove'} and {o.occurrence_id for o in effects.occurrences}!=set(fragment.occurrence_ids): raise ValueError('Action must define every affected occurrence effect')
    if kind in {'position','insert','reorient','transfer'} and any(o.placement is None or o.installation not in {'positioned','installed'} for o in effects.occurrences): raise ValueError('Placement requires explicit physical poses and positioned inventory')
    if kind in {'join','tighten','fasten','loosen','inspect'} and (not fragment.joint_ids or {j.joint_id for j in effects.joints}!=set(fragment.joint_ids)): raise ValueError('Action must define every affected joint effect')
    if kind in {'join','tighten'} and any(j.connection!=('joined' if kind=='join' else 'tightened') for j in effects.joints): raise ValueError('Joining completion requires the declared joint effect')
    if kind in {'cure','wait'} and definition.elapsed_seconds is None: raise ValueError('Cure/wait requires an explicitly sourced elapsed-time obligation')
    if kind in {'group_build','group_finish','group_mount','readiness_check'} and not effects.milestones: raise ValueError('Unit readiness action needs explicit milestone conditions')
    if kind in {'position','insert','hold','fixture_add','reorient','transfer'} and (effects.joints or any(o.attachment=='joined' for o in effects.occurrences)): raise ValueError('Placement/handling cannot complete joining')
    if kind=='fasten' and any(j.connection not in {'open','loose'} for j in effects.joints): raise ValueError('Loose fastening cannot tighten a joint')
    if kind in {'join','tighten','fasten','loosen'} and any(j.inspection!='unassessed' for j in effects.joints): raise ValueError('Joining cannot complete inspection')
    if kind=='inspect' and any(j.connection not in {'tightened','joined'} for j in effects.joints): raise ValueError('Inspection cannot create a connection')
    if kind in {'remove','replace','loosen'} and not effects.invalidates_action_keys: raise ValueError('Recovery must explicitly invalidate affected evidence')
    if kind in {'remove','replace'}:
        affected={j.joint_id for j in model.joints if set(j.occurrence_ids)&set(fragment.occurrence_ids)}
        if set(fragment.joint_ids)!=affected or {j.joint_id for j in effects.joints}!=affected or any(j.connection!='open' or j.inspection!='unassessed' for j in effects.joints): raise ValueError('Removal/replacement must explicitly open affected joints and invalidate inspection')
    if kind=='replace':
        replacing=set(fragment.introduced_ids); removed=set(fragment.occurrence_ids)-replacing
        if not replacing or not removed: raise ValueError('Replacement needs distinct old and replacement occurrences')
        if any(o.installation!='removed' or o.attachment!='unattached' for o in effects.occurrences if o.occurrence_id in removed): raise ValueError('Replacement must retain old removed inventory')
        if any(o.installation not in {'positioned','installed'} or o.attachment=='joined' for o in effects.occurrences if o.occurrence_id in replacing): raise ValueError('Replacement cannot silently join new inventory')
    if kind in {'remove','replace','loosen'}:
        affected_units={g.group_id for g in model.groups if set(g.occurrence_ids)&set(fragment.occurrence_ids)}
        if set(effects.invalidated_unit_ids)!=affected_units: raise ValueError('Recovery must explicitly invalidate every affected unit readiness milestone')
    elif effects.invalidated_unit_ids: raise ValueError('Unit invalidation requires explicit recovery action')
    if kind=='remove' and any(o.installation!='removed' or o.attachment!='unattached' for o in effects.occurrences): raise ValueError('Removal must preserve removed unattached inventory')
    if kind=='loosen' and any(j.connection not in {'open','loose'} for j in effects.joints): raise ValueError('Loosening cannot retain completed joint')
    if kind=='loosen' and any(o.attachment not in {'loosely_fastened','unattached','resting','held','clamped'} for o in effects.occurrences): raise ValueError('Loosening cannot retain fully joined attachment')
    if kind=='hold' and any(o.attachment!='held' for o in effects.occurrences): raise ValueError('Hold must retain explicit externally held condition')
    if kind=='release' and any(o.attachment in {'held','clamped'} for o in effects.occurrences): raise ValueError('Release cannot retain the released holding condition')
    if kind in {'group_finish','group_build','readiness_check','cure','wait'} and (effects.joints or effects.occurrences): raise ValueError('Readiness/finish/timing cannot silently perform placement or joining')
    if kind in {'release','group_mount'} and effects.joints: raise ValueError('Release/mount placement cannot silently perform joining or inspection')
    if kind=='inspect' and effects.occurrences: raise ValueError('Inspection cannot silently change occurrence placement/attachment')
    if kind=='group_finish' and any(m.stage not in {'internally_assembled'} for m in effects.milestones): raise ValueError('Finish cannot imply transfer/inspection/release readiness')
    for m in effects.milestones:
        if m.unit_id!=fragment.unit_id: raise ValueError('Milestone belongs to another unit')
    for check in definition.checks:
        scoped={t.target_id for t in check.scope.targets if t.kind=='occurrence'}
        affected=set(fragment.occurrence_ids)
        if kind in {'remove','replace','loosen'}: affected.update(o for j in model.joints if j.joint_id in fragment.joint_ids for o in j.occurrence_ids)
        if not affected<=scoped: raise ValueError('Required check omits affected members')

def build_catalogue(request):
    request=CatalogueRequest.model_validate(request)
    fragments=_fragments(request); definitions={d.semantic_key:d for d in request.definitions}
    if not set(definitions)<={f.semantic_key for f in fragments}: raise ValueError('Definition references unknown semantic action')
    actions,mappings,semantics,issues=[],[],[],list(request.geometry.omissions)
    model=request.model.validated_replace(groups=compiled_groups(request.model,request.compilation))
    sources=(request.model.as_reference(),request.geometry.as_reference(),request.joining.as_reference(),*((request.compilation.as_reference(),) if request.compilation else ()),*((request.selected_base.as_reference(),) if request.selected_base else ()))
    for fragment in fragments:
        definition=definitions.get(fragment.semantic_key)
        local=list(fragment.issues)
        if fragment.unit_id is not None:
            group=next((g for g in model.groups if g.group_id==fragment.unit_id),None)
            if group is None: raise ValueError('Unknown canonical unit identity')
            # Mounting may reference receiver members outside the moving unit,
            # but the entire declared unit must remain explicitly in scope.
            if fragment.kind in {'group_mount','group_finish','group_build','transfer','readiness_check'} and not set(group.occurrence_ids)<=set(fragment.occurrence_ids): raise ValueError('Action omits canonical unit members')
            if fragment.kind in {'position','insert'} and not set(fragment.occurrence_ids)<=set(group.occurrence_ids): raise ValueError('Build action escapes supplied unit boundary')
        for jid in fragment.joint_ids:
            row=next((j for j in request.joining.joints if j.joint_id==jid),None)
            if row is None: raise ValueError('Unknown fragment joint')
            joint=next(j for j in model.joints if j.joint_id==jid)
            if fragment.kind in {'join','tighten','fasten','inspect','loosen'} and not set(joint.occurrence_ids)<=set(fragment.occurrence_ids): raise ValueError('Whole-joint action omits declared members')
            if row.validation_status!='complete' or row.review_status in {'revision_requested','conflicting_reviews'}: local.append('Joining declaration/review unresolved: '+jid)
        if definition: _validate_effects(fragment,definition,model)
        if not definition: local.append('Missing explicit action effects, completion criteria and specialist checks')
        kind=fragment.kind if definition and not local and fragment.kind in SUPPORTED else 'unsupported'
        aid='action:'+digest([request.model.context.assembly_id,fragment.semantic_key])[:32]
        revision=digest(dict(fragment=fragment.model_dump(mode='json'),definition=definition.model_dump(mode='json') if definition else None,
            sources=[s.model_dump(mode='json') for s in sources]))
        conditions=(*fragment.completion_conditions,*(definition.completion_conditions if definition else ()))
        # Keep original requirement classification; unresolved compiler criteria
        # cannot be erased by a downstream definition with the same identifier.
        action=AssemblyAction(record_id=aid,revision=revision,kind=kind,occurrences=tuple(dict(occurrence_id=o,
            role='replacement' if fragment.kind=='replace' and o in fragment.introduced_ids else 'introduced' if o in fragment.introduced_ids else 'removed' if fragment.kind in {'remove','replace'} else 'reference') for o in fragment.occurrence_ids),
            joint_ids=fragment.joint_ids,group_ids=(fragment.unit_id,) if fragment.unit_id in {g.group_id for g in model.groups} else (),
            preconditions=(*fragment.preconditions,*(definition.preconditions if definition else ())),completion_conditions=conditions,
            effects=(definition.effects.as_reference(),) if definition else (),evidence=(*fragment.evidence,*sources),
            tools=(request.joining.tooling,) if fragment.joint_ids and request.joining.tooling else (),
            authored_by=OWNER_ID,provenance='generated_proposal',original_action_kind=fragment.kind if kind=='unsupported' else None,
            unsupported_reason='; '.join(local) or 'Unsupported action semantics' if kind=='unsupported' else None)
        actions.append(action); mappings.append(ActionMapping(semantic_key=fragment.semantic_key,action=action.as_reference(),unit_id=fragment.unit_id,issues=tuple(local)))
        semantics.append(ActionSemantics(action=action.as_reference(),effects=definition.effects if definition else None,
            checks=definition.checks if definition else (),definition=definition.as_reference() if definition else None,
            elapsed_seconds=definition.elapsed_seconds if definition else None,clock_requirement=definition.clock_requirement if definition else None))
        issues.extend(fragment.semantic_key+': '+s for s in local)
    if not actions: raise ValueError('No candidate actions; source coverage unresolved')
    keys={m.semantic_key for m in mappings}
    for s in semantics:
        if s.effects and not set(s.effects.invalidates_action_keys)<=keys: raise ValueError('Recovery refers to unknown affected actions')
    cat=ActionCatalogue(record_id=request.model.context.assembly_id+':catalogue',revision=digest([a.fingerprint() for a in actions]),
        context=request.model.context,model=model,actions=tuple(actions))
    old=request.previous.catalogue.actions if request.previous else ()
    current={a.record_id:a.as_reference() for a in actions}
    invalidated=tuple(a.as_reference() for a in old if current.get(a.record_id)!=a.as_reference())
    plan=CanonicalPlan(record_id=request.record_id+':plan',revision=request.revision,catalogue=cat,mappings=tuple(mappings),semantics=tuple(semantics),sources=sources,
        scene=request.geometry.request.connections.request.scene.as_reference(),connections=request.geometry.request.connections.as_reference(),
        joining_validation=request.joining.validation.as_reference(),orientation=request.geometry.request.orientation.pose,
        compilation=request.compilation.as_reference() if request.compilation else None,selection=request.selected_base.as_reference() if request.selected_base else None,
        issues=tuple(issues),invalidated_actions=invalidated,completed_work_reviews=tuple(r for r in request.completed_actions if r in invalidated),
        initial_availability=request.initial_availability,initial_evidence=request.initial_evidence,owner_sha256=owner_stamp(),source_engine=source_engine())
    with _PLAN_LOCK:
        _VERIFIED_PLANS[digest(plan.model_dump(mode='json'))]=plan
        while len(_VERIFIED_PLANS)>128: _VERIFIED_PLANS.popitem(last=False)
    return plan

def reload_catalogue(serialized,current_request):
    import json
    actual=build_catalogue(current_request)
    if json.loads(serialized)!=actual.model_dump(mode='json'): raise ValueError('Stale/altered saved catalogue')
    return actual

class ConstrainedPlan(VersionedRecord):
    plan: CanonicalPlan
    constraints: RecordReference
    authority: Literal['candidate_catalogue_with_constraints_not_validated_sequence']='candidate_catalogue_with_constraints_not_validated_sequence'

def attach_constraints(plan,constraints):
    from .assembly_precedence import ConstraintResult
    plan=verified_plan(plan); constraints=ConstraintResult.model_validate(constraints)
    if constraints.request.catalogue!=plan.catalogue: raise ValueError('Constraints target another catalogue revision')
    return ConstrainedPlan(record_id=plan.record_id+':constrained',revision=constraints.fingerprint(),plan=plan,constraints=constraints.as_reference())
