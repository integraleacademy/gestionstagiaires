"""Read the Academy's own administrative records without opening any provider connection."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import os
import re
import threading
import time
from zoneinfo import ZoneInfo

from flask import abort, jsonify, request
import msgspec

PARIS = ZoneInfo("Europe/Paris")
PATH = "/api/integrations/finance/overview"
CENTRES = {"paris": "Paris", "puget": "Var", "auvergne": "Cantal", "cantal": "Cantal"}
COURSES = {"aps": "APS", "a3p-apr": "A3P", "ssiap-1": "SSIAP 1", "ssiap-2": "SSIAP 2",
           "ssiap-3": "SSIAP 3", "desp-dssp": "DESP / DSSP", "desp-vae": "DESP VAE",
           "afc": "AFC", "vtc": "VTC", "general": "Général"}
ISSUED = {"finalized", "sent", "paid", "external_generated", "partially_paid", "overdue"}


class Source(msgspec.Struct):
    sessions: list[msgspec.Raw]
    billing_lines: list[dict] | None = None


def _reference(prefix, key):
    return prefix + "-" + hashlib.sha256(key.encode()).hexdigest()[:16]


def _day(value):
    try:
        stamp = datetime.fromisoformat(str(value))
        if stamp.tzinfo:
            stamp = stamp.astimezone(PARIS)
        return stamp.date().isoformat()
    except (ValueError, OverflowError):
        return None


def _amount(row):
    # A recorded invoice part supersedes the financing envelope.
    for field in ("invoicePartCents", "qonto_total_amount_cents", "amountTTC", "amount"):
        value = row.get(field)
        if value is None or value == "":
            continue
        try:
            number = Decimal(str(value).replace(",", "."))
            if field in ("amountTTC", "amount"):
                number *= 100
            if number.is_finite() and 0 < number <= 10**12 and number == int(number):
                return int(number)
        except (ValueError, InvalidOperation, OverflowError):
            pass
        return None
    return None


def _training(host, catalogue, training, key):
    info = catalogue.local_identity(host, training)
    start = _day(host._session_get(training, "date_start"))
    end = _day(host._session_get(training, "date_end"))
    if not start or not end or end < start:
        return None
    source = (training.get(catalogue.STATE) or {}).get("source") or {}
    if source.get("deleted") or source.get("unscheduled"):
        return None
    capacity = source.get("capacity")
    if type(capacity) is not int or capacity <= 0:
        capacity = None
    title = COURSES.get(info.get("slug"))
    if not title:
        kind = str(host._session_get(training, "training_type")).upper()
        title = next((name for name in ("BTS", "BACHELOR", "FPA", "ALTERNANCE", "SST", "TP")
                      if kind.startswith(name)), "Autre")
    centre = CENTRES.get(source.get("centre") or info.get("centre"), "À préciser")
    return {"ref": _reference("S", key), "course": title, "centre": centre, "start": start, "end": end,
            "count": len(host._registered_trainees(training)), "capacity": capacity}


def _invoices(host, lines, own, first, today):
    result, identifiers, excluded = [], set(), 0
    for line in lines:
        session_id = str(line.get("sessionId") or "")
        if session_id not in own:
            continue
        status = host._normalize_billing_invoice_status(line.get("invoiceStatus"))
        if status not in ISSUED or line.get("cancelledAt"):
            continue
        number = str(line.get("qontoInvoiceNumber") or "").strip().upper()
        provider_id = str(line.get("qontoInvoiceId") or "").strip()
        keys = set()
        if number:
            keys.add("number:" + number)
        if provider_id:
            keys.add("id:" + provider_id)
        issued = _day(line.get("issueDate") or line.get("issue_date") or line.get("invoiceDate")
                      or line.get("invoice_date") or line.get("finalizedAt") or line.get("invoiceGeneratedAt"))
        amount = _amount(line)
        if issued and issued < first:
            continue
        if (not issued or issued > today or not keys or keys & identifiers or not amount
                or line.get("currency") not in (None, "", "EUR") or line.get("qontoCreditNoteId")
                or line.get("creditNoteStatus") not in (None, "", "none", "not_generated", "cancelled")):
            excluded += 1
            continue
        identifiers.update(keys)
        ref = number if re.fullmatch(r"[A-Z0-9][A-Z0-9./_-]{1,60}", number) else _reference("F", provider_id or number)
        payment = line.get("paymentStatus")
        if status == "paid" or payment == "paid":
            label = "Marquée payée"
        elif status == "partially_paid" or payment in ("partial", "partially_paid"):
            label = "Partielle"
        else:
            label = "Émise"
        category = str(line.get("financingType") or "").upper()
        channel = category if category in ("CPF", "OPCO", "AIF", "AFC", "POEI", "FRANCE TRAVAIL", "ENTREPRISE") else "Autre"
        result.append({"ref": ref, "session": _reference("S", session_id), "amount": amount,
                       "date": issued, "due": _day(line.get("dueDate") or line.get("due_date")),
                       "status": label, "channel": channel})
    return result, excluded


def project(host, catalogue, source, now):
    first = f"{now.year - 1}-01-01"
    today = now.date().isoformat()
    sessions, own = [], set()
    for raw in source.sessions:
        training = msgspec.json.decode(raw)
        key = str(training.get("id") or "")
        if not key or not catalogue.own(host, training):
            continue
        if key in own:
            raise ValueError("ambiguous session")
        own.add(key)
        if training.get("archived") or training.get("exclude_from_sales_tracking"):
            continue
        row = _training(host, catalogue, training, key)
        if row and row["end"] >= first:
            sessions.append(row)
    if source.billing_lines is None:
        raise ValueError("missing billing register")
    since = max(first, host.BILLING_START_DATE.isoformat())
    invoices, excluded = _invoices(host, source.billing_lines, own, since, today)
    return {"version": 1, "source": "billing", "as_of": now.isoformat(timespec="seconds"),
            "since": since, "sessions": sessions, "invoices": invoices, "excluded": excluded}


def register(host, catalogue):
    lock = threading.Lock()
    cached = {}

    @host.app.get(PATH)
    def finance_overview():
        token = os.environ.get("FINANCE_BILLING_READ_KEY", "")
        if len(token) < 32 or not hmac.compare_digest(
            request.headers.get("Authorization", "").encode(), ("Bearer " + token).encode()
        ):
            abort(403)
        with lock:
            if time.monotonic() >= cached.get("until", 0):
                try:
                    with open(host.DATA_FILE, "rb") as stream:
                        source = msgspec.json.decode(stream.read(), type=Source)
                    payload = project(host, catalogue, source, datetime.now(PARIS))
                except (OSError, ValueError, TypeError, msgspec.DecodeError):
                    abort(503)
                cached.update(payload=payload, until=time.monotonic() + 60)
            return jsonify(cached["payload"]), 200, {"Cache-Control": "private, no-store"}
