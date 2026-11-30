"""Original context transport into exact-state validators; no physics or approval."""
from hashlib import sha256
import importlib
import json
from typing import Literal
from pydantic import model_validator
from .assembly_contracts import RecordReference, VersionedRecord
from .contract_core import ContractModel, Sha256, Text, unique

MODELS={
    'cad_osha':('osha_safety_bridge','SafetyResult'),
    'handling_context':('handling_fixture_context','HandlingContextResult'),
    'workplace_context':('workplace_context','WorkplaceContextResult'),
    'wi_reviewed_joining':('work_instruction.reviewed_joining_bridge','JoiningHandoff'),
    'joining_tooling':('joining_tooling_requirements','ToolingResult'),
    'wi_independent':('work_instruction.subassembly_planner','SubassemblyResult'),
    'wi_search_bridge':('work_instruction.assembly_sequence_planner','SearchOutcome'),
}


class OriginalSource(ContractModel):
    owner: Literal['cad_osha','handling_context','workplace_context','wi_reviewed_joining','joining_tooling','wi_independent','wi_search_bridge']
    reference: RecordReference
    payload_utf8: Text
    payload_sha256: Sha256
    request_utf8: Text | None = None

    def load(self):
        module,name=MODELS[self.owner]
        model=getattr(importlib.import_module(module),name)
        if self.owner=='wi_independent':
            from .subassembly_planner import verified_result
            return verified_result(json.loads(self.payload_utf8))
        result=model.model_validate_json(self.payload_utf8)
        if self.owner=='wi_search_bridge':
            module=importlib.import_module(module)
            from .assembly_state import owner_stamp
            if result.snapshot.owner_sha256!=module.owner_stamp() or result.snapshot.state_owner_sha256!=owner_stamp():
                raise ValueError('Stale search/state feedback implementation')
        return result

    @model_validator(mode='after')
    def exact(self):
        def distinct(pairs):
            result={}
            for key,value in pairs:
                if key in result:raise ValueError('Duplicate context payload key')
                result[key]=value
            return result
        json.loads(self.payload_utf8,object_pairs_hook=distinct,
            parse_constant=lambda value:(_ for _ in ()).throw(ValueError('Nonfinite context payload')))
        if sha256(self.payload_utf8.encode()).hexdigest()!=self.payload_sha256:
            raise ValueError('Changed original context payload bytes')
        result=self.load()
        if self.owner=='wi_search_bridge':
            from .cad_sequence_bridge import SearchInput
            from .assembly_sequence_planner import model_key
            if self.request_utf8 is None:raise ValueError('Search feedback requires its original native request')
            request=SearchInput.model_validate_json(self.request_utf8)
            if result.request!=request.as_reference() or result.snapshot.model_sha256!=model_key(request):
                raise ValueError('Search feedback differs from original request')
        elif self.request_utf8 is not None:raise ValueError('Unexpected separate context request')
        if result.as_reference()!=self.reference:
            raise ValueError('Original context reference differs from its payload')
        return self


def capture(owner,result,request=None):
    body=result.model_dump_json()
    return OriginalSource(owner=owner,reference=result.as_reference(),payload_utf8=body,
                          payload_sha256=sha256(body.encode()).hexdigest(),request_utf8=request.model_dump_json() if request is not None else None)


def context_of(source):
    result=source.load()
    if source.owner=='wi_independent':return result.request.joining.request.context
    if source.owner=='wi_search_bridge':
        from .cad_sequence_bridge import SearchInput
        return SearchInput.model_validate_json(source.request_utf8).journal.accepted.context
    return result.request.context


def assert_context(source,context):
    from .assembly_interfaces import _same_context_inputs
    _same_context_inputs(context_of(source),context)


