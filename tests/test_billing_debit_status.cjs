const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../templates/admin_direct_debits.html'), 'utf8');
const ctx = vm.createContext({});
vm.runInContext(source.slice(source.indexOf('function normStatus('),source.indexOf('function badge(')),ctx);

test('a debit requires its own confirmed payment, irrespective of the parent invoice',()=>{
  for(const raw of ['unpaid','partially_paid','pending','scheduled','unsettled','']){
    assert.notEqual(ctx.normStatus(raw,'2099-01-01',{paymentStatus:'paid',invoiceStatus:'paid'},''),'paid');
  }
  assert.equal(ctx.normStatus('completed','',{},''),'paid');
  assert.equal(ctx.normStatus('returned','',{invoiceStatus:'paid'},''),'rejected');
  assert.equal(ctx.normStatus('cancelled','',{invoiceStatus:'paid'},''),'cancelled');
});
test('pending and inactive mandates do not qualify as signed',()=>{
  for(const state of ['inactive','invalid','pending_signature','pending_mandate_signature','unsigned','expired']){
    assert.notEqual(ctx.mandateStatus({mandateStatus:state,qonto_mandate_signed_at:'2026-11-01'}),'Validé');
  }
  assert.equal(ctx.mandateStatus({mandateStatus:'active'}),'Validé');
});
test('missing schedule has no invented debit and cancelled amounts are excluded',()=>{
  ctx.lines=[{id:'one',paymentMode:'sepa_direct_debit',amount:1500,createdAt:'2026-03-01'},
    {id:'two',directDebitInstallments:[{date:'2026-04-04',amount:90,status:'cancelled'}]}];
  ctx.buildDebits();
  assert.equal(ctx.debits[0].amount,0);
  assert.equal(ctx.debits[0].dueDate,'');
  assert.ok(ctx.debits.every(d=>!d.countsTowardSchedule));
});
