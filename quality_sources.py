"""Read-only inputs for the internal quality view. No recovery, normalization or OAuth write."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

PARIS = ZoneInfo("Europe/Paris")


def clock():
    return datetime.now(PARIS)


def read_snapshot(host):
    # load_data can repair/rewrite the file, even when called from a GET. Read
    # a private copy of the atomically replaced file. Never touch the live cache.
    with open(host.DATA_FILE, "rb") as fp:
        data = json.load(fp)
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), list):
        raise ValueError("sessions unavailable")
    return data


def chorus_snapshot(directory):
    path = Path(directory) / "chorus.sqlite3"
    rows = []
    if not path.is_file():
        return rows, "absent"
    try:
        # The normal Chorus helper also initializes the schema and can update links.
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            db.execute("PRAGMA query_only=ON")
            for key, qid, payload in db.execute("SELECT line_id,qid,details FROM tracking WHERE enabled=1"):
                info = json.loads(payload)
                if not isinstance(info, dict):
                    raise ValueError
                rows.append((key, qid, info))
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return [], "indisponible"
    return rows, "lu"


def backup_age(host, now):
    try:
        newest = max((p.stat().st_mtime for p in Path(host.BACKUP_DIR).glob("data_json.*.json")
                      if p.is_file() and p.stat().st_size), default=None)
        return int((now.timestamp() - newest) // 3600) if newest else None
    except OSError:
        return None


def _invoice(host, source):
    # Retain neither invoice PDFs, names, banking details nor raw provider data.
    total = source.get("total_amount")
    if (isinstance(total, dict) and total.get("currency") not in (None, "", "EUR")
            or source.get("currency") not in (None, "", "EUR")):
        return None
    def cents(fields, cents_fields):
        values = set()
        for key in fields:
            item = host._qonto_money_value(source.get(key))
            if item is not None:
                if isinstance(source.get(key), dict) and source[key].get("currency") not in (None, "", "EUR"):
                    raise ValueError
                values.add(host.money_value_to_cents(item))
        for key in cents_fields:
            if source.get(key) not in (None, ""):
                values.add(int(str(source[key])))
        if len(values) > 1:
            raise ValueError
        return next(iter(values), None)

    total = cents(("total_amount",), ("total_amount_cents",))
    paid = cents(("amount_paid", "paid_amount"), ("amount_paid_cents", "paid_amount_cents"))
    due = cents(("remaining_amount", "amount_due"), ("remaining_amount_cents",))
    if not total or total < 0:
        return None
    state = str(source.get("status") or "").lower()
    if paid is None and due is not None:
        paid = total - due
    elif paid is None and state == "paid":
        paid = total
    conflict = ((paid is not None and not 0 <= paid <= total) or
                (due is not None and due != total - paid) or (state == "paid" and paid != total))
    record = dict(number=str(source.get("number") or ""), state=state,
                  total=total, paid=None if conflict else paid, conflict=conflict)
    for field in ("issue_date", "due_date"):
        if source.get(field):
            record[field] = str(source[field])[:10]
    if conflict:
        # Display the contradictory figures, but never use them as a receipt.
        record.update(reported_paid=paid, reported_due=due)
    return record


def qonto_snapshot(host, stop):
    """Bounded GETs using the existing API-key connection. Partial is never empty proof."""
    invoices = {}
    if not host._qonto_is_configured() or host._qonto_base_url() != host.QONTO_API_BASE_URL_DEFAULT:
        return invoices, "non connecté"
    partial = False
    try:
        for page in range(1, 61):
            if stop.is_set():
                break
            # The generic client logs the response body. Do not copy it to logs.
            response = requests.get(host.QONTO_API_BASE_URL_DEFAULT + "/v2/client_invoices",
                                    headers=host.get_qonto_headers(), allow_redirects=False,
                                    params={"per_page": 100, "page": page, "sort_by": "created_at:desc",
                                            "exclude_imported": "false"},
                                    timeout=(3, 10))
            if response.status_code != 200:
                break
            payload = response.json()
            batch = payload.get("client_invoices")
            if not isinstance(batch, list):
                break
            previous = len(invoices)
            for item in batch:
                if not isinstance(item, dict) or not item.get("id"):
                    partial = True
                    continue
                try:
                    record = _invoice(host, item)
                except (TypeError, ValueError, ArithmeticError, AttributeError):
                    record = None
                if record:
                    existing = invoices.get(str(item["id"]))
                    if existing and existing != record:
                        partial = True
                        record.update(conflict=True, paid=None)
                    invoices[str(item["id"])] = record
                else:
                    partial = True
            if not host._qonto_invoice_list_has_next_page(payload, page, len(batch), 100):
                return invoices, "partiel" if partial else "lu"
            if previous == len(invoices) or stop.wait(0.35):
                break
    except (requests.RequestException, OSError, TypeError, ValueError, AttributeError):
        pass
    return invoices, "partiel" if invoices else "indisponible"
