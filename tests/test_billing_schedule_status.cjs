const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const script = require.resolve('../static/js/billing-schedule-status.js');
const {evaluate} = require(script);

const today = '2026-12-29';
const due = '2027-01-05';
const order = (extra = {}) => ({
  date: due, status: 'scheduled', amount: 380, qonto_direct_debit_subscription_id: 'sub', ...extra,
});
const collection = (extra = {}) => order({qonto_direct_debit_collection_id: 'op', ...extra});
const run = (rows, cents = 38000, fields = {}) =>
  evaluate({directDebitInstallments: rows, ...fields}, cents, today);

test('a mandate, contract and local dates alone never establish an order', () => {
  const result = run([null, {date: due, amount: 380}, order({qonto_direct_debit_subscription_id: ' '})],
    38000, {qonto_mandate_status: 'active', qonto_direct_debit_mandate_id: 'm',
      qonto_direct_debit_subscription_id: 'sub', paymentPlan: {schedule: [order()]},
      initialDebitSchedule: [order()]});
  assert.equal(result.state, 'missing');
  assert.ok(result.reason);
  assert.equal(result.nextDate, '');
  assert.equal(result.nextCents, null);
  assert.equal(result.coveredCents, 0);
  assert.deepEqual(result.items, []);
});

test('SEPA rows take priority, are sorted on a copy and retain exact cents', () => {
  const later = '2027-02-05';
  const rows = Object.freeze([
    Object.freeze(order({date: later, amount: '1 234,56 €'})),
    Object.freeze(order({date: undefined, due_date: due, amount_cents: 45})),
  ]);
  const line = Object.freeze({
    sepa_payment_plan: Object.freeze({installments: rows}),
    directDebitInstallments: [order({date: today})], nextDirectDebitDate: due,
  });
  assert.deepEqual(evaluate(line, 123501, today), {
    state: 'covered', nextDate: due, nextCents: 45, count: 2, coveredCents: 123501, reason: '',
    items: [{date: due, status: 'scheduled', amountCents: 45},
      {date: later, status: 'scheduled', amountCents: 123456}],
  });
  assert.equal(rows[0].date, later);
  assert.equal(run([order()], 38000, {sepa_payment_plan: {installments: []}}).state, 'covered');
});

test('the first API field wins, even null, and no contradictory amount is inferred', () => {
  const absent = run([order()], 38000, {nextDirectDebitDate: null, next_direct_debit_date: due});
  assert.equal(absent.nextDate, '');
  assert.equal(absent.nextCents, null);
  assert.equal(absent.coveredCents, null);
  assert.equal(absent.state, 'uncertain');
  assert.deepEqual(absent.items, []);
  assert.equal(run([], 38000, {nextDirectDebitDate: null}).state, 'missing');
  const unknown = run([], 38000, {next_direct_debit_date: due});
  assert.equal(unknown.state, 'uncertain');
  assert.equal(unknown.nextDate, due);
  assert.equal(unknown.nextCents, null);
  assert.equal(unknown.coveredCents, null);
  assert.equal(run([order()], 38000, {nextDirectDebitDate: '2027-02-29'}).nextDate, '');
  assert.equal(run([], 38000, {nextDirectDebitDate: '2026-12-28'}).nextDate, '');
});

test('tolerance is nine cents on the balance, never on individual instalments', () => {
  for (const [balance, state] of [[38009, 'covered'], [38010, 'partial'], [37991, 'covered'],
    [37990, 'excess'], [0, 'excess']]) {
    const result = run([order()], balance);
    assert.equal(result.state, state);
    assert.equal(result.coveredCents, 38000);
  }
  assert.equal(run([order({amount: 0.05}), order({date: today, amount: 0.05})], 10).state, 'covered');
  assert.equal(run([], 9).state, 'covered');
  assert.equal(run([], 10).state, 'missing');
});

test('invalid amounts and calendar days are never converted into zero or a new date', () => {
  for (const amount of [null, 0, -1, 'non renseigné', Infinity]) {
    const result = run([order({amount})]);
    assert.equal(result.state, 'uncertain');
    assert.equal(result.coveredCents, null);
    assert.equal(result.nextCents, null);
    assert.equal(result.nextDate, due);
    assert.ok(result.reason);
  }
  assert.equal(run([order({date: '2027-02-29'})]).nextDate, '');
  assert.equal(run([order({date: '2026-12-28'})]).state, 'missing');
});

test('an edit keeps the original bank date and amount, local removal is not a cancellation', () => {
  const row = order({tracking_pending_qonto: true, qonto_original_due_date: today,
    qonto_original_amount: '123.45'});
  const result = run([row], 12345);
  assert.equal(result.state, 'covered');
  assert.equal(result.nextDate, today);
  assert.equal(result.nextCents, 12345);
  assert.equal(run([order({tracking_pending_qonto: true})]).nextDate, '');
  assert.equal(run([order({tracking_removed_at: today, excluded_from_schedule_totals: true})]).state, 'covered');
});

