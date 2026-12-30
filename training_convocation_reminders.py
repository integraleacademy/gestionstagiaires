"""One personalised reminder per issued convocation, including missed days before the start."""
from __future__ import annotations

import base64
import copy
import datetime as dt
import re
import time
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

import training_reminder_email

PARIS = ZoneInfo("Europe/Paris")
DAYS_BEFORE = 7
STATE = "convocation_aps_reminder_delivery"
SENT = "convocation_aps_reminder_sent_at"
ERROR = "convocation_aps_reminder_last_error"
INITIAL = "convocation_aps_sent_at"


def _timestamp(value):
    try:
        stamp = dt.datetime.fromisoformat(str(value))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def _academy(host, training):
    return not training.get("archived") and (training.get("partner_id") or host.INTEGRALE_PARTNER_ID) == host.INTEGRALE_PARTNER_ID


def _period(host, training, person):
    """An appointment for VTC, an individual course for SSIAP/AFC, otherwise the session."""
    if person.get("convocation_auto_disabled") or not person.get(INITIAL) or not _academy(host, training):
        return None
    if not host._is_aps_session(training) or host._trainee_registration_is_cancelled(person):
        return None
    if host.vtc_practice.supported(training):
        if host.vtc_individual_offers.vehicle(person):
            return None
        slot = host._vtc_practice_appointment(training, person)
        if not slot.get("date") or (host.vtc_presence.status(training, person, slot) or {}).get("code") in ("absent", "changed"):
            return None
        start = host._session_start_date({"date_start": slot["date"]})
    else:
        start = host._trainee_start_date(training, person)
    if not start or host.afc_schedule.has_withdrawn(person, start.isoformat()):
        return None
    initial = _timestamp(person[INITIAL])
    if not initial:
        return None
    # Do not follow a recent first send or a manual resend with another immediate email.
    earliest = max(dt.datetime.combine(start - dt.timedelta(days=DAYS_BEFORE), dt.time(8), PARIS),
                   (initial + dt.timedelta(days=1)).astimezone(PARIS))
    if earliest.hour >= 20:
        earliest = dt.datetime.combine(earliest.date() + dt.timedelta(days=1), dt.time(8), PARIS)
    return (earliest, start) if earliest.date() < start else None


def _due(host, training, person, local):
    if person.get(SENT) or not person.get(INITIAL):
        return False
    state = person.get(STATE) or {}
    if state.get("status") in ("sending", "unknown", "sent"):
        return False
    retry_at = _timestamp(state.get("retry_at"))
    if retry_at and local < retry_at:
        return False
    period = _period(host, training, person)
    return bool(period and period[0] <= local and local.date() < period[1])


def display(host, training, person, *, now=None):
    if person.get(SENT):
        return {"status": "sent", "label": "Rappel envoyé", "date": host._format_automation_datetime(person[SENT])}
    try:
        period = _period(host, training, person)
    except (TypeError, ValueError, KeyError, AttributeError):
        return {"status": "error", "label": "Calendrier à vérifier", "date": ""}
    if not period:
        return {}
    local = (now or dt.datetime.now(PARIS)).astimezone(PARIS)
    earliest, start = period
    state = person.get(STATE) or {}
    if state.get("status") in ("sending", "unknown"):
        since = _timestamp(state.get("at"))
        if state["status"] == "sending" and since and local - since < dt.timedelta(minutes=5):
            return {"status": "pending", "label": "Envoi du rappel en cours", "date": ""}
        return {"status": "error", "label": "Envoi à vérifier dans Brevo", "date": ""}
    if local.date() >= start:
        return {"status": "missed", "label": "Rappel non envoyé", "date": ""}
    if person.get(ERROR):
        return {"status": "error", "label": "Échec du rappel · nouvelle tentative prévue", "date": ""}
    if local.date() > earliest.date():
        return {"status": "pending", "label": "Rappel en attente de rattrapage", "date": ""}
    return {"status": "pending", "label": "Rappel prévu", "date": earliest.strftime("%d/%m/%Y")}


def _current(host, data, sid, tid):
    training, people, person = host._find_session_trainee(data, sid, tid)
    if not person or not _academy(host, training):
        return None, None
    if "trainees" not in training:
        training["trainees"] = people
        training.pop("stagiaires", None)
    return training, person


