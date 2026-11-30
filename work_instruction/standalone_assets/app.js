'use strict';
const $=id=>document.getElementById(id);
const activeStates=['uploading','queued','running','pause_requested','paused','stopping','waiting_for_input'];
let processSelection='',processBusy=false;
const categories=['tools','settings','safety','acceptance','readiness'];
const labels={tools:'Tools',settings:'Settings & units',safety:'Safety',acceptance:'Acceptance criteria',readiness:'Readiness / prerequisites'};
const kinds=['position','insert','fasten','tighten','join','inspect','transfer','reorient','hold','release','readiness_check','remove','wait'];
let token='',jobs=[],current=null,steps=[],selectedFile=null,busy=false,workflowInputs={},workflowInputJob=null,workflowParent=null;
let questionContext=null,questionLoading=null;
const questionSeen=new Set();
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function message(text){$('notice').textContent=text;$('notice').hidden=!text;}
async function api(path,options={}){const response=await fetch(path,{...options,headers:{'X-Local-Token':token,...options.headers}});const data=await response.json();if(!response.ok)throw Error(data.error||'Request failed');return data;}
function post(path,data){return api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});}
function tab(name){for(const n of ['import','view']){$('screen-'+n).hidden=n!==name;$('tab-'+n).classList.toggle('active',n===name);$('tab-'+n).setAttribute('aria-selected',String(n===name));}if(name==='view')renderViewer();}
$('tab-import').onclick=()=>tab('import');$('tab-view').onclick=()=>tab('view');$('back-import').onclick=()=>tab('import');
function draftKey(){return 'stonair-draft-'+current.id;}
function collect(){return {title:$('title').value,author:$('author').value,scope:$('scope').value,source_notes:$('source-notes').value,scope_occurrence_ids:[...document.querySelectorAll('#parts input:checked')].map(e=>e.value),steps,confirm_authored_order:$('confirm-order').checked,text_only:$('confirm-text').checked};}
function save(){if(!current||current.status!=='ready')return;try{localStorage.setItem(draftKey(),JSON.stringify(collect()));$('draft-state').textContent='Draft saved in this browser';}catch{$('draft-state').textContent='Browser storage unavailable; generate to save a revision';}}
function getSaved(){try{return JSON.parse(localStorage.getItem(draftKey())||'null');}catch{return null;}}
async function loadJob(id){if(busy)return;if($('input-questions').open)$('input-questions').close();save();message('');current=await api('/api/jobs/'+id);localStorage.setItem('stonair-last-run',id);renderJobs();$('workspace').hidden=current.status!=='ready';$('import-progress').textContent=current.message;
 if(current.status!=='ready'){renderProcess();return;}
 $('assembly-name').textContent=current.name;$('cad-download').href='/files/'+id+'/cad-interpretation.json?download=1';
 const changedWorkflow=workflowInputJob!==id;
 if(changedWorkflow){workflowInputs={};workflowInputJob=id;workflowParent=null;$('workflow-file').value='';$('bom-file').value='';$('workflow-input-name').textContent='No engineering input package loaded';$('workflow-editor').value='{}';}
 renderBomUploads();
 if(changedWorkflow){$('bom-upload').value='';try{const saved=JSON.parse(localStorage.getItem('stonair-workflow-'+id)||'null');if(saved){$('workflow-editor').value=saved.text;workflowParent=saved.parent||null;$('bom-upload').value=saved.bom||'';$('workflow-input-name').textContent='Engineering inputs restored from this browser';}}catch{message('Saved engineering inputs could not be restored. Load the input package again.');}}
 const summary=current.summary;$('stats').innerHTML=[['Instances',summary.instance_count],['Part definitions',summary.part_definition_count],['Through holes',summary.hole_feature_counts_by_instance?.through||0]].map(([k,v])=>`<div class="stat"><strong>${esc(v)}</strong><span>${esc(k)}</span></div>`).join('');
 $('cad-warning').textContent=`${current.geometry_status}. Check the occurrence list against your expected assembly. No BOM reconciliation or physical assembly validation has been performed.`;
 $('cad-limits').replaceChildren(...current.limitations.map(t=>{const li=document.createElement('li');li.textContent=t;return li;}));
 let draft=getSaved();
 if(!draft&&current.revisions.some(r=>r.mode!=='native')){const latest=current.revisions.filter(r=>r.mode!=='native').at(-1);try{draft=await api(`/files/${id}/${latest.id}/authoring.json`);}catch{}}
 $('title').value=draft?.title||current.name.replace(/\.(step|stp)$/i,'')+' — assembly instructions';$('author').value=draft?.author||'';$('scope').value=draft?.scope||'';$('source-notes').value=draft?.source_notes||'';
 $('confirm-order').checked=draft?.confirm_authored_order||false;$('confirm-text').checked=draft?.text_only||false;
 const scope=new Set(draft?.scope_occurrence_ids||current.instances.map(i=>i.id));
 $('parts').innerHTML=current.instances.map((i,n)=>`<label class="part"><input type="checkbox" value="${esc(i.id)}" ${scope.has(i.id)?'checked':''}><span>${esc(i.name)}<small>Occurrence ${n+1} · ${esc(i.geometry_status)}</small></span></label>`).join('');
 steps=draft?.steps||[];renderSteps();$('blockers').hidden=true;renderViewer();
}
function renderJobs(){
 renderProcess();
 $('jobs').innerHTML=jobs.length?jobs.map(j=>`<button class="job ${current?.id===j.id?'active':''}" data-job="${j.id}"><strong>${esc(j.name)}</strong><span>${esc(j.status)} · ${new Date(j.created).toLocaleString()} · ${j.revisions.length} instruction revisions</span></button>`).join(''):'<p class="empty">Your imported assemblies will appear here.</p>';
 $('view-job').innerHTML='<option value="">Choose an assembly</option>'+jobs.filter(j=>j.status==='ready').map(j=>`<option value="${j.id}">${esc(j.name)} · ${new Date(j.created).toLocaleString()}</option>`).join('');if(current)$('view-job').value=current.id;
}
function renderSteps(){
 $('no-steps').hidden=steps.length>0;
 $('steps').innerHTML=steps.map((step,index)=>`<section class="step" data-step="${index}"><div class="stephead"><span class="stepnumber">${index+1}</span><strong>Operation</strong><button class="secondary" data-move="-1" ${index===0?'disabled':''} aria-label="Move step ${index+1} up">↑</button><button class="secondary" data-move="1" ${index===steps.length-1?'disabled':''} aria-label="Move step ${index+1} down">↓</button><button class="textbutton" data-remove="1" aria-label="Remove step ${index+1}">Remove</button></div>
 <div class="formgrid"><label class="field">Step title<input data-field="title" value="${esc(step.title)}" placeholder="Describe this operation"></label><label class="field">Operation<select data-field="kind">${kinds.map(k=>`<option ${k===step.kind?'selected':''}>${k}</option>`).join('')}</select></label></div>
 <div class="step-parts">${current.instances.map((part,n)=>{const use=step.occurrences.find(o=>o.occurrence_id===part.id);return `<label class="step-part"><input type="checkbox" data-occ="${esc(part.id)}" ${use?'checked':''}><span>${esc(part.name)} <small>(${n+1})</small></span><select data-role="${esc(part.id)}" aria-label="Role for ${esc(part.name)}">${['reference','introduced','removed','replacement'].map(r=>`<option ${r===(use?.role||'reference')?'selected':''}>${r}</option>`).join('')}</select></label>`;}).join('')}</div>
 <label class="field">Method<textarea data-field="method" rows="3" placeholder="Describe the work, locations and sequence. Do not rely on part names alone.">${esc(step.method)}</textarea></label>
 <details><summary>Engineering details · all five categories need a declaration</summary><div class="content-fields">${categories.map(c=>`<label class="field content-field">${labels[c]}<select data-category="${c}" data-property="disposition"><option value="missing" ${step[c].disposition==='missing'?'selected':''}>Not supplied — blocks generation</option><option value="supplied" ${step[c].disposition==='supplied'?'selected':''}>Supplied by author</option><option value="not_required" ${step[c].disposition==='not_required'?'selected':''}>Not required — explain why</option></select><textarea data-category="${c}" data-property="text" placeholder="Enter the specification and source, or the reason it is not required">${esc(step[c].text)}</textarea></label>`).join('')}</div></details></section>`).join('');
}
$('steps').addEventListener('input',event=>{const e=event.target;const box=e.closest('[data-step]');if(!box)return;const step=steps[Number(box.dataset.step)];if(e.dataset.field)step[e.dataset.field]=e.value;if(e.dataset.category)step[e.dataset.category][e.dataset.property]=e.value;if(e.dataset.occ){step.occurrences=step.occurrences.filter(o=>o.occurrence_id!==e.dataset.occ);if(e.checked){const role=[...box.querySelectorAll('[data-role]')].find(x=>x.dataset.role===e.dataset.occ).value;step.occurrences.push({occurrence_id:e.dataset.occ,role,quantity:1});}}if(e.dataset.role){const use=step.occurrences.find(o=>o.occurrence_id===e.dataset.role);if(use)use.role=e.value;}save();});
$('steps').addEventListener('click',event=>{const e=event.target;const box=e.closest('[data-step]');if(!box)return;const index=Number(box.dataset.step);if(e.dataset.remove){if(!confirm('Remove this authored step?'))return;steps.splice(index,1);}else if(e.dataset.move){const other=index+Number(e.dataset.move);[steps[index],steps[other]]=[steps[other],steps[index]];}else return;$('confirm-order').checked=false;renderSteps();save();});
$('add-step').onclick=()=>{steps.push({title:'',kind:'position',method:'',occurrences:[],...Object.fromEntries(categories.map(c=>[c,{disposition:'missing',text:''}]))});$('confirm-order').checked=false;renderSteps();save();$('steps').lastElementChild.querySelector('input').focus();};
for(const id of ['title','author','scope','source-notes','confirm-order','confirm-text','parts'])$(id).addEventListener('input',save);
for(const [id,checked] of [['all-parts',true],['no-parts',false]])$(id).onclick=()=>{document.querySelectorAll('#parts input').forEach(e=>e.checked=checked);save();};
$('jobs').onclick=event=>{const button=event.target.closest('[data-job]');if(button)loadJob(button.dataset.job).catch(e=>message(e.message));};
$('view-job').onchange=()=>{if($('view-job').value)loadJob($('view-job').value).then(renderViewer).catch(e=>message(e.message));};
function renderViewer(){
 const previous=$('view-revision').value;const revisions=current?.revisions||[];
 $('view-revision').innerHTML=revisions.length?[...revisions].reverse().map((r,i)=>`<option value="${r.id}">${revisions.length-i} · ${esc(r.status)} · ${new Date(r.created).toLocaleString()}</option>`).join(''):'<option value="">No saved instructions</option>';
 if(revisions.some(r=>r.id===previous))$('view-revision').value=previous;
 showRevision();
}
function showRevision(){const revision=current?.revisions.find(r=>r.id===$('view-revision').value);const ready=['ready','draft_pending_checks'].includes(revision?.status);const native=revision?.mode==='native';$('viewer').hidden=!ready;$('viewer-empty').hidden=ready||native;$('open-draft').hidden=!ready;$('download-html').hidden=!ready;$('download-json').hidden=!ready;$('print').disabled=!ready;
 if($('input-questions').open&&(questionContext?.revisionId!==revision?.id||revision?.profile==='engineering_review_draft'))$('input-questions').close();
 loadWeldEditor(current?.id,revision?.id);
 $('view-status').textContent=revision?(native?`Planning workflow · ${revision.status.replaceAll('_',' ')} · Review pending · Not released`:ready?`${revision.step_count} steps · Authored manual draft · Physical feasibility unassessed · ${revision.preview_only?'Screen/print checks pending · Preview only':'Review pending'}`:'Generation blocked: '+revision.issues.join('; ')):'';
 $('workflow-result').hidden=!native;
 if(native){const running=activeStates.includes(revision.status);$('revise-workflow').disabled=running||busy;$('download-inputs').hidden=running;$('download-inputs').href=`/api/jobs/${current.id}/revisions/${revision.id}/inputs?download=1`;$('workflow-report').hidden=running||!revision.stages?.length;$('workflow-report').href=`/files/${current.id}/${revision.id}/workflow-status.json?download=1`;
 $('workflow-connections').hidden=running||revision.status==='failed'||!revision.stages?.some(s=>s.connections_artifact);$('workflow-connections').href=`/files/${current.id}/${revision.id}/workflow-connections.json?download=1`;
 const active=revision.stages?.find(s=>s.status==='running');$('workflow-current').textContent=revision.status==='waiting_for_input'?'Waiting for answers: '+stageName(revision.waiting_owner):running?(active?'Working: '+stageName(active.owner):'Preparing the next stage…'):`${revision.stages?.length||0} stage reports retained · ${revision.status.replaceAll('_',' ')}`;
 $('workflow-stages').innerHTML=(revision.stages||[]).map(s=>`<details class="workflow-stage"><summary><strong>${esc(stageName(s.owner))}</strong><span class="stage-status">${esc(s.status.replaceAll('_',' '))}</span></summary><p class="small muted">${esc(s.owner)}${s.native_status?' · Native status: '+esc(s.native_status):''}</p>${s.missing?.length?'<p>Needed: '+esc(s.missing.join(', '))+'</p>':''}${s.issues?.length?'<ul>'+s.issues.map(i=>'<li>'+esc(typeof i==='string'?i:(i.field?i.field+': ':'')+i.message)+'</li>').join('')+'</ul>':''}${s.artifact?`<a class="textbutton" download href="/files/${current.id}/${revision.id}/${encodeURIComponent(s.artifact)}?download=1">Download stage report</a>`:''}</details>`).join('');
 $('workflow-questions').innerHTML=(revision.information||[]).filter(e=>e.state==='open').map(e=>`<details class="workflow-stage"><summary>${esc(e.question.question)}</summary><p>${esc(e.question.acceptance_basis)}</p><p class="small muted">Owner: ${esc(e.question.requesting_owner)} · Expected: ${esc(e.question.expected_type)} ${esc(e.question.expected_unit||'')}</p><p class="small muted">Question: ${esc(e.question.question_id)} · Revision: ${esc(e.question.revision)}</p></details>`).join('');
 $('workflow-issues').textContent=revision.status==='waiting_for_input'?'Waiting for your answers. Submit them to retry this stage; completed stages will not restart.':running?'Working through the native modules. Keep the launcher window open.':ready?'Native draft available. Final context, document integrity and review checks may still be pending; the workflow report records the publication gate.':revision.status==='needs_information'?'This run needs additional inputs or capabilities. Open the stages above for details; supply the missing input package and run a new revision.':(revision.issues||[]).join('; ');}
 const ask=native&&revision.profile!=='engineering_review_draft'&&((revision.information||[]).some(e=>e.state==='open')||(revision.stages||[]).some(s=>s.status==='needs_information'||s.native_status==='needs_information'));
 $('answer-questions').hidden=!ask;if(ask)showReviewDraft(current.id,revision.id).then(available=>{if(!available&&current?.revisions.includes(revision)&&$('view-revision').value===revision.id)loadQuestions(revision,false);});updateQuestionAction();
 if(ready){const base=`/files/${current.id}/${revision.id}/`;$('viewer').src=base+'instructions.html';$('open-draft').href=base+'instructions.html';$('download-html').href=base+'instructions.html?download=1';$('download-json').href=base+'instructions.json?download=1';}else if(!reviewDraftChecks.get(current?.id+':'+revision?.id)?.available)$('viewer').removeAttribute('src');
 if(native&&!ready&&!ask)showReviewDraft(current.id,revision.id);
}
const reviewDraftChecks=new Map();
let weldEditorKey='',weldEditorData=null,weldEditorSaving=false;
const weldPanel=document.createElement('article');weldPanel.id='weld-editor';weldPanel.className='card';weldPanel.hidden=true;
$('viewer').before(weldPanel);
async function loadWeldEditor(job,revision){
 const key=job+':'+revision;if(key===weldEditorKey)return;
 weldEditorKey=key;weldEditorData=null;weldPanel.hidden=true;
 if(!job||!revision)return;
 try{const data=await api(`/api/jobs/${job}/revisions/${revision}/welds`);
  if(weldEditorKey!==key)return;weldEditorData=data;renderWeldEditor(job,revision);
 }catch(error){if(weldEditorKey===key)weldPanel.hidden=true;}
}
function renderWeldEditor(job,revision){
 weldPanel.hidden=false;
 weldPanel.innerHTML='<h2>Review proposed weld joints</h2><p>These part pairs touch in the CAD model. Keep or reject each suggestion, and edit the nominal fillet size, length or side. Saving updates the instructions without restarting CAD.</p><p>Weld labels identify joints, not an approved welding order. Blank lengths and sides remain unresolved.</p><form id="weld-form"><div class="weld-savebar"><button class="primary" type="submit">Save welds and update instructions</button><p id="weld-feedback" role="status"></p></div><div id="weld-rows"></div></form>';
 weldEditorData.joints.forEach((joint,index)=>{
  const card=document.createElement('fieldset');card.dataset.joint=joint.joint_id;
  card.innerHTML=`<legend>W${String(index+1).padStart(2,'0')} · ${esc(joint.part_names.join(' ↔ '))}</legend><div class="formgrid"><label class="field">Use this weld suggestion?<select name="disposition"><option value="proposed">Keep as a proposal</option><option value="rejected">Reject — do not weld this contact</option></select></label><label class="field">Nominal fillet size (mm)<input name="size_mm" type="number" step="any" min="0.000001" required value="${esc(joint.size_mm)}"></label><label class="field">Weld length (mm), if known<input name="length_mm" type="number" step="any" min="0.000001" value="${esc(joint.length_mm??'')}" placeholder="Not supplied"></label><label class="field">Which side should be welded?<input name="side" value="${esc(joint.side)}" placeholder="Not supplied"></label></div><label class="field">Joint notes<textarea name="notes">${esc(joint.notes)}</textarea></label>`;
  card.querySelector('[name=disposition]').value=joint.disposition==='rejected'?'rejected':'proposed';$('weld-rows').append(card);
 });
 $('weld-form').onsubmit=async event=>{
  event.preventDefault();if(weldEditorSaving)return;weldEditorSaving=true;
  const button=event.target.querySelector('button');button.disabled=true;
  const key=job+':'+revision;
  const joints=[...$('weld-rows').children].map(row=>{const value=n=>row.querySelector(`[name=${n}]`).value;return {joint_id:row.dataset.joint,size_mm:Number(value('size_mm')),length_mm:value('length_mm')===''?null:Number(value('length_mm')),side:value('side'),notes:value('notes'),disposition:value('disposition')};});
  $('weld-feedback').textContent='Saving joints and updating the draft…';
  try{const saved=await post(`/api/jobs/${job}/revisions/${revision}/welds`,{revision:weldEditorData.revision,joints});
   if(weldEditorKey===key){weldEditorData=saved;$('weld-feedback').textContent='Saved. Instructions updated; completed CAD stages were retained.';$('viewer').src=`/files/${job}/${revision}/instructions.html?v=${encodeURIComponent(saved.revision)}`;}
  }catch(error){if(weldEditorKey===key)$('weld-feedback').textContent=error.message;}
  finally{weldEditorSaving=false;button.disabled=false;}
 };
}
async function showReviewDraft(jobId,revisionId){
 const key=jobId+':'+revisionId,base=`/files/${jobId}/${revisionId}/`;
 let entry=reviewDraftChecks.get(key);
 if(!entry||(!entry.available&&Date.now()-entry.checked>5000)){
  entry={checked:Date.now(),available:false};reviewDraftChecks.set(key,entry);
  try{const response=await fetch(base+'instructions.json');if(response.ok){const data=await response.json();entry.available=data.profile==='engineering_review_draft'&&data.release_authorized===false;}}catch{}
 }
 if(!entry.available||current?.id!==jobId||$('view-revision').value!==revisionId)return false;
 $('viewer').hidden=false;$('viewer-empty').hidden=true;$('open-draft').hidden=false;$('open-draft').href=base+'instructions.html';$('download-html').hidden=false;$('download-json').hidden=false;$('print').disabled=false;
 if($('viewer').getAttribute('src')!==base+'instructions.html')$('viewer').src=base+'instructions.html';
 $('download-html').href=base+'instructions.html?download=1';$('download-json').href=base+'instructions.json?download=1';
 $('view-status').textContent='Engineering-review draft available · Unresolved facts marked · Not released for production';
 $('workflow-issues').textContent='Review draft available below. Further engineering inputs are needed only to advance production validation.';
 return true;
}
$('view-revision').onchange=()=>{if($('input-questions').open)$('input-questions').close();showRevision();};
$('edit-draft').onclick=()=>{if(current?.revisions.find(r=>r.id===$('view-revision').value)?.mode==='native'){reviseWorkflow();return;}tab('import');$('manual-editor').open=true;};$('print').onclick=()=>{try{$('viewer').contentWindow.focus();$('viewer').contentWindow.print();}catch{message('Download the HTML, open it in your browser, and use Print / Save PDF.');}};
$('cad-file').onchange=()=>{selectedFile=$('cad-file').files[0];$('chosen').textContent=selectedFile?.name||'.step or .stp · up to 512 MB';};
for(const event of ['dragenter','dragover'])$('drop').addEventListener(event,e=>{e.preventDefault();$('drop').classList.add('dragging');});
for(const event of ['dragleave','drop'])$('drop').addEventListener(event,e=>{e.preventDefault();$('drop').classList.remove('dragging');if(event==='drop'){selectedFile=e.dataTransfer.files[0];$('chosen').textContent=selectedFile?.name||'Choose a STEP file';}});
$('import').onclick=async()=>{message('');$('import').disabled=true;try{let job;if(selectedFile){if(!/\.(step|stp)$/i.test(selectedFile.name))throw Error('Choose a STEP export. Native Creo .asm files are not supported.');$('import-progress').textContent='Uploading source file…';job=await api('/api/import/upload',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Filename':encodeURIComponent(selectedFile.name)},body:selectedFile});}else{const path=$('cad-path').value.trim().replace(/^"|"$/g,'');if(!path)throw Error('Choose a STEP file or enter its absolute path.');job=await post('/api/import/path',{path});}jobs=await api('/api/jobs');processSelection=job.id+':import';await loadJob(job.id);}catch(e){message(e.message);}finally{$('import').disabled=jobs.some(j=>activeStates.includes(j.status));}};
$('generate').onclick=async()=>{message('');if(!current)return;save();const form=collect();const missing=[];for(const [key,label] of [['title','Instruction title'],['author','Author'],['scope','Scope description'],['source_notes','Engineering sources / notes']])if(!form[key].trim())missing.push(label);if(!form.steps.length)missing.push('At least one step');if(!form.confirm_authored_order||!form.text_only)missing.push('Both scope confirmations');if(missing.length){message('Complete: '+missing.join(', '));askManual(missing);return;}busy=true;$('generate').disabled=true;$('generate').textContent='Validating and rendering…';try{const result=await post('/api/jobs/'+current.id+'/generate',form);current=await api('/api/jobs/'+current.id);jobs=await api('/api/jobs');renderJobs();renderViewer();$('view-revision').value=result.id;showRevision();if(['ready','draft_pending_checks'].includes(result.status)){tab('view');window.scrollTo({top:0,behavior:'smooth'});}else{$('blockers').hidden=false;$('blockers').innerHTML='<strong>Draft needs more information</strong><ul>'+result.issues.map(i=>'<li>'+esc(i)+'</li>').join('')+'</ul>';$('blockers').scrollIntoView({behavior:'smooth',block:'center'});askManual(result.issues);}}catch(e){message(e.message);}finally{busy=false;$('generate').disabled=false;$('generate').textContent='Generate instructions';}};
function renderBomUploads(){const prior=$('bom-upload').value;$('bom-upload').innerHTML='<option value="">No BOM selected</option>'+(current?.bom_uploads||[]).map(u=>`<option value="${u.id}">${esc(u.name)}</option>`).join('');if((current?.bom_uploads||[]).some(u=>u.id===prior))$('bom-upload').value=prior;}
const stageLabels={wi_settings:'Planning settings',cad_intake_validation:'CAD intake',cad_native_adapter:'STEP format adapter',cad_structure:'Assembly structure',cad_metadata:'Metadata and PMI',cad_task_parts:'Part catalog',cad_task_features:'Feature recognition',cad_coverage:'Interpretation coverage',parse:'BOM preparation',plan_matcher:'CAD / BOM matching',wi_scene:'Planning scene',cad_task_mates:'Mating analysis',cad_task_fasteners:'Fastener recognition',cad_task_properties:'Physical properties',cad_task_fastener_locations:'Fastener locations',ops_context:'Operations',workplace_context:'Workplace',handling_context:'Handling and fixtures',safety_sources:'Safety rules',cad_osha:'Safety assessment',wi_interfaces:'Connections',wi_proposals:'Joining proposals',joining_calculations:'Joining calculations',joining_tooling:'Joining tools',wi_joint_rules:'Joint validation',wi_reviewed_joining:'Reviewed joining',wi_support_bridge:'Support inputs',wi_structural:'Structural candidates',wi_base:'Support assessment',wi_selection:'Base selection',wi_independent:'Subassemblies',wi_geometry_actions:'Geometry actions',wi_loop:'Subassembly compilation',wi_action_plan:'Action catalog',wi_prereq_bridge:'Support prerequisites',wi_precedence:'Precedence',wi_state:'Assembly state',wi_start:'Start positions',wi_motion:'Motion engine',wi_state_motion:'Installation motion',wi_state_support:'State support',wi_attach:'Attachment motion',wi_action_motion:'Diagnostic motion study',wi_execution:'Execution checks',wi_search_bridge:'Sequence search',wi_native:'Original evidence',wi_review:'Whole-plan coverage',wi_output:'Instruction content',wi_adapter:'Recipe conversion',wi_illustrations:'CAD illustrations',wi_generate:'Instruction rendering',wi_plan:'Instruction coordinator',wi_run_records:'Run publication'};
function stageName(id){return ({plan_contract:'Engineering requirements',module_61:'Imported assembly geometry',wi_auto:'CAD sequence proposal'})[id]||stageLabels[id]||id;}
function readWorkflowInputs(){const text=$('workflow-editor').value;if(new Blob([text]).size>4*1024*1024)throw Error('Engineering input package must be under 4 MB.');const data=JSON.parse(text);if(!data||Array.isArray(data)||typeof data!=='object')throw Error('Input package must be a JSON object.');return data;}
function saveWorkflow(){if(!current)return;try{localStorage.setItem('stonair-workflow-'+current.id,JSON.stringify({text:$('workflow-editor').value,bom:$('bom-upload').value,parent:workflowParent}));}catch{message('Browser storage unavailable; keep a copy of your engineering input package.');}}
$('workflow-editor').oninput=saveWorkflow;$('bom-upload').onchange=saveWorkflow;
$('workflow-file').onchange=async()=>{try{const file=$('workflow-file').files[0];if(!file)return;if(file.size>4*1024*1024)throw Error('Engineering input package must be under 4 MB.');const jobId=current?.id;const text=await file.text();if(current?.id!==jobId)return;$('workflow-editor').value=text;$('workflow-input-name').textContent=file.name;saveWorkflow();workflowInputs=readWorkflowInputs();message('');}catch(e){message(e.message);}};
async function reviseWorkflow(){if(!current||busy)return;const revision=current.revisions.find(r=>r.id===$('view-revision').value);if(!revision||revision.mode!=='native'||activeStates.includes(revision.status))return;busy=true;$('revise-workflow').disabled=true;try{const jobId=current.id;const data=await api(`/api/jobs/${jobId}/revisions/${revision.id}/inputs`);workflowInputs=data.inputs;workflowParent=data.parent_revision_id;$('workflow-editor').value=JSON.stringify(workflowInputs,null,2);$('bom-upload').value=data.bom_upload_id||'';$('bom-file').value='';$('workflow-file').value='';$('workflow-input-name').textContent='Inputs from selected revision · edits create a new revision';saveWorkflow();tab('import');$('engineering-inputs').open=true;$('workflow-editor').focus();message('');}catch(e){message(e.message);}finally{busy=false;$('revise-workflow').disabled=false;}}
$('revise-workflow').onclick=reviseWorkflow;
$('run-workflow').onclick=async()=>{if(!current||busy)return;busy=true;$('run-workflow').disabled=true;message('');try{workflowInputs=readWorkflowInputs();saveWorkflow();const jobId=current.id;let bomId=$('bom-upload').value;const bom=$('bom-file').files[0];if(bom){$('workflow-progress').textContent='Saving BOM…';const captured=await api(`/api/jobs/${jobId}/bom`,{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Filename':encodeURIComponent(bom.name)},body:bom});bomId=captured.id;current=await api('/api/jobs/'+jobId);renderBomUploads();$('bom-upload').value=bomId;$('bom-file').value='';saveWorkflow();}const result=await post(`/api/jobs/${jobId}/workflow`,{inputs:workflowInputs,...(bomId?{bom_upload_id:bomId}:{}),...(workflowParent?{parent_revision_id:workflowParent}:{})});processSelection=jobId+':'+result.id;current=await api('/api/jobs/'+jobId);jobs=await api('/api/jobs');renderJobs();tab('view');$('view-revision').value=result.id;showRevision();$('workflow-progress').textContent='Workflow queued. Follow its progress in Work Instructions.';window.scrollTo({top:0,behavior:'smooth'});}catch(e){message(e.message);}finally{busy=false;$('run-workflow').disabled=false;}};
async function poll(){try{jobs=await api('/api/jobs');const item=current&&jobs.find(j=>j.id===current.id);if(item&&current.status!=='ready'&&item.status==='ready')await loadJob(item.id);else if(item&&current.status!=='ready'){current=item;$('import-progress').textContent=item.message;}else if(item&&JSON.stringify(item.revisions)!==JSON.stringify(current.revisions)){current.revisions=item.revisions;renderViewer();}renderJobs();const shown=current?.revisions.find(r=>r.id===$('view-revision').value);if(shown?.mode==='native'&&!['ready','draft_pending_checks'].includes(shown.status))showReviewDraft(current.id,shown.id);$('import').disabled=jobs.some(j=>activeStates.includes(j.status));$('run-workflow').disabled=busy||jobs.some(j=>j.revisions.some(r=>r.mode==='native'&&activeStates.includes(r.status)));}catch(e){message('Connection lost. Keep the launcher window open, then refresh this page.');}finally{setTimeout(poll,2500);}}
(async()=>{try{const boot=await api('/api/bootstrap');token=boot.token;jobs=boot.jobs;$('storage').textContent='Saved to '+boot.output_directory;renderJobs();const key=localStorage.getItem('stonair-last-run');if(jobs.some(j=>j.id===key))await loadJob(key);else if(jobs.length)await loadJob(jobs[0].id);poll();}catch(e){message(e.message);}})();

async function loadQuestions(revision,force){
 const jobId=current.id,key=jobId+':'+revision.id;
 const gaps=(revision.stages||[]).filter(s=>s.status==='needs_information'||s.native_status==='needs_information');
 const signature=key+JSON.stringify([gaps,revision.information||[],activeStates.includes(revision.status)]);
 const sameDialog=$('input-questions').open&&questionContext?.jobId===jobId&&questionContext?.revisionId===revision.id;
 if(questionLoading===key||(!force&&questionSeen.has(signature))||($('input-questions').open&&!sameDialog))return;
 questionLoading=key;
 try{
  const data=await api(`/api/jobs/${jobId}/revisions/${revision.id}/questions`);
  if(current?.id!==jobId||$('view-revision').value!==revision.id)return;
  if(data.questions.some(q=>q.owner==='ops_context')&&revision.waiting_owner!=='ops_context'){
   const saved=await api(`/api/jobs/${jobId}/revisions/${revision.id}/inputs`);
   if(saved.inputs?.owners?.ops_context?.request?.reference_documents==='unavailable_generate')data.questions=data.questions.filter(q=>q.owner!=='ops_context');
  }
  if(current?.id!==jobId||$('view-revision').value!==revision.id||(!force&&revision.profile==='engineering_review_draft'))return;
  if(!data.questions.length){questionSeen.add(signature);if(sameDialog)$('input-questions').close();$('answer-questions').hidden=true;return;}
  if(!data.questions.length)return;questionSeen.add(signature);
  if(!sameDialog)questionContext={jobId,revisionId:revision.id,package:null};
  $('questions-context').textContent=current.name+' · Revision '+revision.id.slice(0,8);
  const prompts={ops_context:'Which assembly operations will be performed, and which process sheet describes them?',workplace_context:'Where will assembly take place, and which workplace records and effective date apply?',handling_context:'How will the parts be lifted, held and moved, and which equipment records support this?',safety_sources:'Which safety rules and source documents apply to these operations?',cad_osha:'Which operation, workplace and safety-rule scope should be assessed?',wi_scene:'Which BOM row belongs to each listed CAD part, and what quantity applies to this assembly?'};
  data.questions=data.questions.map(q=>({...q,question:q.native_question?q.question:(prompts[q.owner]||q.question)}));
  questionContext.questions=data.questions;
  $('questions-list').hidden=false;
  $('questions-list').innerHTML=data.questions.filter(q=>q.owner!=='cad_task_mates').map(q=>`<section class="workflow-stage"><h3>${esc(stageName(q.owner))}</h3><p>${esc(q.question)}</p><ul>${q.details.map(t=>'<li>'+esc(t)+'</li>').join('')}</ul>${q.native_question?'<p class="small muted">Expected: '+esc(q.native_question.expected_type)+' '+esc(q.native_question.expected_unit||'')+'</p>':''}</section>`).join('');
  if(!sameDialog){$('questions-editor').hidden=true;$('questions-submit').hidden=true;$('questions-edit').hidden=false;$('questions-error').hidden=true;}
  $('questions-edit').disabled=false;updateQuestionAction();
  if(!$('input-questions').open){$('input-questions').showModal();$('questions-edit').focus();}
  if(!sameDialog)await $('questions-edit').onclick();
  else if(questionContext.package&&questionContext.schemas){$('questions-editor').oninput?.();renderQuestionFields(questionContext);updateQuestionAction();}
 }catch(e){message('Could not load missing-input questions: '+e.message);}finally{if(questionLoading===key)questionLoading=null;}
}
$('answer-questions').onclick=()=>{const r=current?.revisions.find(r=>r.id===$('view-revision').value);if(r)loadQuestions(r,true);};
for(const id of ['questions-close','questions-later'])$(id).onclick=()=>$('input-questions').close();
$('questions-edit').onclick=async()=>{
 const ctx=questionContext;if(!ctx)return;if(ctx.manual){$('input-questions').close();tab('import');$('manual-editor').open=true;$('title').focus();return;}$('questions-edit').disabled=true;
 try{
  const data=await api(`/api/jobs/${ctx.jobId}/revisions/${ctx.revisionId}/inputs`);
  if(questionContext!==ctx||!$('input-questions').open)return;
  ctx.package=data;ctx.editInputs=structuredClone(data.inputs);
  try{const old=JSON.parse(localStorage.getItem('stonair-questions-'+ctx.jobId+':'+ctx.revisionId)||'null');if(old&&typeof old==='object'&&!Array.isArray(old)&&current?.revisions.find(r=>r.id===ctx.revisionId)?.status!=='waiting_for_input')ctx.editInputs=old;}catch{}
  ctx.schemas=await loadQuestionSchemas();
  if(questionContext!==ctx||!$('input-questions').open)return;
  renderQuestionFields(ctx);updateQuestionAction();$('questions-list').hidden=true;
  $('questions-editor').hidden=false;$('questions-submit').hidden=false;$('questions-edit').hidden=true;
  $('questions-editor').querySelector('input,textarea')?.focus();
 }catch(e){$('questions-error').textContent=e.message;$('questions-error').hidden=false;}finally{$('questions-edit').disabled=false;}
};
$('questions-draft').onclick=()=>{ $('questions-editor').oninput?.(); $('input-questions').close(); message('Draft saved in this browser. Click Submit answers to send it to the system.'); };
$('questions-submit').onclick=async()=>{
 const ctx=questionContext;if(!ctx?.package||busy)return;
 $('questions-error').hidden=true;
 try{
  if(!ctx.hasMating&&ctx.genericFields?.every(f=>!f.owner)){
   localStorage.setItem(answerDraftKey(ctx),JSON.stringify({general:Object.fromEntries(ctx.genericFields.map(f=>[f.key,f.node.readDraft()]))}));
   $('input-questions').close();message('Answers saved for review. This program has no editable answer binding yet; no new run was started.');return;
  }
  const active=activeStates.includes(current?.revisions.find(r=>r.id===ctx.revisionId)?.status);
  const inputs=collectQuestionInputs(ctx,true);
  if(current?.id!==ctx.jobId||$('view-revision').value!==ctx.revisionId)throw Error('Selected assembly or revision changed. Reopen its questions.');
  if(inputs.bom?.path)throw Error('Use the captured BOM; do not supply a local file path.');
  busy=true;$('questions-submit').disabled=true;
  const result=await post(`/api/jobs/${ctx.jobId}/revisions/${ctx.revisionId}/answers`,{inputs});
  processSelection=ctx.jobId+':'+result.id;workflowInputs=inputs;workflowParent=result.id;$('workflow-editor').value=JSON.stringify(inputs,null,2);$('bom-upload').value=ctx.package.bom_upload_id||'';saveWorkflow();
  $('input-questions').close();current=await api('/api/jobs/'+ctx.jobId);jobs=await api('/api/jobs');renderJobs();renderViewer();$('view-revision').value=result.id;showRevision();tab('view');message('Answers saved. Continuing '+stageName(result.resumed_owner)+' in the same run. Completed stages are retained.');
 }catch(e){$('questions-error').textContent=e.message;$('questions-error').hidden=false;}finally{busy=false;$('questions-submit').disabled=false;}
};

function askManual(missing){
 if($('input-questions').open)$('input-questions').close();questionContext={manual:true};
 $('questions-context').textContent='Manual draft · '+current.name;
 $('questions-list').hidden=false;
 $('questions-list').innerHTML='<h3>Please complete these draft details</h3><ul>'+missing.map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul>';
 $('questions-editor').hidden=true;$('questions-submit').hidden=true;$('questions-edit').hidden=false;$('questions-edit').disabled=false;$('questions-error').hidden=true;
 $('input-questions').showModal();$('questions-edit').focus();
}

function processes(){return jobs.flatMap(j=>[{key:j.id+':import',job:j,row:j,revision:null,label:j.name+' / CAD import'},...(j.revisions||[]).filter(r=>r.mode==='native').map(r=>({key:j.id+':'+r.id,job:j,row:r,revision:r.id,label:j.name+' / Workflow '+r.id.slice(0,8)}))]);}
function renderProcess(){
 const rows=processes();let selected=rows.find(p=>p.key===processSelection);
 if(!selected){selected=rows.find(p=>activeStates.includes(p.row.status))||rows.find(p=>p.job.id===current?.id)||rows[0];processSelection=selected?.key||'';}
 $('process-select').innerHTML=rows.length?rows.map(p=>`<option value="${esc(p.key)}">${esc(p.label)} (${esc(p.row.status.replaceAll('_',' '))})</option>`).join(''):'<option>No processes yet</option>';
 $('process-select').value=processSelection;
 const r=selected?.row,active=activeStates.includes(r?.status),paused=['paused','pause_requested'].includes(r?.status);
 const percent=Math.max(0,Math.min(100,r?.progress_percent??(['ready','needs_information','draft_pending_checks'].includes(r?.status)?100:0)));
 $('process-progress').value=percent;$('process-progress').textContent=percent+'%';$('process-percent').textContent=percent+'%';
 $('process-state').textContent=r?r.status.replaceAll('_',' '):'Import an assembly to begin.';
 $('process-program').textContent=r?.current_program||(active?(selected.revision?'Workflow worker':'CAD interpreter'):'None running');
 $('process-detail').textContent=selected?.revision?(r?.issues||[]).join('; '):(r?.message||'');
 $('process-basis').textContent=selected?.revision?'Stage-based progress. 100% means the run finished; check its result for missing inputs or validation failures.':'Component-based progress. Loading STEP and measuring each component can take different amounts of time.';
 $('process-pause').textContent=paused?'▶ Resume':'⏸ Pause';$('process-pause').disabled=processBusy||!active||r?.status==='stopping'||r?.status==='uploading'||r?.status==='waiting_for_input';
 $('process-stop').disabled=processBusy||!active||r?.status==='stopping'||r?.status==='uploading'||r?.status==='waiting_for_input';
 $('process-rerun').disabled=processBusy||!r||active||rows.some(p=>activeStates.includes(p.row.status));$('process-view').disabled=!r;
}
$('process-select').onchange=()=>{processSelection=$('process-select').value;$('process-error').hidden=true;renderProcess();};
async function controlProcess(action){
 const selected=processes().find(p=>p.key===processSelection);if(!selected||processBusy)return;
 processBusy=true;renderProcess();$('process-error').hidden=true;
 try{
  const result=await post('/api/jobs/'+selected.job.id+'/control',{action,...(selected.revision?{revision_id:selected.revision}:{})});
  jobs=await api('/api/jobs');
  if(action==='rerun')processSelection=selected.revision?selected.job.id+':'+result.id:result.id+':import';
  renderJobs();
 }catch(e){$('process-error').textContent=e.message;$('process-error').hidden=false;}finally{processBusy=false;renderProcess();}
}
$('process-pause').onclick=()=>{const p=processes().find(p=>p.key===processSelection);controlProcess(['paused','pause_requested'].includes(p?.row.status)?'resume':'pause');};
$('process-stop').onclick=()=>controlProcess('stop');$('process-rerun').onclick=()=>controlProcess('rerun');
$('process-view').onclick=async()=>{const p=processes().find(p=>p.key===processSelection);if(!p)return;await loadJob(p.job.id);if(p.revision){$('view-revision').value=p.revision;showRevision();tab('view');}else tab('import');};

function updateQuestionAction(){
 const ctx=questionContext;if(!ctx||ctx.manual){$('questions-draft').hidden=true;return;}
 const row=current?.id===ctx.jobId?current.revisions.find(r=>r.id===ctx.revisionId):null;
 const running=activeStates.includes(row?.status);
 $('questions-draft').hidden=!ctx.package;$('questions-submit').textContent=ctx.genericFields&&!ctx.hasMating&&ctx.genericFields.every(f=>!f.owner)?'Save answers for review':'Submit answers and continue';
 $('questions-submit').disabled=!!ctx.package&&(row?.status!=='waiting_for_input'||!ctx.hasMating&&!ctx.genericFields?.length);
 $('questions-context').textContent=(current?.name||'')+' / Revision '+ctx.revisionId.slice(0,8)+(row?.status==='waiting_for_input'?' / Waiting for your answers. Completed stages are retained.':running?' / The program is reaching its input checkpoint.':' / This run has ended. Use Rerun explicitly to start a live workflow; saved answers can then be submitted at its waiting stage.');
}

const matingQuestions=[
 ['contact_tolerance_mm','What is the largest gap that should count as contact?','mm','Distance between two surfaces treated as touching.',0,false],
 ['proximity_mm','How far apart may parts be to count as nearby?','mm','Must be at least the contact gap above.',0,false],
 ['angular_tolerance_deg','What angular difference should count as aligned?','degrees','Greater than 0 and less than 10 degrees.',0,false],
 ['axis_tolerance_mm','How far apart may axes be to count as aligned?','mm','Maximum offset between the axes of cylindrical features.',0,false],
 ['radial_clearance_max_mm','What is the largest radial clearance to consider?','mm','Radial gap for cylindrical fit candidates. Zero is allowed.',0,true],
 ['penetration_volume_tolerance_mm3','How much overlap volume may be treated as numerical tolerance?','mm³','Overlapping solid volume, not a linear distance. Zero is allowed.',0,true],
 ['minimum_overlap_mm','What minimum overlap length is needed for a mating candidate?','mm','Minimum shared length used by the geometric analysis.',0,false],
 ['max_instance_pairs','How many part pairs may the analysis check?','pairs','Whole-number computation limit. Zero skips part-pair checks.',0,true,true],
 ['max_face_pairs','How many surface pairs may the analysis check?','pairs','Whole-number computation limit. Zero skips face-pair checks.',0,true,true],
 ['max_records','What is the maximum number of findings to retain?','findings','Whole-number output limit. Native default: 100,000.',0,false,true]
];
function answerDraftKey(ctx){return 'stonair-question-fields-'+ctx.jobId+':'+ctx.revisionId;}
function renderQuestionFields(ctx){
 const mating=ctx.questions.some(q=>q.owner==='cad_task_mates');ctx.hasMating=mating;
 $('mating-fields').hidden=!mating;
 let draft={};try{draft=JSON.parse(localStorage.getItem(answerDraftKey(ctx))||'{}');}catch{}
 const settings=ctx.editInputs.owners?.cad_task_mates?.request?.settings||{};
 $('mating-values').innerHTML=mating?matingQuestions.map(([key,label,unit,help,min,inclusive,integer])=>`${key==='max_instance_pairs'?'<div class="mating-limits-title"><h3>Analysis limits</h3><p class="small muted">These limit computation and saved findings; they are not manufacturing tolerances.</p></div>':''}<label class="field" for="mate-${key}">${esc(label)} <span class="small muted">${esc(unit)}</span><input id="mate-${key}" data-mating="${key}" type="number" inputmode="decimal" min="0" step="${integer?'1':'any'}" value="${esc(draft[key]??settings[key]??(key==='max_records'?100000:''))}" aria-describedby="mate-help-${key}"><small id="mate-help-${key}">${esc(help)}</small></label>`).join(''):'';
 const others=ctx.questions.filter(q=>q.owner!=='cad_task_mates');
 ctx.genericFields=[];$('other-question-fields').replaceChildren();
 for(const q of others)renderGeneralQuestion(ctx,q,draft);
 $('questions-submit').disabled=false;
 $('question-form-help').textContent='Answer what you know. Unknown answers stay unresolved. Submitted answers are checked by the waiting program before continuing; review-only answers are labeled.';
 $('questions-editor').oninput=()=>{
  $('questions-error').hidden=true;
  const values={notes:{}};for(const e of $('mating-values').querySelectorAll('input'))values[e.dataset.mating]=e.value;
  values.general={};for(const field of ctx.genericFields)values.general[field.key]=field.node.readDraft();
  try{localStorage.setItem(answerDraftKey(ctx),JSON.stringify(values));}catch{message('Browser storage is unavailable. Keep a copy of your answers.');}
 };
}
function collectQuestionInputs(ctx,complete){
 const inputs=structuredClone(ctx.editInputs);
 for(const field of ctx.genericFields){
  if(field.owner==='ops_context'&&field.name!=='reference_documents'&&$('operation-document-choice')?.value==='unavailable_generate')continue;
  const value=field.node.readAnswer();
  if(!field.owner)continue;
  if(value===undefined){if(inputs.owners?.[field.owner]?.request)delete inputs.owners[field.owner].request[field.name];continue;}
  inputs.owners??={};inputs.owners[field.owner]??={};inputs.owners[field.owner].request??={};
  inputs.owners[field.owner].request[field.name]=value;
 }
 if(!ctx.hasMating)return inputs;
 const settings={...(inputs.owners?.cad_task_mates?.request?.settings||{})};
 for(const [key,label,unit,help,min,inclusive,integer] of matingQuestions){
  const element=$('mate-'+key),raw=element.value.trim();
  if(raw===''){if(complete){element.focus();throw Error(label+' Enter a value in '+unit+'.');}delete settings[key];continue;}
  const value=Number(raw);
  if(!Number.isFinite(value)||(inclusive?value<0:value<=0)||(integer&&!Number.isSafeInteger(value))||(key==='angular_tolerance_deg'&&value>=10)){
   element.focus();throw Error(label+' '+help+' Enter a valid '+(integer?'whole number':'number')+'.');
  }
  settings[key]=value;
 }
 if(settings.proximity_mm!==undefined&&settings.contact_tolerance_mm!==undefined&&settings.proximity_mm<settings.contact_tolerance_mm){$('mate-proximity_mm').focus();throw Error('Nearby distance must be at least the contact gap.');}
 inputs.owners??={};inputs.owners.cad_task_mates??={};inputs.owners.cad_task_mates.request??={};inputs.owners.cad_task_mates.request.settings=settings;
 return inputs;
}

let questionSchemaPromise;
function loadQuestionSchemas(){return questionSchemaPromise??=api('/api/workflow/schemas').catch(e=>{questionSchemaPromise=null;throw e;});}
function readableName(name){return String(name).replace(/_/g,' ').replace(/\b(id|ids)\b/g,m=>m.toUpperCase());}
const clearFieldQuestions={
 as_of:'Which date and time should these records be checked against?',scope:'What work, area or equipment does this information cover?',declared_scope:'Which operations and locations do these rules cover?',
 inputs:'Which source inputs apply to this task?',providers:'Who supplied these records?',records:'Which records support this workplace information?',sources:'Which original documents or records are you using?',rules:'Which rules apply to this work?',
 task:'What handling task will be performed?',evidence:'Which source record supports this information?',declarations:'What operations or engineering facts can you declare?',
 operation:'Which operation should be assessed?',workplace:'Which workplace context applies?',registry:'Which safety-rule registry should be used?',output_profile:'What kind of output do you need?',
 associations:'Which CAD parts correspond to which BOM rows?',quantity_scopes:'What CAD population does each BOM quantity cover?',settings:'Which analysis settings should be used?',
 value:'What is the value?',unit:'What unit is this value measured in?',description:'How would you describe this item?',statement:'What does the source explicitly state?',basis:'What is the source or reason for this answer?',
 name:'What is this item called?',valid_from:'From what date and time is this valid?',valid_until:'Until what date and time is this valid?',status:'What is the current status?'
};
const questionHelp={
 as_of:['On what date and time will this assembly work be assessed?','Use the planned work date. The system uses it to check whether the supporting documents are still valid.'],
 provider_id:['Who supplied this observation?','Enter the same person or organization reference used in the supplier details, for example maintenance-team.'],
 condition_basis:['Does this describe the current workplace or a planned setup?','Choose whether the conditions were observed at the workplace or describe how it is expected to be set up.'],
 condition_scope:['Under which working conditions does this observation apply?','Example: Conveyor switched off, isolated, and supported on assembly stands.'],
 observed_at:['When was this workplace condition observed?','Enter the date and time of the inspection or measurement.'],
 validity:['When can this information be relied on?','Enter when it was checked, when it expires, and any conditions that would require another check.'],
 details:['What did the inspection or document establish?','Choose the type of information, then enter the actual finding, measurement or restriction.'],
 missing_facts:['What information is still missing from this observation?','List the facts that could not be checked. Leave this empty if there are none.'],
 inputs:['Which existing documents support this answer?','Add a source only if you can identify the document and the parts, operations or workplace it covers.'],
 providers:['Who supplied the workplace information?','Add the person or organization, their role, and the area they are responsible for.'],
 records:['What was observed or measured at the workplace?','Add one observation per item, such as available floor space, access clearance or ventilation.'],
 declarations:['Which assembly steps or process settings are documented?','Add the operation and the fact stated in your process sheet. Do not guess missing settings.'],
 scope:['Where and for which work does this answer apply?','Identify the site, station or task covered by this information.'],
 declared_scope:['Where do these safety rules apply?','Identify the country, industry and work site covered by the supplied rules.'],
 task:['How will the part be lifted, held or moved?','Describe one handling task. Identify the parts and whether you will lift manually, use lifting equipment, clamp or support them.'],
 evidence:['Which saved document supports this answer?','Select the document that actually contains this information. A CAD report does not establish a workplace inspection or safety approval.'],
 sources:['Which documents contain the safety requirements?','Add the document title, edition and the section that applies to this work.'],
 rules:['What does each applicable safety rule require?','Copy the requirement from its source and identify its applicability and required controls. Ask your safety reviewer if this is unknown.'],
 operation:['Which assembly step needs a safety check?','Identify the operation being assessed using its documented step reference.'],
 workplace:['Where will that assembly step take place?','Identify the workplace information for the station where this step will be performed.'],
 registry:['Which reviewed safety rules should this check use?','Use the rules supplied in the Safety rules section. Do not substitute an unrelated CAD report.'],
 source:['Which saved document contains this information?','Choose the source you used to answer this question.'],
 record:['Which saved document are you referring to?','Choose the document that contains the stated facts.'],
 role:['What is this person or team responsible for?','Example: Assembly supervisor, maintenance inspector or safety reviewer.'],
 organization:['Which organization supplied the information?','Enter the company or department name.'],
 responsibility_scope:['Which site, station or task is this person responsible for?','Use the same workplace reference as the observation.'],
 level:['Does this apply to the entire site, one station, or one task?','Choose the smallest area that the source actually covers.'],
 site:['At which site will the work take place?','Identify the factory or facility using its existing reference.'],
 station:['At which workstation will the work take place?','Identify the assembly station using its existing reference.'],
 target_id:['What is its reference in the source document?','Use the exact part, step, station or equipment reference shown in that document.'],
 owner:['Which document defines that reference?','Select the saved document containing the referenced part, step or station.'],
 kind:['What type of item or information are you adding?','Choose the type that matches the source document.'],
 assessed_at:['When was this information last checked?','Enter the inspection or review date and time.'],
 expires_at:['When does this information expire?','Use the expiry date stated by the source. Leave blank if no expiry is stated.'],
 conditions:['What conditions must stay true for this information to remain valid?','Example: The equipment and station layout remain unchanged.'],
 review_triggers:['What changes would require a new check?','Example: A different lifting device or a changed assembly station.'],
 property:['Which characteristic was checked?','Example: access clearance, temperature or ventilation.'],
 subject:['Which part, workplace or equipment was checked?','Identify the subject of this observation.'],
 value:['What finding or value does the source give?','Enter the stated finding. Use the measurement fields for a numeric measurement with units.'],
 basis:['What supports this answer?','Explain which inspection, measurement or document establishes it.']
};
const itemNames={records:'workplace observation',providers:'person or team',inputs:'supporting document',declarations:'assembly operation or fact',sources:'source document',rules:'safety rule',conditions:'validity condition',review_triggers:'reason for a new check'};
function fieldQuestion(name,schema){return questionHelp[name]?.[0]||clearFieldQuestions[name]||('Enter '+readableName(name).toLowerCase());}
function schemaNode(schema,root){let value=schema||{};const seen=new Set();while(value.$ref&&!seen.has(value.$ref)){seen.add(value.$ref);value=value.$ref.split('/').slice(1).reduce((a,k)=>a?.[k.replace(/~1/g,'/').replace(/~0/g,'~')],root)||{};}return value;}
function formElement(tag,text){const element=document.createElement(tag);if(text!==undefined)element.textContent=text;return element;}
function generalField(name,raw,root,initial,depth=0){
 const schema=schemaNode(raw,root);const alternatives=(schema.oneOf||schema.anyOf||[]).filter(v=>v.type!=='null');if(alternatives.length===1)return generalField(name,alternatives[0],root,initial,depth);const box=formElement('fieldset');box.className='answer-field';
 const legend=formElement('legend',fieldQuestion(name,schema));box.append(legend);
 if(questionHelp[name])box.append(formElement('p',questionHelp[name][1]));else if(schema.description)box.append(formElement('p',schema.description));
 const unknown=formElement('input');unknown.type='checkbox';unknown.checked=initial===undefined||initial===null;
 const unknownLabel=formElement('label');unknownLabel.className='answer-unknown';unknown.hidden=true;unknownLabel.hidden=true;unknownLabel.append(unknown);box.append(unknownLabel);
 const answerButton=formElement('button',unknown.checked?'Answer this question':'Edit answer');answerButton.type='button';answerButton.className='secondary answer-open';
 const clearButton=formElement('button',"I don't know / clear answer");clearButton.type='button';clearButton.className='textbutton';
 box.append(answerButton,clearButton);
 answerButton.onclick=()=>{unknown.checked=false;unknown.onchange?.();answerButton.hidden=true;box.querySelector('.answer-value input,.answer-value textarea,.answer-value select')?.focus();};
 clearButton.onclick=()=>{unknown.checked=true;unknown.onchange?.();answerButton.hidden=false;box.dispatchEvent(new Event('input',{bubbles:true}));};
 const body=formElement('div');body.className='answer-value';box.append(body);
 if(initial===undefined&&(schema.type==='object'||schema.properties)&&!schema.properties?.record_sha256&&depth<=10){
  let child;body.hidden=true;
  unknown.onchange=()=>{body.hidden=unknown.checked;if(!unknown.checked&&!child){child=generalField(name,raw,root,{},depth);body.append(child.querySelector('.answer-value'));}};
  box.readAnswer=()=>unknown.checked||!child?undefined:child.readAnswer();box.readDraft=()=>unknown.checked||!child?undefined:child.readDraft();return box;
 }
 let read=()=>undefined,draft=()=>undefined;
 const variants=schema.oneOf||schema.anyOf;
 if(Object.hasOwn(schema,'const')){unknown.checked=false;unknown.disabled=true;body.append(formElement('p',String(schema.const)));read=()=>schema.const;draft=read;}else if(variants){
  const choices=variants.filter(v=>v.type!=='null');const select=formElement('select');select.setAttribute('aria-label','Type of '+readableName(name));
  choices.forEach((v,i)=>{const resolved=schemaNode(v,root);const o=formElement('option',readableName(resolved.title||resolved.type||'Option '+(i+1)).replace(/([a-z])([A-Z])/g,'$1 $2'));o.value=i;select.append(o);});
  const content=formElement('div');select.hidden=choices.length===1;body.append(select,content);let child;
  function choose(value){content.replaceChildren();child=generalField(name,choices[Number(select.value)]||{},root,value,depth+1);content.append(child);}
  if(initial!==undefined){const kind=Array.isArray(initial)?'array':typeof initial;let index=choices.findIndex(v=>{const x=schemaNode(v,root);return initial&&typeof initial==='object'&&Object.entries(x.properties||{}).some(([k,p])=>Object.hasOwn(p,'const')&&initial[k]===p.const);});if(index<0)index=choices.findIndex(v=>{const x=schemaNode(v,root);return x.type===kind||kind==='number'&&x.type==='integer';});if(index>=0)select.value=index;}
  choose(initial);select.onchange=()=>{unknown.checked=false;choose(undefined);};read=()=>child.readAnswer();draft=()=>child.readDraft();
 }else if(schema.enum||schema.type==='boolean'){
  const values=schema.enum||(schema.type==='boolean'?[true,false]:[]);const select=formElement('select');select.setAttribute('aria-label',legend.textContent);
  select.append(formElement('option','Choose an answer'));
  values.forEach((v,i)=>{const o=formElement('option',typeof v==='boolean'?(v?'Yes':'No'):readableName(v));o.value=String(i+1);select.append(o);});
  const index=values.indexOf(initial);if(index>=0)select.value=String(index+1);body.append(select);
  read=()=>select.value&&Number(select.value)>0?values[Number(select.value)-1]:undefined;draft=read;
 }else if(schema.type==='object'||schema.properties){
  const children=[];
  if(schema.properties?.record_sha256&&schema.properties?.record_id){
   const hint=formElement('p','Choose a document that contains the answer. The system links the saved copy automatically. Selecting a document does not mean it has been approved.');body.append(hint);
   const select=formElement('select');select.append(formElement('option','Choose a source'));
   const choices=[['input_record','Information I entered for this assembly'],...(current?.revisions.find(r=>r.id===questionContext?.revisionId)?.stages||[]).filter(s=>s.status==='reported'&&s.artifact).map(s=>[s.owner,stageName(s.owner)])];
   for(const [key,label] of choices){const option=formElement('option',label);option.value=key;select.append(option);}select.value=initial?.$record||'';body.append(select);
   read=()=>select.value?{$record:select.value}:(initial?.record_id?initial:undefined);draft=read;
  }else if(depth>10){body.append(formElement('p','This record is too deeply nested for this form. Leave it unknown and ask for engineering assistance.'));read=()=>initial;draft=read;}
  else{
   for(const [key,property] of Object.entries(schema.properties||{})){
    if(['schema_version','record_id','revision'].includes(key))continue;
    const child=generalField(key,property,root,initial?.[key],depth+1);children.push([key,child]);body.append(child);
   }
   const identity=initial?.record_id||'user-input:'+crypto.randomUUID();
   read=()=>{const value={...(initial||{})};for(const [key,child] of children){const answer=child.readAnswer();if(answer===undefined)delete value[key];else value[key]=answer;}if(schema.properties?.record_id)value.record_id=identity;if(schema.properties?.revision)value.revision=initial?.revision||'1';return value;};
   draft=()=>{try{return read();}catch{return initial;}};
  }
 }else if(schema.type==='array'){
  const list=formElement('div'),add=formElement('button','+ Add '+(itemNames[name]||readableName(name).replace(/s$/,'')));add.type='button';add.className='secondary';body.append(list,add);const rows=[];
  function append(value){const row=formElement('div'),child=generalField(itemNames[name]||readableName(name).replace(/s$/,''),schema.items||{},root,value,depth+1),remove=formElement('button','Remove item');remove.type='button';row.append(child,remove);list.append(row);const item={row,child};rows.push(item);remove.onclick=()=>{rows.splice(rows.indexOf(item),1);row.remove();box.dispatchEvent(new Event('input',{bubbles:true}));};}
  (Array.isArray(initial)?initial:[]).forEach(append);add.onclick=()=>{unknown.checked=false;append(schemaNode(schema.items||{},root).type==='object'?{}:undefined);box.dispatchEvent(new Event('input',{bubbles:true}));};
  read=()=>rows.map(r=>r.child.readAnswer()).filter(v=>v!==undefined);draft=()=>rows.map(r=>r.child.readDraft()).filter(v=>v!==undefined);
 }else{
  const numeric=['number','integer'].includes(schema.type),input=formElement(schema.type==='string'&&!schema.format?'textarea':'input');
  if(input.tagName==='INPUT'){input.type=numeric?'number':schema.format==='date'?'date':schema.format==='date-time'?'datetime-local':'text';if(numeric)input.step=schema.type==='integer'?'1':'any';}
  if(numeric){const limits=[schema.minimum!==undefined?'at least '+schema.minimum:null,schema.exclusiveMinimum!==undefined?'greater than '+schema.exclusiveMinimum:null,schema.maximum!==undefined?'at most '+schema.maximum:null,schema.exclusiveMaximum!==undefined?'less than '+schema.exclusiveMaximum:null].filter(Boolean);if(limits.length)body.append(formElement('small','Allowed: '+limits.join(', ')+'.'));}
  input.setAttribute('aria-label',legend.textContent);input.value=initial??'';if(schema.format==='date-time'&&initial){const d=new Date(initial);if(Number.isFinite(d.getTime()))input.value=new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,19);}body.append(input);
  if(/(_mm|_kg|_deg|_seconds)$/.test(name))body.append(formElement('small','Unit: '+name.split('_').at(-1)));
  if(schema.format==='date-time')body.append(formElement('small','Enter local date and time; it will be stored with its time zone.'));
  const displayedInitial=input.value;
  read=()=>{if(input.value==='')return undefined;if(schema.format==='date-time'&&initial!==undefined&&input.value===displayedInitial)return initial;let value=numeric?Number(input.value):input.value;
   if(numeric&&(!Number.isFinite(value)||schema.type==='integer'&&!Number.isSafeInteger(value)||schema.minimum!==undefined&&value<schema.minimum||schema.exclusiveMinimum!==undefined&&value<=schema.exclusiveMinimum||schema.maximum!==undefined&&value>schema.maximum||schema.exclusiveMaximum!==undefined&&value>=schema.exclusiveMaximum)){input.focus();throw Error(legend.textContent+' Enter a number within the allowed range.');}
   if(schema.format==='date-time'){const date=new Date(value);if(!Number.isFinite(date.getTime()))throw Error('Enter a valid date and time.');value=date.toISOString();}
   return value;};draft=()=>{try{return read();}catch{return input.value;}};
 }
 body.addEventListener('input',()=>{unknown.checked=false;});body.addEventListener('change',()=>{unknown.checked=false;});
 unknown.onchange=()=>{body.hidden=unknown.checked;};body.hidden=unknown.checked;
 // Keep blank scalar controls visible so users can answer directly without first unchecking.
 if(!schema.properties&&schema.type!=='object'&&schema.type!=='array'&&!variants||schema.properties?.record_sha256){body.hidden=false;answerButton.hidden=true;}else answerButton.hidden=!unknown.checked;
 box.readAnswer=()=>unknown.checked?undefined:read();box.readDraft=()=>unknown.checked?undefined:draft();return box;
}
function renderGeneralQuestion(ctx,q,draft){
 const section=formElement('details');section.className='general-question';section.open=!ctx.hasMating&&!$('other-question-fields').children.length;section.append(formElement('summary',stageName(q.owner)+' — answer questions'),formElement('p',q.question));$('other-question-fields').append(section);
 let owner=q.owner,schema=ctx.schemas?.[owner]?.request_schema;
 if(owner==='wi_auto'&&(q.details||[]).some(t=>/search\.(travel_bound|time_budget)|Diagnostic settings/.test(t))){section.append(formElement('p','CAD geometry is connected. The backend proposal search still needs its exploration-distance and time-budget configuration. You do not need to supply CAD IDs, geometry records or reference documents for this issue.'));return;}
 if(owner==='wi_auto'&&(q.details||[]).some(t=>/Supply .*?(frame_id|envelopes|units|interfaces)/.test(t))){section.append(formElement('p','The CAD proposal program is missing its internally prepared geometry, coordinate frame or part-group inputs. This is a backend integration issue. You do not need to enter internal IDs, bounding boxes or program records.'));return;}
 if(owner==='wi_interfaces'){section.append(formElement('p','No answer is required from you for connection query IDs, CAD occurrence IDs, scene data or settings records. These are generated and connected by the backend. This stage needs a backend repair; do not enter placeholder answers.'));return;}
 if(owner==='ops_context'){
  const key=q.id+':reference_documents';
  const initial=draft.general?.[key]??ctx.editInputs.owners?.ops_context?.request?.reference_documents??'unspecified';
  const label=formElement('label','Do you have reference assembly documents?');
  const select=formElement('select');select.id='operation-document-choice';select.setAttribute('aria-label',label.textContent);
  for(const [value,text] of [['unspecified','Choose an answer'],['unavailable_generate','No documents available — generate from CAD and BOM'],['available','I have reference documents (optional)']]){const option=formElement('option',text);option.value=value;select.append(option);}
  select.value=initial;label.append(select);section.append(label,formElement('p','You do not need to provide an existing assembly procedure. With no documents, the system requests a CAD/BOM-based proposal. It will ask separately for any necessary engineering facts it cannot determine.'));
  const node={readAnswer:()=>select.value,readDraft:()=>select.value};ctx.genericFields.push({key,owner,name:'reference_documents',node});
  const fields=formElement('div');fields.className='optional-operation-documents';section.append(fields);
  section.answerFields=fields;
  function update(){fields.hidden=select.value!=='available';section.dataset.noDocuments=String(select.value==='unavailable_generate');}
  select.onchange=()=>{update();$('questions-editor').oninput?.();};update();
 }

 if(owner==='wi_scene'){owner='plan_matcher';schema=ctx.schemas?.[owner]?.request_schema;}
 const data=ctx.editInputs.owners?.[owner]?.request||{};
 const bound=new Set(['context','current_context','engine','owner_sha256','record_id','revision','schema_version','invocation','scene','model','geometry','occurrences','frame_id','envelopes','geometry_receipt','implementation_revision','catalog_version',...(ctx.schemas?.[owner]?.system_fields||[])]);
 let names=[];
 for(const detail of q.details||[]){const match=String(detail).match(/^Supply (.+)$/);if(match)names.push(...match[1].split(',').map(s=>s.trim()));}
 if(q.owner==='wi_scene')names=['associations','quantity_scopes'];
 if(!names.length&&schema)for(const detail of q.details||[]){const field=String(detail).match(/^([a-z_]+)[.:]/)?.[1];if(field&&schema.properties?.[field])names.push(field);}
 for(const name of [...new Set(names)].filter(name=>schema?.properties?.[name]&&!bound.has(name))){
  const key=q.id+':'+name,value=Object.hasOwn(draft.general||{},key)?draft.general[key]:data[name];
  if(owner==='ops_context'&&name==='reference_documents')continue;
  const fieldSchema=schemaNode(schema.properties[name],schema);if(fieldSchema.title==='SettingsSnapshot'||fieldSchema.properties?.geometry_receipt)continue;
  const node=generalField(name,schema.properties[name],schema,value);(section.answerFields||section).append(node);ctx.genericFields.push({key,owner,name,node});
 }
 if(!ctx.genericFields.some(f=>f.key.startsWith(q.id+':'))){
  if(!q.native_question){section.append(formElement('p','This stage reported a technical dependency or validation issue. The backend must resolve it; no complete internal records or placeholder answers are required from you.'));return;}
  const key=q.id+':answer',native=q.native_question;
  const answerSchema={type:native?.expected_type==='number'?'number':native?.expected_type==='boolean'?'boolean':'string',description:native?.expected_unit?'Unit: '+native.expected_unit:undefined};
  const node=generalField('answer',answerSchema,answerSchema,draft.general?.[key]??draft.notes?.[q.id]);section.append(node,formElement('p','This answer is retained for review. This program has not supplied an editable input binding, so it cannot be applied automatically.'));ctx.genericFields.push({key,owner:null,node});
 }
}
