const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {period, calendarYear, cpfSessionLinks, classify, groupInvoices, summarize, categories} = require('../static/js/billing-overview.js');

const today = '2026-12-29';
const next = '2027-01-05';
const debit = (amount, date = next) => ({
  date, amount, status: 'scheduled', qonto_direct_debit_subscription_id: 'sub',
});
const line = (id, fields = {}) => ({
  id, sessionId: 'session', traineeId: id, amount: 380, financingType: 'PERSONNEL',
  invoiceStatus: 'sent', qontoInvoiceId: 'invoice-' + id, qontoInvoiceNumber: 'FL-26-' + id,
  ...fields,
});

// Model the normalized invoice/payment data provided by the billing view.
function factsFor(l) {
  const invoice = l.invoiceStatus;
  const external = invoice === 'external_generated';
  const cancelled = invoice === 'cancelled';
  const cpf = l.financingType === 'CPF';
  const control = invoice === 'control';
  const exists = Boolean(l.qontoInvoiceId || l.qontoDraftId || external || l.cpfWedofInvoice);
  const total = l.qonto_total_amount_cents ?? Math.round(l.amount * 100);
  const paid = l.qonto_amount_paid_cents ?? 0;
  const due = Math.max(0, total - paid);
  const payment = !exists || cancelled || external ? 'not_applicable' :
    control || l.cpfPaymentUnknown ? 'control' : !due ? 'paid' : paid ? 'partially_paid' : 'unpaid';
  return {invoice, payment, control, external, cpf, exists, cancelled,
    p: {paid_amount_cents: paid, remaining_amount_cents: due, total_amount_cents: total}};
}
const status = (l, signals = []) => classify(l, factsFor(l), signals, today);
const group = (rows, reviews) => groupInvoices(rows, factsFor, reviews, today);
const review = (l, kind) => ({sessionId: l.sessionId, traineeId: l.traineeId, number: l.qontoInvoiceNumber, kind});
const countBuckets = stats => Object.values(stats).reduce((n, bucket) => n + bucket.count, 0);

test('one and only one primary KPI per document with amounts in cents', () => {
  const rows = [
    line('1'),
    line('2', {qonto_amount_paid_cents: 15000, directDebitInstallments: [debit(230)]}),
    line('3', {invoiceStatus: 'not_invoiced', qontoInvoiceId: '', qontoInvoiceNumber: ''}),
    line('4', {invoiceStatus: 'paid', qonto_amount_paid_cents: 38000}),
    line('5', {financingType: 'CPF', cpfWedofInvoice: true, qontoInvoiceId: '', qonto_amount_paid_cents: 10000}),
    line('6', {invoiceStatus: 'external_generated', qontoInvoiceId: '', qontoInvoiceNumber: ''}),
    line('7', {invoiceStatus: 'cancelled'}),
    line('8', {specificCase: true, qonto_amount_paid_cents: 5000}),
    line('9', {financingType: 'CPF', cpfPaymentUnknown: true}),
  ];
  const {groups} = group(rows);
  const {stats, count, total} = summarize(groups);
  assert.equal(count, rows.length);
  assert.equal(countBuckets(stats), count);
  assert.equal(total, 8 * 38000);
  const expected = {issues: 38000, scheduled: 23000, prepare: 38000, settled: 38000,
    waiting: 28000, external: 38000, cancelled: 0, specific: 33000, unconfirmed: 0};
  assert.deepEqual(new Set(categories), new Set(Object.keys(expected)));
  for (const [key, cents] of Object.entries(expected)) {
    assert.deepEqual(stats[key], {count: 1, cents, known: ['cancelled','unconfirmed'].includes(key) ? 0 : 1}, key);
  }
  assert.equal(countBuckets(summarize([]).stats), 0);
});

