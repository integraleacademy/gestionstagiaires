"""Catalogue jobs for the one already authenticated Intégrale EDOF browser.

Only the planning server can issue an intent. Its existing read token alone
cannot authorize a write. No dossier or login material crosses this boundary.
"""
from contextlib import closing
from datetime import date, datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time

from flask import abort, jsonify, request
import requests

from cpf_provider import ProviderStore
from edof_day_session import PARIS, working_hours
from edof_dispatch import wake
from edof_gmail import Vault
from edof_session_clock import read_clock

STATUS_URL = "/api/integrations/edof-sessions"
CLAIM_URL = "https://plateformegestion.onrender.com/api/integrations/edof-sessions/claim"
SNAPSHOT = "edof-catalogue-v1"
WRITE = {"create", "update", "delete", "open", "close"}
READ_RETRY_DELAYS = (15*60, 60*60)
MESSAGES = {
    "catalogue_ready": "Catalogue EDOF vérifié.",
    "catalogue_partial": "Lecture partielle du catalogue. Les absences restent à vérifier.",
    "catalogue_unavailable": "Catalogue EDOF illisible. Vérifiez la connexion et les droits sur le catalogue.",
    "catalogue_stale": "La fiche EDOF a changé. Vérifiez les dates et l’identifiant avant de continuer.",
    "catalogue_blocked": "Opération indisponible sur cette fiche. Aucun envoi à EDOF.",
    "catalogue_uncertain": "Résultat non confirmé. Relisez le catalogue avant toute autre action.",
    "catalogue_confirmed": "Opération confirmée par relecture du catalogue EDOF.",
    "catalogue_expired": "Demande expirée avant envoi. Relancez le contrôle.",
    "catalogue_rejected": "Validation du planning refusée ou expirée. Aucun envoi à EDOF. Actualisez le contrôle.",
    "catalogue_offline": "Connexion Intégrale EDOF inactive. Ouvrez la connexion dans Gestion Stagiaires.",
    "queued": "Demande en attente du navigateur Intégrale EDOF.",
    "running": "Lecture du catalogue EDOF en cours.",
}


def key(row):
    return hashlib.sha256(json.dumps([row[k] for k in ("offer", "action", "ref")]).encode()).hexdigest()[:32]


