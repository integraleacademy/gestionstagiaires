"""Notify the team when a holder cancellation first enters the native EDOF queue."""
from contextlib import closing
from datetime import datetime
import json
import logging
import time
from urllib.parse import urlencode

from cpf_provider import ProviderStore
import edof_directory as directory
import edof_dossier_dates as dates
from edof_day_session import PARIS
from edof_gmail import Vault
from integrale_edof_dashboard import dashboard_snapshot, operations_db
from wedof_cancellation_notifications import RETRY_SECONDS, deliver_notification, new_notification

logger = logging.getLogger("gunicorn.error")


def _message(legacy, row, now):
    folder = row["folder_id"]
    name = " ".join(filter(None, (row.get("first_name"), row.get("last_name"))))
    training = row.get("title") or ""
    base = legacy.PUBLIC_BASE_URL.rstrip("/")
    queue_url = base + "/admin/integrale-edof?" + urlencode({
        "section": "state", "group": "all", "tab": "cancellations_pending",
    })
    dossier_url = queue_url + "&" + urlencode({"folder": folder}) + "#dossier"
    subject = "Annulation CPF à traiter · " + (name or f"Dossier {folder}")
    when = dates.first(row, "state_at", "request_date")
    fields = [("Dossier CPF", folder)]
    if when:
        fields.append(("Annulé le", dates.display(when)))
    else:
        fields.append(("Détecté le", datetime.fromtimestamp(now, PARIS).strftime("%d/%m/%Y à %H h %M")))
    start = dates.display(dates.first(row, "session_start_date"))
    end = dates.display(dates.first(row, "session_end_date"))
    if start and end and start != end:
        fields.append(("Session prévue", f"Du {start} au {end}"))
    elif start or end:
        fields.append(("Début de session" if start else "Fin de session", start or end))
    instruction = "Cochez « Vu » dans le dossier une fois l’annulation prise en compte."
    html = legacy.app.jinja_env.get_template("emails/edof_holder_cancellation.html").render(
        name=name, training=training, fields=fields, instruction=instruction, dossier_url=dossier_url,
        queue_url=queue_url, email_logo=base + "/static/images/email/crm-logo.png",
    )
    details = "\n".join(f"{label} : {value}" for label, value in fields)
    text = "\n\n".join(filter(None, [subject, training, details, instruction,
                                     "Ouvrir le dossier : " + dossier_url,
                                     "Voir toutes les annulations à traiter : " + queue_url]))
    return subject, html, text


def _is_new(row, observed, enabled_at, has_baseline):
    if observed <= enabled_at:
        return False
    when = dates.first(row, "state_at", "request_date")
    if len(when) > 10:
        return dates.instant(when) >= enabled_at
    today = datetime.fromtimestamp(enabled_at, PARIS).date().isoformat()
    if when and when != today:
        return when > today
    # Older EDOF rows sometimes have only a date, or no date at all. In that
    # case a newly appearing folder requires a previously verified reference list.
    return has_baseline


def _observe(db, store, private, legacy, owner, finished, enabled_at, now):
    watch = db.execute("SELECT * FROM edof_cancellation_mail_watch WHERE owner=?", (owner,)).fetchone()
    if watch and finished <= watch["last_job"]:
        return
    snapshot = dashboard_snapshot(store, owner, private) or {}
    full = bool(snapshot.get("checked"))
    if not (full or snapshot.get("cancellations_checked")):
        return
    # All administrator snapshots describe the same establishment. Its first
    # complete list provides a reference even for a newly enabled admin account.
    full_baseline = db.execute("SELECT 1 FROM edof_cancellation_mail_watch WHERE full_list=1 LIMIT 1").fetchone()
    has_baseline = bool(full_baseline or (watch and not full))
    known = {r[0] for r in db.execute("SELECT folder FROM edof_cancellation_mail")}
    seen = {r[0] for r in db.execute("SELECT folder FROM dossier_seen_cancellations")}
    queued = 0
    for folder, row in snapshot["rows"].items():
        if folder in known or not directory.holder_cancellation(row) or not directory.ID_RE.fullmatch(folder):
            continue
        observed = row.get("observed_at") or snapshot.get("checked") or 0
        payload = None
        if folder not in seen and _is_new(row, observed, enabled_at, has_baseline):
            payload = json.dumps(new_notification(folder, _message(legacy, row, now), now))
            queued += 1
        # Also remember historical and already acknowledged folders when "Vu" is undone.
        db.execute("INSERT INTO edof_cancellation_mail(folder,notice,due) VALUES(?,?,?)",
                   (folder, payload, now if payload else None))
    db.execute("""INSERT INTO edof_cancellation_mail_watch(owner,last_job,full_list) VALUES(?,?,?)
                  ON CONFLICT(owner) DO UPDATE SET last_job=excluded.last_job,
                  full_list=MAX(full_list,excluded.full_list)""", (owner, finished, full))
    if not watch or queued:
        logger.info("EDOF annulations : %s ; %d nouveau(x) dossier(s) à notifier.",
                    "première liste vérifiée" if not watch else "liste actualisée", queued)


def _save_delivery(db, notice, now):
    pending = [r for r in notice["recipients"].values() if r["status"] not in {"sent", "needs_review"}]
    due = min((r["last_attempt_at"] + RETRY_SECONDS if r.get("last_attempt_at") else now
               for r in pending), default=None)
    saved = notice if pending else {k: v for k, v in notice.items() if k != "message"}
    with db:
        db.execute("UPDATE edof_cancellation_mail SET notice=?,due=? WHERE folder=?",
                   (json.dumps(saved), due, notice["folder_id"]))


def process_due(store, legacy, *, now=None):
    """Run on the production scheduler leader, under the active native provider lock."""
    now = time.time() if now is None else now
    with closing(store.connect()) as jobs:
        sources = jobs.execute("""SELECT owner,MAX(finished) AS finished FROM (
            SELECT owner,0 AS finished FROM directory_activity
            UNION ALL SELECT owner,0 FROM manual_sessions WHERE until>?
            UNION ALL SELECT owner,finished FROM jobs WHERE mode='directory' AND finished IS NOT NULL
            AND json_extract(result,'$.code') IN ('directory_ready','requests_ready','directory_progress')
        ) GROUP BY owner""", (now,)).fetchall()
    private = Vault(store.directory, store.connector_key)
    with closing(operations_db(ProviderStore(store.directory))) as db:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS edof_cancellation_mail_start (id INTEGER PRIMARY KEY CHECK(id=1), enabled_at REAL NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS edof_cancellation_mail_watch (
                owner TEXT PRIMARY KEY, last_job REAL NOT NULL, full_list INTEGER NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS edof_cancellation_mail (folder TEXT PRIMARY KEY, notice TEXT, due REAL)")
            db.execute("CREATE INDEX IF NOT EXISTS edof_cancellation_mail_due ON edof_cancellation_mail(due) WHERE due IS NOT NULL")
            db.execute("INSERT OR IGNORE INTO edof_cancellation_mail_start VALUES(1,?)", (now,))
        enabled_at = db.execute("SELECT enabled_at FROM edof_cancellation_mail_start WHERE id=1").fetchone()[0]
        for source in sources:
            with db:
                _observe(db, store, private, legacy, source["owner"], source["finished"], enabled_at, now)
        item = db.execute("SELECT notice FROM edof_cancellation_mail WHERE due<=? ORDER BY due,folder LIMIT 1",
                          (now,)).fetchone()
        if item:
            notice = json.loads(item["notice"])
            deliver_notification(notice, save=lambda: _save_delivery(db, notice, now),
                                 send=legacy.brevo_send_email, now=now)
