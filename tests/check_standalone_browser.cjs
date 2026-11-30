/* Actual local Chromium + HTTP + CAD + native rendering acceptance test. */
const fs=require('node:fs'),path=require('node:path'),{spawn}=require('node:child_process'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'), output=process.env.WI_TEST_EVIDENCE||path.join(root,'docs','standalone_visual_check');
const url=process.env.WI_TEST_URL||'http://127.0.0.1:8766';
const cad=process.env.WI_TEST_CAD,chrome=process.env.WI_TEST_CHROMIUM;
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
 assert.equal(await evaluate("document.querySelectorAll('nav [role=tab]').length"),2);
 if(!process.env.WI_TEST_REUSE){
   const previous=await evaluate('current?.id||null');
   const dom=await call('DOM.getDocument');const node=await call('DOM.querySelector',{nodeId:dom.root.nodeId,selector:'#cad-file'});await call('DOM.setFileInputFiles',{nodeId:node.nodeId,files:[cad]});
   await until("document.querySelector('#chosen').textContent.endsWith('.stp') || document.querySelector('#chosen').textContent.endsWith('.step')");
   await click('#import');await until(`current && current.id!==${JSON.stringify(previous)} && current.status==='ready' && !document.querySelector('#workspace').hidden`,360);
 }else{
   await until("current && current.status==='ready' && !document.querySelector('#workspace').hidden",360);
 }
 assert.equal(await evaluate('current.summary.instance_count'),9);
 assert.equal(await evaluate("document.querySelectorAll('#parts input:checked').length"),9);
 fs.writeFileSync(path.join(output,'cad-import.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64'));
 await evaluate("document.querySelector('#manual-editor').open=true");
 await evaluate("steps=[];renderSteps();document.querySelector('#confirm-order').checked=false;document.querySelector('#confirm-text').checked=false;save()");
 const set=async(selector,value)=>evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});e.value=${JSON.stringify(value)};e.dispatchEvent(new Event('input',{bubbles:true}));})()`);
 await set('#title','TEST ONLY — conveyor inspection draft');await set('#author','Browser acceptance test');await set('#scope','QA-only inspection of all nine imported frame occurrences.');await set('#source-notes','Software acceptance test only. No engineering or production instruction approval.');
 await click('#add-step');await set('[data-field=title]','TEST ONLY: identify frame components');await set('[data-field=kind]','inspect');await set('[data-field=method]','QA only: identify the imported frame components against the CAD occurrence list.');
 await evaluate("document.querySelectorAll('[data-occ]').forEach(e=>{e.checked=true;e.dispatchEvent(new Event('input',{bubbles:true}));})");
 await click('#confirm-order');await click('#confirm-text');await click('#generate');await until("!busy && !document.querySelector('#blockers').hidden");
 assert.match(await evaluate("document.querySelector('#blockers').textContent"),/missing tools/);
 for(const category of ['tools','settings','safety','acceptance','readiness']){
   await set(`[data-category=${category}][data-property=disposition]`,'supplied');
   await set(`[data-category=${category}][data-property=text]`,'QA-only authored '+category+' declaration; not for production.');
 }
 await click('#generate');await until("!busy && !document.querySelector('#screen-view').hidden && !document.querySelector('#viewer').hidden");
 await until("document.querySelector('#viewer').contentDocument?.body?.textContent.includes('authored_manual_draft')");
 assert.match(await evaluate("document.querySelector('#viewer').contentDocument.body.textContent"),/QA-only authored acceptance/);
 const saved=await evaluate("current.revisions.find(r=>r.id===document.querySelector('#view-revision').value)");
 assert.equal(saved.status,'draft_pending_checks');assert.equal(saved.preview_only,true);assert.equal(saved.coordinator_scope.requested_completion,'blocked');
 assert.match(await evaluate("document.querySelector('#view-status').textContent"),/Screen\/print checks pending/);
 assert.match(await evaluate("document.querySelector('#viewer').contentDocument.body.textContent"),/No production release/);
 const downloaded=await evaluate("(async()=>{const r=await fetch(document.querySelector('#download-json').href);return {status:r.status,data:await r.json()};})()");assert.equal(downloaded.status,200);assert.equal(downloaded.data.recipe.origin,'manual_worksheet');
 await until('window.scrollY===0');
 fs.writeFileSync(path.join(output,'work-instructions.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64'));
 await call('Page.reload');await until("typeof current!=='undefined' && current?.status==='ready' && steps.length===1");
 assert.equal(await evaluate("document.querySelector('[data-field=title]').value"),'TEST ONLY: identify frame components');
 await click('#tab-view');await until("!document.querySelector('#viewer').hidden");
 await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
 assert.ok(await evaluate('document.documentElement.scrollWidth <= window.innerWidth+1'),'Mobile layout must not overflow');
 fs.writeFileSync(path.join(output,'mobile.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64'));
 assert.deepEqual(errors,[]);
 fs.writeFileSync(path.join(output,'browser-check.json'),JSON.stringify({status:'passed',instance_count:9,import_mode:process.env.WI_TEST_REUSE?'existing real import':'browser file upload',checks:['two tabs','real STEP import','source occurrences','native missing-content rejection','native draft rendering','download JSON','reload persistence','mobile width','no runtime errors'],test_scope:'Authored test draft only; no physical assembly approval'},null,2));
 console.log('Standalone browser acceptance passed: real conveyor import, blocked incomplete draft, native rendering, downloads, persistence and mobile layout.');
 await send('Browser.close');
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{if(socket)socket.close();child.kill();});
