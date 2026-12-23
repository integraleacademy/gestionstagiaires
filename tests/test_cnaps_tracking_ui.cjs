const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const source=fs.readFileSync('templates/admin_cnaps_tracking.html','utf8').match(/<script>([\s\S]*?)<\/script>/)[1];
const card=fs.readFileSync('static/js/cnaps-card.js','utf8');
const flush=()=>new Promise(resolve=>setImmediate(resolve));
function runtime(boxes=[],reviews=[]){
  const context=vm.createContext({
    document:{querySelectorAll:s=>s==='[data-card-pro-followup]'?boxes:s==='[data-cnaps-cassandre]'?reviews:[],getElementById:()=>null,addEventListener:()=>{}},
    window:{cnapsRead(){throw new Error('unexpected request');}},URLSearchParams,queueMicrotask:()=>{},
    setTimeout,clearTimeout
  });
  vm.runInContext(card,context);
  vm.runInContext(source,context);
  vm.runInContext('cnapsFollowupQueue.delayMs=0;',context);
  return context;
}
test('Cassandre checkbox saves the requested value and restores the last confirmed state after a failure',async()=>{
  const status={textContent:''},requests=[];
  const checkbox={
    dataset:{cnapsCassandre:'row-token'},checked:false,defaultChecked:false,disabled:false,
    closest:()=>({querySelector:()=>status}),
    addEventListener(event,handler){this[event]=handler;}
  };
  const context=runtime([], [checkbox]);
  context.fetch=async (url,options)=>{
    requests.push([url,options.method,JSON.parse(options.body)]);
    if(requests.length===2)throw new Error('offline');
    return {ok:true,json:async()=>({ok:true,seen:JSON.parse(options.body).seen})};
  };
  checkbox.checked=true;
  const pending=checkbox.change();
  assert.equal(checkbox.disabled,true);
  await checkbox.change();
  await pending;
  assert.deepEqual(requests,[['/api/admin/cnaps-tracking/seen-by-cassandre','POST',{token:'row-token',seen:true}]]);
  checkbox.checked=false;
  await checkbox.change();
  assert.equal(checkbox.checked,true);
  assert.equal(checkbox.disabled,false);
  assert.match(status.textContent,/Enregistrement impossible/);
  checkbox.checked=false;
  await checkbox.change();
  assert.equal(checkbox.defaultChecked,false);
  assert.equal(status.textContent,'');
});
function box(name,{hidden=false,saved=null,nub='1234567'}={}){
  const result={textContent:'Aucune vérification enregistrée',innerHTML:'',className:''};
  const message={textContent:''},date={textContent:''};
  const retry={hidden:!nub, addEventListener(event,fn){this.click=fn;}};
  const row={style:{display:hidden?'none':''}};
  return {name,result,date,message,retry,row,getAttribute:key=>({'data-nom':name,'data-prenom':'Test','data-nub':nub,'data-tracking-id':name,'data-cnaps-snapshot':JSON.stringify(saved)})[key],querySelector:key=>({'[data-card-pro-result]':result,'[data-card-pro-message]':message,'[data-card-pro-date]':date,'[data-cnaps-retry]':retry})[key],closest:()=>row};
}
test('opening the tracking page renders saved results and dates without queueing external checks',async()=>{
  const cached=box('cached',{saved:{check_status:'success',checked_at:'2026-09-19T10:00:00Z',active_titles:[{display_status:'AP A3P ACTIF'}]}});
  const unchecked=box('unchecked'),missing=box('missing',{nub:''});
  const context=runtime([cached,unchecked,missing]);
  await flush();
  assert.match(cached.result.innerHTML,/AP A3P ACTIF/);
  assert.match(cached.date.textContent,/19\/09\/2026/);
  assert.equal(cached.message.textContent,'');
  assert.equal(unchecked.result.textContent,'Aucune vérification enregistrée');
  assert.match(missing.result.innerHTML,/NUB absent/);
  assert.equal(vm.runInContext('cnapsFollowupQueue.lastStart',context),0);
  const requests=[];
  context.window.cnapsRead=async url=>{
    requests.push(new URL(url,'https://example.test'));
    return {ok:true,json:async()=>({ok:true,check_status:'success',checked_at:'2026-11-12T10:00:00Z',active_titles:[]})};
  };
  unchecked.retry.click();
  await flush();
  assert.equal(requests.length,1);
  assert.equal(requests[0].searchParams.get('nom'),'unchecked');
  assert.equal(requests[0].searchParams.get('cache'),'bypass');
  assert.match(unchecked.result.innerHTML,/Aucun titre CNAPS trouvé/);
  assert.match(unchecked.date.textContent,/12\/11\/2026/);
});
test('a failing manual check retains the last result and date and enables retry',async()=>{
  const saved=box('saved',{saved:{check_status:'success',checked_at:'2026-09-19T10:00:00Z',active_titles:[{display_status:'AP A3P ACTIF'}]}});
  const context=runtime([saved]);
  context.window.cnapsRead=async()=>{throw new Error('timeout');};
  saved.retry.click();
  await flush();
  assert.match(saved.result.innerHTML,/AP A3P ACTIF/);
  assert.match(saved.date.textContent,/19\/09\/2026/);
  assert.match(saved.message.textContent,/actualisation impossible/);
  assert.equal(saved.retry.disabled,false);
});
test('list, trainee and ADEF cards start external work only on demand and share a pending refresh',async()=>{
  const context=runtime();
  let calls=0,resolve;
  context.window.cnapsRead=url=>{
    calls++;
    assert.equal(new URL(url,'https://example.test').searchParams.get('nub'),'1234567');
    return new Promise(done=>{resolve=done;});
  };
  const data={dataset:{nom:'Test',prenom:'Jean',nub:'1234567',cnapsSnapshot:'{"check_status":"success","active_titles":[]}',cnapsCheckedAt:'2026-09-22T10:00:00Z'}};
  const button={addEventListener(_,handler){this.click=handler;}},message={},date={};
  data.querySelector=key=>({'[data-card-pro-refresh]':button,'[data-card-pro-message]':message,'[data-card-pro-date]':date})[key];
  const renders=[];
  const wait=context.window.cnapsCards.bind(data,result=>renders.push(result));
  assert.equal(calls,0);
  assert.equal(renders.length,1);
  assert.match(date.textContent,/22\/09\/2026/);
  button.click();button.click();
  assert.equal(calls,1);
  assert.equal(button.disabled,true);
  resolve({ok:false,json:async()=>({ok:false})});
  await wait();
  assert.equal(renders.length,1);
  assert.match(date.textContent,/22\/09\/2026/);
  assert.equal(button.disabled,false);
  assert.match(message.textContent,/Actualisation impossible/);
});
test('an upstream NUB is visible without any title and survives a failed title check', async () => {
  const context = runtime();
  const number = {}, result = {}, message = {}, date = {};
  const button = {addEventListener(event, handler) { this.click = handler; }};
  const elements = {
    '[data-card-pro-refresh]': button, '[data-card-pro-message]': message,
    '[data-card-pro-date]': date, '[data-card-pro-nub]': number,
    '[data-card-pro-result], [data-trainee-card-pro-result]': result
  };
  const box = {dataset: {nub: '', nubUrl: '/source', nom: 'TEST'}, querySelector: selector => elements[selector]};
  let calls = 0;
  context.window.cnapsRead = async url => {
    calls++;
    if (url !== '/source') throw new Error('directory unavailable');
    return {ok: true, json: async () => ({ok: true, nub: '0123456', snapshot: {result: null}})};
  };
  const wait = context.window.cnapsCards.bind(box, () => assert.fail('No title to render'));
  await wait();
  assert.equal(calls, 1);
  assert.equal(number.textContent, 'NUB : 0123456');
  assert.equal(result.textContent, 'Aucune vérification enregistrée');
  button.click();
  await wait();
  assert.equal(number.textContent, 'NUB : 0123456');
  assert.match(message.textContent, /Actualisation impossible/);
});
test('visible manually requested dossiers have priority over hidden requests',async()=>{
  const context=runtime(),pending=[],order=[];
  context.window.cnapsRead=url=>{
    order.push(new URL(url,'https://example.test').searchParams.get('nom'));
    return new Promise(resolve=>pending.push(resolve));
  };
  context.boxes=[box('first'),box('hidden',{hidden:true}),box('searched')];
  vm.runInContext('cnapsFollowupQueue.maxActive=1;boxes.forEach(box=>enqueueCnapsFollowup(box));',context);
  await flush();assert.deepEqual(order,['first']);
  pending[0]({ok:true,json:async()=>({ok:true,check_status:'success',active_titles:[]})});
  await flush();assert.deepEqual(order,['first','searched']);
});
test('the external status scheduler paces checks, waits for completion and pauses in the background',async()=>{
  const template=fs.readFileSync('templates/admin_trainees.html','utf8');
  const start=template.indexOf('  function scheduleExternalStatusChecks()');
  const end=template.indexOf('  {% if not is_read_only %}scheduleExternalStatusChecks();',start);
  const scheduler=template.slice(start,end);
  for(const count of [2,250]){
    const rows=Array.from({length:count},(_,i)=>({id:i,isConnected:true,querySelector(){return {};} }));
    let visibility,now,finish;
    const timers=new Map(),requests=[];
    const document={hidden:false,querySelectorAll(){return rows;},addEventListener(_,fn){visibility=fn;}};
    const sandbox={document,setTimeout(fn,delay){const id=Symbol();timers.set(id,{fn,delay});return id;},
      clearTimeout(id){timers.delete(id);},refreshExternalForRow(row,automatic){
        requests.push([row.id,automatic]);
        return new Promise(done=>{finish=done;});
      }};
    vm.runInNewContext(scheduler+'\nscheduleExternalStatusChecks();',sandbox);
    assert.equal(timers.size,1);
    const timer=()=>[...timers.values()][0];
    const pop=()=>{now=timer();timers.clear();return now.fn();};
    assert.equal(timer().delay,60000);
    assert.equal(requests.length,0);
    document.hidden=true;visibility();
    assert.equal(timers.size,0);
    document.hidden=false;visibility();
    assert.equal(timer().delay,60000);
    const completion=pop();
    assert.deepEqual(requests,[[0,true]]);
    visibility();
    assert.equal(timers.size,0);
    finish();await completion;
    assert.equal(timer().delay,Math.max(5000,900000/count));
    const next=pop();
    assert.deepEqual(requests,[[0,true],[1,true]]);
    document.hidden=true;visibility();finish();await next;
    assert.equal(timers.size,0);
  }
});

