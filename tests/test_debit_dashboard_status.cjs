const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../templates/admin_direct_debits.html'), 'utf8');
function dashboard(reply) {
  const ui = {lastSync:{}, syncBtn:{}, refreshBtn:{}};
  const context = vm.createContext({
    $:id=>ui[id], lines:[], buildDebits(){}, fillFilters(){}, compute(){}, toast(){},
    fetch: async()=>({ok:reply.ok,json:async()=>reply}),
  });
  vm.runInContext(src.slice(src.indexOf('async function load()'),src.indexOf('function toast(')),context);
  return {ui,context};
}
test('loading local rows is not a Qonto confirmation',async()=>{
  const {ui,context}=dashboard({ok:true,lines:[]});
  await context.load();
  assert.match(ui.lastSync.textContent,/Chargement local/);
});
for (const [label,reply,expected] of [
  ['failure',{ok:false},/Échec/],
  ['partial',{ok:true,failed_count:2,errors:[{},{}]},/partielle.*2/],
  ['partial without count',{ok:true,errors:[{}]},/partielle.*1/],
  ['verified',{ok:true,failed_count:0,synced_count:3},/Qonto.*3/],
]) test(label,async()=>{
  const {ui,context}=dashboard(reply);
  await context.sync();
  assert.match(ui.lastSync.textContent,expected);
  assert.equal(ui.syncBtn.disabled,false);
});
