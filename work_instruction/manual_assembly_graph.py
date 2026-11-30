"""Program 32: manual graph structure and canonical identity owner, no physics."""
from __future__ import annotations
from collections import OrderedDict
from hashlib import sha256
from pathlib import Path
from threading import RLock
from typing import Literal
from pydantic import model_validator
from .assembly_contracts import (ActionCatalogue, AssemblyGroup, AssemblyModel,
    ContractContext, SourceBinding, VersionedRecord, _dag)
from .contract_core import ContractModel, Sha256, Text, canonical_json_bytes
from .manual_assembly_service import WorksheetSnapshot, ManualOwnerBinding, ManualOwnerReport, _issue
from . import manual_assembly_worksheet as worksheet

OWNER_ID = 'wi_manual_graph'
_RESULTS = OrderedDict()
_REPORTS = OrderedDict()
_LOCK = RLock()


def owner_stamp():
    return sha256(Path(__file__).read_bytes()+Path(worksheet.__file__).read_bytes()).hexdigest()


def _key(value):
    return sha256(canonical_json_bytes(value.model_dump(mode='json') if hasattr(value, 'model_dump') else value)).hexdigest()


class GraphRequest(VersionedRecord):
    snapshot: WorksheetSnapshot
    context: ContractContext
    owner_sha256: Sha256

    @model_validator(mode='after')
    def exact(self):
        if self.owner_sha256 != owner_stamp(): raise ValueError('Stale manual graph owner')
        if (self.context.assembly_id, self.context.assembly_revision) != (self.snapshot.assembly_id, self.snapshot.assembly_revision):
            raise ValueError('Graph context belongs to another assembly revision')
        if self.snapshot.as_reference() not in self.context.dependencies:
            raise ValueError('Graph context must bind the exact worksheet snapshot')
        bindings = {s.source_id:s for s in self.context.sources}
        for s in self.snapshot.inputs.sources:
            if s.availability == 'available' and bindings.get(s.source_id) != SourceBinding(source_id=s.source_id, revision=s.revision, content_sha256=s.content_sha256):
                raise ValueError('Graph context changed source provenance')
        return self


class GraphIssue(ContractModel):
    code: Text
    location: Text
    message: Text
    severity: Literal['invalid', 'incomplete']


class GraphResult(VersionedRecord):
    request: GraphRequest
    document: worksheet.WorksheetDocument | None
    catalogue: ActionCatalogue | None
    status: Literal['valid', 'incomplete', 'invalid']
    issues: tuple[GraphIssue, ...]
    physical_validation: Literal['unassessed'] = 'unassessed'
    authored_order: Literal['not_verified_feasible'] = 'not_verified_feasible'
    release_authorized: Literal[False] = False


