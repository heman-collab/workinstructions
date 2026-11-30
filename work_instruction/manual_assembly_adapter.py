"""Program 33: exact manual graph to shared recipe; no feasibility inference."""
from __future__ import annotations
from collections import OrderedDict
from hashlib import sha256
from pathlib import Path
from threading import RLock
from typing import Literal
from pydantic import field_validator, model_validator
from . import manual_assembly_graph as graph
from .assembly_contracts import (ActionStepMapping, CanonicalRecipe, ContractFinding, RecipeHandoff, ScopeTarget, VersionedRecord)
from .cad_instruction_output import CATEGORIES
from .contract_core import Sha256, Text
from .validation_source_bridge import OriginalSource
from .manual_assembly_service import ManualOwnerBinding, ManualOwnerReport, ManualServices, _issue

OWNER_ID='wi_manual_adapter'
_RESULTS=OrderedDict()
_LOCK=RLock()


def owner_stamp(): return sha256(Path(__file__).read_bytes()).hexdigest()


class ManualRecipeRequest(VersionedRecord):
    graph: graph.GraphResult
    source_context: tuple[OriginalSource,...] = ()
    owner_sha256: Sha256

    @field_validator('graph',mode='wrap')
    @classmethod
    def current_graph(cls,value,handler): return graph.verified_graph(value)

    @model_validator(mode='after')
    def current(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale manual recipe owner')
        return self


class ManualRecipeResult(VersionedRecord):
    request: ManualRecipeRequest
    handoff: RecipeHandoff | None
    status: Literal['ready_for_rendering','blocked']
    blockers: tuple[Text,...]
    known_gaps: tuple[Text,...]
    produced_profile: Literal['authored_manual_draft','diagnostic']
    physical_validation: Literal['unassessed']='unassessed'
    review_status: Literal['pending']='pending'
    release_authorized: Literal[False]=False


def convert_recipe(request):
    request=ManualRecipeRequest.model_validate(request)
    checked=request.graph;doc=checked.document;cat=checked.catalogue
    blockers=[i.location+': '+i.message for i in checked.issues]
    gaps=['Manual authored order has not been established physically feasible; execution conditions remain open.']
    handoff=None
    if checked.status!='valid' or cat is None or doc is None:
        blockers.append('Conversion requires a current structurally valid worksheet')
    else:
        from .instruction_source_bridge import describe
        gaps.extend(describe(request.source_context,cat))
        if not doc.steps: blockers.append('Explicit authored instruction steps/order are missing')
        introduced=[o.occurrence_id for a in cat.actions for o in a.occurrences if o.role in {'introduced','replacement'}]
        if len(introduced)!=len(set(introduced)):
            blockers.append('Actions double-consume the same physical occurrence')
        used={o.occurrence_id for a in cat.actions for o in a.occurrences}
        if used!=set(doc.scope_occurrence_ids): blockers.append('Actions omit occurrences from the declared worksheet scope')
        if len({d.record_id for d in doc.declarations})!=len(doc.declarations): blockers.append('Duplicate content declaration IDs')
        if len({(d.action,d.category) for d in doc.declarations})!=len(doc.declarations): blockers.append('Conflicting content categories for an action')
        if any(d.action not in {a.as_reference() for a in cat.actions} for d in doc.declarations): blockers.append('Content declaration targets a stale or unknown action')
        for action in cat.actions:
            by_category={d.category:d for d in doc.declarations if d.action==action.as_reference()}
            present={'method':bool(action.method),'tools':bool(action.tools),'settings':bool(action.parameters),
                'safety':bool(action.safety_requirements),'acceptance':bool(action.completion_conditions),'readiness':bool(action.preconditions)}
            for category in CATEGORIES:
                d=by_category.get(category)
                if d is None or d.disposition=='missing': blockers.append(action.record_id+': missing '+category+' content/applicability')
                elif d.disposition=='not_required' and present[category]: blockers.append(action.record_id+': '+category+' contradicts canonical content')
            for condition in (*action.preconditions,*action.completion_conditions):
                gaps.append(action.record_id+': '+condition.description+' ['+condition.required_for+' / '+condition.status+']; no performed execution is inferred.')
        for row in cat.model.inputs.bom_rows:
            if row.quantity.issue: gaps.append(row.row_id+': '+row.quantity.issue)
        for source in cat.model.inputs.sources:
            if source.issue: gaps.append(source.source_id+': '+source.issue)
        for mapping in cat.model.inputs.mappings:
            if mapping.issue: gaps.append(mapping.mapping_id+': '+mapping.issue)
        for joint in cat.model.joints:
            if joint.unresolved_reason: gaps.append(joint.joint_id+': '+joint.unresolved_reason)
        for occurrence in cat.model.inputs.occurrences:
            gaps.extend(occurrence.occurrence_id+': '+note for note in occurrence.issues)
        if doc.notes: gaps.append('Worksheet note: '+doc.notes)
        gaps.extend(b.box_id+': '+b.note for b in doc.boxes if b.note)
        if not blockers:
            mappings=tuple(ActionStepMapping(action=a.as_reference(),step_ids=tuple(s.step_id for s in doc.steps if any(u.action_id==a.record_id for u in s.actions))) for a in cat.actions if any(u.action_id==a.record_id for s in doc.steps for u in s.actions))
            try:
                # Shared recipe checks own segment numbering, order/dependencies,
                # exact action mappings and unsupported/unresolved engineering data.
                recipe=CanonicalRecipe(record_id=checked.request.snapshot.record_id+':recipe',revision=request.fingerprint(),
                    context=cat.context,catalogue=cat.as_reference(),origin='manual_worksheet',origin_record=checked.request.snapshot.as_reference(),
                    physical_scope='unassessed',actions=cat.actions,steps=doc.steps,action_to_steps=mappings,status='ready_for_rendering',
                    findings=tuple(ContractFinding(code='manual_scope' if i==0 else 'manual_gap',severity='information' if i==0 else 'warning',
                        message=note,affected=(ScopeTarget(kind='action',target_id=cat.actions[0].record_id),),evidence=(checked.request.snapshot.as_reference(),))
                        for i,note in enumerate(('Authored scope: '+doc.scope_description,*gaps))))
                # Reject interleaving a split action around another operation: an
                # intermediate acceptance/readiness condition must stay visible.
                ids=[u.action_id for s in recipe.steps for u in s.actions]
                collapsed=[key for i,key in enumerate(ids) if i==0 or ids[i-1]!=key]
                if len(collapsed)!=len(set(collapsed)): raise ValueError('Split actions cannot interleave other operations')
                handoff=RecipeHandoff(catalogue=cat,recipe=recipe)
            except ValueError as error: blockers.append('Recipe consistency: '+str(error))
    result=ManualRecipeResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request,handoff=handoff,
        status='blocked' if blockers else 'ready_for_rendering',blockers=tuple(blockers),known_gaps=tuple(dict.fromkeys(gaps)),
        produced_profile='diagnostic' if blockers else 'authored_manual_draft')
    with _LOCK:
        _RESULTS[graph._key(result)]=result
        while len(_RESULTS)>128: _RESULTS.popitem(last=False)
    return result


