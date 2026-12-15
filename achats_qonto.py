"""Qonto achats. Seuls les débits comptabilisés et le dépôt d'un PDF sont exposés.

Le demandeur vérifie le fournisseur, le destinataire et la facture. Ici on vérifie
à nouveau la société bancaire, l'opération et l'absence de justificatif, et on
interdit un nouvel envoi après une réponse incertaine, même après redémarrage.
Aucun contenu de facture, libellé ni identifiant bancaire en clair dans le journal.
"""
import base64
import hashlib
import io
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, time as wall_time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from pypdf import PdfReader

BASE = "https://thirdparty.qonto.com/v2"
PARIS = ZoneInfo("Europe/Paris")
MAX_PDF = 5 * 1024 * 1024
MAX_PAGES = 100


class _Error(Exception):
    def __init__(self, code, status=502):
        self.code, self.status = code, status


def _read(client, path, **params):
    try:
        res = client.get(BASE + path, params=params, timeout=(4, 12), allow_redirects=False)
        if res.status_code in (401, 403):
            raise _Error("qonto_access", 403)
        if res.status_code == 429:
            raise _Error("qonto_rate_limit", 429)
        if res.status_code != 200:
            raise _Error("qonto_unavailable")
        result = res.json()
    except (requests.RequestException, ValueError):
        raise _Error("qonto_unavailable") from None
    if not isinstance(result, dict):
        raise _Error("qonto_invalid_response")
    return result


def _organization(client, siren):
    org = _read(client, "/organization").get("organization")
    if not isinstance(org, dict) or not isinstance(org.get("bank_accounts"), list):
        raise _Error("qonto_invalid_response")
    number = re.sub(r"[\s.\-]", "", str(org.get("legal_number") or ""))
    if not re.fullmatch(r"[0-9]{9}(?:[0-9]{5})?", number) or number[:9] != siren:
        raise _Error("organization_mismatch", 409)
    accounts = []
    for account in org["bank_accounts"]:
        if account.get("status") != "active" or account.get("is_external"):
            continue
        if account.get("id"):
            accounts.append(("bank_account_id", account["id"]))
        elif account.get("iban"):
            accounts.append(("iban", account["iban"]))
        else:
            raise _Error("qonto_invalid_response")
    if not accounts:
        raise _Error("no_active_account", 409)
    return str(org.get("legal_name") or "")[:200], list(dict.fromkeys(accounts))