test('payment progress is independent from coverage of the remaining balance', () => {
  for (const [paid, orders, key, state] of [
    [0, [], 'issues', 'missing'],
    [0, [debit(190), debit(190, '2027-02-05')], 'scheduled', 'covered'],
    [15000, [], 'issues', 'missing'],
    [15000, [debit(130)], 'issues', 'partial'],
    [15000, [debit(230)], 'scheduled', 'covered'],
    [15000, [debit(380)], 'issues', 'excess'],
    [15000, [debit(undefined)], 'issues', 'uncertain'],
    [15000, [{...debit(230, '2026-12-28'), status: 'processing',
      qonto_direct_debit_collection_id: 'debit-1'}], 'scheduled', 'pending'],
  ]) {
    const result = status(line('1', {qonto_amount_paid_cents: paid, directDebitInstallments: orders}));
    assert.equal(result.key, key);
    assert.equal(result.due, 38000 - paid);
    assert.equal(result.plan.state, state);
    assert.equal(result.primary, key === 'issues' ? state : undefined);
    assert.equal(result.issues.length, key === 'issues' ? 1 : 0);
  }
});

test('a settled invoice with an outstanding bank order needs attention', () => {
  const paid = line('1', {invoiceStatus: 'paid', qonto_amount_paid_cents: 38000});
  assert.equal(status(paid).key, 'settled');
  const result = status({...paid, directDebitInstallments: [debit(380)]});
  assert.equal(result.key, 'issues');
  assert.equal(result.primary, 'excess');
  assert.equal(result.due, 0);
});

test('invoice and registration cancellations never contribute to expected amounts', () => {
  const invoice = line('1', {invoiceStatus: 'cancelled'});
  const registration = line('2', {registrationCancelled: true});
  for (const row of [invoice, registration]) {
    assert.equal(status(row).key, 'cancelled');
    assert.equal(status(row).due, null);
    assert.equal(status({...row, directDebitInstallments: [debit(380)]}).primary, 'excess');
  }
  const receipt = line('3', {invoiceStatus: 'cancelled', qonto_amount_paid_cents: 20000});
  const {groups} = group([invoice, registration, receipt], [review(receipt, 'receipt')]);
  assert.equal(groups[2].follow.primary, 'receipt');
  assert.equal(groups[2].follow.issues.length, 1);
  const {stats, total} = summarize(groups);
  assert.equal(stats.cancelled.count, 2);
  assert.equal(stats.issues.count, 1);
  assert.equal(stats.issues.known, 0);
  assert.equal(total, 0);
});

test('external invoices and documents in preparation are outside the payment queue', () => {
  const external = status(line('1', {invoiceStatus: 'external_generated', qontoInvoiceId: '',
    directDebitInstallments: [debit(380)]}));
  assert.equal(external.key, 'external');
  assert.equal(external.plan, null);
  assert.equal(external.due, null);
  const draft = status(line('2', {invoiceStatus: 'draft', qontoDraftId: 'draft-2', qontoInvoiceId: ''}));
  assert.equal(draft.key, 'prepare');
  assert.equal(draft.due, null);
  assert.equal(status(line('3', {invoiceStatus: 'not_invoiced', qontoInvoiceId: ''})).key, 'prepare');
  assert.equal(status(line('4', {invoiceStatus: 'not_invoiced'})).primary, 'sync');
  assert.equal(status(line('5', {invoiceStatus: 'control'})).primary, 'sync');
});

test('specific cases are exclusive, retain payment info and do not manufacture anomalies', () => {
  const cases = [line('1'), line('2', {qonto_amount_paid_cents: 38000}),
    line('3', {directDebitInstallments: [debit(380)]}), line('4', {registrationCancelled:true})]
    .map(row => ({...row, specificCase: true, specificCaseReason: 'Paiement en espèces'}));
  const {groups} = group(cases, [review(cases[0], 'credit')]);
  const {stats,count} = summarize(groups);
  assert.equal(stats.specific.count, 3);
  assert.deepEqual(stats.settled,{count:1,cents:38000,known:1});
  assert.equal(stats.specific.cents, 76000);
  assert.equal(stats.issues.count, 0);
  assert.equal(countBuckets(stats), count);
  for (const {line:row,follow} of groups) {
    assert.equal(follow.key, row.id==='2'?'settled':'specific');
    assert.equal(follow.primary, undefined);
    assert.deepEqual(follow.issues, []);
  }
  assert.deepEqual(groups[0].follow.notes.map(x=>x.code), ['credit','missing']);
  assert.equal(groups[1].follow.due,0);
  assert.equal(groups[2].follow.plan.state,'covered');
  assert.equal(groups[3].follow.due,null);
  assert.equal(status({...cases[0],specificCase:false}).primary,'missing');
});

