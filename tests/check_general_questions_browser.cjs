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



 await until("document.querySelector('#other-question-fields input[type=datetime-local]')");
 assert.equal(await evaluate("document.querySelector('#mating-fields').hidden"),true);
 assert.equal(await evaluate("document.querySelector('#questions-input')"),null);
 assert.equal(await evaluate("document.querySelector('#questions-submit').disabled"),false);
 assert.ok(await evaluate("document.querySelector('#other-question-fields').textContent.includes('On what date and time')"));
 await evaluate("const e=document.querySelector('#other-question-fields input[type=datetime-local]');e.value='2026-11-29T09:30';e.dispatchEvent(new Event('input',{bubbles:true}));");
 const expected=await evaluate("new Date('2026-11-29T09:30').toISOString()");
 // Exercise the generic renderer for boolean, choice, number and repeatable record inputs.
 const checks=await evaluate(`(()=>{const schema={type:'object',properties:{enabled:{type:'boolean'},method:{enum:['lift','carry']},limit:{type:'integer',minimum:1},items:{type:'array',items:{type:'string'}}}};const value={enabled:false,method:'carry',limit:2,items:['source A']};const n=generalField('test',schema,schema,value);document.body.append(n);const same=JSON.stringify(n.readAnswer())===JSON.stringify(value);const numbers=n.querySelectorAll('input[type=number]');numbers[0].value='0';let rejects=false;try{n.readAnswer()}catch{rejects=true}n.remove();return {same,rejects};})()`);
 assert.deepEqual(checks,{same:true,rejects:true});
 const clear=await evaluate(`(()=>{const schema=questionContext.schemas.workplace_context.request_schema;const n=generalField('scope',schema.properties.scope,schema,undefined);document.body.append(n);const before=n.readAnswer();n.querySelector('.answer-open').click();const opened=!n.querySelector('.answer-value').hidden;const labels=n.textContent;const invisibleUnknowns=[...n.querySelectorAll('input[type=checkbox]')].every(e=>e.hidden);n.remove();return {unknown:before===undefined,opened,invisibleUnknowns,plain:labels.includes('Does this apply to the entire site')};})()`);
 assert.deepEqual(clear,{unknown:true,opened:true,invisibleUnknowns:true,plain:true});
 assert.equal(await evaluate("stageName('module_61')"),'Imported assembly geometry');
 fs.writeFileSync(path.join(output,'general-questions.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64'));
 await click('#questions-submit');await until('current.revisions.length===2');
 const revised=await evaluate('current.revisions.at(-1)');
 const captured=await evaluate(`api('/api/jobs/'+current.id+'/revisions/'+${JSON.stringify(revised.id)}+'/inputs')`);
 assert.equal(captured.inputs.owners.workplace_context.request.as_of,expected);
 assert.equal(captured.inputs.owners.cad_task_mates,undefined);assert.equal(captured.inputs.title,'Original QA inputs');assert.ok(revised.bom_upload_id);
 assert.deepEqual(errors,[]);
 fs.writeFileSync(path.join(output,'browser-check.json'),JSON.stringify({status:'passed',checks:['non-mating clear question','date input and timezone','no JSON editor','submission enabled without mating','exact workplace owner binding','boolean enum numeric array forms','invalid range rejection','unknown omitted','original inputs and BOM preserved'],scope:'Isolated queued-only HTTP fixture and generic form controls'},null,2));
 await send('Browser.close');console.log('General question forms acceptance passed.');
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{socket?.close();child.kill();});