def source_findings(request):
    """Read original owner judgments and exact scope; never substitute a receipt."""
    findings=[]
    env=request.environment;plan=request.journal.plan
    action=next(a for a in plan.catalogue.actions if a.as_reference()==env.action)
    for original in request.source_context:
        assert_context(original,request.journal.accepted.context)
        result=original.load();owner=original.owner
        if original.reference not in request.dependencies:
            raise ValueError('Context source is not bound to current validation dependencies')
        if owner=='cad_osha':
            op=result.request.selected_operation()
            if (result.request.catalogue is None or result.request.catalogue.as_reference()!=plan.catalogue.as_reference()
                    or result.request.state is None or result.request.state.as_reference()!=env.before_state
                    or op is None or op.action is None or op.action.target_id!=action.record_id
                    or op.action.owner!=plan.catalogue.as_reference()):
                findings.append('Safety control evidence lacks this exact action/catalogue/state scope')
            findings.extend('Safety: '+i.message for i in result.issues if i.planning_blocker)
            for control in result.controls:
                r=control.requirement
                if r.applicability!='not_applicable' and r.required_for!='execution' and control.evidence_state!='verified':
                    findings.append('Unverified planning safety control: '+r.requirement_id)
                if r.required_for!='execution' and r.due_action_id is not None and r.due_action_id!=action.record_id:
                    findings.append('Safety control due action differs from validation action: '+r.requirement_id)
        elif owner=='handling_context':
            task=result.request.task
            if (task.before_state is None or task.before_state.as_reference()!=env.before_state
                    or task.after_state is not None and task.after_state.as_reference()!=env.proposed_state
                    or task.scope.task is None or task.scope.task.target_id!=action.record_id
                    or task.scope.task.owner!=plan.catalogue.as_reference()):
                findings.append('Handling context lacks this exact action/before/proposed state')
            findings.extend('Handling: '+i.message for i in result.issues)
            used={u.device for u in result.request.uses}|{r for u in result.request.uses for r in u.adapters}
            for d in result.request.devices:
                if d.as_reference() not in used:continue
                if not d.geometry:findings.append('Handling device geometry missing: '+d.record_id)
                for geometry in d.geometry:
                    if not any(o.source==d.as_reference() and o.geometry==geometry and o.disposition=='included'
                               and o.category in {'handling','fixture','tool_attachment'} for o in env.objects):
                        findings.append('Handling device pose/geometry not mapped into manifest: '+d.record_id)
                findings.extend('Handling device restriction: '+v for v in (*d.restrictions,*d.gaps))
        elif owner=='workplace_context':
            scope=result.request.scope
            if scope.task and (scope.task.owner!=plan.catalogue.as_reference() or scope.task.target_id!=action.record_id):
                findings.append('Workplace context targets another canonical action')
            findings.extend('Workplace: '+i.message for i in result.issues if i.blocking)
            for record in result.request.records:
                details=record.details
                if details.kind!='geometry':continue
                objects=[o for o in env.objects if o.source==record.as_reference()]
                if not objects or any(o.geometry!=details.geometry for o in objects):
                    findings.append('Workplace geometry lacks exact source/pose mapping: '+record.record_id)
                if details.availability!='available' or any(o.disposition!='included' for o in objects):
                    findings.append('Workplace geometry excluded/unavailable: '+record.record_id)
                findings.extend('Workplace restriction: '+v for v in details.restrictions)
        elif owner=='wi_reviewed_joining':
            if result.validation.as_reference()!=plan.joining_validation:
                raise ValueError('Joining context differs from the canonical plan validation')
            for joint in result.joints:
                if joint.joint_id in action.joint_ids:
                    findings.extend('Joining: '+v for v in joint.unresolved)
        elif owner=='joining_tooling' and action.tools:
            from joining_tooling_requirements import tooling_handoff
            package=tooling_handoff(result,result.request,'Joining specification validator')
            if package.as_reference() not in action.tools:
                raise ValueError('Tooling source differs from the canonical action package')
            if request.tool_selection is None:findings.append('Ranked tools require an explicit physical selection')
            inventory={d.as_reference() for c in result.request.combinations for d in (c.tool,*c.adapters)}
            if any(d.as_reference() not in inventory for d in request.selected_devices):
                raise ValueError('Selected device is outside original tooling inventory')
            for job in result.jobs:
                original_job=next(j for j in result.request.jobs if j.as_reference()==job.job)
                if original_job.joint_id not in action.joint_ids:continue
                findings.extend('Tooling: '+v for v in job.selection_conflicts)
                if job.reviewed_selection is None:findings.append('Suggested tooling is not a reviewed selection')
                else:
                    chosen=next(c for c in result.request.combinations if c.as_reference()==job.reviewed_selection.combination)
                    if not {d.as_reference() for d in (chosen.tool,*chosen.adapters)}<=set(d.as_reference() for d in request.selected_devices):
                        findings.append('Physical tool selection differs from reviewed combination')
        elif owner=='wi_independent' and action.group_ids:
            for gid in action.group_ids:
                candidate=next((c for c in result.candidates if c.scope_id==gid),None)
                if candidate is None:findings.append('Unit is absent from current independent candidates: '+gid)
                else:
                    group=next((g for g in request.journal.accepted.groups if g.group_id==gid),None)
                    if group is None:
                        findings.append('Independent unit is absent from current state: '+gid)
                        continue
                    members=set(group.occurrence_ids)
                    if members!=set(candidate.members):raise ValueError('Independent unit membership differs from state')
    return tuple(dict.fromkeys(findings))