test('a specific case follows its actual receipts, including a return after settlement', () => {
  const row=Object.freeze(line('6',{specificCase:true,specificCaseAutomatic:true,
    invoiceStatus:'paid',qonto_amount_paid_cents:38000}));
  assert.equal(status(row).key,'settled');
  assert.equal(group([row]).groups[0].follow.key,'settled');
  assert.equal(status({...row,qonto_amount_paid_cents:20000}).key,'specific');
  assert.equal(status({...row,qonto_amount_paid_cents:0}).key,'specific');
  assert.equal(status({...row,invoiceStatus:'draft'}).key,'specific');
  assert.equal(status({...row,registrationCancelled:true}).key,'specific');
  const withOrder=status({...row,directDebitInstallments:[debit(380)]});
  assert.equal(withOrder.key,'settled');
  assert.equal(withOrder.notes[0].code,'excess');
  assert.equal(withOrder.plan.items.length,1);
  assert.equal(row.specificCase,true);
});

test('one tagged attachment excludes the entire document without guessing disputed amounts', () => {
  const a=line('1'), b={...a,id:'2',traineeId:'2',specificCase:true};
  for (const members of [[a,b],[b,a]]) {
    const {groups}=group(members);
    assert.equal(groups.length,1);
    assert.equal(groups[0].follow.key,'specific');
    assert.equal(groups[0].follow.notes[0].code,'duplicate');
    assert.equal(groups[0].cents,null);
    assert.equal(summarize(groups).stats.issues.count,0);
  }
});

test('CPF amounts follow WEDOF and never require a direct debit', () => {
  const cpf = line('1', {financingType: 'CPF', cpfWedofInvoice: true, qontoInvoiceId: '',
    directDebitInstallments: [debit(380)]});
  assert.equal(status(cpf).plan, null);
  assert.equal(status(cpf).key, 'waiting');
  assert.equal(status({...cpf, qonto_amount_paid_cents: 38000}).key, 'settled');
  const unknown = status({...cpf, cpfPaymentUnknown: true});
  assert.equal(unknown.key, 'unconfirmed');
  assert.equal(unknown.primary, undefined);
  assert.deepEqual(unknown.issues, []);
  assert.equal(status({...cpf,cpfPaymentUnknown:true,fundingConflict:true}).primary,'funding');
  assert.equal(status({...cpf,cpfPaymentUnknown:true,specificCase:true}).key,'specific');
  assert.equal(unknown.due, null);
});

test('multiple independent review signals are retained without duplicating a document', () => {
  const row = line('1', {fundingReview: true, creditNoteStatus: 'requested',
    qonto_total_amount_cents: 40000, directDebitInstallments: [debit(400)]});
  const {groups, unmatched} = group([row], ['funding', 'credit', 'amount', 'amount'].map(kind => review(row, kind)));
  assert.equal(unmatched.length, 0);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].follow.key, 'issues');
  assert.deepEqual(groups[0].follow.issues.map(issue => issue.code).sort(), ['amount', 'credit', 'funding']);
  assert.equal(summarize(groups).stats.issues.count, 1);
});

