// Read-only view of the remaining bank orders on one invoice, never a receipt.
(function (root) {
  'use strict';

  const actionable = new Set(['scheduled', 'active', 'pending', 'processing', 'in_progress', 'on_hold']);
  const processing = new Set(['pending', 'processing', 'in_progress']);
  const paid = new Set(['paid', 'completed', 'success', 'succeeded']);
  const rejected = new Set(['failed', 'returned', 'refunded', 'declined', 'rejected']);
  const terminal = new Set([...paid, ...rejected, 'cancelled', 'canceled']);
  const inactive = new Set([...terminal, 'deleted', 'expired', 'suspended', 'abandoned',
    'pending_mandate_signature', 'pending_signature']);
  const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
  const normalize = value => String(value || '').trim().toLowerCase();
  const paris = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Europe/Paris', year: 'numeric', month: '2-digit', day: '2-digit',
  });

  function isoDay(value) {
    const day = String(value || '').trim().slice(0, 10);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return '';
    const parsed = new Date(day + 'T00:00:00Z');
    return Number.isFinite(parsed.valueOf()) && parsed.toISOString().slice(0, 10) === day ? day : '';
  }

  function bankId(value) {
    const id = typeof value === 'string' ? value.trim() : '';
    return /^(0|none|null|undefined|false)$/i.test(id) ? '' : id;
  }

  function amountCents(item) {
    // Local edits are not bank instructions. Only the original amount is reliable.
    const cents = !item.tracking_pending_qonto && item.amount_cents != null;
    const value = item.tracking_pending_qonto ? item.qonto_original_amount :
      cents ? item.amount_cents : item.amount;
    const raw = String(value ?? '').replace(/\s/g, '').replace(',', '.').replace(/€$/, '');
    if (!/^\d+(\.\d+)?$/.test(raw)) return null;
    const result = cents ? Number(raw) : Math.round((Number(raw) + Number.EPSILON) * 100);
    return Number.isSafeInteger(result) && result > 0 ? result : null;
  }

  function sum(items) {
    if (items.some(item => item.amountCents == null)) return null;
    const cents = items.reduce((total, item) => total + item.amountCents, 0);
    return Number.isSafeInteger(cents) ? cents : null;
  }

  // Match _next_direct_debit_date: use the latest version of a bank ID and
  // prefer the actual collection to the subscription's calendar copy.
  function bankRows(line) {
    const plan = line.sepa_payment_plan?.installments;
    const source = Array.isArray(plan) && plan.length ? plan : line.directDebitInstallments;
    const rows = new Map();
    for (const item of Array.isArray(source) ? source : []) {
      const cid = bankId(item?.qonto_direct_debit_collection_id);
      const sid = bankId(item?.qonto_direct_debit_subscription_id);
      if (!cid && (!sid || item.qonto_projection_only)) continue;
      const date = isoDay(item.tracking_pending_qonto ? item.qonto_original_due_date : item.date || item.due_date);
      const status = cid && own(line.qontoReturnedCollections || {}, cid) ? 'returned' :
        normalize(item.qonto_collection_status_raw || item.status || 'scheduled');
      const occurrence = sid + ':' + date;
      const key = cid ? 'c:' + cid : 's:' + occurrence;
      const updated = String(item.updated_at || '');
      const previous = rows.get(key);
      if (previous && (updated < previous.updated ||
          (updated === previous.updated && terminal.has(previous.status) && !terminal.has(status)))) continue;
      rows.set(key, {cid, sid, date, occurrence, status, updated, item});
    }
    const values = [...rows.values()];
    const collected = new Set(values.filter(row => row.cid && row.sid).map(row => row.occurrence));
    return values.filter(row => row.cid || !collected.has(row.occurrence));
  }

  function evaluate(line, remainingCents, todayISO) {
    line = line || {};
    const today = isoDay(todayISO) || paris.format(new Date());
    const dateField = ['nextDirectDebitDate', 'next_direct_debit_date'].find(key => own(line, key));
    const apiDay = dateField && isoDay(line[dateField]);
    const warning = normalize(line.qontoDirectDebitSyncWarning);
    const rows = [];
    const slots = new Set();
    let duplicate = false, inFlight = false, stale = false, invalid = false, held = false;
    for (const {cid, date, status, item} of bankRows(line)) {
      if (!actionable.has(status)) continue;
      if (!cid && (inactive.has(normalize(item.qonto_subscription_status)) ||
          item.rejection_treated || item.rejection_treated_at || item.replaced_by_direct_debit_subscription_id ||
          item.retry_superseded || (item.excluded_from_schedule_totals && !item.tracking_removed_at))) continue;
      if (!date) {
        invalid = true;
        continue;
      }
      // Only a collection in progress can cover a past date, for at most a
      // week. A recurring subscription by itself never proves presentation.
      const processingNow = cid && processing.has(status) && date <= today;
      if (date < today && (!processingNow || Date.parse(today) - Date.parse(date) > 7 * 86400000)) {
        if (processingNow) stale = true;
        continue;
      }
      const slot = Number(item.schedule_index || item.index);
      if (slot > 0 && slots.has(slot)) duplicate = true;
      if (slot > 0) slots.add(slot);
      if (item.duplicate_qonto_schedule) duplicate = true;
      if (processingNow) inFlight = true;
      if (status === 'on_hold') held = true;
      rows.push({date, amountCents: amountCents(item), status});
    }
    rows.sort((a, b) => a.date.localeCompare(b.date));
    const first = rows.find(row => row.date >= today)?.date || '';
    // An explicit null from the API cannot be filled from the local plan.
    const nextDate = dateField ? (apiDay && apiDay >= today ? apiDay : '') : first;
    const mismatch = nextDate !== first;
    const items = mismatch ? rows.filter(row => row.date < today || (nextDate && row.date >= nextDate)) : rows;
    if (nextDate && !items.some(row => row.date === nextDate)) {
      items.push({date: nextDate, amountCents: null, status: 'scheduled'});
      items.sort((a, b) => a.date.localeCompare(b.date));
    }
    const nextCents = nextDate ? sum(items.filter(row => row.date === nextDate)) : null;
    const coveredCents = mismatch || invalid ? null : sum(items);
    const result = (state, reason = '') => ({
      state, nextDate, nextCents, coveredCents, count: items.length, reason, items,
    });

    if (mismatch) return result('uncertain', 'La date Qonto et le détail des échéances ne concordent pas.');
    if (invalid) return result('uncertain', 'Date de prélèvement à vérifier.');
    if (coveredCents == null) return result('uncertain', 'Montant de prélèvement à vérifier.');
    if (held) return result('uncertain', 'Prélèvement suspendu dans Qonto.');
    if (/ambigu|plusieurs correspondances/.test(warning)) return result('uncertain', 'Rapprochement Qonto ambigu.');
    if (/indisponible|échoué/.test(warning)) return result('uncertain', 'Synchronisation Qonto à vérifier.');
    if (!Number.isFinite(remainingCents)) return result('uncertain', 'Solde de la facture à vérifier.');

    // Same threshold as payment-balance.js, without rounding each instalment.
    const difference = coveredCents - Math.max(0, Math.round(remainingCents));
    if (difference >= 10) return result('excess', 'Le montant programmé dépasse le solde.');
    if (duplicate) return result('uncertain', 'Plusieurs prélèvements pour la même échéance.');
    if (difference <= -10) {
      if (stale) return result('uncertain', 'Ancien prélèvement toujours en traitement.');
      if (items.length) return result('partial', 'Le montant programmé ne couvre pas tout le solde.');
      if (warning) return result('uncertain', 'Échéancier Qonto à vérifier.');
      return result('missing', 'Aucun prélèvement confirmé pour le solde.');
    }
    return inFlight ? result('pending', 'Prélèvement en cours de traitement.') : result('covered');
  }

  const api = {evaluate};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.BillingSchedule = api;
})(typeof window !== 'undefined' ? window : globalThis);
