"""Minimal, account-scoped directory from the official EDOF dossier list."""
from datetime import datetime
import hmac
import os
import time
import unicodedata
from zoneinfo import ZoneInfo

import edof_dossier_dates as dates
from edof_readonly_test import ID_RE, SIRET
from edof_throttle import PortalThrottled

TTL = 86400
REFRESH_INTERVAL = 15 * 60
IDLE_REFRESH_INTERVAL = 6 * 3600
MAX_ROWS = 30000
FIRST_SESSION = "2026-01-01"


class IncompleteDirectory(ValueError):
    pass


def check_throttling(reply):
    if reply.status == 429:
        raise PortalThrottled(reply.headers.get("retry-after"))


def normalized(value):
    value = unicodedata.normalize("NFKD", value.casefold())
    return " ".join("".join(c if c.isalnum() else " " for c in value
                            if not unicodedata.combining(c)).split())


def private_headers(witness):
    """Forward portal auth only from a verified same-SIRET request to a fixed EDOF endpoint."""
    allowed = {"accept","authorization","x-xsrf-token","x-csrf-token","x-requested-with",
               "x-icdc-dgefp-token","x-icdc-origine","x-sessionid"}
    return {k:v for k,v in witness.all_headers().items() if k.lower() in allowed}


def text_field(value, limit):
    if isinstance(value, str):
        return " ".join(value.split())[:limit]
    return ""


def session_date(value):
    value = text_field(value, 10)
    if not value:
        return ""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def canonical_dates(row):
    return {**row, "session_start_date": session_date(row.get("session_start_date")),
            "session_end_date": session_date(row.get("session_end_date"))}


REQUEST_STATES = {"notprocessed", "not processed", "a traiter", "non traite", "received", "tobeprocessed",
                  "to be processed", "demande recue", "demande d inscription", "dossier non traite"}
ACCEPTED_STATES = {"accepted", "accepte", "dossier accepte", "accepte par le titulaire"}
HOLDER_CANCELLATION_STATES = {
    "canceledbyattendee", "cancelledbyattendee", "canceledbyattendeenotrealized", "cancelledbyattendeenotrealized",
    "annulation titulaire", "non realisee annulation titulaire", "annulation du titulaire",
    "annule par le titulaire", "annulee par le titulaire", "annulation par le titulaire",
}
CANCELED_STATES = HOLDER_CANCELLATION_STATES | {
    "canceled", "cancelled", "annule", "annulee", "annulation", "annule par l organisme",
    "canceledbyorganism", "canceledbycdc", "abandonnedbyattendeeatstepvalidated",
}


def canceled_state(raw):
    return raw in CANCELED_STATES or raw.startswith(("annule par ", "annulee par ", "annulation par "))


def holder_cancellation(row):
    return normalized(row.get("state") or "") in HOLDER_CANCELLATION_STATES


def in_scope(row):
    day = row.get("session_start_date")
    if day:
        return day >= FIRST_SESSION
    # A recent official change can precede the planned dates in the list DTO.
    state = normalized(row.get("state") or "")
    if state in ACCEPTED_STATES or state in HOLDER_CANCELLATION_STATES:
        return max(row.get("request_date") or "", row.get("state_at") or "") >= FIRST_SESSION
    return state in REQUEST_STATES and (row.get("request_date") or "") >= FIRST_SESSION


def dated_snapshot(snapshot):
    if not snapshot:
        return snapshot
    rows = (canonical_dates(row) for row in snapshot["rows"].values())
    return {**snapshot, "rows": {r["folder_id"]: r for r in rows if in_scope(r)}}


def email_proof(key, folder, email):
    # Scope the keyed digest to one dossier so the directory never retains contact addresses.
    if not key or not isinstance(email, str) or "@" not in email:
        return ""
    message = f"edof-email-v1\0{folder}\0{email.strip().casefold()}"
    return hmac.digest(key.encode(), message.encode(), "sha256").hex()