test('inactive subscriptions, abandoned attempts and projections do not cover the balance', () => {
  for (const extra of [{qonto_projection_only: true}, {retry_superseded: true}, {rejection_treated: true},
    {excluded_from_schedule_totals: true}, {status: 'pending_mandate_signature'}, {status: 'abandoned'},
    {qonto_subscription_status: 'canceled'}, {qonto_subscription_status: 'suspended'},
    {qonto_subscription_status: 'completed'}, {qonto_subscription_status: 'pending_signature'}]) {
    assert.equal(run([order(extra)]).state, 'missing', JSON.stringify(extra));
  }
  assert.equal(run([collection({qonto_projection_only: true, qonto_subscription_status: 'completed'})]).state,
    'covered');
});

test('a collection supersedes the subscription copy including returns and refunds', () => {
  for (const status of ['paid', 'completed', 'success', 'failed', 'returned', 'refunded', 'declined',
    'rejected', 'cancelled', 'canceled']) {
    const result = run([collection({qonto_collection_status_raw: status}), order(), collection()]);
    assert.equal(result.count, 0, status);
    assert.equal(result.nextDate, '', status);
  }
  assert.equal(run([order(), collection()], 38000, {qontoReturnedCollections: {op: {status: 'returned'}}})
    .state, 'missing');
});

test('newest version of each collection wins across dates and duplicate copies', () => {
  const newer = collection({updated_at: '2026-12-28', amount: 123});
  const older = collection({updated_at: '2026-12-27', date: today, status: 'failed'});
  const result = run([newer, older, newer, order()], 12300);
  assert.equal(result.count, 1);
  assert.equal(result.nextCents, 12300);
  assert.equal(result.state, 'covered');
});

test('distinct orders on the same day are added, even if they occupy one slot', () => {
  const another = collection({qonto_direct_debit_collection_id: 'op-2', index: 1});
  const rows = [collection({index: 1}), another];
  const result = run(rows);
  assert.equal(result.state, 'excess');
  assert.equal(result.nextCents, 76000);
  assert.equal(result.count, 2);
  assert.equal(run(rows, 76000).state, 'uncertain');
  assert.equal(run([collection({index: 2}), another], 76000).state, 'covered');
});

test('an earlier rejection never poisons a later successful or rescheduled attempt', () => {
  const failed = collection({schedule_index: 1, status: 'returned', date: '2026-12-01'});
  const retry = order({schedule_index: 1, is_rejection_retry: true, qonto_direct_debit_subscription_id: 'retry'});
  assert.equal(run([failed, retry]).state, 'covered');
  const success = {...retry, status: 'completed', qonto_direct_debit_collection_id: 'retry-op'};
  assert.equal(run([failed, success], 0).state, 'covered');
  assert.equal(run([failed, success, order({index: 2})]).state, 'covered');
  assert.equal(run([success, order({index: 1})], 0).state, 'excess');
});

test('only recent, actually identified collections can be in flight', () => {
  const pending = {qonto_collection_status_raw: 'processing', date: '2026-12-22'};
  const recent = run([collection(pending)], 38000, {nextDirectDebitDate: null});
  assert.equal(recent.state, 'pending');
  assert.equal(recent.nextDate, '');
  assert.equal(recent.coveredCents, 38000);
  assert.equal(run([collection({...pending, date: today})]).state, 'pending');
  assert.equal(run([collection({...pending, date: due})]).state, 'covered');
  assert.equal(run([collection({...pending, date: '2026-12-21'})]).state, 'uncertain');
  assert.equal(run([order(pending)]).state, 'missing');
  assert.equal(run([collection({...pending, amount: 100})]).state, 'partial');
  assert.equal(run([collection({status: 'on_hold'})]).state, 'uncertain');
});

test('a historical plan mismatch never hides an identified order covering the balance', () => {
  const warning = 'Le montant de l’échéancier Qonto ne correspond pas au montant de cette fiche.';
  const fields = {qontoDirectDebitSyncWarning: warning, nextDirectDebitDate: due};
  assert.equal(run([order()], 38000, fields).state, 'covered');
  assert.equal(run([order()], 40000, fields).state, 'partial');
  for (const message of ['Rapprochement ambigu de prélèvements décalés.',
    'Plusieurs correspondances Qonto pour une même échéance.', 'La lecture des prélèvements Qonto a échoué.']) {
    const result = run([order()], 38000, {...fields, qontoDirectDebitSyncWarning: message});
    assert.equal(result.state, 'uncertain');
    assert.equal(result.nextDate, due);
    assert.ok(result.reason);
  }
});

test('browser global uses the Paris calendar date even before midnight UTC', () => {
  class Clock extends Date {
    constructor(...args) { super(...(args.length ? args : ['2026-07-14T22:15:00Z'])); }
  }
  const view = {Date: Clock, window: {}};
  vm.runInNewContext(fs.readFileSync(script, 'utf8'), view);
  const result = view.window.BillingSchedule.evaluate({directDebitInstallments: [
    order({date: '2026-07-14'}), order({date: '2026-07-15'}),
  ]}, 38000);
  assert.equal(result.nextDate, '2026-07-15');
  assert.equal(result.state, 'covered');
});
