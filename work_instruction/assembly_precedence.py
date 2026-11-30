"""Evidence-linked prerequisite normalization and logical frontiers, not physics."""
from hashlib import sha256
from pathlib import Path
from typing import Literal
from pydantic import model_validator
from .assembly_contracts import ActionCatalogue, RecordReference, RequirementPhase, VersionedRecord
from .contract_core import ContractModel, FiniteNumber, Identifier, Sha256, Text, unique

BUBBLE_NAME='Prerequisite constraints'
OWNER_ID='wi_precedence'
def owner_stamp(): return sha256(Path(__file__).read_bytes()).hexdigest()

class ConstraintRule(VersionedRecord):
    before: RecordReference | None
    after: RecordReference | None
    kind: Literal['mandatory','preference']='mandatory'
    status: Literal['active','conditional','unresolved','inactive']='active'
    phase: RequirementPhase
    predicate: RecordReference | None = None
    predicate_mode: Literal['required','applicability']='required'
    elapsed_seconds: FiniteNumber | None = None
    due_action: RecordReference | None = None
    scope_mode: Literal['global','affected_actions']='global'
    affected_actions: tuple[RecordReference,...] = ()
    evidence: tuple[RecordReference,...]
    reason: Text
    @model_validator(mode='after')
    def elapsed(self):
        unique((a.record_id for a in self.affected_actions),'constraint affected actions')
        if self.elapsed_seconds is not None and self.elapsed_seconds<0: raise ValueError('Negative elapsed duration')
        if self.status=='conditional' and self.predicate is None: raise ValueError('Conditional constraint needs explicit predicate')
        return self

class ConstraintRequest(VersionedRecord):
    catalogue: ActionCatalogue
    rules: tuple[ConstraintRule,...] = ()
    initially_available: tuple[Identifier,...] = ()
    initial_evidence: tuple[RecordReference,...] = ()
    evidence: tuple[RecordReference,...] = ()
    owner_sha256: Sha256
    @model_validator(mode='after')
    def bindings(self):
        if self.owner_sha256!=owner_stamp(): raise ValueError('Stale prerequisite owner')
        unique((r.record_id for r in self.rules),'constraint rules')
        unique(self.initially_available,'initial availability')
        unique((r.record_id for r in self.evidence),'constraint evidence')
        inherited={r.record_id:r for r in self.catalogue.context.dependencies}
        if any(r.record_id in inherited and inherited[r.record_id]!=r for r in self.evidence): raise ValueError('Constraint evidence overrides inherited source revision')
        inherited.update((r.record_id,r) for r in self.evidence)
        if any(r.record_id in inherited and inherited[r.record_id]!=r.as_reference() for r in self.rules): raise ValueError('Local constraint identity contradicts current evidence reference')
        if not set(self.initially_available)<=self.catalogue.model.occurrence_ids(): raise ValueError('Unknown initially available occurrence')
        if self.initially_available and not self.initial_evidence: raise ValueError('Availability needs source evidence')
        return self

class NormalizedConstraint(ContractModel):
    before: RecordReference | None
    after: RecordReference | None
    kind: Literal['mandatory','preference']
    status: Literal['active','conditional','unresolved','inactive']
    phase: RequirementPhase
    predicate: RecordReference | None
    predicate_mode: Literal['required','applicability']
    elapsed_seconds: FiniteNumber | None
    due_action: RecordReference | None
    scope_mode: Literal['global','affected_actions']
    affected_actions: tuple[RecordReference,...]
    sources: tuple[RecordReference,...]
    evidence: tuple[RecordReference,...]
    reasons: tuple[Text,...]