def project(row):
    if not isinstance(row, dict) or not ID_RE.fullmatch(str(row.get("id", ""))):
        raise IncompleteDirectory()
    attendee = row.get("attendee") or {}
    info = row.get("trainingActionInfo") or {}
    if not isinstance(attendee, dict) or not isinstance(info, dict):
        raise IncompleteDirectory()
    for ref in (row.get("trainingId"), row.get("trainingActionId"), info.get("sessionId")):
        if ref and (not isinstance(ref, str) or not ref.startswith(SIRET + "_")):
            raise IncompleteDirectory()
    solicitations = info.get("solicitations") or []
    ft_statuses = {normalized(text_field(item.get("status"), 80)) for item in solicitations
                   if isinstance(item, dict) and str(item.get("fundingType")) == "9"}
    ft_pending = "inprogress" in ft_statuses
    # A refused top-up is not a refusal of the CPF dossier itself. A new pending
    # or accepted solicitation takes precedence over an older refused one.
    ft_refused = bool(ft_statuses & {"refused", "rejected", "denied", "refuse", "refusee"}) and not (
        ft_pending or ft_statuses & {"accepted", "approved", "validated", "granted"})
    crm_ft = [{"fundingType": 9, "status": text_field(item.get("status"), 80),
               "submissionDate": dates.stamp(item.get("submissionDate")),
               "returnDate": dates.first(item, "returnDate", "decisionDate", "responseDate")}
              for item in solicitations if isinstance(item, dict) and str(item.get("fundingType")) == "9"
              and text_field(item.get("status"), 80)]
    proof = email_proof(os.environ.get("EDOF_CONNECTOR_KEY"), row["id"], attendee.get("email"))
    summary = {}
    if normalized(text_field(row.get("currentState"),80)) in {"notprocessed","not processed","non traite","a traiter","received","tobeprocessed"}:
        for key in ("indicativeDuration","weeklyDuration","hoursInCenter","hoursInCompany","totalIncl"):
            if isinstance(info.get(key), (str,int,float)) and not isinstance(info[key],bool):
                summary["priceTotal" if key=="totalIncl" else key] = str(info[key])[:25]
    return {**({"crm_ft_solicitations": crm_ft} if isinstance(info.get("solicitations"), list) else {}),
            **dates.project(row, info, solicitations, ft_pending, ft_refused, normalized, REQUEST_STATES),
            **({"email_proof": proof} if proof else {}),
            **({"offer_summary":summary} if summary else {}), "request_date":session_date(row.get("changingStateDate")), "ft_pending": ft_pending, "ft_refused": ft_refused, "service_done_validated": info.get("validatedServiceDone") is True,
            "payment_state": text_field(row.get("paymentState"), 80), **({"billing_state": text_field(row["currentBillingState"], 80)} if row.get("currentBillingState") else {}),
            "folder_id": str(row["id"]), "first_name": text_field(attendee.get("firstName"), 120),
            "last_name": text_field(attendee.get("lastName"), 120),
            "state": text_field(row.get("currentState"), 80),
            "title": text_field(info.get("title") or row.get("title") or row.get("trainingTitle"), 500),
            "session_start_date": session_date(info.get("sessionStartDate") or row.get("beginDate")),
            "session_end_date": session_date(info.get("sessionEndDate") or row.get("endDate"))}


def from_pages(pages, progress=None):
    """Publish only an entire list with a stable total and distinct identifiers."""
    rows = {}
    progress = progress if progress is not None else {}
    total = None
    for page in pages:
        progress["pages"] = progress.get("pages", 0) + 1
        count = page.get("numberOfItems") if isinstance(page, dict) else None
        if type(count) is not int or not 0 <= count <= MAX_ROWS or (total is not None and total != count):
            raise IncompleteDirectory()
        total = count
        progress["expected"] = count
        items = page.get("items")
        if not isinstance(items, list) or (not items and count > len(rows)):
            raise IncompleteDirectory()
        for item in items:
            fields = project(item)
            key = fields["folder_id"]
            if key in rows:
                raise IncompleteDirectory()
            rows[key] = fields
            progress["seen"] = len(rows)
        if len(rows) == total:
            if total and not any(row["first_name"] and row["last_name"] for row in rows.values()):
                raise IncompleteDirectory()
            return {"checked": time.time(), "rows": rows}
        if len(rows) > total:
            break
    raise IncompleteDirectory()


