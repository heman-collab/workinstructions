"""Reproduced independent review findings for Programs 31-33."""
import json
from pathlib import Path
import subprocess
import pytest
import test_wi_manual_programs as sample
from work_instruction import manual_assembly_worksheet as worksheet, manual_assembly_graph as graph
from work_instruction import manual_assembly_adapter as adapter, generate as renderer
from work_instruction import cad_instruction_illustrations as illustrations
from work_instruction.assembly_contracts import AssemblyJoint, IllustrationManifest


def test_unrelated_editor_apply_cannot_erase_deleted_prerequisite():
    snap=sample.snapshot();doc=worksheet.document(snap)
    action=doc.boxes[3].action.validated_replace(record_id='inspect',kind='inspect')
    doc=doc.validated_replace(boxes=(*doc.boxes,worksheet.WorksheetBox(box_id='op-inspect',kind='operation',label='Unrelated',action=action)))
    script="""
const E=require(process.argv[1]);let input='';process.stdin.on('data',x=>input+=x);process.stdin.on('end',()=>{
 const before=E.removeBox(JSON.parse(input),'op-place');const after=JSON.parse(JSON.stringify(before));
 after.boxes.find(b=>b.box_id==='op-inspect').label='Unrelated edit';
 for(const box of after.boxes.filter(b=>b.kind==='operation'))E.syncPrerequisites(after,box.box_id);
 console.log(JSON.stringify({before,after}));});
"""
    result=subprocess.run(['node','-e',script,str(Path(worksheet.__file__).with_suffix('.js'))],input=doc.model_dump_json(),text=True,capture_output=True,check=True)
    for raw in json.loads(result.stdout).values():
        current=worksheet.WorksheetDocument.model_validate(raw)
        checked=graph.validate_graph(sample.request(sample.edited(snap,**current.model_dump())))
        assert checked.status=='invalid'
        dependent=next(b.action for b in current.boxes if b.box_id=='op-fasten')
        assert dependent.depends_on==('place',)


def test_explicit_link_removal_removes_only_that_relationship():
    script="""
const assert=require('node:assert/strict'),E=require(process.argv[1]);
const d={boxes:[{box_id:'a',action:{record_id:'a',depends_on:[]}},{box_id:'b',action:{record_id:'b',revision:'1',depends_on:['lost','a']}}],links:[{kind:'prerequisite',source_box:'a',target_box:'b'}]};
E.syncPrerequisites(d,'b');assert.deepEqual(d.boxes[1].action.depends_on,['lost','a']);assert.equal(d.boxes[1].action.revision,'1');
d.links=[];E.syncPrerequisites(d,'b','a');assert.deepEqual(d.boxes[1].action.depends_on,['lost']);
d.links=[{kind:'prerequisite',source_box:'a',target_box:'b'}];E.syncPrerequisites(d,'b');assert.deepEqual(d.boxes[1].action.depends_on,['lost','a']);
"""
    subprocess.run(['node','-e',script,str(Path(worksheet.__file__).with_suffix('.js'))],check=True)


def test_pending_operation_does_not_cancel_an_explicit_link_removal():
    script="""
const assert=require('node:assert/strict'),E=require(process.argv[1]);
const d={boxes:[{box_id:'a',action:{record_id:'a'}},{box_id:'pending',action:null},{box_id:'b',action:{record_id:'b',depends_on:['lost','a']}}],links:[{kind:'prerequisite',source_box:'pending',target_box:'b'}]};
E.syncPrerequisites(d,'b','a');assert.deepEqual(d.boxes[2].action.depends_on,['lost']);
d.boxes[1].action={record_id:'c'};E.syncPrerequisites(d,'b');assert.deepEqual(d.boxes[2].action.depends_on,['lost','c']);
"""
    subprocess.run(['node','-e',script,str(Path(worksheet.__file__).with_suffix('.js'))],check=True)