test('shared identifiers and an unambiguous number-only link form one unallocated document', () => {
  const a = line('1', {registrationCancelled: true});
  const b = line('2', {qontoInvoiceId: a.qontoInvoiceId.toUpperCase(), qontoInvoiceNumber: a.qontoInvoiceNumber});
  const c = line('3', {qontoInvoiceId: '', qontoInvoiceNumber: '  ' + a.qontoInvoiceNumber.toLowerCase()});
  const {groups, unmatched} = group([a, b, c], [review(a, 'duplicate'), review(b, 'duplicate')]);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].line, b);
  assert.deepEqual(groups[0].members, [a, b, c]);
  assert.equal(groups[0].conflict, true);
  assert.equal(groups[0].cents, null);
  assert.equal(groups[0].follow.issues.filter(issue => issue.code === 'duplicate').length, 1);
  assert.deepEqual(unmatched, []);
  const {stats, total} = summarize(groups);
  assert.deepEqual(stats.issues, {count: 1, cents: 0, known: 0});
  assert.equal(total, 0);
});

test('matching numbers with different Qonto IDs are flagged without arbitrarily merging them', () => {
  const a = line('1');
  const b = line('2', {qontoInvoiceNumber: a.qontoInvoiceNumber});
  const {groups} = group([a, b]);
  assert.equal(groups.length, 2);
  assert.ok(groups.every(g => g.conflict && g.follow.key === 'issues' && g.cents === null));
  assert.equal(summarize(groups).total, 0);
});

test('a disputed link cannot look unpaid or settled depending on trainee order', () => {
  const first = line('1');
  const other = line('2', {qontoInvoiceId: first.qontoInvoiceId, qontoInvoiceNumber: first.qontoInvoiceNumber,
    invoiceStatus: 'paid', qonto_amount_paid_cents: 38000});
  for (const lines of [[first, other], [other, first]]) {
    const {groups} = group(lines);
    const result = groups[0].follow;
    assert.equal(result.key, 'issues');
    assert.equal(result.primary, 'duplicate');
    assert.equal(result.due, null);
    assert.equal(result.plan, null);
    assert.equal(result.open, false);
    assert.equal(summarize(groups).stats.issues.known, 0);
  }
});

test('separate invoice parts are kept, ambiguous and detached reviews stay unallocated', () => {
  const a = line('1', {traineeLastName: 'TEST', qonto_amount_paid_cents: 38000});
  const b = line('2', {traineeLastName: 'TEST', traineeId: a.traineeId, qonto_amount_paid_cents: 38000});
  const otherSession = {...review(a, 'credit'), sessionId: 'other'};
  const detached = review(a, 'detached');
  const ambiguous = {...review(a, 'amount'), number: ''};
  const {groups, unmatched} = group([a, b], [
    review(a, 'funding'), review(b, 'credit'), otherSession, detached, ambiguous,
  ]);
  assert.equal(groups.length, 2);
  assert.ok(groups.every(g => !g.conflict));
  assert.deepEqual(groups[0].follow.issues.map(i => i.code), ['funding']);
  assert.deepEqual(groups[1].follow.issues.map(i => i.code).sort(), ['credit', 'funding']);
  assert.deepEqual(unmatched, [otherSession, detached, ambiguous]);
  assert.equal(summarize(groups).total, 76000);
});

test('browser global uses the loaded schedule evaluator without CommonJS', () => {
  const context = vm.createContext({window: {}});
  for (const file of ['billing-schedule-status', 'billing-overview']) {
    vm.runInContext(fs.readFileSync(require.resolve('../static/js/' + file + '.js'), 'utf8'), context);
  }
  const row = line('1', {directDebitInstallments: [debit(380)]});
  assert.equal(context.window.BillingOverview.classify(row, factsFor(row), [], today).key, 'scheduled');
});

test('calendar periods use Paris at rollover and give the issue day precedence', () => {
  assert.equal(calendarYear(new Date('2026-12-31T22:59:59Z')), '2026');
  assert.equal(calendarYear(new Date('2026-12-31T23:00:00Z')), '2027');
  const late=line('1',{invoiceDate:'2026-12-31', dateStart:'2027-01-03', paidAt:'2027-01-15',
    invoiceGeneratedAt:'2027-01-02T00:00:00Z',qontoInvoiceNumber:'FL-2027-001'});
  assert.equal(period(late).year,'2026');
  assert.equal(group([late]).groups[0].year,'2026');
  assert.equal(period({invoiceGeneratedAt:'2026-12-31T23:35:12Z'}).year,'2027');
  assert.equal(period({invoiceDate:'2027-01-01',paidAt:'2026-12-31'}).year,'2027');
  assert.equal(period({invoice_date:'2027-02-29'}).year,'unknown');
  assert.equal(period({qonto_invoice:{issue_date:'2026-05-01'}}).year,'2026');
});

