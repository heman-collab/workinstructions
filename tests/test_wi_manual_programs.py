"""Manual worksheet ownership and authored recipe invariants; no CAD solver."""
import json
import pytest
from work_instruction import manual_assembly_worksheet as worksheet, manual_assembly_graph as graph
from work_instruction import manual_assembly_service as service
from work_instruction.assembly_contracts import (AssemblyAction, AuthoredOccurrence, BomQuantity, BomRow,
    ContractContext, InputSnapshot, InstructionStep, OccurrenceUse, SourceBinding, SourceRecord, StepActionUse, VersionedRecord)
from work_instruction.contract_core import canonical_json_bytes


def ref(key): return VersionedRecord(record_id=key,revision='1').as_reference()


def snapshot():
    sources=(SourceRecord(source_id='manual-source',revision='1',kind='manual_worksheet',declared_format='authored registry',location='synthetic:manual',availability='available',content_sha256='1'*64),
        SourceRecord(source_id='bom',revision='1',kind='bom',declared_format='synthetic',location='synthetic:bom',availability='available',content_sha256='2'*64))
    rows=tuple(BomRow(row_id=key+'-row',source_id='bom',source_row_id=str(i+1),part_id=key,quantity=BomQuantity(value=1.,unit='each',basis='per_assembly')) for i,key in enumerate(('bracket','bolt')))
    inputs=InputSnapshot(sources=sources,bom_rows=rows)
    occurrences=tuple(AuthoredOccurrence(occurrence_id=key+'-1',definition_id=key,source_id='manual-source',bom_row_id=key+'-row') for key in ('bracket','bolt'))
    place=AssemblyAction(record_id='place',revision='1',kind='position',occurrences=(OccurrenceUse(occurrence_id='bracket-1',role='introduced'),),method='Place in authored target',authored_by='engineer',provenance='authored',evidence=(ref('authored-place'),))
    fasten=AssemblyAction(record_id='fasten',revision='1',kind='fasten',occurrences=(OccurrenceUse(occurrence_id='bolt-1',role='introduced'),OccurrenceUse(occurrence_id='bracket-1',role='reference')),depends_on=('place',),method='Authored fastening method',tools=(ref('tool'),),authored_by='engineer',provenance='authored',evidence=(ref('authored-fasten'),))
    boxes=(worksheet.WorksheetBox(box_id='bracket',kind='part',label='Bracket',occurrence_id='bracket-1'),worksheet.WorksheetBox(box_id='bolt',kind='part',label='Bolt',occurrence_id='bolt-1',x=240.),
        worksheet.WorksheetBox(box_id='assembly',kind='subassembly',label='Assembly',group_id='unit',y=200.),
        worksheet.WorksheetBox(box_id='op-place',kind='operation',label='Place bracket',action=place,x=480.),worksheet.WorksheetBox(box_id='op-fasten',kind='operation',label='Fasten',action=fasten,x=720.))
    links=(worksheet.WorksheetLink(link_id='member-1',kind='membership',source_box='bracket',target_box='assembly'),worksheet.WorksheetLink(link_id='member-2',kind='membership',source_box='bolt',target_box='assembly'),worksheet.WorksheetLink(link_id='before',kind='prerequisite',source_box='op-place',target_box='op-fasten'))
    steps=tuple(InstructionStep(step_id='step-'+a.record_id,title=a.kind,text=a.method,wording_provenance='authored',actions=(StepActionUse(action_id=a.record_id,segment=1),)) for a in (place,fasten))
    from work_instruction.cad_instruction_output import CATEGORIES, ContentDeclaration
    declarations=tuple(ContentDeclaration(record_id=a.record_id+':'+c,revision='1',action=a.as_reference(),category=c,
        disposition='supplied' if c=='method' or c=='tools' and a.tools else 'not_required',text='Synthetic authored '+c+' scope',evidence=(ref('declaration-source'),),author='engineer') for a in (place,fasten) for c in CATEGORIES)
    doc=worksheet.WorksheetDocument(boxes=boxes,links=links,authored_occurrences=occurrences,steps=steps,declarations=declarations,scope_occurrence_ids=('bracket-1','bolt-1'),scope_description='Synthetic two-part demonstration only')
    return service.WorksheetSnapshot(record_id='worksheet',revision='1',assembly_id='example',assembly_revision='1',inputs=inputs,graph_schema=worksheet.SCHEMA,graph_json=canonical_json_bytes(doc.model_dump(mode='json')).decode(),authored_by='engineer')


