const fs=require('node:fs'),path=require('node:path'),{spawn}=require('node:child_process'),assert=require('node:assert/strict');
const url=process.env.WI_REVIEW_URL,chrome=process.env.WI_TEST_CHROMIUM;
const output=path.resolve(process.env.WI_REVIEW_CHECK_OUTPUT||'docs/review_draft_visual_check');fs.mkdirSync(output,{recursive:true});
const profile=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'wi-review-browser-'));
const child=spawn(chrome,['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--remote-debugging-port=0','--user-data-dir='+profile],{windowsHide:true});
let socket;const pending=new Map();let next=0;
async function main(){
 const ws=await new Promise((resolve,reject)=>{let log='';const timer=setTimeout(()=>reject(Error('Chrome timeout')),25000);child.stderr.on('data',b=>{log+=b;const m=log.match(/DevTools listening on (ws:\/\/[^\s]+)/);if(m){clearTimeout(timer);resolve(m[1]);}});child.on('error',reject);});
 socket=new WebSocket(ws);await new Promise((r,j)=>{socket.onopen=r;socket.onerror=j;});
 socket.onmessage=e=>{const v=JSON.parse(e.data);if(v.id){const p=pending.get(v.id);pending.delete(v.id);v.error?p.reject(Error(JSON.stringify(v.error))):p.resolve(v.result);}};
 const send=(method,params={},sessionId)=>new Promise((resolve,reject)=>{const id=++next;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})}));});
 const target=await send('Target.createTarget',{url:'about:blank'}),attach=await send('Target.attachToTarget',{targetId:target.targetId,flatten:true});
 const call=(m,p={})=>send(m,p,attach.sessionId);
 const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await call('Page.enable');await call('Runtime.enable');await call('Page.navigate',{url});
 if(process.env.WI_WELD_EDITOR){
  for(let i=0;i<120;i++){if(await evaluate("typeof current!=='undefined'&&current?.revisions?.length"))break;await new Promise(r=>setTimeout(r,250));}
  await evaluate("loadJob('566bd7577ff94d399ee8805d622cc18b')");
  await evaluate("document.querySelector('#tab-view').click();document.querySelector('#view-revision').value='12b962342d9a415aa857444d3792fd3b';showRevision()");
  for(let i=0;i<120;i++){if(await evaluate("document.querySelectorAll('#weld-rows fieldset').length===10"))break;await new Promise(r=>setTimeout(r,250));}
  assert.equal(await evaluate("document.querySelectorAll('#weld-rows fieldset').length"),10);
  assert.equal(await evaluate("document.querySelector('#weld-editor').hidden"),false);
  assert.equal(await evaluate("document.querySelector('#input-questions').open"),false);
  for(const width of [1280,390]){
   await call('Emulation.setDeviceMetricsOverride',{width,height:1000,deviceScaleFactor:1,mobile:false});
   await evaluate("document.querySelector('#weld-editor').scrollIntoView()");
   assert.ok(await evaluate('document.documentElement.scrollWidth<=window.innerWidth'),`Editor overflow at ${width}`);
   const shot=await call('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(output,`weld-editor-${width}.png`),Buffer.from(shot.data,'base64'));
  }
  await call('Page.navigate',{url:await evaluate("document.querySelector('#viewer').src")});
 }
 if(process.env.WI_NO_DOCUMENTS){
  for(let i=0;i<120;i++){if(await evaluate("typeof current!=='undefined'&&current?.revisions?.length"))break;await new Promise(r=>setTimeout(r,250));}
  await evaluate("loadQuestions(current.revisions.at(-1),true)");
  assert.equal(await evaluate("document.querySelector('#input-questions').open"),false);
  fs.writeFileSync(path.join(output,'answered-popup-check.json'),JSON.stringify({status:'passed',check:'Saved no-documents answer does not reopen a question while generation continues'},null,2));
  await send('Browser.close');console.log('Saved no-documents popup check passed');return;
 }
 if(process.env.WI_REVIEW_UI){
  for(let i=0;i<120;i++){if(await evaluate("document.querySelector('#viewer')?.getAttribute('src')"))break;await new Promise(r=>setTimeout(r,250));}
  await evaluate("document.querySelector('#input-questions').close();document.querySelector('#tab-view').click()");
  assert.equal(await evaluate("document.querySelector('#viewer').hidden"),false);
  assert.equal(await evaluate("document.querySelector('#print').disabled"),false);
  assert.equal(await evaluate("document.querySelector('#open-draft').hidden"),false);
  assert.ok(await evaluate("document.querySelector('#view-status').textContent.includes('Engineering-review draft available')"));
  const artifact=await evaluate("document.querySelector('#viewer').src");
  await call('Page.navigate',{url:artifact});
 }
 for(let i=0;i<120;i++){if(await evaluate("document.body?.textContent.includes('NOT RELEASED FOR PRODUCTION')"))break;await new Promise(r=>setTimeout(r,250));}
 assert.ok(await evaluate("document.body.textContent.includes('NOT RELEASED FOR PRODUCTION')"));
 if(process.env.WI_WELD_EDITOR){
  assert.equal(await evaluate("Array.from(document.querySelectorAll('tr')).filter(r=>['Tooling','Support','Safety'].includes(r.querySelector('th')?.textContent)).length"),57);
  assert.ok(await evaluate("Array.from(document.querySelectorAll('tr')).filter(r=>['Tooling','Support','Safety'].includes(r.querySelector('th')?.textContent)).every(r=>r.querySelector('td').textContent==='')"));
  assert.ok(await evaluate("document.body.textContent.includes('19. W10')"));
 }
 if(process.env.WI_WELD_DECLARATION){
  assert.ok(await evaluate("document.body.textContent.includes('0.25 inch (6.35 mm)')"));
  assert.equal(await evaluate("Array.from(document.querySelectorAll('tr')).filter(r=>['Tooling','Support','Safety'].includes(r.querySelector('th')?.textContent)).length"),27);
  assert.ok(await evaluate("Array.from(document.querySelectorAll('tr')).filter(r=>['Tooling','Support','Safety'].includes(r.querySelector('th')?.textContent)).every(r=>r.querySelector('td').textContent==='')"));
 }
 for(const width of [1280,390]){
  await call('Emulation.setDeviceMetricsOverride',{width,height:1000,deviceScaleFactor:1,mobile:false});
  assert.ok(await evaluate('document.documentElement.scrollWidth<=window.innerWidth'),`Overflow at ${width}`);
  const shot=await call('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(output,`review-${width}.png`),Buffer.from(shot.data,'base64'));
 }
 const headings=await evaluate("Array.from(document.querySelectorAll('h2')).map(e=>e.textContent)");
 fs.writeFileSync(path.join(output,'browser-check.json'),JSON.stringify({status:'passed',url,headings,checks:['review status visible','no horizontal overflow at desktop/mobile','native candidate steps readable']},null,2));
 await send('Browser.close');console.log(JSON.stringify({status:'passed',headings}));
}
main().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{socket?.close();child.kill();});
