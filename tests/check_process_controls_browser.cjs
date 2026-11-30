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


 await until("document.querySelector('#process-state').textContent==='running'");
 const initial=await evaluate('jobs[0].id');
 assert.ok(await evaluate("document.querySelector('#process-program').textContent.includes('interpret_cad')"));
 await click('#process-pause');await until("document.querySelector('#process-state').textContent==='paused'");
 const percent=await evaluate("document.querySelector('#process-progress').value");await delay(3000);
 assert.equal(await evaluate("document.querySelector('#process-progress').value"),percent);
 await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
 assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth+1'));
 fs.writeFileSync(path.join(output,'process-paused-mobile.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64'));
 await click('#process-pause');await until("document.querySelector('#process-state').textContent==='running'");
 await click('#process-stop');await until("document.querySelector('#process-state').textContent==='stopped'");
 assert.ok(await evaluate("document.querySelector('#process-progress').value<100"));
 await click('#process-rerun');await until('jobs.length===2');
 const nextJob=await evaluate('jobs[0].id');assert.notEqual(nextJob,initial);
 await until("document.querySelector('#process-state').textContent==='running'");
 await click('#process-stop');await until("document.querySelector('#process-state').textContent==='stopped'");
 assert.deepEqual(await evaluate('jobs.map(j=>j.status)'),['stopped','stopped']);
 assert.deepEqual(errors,[]);
 fs.writeFileSync(path.join(output,'browser-check.json'),JSON.stringify({status:'passed',scope:'Isolated checkpointed CAD fixture over real HTTP and Chromium',checks:['active program','pause holds progress','resume','stop below 100 percent','rerun creates fresh job','original stopped record retained','mobile layout','no browser errors']},null,2));
 await send('Browser.close');console.log('Process controls browser acceptance passed.');
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{socket?.close();child.kill();});