def edited(snap,**changes):
    doc=worksheet.document(snap).validated_replace(**changes)
    return snap.validated_replace(revision='2',graph_json=canonical_json_bytes(doc.model_dump(mode='json')).decode())


def request(snap=None):
    snap=snap or snapshot()
    context=ContractContext(assembly_id=snap.assembly_id,assembly_revision=snap.assembly_revision,request=ref('manual-call'),settings=(),
        sources=tuple(SourceBinding(source_id=s.source_id,revision=s.revision,content_sha256=s.content_sha256) for s in snap.inputs.sources),dependencies=(snap.as_reference(),))
    return graph.GraphRequest(record_id='graph-request',revision='1',snapshot=snap,context=context,owner_sha256=graph.owner_stamp())


def test_editor_import_preserves_registry_lineage_and_layout_is_not_order():
    snap=snapshot(); doc=worksheet.document(snap)
    moved=doc.validated_replace(boxes=tuple(b.validated_replace(x=900.-i*100.,y=40.) for i,b in enumerate(doc.boxes)))
    value=worksheet.import_draft(worksheet.EditorDraft(base_snapshot=snap,document=moved,author='editor-2',new_revision='2'))
    assert value.inputs==snap.inputs and value.previous_snapshot==snap.as_reference()
    assert value.authored_by=='editor-2' and value.edit_request is not None
    assert worksheet.document(value).steps==doc.steps
    assert worksheet.document(value).links==doc.links
    assert worksheet.document(value).physical_validation=='unassessed' and not value.release_authorized
    assert service.WorksheetSnapshot.model_validate_json(value.model_dump_json())==value


def test_editor_draft_missing_details_survive_and_revision_is_required():
    snap=snapshot(); doc=worksheet.document(snap)
    incomplete=doc.validated_replace(boxes=(*doc.boxes,worksheet.WorksheetBox(box_id='new',kind='operation',label='Unfinished')))
    value=worksheet.import_draft(worksheet.EditorDraft(base_snapshot=snap,document=incomplete,author='editor',new_revision='2'))
    assert worksheet.document(value).boxes[-1].action is None
    with pytest.raises(ValueError,match='new worksheet revision'):
        worksheet.EditorDraft(base_snapshot=snap,document=doc,author='editor',new_revision='1')
    with pytest.raises(ValueError): doc.validated_replace(physical_validation='passed')


def test_new_worksheet_imports_only_supplied_occurrences_without_inventing_bom_geometry():
    snap=snapshot();doc=worksheet.document(snap)
    bare=worksheet.new_worksheet(snap.inputs,assembly_id='example',assembly_revision='1',worksheet_id='imported',revision='1',author='editor')
    assert worksheet.document(bare).boxes==() and bare.inputs==snap.inputs
    supplied=worksheet.new_worksheet(snap.inputs,assembly_id='example',assembly_revision='1',worksheet_id='imported',revision='1',author='editor',authored_occurrences=doc.authored_occurrences)
    assert len(worksheet.document(supplied).boxes)==2 and worksheet.document(supplied).scope_description is None
    assert graph.validate_graph(request(supplied)).status=='incomplete'


def test_graph_preserves_canonical_actions_and_nested_membership():
    req=request(); result=graph.validate_graph(req)
    assert result.status=='valid',result.issues
    assert result.catalogue.model.groups[0].occurrence_ids==('bracket-1','bolt-1')
    assert result.catalogue.model.groups[0].rigidity=='unresolved'
    assert result.catalogue.actions==tuple(b.action for b in result.document.boxes if b.action)
    assert result.physical_validation=='unassessed' and result.authored_order=='not_verified_feasible'
    assert graph.verified_graph(result.model_dump(mode='json'))==result