@pytest.mark.parametrize('referenced',[True,False])
def test_joint_members_cannot_escape_authored_scope_but_unused_registry_survives(referenced):
    snap=sample.snapshot();doc=worksheet.document(snap)
    action=doc.boxes[-1].action.validated_replace(occurrences=tuple(o for o in doc.boxes[-1].action.occurrences if o.occurrence_id=='bracket-1'),joint_ids=('external-joint',) if referenced else ())
    joint=AssemblyJoint(joint_id='external-joint',occurrence_ids=('bracket-1','bolt-1'),connection_evidence=(sample.ref('connection'),),specification=sample.ref('specification'))
    changed=sample.edited(snap,boxes=tuple(b.validated_replace(action=action) if b.box_id=='op-fasten' else b for b in doc.boxes if b.box_id!='bolt'),
        links=tuple(l for l in doc.links if l.source_box!='bolt'),joints=(joint,),scope_occurrence_ids=('bracket-1',),scope_description='Bracket only',
        declarations=tuple(d.validated_replace(action=action.as_reference()) if d.action.record_id=='fasten' else d for d in doc.declarations))
    checked=graph.validate_graph(sample.request(changed));converted=sample.conversion(changed)
    assert checked.document.joints==(joint,)
    if referenced:
        assert checked.status=='invalid' and any(i.code=='out_of_scope_joint' for i in checked.issues)
        assert converted.handoff is None and converted.status=='blocked'
    else:
        assert checked.status=='valid' and converted.status=='ready_for_rendering'


def render_request(result,handoff=None,declarations=None):
    handoff=handoff or result.handoff;recipe=handoff.recipe
    manifest=IllustrationManifest(record_id='manual-images',revision='1',context=recipe.context,recipe=recipe.as_reference(),requests=(),assets=(),required_request_ids=(),status='ready')
    return renderer.RenderRequest(record_id='review-pages',revision='1',handoff=handoff,
        declarations=result.request.graph.document.declarations if declarations is None else declarations,
        manifest=manifest,images=(),title='Independent regression',owner_sha256=renderer.owner_stamp(),
        asset_declarations=tuple(illustrations.AssetDeclaration(step_id=s.step_id,required=False,reason='Explicit text-only draft') for s in recipe.steps))


def test_renderer_rejects_changed_native_manual_declarations():
    result=sample.conversion()
    changed=tuple(d.validated_replace(disposition='not_required',text='Fastener tool not required') if d.action.record_id=='fasten' and d.category=='tools' else d for d in result.request.graph.document.declarations)
    assert sample.conversion(sample.edited(sample.snapshot(),declarations=changed)).status=='blocked'
    with pytest.raises(ValueError,match='owner-verified sourced content'):
        render_request(result,declarations=changed)
    assert renderer.render_instructions(render_request(result)).produced_profile=='authored_manual_draft'


def test_renderer_rejects_omitted_native_manual_action():
    result=sample.conversion();recipe=result.handoff.recipe
    assert sample.conversion(sample.edited(sample.snapshot(),steps=recipe.steps[:1])).status=='blocked'
    changed=recipe.validated_replace(actions=recipe.actions[:1],steps=recipe.steps[:1],action_to_steps=recipe.action_to_steps[:1])
    handoff=result.handoff.validated_replace(recipe=changed)
    declarations=tuple(d for d in result.request.graph.document.declarations if d.action.record_id=='place')
    with pytest.raises(ValueError,match='owner-verified conversion'):
        render_request(result,handoff=handoff,declarations=declarations)


def test_manual_render_cold_reload_and_reuse_does_not_replay_graph(monkeypatch):
    result=sample.conversion();req=render_request(result);before=renderer.render_instructions(req)
    adapter._RESULTS.pop(graph._key(result));graph._RESULTS.pop(graph._key(result.request.graph))
    with pytest.raises(ValueError,match='owner-verified conversion'):renderer.render_instructions(req)
    graph.reload_graph(result.request.graph.model_dump_json(),result.request.graph.request)
    monkeypatch.setattr(graph,'validate_graph',lambda *a,**kw:pytest.fail('Downstream graph redispatch'))
    adapter.reload_recipe(result.model_dump_json(),result.request)
    assert renderer.render_instructions(req)==before


@pytest.mark.parametrize('owner',[adapter,graph])
def test_stale_manual_owner_invalidates_render_cache(monkeypatch,owner):
    result=sample.conversion();req=render_request(result)
    monkeypatch.setattr(owner,'owner_stamp',lambda:'0'*64)
    with pytest.raises(ValueError):renderer.render_instructions(req)