def _failed(person, at, message, uncertain=False):
    state = person.setdefault(STATE, {})
    state.update(status="unknown" if uncertain else "failed", at=at.isoformat())
    if not uncertain:
        # Bounded retries for explicit failures. A timeout is not proof of refusal.
        failures = int(state.get("failures") or 0) + 1
        delay = (30, 120, 360, 720)[min(failures - 1, 3)]
        state.update(failures=failures, retry_at=(at + dt.timedelta(minutes=delay)).isoformat())
    person[ERROR] = message
    person["updated_at"] = at.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _deliver(host, training, person, local):
    sid, tid = str(training["id"]), str(person["id"])
    initial = person[INITIAL]
    previous_revision = person.get("convocation_aps_source_hash")
    target = str(person.get("email") or "").strip()
    try:
        if not re.fullmatch(r"[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+", target):
            raise ValueError("Adresse e-mail manquante ou invalide")
        docx, pdf = host._generate_aps_convocation_files(training, person, sid, tid)
        if not host._aps_convocation_pdf_is_allowed(pdf) or not host._is_pdf_file(pdf):
            raise ValueError("PDF de convocation indisponible")
        revision = person["convocation_aps_source_hash"]
        attachment = {"name": Path(pdf).name, "content": base64.b64encode(Path(pdf).read_bytes()).decode("ascii")}
        subject, body, invitation = training_reminder_email.build_email(host, training, person)
        token = host._store_public_file_token(pdf)
    except Exception:
        host.app.logger.exception("CONVOCATION_REMINDER preparation_failed session=%s", sid)

        def fail(data):
            group, current = _current(host, data, sid, tid)
            if current and current.get(INITIAL) == initial and _due(host, group, current, local):
                _failed(current, local, "Vérifier le dossier, l’adresse et la convocation.")
            return {}
        host._atomic_update_data(fail)
        return "failed"

    # No external I/O while the roster is locked. The durable claim is shared
    # by both scheduled endpoints and the CLI, including across restarts.
    def claim(data):
        group, current = _current(host, data, sid, tid)
        if not current or not _due(host, group, current, local):
            return {}
        if current.get(INITIAL) != initial or str(current.get("email") or "").strip() != target:
            return {}
        if host.training_convocations.current_source_hash(host, group, current) != revision:
            return {}
        state = current.setdefault(STATE, {})
        key = state.get("id") or str(uuid.uuid4())
        state.update(id=key, status="sending", at=local.isoformat())
        return {"id": key}

    claimed = host._atomic_update_data(claim)
    if not claimed:
        return "skipped"
    key = claimed["id"]
    try:
        result = host.brevo_send_email(
            target, subject, body, attachments=[attachment],
            metadata={"purpose": "training_convocation_reminder", "session_id": sid,
                      "trainee_id": tid, "idempotency_key": key},
        )
    except Exception:
        host.app.logger.exception("CONVOCATION_REMINDER delivery_unconfirmed session=%s", sid)
        result = {}
    if not isinstance(result, dict):
        result = {"ok": result is True}
    accepted = bool(result.get("ok"))
    refused = result.get("not_sent") or 400 <= (result.get("status_code") or 0) < 500
    sent_at = host._now_iso()
    safe_body = host.vtc_presence.history_html(body)

    def finish(data):
        group, current = _current(host, data, sid, tid)
        if not current or (current.get(STATE) or {}).get("id") != key:
            return {"recorded": False}
        if not accepted:
            _failed(current, local, "Envoi refusé." if refused else "Réception à vérifier dans Brevo.", not refused)
            return {"recorded": True}
        current[STATE] = {"id": key, "status": "sent", "at": sent_at, "message_id": result.get("message_id") or ""}
        current[SENT] = sent_at
        current[ERROR] = ""
        current["updated_at"] = sent_at
        if current.get(INITIAL) == initial and current.get("convocation_aps_source_hash") in (previous_revision, revision):
            host.training_convocations.remember_download(current)
            current.update(convocation_aps_docx_path=docx, convocation_aps_pdf_path=pdf,
                           convocation_aps_source_pdf_path=pdf, convocation_aps_source_hash=revision,
                           convocation_aps_pdf_token=token)
            host.vtc_presence.sent(current, invitation, sent_at)
        history = current.get("sent_email_history") or []
        entry = {"to_email": target, "subject": subject, "html": safe_body, "sent_at": sent_at,
                 "source": "training_convocation_reminder", "automation_id": key,
                 "message_id": result.get("message_id") or ""}
        current["sent_email_history"] = [entry, *history[:199]]
        return {"recorded": True}

    saved = host._atomic_update_data(finish)
    if not saved.get("recorded"):
        host.app.logger.error("CONVOCATION_REMINDER missing_receipt session=%s", sid)
        return "failed"
    return "sent" if accepted else "failed" if refused else "unknown"


def run(host, *, now=None, dry_run=False, limit=10):
    local = (now or dt.datetime.now(PARIS)).astimezone(PARIS)
    report = dict(ok=True, status="dry_run" if dry_run else "completed", checked=0, due=0,
                  processed=0, emails_accepted=0, failed=0, unknown=0, skipped=0)
    if not dry_run and not 8 <= local.hour < 20:
        report["status"] = "outside_sending_hours"
        return report
    logger = getattr(host.app.extensions.get("maintenance_jobs"), "logger", host.app.logger)
    data = host.load_data(run_background_tasks=False, persist_normalization=False)
    batch = []
    for training in data.get("sessions", []):
        if not training.get("id") or not _academy(host, training):
            continue
        for person in host._session_trainees_list(training):
            if not person.get("id") or not person.get(INITIAL) or person.get(SENT):
                continue
            report["checked"] += 1
            try:
                due = _due(host, training, person, local)
            except (TypeError, ValueError, KeyError, AttributeError):
                host.app.logger.exception("CONVOCATION_REMINDER invalid_schedule session=%s", training["id"])
                report["failed"] += 1
                continue
            if due:
                report["due"] += 1
                if len(batch) < limit and not dry_run:
                    batch.append((training, person))
    del data
    started = time.monotonic()
    for training, person in batch:
        if time.monotonic() - started > 105:
            break
        current = local if now else dt.datetime.now(PARIS)
        if current.date() != local.date() or current.hour >= 20:
            break
        report["processed"] += 1
        try:
            result = _deliver(host, training, copy.deepcopy(person), current)
        except Exception:
            host.app.logger.exception("CONVOCATION_REMINDER processing_failed session=%s", training["id"])
            result = "failed"
        if result == "sent":
            report["emails_accepted"] += 1
        else:
            report[result] += 1
        logger.info("CONVOCATION_REMINDER session=%s result=%s", training["id"], result)
    report["failed"] += report["unknown"]
    if report["failed"]:
        report.update(ok=False, status="completed_with_issues")
    logger.info("CONVOCATION_REMINDER report=%s", report)
    return report