def record_key(owner):
    return "edof-directory-v1-" + owner


def pending_key(owner):
    return "edof-pending-v1-" + owner


def with_pending(full, pending):
    full, pending = dated_snapshot(full), dated_snapshot(pending)
    if not pending:
        return full
    pending_rows = {k: {**r, "observed_at": pending["checked"]} for k, r in pending["rows"].items()}
    if full and pending["checked"] <= full["checked"]:
        undated = {k:r for k,r in pending_rows.items() if not r["session_start_date"] and k not in full["rows"]}
        return {**full, "rows":{**full["rows"],**undated}} if undated else full
    combined = dict(full or {"checked":0, "rows":{}, "scope":"pending"})
    combined["rows"] = {**combined["rows"], **pending_rows}
    combined["pending_ids"] = set(pending["rows"])
    combined["pending_checked"] = pending["checked"]
    return combined


def accepted_key(owner):
    return "edof-accepted-v1-" + owner


def validated_key(owner):
    return "edof-validated-v1-" + owner


def cancellations_key(owner):
    return "edof-holder-cancellations-v1-" + owner


def with_observations(snapshot, updates, scope):
    """Merge verified dossier states without certifying a new full list."""
    updates = dated_snapshot(updates)
    if not updates:
        return snapshot
    combined = dict(snapshot or {"checked": 0, "rows": {}, "scope": scope})
    rows = dict(combined["rows"])
    for folder, row in updates["rows"].items():
        checked = row.get("observed_at") or updates["checked"]
        previous = rows.get(folder, {})
        if checked <= max(combined["checked"], previous.get("observed_at") or 0):
            continue
        if previous and any(normalized(previous.get(k) or "") != normalized(row.get(k) or "")
                            for k in ("first_name", "last_name")):
            continue
        rows[folder] = {**row, "observed_at": checked}
    return {**combined, "rows": rows, scope + "_checked": updates["checked"]}


def with_validated(snapshot, validated):
    return with_observations(snapshot, validated, "validated")


def with_accepted(snapshot, accepted):
    """Apply a complete accepted tab without moving the general-list timestamp."""
    accepted = dated_snapshot(accepted)
    if not accepted or accepted["checked"] <= (snapshot or {}).get("checked", 0):
        return snapshot
    combined = dict(snapshot or {"checked":0, "rows":{}, "scope":"accepted"})
    rows = {k:r for k,r in combined["rows"].items() if normalized(r.get("state") or "") not in ACCEPTED_STATES
            or k in accepted["rows"] or (r.get("observed_at") or 0) > accepted["checked"]}
    pending = set(combined.get("pending_ids", ()))
    for key,row in accepted["rows"].items():
        before = rows.get(key, {})
        if ((before.get("observed_at") or 0) > accepted["checked"] or
                (key in pending and combined.get("pending_checked",0) > accepted["checked"])):
            continue
        pending.discard(key)
        rows[key] = {**row, "observed_at": accepted["checked"]}
    if "pending_ids" in combined:
        combined["pending_ids"] = pending
    return {**combined, "rows":rows, "accepted_checked":accepted["checked"]}


def operational_snapshot(vault, owner):
    """Combine the authenticated directory and the more recent official tabs."""
    full = vault.get(record_key(owner), keep=True)
    snapshot = with_pending(full, vault.get(pending_key(owner)))
    snapshot = with_validated(snapshot, vault.get(validated_key(owner)))
    snapshot = with_accepted(snapshot, vault.get(accepted_key(owner)))
    return with_observations(snapshot, vault.get(cancellations_key(owner)), "cancellations")