function traineeSheet({automatic = false, canWrite = true, read}){
  const sheet = fs.readFileSync('static/js/trainee-sheet.js', 'utf8');
  const start = sheet.indexOf('  const contactDebounce =');
  const end = sheet.indexOf('  setupContactAutosave({\n    inputId: "editPhone"', start);
  assert.ok(start > 0 && end > start);
  const badge = {textContent:'CNAPS : ACCEPTÉ'};
  const feedback = {};
  const history = {
    entries:[{textContent:'ACCEPTÉ · 01/06/2026'}],
    querySelectorAll(){ return this.entries.map(() => ({remove:()=>this.entries.pop()})); },
    append(item){ this.entries.push(item); }
  };
  const button = {
    closest:()=>({querySelector:selector=>selector==='.cnaps'?badge:history}),
    addEventListener(event, handler){this[event]=handler;},
    hasAttribute:()=>automatic
  };
  const input = {addEventListener(event,handler){this[event]=handler;}};
  const ids = {btnRefreshCnaps:button,cnapsFeedback:feedback,editFirstName:input};
  const writes = [];
  vm.runInNewContext(sheet.slice(start,end), {
    document:{getElementById:id=>ids[id] || null,createElement:()=>({})},
    sheetContext:{sessionId:'S',traineeId:'T',canWrite},
    window:{cnapsRead:read},
    fetch:async (...args)=>writes.push(args),
    setTimeout:()=>1,clearTimeout:()=>{}
  });
  return {button,badge,history,feedback,input,writes};
}

