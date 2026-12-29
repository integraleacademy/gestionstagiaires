const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const read = file => fs.readFileSync(path.join(__dirname, '..', file), 'utf8');
const template = read('templates/admin_sessions_billing.html');
const view = vm.createContext({isCpfQontoLine: row => row.financingType === 'CPF', nextDirectDebitDate: () => ''});
vm.runInContext(read('static/js/payment-balance.js'), view);
vm.runInContext(template.slice(template.indexOf('const fmtMoney ='), template.indexOf('let billingLines=')), view);
vm.runInContext(template.slice(template.indexOf('function isExternalInvoice('), template.indexOf('function payBadge(')), view);

const invoice = Object.freeze({
  total_amount_cents: 90200, paid_amount_cents: 30000, remaining_amount_cents: 60200,
  payment_percentage: 33.26, payment_status: 'partially_paid',
});
const row = Object.freeze({
  financingType: 'PERSONNEL', invoiceStatus: 'sent', qontoInvoiceId: 'inv-1',
  cashAppliedCents: 60200, qonto_invoice: invoice,
});

test('mixed payment settles the displayed balance without changing Qonto', () => {
  const payment = view.invoicePaymentData(row);
  assert.equal(payment.paid_amount_cents, 90200);
  assert.equal(payment.remaining_amount_cents, 0);
  assert.equal(payment.payment_percentage, 100);
  assert.equal(view.normalizedInvoiceStatus(row), 'paid');
  assert.equal(view.normalizedPaymentStatus(row), 'paid');
  assert.equal(view.hasNoNextDirectDebit(row), false);
  const html = view.paymentProgressCell(row);
  assert.match(html, /902,00\s*€ encaissés/);
  assert.match(html, /dont 602,00\s*€ en espèces/);
  assert.match(html, /Soldé/);
  assert.doesNotMatch(html, /Aucun prélèvement confirmé/);
  assert.equal(row.qonto_invoice.paid_amount_cents, 30000);
});

test('only allocated cash reduces the remaining balance and changes the percentage', () => {
  const partial = {...row, cashAppliedCents: 20000};
  const payment = view.invoicePaymentData(partial);
  assert.equal(payment.paid_amount_cents, 50000);
  assert.equal(payment.remaining_amount_cents, 40200);
  assert.equal(Math.round(payment.payment_percentage), 55);
  assert.equal(view.normalizedPaymentStatus(partial), 'partially_paid');
  assert.match(view.paymentProgressCell(partial), /Reste 402,00\s*€/);
});

test('no allocation for planned cash, invalid amounts or ineligible invoices', () => {
  for (const change of [
    {cashAppliedCents: undefined, cashPaymentEnabled: true}, {cashAppliedCents: 60201},
    {cashAppliedCents: -1}, {cashAppliedCents: 1.5}, {financingType: 'CPF'},
    {financingType: 'AUTRE'}, {invoiceStatus: 'draft'}, {invoiceStatus: 'cancelled'},
    {registrationCancelled: true},
  ]) {
    const line = {...row, ...change};
    assert.equal(view.invoicePaymentData(line).paid_amount_cents, 30000);
    assert.doesNotMatch(view.paymentProgressCell(line), /en espèces/);
  }
});

test('the existing nine-cent balance tolerance also applies to mixed payments', () => {
  assert.equal(view.invoicePaymentData({...row, cashAppliedCents: 60191}).remaining_amount_cents, 0);
  assert.equal(view.invoicePaymentData({...row, cashAppliedCents: 60190}).remaining_amount_cents, 10);
});