def verified_recipe(value):
    with _LOCK: result=_RESULTS.get(graph._key(value))
    if result is None or result.request.owner_sha256!=owner_stamp(): raise ValueError('Altered manual recipe or cold cache; explicitly reload with its owner')
    graph.verified_graph(result.request.graph)
    return result


def verified_handoff(handoff):
    """Resolve the exact native conversion without replaying graph or content work.

    This also supports the existing service's canonical handoff. Cold/evicted
    conversions require explicit graph and recipe owner reloads before rendering.
    """
    handoff=RecipeHandoff.model_validate(handoff)
    with _LOCK:
        matches=[result for result in _RESULTS.values() if result.handoff==handoff]
    if not matches:
        raise ValueError('Manual worksheet pages require an exact owner-verified conversion; explicitly reload with its owner')
    return verified_recipe(matches[-1])


def reload_recipe(serialized,current_request):
    saved=ManualRecipeResult.model_validate_json(serialized)
    if saved.request!=current_request or saved!=convert_recipe(current_request): raise ValueError('Changed worksheet/recipe or altered saved result')
    return verified_recipe(saved)


def invoke(call, source_context=()):
    if call.owner_id!=OWNER_ID or call.implementation_revision!=owner_stamp(): raise ValueError('Wrong manual recipe owner binding')
    checked=graph.result_for_report(call.structural_report)
    if checked.request.snapshot!=call.snapshot: raise ValueError('Structural report targets a different worksheet')
    checked.request.context.assert_current(call.context)
    result=convert_recipe(ManualRecipeRequest(record_id=call.record_id+':recipe',revision='1',graph=checked,
        source_context=source_context,owner_sha256=owner_stamp()))
    return ManualOwnerReport(record_id=call.record_id+':report',revision=result.fingerprint(),owner_id=OWNER_ID,
        call=call.as_reference(),context=call.context,snapshot=call.snapshot.as_reference(),status='valid' if result.handoff else 'incomplete',
        recipe=result.handoff,issues=tuple(_issue('recipe_consistency',b,OWNER_ID) for b in result.blockers))


def services(request=None, *, source_context=()):
    """Explicit factory for the existing manual service's --services argument."""
    return ManualServices(graph=graph.binding(),compiler=ManualOwnerBinding(owner_stamp(),lambda call:invoke(call,source_context)))