@pytest.mark.parametrize('kind',['duplicate','dangling','cycle','ports','ownership','dependency','unknown'])
def test_graph_rejects_reproduced_identity_and_dependency_defects(kind):
    snap=snapshot();doc=worksheet.document(snap);boxes=list(doc.boxes);links=list(doc.links)
    if kind=='duplicate': boxes.append(boxes[0].validated_replace(box_id='copy'))
    if kind=='dangling': links.append(worksheet.WorksheetLink(link_id='bad',kind='membership',source_box='gone',target_box='assembly'))
    if kind=='cycle':
        boxes.append(worksheet.WorksheetBox(box_id='outer',kind='subassembly',label='Outer',group_id='outer'))
        links.extend((worksheet.WorksheetLink(link_id='up',kind='membership',source_box='assembly',target_box='outer'),worksheet.WorksheetLink(link_id='down',kind='membership',source_box='outer',target_box='assembly')))
    if kind=='ports': links.append(worksheet.WorksheetLink(link_id='bad',kind='membership',source_box='op-place',target_box='assembly'))
    if kind=='ownership':
        boxes.append(worksheet.WorksheetBox(box_id='other',kind='subassembly',label='Other',group_id='other'))
        links.append(worksheet.WorksheetLink(link_id='bad',kind='membership',source_box='bracket',target_box='other'))
    if kind=='dependency': links=[]
    if kind=='unknown': boxes[0]=boxes[0].validated_replace(occurrence_id='unknown')
    result=graph.validate_graph(request(edited(snap,boxes=tuple(boxes),links=tuple(links))))
    assert result.status=='invalid' and result.catalogue is None and result.issues


def test_incomplete_graph_preserved_and_service_reuses_real_owner():
    snap=snapshot(); doc=worksheet.document(snap)
    incomplete=edited(snap,boxes=(*doc.boxes,worksheet.WorksheetBox(box_id='pending',kind='operation',label='Pending')))
    result=graph.validate_graph(request(incomplete));assert result.status=='incomplete' and result.document.boxes[-1].action is None
    req=service.ManualRequest(record_id='validate',revision='1',snapshot=snap,expected_snapshot=snap.as_reference(),operation='validate')
    out=service.execute(req,services=service.ManualServices(graph=graph.binding()))
    assert out.outcome=='succeeded' and out.validation_scope=='unassessed'
    edit=service.ManualRequest(record_id='edit',revision='1',snapshot=snap,expected_snapshot=snap.as_reference(),operation='edit',
        edits=(service.WorksheetEdit(operation='replace',path=('boxes',0,'x'),value_json='100'),),new_revision='2',authored_by='editor')
    out=service.execute(edit,services=service.ManualServices(graph=graph.binding()))
    assert out.edit_accepted and out.snapshot.previous_snapshot==snap.as_reference()


def test_stale_or_tampered_graph_requires_owner_reload(monkeypatch):
    req=request();result=graph.validate_graph(req);data=result.model_dump(mode='json');data['status']='incomplete'
    with pytest.raises(ValueError,match='Altered'):graph.verified_graph(data)
    graph._RESULTS.clear()
    with pytest.raises(ValueError,match='cold cache'):graph.verified_graph(result)
    assert graph.reload_graph(result.model_dump_json(),req)==result
    with pytest.raises(ValueError,match='exact worksheet'):
        req.validated_replace(snapshot=req.snapshot.validated_replace(revision='new'))


def conversion(snap=None):
    from work_instruction import manual_assembly_adapter as adapter
    checked=graph.validate_graph(request(snap))
    return adapter.convert_recipe(adapter.ManualRecipeRequest(record_id='manual-recipe',revision='1',graph=checked,owner_sha256=adapter.owner_stamp()))


