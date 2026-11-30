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


 await until("document.querySelector('#mate-contact_tolerance_mm')");
 const parent=await evaluate('current.revisions[0].id');
 assert.equal(await evaluate("document.querySelectorAll('[data-mating]').length"),10);
 assert.equal(await evaluate("document.querySelector('#questions-input')"),null);
 assert.equal(await evaluate("document.querySelector('#mate-contact_tolerance_mm').value"),'');
 assert.equal(await evaluate("document.querySelector('#mate-max_records').value"),'100000');
 await click('#questions-submit');assert.equal(await evaluate('current.revisions.length'),1);
 assert.ok(await evaluate("document.querySelector('#questions-error').textContent.includes('largest gap')"));
 const settings={contact_tolerance_mm:0.1,proximity_mm:1,angular_tolerance_deg:0.5,axis_tolerance_mm:0.1,radial_clearance_max_mm:0.2,penetration_volume_tolerance_mm3:0,minimum_overlap_mm:0.5,max_instance_pairs:36,max_face_pairs:1000,max_records:100000};
 await evaluate(`for(const [k,v] of Object.entries(${JSON.stringify(settings)})){const e=document.querySelector('#mate-'+k);e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));}`);
 await evaluate("document.querySelector('#mate-proximity_mm').value=0.01");await click('#questions-submit');
 assert.ok(await evaluate("document.querySelector('#questions-error').textContent.includes('at least')"));
 await evaluate("document.querySelector('#mate-proximity_mm').value=1;document.querySelector('#mate-angular_tolerance_deg').value=10");await click('#questions-submit');
 assert.equal(await evaluate('current.revisions.length'),1);
 await evaluate("document.querySelector('#mate-angular_tolerance_deg').value=0.5");
 await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
 assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth+1'));
 fs.writeFileSync(path.join(output,'mating-fields-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64'));
 await click('#questions-later');await click('#answer-questions');await until("document.querySelector('#input-questions').open && !document.querySelector('#questions-editor').hidden");
 assert.equal(await evaluate("document.querySelector('#mate-contact_tolerance_mm').value"),'0.1');
 await click('#questions-submit');await until('current.revisions.length===2');
 const revised=await evaluate('current.revisions.at(-1)');assert.equal(revised.parent_revision_id,parent);assert.ok(revised.bom_upload_id);
 const captured=await evaluate(`api('/api/jobs/'+current.id+'/revisions/'+${JSON.stringify(revised.id)}+'/inputs')`);
 assert.deepEqual(captured.inputs.owners.cad_task_mates.request.settings,settings);
 assert.equal(captured.inputs.title,'Original QA inputs');assert.equal(await evaluate('current.revisions[0].status'),'needs_information');
 await click('#tab-import');await click('#generate');await until("document.querySelector('#input-questions').open");await click('#questions-edit');assert.equal(await evaluate("document.querySelector('#manual-editor').open"),true);
 assert.deepEqual(errors,[]);
 fs.writeFileSync(path.join(output,'browser-check.json'),JSON.stringify({status:'passed',scope:'Typed mating fields with queued-only native rerun fixture; values are test examples, not conveyor recommendations',checks:['automatic fields','no JSON editor','blank missing engineering values','native max_records default','required numeric values','proximity relationship','angular upper bound','saved draft','exact native settings submission','original inputs and BOM preserved','mobile layout','no browser exceptions']},null,2));
 await send('Browser.close');console.log('Typed mating form acceptance passed.');
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{socket?.close();child.kill();});