def snapshot(store):
    if not store.connector_key:
        return {}
    return Vault(store.directory, store.connector_key).get(SNAPSHOT) or {}


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS catalogue_requests(
        id TEXT PRIMARY KEY, created REAL NOT NULL, updated REAL NOT NULL,
        revision INTEGER NOT NULL, operation TEXT NOT NULL, intent TEXT NOT NULL,
        code TEXT NOT NULL, job_id TEXT, daily TEXT UNIQUE)""")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_catalogue_job ON catalogue_requests((1)) WHERE code IN ('queued','running')")
    db.execute("DELETE FROM catalogue_requests WHERE updated < ?", (time.time() - 90*86400,))
    db.execute("""UPDATE catalogue_requests SET code='catalogue_expired',updated=?
        WHERE code='queued' AND created<?""", (time.time(), time.time()-300))
    db.execute("""UPDATE catalogue_requests SET code='catalogue_rejected',updated=?
        WHERE code='queued' AND operation='validate' AND created<?""", (time.time(), time.time()-60))
    db.execute("""UPDATE catalogue_requests SET code=CASE WHEN operation='check'
        THEN 'catalogue_unavailable' ELSE 'catalogue_uncertain' END, updated=?
        WHERE code='running' AND (updated<? OR job_id IN (SELECT id FROM jobs WHERE finished IS NOT NULL))""",
        (time.time(), time.time()-420))


def latest(db):
    return db.execute("SELECT * FROM catalogue_requests ORDER BY created DESC LIMIT 1").fetchone()


def blocked_message(metrics):
    """Translate only known diagnostic markers. Never export portal text or request data."""
    step = metrics.get("step")
    form = metrics.get("controls_on_form") or {}
    labels = form.get("labels") or ()
    if "déjà utilisé" in labels:
        reason = "EDOF indique que cet identifiant est déjà utilisé."
    elif step == "identifier" and "erreur" in labels and form.get("inputs") == 0:
        reason = "EDOF a affiché une erreur à l’ouverture du formulaire de duplication."
    elif step == "identifier":
        reason = "Le champ d’identifiant de la nouvelle session est indisponible."
    elif step == "availability":
        reason = "La disponibilité de l’identifiant n’a pas pu être vérifiée."
    elif step in ("dates", "start", "end"):
        reason = "Les dates n’ont pas pu être vérifiées dans le formulaire EDOF."
    elif step in ("validate", "save"):
        reason = "La validation du formulaire EDOF n’a pas abouti."
    elif step in ("menu", "position", "reveal", "trigger", "dropdown", "choice", "choice_click"):
        reason = "La commande de la session n’a pas pu être identifiée ou ouverte sur EDOF."
    else:
        return MESSAGES["catalogue_blocked"]
    status = metrics.get("form_read_status")
    if type(status) is int and 400 <= status < 600:
        reason += f" Réponse HTTP {status} à la lecture."
    return reason + " Aucun envoi à EDOF."


def audit(row):
    intent = json.loads(row["intent"])
    code = row["code"]
    if row["operation"] == "validate" and code == "queued":
        return dict(code=code,operation="validate",message="Validation de la demande par Plateforme Gestion…",
                    at=row["updated"],ref="",sid="",start="",end="")
    event = dict(code=code, operation=row["operation"], message=MESSAGES.get(code, MESSAGES["catalogue_unavailable"]),
                at=row["updated"], automatic=bool(row["daily"]) or intent.get("automatic") is True,
                ref=intent.get("reference") or intent.get("row", {}).get("ref", ""), sid=intent.get("sid", ""),
                start=intent.get("start", ""), end=intent.get("end", ""))
    if row["operation"] == "create":
        # A retry must identify the original template and the exact attempt.
        event.update(model_key=key(intent["row"]), requested=row["created"])
        metrics = json.loads(row["metrics"]) if "metrics" in row.keys() and row["metrics"] else {}
        if not isinstance(metrics, dict):
            metrics = {}
        if code in ("catalogue_blocked", "catalogue_stale", "catalogue_expired", "catalogue_offline",
                    "catalogue_unavailable"):
            if metrics.get("sent") is True:
                event.update(code="catalogue_uncertain", message=MESSAGES["catalogue_uncertain"])
            elif code == "catalogue_blocked":
                event["message"] = blocked_message(metrics)
            elif code == "catalogue_unavailable" and metrics.get("sent") is False:
                event.update(unsent=True, message="Impossible de charger le catalogue avant la création. Aucun envoi à EDOF.")
    return event


def history(db):
    # Keep the diagnostics in the existing local job. Only a fixed message leaves this service.
    return [audit(row) for row in db.execute("""
        SELECT c.*, CASE WHEN c.operation='create' AND json_valid(j.result)
                         THEN CASE WHEN json_type(j.result,'$.diagnostics.catalogue')='object'
                                   THEN json_extract(j.result,'$.diagnostics.catalogue') END END AS metrics
        FROM catalogue_requests c LEFT JOIN jobs j ON j.id=c.job_id AND j.mode='catalogue'
        ORDER BY c.created DESC LIMIT 10""")]


def available(store, active, *, owner=None):
    if not store.connector_key or active["pending"] or active["provider"] != "integrale":
        return False
    vault = Vault(store.directory, store.connector_key)
    if vault.get("edof-throttled"):
        return False
    with closing(store.connect()) as db:
        # A previous success is no longer evidence once the browser was
        # stopped, the account changed or EFP requested another login.
        users = db.execute("""SELECT j.owner FROM jobs j WHERE j.mode='directory' AND j.finished>?
            AND j.id=(SELECT id FROM jobs newer WHERE newer.mode='directory' AND newer.owner=j.owner
                       AND newer.finished IS NOT NULL ORDER BY newer.finished DESC, newer.rowid DESC LIMIT 1)
            AND json_extract(j.result,'$.code') IN ('directory_ready','requests_ready','directory_progress')
            AND (EXISTS (SELECT 1 FROM manual_sessions m WHERE m.owner=j.owner AND m.until>?)
              OR (? AND EXISTS (SELECT 1 FROM directory_activity d WHERE d.owner=j.owner)))""",
            (max(time.time()-900, active.get("changed") or 0), time.time(), int(working_hours()))).fetchall()
    for user in users:
        if owner is not None and user["owner"] != owner:
            continue
        clock = read_clock(vault, user["owner"]).get("current") or {}
        if not clock.get("interrupted") and clock.get("last", 0) > time.time()-900:
            return True
    return False


def check_intent(intent, snap):
    if not isinstance(intent, dict) or not isinstance(intent.get("operation"), str):
        raise ValueError
    op = intent["operation"]
    if op == "check":
        return {"operation": op}
    if op not in WRITE or not snap or intent.get("version") != snap["version"] or snap["checked"] < time.time()-1800:
        raise ValueError
    found = [r for r in snap["rows"] if key(r) == intent.get("key")]
    if len(found) != 1 or not found[0]["start"] or not found[0]["end"]:
        raise ValueError
    row = found[0]
    sid = intent.get("sid")
    if not isinstance(sid, str) or not re.fullmatch(r"[\w-]{1,80}", sid, re.ASCII):
        raise ValueError
    clean = dict(operation=op, sid=sid, version=snap["version"], row=row)
    if intent.get("automatic") is True:
        if (op not in ("update","create") or not snap.get("complete") or not row["city"]
                or row["state"] in ("archivee","brouillon") or not working_hours()):
            raise ValueError
        clean["automatic"] = True
    if op in ("update","create"):
        start, end = (date.fromisoformat(intent[k]) for k in ("start", "end"))
        if (start.isoformat(), end.isoformat()) == (row["start"], row["end"]) or start <= datetime.now(PARIS).date() or end <= start:
            raise ValueError
        if any(r["offer"] == row["offer"] and r["action"] == row["action"] and r["start"] == start.isoformat()
               and r["ref"] != row["ref"] for r in snap["rows"]):
            raise ValueError
        clean.update(start=start.isoformat(), end=end.isoformat())
        if op == "create":
            ref = intent.get("reference")
            if (not snap.get("complete") or not row["city"] or not row["course"]
                    or row["state"] in ("archivee","brouillon")
                    or not isinstance(ref,str) or not re.fullmatch(r"[A-Za-z0-9]{1,32}",ref)):
                raise ValueError
            for other in snap["rows"]:
                if (other["offer"],other["action"]) == (row["offer"],row["action"]):
                    if other["ref"].casefold()==ref.casefold() or other["start"]==clean["start"]:
                        raise ValueError
                if (other["course"]==row["course"] and other["city"] in ("",row["city"])
                        and (other["start"]==clean["start"] or other["end"]==clean["end"])):
                    raise ValueError
            clean["reference"] = ref
    return clean


def enqueue(store, active, intent, daily=None, *, validation=None):
    with closing(store.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        install(db)
        if validation:
            if not db.execute("""DELETE FROM catalogue_requests WHERE id=? AND operation='validate'
                  AND revision=? AND code='queued' AND created>?""",
                  (validation, active["revision"], time.time()-60)).rowcount:
                return False
        last = latest(db)
        if last and last["code"] in ("queued", "running"):
            return False
        if daily:
            # A second use of the same attempt id is limited to a request
            # which expired before dispatch. No automatic replay of writes.
            if intent != {"operation": "check"}:
                raise ValueError
            previous = db.execute("SELECT * FROM catalogue_requests WHERE daily=?", (daily,)).fetchone()
            if previous:
                if (previous["code"] != "catalogue_expired" or previous["job_id"] is not None
                        or previous["operation"] != "check" or previous["id"] != last["id"]
                        or previous["revision"] != active["revision"] or previous["updated"] > time.time()-30):
                    return False
                db.execute("UPDATE catalogue_requests SET daily=NULL WHERE id=?", (previous["id"],))
        clean = check_intent(intent, snapshot(store))
        if last and clean["operation"] != "check" and last["code"] not in ("catalogue_ready", "catalogue_partial", "catalogue_confirmed"):
            raise ValueError
        if last and clean["operation"] == "check" and last["code"] not in (
                "catalogue_expired", "catalogue_rejected") and last["updated"] > time.time()-30:
            if validation:
                raise ValueError
            return False
        now = time.time()
        db.execute("INSERT INTO catalogue_requests VALUES(?,?,?,?,?,?,'queued',NULL,?)",
                   (secrets.token_hex(16), now, now, active["revision"], clean["operation"], json.dumps(clean), daily))
    wake(store.directory)
    return True


def validate_ticket(store, active, ticket, token, validation):
    # Do not keep a planning HTTP worker waiting on its own callback. Only
    # the fixed-origin, single-use response can turn a placeholder into a job.
    accepted = False
    try:
        reply = requests.post(CLAIM_URL, json={"ticket": ticket}, headers={"Authorization":"Bearer "+token},
                              timeout=(4, 20), allow_redirects=False)
        current = ProviderStore(store.directory).state()
        if reply.status_code == 200 and current["revision"] == active["revision"] and available(store,current):
            accepted = enqueue(store, current, reply.json(), validation=validation)
    except (requests.RequestException, TypeError, ValueError, KeyError, sqlite3.Error, OSError):
        pass
    finally:
        if not accepted:
            with closing(store.connect()) as db, db:
                db.execute("""UPDATE catalogue_requests SET code='catalogue_rejected', updated=?
                    WHERE id=? AND operation='validate' AND code='queued'""", (time.time(),validation))


def request_validation(store, active, ticket, token):
    validation = secrets.token_hex(16)
    now = time.time()
    with closing(store.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        install(db)
        last = latest(db)
        if last and last["code"] in ("queued","running"):
            return False
        db.execute("""INSERT INTO catalogue_requests VALUES(?,?,?,?,'validate','{}','queued',NULL,NULL)""",
                   (validation,now,now,active["revision"]))
    threading.Thread(target=validate_ticket,args=(store,active,ticket,token,validation),daemon=True).start()
    return True


def scheduled_read(db, now, last):
    """One Paris day, including weekends. Only failed reads are retried.

    Never repeat a write or restart a login. Leave manual operations alone.
    """
    if not working_hours(now):
        return
    today = now.astimezone(PARIS).date().isoformat()
    attempts = db.execute("""SELECT * FROM catalogue_requests
        WHERE operation='check' AND (daily=? OR daily LIKE ?) ORDER BY created""",
        (today,today+":%")).fetchall()
    if not attempts:
        if last and datetime.fromtimestamp(last["created"],PARIS).date().isoformat()==today:
            if last["code"] not in ("catalogue_ready","catalogue_partial","catalogue_confirmed",
                                   "catalogue_unavailable","catalogue_expired","catalogue_offline"):
                return
            if now.timestamp()-last["updated"] < 15*60:
                return
        return today
    previous=attempts[-1]
    if not last or previous["id"]!=last["id"]:
        return
    if previous["code"]=="catalogue_expired" and not previous["job_id"]:
        return previous["daily"]
    if (previous["code"] not in ("catalogue_partial","catalogue_unavailable","catalogue_offline")
            or len(attempts)>len(READ_RETRY_DELAYS)):
        return
    if now.timestamp()-previous["updated"] >= READ_RETRY_DELAYS[len(attempts)-1]:
        return f"{today}:{len(attempts)+1}"


def next_job(store, worker, active, now):
    # This job cannot open a new EFP login. Regular EDOF work retains priority.
    if (active["provider"] != "integrale" or active["pending"] or not worker.owner or
            worker.provider != "integrale" or not worker.process or worker.process.poll() is not None):
        return
    with closing(store.connect()) as db, db:
        install(db)
        last = latest(db)
        if (last and last["code"] == "running") or db.execute("SELECT 1 FROM jobs WHERE finished IS NULL").fetchone():
            return
        queued = last and last["code"] == "queued"
        if queued and last["operation"] == "validate":
            return
        daily = None if queued else scheduled_read(db,now,last)
        if not queued and not daily:
            return
        db.commit()
        if not available(store, active, owner=worker.owner):
            return
        if not queued:
            if not enqueue(store, active, {"operation": "check"}, daily=daily):
                return
            last = latest(db)
        if last["revision"] != active["revision"]:
            db.execute("UPDATE catalogue_requests SET code='catalogue_expired' WHERE id=? AND code='queued'", (last["id"],))
            return
        return dict(mode="catalogue", owner=worker.owner, provider="integrale", revision=last["revision"],
                    catalogue_id=last["id"], intent=json.loads(last["intent"]), expires=last["created"]+300)


def claim(store, spec, job_id):
    if ProviderStore(store.directory).state()["revision"] != spec["revision"]:
        return False
    with closing(store.connect()) as db, db:
        return db.execute("""UPDATE catalogue_requests SET code='running',updated=?,job_id=?
            WHERE id=? AND code='queued' AND created>=? AND revision=?""",
            (time.time(), job_id, spec["catalogue_id"], time.time()-300, spec["revision"])).rowcount == 1


def complete(store, spec, result):
    code = result.get("code")
    if code not in MESSAGES:
        code = "catalogue_unavailable" if spec["intent"]["operation"] == "check" else "catalogue_uncertain"
    with closing(store.connect()) as db, db:
        db.execute("UPDATE catalogue_requests SET code=?,updated=? WHERE id=? AND code='running'",
                   (code, time.time(), spec["catalogue_id"]))
    # Fixed counters only. No account data, URLs, raw labels or session references.
    metrics = (result.get("diagnostics") or {}).get("catalogue", {})
    print("EDOF_CATALOGUE status=%s operation=%s metrics=%s" %
          (code, spec["intent"]["operation"], json.dumps(metrics, separators=(",",":"))), flush=True)


def register(app, store):
    @app.route(STATUS_URL, methods=["GET", "POST"])
    def edof_sessions_bridge():
        token = os.environ.get("SESSION_CATALOG_TOKEN")
        if not token or not hmac.compare_digest(request.headers.get("Authorization", "").encode(), ("Bearer " + token).encode()):
            abort(401)
        active = ProviderStore(store.directory).state()
        online = available(store, active)
        if request.method == "POST":
            if not online:
                return jsonify(message=MESSAGES["catalogue_offline"]), 409
            data = request.get_json(silent=True)
            ticket = data.get("ticket") if isinstance(data, dict) else None
            if not isinstance(ticket, str) or not re.fullmatch("[a-f0-9]{64}", ticket):
                abort(400)
            if not request_validation(store, active, ticket, token):
                return jsonify(message="Une demande est en cours. Consultez le suivi."), 409
            return jsonify(message="Demande en attente de validation."), 202
        snap = snapshot(store)
        with closing(store.connect()) as db, db:
            install(db)
            events = history(db)
            automatic = db.execute("""SELECT * FROM catalogue_requests WHERE daily IS NOT NULL
                AND operation='check' ORDER BY created DESC LIMIT 1""").fetchone()
        public = [{**{k: row[k] for k in ("offer", "action", "ref", "course", "city", "start", "end", "state", "registration")},
                   "key": key(row)} for row in snap.get("rows", [])]
        from edof_public_cpf import report
        pending = events and events[0]["code"] in ("queued", "running", "catalogue_uncertain")
        cpf = report(store, snap, allow_start=not pending) if active["provider"] == "integrale" else {}
        return jsonify(version=snap.get("version", ""), checked=snap.get("checked"), online=online,
                       cpf=cpf,
                       create_supported=True, daily_check=audit(automatic) if automatic else None,
                       complete=bool(snap.get("complete")), rows=public, history=events)