test('failed CNAPSV3 refresh leaves an existing trainee status and history intact', async () => {
  const ui = traineeSheet({read:async()=>({ok:false,status:502,json:async()=>({ok:false})})});
  await ui.button.click();
  assert.equal(ui.badge.textContent,'CNAPS : ACCEPTÉ');
  assert.deepEqual(ui.history.entries,[{textContent:'ACCEPTÉ · 01/06/2026'}]);
  assert.match(ui.feedback.textContent,/indisponible/);
  assert.equal(ui.button.disabled,false);
  assert.deepEqual(ui.writes,[]);
});

test('unknown status uses an authenticated registration check without rewriting from the browser',async()=>{
  const calls=[];
  const read=async(url,options)=>{
    calls.push([url,options.method]);
    return {ok:true,status:200,json:async()=>({ok:true,cnaps_status:'TRANSMIS',cnaps_changed:true,
      cnaps_history:[{status:'TRANSMIS',date:'02/06/2026'}]})};
  };
  const ui=traineeSheet({automatic:true,read});
  await flush();
  assert.deepEqual(calls,[['/api/sessions/S/stagiaires/T/refresh-external?cnaps_only=1&automatic=1','POST']]);
  assert.equal(ui.badge.textContent,'CNAPS : TRANSMIS');
  assert.equal(ui.badge.className,'cnaps cnaps-transmis');
  assert.equal(ui.history.entries[0].textContent,'TRANSMIS · 02/06/2026');
  assert.deepEqual(ui.writes,[]);
  traineeSheet({automatic:true,canWrite:false,read});
  ui.input.input();
  await ui.button.click();
  assert.match(ui.feedback.textContent,/sauvegarde/);
  assert.equal(calls.length,1);
});