def validate_graph(request):
    request = GraphRequest.model_validate(request)
    issues = []; doc = None; catalogue = None
    def issue(code, location, message, severity='invalid'):
        issues.append(GraphIssue(code=code,location=location,message=str(message),severity=severity))
    def distinct(values, location):
        items = list(values)
        if len(items) != len(set(items)): issue('duplicate_identity', location, 'Duplicate identities are not distinct physical objects')
    try: doc = worksheet.document(request.snapshot)
    except ValueError as error: issue('document_schema', 'document', error)
    if doc is not None:
        distinct((b.box_id for b in doc.boxes),'boxes')
        distinct((l.link_id for l in doc.links),'links')
        distinct(((l.kind,l.source_box,l.target_box) for l in doc.links),'links.endpoints')
        distinct(doc.scope_occurrence_ids, 'scope_occurrence_ids')
        boxes = {b.box_id:b for b in doc.boxes}
        occurrences = {o.occurrence_id for o in (*request.snapshot.inputs.occurrences,*doc.authored_occurrences)}
        if not doc.scope_description or not doc.scope_occurrence_ids:
            issue('missing_scope','scope','Declare the authored scope and its occurrence IDs','incomplete')
        if not set(doc.scope_occurrence_ids) <= occurrences:
            issue('unknown_scope','scope_occurrence_ids','Scope references unknown source occurrences')
        part_ids=[]; group_ids=[]; actions=[]
        for b in doc.boxes:
            if b.kind == 'part':
                if b.action is not None or b.group_id is not None: issue('box_role',b.box_id,'Part box cannot own an operation or group')
                if b.occurrence_id is None: issue('missing_occurrence',b.box_id,'Choose a source occurrence','incomplete')
                elif b.occurrence_id not in occurrences: issue('unknown_occurrence',b.box_id,'Source occurrence does not exist')
                else: part_ids.append(b.occurrence_id)
            elif b.kind == 'subassembly':
                if b.action is not None or b.occurrence_id is not None: issue('box_role',b.box_id,'Subassembly box cannot replace a physical occurrence or operation')
                if b.group_id is None: issue('missing_group',b.box_id,'Declare a canonical group ID','incomplete')
                else: group_ids.append(b.group_id)
            else:
                if b.occurrence_id is not None or b.group_id is not None: issue('box_role',b.box_id,'Operation members belong in its canonical action')
                if b.action is None: issue('missing_operation',b.box_id,'Operation details are incomplete','incomplete')
                else:
                    actions.append(b.action)
                    if b.action.provenance != 'authored': issue('authorship',b.box_id,'Manual operations must preserve authored provenance')
                    if not {o.occurrence_id for o in b.action.occurrences} <= set(doc.scope_occurrence_ids):
                        issue('out_of_scope_action',b.box_id,'Operation uses occurrences outside the declared worksheet scope')
                    joint_members={o for joint in doc.joints if joint.joint_id in b.action.joint_ids for o in joint.occurrence_ids}
                    if not joint_members <= set(doc.scope_occurrence_ids):
                        issue('out_of_scope_joint',b.box_id,'Operation references joint members outside the declared worksheet scope')
        distinct(part_ids,'part occurrences'); distinct(group_ids,'group IDs'); distinct((a.record_id for a in actions),'action IDs')
        if set(part_ids) != set(doc.scope_occurrence_ids): issue('scope_allocation','boxes','Part boxes must represent exactly the declared scope','incomplete')
        if not actions: issue('missing_operations','boxes','No complete authored operations','incomplete')
        parents={}; children={b.box_id:[] for b in doc.boxes}; prerequisites={b.box_id:[] for b in doc.boxes if b.kind=='operation'}
        for link in doc.links:
            source,target=boxes.get(link.source_box),boxes.get(link.target_box)
            if source is None or target is None: issue('dangling_link',link.link_id,'Link endpoint is missing'); continue
            if source.box_id == target.box_id: issue('self_link',link.link_id,'A box cannot depend on or contain itself'); continue
            if link.kind == 'membership':
                if source.kind not in {'part','subassembly'} or target.kind != 'subassembly': issue('port_kind',link.link_id,'Membership requires part/subassembly output and subassembly input'); continue
                if source.box_id in parents: issue('multiple_parents',source.box_id,'A box cannot be allocated to two direct parents')
                parents[source.box_id]=target.box_id; children[target.box_id].append(source.box_id)
            else:
                if source.kind != 'operation' or target.kind != 'operation': issue('port_kind',link.link_id,'Prerequisites connect operations'); continue
                prerequisites[target.box_id].append(source.box_id)
        for adjacency,name in (({b:tuple(children[b]) for b in children},'Membership'),(prerequisites,'Prerequisites')):
            try: _dag(adjacency,name)
            except ValueError as error: issue('cycle',name,error)
        for box_id, sources in prerequisites.items():
            action=boxes[box_id].action
            if action is not None and all(boxes[s].action is not None for s in sources):
                expected={boxes[s].action.record_id for s in sources}
                if set(action.depends_on) != expected: issue('dependency_mismatch',box_id,'Explicit prerequisite links and canonical action depends_on disagree')
        if not any(i.severity=='invalid' for i in issues):
            def members(box_id):
                b=boxes[box_id]
                if b.kind=='part': return [b.occurrence_id] if b.occurrence_id else []
                return [o for child in children[box_id] for o in members(child)]
            groups=[]
            for b in doc.boxes:
                if b.kind=='subassembly' and b.group_id:
                    ids=members(b.box_id)
                    if not ids: issue('empty_group',b.box_id,'Subassembly has no source members','incomplete')
                    elif len(ids)!=len(set(ids)): issue('duplicate_group_member',b.box_id,'Nested membership double-allocates a physical occurrence')
                    else: groups.append(AssemblyGroup(group_id=b.group_id,occurrence_ids=tuple(ids),rigidity='unresolved',evidence=tuple(e for l in doc.links if l.target_box==b.box_id for e in l.evidence)))
            try:
                model=AssemblyModel(record_id=request.snapshot.record_id+':model',revision=request.snapshot.fingerprint(),context=request.context,
                    inputs=request.snapshot.inputs,frames=doc.frames,authored_occurrences=doc.authored_occurrences,groups=tuple(groups),joints=doc.joints)
                if actions:
                    catalogue=ActionCatalogue(record_id=request.snapshot.record_id+':catalogue',revision=request.snapshot.fingerprint(),
                        context=request.context,model=model,actions=tuple(actions))
            except ValueError as error: issue('canonical_reference','catalogue',error)
    status='invalid' if any(i.severity=='invalid' for i in issues) else 'incomplete' if issues else 'valid'
    if status != 'valid': catalogue=None
    result=GraphResult(record_id=request.record_id+':result',revision=request.fingerprint(),request=request,document=doc,catalogue=catalogue,status=status,issues=tuple(issues))
    with _LOCK:
        _RESULTS[_key(result)]=result
        while len(_RESULTS)>128: _RESULTS.popitem(last=False)
    return result