def bind_sources(request,sources):
    """Bind originals before specialist requests are constructed for the proposal."""
    unique((s.owner for s in sources),'context source owners')
    refs={r.record_id:r for r in request.dependencies}
    for s in sources:
        assert_context(s,request.journal.accepted.context)
        if s.reference.record_id in refs and refs[s.reference.record_id]!=s.reference:
            raise ValueError('Stale validation context dependency')
        refs[s.reference.record_id]=s.reference
    from .state_execution_checks import EnvironmentObject
    objects=list(request.environment.objects)
    for source in sources:
        native=source.load();records=[]
        if source.owner=='workplace_context':
            records=[(r.as_reference(),r.details.geometry,'workstation',r.details.availability=='excluded')
                     for r in native.request.records if r.details.kind=='geometry']
        elif source.owner=='handling_context':
            used={u.device for u in native.request.uses}|{r for u in native.request.uses for r in u.adapters}
            records=[(d.as_reference(),g,'fixture' if d.kind=='fixture' else 'handling',False)
                     for d in native.request.devices if d.as_reference() in used for g in (d.geometry or (None,))]
        for ref,geometry,category,excluded in records:
            if any(o.source==ref and o.geometry==geometry for o in objects):continue
            objects.append(EnvironmentObject(record_id='context-object:'+ref.record_id+':'+str(len(objects)),revision=ref.revision,
                object_id='context-object:'+ref.record_id+':'+str(len(objects)),category=category,source=ref,
                disposition='excluded' if excluded else 'unavailable',geometry=geometry,placement=None,
                reason='Original source has no supplied exact world placement; no pose inferred',evidence=(source.reference,ref)))
    environment=request.environment.validated_replace(objects=tuple(objects))
    return request.validated_replace(source_context=tuple(sources),dependencies=tuple(refs.values()),environment=environment)


def obligations(request):
    result=[]
    for source in request.source_context:
        if source.owner=='cad_osha':
            native=source.load()
            result.extend(RecordReference(record_id=c.requirement.requirement_id,revision=c.requirement.revision,
                record_sha256=c.requirement.fingerprint()) for c in native.controls if c.requirement.required_for in {'execution','both'})
    return tuple(dict.fromkeys(result))


def support_findings(request):
    findings=[]
    for source in request.execution.source_context:
        if source.owner!='handling_context':continue
        handling=source.load()
        for phase in request.phases:
            if handling.request.task.load.as_reference() not in phase.mass_com_evidence:
                findings.append('Support phase lacks original handling load/mass evidence: '+phase.phase_id)
            required={u.as_reference() for u in handling.request.uses}
            if not required<=set(phase.load_transfer_evidence):
                findings.append('Support phase lacks original device arrangement/load-path evidence: '+phase.phase_id)
    return tuple(findings)
