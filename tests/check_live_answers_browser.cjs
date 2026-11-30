/* Missing-input popup against isolated local HTTP fixtures; native rerun stays queued. */
const fs=require('node:fs'),path=require('node:path'),{spawn}=require('node:child_process'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'), output=process.env.WI_TEST_EVIDENCE||path.join(root,'docs','standalone_visual_check');
const url=process.env.WI_TEST_URL||'http://127.0.0.1:8766';
const cad='unused',chrome=process.env.WI_TEST_CHROMIUM;
if(!cad||!chrome)throw Error('Set WI_TEST_CAD and WI_TEST_CHROMIUM. Use a separate QA data directory.');
fs.mkdirSync(output,{recursive:true});
const profile=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'wi-standalone-browser-'));
const child=spawn(chrome,['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--remote-debugging-port=0','--user-data-dir='+profile],{windowsHide:true});
let socket;const pending=new Map();let next=0;const errors=[];const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function main(){
 const ws=await new Promise((resolve,reject)=>{let log='';const timer=setTimeout(()=>reject(Error('Chromium timeout')),25000);child.stderr.on('data',b=>{log+=b;const m=log.match(/DevTools listening on (ws:\/\/[^\s]+)/);if(m){clearTimeout(timer);resolve(m[1]);}});child.on('error',reject);});
 socket=new WebSocket(ws);await new Promise((r,j)=>{socket.onopen=r;socket.onerror=j;});
 socket.onmessage=e=>{const value=JSON.parse(e.data);if(value.method==='Runtime.exceptionThrown')errors.push(value.params);if(value.id){const item=pending.get(value.id);pending.delete(value.id);value.error?item.reject(Error(JSON.stringify(value.error))):item.resolve(value.result);}};
 const send=(method,params={},sessionId)=>new Promise((resolve,reject)=>{const id=++next;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})}));});
 const target=await send('Target.createTarget',{url:'about:blank'});const attach=await send('Target.attachToTarget',{targetId:target.targetId,flatten:true});const call=(m,p={})=>send(m,p,attach.sessionId);
 const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 const until=async(expression,seconds=30)=>{for(let i=0;i<seconds*4;i++){if(await evaluate(expression))return;await delay(250);}throw Error('Timeout: '+expression);};
 const click=selector=>evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
 await call('Page.enable');await call('Runtime.enable');await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
 await call('Page.navigate',{url});await until("document.querySelector('#cad-file') && typeof token==='string' && token.length>0");


 await until("document.querySelector('#input-questions').open");
 assert.equal(await evaluate('current.revisions[0].status'),'waiting_for_input');
 await until("!document.querySelector('#questions-editor').hidden && document.querySelector('#mate-contact_tolerance_mm')");
 assert.equal(await evaluate("document.querySelector('#questions-submit').textContent"),'Submit answers and continue');
 await evaluate("document.querySelector('#mate-contact_tolerance_mm').value='0.1';document.querySelector('#mate-contact_tolerance_mm').dispatchEvent(new Event('input',{bubbles:true}))");
 await click('#questions-draft');assert.equal(await evaluate('current.revisions.length'),1);
 assert.equal(await evaluate("document.querySelector('#input-questions').open"),false);
 await evaluate('showRevision()');await delay(100);
 assert.equal(await evaluate("document.querySelector('#input-questions').open"),false);
 await click('#answer-questions');await until("document.querySelector('#input-questions').open");
 await until("!document.querySelector('#questions-editor').hidden && document.querySelector('#mate-contact_tolerance_mm')");
 assert.equal(await evaluate("document.querySelector('#mate-contact_tolerance_mm').value"),'0.1');
 await evaluate("document.querySelector('#mate-contact_tolerance_mm').value='0.2'");
 // Add a later blocker to the isolated browser response to exercise refresh during editing.
 await evaluate(`window.originalQuestionApi=api;api=async function(path,options){const r=await originalQuestionApi(path,options);if(path.endsWith('/questions'))r.questions.push({id:'later',owner:'handling_context',question:'Supply handling task',details:['Later missing fact']});return r;};current.revisions[0].stages.push({owner:'handling_context',status:'needs_information',missing:['Later missing fact']});showRevision();`);
 await until("document.querySelector('#questions-list').textContent.includes('Later missing fact')");
 assert.equal(await evaluate("document.querySelector('#mate-contact_tolerance_mm').value"),'0.2');
 const settings={contact_tolerance_mm:0.1,proximity_mm:1,angular_tolerance_deg:0.5,axis_tolerance_mm:0.1,radial_clearance_max_mm:0.1,penetration_volume_tolerance_mm3:0.01,minimum_overlap_mm:0.1,max_instance_pairs:100,max_face_pairs:100,max_records:100000};
 await evaluate(`for(const [k,v] of Object.entries(${JSON.stringify(settings)}))document.querySelector('#mate-'+k).value=v;`);
 await click('#questions-submit');await until("current.revisions[0].status==='needs_information'");
 const submitted=await evaluate("api('/api/jobs/'+current.id+'/revisions/'+current.revisions[0].id+'/inputs')");
 assert.deepEqual(submitted.inputs.owners.cad_task_mates.request.settings,settings);
 assert.equal(await evaluate('current.revisions.length'),1);
 assert.equal(await evaluate('current.revisions[0].progress_percent'),28);
 assert.equal(await evaluate('current.revisions[0].answer_history.length'),1);
 fs.writeFileSync(path.join(output,'running-questions.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64'));
 assert.deepEqual(errors,[]);
 fs.writeFileSync(path.join(output,'browser-check.json'),JSON.stringify({status:'passed',checks:['popup while running','prepare and save answers during run','answers persisted in same revision','same stage resumed','completed progress retained','no repeated popup for same gaps','reopen saved answers','later gaps refresh without losing edits','no browser exceptions'],scope:'Isolated local HTTP fixture; later-gap browser response fixture'},null,2));
 await send('Browser.close');console.log('Live stage resume browser checks passed.');
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{socket?.close();child.kill();});