def verified_graph(value):
    with _LOCK: result=_RESULTS.get(_key(value))
    if result is None or result.request.owner_sha256 != owner_stamp():
        raise ValueError('Altered graph result or cold cache; explicitly reload with the graph owner')
    return result


def reload_graph(serialized,current_request):
    saved=GraphResult.model_validate_json(serialized)
    if saved.request != current_request or saved != validate_graph(current_request): raise ValueError('Changed worksheet or altered saved graph result')
    return verified_graph(saved)


def invoke(call):
    if call.owner_id != OWNER_ID or call.implementation_revision != owner_stamp(): raise ValueError('Wrong graph owner binding')
    if call.bom is not None:
        supplied=call.bom.source
        source=next((s for s in call.snapshot.inputs.sources if s.source_id==supplied.source_id),None)
        rows=tuple(r for r in call.snapshot.inputs.bom_rows if r.source_id==supplied.source_id)
        if (source is None or (source.source_id,source.revision,source.content_sha256)!=(supplied.source_id,supplied.revision,supplied.content_sha256)
                or rows!=call.bom.rows):
            return ManualOwnerReport(record_id=call.record_id+':report',revision=call.fingerprint(),owner_id=OWNER_ID,call=call.as_reference(),
                context=call.context,snapshot=call.snapshot.as_reference(),status='invalid',
                issues=(_issue('prepared_bom_conflict','Prepared BOM source/rows differ from the worksheet registry; reconcile with the source owner before compilation',OWNER_ID),))
    # An edited snapshot differs from the service request's original dependency.
    context=call.context.validated_replace(dependencies=tuple(r for r in call.context.dependencies if r.record_id!=call.snapshot.record_id)+(call.snapshot.as_reference(),))
    result=validate_graph(GraphRequest(record_id=call.record_id+':graph',revision='1',snapshot=call.snapshot,context=context,owner_sha256=owner_stamp()))
    report=ManualOwnerReport(record_id=call.record_id+':report',revision=result.fingerprint(),owner_id=OWNER_ID,call=call.as_reference(),
        context=call.context,snapshot=call.snapshot.as_reference(),status=result.status,
        issues=tuple(_issue(i.code,i.location+': '+i.message,OWNER_ID) for i in result.issues))
    with _LOCK:
        _REPORTS[report.as_reference()]=result
        while len(_REPORTS)>128: _REPORTS.popitem(last=False)
    return report


def result_for_report(reference):
    with _LOCK: result=_REPORTS.get(reference)
    if result is None: raise ValueError('Structural report unavailable; explicitly validate this snapshot with its owner')
    return verified_graph(result)


def binding():
    return ManualOwnerBinding(owner_stamp(),invoke)
