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
    normalized = host.normalize_qonto_invoice_payment_data(source)
    if not normalized["qonto_total_amount_cents"]:
        return None
    state = str(source.get("status") or "").lower()
    paid_known = state == "paid" or any(source.get(k) is not None for k in (
        "amount_paid", "paid_amount", "amount_paid_cents", "paid_amount_cents",
        "remaining_amount", "remaining_amount_cents", "amount_due"))
    return dict(number=str(source.get("number") or ""), state=state,
                total=normalized["qonto_total_amount_cents"],
                paid=normalized["qonto_amount_paid_cents"] if paid_known else None)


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