def test_manual_conversion_preserves_actions_quantities_authorship_and_service_handoff(monkeypatch):
    from work_instruction import manual_assembly_adapter as adapter
    result=conversion();assert result.status=='ready_for_rendering',result.blockers
    assert result.handoff.recipe.actions==result.request.graph.catalogue.actions
    assert result.handoff.recipe.origin_record==result.request.graph.request.snapshot.as_reference()
    assert result.handoff.recipe.physical_scope=='unassessed' and result.handoff.coverage is None
    assert result.produced_profile=='authored_manual_draft' and not result.release_authorized
    monkeypatch.setattr(graph,'validate_graph',lambda *a,**kw:pytest.fail('Downstream graph replay'))
    assert adapter.convert_recipe(result.request)==result
    assert adapter.verified_recipe(result)==result


def test_service_compiles_with_explicit_real_owner_bindings():
    from work_instruction import manual_assembly_adapter as adapter
    snap=snapshot();req=service.ManualRequest(record_id='compile',revision='1',operation='compile',snapshot=snap,expected_snapshot=snap.as_reference())
    result=service.execute(req,services=adapter.services())
    assert result.outcome=='succeeded',result.issues
    assert len(result.reports)==2 and result.recipe.recipe.origin_record==snap.as_reference()
    assert result.validation_scope=='unassessed'


@pytest.mark.parametrize('defect',['omission','reorder','double-consume','missing-content','stale-content','contradiction','missing-steps','unknown-step'])
def test_manual_recipe_rejects_consistency_gaps(defect):
    snap=snapshot();doc=worksheet.document(snap);changes={}
    if defect=='omission': changes['steps']=doc.steps[:-1]
    if defect=='reorder': changes['steps']=tuple(reversed(doc.steps))
    if defect=='double-consume':
        box=doc.boxes[-1];a=box.action.validated_replace(occurrences=tuple(o.validated_replace(role='introduced') for o in box.action.occurrences))
        changes['boxes']=(*doc.boxes[:-1],box.validated_replace(action=a))
        changes['declarations']=tuple(d.validated_replace(action=a.as_reference()) if d.action.record_id==a.record_id else d for d in doc.declarations)
    if defect=='missing-content': changes['declarations']=doc.declarations[1:]
    if defect=='stale-content': changes['declarations']=(doc.declarations[0].validated_replace(action=ref('old-action')),*doc.declarations[1:])
    if defect=='contradiction': changes['declarations']=(doc.declarations[0].validated_replace(disposition='not_required'),*doc.declarations[1:])
    if defect=='missing-steps': changes['steps']=()
    if defect=='unknown-step': changes['steps']=(doc.steps[0].validated_replace(actions=(StepActionUse(action_id='unknown',segment=1),)),*doc.steps[1:])
    result=conversion(edited(snap,**changes))
    assert result.status=='blocked' and result.handoff is None and result.produced_profile=='diagnostic'


def test_manual_split_mapping_and_shared_renderer_preserve_known_gaps():
    from work_instruction import generate as renderer, cad_instruction_illustrations as illustrations
    from work_instruction.assembly_contracts import IllustrationManifest
    snap=snapshot();doc=worksheet.document(snap)
    first=doc.steps[0];continued=first.validated_replace(step_id='place-continuation',actions=(StepActionUse(action_id='place',segment=2),))
    result=conversion(edited(snap,steps=(first,continued,*doc.steps[1:]),notes='Fixture access still unassessed'))
    assert result.status=='ready_for_rendering',result.blockers
    assert result.handoff.recipe.action_to_steps[0].step_ids==(first.step_id,'place-continuation')
    recipe=result.handoff.recipe
    manifest=IllustrationManifest(record_id='manual-manifest',revision='1',context=recipe.context,recipe=recipe.as_reference(),requests=(),assets=(),required_request_ids=(),status='ready')
    req=renderer.RenderRequest(record_id='manual-pages',revision='1',handoff=result.handoff,declarations=result.request.graph.document.declarations,
        manifest=manifest,images=(),title='Authored scope example',owner_sha256=renderer.owner_stamp(),
        asset_declarations=tuple(illustrations.AssetDeclaration(step_id=s.step_id,required=False,reason='Explicit text-only authored draft') for s in recipe.steps))
    pages=renderer.render_instructions(req)
    assert pages.produced_profile=='authored_manual_draft'
    assert 'Fixture access still unassessed' in pages.html and 'Authored scope:' in pages.html
    assert 'Continuation segment 2' in pages.html
    assert json.loads(pages.instruction_json)['recipe']==recipe.model_dump(mode='json')
    required=req.validated_replace(asset_declarations=tuple(d.validated_replace(required=True) for d in req.asset_declarations))
    assert renderer.render_instructions(required).produced_profile=='diagnostic'


