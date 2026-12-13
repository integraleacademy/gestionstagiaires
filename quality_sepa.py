"""Reconcile invoiced receipts, local instalments and Qonto collections. Never write or refresh OAuth."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import time

import requests


def _pages(host, stop, headers, resource, keys):
    # Fail closed on incomplete pagination. Only GET these two fixed endpoints.
    seen = set()
    for page in range(1, 41):
        if stop.is_set():
            raise ValueError
        response = requests.get(host.QONTO_API_BASE_URL_DEFAULT + "/v2/sepa/" + resource,
                                headers=headers, allow_redirects=False,
                                params={"page": page, "per_page": 100}, timeout=(3, 8))
        if response.status_code != 200:
            raise ValueError
        payload = response.json()
        rows = next((payload[k] for k in keys if isinstance(payload.get(k), list)), None)
        if rows is None:
            raise ValueError
        for row in rows:
            key = row.get("id")
            if not key or key in seen:
                raise ValueError
            seen.add(key)
            yield key, row
        if not host._qonto_invoice_list_has_next_page(payload, page, len(rows), 100):
            return
        if not rows or stop.wait(0.35):
            raise ValueError
    raise ValueError


def _amount(host, row):
    amount = row.get("amount")
    if row.get("currency") not in (None, "", "EUR") or (
        isinstance(amount, dict) and amount.get("currency") not in (None, "", "EUR")
    ):
        raise ValueError
    return host._qonto_collection_amount_cents(row)


def snapshot(host, data, stop):
    """Reuse only an existing read grant on the service. No generic client or response logging."""
    try:
        if not data.get("qonto_oauth") or host._qonto_base_url() != host.QONTO_API_BASE_URL_DEFAULT:
            return None, "non connecté"
        if not host._qonto_oauth_connected(data) or not host._qonto_oauth_has_scope("sepa_direct_debit.read", data):
            return None, "lecture non autorisée"
        if int(data["qonto_oauth"].get("expires_at") or 0) <= time.time()+60:
            return None, "session expirée"
        token = host._qonto_oauth_access_token(data)
        if not token:
            return None, "session expirée"
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        schedules, payments = {}, {}
        for sid, sub in _pages(host, stop, headers, "direct_debit_subscriptions",
                               ("direct_debit_subscriptions", "subscriptions", "items")):
            calendar = {k: sub.get(k) for k in (
                "schedule_type", "initial_collection_date", "schedule_next_collection_date", "schedule_end_date",
                "schedule_total_collection_count", "schedule_custom_unit", "schedule_custom_interval")}
            schedules[sid] = dict(id=sid, status=str(sub.get("status") or "").lower(),
                                  date=sub.get("schedule_next_collection_date") or sub.get("initial_collection_date"),
                                  amount_cents=_amount(host, sub), _calendar=calendar,
                                  match=(host._qonto_subscription_mandate_id(sub),
                                         host._qonto_billing_reference_key(host._qonto_subscription_reference(sub))))
        for cid, row in _pages(host, stop, headers, "direct_debit_collections",
                               ("direct_debit_collections", "collections", "items")):
            amount = _amount(host, row)
            payments[cid] = dict(id=cid, subscription_id=row.get("direct_debit_subscription_id"),
                                 status=str(row.get("status") or "").lower(), date=row.get("collection_date"),
                                 amount_cents=amount, remaining_cents=amount)
        return (schedules, payments), "lu"
    except (requests.RequestException, OSError, TypeError, ValueError, AttributeError, ArithmeticError, KeyError):
        return None, "lecture incomplète"


def _links(host, line):
    """Only immutable links or the combination of mandate AND exact invoice reference."""
    items = host._sepa_installments(deepcopy(line))
    sids, cids = set(), set()
    attached = {it.get("qonto_direct_debit_subscription_id") for it in items if it.get("qonto_attachment")}
    for it in [line, *items]:
        sid = it.get("qonto_direct_debit_subscription_id")
        if sid and sid not in attached:
            sids.add(sid)
        cid = it.get("qonto_direct_debit_collection_id")
        if cid:
            cids.add(cid)
    for cid, item in host._qonto_returned_collections(deepcopy(line)).items():
        cids.add(cid)
        if item.get("subscription_id") and item["subscription_id"] not in attached:
            sids.add(item["subscription_id"])
    mandate = line.get("qonto_direct_debit_mandate_id")
    references = {(mandate, str(line[k]).strip().casefold())
                  for k in ("qontoInvoiceNumber", "qontoInvoiceId", "id") if mandate and line.get(k)}
    return sids, cids, references


def _newer(row, at):
    if not at:
        return False
    for name in ("qontoLastSyncedAt", "qontoDirectDebitLastSyncedAt", "qontoBankTransferSyncedAt", "qonto_last_synced_at"):
        stamp = row.get(name)
        if not stamp:
            continue
        try:
            event = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if not event.tzinfo:
                event = event.replace(tzinfo=timezone.utc)
            if event.timestamp() > at.timestamp()+1:
                return True
        except (ValueError, OverflowError, TypeError):
            return True
    return False


def compare(host, index, snapshot, today, at=None):
    """Disallow allocations across multiple invoices. Return only totals for each in-memory row."""
    if snapshot is None:
        return {}
    subs, collections = snapshot
    owners, by_collection, references = defaultdict(set), defaultdict(set), defaultdict(set)
    candidates, result = {}, {}
    for key, lines in index.items():
        for row in lines:
            try:
                sids, cids, refs = _links(host, row)
            except (TypeError, ValueError, AttributeError, ArithmeticError):
                result[id(row)] = {"uncertain": True}
                continue
            if not (sids or cids or refs):
                continue
            # Keep ownership at the invoice level even within the same registration.
            owner = (key, row.get("qontoInvoiceId") or row.get("id") or id(row))
            for sid in sids:
                owners[sid].add(owner)
            for cid in cids:
                by_collection[cid].add(owner)
            for ref in refs:
                references[ref].add(owner)
            candidates[id(row)] = (owner, row, sids, cids)
    for sid, sub in subs.items():
        owners[sid].update(references.get(sub["match"], ()))
    rejected = set()
    programs, receipts = defaultdict(dict), defaultdict(dict)
    for sid, keys in owners.items():
        if len(keys) > 1:
            rejected.update(keys)
        elif keys and sid in subs:
            programs[next(iter(keys))][sid] = subs[sid]
    for cid, item in collections.items():
        keys = by_collection.get(cid, set()) | owners.get(item["subscription_id"], set())
        if len(keys) > 1:
            rejected.update(keys)
        elif keys:
            receipts[next(iter(keys))][cid] = item
    for key, (owner, row, sids, cids) in candidates.items():
        programs_here, events = programs[owner], receipts[owner]
        if not (programs_here or events or sids or cids or owner in rejected or
                row.get("paymentMode") == "sepa_direct_debit" or row.get("directDebitInstallments")):
            continue
        if owner in rejected or _newer(row, at) or not (programs_here or events):
            result[key] = {"uncertain": True}
            continue
        try:
            known = {ev["subscription_id"] for ev in events.values()}
            if cids.difference(events) or sids.difference(programs_here, known):
                raise ValueError
            paid, failed = host.QONTO_PAID_COLLECTION_STATUSES, host.QONTO_REJECTED_COLLECTION_STATUSES
            open_states = {"scheduled", "in_progress", "pending", "processing"}
            closed = {"canceled", "cancelled"}
            if any(ev["status"] not in paid | failed | open_states | closed or ev["amount_cents"] <= 0
                   for ev in events.values()):
                raise ValueError
            if any(sub["status"] not in open_states | closed | {"completed", "active"}
                   or (sub["status"] == "completed" and sid not in known)
                   for sid, sub in programs_here.items()):
                raise ValueError
            upcoming = host._bank_schedule_upcoming(deepcopy(programs_here), deepcopy(events), today)
            if any(it.get("remaining_cents") is None or it["remaining_cents"] <= 0 for it in upcoming):
                raise ValueError
            result[key] = dict(planned=sum(it["remaining_cents"] for it in upcoming),
                               paid=sum(ev["amount_cents"] for ev in events.values() if ev["status"] in paid),
                               rejected=sum(ev["amount_cents"] for ev in events.values() if ev["status"] in failed))
        except (KeyError, ValueError, TypeError, ArithmeticError, AttributeError):
            result[key] = {"uncertain": True}
    return result
