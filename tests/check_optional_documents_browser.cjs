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


 await until("document.querySelector('#operation-document-choice')");
 assert.equal(await evaluate("document.querySelector('#operation-document-choice').value"),'unspecified');
 await evaluate("const select=document.querySelector('#operation-document-choice');select.value='unavailable_generate';select.dispatchEvent(new Event('change',{bubbles:true}));");
 assert.equal(await evaluate("document.querySelector('.optional-operation-documents').hidden"),true);
 const id=await evaluate('current.revisions[0].id');
 await click('#questions-submit');await until("current.revisions[0].status==='needs_information'");
 assert.equal(await evaluate('current.revisions.length'),1);
 assert.equal(await evaluate('current.revisions[0].id'),id);
 const submitted=await evaluate("api('/api/jobs/'+current.id+'/revisions/'+current.revisions[0].id+'/inputs')");
 assert.equal(submitted.inputs.owners.ops_context.request.reference_documents,'unavailable_generate');
 assert.equal(submitted.inputs.owners.ops_context.request.declarations,undefined);
 assert.equal(submitted.inputs.title,'Original QA inputs');
 assert.deepEqual(errors,[]);
 fs.writeFileSync(path.join(output,'browser-check.json'),JSON.stringify({status:'passed',checks:['no-documents option','document fields optional','disposition persisted in same revision','no fabricated operation declarations','original inputs retained']},null,2));
 await send('Browser.close');console.log('Optional documents browser checks passed.');
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{socket?.close();child.kill();});