def test_manual_recipe_cold_load_requires_graph_owner_and_checks_content(monkeypatch):
    from work_instruction import manual_assembly_adapter as adapter
    result=conversion();req=result.request;adapter._RESULTS.clear();graph._RESULTS.clear()
    with pytest.raises(ValueError):adapter.reload_recipe(result.model_dump_json(),req)
    graph.reload_graph(req.graph.model_dump_json(),req.graph.request)
    assert adapter.reload_recipe(result.model_dump_json(),req)==result
    changed=result.model_dump(mode='json');changed['known_gaps']=[]
    with pytest.raises(ValueError):adapter.verified_recipe(changed)


def test_prepared_bom_cannot_override_the_worksheet_source_registry():
    from work_instruction import manual_assembly_adapter as adapter, plan
    snap=snapshot();source=next(s for s in snap.inputs.sources if s.kind=='bom')
    prepared=plan.adapt_prepared_bom({'source_sha256':source.content_sha256,'rows':[
        {'evidence_reference':'sha256:'+source.content_sha256+':1','component_id':'bracket','measurements':{'normalized':{'quantity':{'value':9.,'unit':'each'}}}}]},source,
        (plan.QuantityBasis(source_row_id='1',basis='per_assembly',evidence=ref('basis'),explanation='Conflicting supplied interpretation'),))
    req=service.ManualRequest(record_id='conflicting-bom',revision='1',operation='compile',snapshot=snap,expected_snapshot=snap.as_reference(),bom=prepared)
    result=service.execute(req,services=adapter.services())
    assert result.outcome=='invalid_input',result.outcome
    assert result.recipe is None and len(result.calls)==1


def test_matching_prepared_bom_remains_eligible_without_reinterpretation():
    from work_instruction import manual_assembly_adapter as adapter, plan
    snap=snapshot();doc=worksheet.document(snap);source=next(s for s in snap.inputs.sources if s.kind=='bom')
    raw={'source_sha256':source.content_sha256,'rows':[{'evidence_reference':'sha256:'+source.content_sha256+':'+r.source_row_id,
        'component_id':r.part_id,'measurements':{'normalized':{'quantity':{'value':r.quantity.value,'unit':r.quantity.unit}}}} for r in snap.inputs.bom_rows]}
    prepared=plan.adapt_prepared_bom(raw,source,tuple(plan.QuantityBasis(source_row_id=r.source_row_id,basis=r.quantity.basis,
        evidence=ref('basis'),explanation='Exact source quantity basis') for r in snap.inputs.bom_rows))
    row_ids={r.part_id:r.row_id for r in prepared.rows}
    doc=doc.validated_replace(authored_occurrences=tuple(o.validated_replace(bom_row_id=row_ids[o.definition_id]) for o in doc.authored_occurrences))
    snap=snap.validated_replace(inputs=snap.inputs.validated_replace(bom_rows=prepared.rows),graph_json=canonical_json_bytes(doc.model_dump(mode='json')).decode())
    req=service.ManualRequest(record_id='matching-bom',revision='1',operation='compile',snapshot=snap,expected_snapshot=snap.as_reference(),bom=prepared)
    result=service.execute(req,services=adapter.services())
    assert result.outcome=='succeeded',result.issues
    assert result.recipe.catalogue.model.inputs.bom_rows==prepared.rows