test('unissued and undated records do not pollute fiscal years', () => {
  for (const value of [
    {paidAt:'2026-12-31',dateStart:'2026-12-31',finalizedAt:'2027-01-01'},
    {invoiceStatus:'external_generated',externalInvoiceMarkedAt:'2026-12-01'},
    {cpfWedofSyncedAt:'2027-01-02',qontoInvoiceNumber:'NOT-2026-001'},
  ]) assert.equal(period(value).year,'unknown');
  assert.equal(period({invoiceStatus:'not_invoiced',dateStart:'2027-01-01'}).year,'pending');
  assert.equal(period({invoiceStatus:'draft',invoiceDate:'2026-10-10'}).year,'pending');
  assert.deepEqual(period({qontoInvoiceNumber:'FL-2026-112',invoiceGeneratedAt:'2027-01-02'}),
    {year:'2026',date:'',source:'number'});
  const a=line('4',{invoiceDate:'2026-12-31'}), b={...a,id:'5',invoiceDate:'2027-01-01'};
  const {groups}=group([a,b]);
  assert.equal(groups.length,1);
  assert.equal(groups[0].year,'unknown');
  assert.equal(groups[0].cents,null);
});

test('CPF reference on another session retains the real receipt + both links, once per view', () => {
  for (const paid of [0,60000,150000]) {
    const settled=paid===150000;
    const active=line('9',{financingType:'CPF',amount:1500,qontoInvoiceNumber:'FL-2026-976',
      qonto_amount_paid_cents:paid,invoiceStatus:settled?'paid':'sent'});
    const ref={...active,id:'ref',sessionId:'old',amount:0,cpfPaymentUnknown:true,
      cpfWedofReferenceOnly:true,qontoInvoiceId:'',qonto_amount_paid_cents:0};
    const views=cpfSessionLinks([active],[ref,{...active,cpfWedofInvoice:true}],factsFor);
    assert.equal(active.otherCpfSessions,undefined);
    for(const rows of Object.values(views)) {
      const {groups}=group(rows);
      assert.equal(rows.length,1);
      assert.deepEqual(rows[0].otherCpfSessions,[ref]);
      assert.equal(groups[0].follow.primary,settled?undefined:'attachment');
      assert.equal(groups[0].follow.key,settled?'settled':'issues');
      assert.equal(groups[0].year,'2026');
      assert.equal(groups[0].follow.due,150000-paid);
      assert.equal(summarize(groups).total,150000);
      assert.equal(summarize(groups).stats.issues.count,settled?0:1);
      assert.equal(summarize(groups).stats.settled.cents,settled?150000:0);
      assert.equal(status({...rows[0],specificCase:true}).key,settled?'settled':'specific');
      if (settled) {
        assert.deepEqual(groups[0].follow.issues,[]);
        assert.equal(status(rows[0],[review(rows[0],'amount')]).primary,'amount');
        assert.equal(status({...rows[0],cpfPaymentUnknown:true}).key,'issues');
        assert.equal(status({...rows[0],qonto_amount_paid_cents:0}).primary,'attachment');
      }
    }
    for (const mismatch of [{traineeId:'other'}, {qontoInvoiceId:'remote'}, {amount:100},
      {qonto_amount_paid_cents:1}, {cpfPaymentUnknown:false}, {qontoInvoiceNumber:'FL-2026-977'}]) {
      const separate=cpfSessionLinks([active],[{...ref,...mismatch},{...active}],factsFor);
      assert.equal(separate.cpf.length,2);
      assert.equal(separate.regular[0].otherCpfSessions,undefined);
    }
  }
});