def stamp(snapshot):
    return datetime.fromtimestamp(snapshot["checked"], ZoneInfo("Europe/Paris")).strftime("%d/%m/%Y à %H h %M")


def matches(snapshot, spec):
    rows = snapshot["rows"]
    if spec["folder_id"]:
        fields = rows.get(spec["folder_id"])
        candidates = [fields] if fields else []
    else:
        candidates = rows.values()
    if not spec["first_name"]:
        return list(candidates)
    surname, first = normalized(spec["last_name"]), normalized(spec["first_name"])
    if not surname or not first:
        return []
    return [row for row in candidates if normalized(row["last_name"]) == surname and normalized(row["first_name"]) == first]


def link_key(owner, folder_id):
    return hmac.digest(owner.encode(), ("edof-directory/" + folder_id).encode(), "sha256").hex()[:32]


def csv_snapshot(content, first, progress):
    """Accept only an official export matching the witnessed list size and first page."""
    import csv
    import io

    if not 0 < len(content) <= 24_000_000:
        raise IncompleteDirectory()
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        data = content.decode("utf-16")
    else:
        try:
            data = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            data = content.decode("cp1252")
    lines = data.splitlines()
    if not lines:
        raise IncompleteDirectory()
    delimiter = max((";", "\t", ","), key=lambda sep: max((line.count(sep) for line in lines[:4]), default=0))
    reader = csv.reader(io.StringIO(data), delimiter=delimiter)

    def indexes(cells):
        columns = {}
        for i, cell in enumerate(cells):
            label = normalized(cell)
            words = set(label.split())
            identity_column = not words & {"financeur", "organisme", "commercial", "structure", "formateur", "certificateur",
                                          "formation", "session", "certification", "ville", "lieu"}
            if label in {"date d inscription", "date de demande", "date de la demande", "registrationdate"}:
                columns.setdefault("filed_at", i)
            elif label == "date de creation du dossier":
                columns.setdefault("created_at", i)
            elif label in {"date du statut du dossier", "date de changement de statut du dossier", "changingstatedate"}:
                columns.setdefault("state_at", i)
            elif label in {"derniere action", "libelle de la derniere action"}:
                columns.setdefault("last_action", i)
            elif label == "date de la derniere action":
                columns.setdefault("last_action_at", i)
            elif words & {"statut", "etat"} and "abondement" in words and "travail" in words and "date" not in words:
                columns.setdefault("funding_status", i)
            elif "date" in words and "abondement" in words and "travail" in words:
                if "refus" in words:
                    columns.setdefault("ft_refused_at", i)
                elif "demande" in words:
                    columns.setdefault("ft_requested_at", i)
            elif "date" in words and words & {"etat", "statut"}:
                continue
            elif (("dossier" in words and words & {"id", "identifiant", "numero", "num", "n", "no", "ref", "reference"})
                    or label in {"numero cpf", "identifiant cpf", "n cpf", "dossier", "registrationfolderid", "externalid"}):
                columns.setdefault("folder_id", i)
            elif label in {"email titulaire", "email du titulaire", "courriel du titulaire", "e mail du titulaire",
                           "email du stagiaire", "adresse electronique du titulaire", "attendee email"}:
                columns.setdefault("attendee_email", i)
            elif identity_column and ("prenom" in words or label == "firstname"):
                columns.setdefault("first_name", i)
            elif identity_column and ("nom" in words or label == "lastname"):
                columns.setdefault("last_name", i)
            elif (words & {"intitule", "titre", "libelle"} and "formation" in words) or label in {"formation", "trainingtitle"}:
                columns.setdefault("title", i)
            elif ((words & {"statut", "etat"} and "dossier" in words and not "facturation" in words)
                  or label in {"statut", "etat", "currentstate"}):
                columns.setdefault("state", i)
            elif ("facturation" in words and words & {"etat", "statut"}) or label == "currentbillingstate":
                columns.setdefault("billing_state", i)
            elif "debut" in words and words & {"formation", "session"}:
                columns.setdefault("session_start_date", i)
            elif "fin" in words and words & {"formation", "session"}:
                columns.setdefault("session_end_date", i)
        return columns

    for _ in range(5):
        columns = indexes(next(reader, []))
        progress["export_fields"] = sorted(set(progress.get("export_fields", ())) | columns.keys())
        if {"folder_id", "first_name", "last_name"} <= columns.keys():
            break
    else:
        raise IncompleteDirectory()
    total = first.get("numberOfItems")
    if type(total) is not int or not 0 <= total <= MAX_ROWS:
        raise IncompleteDirectory()
    rows = {}
    for cells in reader:
        if not any(cell.strip() for cell in cells):
            continue
        if max(columns.values()) >= len(cells):
            raise IncompleteDirectory()
        item = {k: text_field(cells[i], 500 if k == "title" else 120) for k, i in columns.items()}
        key = item["folder_id"]
        if key.startswith('="') and key.endswith('"'):
            key = key[2:-1]
        if not ID_RE.fullmatch(key) or key in rows or len(rows) >= total:
            raise IncompleteDirectory()
        item["folder_id"] = key
        proof = email_proof(os.environ.get("EDOF_CONNECTOR_KEY"), key, item.pop("attendee_email", None))
        if proof:
            item["email_proof"] = proof
        for field in ("state", "title", "session_start_date", "session_end_date"):
            item.setdefault(field, "")
        last_action, _, action_day = item.pop("last_action", "").partition(" - ")
        last_action_at = item.pop("last_action_at", "") or action_day
        if (normalized(item["state"]) in {"", "annule", "annulee", "annulation", "canceled", "cancelled"}
                and normalized(last_action) in HOLDER_CANCELLATION_STATES):
            item["state"] = last_action
        if holder_cancellation(item) and not dates.stamp(item.get("state_at")):
            item["state_at"] = last_action_at
        item["filed_at"] = dates.stamp(item.get("filed_at"))
        item["state_at"] = dates.stamp(item.get("state_at"))
        item["created_at"] = dates.stamp(item.get("created_at"))
        funding = normalized(item.pop("funding_status", ""))
        if funding in {"accepted", "approved", "accepte", "acceptee", "accorde", "accordee", "annule", "annulee", "cancelled", "canceled"}:
            status = "cancelled" if funding.startswith(("annul", "cancel")) else "accepted"
            item["crm_ft_solicitations"] = [{"fundingType": 9, "status": status,
                                           "submissionDate": dates.stamp(item.get("ft_requested_at"))}]
        item["ft_pending"] = funding in {"inprogress", "en cours", "en cours de traitement", "demande en cours"}
        item["ft_refused"] = funding in {"refused", "refuse", "refusee", "refus", "demande refusee"}
        if item["ft_pending"] or item["ft_refused"]:
            item["funding_at"] = dates.stamp(item.get("ft_requested_at" if item["ft_pending"] else "ft_refused_at"))
        if normalized(item["state"]) in REQUEST_STATES:
            item["request_date"] = session_date(item["state_at"] or item["filed_at"])
        rows[key] = canonical_dates(item)
        progress["export_rows"] = len(rows)
    if len(rows) != total or (total and not any(row["first_name"] and row["last_name"] for row in rows.values())):
        raise IncompleteDirectory()
    for witness in first.get("items", []):
        sample = project(witness)
        row = rows.get(sample["folder_id"])
        if not row or any(sample[k] and normalized(row[k]) != normalized(sample[k]) for k in ("first_name", "last_name")):
            raise IncompleteDirectory()
    progress.update(method="csv", expected=total, seen=total)
    return {"checked": time.time(), "rows": rows}