def _normalize(item, start, today):
    if (item.get("side") != "debit" or item.get("status") != "completed"
            or item.get("is_external_transaction")):
        return None
    when = datetime.fromisoformat(item["settled_at"].replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise _Error("qonto_invalid_response")
    day = when.astimezone(PARIS).date()
    if not start <= day <= today:
        return None
    cents = item["amount_cents"]
    if type(cents) is not int:
        raise _Error("qonto_invalid_response")
    if not cents:
        return None
    if not isinstance(item.get("attachment_ids"), list) and not isinstance(item.get("attachments"), list):
        raise _Error("qonto_invalid_response")
    return {
        "id": str(uuid.UUID(item["id"])),
        "cents": abs(cents),
        "day": day.isoformat(),
        "label": " ".join(str(item.get("label") or item.get("clean_counterparty_name") or "").split())[:240],
        "currency": item["currency"],
        "attached": bool(item.get("attachment_ids") or item.get("attachments")),
        "excluded": item.get("attachment_required") is not True or bool(item.get("attachment_lost")),
    }


def _list(client, accounts, page, start, today, *, exact_day=False):
    since = datetime.combine(start, wall_time.min, PARIS).astimezone(timezone.utc)
    bounds = {}
    if exact_day:
        until = datetime.combine(today, wall_time.max, PARIS).astimezone(timezone.utc)
        bounds["settled_at_to"] = until.isoformat().replace("+00:00", "Z")
    rows, more = {}, False
    for field, identifier in accounts:
        response = _read(client, "/transactions", **{
            **bounds, field: identifier, "side": "debit", "status[]": "completed",
            "settled_at_from": since.isoformat().replace("+00:00", "Z"),
            "sort_by": "settled_at:asc", "page": page, "per_page": 100,
        })
        batch = response.get("transactions")
        meta = response.get("meta")
        if not isinstance(batch, list) or not isinstance(meta, dict) or len(batch) > 100:
            raise _Error("qonto_invalid_response")
        if int(meta.get("current_page", page)) != page:
            raise _Error("qonto_pagination")
        if "next_page" in meta:
            if meta["next_page"] not in (None, page + 1):
                raise _Error("qonto_pagination")
            following = meta["next_page"] is not None
        elif "total_pages" in meta:
            following = int(meta["total_pages"]) > page
        else:
            raise _Error("qonto_pagination")
        if following and (not batch or page >= MAX_PAGES):
            raise _Error("qonto_pagination")
        more = more or following
        for item in batch:
            if field == "bank_account_id" and item.get("bank_account_id", identifier) != identifier:
                raise _Error("qonto_invalid_response")
            row = _normalize(item, start, today)
            if row:
                rows[row["id"]] = row
    return {"transactions": list(rows.values()), "more": more}


def _pdf(encoded):
    if not isinstance(encoded, str) or len(encoded) > ((MAX_PDF + 2) // 3) * 4:
        raise _Error("invalid_pdf", 400)
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_PDF or not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-1024:]:
            raise ValueError
        reader = PdfReader(io.BytesIO(raw), strict=True)
        if reader.is_encrypted:
            raise ValueError
        root = reader.trailer["/Root"]
        names = root.get("/Names")
        action = root.get("/OpenAction")
        if ("/AA" in root or (names and "/JavaScript" in names.get_object())
                or (action and isinstance(action.get_object(), dict)
                    and action.get_object().get("/S") != "/GoTo")):
            raise ValueError
        if not 1 <= int(root["/Pages"]["/Count"]) <= 100 or not 1 <= len(reader.pages) <= 100:
            raise ValueError
    except Exception:
        raise _Error("invalid_pdf", 400) from None
    return raw


def _in_active_account(client, accounts, current, row):
    # The single-transaction endpoint may omit bank_account_id. In that case,
    # verify membership by looking up the exact operation on that day.
    account_id = current.get("bank_account_id")
    if account_id and ("bank_account_id", account_id) in accounts:
        return True
    if account_id and all(field == "bank_account_id" for field, _ in accounts):
        return False
    day = datetime.fromisoformat(row["day"]).date()
    for page in range(1, MAX_PAGES + 1):
        batch = _list(client, accounts, page, day, day, exact_day=True)
        for candidate in batch["transactions"]:
            if candidate["id"] == row["id"]:
                return candidate == row
        if not batch["more"]:
            break
    return False


def _attach(client, payload, accounts, start, today, siren, directory):
    try:
        txid = str(uuid.UUID(payload["id"]))
        if (txid != payload["id"] or type(payload["cents"]) is not int or payload["cents"] <= 0
                or not isinstance(payload["day"], str)):
            raise ValueError
    except (KeyError, AttributeError, ValueError, TypeError):
        raise _Error("invalid_transaction", 400) from None
    raw = _pdf(payload.get("pdf"))
    path = "/transactions/" + txid
    current = _read(client, path, **{"includes[]": "attachments"}).get("transaction")
    if not isinstance(current, dict):
        raise _Error("qonto_invalid_response")
    row = _normalize(current, start, today)
    if (not row or any(row[k] != payload[k] for k in ("id", "day", "cents"))
            or row["currency"] != "EUR" or row["excluded"]):
        raise _Error("transaction_changed", 409)
    if row["attached"]:
        raise _Error("already_attached", 409)
    if not _in_active_account(client, accounts, current, row):
        raise _Error("transaction_changed", 409)

    identity = hashlib.sha256((siren + ":" + txid).encode()).hexdigest()
    digest = hashlib.sha256(siren.encode() + raw).hexdigest()
    idem = str(uuid.uuid5(uuid.NAMESPACE_URL, "qonto:achats:" + identity + ":" + digest))
    file_path = Path(directory) / "achats-qonto-sends.sqlite3"
    with closing(sqlite3.connect(file_path, timeout=4)) as db:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS sends (
                tx TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE,
                started INTEGER NOT NULL, state TEXT NOT NULL)""")
            try:
                db.execute("INSERT INTO sends VALUES (?,?,?,'pending')", (identity, digest, int(time.time())))
            except sqlite3.IntegrityError:
                raise _Error("already_submitted", 409) from None
        # The reservation is durable *before* POST. Never replay on 5xx, timeout or crash.
        try:
            res = client.post(
                BASE + path + "/attachments",
                files={"file": ("facture.pdf", raw, "application/pdf")},
                headers={"X-Qonto-Idempotency-Key": idem},
                timeout=(4, 22), allow_redirects=False,
            )
        except requests.RequestException:
            raise _Error("upload_uncertain") from None
        if res.status_code in (400, 401, 403, 404, 413, 415, 422, 429):
            with db:
                db.execute("DELETE FROM sends WHERE tx=?", (identity,))
            if res.status_code in (401, 403):
                raise _Error("qonto_access", 403)
            if res.status_code == 429:
                raise _Error("qonto_rate_limit", 429)
            raise _Error("upload_rejected", 422)
        if res.status_code not in (200, 201, 202, 204):
            raise _Error("upload_uncertain")
        with db:
            db.execute("UPDATE sends SET state='accepted' WHERE tx=?", (identity,))
    return {"ok": True}


def perform(payload, login, secret, siren, directory):
    """Fixed API surface. Returns (JSON-compatible dict, HTTP status code)."""
    try:
        if not isinstance(payload, dict) or payload.get("action") not in ("list", "attach"):
            raise _Error("invalid_action", 400)
        page = payload.get("page", 1)
        if type(page) is not int or not 1 <= page <= MAX_PAGES:
            raise _Error("invalid_page", 400)
        if not login or not secret or not re.fullmatch(r"[0-9]{9}", str(siren)):
            raise _Error("qonto_config", 503)
        siren = str(siren)
        today = datetime.now(PARIS).date()
        start = today - timedelta(days=89)
        with requests.Session() as client:
            client.trust_env = False
            client.headers.update({"Authorization": f"{login}:{secret}", "Accept": "application/json"})
            name, accounts = _organization(client, siren)
            if payload["action"] == "list":
                result = _list(client, accounts, page, start, today)
                result.update(organization=name, registration=siren)
            else:
                result = _attach(client, payload, accounts, start, today, siren, directory)
        return result, 200
    except _Error as exc:
        return {"error": exc.code}, exc.status
    except sqlite3.Error:
        return {"error": "journal_unavailable"}, 503
    except Exception:
        # Never forward an exception containing Qonto responses, headers, URLs or labels.
        return {"error": "qonto_invalid_response"}, 502
