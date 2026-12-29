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

function debitView(line) {
  const ui={kpis:{},priority:{},rejCount:{},nextCount:{},chart:{},drawer:{}};
  const context=vm.createContext({document:{getElementById:id=>ui[id]},line});
  const code=src.slice(src.indexOf('let lines='),src.indexOf('async function load()'));
  vm.runInContext(code+'\nlines=[line];buildDebits();renderKpis();if(debits.length)showDetail(debits[0]);',context);
  return {ui,rows:Array.from(vm.runInContext('debits',context))};
}

test('paid invoice cannot settle scheduled, unknown, cancelled or unpaid debits',()=>{
  const statuses=['completed','scheduled','pending','unpaid','cancelled',undefined,'refunded','declined'];
  const {rows,ui}=debitView({id:'line',paymentStatus:'paid',invoiceStatus:'paid',qontoPaymentGlobalStatus:'paid',
    directDebitInstallments:statuses.map((status,i)=>({status,index:i+1,date:'2099-12-01',amount:196}))});
  assert.deepEqual(rows.map(d=>d.status),['paid','upcoming','processing','waiting','cancelled','upcoming','rejected','rejected']);
  assert.match(ui.kpis.innerHTML,/Montant encaissé<\/span><b>196,00/);
  assert.match(ui.drawer.innerHTML,/Déjà encaissé<\/span><b>196,00/);
});

test('a settled invoice without a debit schedule never creates a fictitious collection',()=>{
  const {rows}=debitView({id:'line',paymentMode:'sepa_direct_debit',paymentStatus:'paid',amountTTC:380});
  assert.equal(rows.length,0);
});

test('a projected duplicate is not an extra payment, installment or row',()=>{
  const {rows,ui}=debitView({id:'line',sepa_payment_plan:{total_installments:1},directDebitInstallments:[
    {index:2,qonto_projection_only:true,status:'completed',amount:380,date:'2026-08-13'},
    {index:1,qonto_direct_debit_collection_id:'bank',status:'completed',amount:380,date:'2026-08-14'}
  ]});
  assert.equal(rows.length,1);
  assert.equal(rows[0].id,'line__1');
  assert.equal(rows[0].total,1);
  assert.equal(rows[0].status,'paid');
  assert.match(ui.kpis.innerHTML,/Montant encaissé<\/span><b>380,00/);
  assert.match(ui.drawer.innerHTML,/Déjà encaissé<\/span><b>380,00/);
});

test('original review indices and confirmed reversals survive hidden projections',()=>{
  const {rows}=debitView({id:'line',paymentStatus:'paid',debitRejectionReview:{treatedIndices:[1]},
    sepa_payment_plan:{total_installments:2,installments:[
      {index:3,qonto_projection_only:true,status:'paid',amount:380},
      {index:1,status:'returned',amount:380},
      {index:2,status:'completed',qonto_collection_status_raw:'refunded',amount:200}
    ]}});
  assert.deepEqual(rows.map(r=>[r.id,r.status]),[['line__1','treated'],['line__2','rejected']]);
});

test('only display positions are compacted when a projection pushes them past the plan',()=>{
  const line={id:'line',sepa_payment_plan:{total_installments:2},directDebitInstallments:[
    {index:1,qonto_projection_only:true,status:'completed',amount:196},
    {index:2,status:'returned',amount:196},
    {index:3,schedule_index:2,status:'completed',is_rejection_retry:true,amount:196},
    {index:4,status:'scheduled',amount:196}
  ]};
  const original=structuredClone(line);
  const {rows}=debitView(line);
  assert.deepEqual(rows.map(d=>[d.idx,d.total,d.id]),[[1,2,'line__1'],[1,2,'line__2'],[2,2,'line__3']]);
  assert.deepEqual(line,original);
  line.sepa_payment_plan.total_installments=5;
  assert.deepEqual(debitView(line).rows.map(d=>d.idx),[2,2,4]);
});
