/* Local draft editor; structural and engineering decisions belong to Python owners. */
(function (root) {
  'use strict';
  const clone = value => JSON.parse(JSON.stringify(value));
  class History {
    constructor(document) { this.current = clone(document); this.past = []; this.future = []; }
    apply(document) { this.past.push(clone(this.current)); if (this.past.length > 100) this.past.shift(); this.current = clone(document); this.future = []; }
    undo() { if (!this.past.length) return; this.future.push(this.current); this.current = this.past.pop(); }
    redo() { if (!this.future.length) return; this.past.push(this.current); this.current = this.future.pop(); }
  }
  function removeBox(document, id) {
    const next = clone(document);
    next.boxes = next.boxes.filter(b => b.box_id !== id);
    next.links = next.links.filter(l => l.source_box !== id && l.target_box !== id);
    // Preserve authored action/step references for owner diagnostics. Never erase
    // a prerequisite or consume an occurrence silently when deleting a box.
    return next;
  }
  function syncPrerequisites(document, boxId, removedActionId=null) {
    const target=document.boxes.find(b=>b.box_id===boxId);
    if(!target?.action)return;
    const sources=document.links.filter(l=>l.kind==='prerequisite'&&l.target_box===boxId).map(l=>document.boxes.find(b=>b.box_id===l.source_box)?.action);
    // Add completed link endpoints, but remove only the relationship explicitly
    // deleted by the user. Missing boxes remain unresolved authored dependencies.
    const linked=sources.filter(Boolean).map(a=>a.record_id);
    const retained=(target.action.depends_on||[]).filter(key=>key!==removedActionId||linked.includes(key));
    const dependencies=[...new Set([...retained,...linked])];
    if(JSON.stringify(dependencies)!==JSON.stringify(target.action.depends_on||[])){
      target.action.depends_on=dependencies;target.action.revision='edit-'+crypto.randomUUID();
    }
  }
  function shape(document) {
    if (!document || document.schema_version !== 'manual-assembly-worksheet/1' || !Array.isArray(document.boxes) || !Array.isArray(document.links)) throw Error('Unsupported worksheet document');
    for (const b of document.boxes) if (!b || typeof b.box_id !== 'string' || !Number.isFinite(b.x) || !Number.isFinite(b.y) || !['part','subassembly','operation'].includes(b.kind) || typeof b.label !== 'string') throw Error('Malformed box layout');
    if (document.physical_validation !== 'unassessed' || document.cad_viewer !== 'unavailable') throw Error('Editor cannot claim physical validation or a CAD viewer');
    return document;
  }
  root.WorksheetEditor = {History, removeBox, shape, syncPrerequisites};
  if (typeof module !== 'undefined') module.exports = root.WorksheetEditor;
  if (typeof document === 'undefined') return;
  const $ = id => document.getElementById(id);
  let base = null, history = null, selection = null, linkSelection = null, port = null;
  const message = text => { $('status').textContent = text; };
  const safe = fn => (...args) => { try { fn(...args); } catch (error) { message(error.message); } };
  const id = prefix => prefix + '-' + crypto.randomUUID();
  function change(value) { shape(value); history.apply(value); render(); }
  function render() {
    $('boxes').replaceChildren(); $('links').replaceChildren();
    $('empty').hidden = !!history?.current.boxes.length;
    $('undo').disabled = !history?.past.length; $('redo').disabled = !history?.future.length;
    if (!history) return;
    const d = history.current;
    const previous=$('occurrence').value;
    for(const field of ['occurrence','actionMember']) {
      $(field).replaceChildren();
      for(const o of [...base.inputs.occurrences,...(d.authored_occurrences||[])]){const option=document.createElement('option');option.value=o.occurrence_id;option.textContent=o.occurrence_id+' / '+o.definition_id;$(field).append(option);}
    }
    if([...$('occurrence').options].some(o=>o.value===previous))$('occurrence').value=previous;
    for (const box of d.boxes) {
      const el = document.createElement('article'); el.className = 'box ' + box.kind + (selection === box.box_id ? ' selected' : '');
      el.style.left = box.x + 'px'; el.style.top = box.y + 'px'; el.dataset.boxId = box.box_id;
      const title = document.createElement('h3'); title.textContent = box.label; el.append(title);
      const detail = document.createElement('p'); detail.textContent = box.kind + ' · ' + (box.occurrence_id || box.group_id || box.action?.record_id || 'details incomplete'); el.append(detail);
      const ports = document.createElement('div'); ports.className = 'ports';
      for (const side of ['input','output']) { const button = document.createElement('button'); button.textContent = side === 'input' ? '● in' : 'out ●'; button.setAttribute('aria-label', box.label+' '+side+' port'); button.onclick = safe(() => connect(box,side)); ports.append(button); } el.append(ports);
      title.onpointerdown = event => {
        selection = box.box_id; linkSelection = null; $('details').value = JSON.stringify(box,null,2);
        const start = {x:event.clientX,y:event.clientY}; let dx=0,dy=0; title.setPointerCapture(event.pointerId);
        title.onpointermove = e => { dx=e.clientX-start.x; dy=e.clientY-start.y; el.style.left=Math.max(0,box.x+dx)+'px'; el.style.top=Math.max(0,box.y+dy)+'px'; };
        title.onpointerup = () => { title.onpointermove=null; const next=clone(d); const b=next.boxes.find(b=>b.box_id===box.box_id); b.x=Math.max(0,box.x+dx); b.y=Math.max(0,box.y+dy); if(dx||dy) change(next); else render(); };
        title.onpointercancel = () => { title.onpointermove=null; render(); };
      };
      $('boxes').append(el);
    }
    for (const link of d.links) {
      const a=d.boxes.find(b=>b.box_id===link.source_box), b=d.boxes.find(b=>b.box_id===link.target_box); if(!a||!b) continue;
      const line=document.createElementNS('http://www.w3.org/2000/svg','path'); const x=a.x+185,y=a.y+100,tx=b.x+5,ty=b.y+100;
      line.setAttribute('d',`M ${x} ${y} C ${x+60} ${y}, ${tx-60} ${ty}, ${tx} ${ty}`); line.setAttribute('fill','none'); line.setAttribute('stroke',linkSelection===link.link_id?'#d86725':link.kind==='membership'?'#5b74a5':'#b9914a'); line.setAttribute('stroke-width','4');
      const label=document.createElementNS('http://www.w3.org/2000/svg','title'); label.textContent=link.kind+': '+link.source_box+' → '+link.target_box; line.append(label);
      line.onclick=()=>{linkSelection=link.link_id;selection=null;message(label.textContent);render();}; $('links').append(line);
    }
    const selected=d.boxes.find(b=>b.box_id===selection); $('details').value=selected?JSON.stringify(selected,null,2):'';
    $('boxLabel').value=selected?.label||'';$('operationFields').hidden=selected?.kind!=='operation';
    $('actionKind').value=selected?.action?.kind||'position';$('method').value=selected?.action?.method||'';
    $('members').textContent=(selected?.action?.occurrences||[]).map(o=>o.occurrence_id+' · '+o.role).join('; ');
  }
  function connect(box,side) {
    if(side==='output'){port=box.box_id;message('Choose the target input port.');return;}
    if(!port) throw Error('Choose an output port first.');
    const d=clone(history.current), source=d.boxes.find(b=>b.box_id===port), kind=$('linkKind').value;
    if(source.box_id===box.box_id) throw Error('A box cannot connect to itself.');
    if(kind==='membership' && (box.kind!=='subassembly'||source.kind==='operation')) throw Error('Membership connects a part/subassembly to a subassembly.');
    if(kind==='prerequisite' && (box.kind!=='operation'||source.kind!=='operation')) throw Error('Prerequisites connect operations.');
    if(d.links.some(l=>l.kind===kind&&l.source_box===port&&l.target_box===box.box_id)) throw Error('Connection already exists.');
    d.links.push({link_id:id('link'),kind,source_box:port,target_box:box.box_id,evidence:[]}); if(kind==='prerequisite')syncPrerequisites(d,box.box_id);port=null;change(d);
    message('Link added. Changed operation content requires current sourced declarations and validation.');
  }
  $('open').onchange=async event=>{
    try { const value=JSON.parse(await event.target.files[0].text()); const draft=value.format==='manual-worksheet-editor-draft/1'; const candidate=draft?value.base_snapshot:value;
      if(candidate.graph_schema!=='manual-assembly-worksheet/1'||!candidate.inputs||candidate.validation_scope!=='unassessed'||candidate.release_authorized!==false) throw Error('Open a supported unassessed worksheet snapshot.');
      const d=shape(draft?value.document:JSON.parse(candidate.graph_json)); base=clone(candidate);history=new History(d);selection=null;linkSelection=null;port=null;
      $('author').value=draft?value.author:candidate.authored_by; $('revision').value=draft?value.new_revision:candidate.revision+'-edit';
      $('source').textContent=candidate.assembly_id+' · source revision '+candidate.revision;
      $('occurrence').replaceChildren(); for(const o of [...candidate.inputs.occurrences,...(d.authored_occurrences||[])]) {const option=document.createElement('option');option.value=o.occurrence_id;option.textContent=o.occurrence_id+' / '+o.definition_id;$('occurrence').append(option);}
      render();message('Opened locally. No structural or physical validation has run.');
    } catch(error) {message(error.message);} event.target.value='';
  };
  function add(kind) { if(!history) throw Error('Open a snapshot first.'); const d=clone(history.current);const key=id(kind); const occurrence=kind==='part'?$('occurrence').value:null;if(kind==='part'&&!occurrence)throw Error('No source occurrence is available.'); const box={box_id:key,kind,label:occurrence||kind,x:40+(d.boxes.length%4)*240,y:50+Math.floor(d.boxes.length/4)*180,occurrence_id:occurrence,group_id:kind==='subassembly'?key:null,action:null,note:''};d.boxes.push(box);selection=key;change(d); }
  $('part').onclick=safe(()=>add('part'));$('group').onclick=safe(()=>add('subassembly'));$('operation').onclick=safe(()=>add('operation'));
  $('undo').onclick=()=>{history?.undo();render();};$('redo').onclick=()=>{history?.redo();render();};
  $('delete').onclick=safe(()=>{if(!history) return;if(selection)change(removeBox(history.current,selection));else if(linkSelection){const d=clone(history.current);const removed=d.links.find(l=>l.link_id===linkSelection);const removedAction=d.boxes.find(b=>b.box_id===removed?.source_box)?.action?.record_id;d.links=d.links.filter(l=>l.link_id!==linkSelection);if(removed?.kind==='prerequisite')syncPrerequisites(d,removed.target_box,removedAction);change(d);}selection=null;linkSelection=null;message('Deleted. Authored references remain visible to validation; undo restores the edit.');});
  function applyFields(memberOperation) {
    if(!history||!selection)throw Error('Select a box first.');const d=clone(history.current),box=d.boxes.find(b=>b.box_id===selection);
    const label=$('boxLabel').value.trim();if(!label)throw Error('A box needs a label.');box.label=label;
    if(box.kind==='operation'){
      const action=box.action||{record_id:'action:'+box.box_id,revision:'1',kind:'position',occurrences:[],authored_by:$('author').value.trim(),provenance:'authored',depends_on:[]};
      action.kind=$('actionKind').value;action.method=$('method').value.trim()||null;action.revision='edit-'+crypto.randomUUID();
      if(!action.authored_by)throw Error('Supply an author before editing operations.');
      if(memberOperation){const occurrence=$('actionMember').value;if(!occurrence)throw Error('Choose a source part or hardware occurrence.');action.occurrences=action.occurrences.filter(o=>o.occurrence_id!==occurrence);if(memberOperation==='add')action.occurrences.push({occurrence_id:occurrence,role:$('memberRole').value,quantity:1});}
      box.action=action;for(const target of d.boxes.filter(b=>b.kind==='operation'))syncPrerequisites(d,target.box_id);
    }
    change(d);message('Details updated. Engineering changes require current declarations and scoped validation.');
  }
  $('applyFields').onclick=safe(()=>applyFields());$('addMember').onclick=safe(()=>applyFields('add'));$('removeMember').onclick=safe(()=>applyFields('remove'));
  $('applyBox').onclick=safe(()=>{if(!selection)throw Error('Select a box first.');const b=JSON.parse($('details').value);if(b.box_id!==selection)throw Error('Keep the selected box identity.');const d=clone(history.current);d.boxes=d.boxes.map(old=>old.box_id===selection?b:old);change(d);});
  $('editDocument').onclick=safe(()=>{if(!history)throw Error('Open a snapshot first.');$('document').hidden=false;$('applyDocument').hidden=false;$('document').value=JSON.stringify(history.current,null,2);});
  $('applyDocument').onclick=safe(()=>change(JSON.parse($('document').value)));
  $('save').onclick=safe(()=>{if(!base)throw Error('Open a snapshot first.');const author=$('author').value.trim(), revision=$('revision').value.trim();if(!author||!revision||revision===base.revision)throw Error('Supply an author and a new revision.');const draft={format:'manual-worksheet-editor-draft/1',base_snapshot:base,document:history.current,author,new_revision:revision};const url=URL.createObjectURL(new Blob([JSON.stringify(draft,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='worksheet-draft.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);message('Draft saved. Import with the worksheet Python command to create its versioned snapshot, then validate.');});
  render();
})(typeof globalThis !== 'undefined' ? globalThis : this);