def _derive(request):
    actions={a.as_reference():a for a in request.catalogue.actions}
    refs={r.record_id:r for r in (*request.catalogue.context.dependencies,*request.evidence)}
    rules=list(request.rules); issues=[]
    available=set(request.initially_available) if all(refs.get(r.record_id)==r for r in request.initial_evidence) else set()
    if set(request.initially_available)!=available: issues.append('Initial availability evidence stale/missing')
    introductions={o:[a for a in actions.values() if any(u.occurrence_id==o and u.role in {'introduced','replacement'} for u in a.occurrences)] for o in request.catalogue.model.occurrence_ids()}
    def logical(before,after,reason,status='active'):
        rules.append(ConstraintRule(record_id=request.record_id+':logical:'+str(len(rules)),revision=request.revision,
            before=before,after=after,phase='planning',status=status,evidence=(request.catalogue.as_reference(),),reason=reason))
    for action in actions.values():
        for use in action.occurrences:
            if use.role in {'introduced','replacement'} or use.occurrence_id in available: continue
            candidates=[a for a in introductions[use.occurrence_id] if a.record_id!=action.record_id]
            if len(candidates)==1: logical(candidates[0].as_reference(),action.as_reference(),'Required occurrence before declared use: '+use.occurrence_id)
            else: logical(None,action.as_reference(),'Missing/ambiguous occurrence introduction: '+use.occurrence_id,'unresolved')
        if action.kind in {'inspect','cure'}:
            for jid in action.joint_ids:
                joins=[a for a in actions.values() if a.kind in {'join','tighten'} and jid in a.joint_ids]
                if len(joins)==1: logical(joins[0].as_reference(),action.as_reference(),'Declared joining before inspection/cure: '+jid)
                else: logical(None,action.as_reference(),'Missing/ambiguous joining before inspection/cure: '+jid,'unresolved')
        for dep in action.depends_on:
            prior=next(a for a in actions.values() if a.record_id==dep)
            logical(prior.as_reference(),action.as_reference(),'Catalogue supplied dependency')
    refs[request.catalogue.record_id]=request.catalogue.as_reference()
    output=[]
    for rule in rules:
        status=rule.status; reasons=[rule.reason]
        if rule.before not in actions or rule.after not in actions or rule.due_action is not None and rule.due_action not in actions:
            if not (status=='conditional' and rule.predicate_mode=='applicability'): status='unresolved'
            reasons.append('Unknown/missing/stale action reference')
        if not rule.evidence or any(refs.get(r.record_id)!=r for r in rule.evidence):
            status='unresolved'; reasons.append('Missing/stale source evidence')
        if rule.phase=='unresolved': status='unresolved'; reasons.append('Domain owner has not classified requirement phase')
        if rule.before==rule.after and rule.before is not None: status='unresolved'; reasons.append('Self dependency conflict')
        if rule.predicate is not None and refs.get(rule.predicate.record_id)!=rule.predicate:
            status='unresolved'; reasons.append('Missing/stale predicate evidence')
        if any(a not in actions for a in rule.affected_actions): status='unresolved'; reasons.append('Unknown/stale affected action scope')
        key=(rule.before,rule.after,rule.kind,status,rule.phase,rule.predicate,rule.predicate_mode,rule.elapsed_seconds,rule.due_action,rule.scope_mode,rule.affected_actions)
        existing=next((i for i,c in enumerate(output) if (c.before,c.after,c.kind,c.status,c.phase,c.predicate,c.predicate_mode,c.elapsed_seconds,c.due_action,c.scope_mode,c.affected_actions)==key),None)
        row=NormalizedConstraint(before=rule.before,after=rule.after,kind=rule.kind,status=status,phase=rule.phase,predicate=rule.predicate,
            predicate_mode=rule.predicate_mode,elapsed_seconds=rule.elapsed_seconds,due_action=rule.due_action,scope_mode=rule.scope_mode,affected_actions=rule.affected_actions,
            sources=(rule.as_reference(),),evidence=rule.evidence,reasons=tuple(reasons))
        if existing is None: output.append(row)
        else:
            old=output[existing]
            output[existing]=old.validated_replace(sources=(*old.sources,*row.sources),evidence=tuple(dict.fromkeys((*old.evidence,*row.evidence))),reasons=tuple(dict.fromkeys((*old.reasons,*row.reasons))))
    graph={a.record_id:set() for a in actions.values()}
    for c in output:
        if c.kind=='mandatory' and c.status=='active' and c.phase in {'planning','both'}:
            graph[c.before.record_id].add(c.after.record_id)
            if c.due_action: graph[c.before.record_id].add(c.due_action.record_id)
    cyclic=[]
    for start in sorted(graph):
        pending=list(graph[start]); seen=set()
        while pending:
            node=pending.pop()
            if node==start: cyclic.append(start); break
            if node not in seen: seen.add(node); pending.extend(graph[node])
    if cyclic: issues.append('Mandatory prerequisite cycle: '+', '.join(cyclic))
    issues.extend('Unresolved prerequisite: '+'; '.join(c.reasons) for c in output if c.status=='unresolved')
    return tuple(output),tuple(cyclic),tuple(dict.fromkeys(issues))

class ConstraintResult(VersionedRecord):
    request: ConstraintRequest
    constraints: tuple[NormalizedConstraint,...]
    cycle_action_ids: tuple[Identifier,...]
    issues: tuple[Text,...]
    authority: Literal['logical_ordering_not_execution_approval']='logical_ordering_not_execution_approval'
    @model_validator(mode='after')
    def exact(self):
        if (self.constraints,self.cycle_action_ids,self.issues)!=_derive(self.request): raise ValueError('Altered normalized prerequisites')
        if (self.record_id,self.revision)!=(self.request.record_id+':constraints',self.request.revision): raise ValueError('Constraint result identity mismatch')
        return self

def normalize_constraints(request):
    request=ConstraintRequest.model_validate(request)
    constraints,cycles,issues=_derive(request)
    return ConstraintResult(record_id=request.record_id+':constraints',revision=request.revision,request=request,constraints=constraints,cycle_action_ids=cycles,issues=issues)

