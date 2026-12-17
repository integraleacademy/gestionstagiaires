const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../static/js/trainee-sheet.js'), 'utf8');

function source(name) {
  const start = script.search(new RegExp(`^  (?:async )?function ${name}\\(`, 'm'));
  assert.ok(start >= 0, name);
  const rest = script.slice(start + 1);
  const end = rest.search(/\n  (?:async )?function /);
  return script.slice(start, end < 0 ? undefined : start + 1 + end);
}

function setup() {
  const ui = {box: {innerHTML: ''}, readOnly: false, feedback: [], modalLoading: false,
    currentLine: null, calls: 0, opened: 0, addQontoDebitBtn: null, scheduleQontoDebitBtn: null};
  const context = vm.createContext({...ui,
    esc: value => String(value ?? '').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
    fmtMoney: value => Number(value || 0).toFixed(2),
    formatIsoDateFr: value => value,
    isCpfQontoLine: line => line.financingType === 'CPF',
    logicalInstallmentsForLine: line => line.directDebitInstallments || [],
    lineHasPendingMandate: () => false,
    paymentStatusLabel: value => value,
    computeFinance: () => ({}),
    renderFinancingValidation: () => {}, renderSummary: () => {},
    renderBreakdown: () => {}, renderAlerts: () => {}, renderPayments: () => {},
    renderInstallments: () => {},
    document: {getElementById: () => null, body: {insertAdjacentHTML() {context.opened++;}}},
    window: {},
    showQontoFeedback: message => context.feedback.push(message),
    modalMessage: message => context.feedback.push(message),
    billingApi: async () => {context.calls++;},
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js/payment-balance.js'), 'utf8'), context);
  for (const name of ['statusFromRatio', 'paymentBadge', 'canonicalInvoiceEntry', 'lineHasExternalInvoice', 'lineHasGeneratedInvoice',
    'lineAmount', 'linePaid', 'lineRemaining', 'linePaymentStatus', 'invoiceStatusLabel',
    'invoiceBadge', 'badge', 'canCreateInvoice', 'invoiceActionText', 'lineCountsAsInvoiced',
    'firstInvoiceToGenerate', 'updateQuickInvoiceAction', 'renderInvoiceModalContent', 'openGenerateInvoiceModal',
    'createCurrentInvoice', 'financePaymentRows', 'chorusToggle', 'renderChorusControls', 'render']) {
    vm.runInContext(source(name), context);
  }
  return context;
}

test('CHORUS shows one control per eligible non-CPF line before the folded invoices', () => {
  const ui = setup();
  const panel = {style:{}}, items = {};
  ui.document.getElementById = id => ({financeChorus:panel, financeChorusLines:items})[id];
  const lines = [
    {id:'first', financingType:'PERSONNEL', chorusId:'tracked', amount:700},
    {id:'second', financingType:'AUTRE', chorusId:'', amount:950, financeurName:'<Exemple>'},
    {id:'cpf', financingType:'CPF', chorusId:'cpf-id', amount:250},
    {id:'hidden', financingType:'AUTRE', amount:120},
  ];
  ui.render(lines);
  assert.equal(panel.hidden, false);
  assert.equal((items.innerHTML.match(/data-chorus-line=/g)||[]).length, 2);
  assert.doesNotMatch(ui.box.innerHTML, /data-chorus-line=/);
  assert.match(items.innerHTML, /invoice=tracked/);
  assert.match(items.innerHTML, /&lt;Exemple&gt;/);
  ui.readOnly = true;
  ui.renderChorusControls(lines);
  assert.equal((items.innerHTML.match(/disabled/g)||[]).length, 2);
  ui.renderChorusControls([]);
  assert.equal(panel.hidden, true);
  assert.equal(items.innerHTML, '');
});

for (const status of ['external_generated', 'external', 'generated_externally']) {
  test(`external invoice ${status} has no create/PDF action and is clearly labelled`, async () => {
    const ui = setup();
    const line = {id: 'personal', financingType: 'PERSONNEL', amountTTC: 1830, invoiceStatus: status};
    ui.render([line]);
    assert.match(ui.box.innerHTML, /Facture générée ailleurs/);
    assert.match(ui.box.innerHTML, /téléchargement sera disponible après rattachement/);
    assert.doesNotMatch(ui.box.innerHTML, /data-create=|\/admin\/qonto\/invoices\//);
    assert.equal(ui.invoiceStatusLabel(line), 'Facture générée ailleurs');
    ui.openGenerateInvoiceModal(line);
    assert.equal(ui.opened, 0);
    assert.match(ui.feedback[0], /déjà générée ailleurs/);
    const modal = ui.renderInvoiceModalContent(line);
    assert.doesNotMatch(modal, /openInvoiceDecision|Continuer/);
    ui.currentLine = line;
    await ui.createCurrentInvoice();
    assert.equal(ui.calls, 0);
    assert.match(ui.feedback[1], /Une facture existe déjà/);
  });
}

test('new invoices can be created; linked Qonto invoices remain viewable', () => {
  const ui = setup();
  ui.render([{id: 'new', financingType: 'PERSONNEL', amountTTC: 100, invoiceStatus: 'not_generated'}]);
  assert.match(ui.box.innerHTML, /data-create="new"/);
  ui.render([{id: 'linked', financingType: 'PERSONNEL', amountTTC: 100,
    invoiceStatus: 'external_generated', qontoInvoiceId: 'real-invoice'}]);
  assert.doesNotMatch(ui.box.innerHTML, /data-create=/);
  assert.match(ui.box.innerHTML, /\/admin\/qonto\/invoices\/real-invoice\/pdf/);
});

test('bank transfer displays actual payment date and reference exactly once', () => {
  const ui = setup();
  const transfer = {id: 'tx-1', status: 'completed', amount_cents: 183000, paid_at: '2026-09-03T14:32:00Z',
    reference: 'Virement de M Exemple Test', label: 'M Exemple Test'};
  const line = {id: 'personal', amountTTC: 1830, invoiceStatus: 'external_generated',
    qontoBankTransfers: [transfer], qontoBankTransferPaidCents: 183000};
  const summary = {qontoPaymentEntries: [{source: 'qonto_bank_transfer',
    paid_amount_cents: 183000, transactions: [transfer], last_synced_at: '2026-11-01T16:00:00Z'}]};
  const rows = ui.financePaymentRows([line], summary);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].amount, 1830);
  assert.equal(rows[0].date, transfer.paid_at);
  assert.equal(rows[0].dateLabel, 'Reçu le');
  assert.ok(rows[0].note.includes(transfer.reference));
  assert.ok(rows[0].note.includes(transfer.label));
  assert.equal(rows[0].mode, 'Virement bancaire');
  assert.equal(ui.linePaid(line), 1830);
  assert.equal(ui.lineRemaining(line), 0);
  assert.equal(ui.linePaymentStatus(line), 'paid');
});

test('linked invoice and bank transfer are represented by one aggregate payment', () => {
  const ui = setup();
  const line = {qontoInvoiceId: 'invoice-1', amountTTC: 100,
    qonto_invoice: {total_amount_cents: 10000, paid_amount_cents: 10000},
    qontoBankTransfers: [{id: 'tx-2', amount_cents: 10000}], qontoBankTransferPaidCents: 10000};
  const rows = ui.financePaymentRows([line], {qontoPaymentEntries: [{source: 'qonto',
    invoice_id: 'invoice-1', paid_amount_cents: 10000, remaining_amount_cents: 0}]});
  assert.equal(rows.length, 1);
  assert.equal(rows[0].amount, 100);
  assert.equal(ui.linePaid(line), 100);
});


test('reversed transfers do not appear as received payments', () => {
  const ui = setup();
  const transfers = [{id: 'paid', status: 'completed', amount_cents: 5000},
    {id: 'reversed', status: 'reversed', amount_cents: 5000}];
  const line = {amountTTC: 100, qontoBankTransfers: transfers, qontoBankTransferPaidCents: 5000};
  const rows = ui.financePaymentRows([line], {});
  assert.equal(rows.length, 1);
  assert.equal(rows[0].amount, 50);
});

test('linked invoice shows the third-party payer once and only adds other receipts', () => {
  const ui = setup();
  const transfer = {id:'third-party',status:'completed',amount_cents:215000,
    payer_name:'Aurore VERON',reference:'Formation',paid_at:'2026-09-16'};
  const line = {qontoInvoiceId:'invoice-1',qontoBankTransfers:[transfer]};
  const entry = {source:'qonto',invoice_id:'invoice-1',invoice_number:'TEST-1',
    paid_amount_cents:215000,transactions:[transfer]};
  let rows=ui.financePaymentRows([line],{qontoPaymentEntries:[entry]});
  assert.equal(rows.length,1);
  assert.equal(rows[0].amount,2150);
  assert.equal(rows[0].mode,'Virement bancaire');
  assert.match(rows[0].note,/Aurore VERON/);
  assert.equal(rows[0].invoice,'TEST-1');
  entry.paid_amount_cents=220000;
  rows=ui.financePaymentRows([line],{qontoPaymentEntries:[entry]});
  assert.equal(rows.length,2);
  assert.equal(rows[1].amount,50);
});

test('the trainee payment badges and balance agree at the cent boundary', () => {
  const ui = setup();
  for (const [paid, due, label, status] of [
    [35598, 0, 'Payé', 'paid'], [35591, 0, 'Payé', 'paid'],
    [35590, 0.10, 'Paiement partiel', 'partially_paid'], [35601, 0, 'Trop-perçu', 'paid'],
  ]) {
    const line = {qonto_invoice:{total_amount_cents:35600, paid_amount_cents:paid}};
    assert.equal(ui.linePaid(line), paid / 100);
    assert.equal(ui.lineRemaining(line), due);
    assert.equal(ui.linePaymentStatus(line), status);
    assert.equal(ui.paymentBadge(paid / 100, 356, 'Non prévu')[0], label);
  }
  assert.equal(ui.paymentBadge(0, 0, 'Non prévu')[0], 'Non prévu');
});

test('the trainee sheet issues the chosen company invoice and reloads the billable balance', async () => {
  const ui = setup();
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js/invoice-amount.js'), 'utf8'), ui);
  for (const name of ['isOtherFinancingLine', 'invoiceRecipientFields', 'getInvoiceRecipientPayload',
    'renderQontoSuccess']) {
    vm.runInContext(source(name), ui);
  }

  const line = {id: 'company', amount: 1650, financingType: 'AUTRE', invoiceStatus: 'not_generated'};
  const issued = {...line, amount: 1254, invoicePartIndex: 1, invoicePartCents: 125400,
    qontoInvoiceId: 'inv-1', qontoInvoiceNumber: 'TEST-1', invoiceStatus: 'finalized'};
  const balance = {...line, id: 'company_p2', amount: 396, invoicePartIndex: 2};
  const modal = {childNodes: [], innerHTML: ''};
  const fields = {partialInvoiceAmount: {value: '1254', valueAsNumber: 1254, checkValidity: () => true}};
  for (const [id, value] of Object.entries({invoiceCompanyName: 'Entreprise Exemple', invoiceCompanyAddress: '1 rue Exemple',
    invoiceCompanyZipCode: '75001', invoiceCompanyCity: 'Paris', invoiceCompanySiret: '12345678901234'})) {
    fields[id] = {value};
  }
  const requests = [];
  Object.assign(ui, {
    currentLine: line, currentLines: [line], quickGenerateBtn: {}, billingLoadPromise: null,
    document: {
      querySelector: selector => selector === '.billing-modal' ? modal : fields.partialInvoiceAmount,
      getElementById: id => fields[id], createDocumentFragment: () => ({append() {}}),
    },
    qontoInfoCompletionUrl: () => '', defaultFirstDebitDate: () => '', debitCutoffDate: () => '',
    label: status => status, getPaymentPlanPayload: () => ({paymentMode: 'cash', schedule: []}),
    renderQontoTransmission: () => '', bindModalCloseButtons() {},
    billingApi: async (route, payload) => {
      requests.push({route, payload});
      return {line: route.endsWith('/finalize') ? issued : {...issued, invoiceStatus: 'draft'}};
    },
    load: async () => {ui.currentLines = [issued, balance]; ui.updateQuickInvoiceAction();},
  });

  const content = ui.renderInvoiceModalContent(line);
  assert.match(content, /Facturer une partie/);
  assert.ok(content.indexOf('Facturer une partie') < content.indexOf('Entreprise à facturer'));
  assert.doesNotMatch(ui.renderInvoiceModalContent(issued), /name="invoicePortion"/);
  await ui.createCurrentInvoice();

  assert.deepEqual(requests.map(r => r.route), ['/api/billing/create-draft', '/api/billing/finalize']);
  const payload = requests[0].payload;
  assert.equal(payload.invoiceAmountCents, 125400);
  assert.equal(payload.expectedAmountCents, 165000);
  assert.equal(payload.invoiceRecipient.companyName, 'Entreprise Exemple');
  assert.match(modal.innerHTML, /TEST-1/);
  assert.match(modal.innerHTML, /Reste à facturer : 396\.00/);
  assert.match(ui.quickGenerateBtn.textContent, /Facturer le solde \(396\.00\)/);
  ui.render(ui.currentLines);
  assert.match(ui.box.innerHTML, /data-create="company_p2"[^>]*>.*?Facturer le solde/);
  assert.doesNotMatch(ui.box.innerHTML, /data-create="company"/);
});

test('drafts block duplicate generation without inflating issued totals', () => {
  const ui = setup();
  vm.runInContext(source('lineCountsAsInvoiced'), ui);
  const draft = {qontoInvoiceId: 'test', invoiceStatus: 'draft'};
  assert.equal(ui.lineHasGeneratedInvoice(draft), true);
  assert.equal(ui.lineCountsAsInvoiced(draft), false);
  assert.equal(ui.lineCountsAsInvoiced({qontoDraftId:'A'}), false);
  assert.equal(ui.lineCountsAsInvoiced({...draft, invoiceStatus:'finalized'}), true);
  assert.equal(ui.lineCountsAsInvoiced({invoiceStatus:'external_generated'}), true);
});

test('personal supplement is an independent action for the unbilled cents only', () => {
  const ui = setup();
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js/invoice-amount.js'), 'utf8'), ui);
  const original = {id:'base', financingType:'PERSONNEL', financingRef:'legacy', amount:3605.20,
    invoiceStatus:'sent', qontoInvoiceId:'invoice', qontoInvoiceNumber:'TEST-1',
    qonto_invoice:{total_amount_cents:360520, paid_amount_cents:20000}};
  const remainder = {id:'base_p2', financingType:'PERSONNEL', financingRef:'legacy', amount:194.80,
    invoicePartIndex:2, fundingTotalCents:380000, invoiceStatus:'not_invoiced'};
  Object.assign(ui, {
    currentLine:remainder, currentLines:[original, remainder], quickGenerateBtn:{},
    qontoInfoCompletionUrl:()=>'', defaultFirstDebitDate:()=>'', debitCutoffDate:()=>'',
    label:status=>status, invoiceRecipientFields:()=>'', computeFinance:()=>({resteAFacturer:194.80}),
  });
  ui.document.querySelector = () => null;
  ui.updateQuickInvoiceAction();
  assert.equal(ui.quickGenerateBtn.disabled, false);
  assert.match(ui.quickGenerateBtn.textContent, /Facture complémentaire \(194\.80\)/);
  assert.equal(ui.firstInvoiceToGenerate().id, 'base_p2');
  ui.render(ui.currentLines);
  assert.match(ui.box.innerHTML, /data-create="base_p2"/);
  assert.doesNotMatch(ui.box.innerHTML, /data-create="base"/);
  const modal = ui.renderInvoiceModalContent(remainder);
  assert.match(modal, /TEST-1 \(3605\.20\)/);
  assert.match(modal, /Facturer le solde \(194,80/);
  assert.match(modal, /max="194\.80"/);
  assert.equal(vm.runInContext('InvoiceAmount.selectedCents(currentLine)', ui), 19480);
  const review = vm.runInContext('InvoiceAmount.confirmation(currentLine)', ui);
  assert.match(review.question, /facture complémentaire de 194,80/);
  for (const blocked of [{generationInProgress:true}, {registrationCancelled:true}, {fundingConflict:true}]) {
    ui.currentLines = [original, {...remainder, ...blocked}];
    assert.equal(ui.firstInvoiceToGenerate(), undefined);
    ui.render(ui.currentLines);
    assert.doesNotMatch(ui.box.innerHTML, /data-create=/);
  }
  ui.currentLines = [original, {...remainder, qontoInvoiceId:'new', invoiceStatus:'draft'}];
  ui.updateQuickInvoiceAction();
  assert.equal(ui.quickGenerateBtn.textContent, 'Voir le brouillon Qonto');
  assert.equal(ui.firstInvoiceToGenerate(), undefined);
  ui.currentLines[1].invoiceStatus = 'finalized';
  ui.computeFinance = () => ({resteAFacturer:0});
  ui.updateQuickInvoiceAction();
  assert.equal(ui.quickGenerateBtn.disabled, true);
  assert.match(ui.quickGenerateBtn.textContent, /Toutes les factures/);
});