def ready_frontier(result,completed=(),predicates=()):
    result=ConstraintResult.model_validate(result)
    actions={a.record_id for a in result.request.catalogue.actions}
    if not set(completed)<=actions: raise ValueError('Unknown completed action')
    # Predicate arguments are exact source references supplied by downstream
    # state evaluation. They never evaluate geometry, support or tool access.
    ready=actions-set(completed)-set(result.cycle_action_ids)
    for c in result.constraints:
        if c.kind=='preference' or c.status=='inactive' or c.phase=='execution': continue
        if c.status=='conditional' and c.predicate_mode=='applicability' and c.predicate not in predicates: continue
        affected={c.after.record_id} if c.after and c.after.record_id in actions else ({a.record_id for a in c.affected_actions if a.record_id in actions} if c.scope_mode=='affected_actions' else set(ready))
        affected.update(a.record_id for a in c.affected_actions if a.record_id in actions)
        if c.due_action and c.due_action.record_id in actions: affected.add(c.due_action.record_id)
        if c.status=='unresolved' or c.status=='conditional' and c.predicate not in predicates or c.before is None or c.before.record_id not in completed:
            ready-=affected
        # Elapsed requirements stay obligations. This frontier does not attest
        # elapsed time; the state owner must require explicit clock evidence.
    return tuple(sorted(ready))

def rules_from_base(handoff):
    from .support_prerequisite_bridge import HandoffResult
    handoff=HandoffResult.model_validate(handoff)
    return tuple(ConstraintRule(record_id=r.record_id+':constraint',revision=r.revision,before=r.before,after=r.after,
        status=r.status,phase=r.phase,predicate=r.candidate if r.status=='conditional' else None,predicate_mode='applicability',scope_mode='affected_actions',affected_actions=r.affected_actions,
        evidence=(*r.evidence,r.as_reference()),reason=r.reason) for r in handoff.requirements)

def rules_from_compilation(plan,compilation):
    from .assembly_action_plan import verified_plan
    from .assembly_loop import CompilerResult
    plan=verified_plan(plan); compilation=CompilerResult.model_validate(compilation)
    if plan.compilation!=compilation.as_reference(): raise ValueError('Compilation/prerequisite catalogue revision differs')
    mapping={m.semantic_key:m.action for m in plan.mappings}; rules=[]
    source=compilation.as_reference()
    def add(before,after,reason,phase='planning'):
        rules.append(ConstraintRule(record_id=source.record_id+':rule:'+str(len(rules)),revision=source.revision,before=mapping.get(before),after=mapping.get(after),
            status='active' if before in mapping and after in mapping else 'unresolved',phase=phase,evidence=(source,),reason=reason))
    selected=compilation.request.selected_scope_ids
    for unit in compilation.request.units.candidates:
        if unit.scope_id not in selected: continue
        sid=unit.scope_id
        for f in compilation.fragments:
            if f.unit_id==sid and f.kind in {'position','insert','join'}: add(f.semantic_key,sid+':finish','Independent internal build before its own finish')
        add(sid+':finish',sid+':transfer','Unit build completion before transfer')
        add(sid+':transfer',sid+':mount','Transferred unit before mounting')
        for child in unit.nested_scope_ids:
            if child in selected: add(child+':finish',sid+':finish','Nested unit completion before parent finish')
        for req in compilation.mappings:
            if req.unit_id!=sid: continue
            if req.role=='completion': add(req.semantic_key,sid+':finish','Owner supplied unit completion requirement',req.phase)
            elif req.role=='receiving_priority':
                before=next((m.semantic_key for m in plan.mappings if m.action==req.requirement),None)
                add(before or 'unmapped-receiving-operation',sid+':mount','Evidence-backed receiving access priority',req.phase)
    return tuple(rules)

def normalize_plan(plan,*,base=None,compilation=None,rules=(),evidence=()):
    from .assembly_action_plan import verified_plan
    plan=verified_plan(plan); supplied=list(rules); refs=list(evidence)
    if compilation:
        supplied.extend(rules_from_compilation(plan,compilation)); refs.append(compilation.as_reference())
    elif plan.compilation:
        supplied.append(ConstraintRule(record_id=plan.record_id+':missing-unit-rules',revision=plan.revision,before=None,after=None,
            status='unresolved',phase='unresolved',scope_mode='affected_actions',affected_actions=tuple(m.action for m in plan.mappings if m.unit_id is not None),
            evidence=(plan.compilation,),reason='Compiled unit readiness mappings missing')); refs.append(plan.compilation)
    if base:
        if base.request.plan!=plan: raise ValueError('Base requirements target another catalogue')
        supplied.extend(rules_from_base(base))
        refs.extend(r for requirement in base.requirements for r in (*requirement.evidence,requirement.candidate,requirement.as_reference()))
    elif plan.selection:
        supplied.append(ConstraintRule(record_id=plan.record_id+':missing-base-rules',revision=plan.revision,before=None,after=None,
            status='unresolved',phase='planning',scope_mode='affected_actions',affected_actions=tuple(a.as_reference() for a in plan.catalogue.actions if a.kind=='group_mount' or a.original_action_kind=='group_mount'),
            evidence=(plan.selection,),reason='Selected base canonical requirement mappings missing')); refs.append(plan.selection)
    refs=tuple(dict.fromkeys(refs))
    return normalize_constraints(ConstraintRequest(record_id=plan.record_id+':prerequisites',revision=plan.revision,catalogue=plan.catalogue,rules=tuple(supplied),
        initially_available=plan.initial_availability,initial_evidence=plan.initial_evidence,evidence=(*refs,*plan.initial_evidence),owner_sha256=owner_stamp()))
