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
import time

from flask import abort, jsonify, request
import requests

from cpf_provider import ProviderStore
from edof_day_session import PARIS, working_hours
from edof_dispatch import wake
from edof_gmail import Vault

STATUS_URL = "/api/integrations/edof-sessions"
CLAIM_URL = "https://plateformegestion.onrender.com/api/integrations/edof-sessions/claim"
SNAPSHOT = "edof-catalogue-v1"
WRITE = {"update", "delete", "open", "close"}
MESSAGES = {
    "catalogue_ready": "Catalogue EDOF vérifié.",
    "catalogue_partial": "Lecture partielle du catalogue. Les absences restent à vérifier.",
    "catalogue_unavailable": "Catalogue EDOF illisible. Vérifiez la connexion et les droits sur le catalogue.",
    "catalogue_stale": "La fiche EDOF a changé. Vérifiez les dates et l’identifiant avant de continuer.",
    "catalogue_blocked": "Opération indisponible sur cette fiche. Aucun envoi à EDOF.",
    "catalogue_uncertain": "Résultat non confirmé. Relisez le catalogue avant toute autre action.",
    "catalogue_confirmed": "Opération confirmée par relecture du catalogue EDOF.",
    "catalogue_expired": "Demande expirée avant envoi. Relancez le contrôle.",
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
    db.execute("""UPDATE catalogue_requests SET code=CASE WHEN operation='check'
        THEN 'catalogue_unavailable' ELSE 'catalogue_uncertain' END, updated=?
        WHERE code='running' AND (updated<? OR job_id IN (SELECT id FROM jobs WHERE finished IS NOT NULL))""",
        (time.time(), time.time()-420))


def latest(db):
    return db.execute("SELECT * FROM catalogue_requests ORDER BY created DESC LIMIT 1").fetchone()


def audit(row):
    intent = json.loads(row["intent"])
    code = row["code"]
    return dict(code=code, operation=row["operation"], message=MESSAGES.get(code, MESSAGES["catalogue_unavailable"]),
                at=row["updated"], ref=intent.get("row", {}).get("ref", ""), sid=intent.get("sid", ""),
                start=intent.get("start", ""), end=intent.get("end", ""))


def available(store, active):
    if not store.connector_key or active["pending"] or active["provider"] != "integrale":
        return False
    with closing(store.connect()) as db:
        return bool(db.execute("""SELECT 1 FROM jobs j WHERE j.mode='directory' AND j.finished>?
            AND json_extract(j.result,'$.code') IN ('directory_ready','requests_ready','directory_progress')
            AND (EXISTS (SELECT 1 FROM manual_sessions m WHERE m.owner=j.owner AND m.until>?)
              OR (? AND EXISTS (SELECT 1 FROM directory_activity d WHERE d.owner=j.owner))) LIMIT 1""",
            (time.time()-900, time.time(), int(working_hours()))).fetchone())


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
    if op == "update":
        start, end = (date.fromisoformat(intent[k]) for k in ("start", "end"))
        if (start.isoformat(), end.isoformat()) == (row["start"], row["end"]) or start <= datetime.now(PARIS).date() or end <= start:
            raise ValueError
        if any(r["offer"] == row["offer"] and r["action"] == row["action"] and r["start"] == start.isoformat()
               and r["ref"] != row["ref"] for r in snap["rows"]):
            raise ValueError
        clean.update(start=start.isoformat(), end=end.isoformat())
    return clean


def enqueue(store, active, intent, daily=None):
    with closing(store.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        install(db)
        last = latest(db)
        if last and last["code"] in ("queued", "running"):
            return False
        if daily and db.execute("SELECT 1 FROM catalogue_requests WHERE daily=?", (daily,)).fetchone():
            return False
        clean = check_intent(intent, snapshot(store))
        if last and clean["operation"] != "check" and last["code"] not in ("catalogue_ready", "catalogue_partial", "catalogue_confirmed"):
            raise ValueError
        if last and clean["operation"] == "check" and last["updated"] > time.time()-30:
            return False
        now = time.time()
        db.execute("INSERT INTO catalogue_requests VALUES(?,?,?,?,?,?,'queued',NULL,?)",
                   (secrets.token_hex(16), now, now, active["revision"], clean["operation"], json.dumps(clean), daily))
    wake(store.directory)
    return True


def next_job(store, worker, active, now):
    # This job cannot open a new EFP login. Regular EDOF work retains priority.
    if (active["provider"] != "integrale" or active["pending"] or not worker.owner or
            worker.provider != "integrale" or not worker.process or worker.process.poll() is not None):
        return
    with closing(store.connect()) as db, db:
        install(db)
        last = latest(db)
        if last and last["code"] == "running":
            return
        if not (last and last["code"] == "queued"):
            if not working_hours(now) or (last and datetime.fromtimestamp(last["created"], PARIS).date() == now.date()):
                return
            db.commit()
            if not available(store, active):
                return
            if not enqueue(store, active, {"operation": "check"}, daily=now.date().isoformat()):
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
            # Fetch the exact, single-use admin intent from the fixed planning origin.
            try:
                reply = requests.post(CLAIM_URL, json={"ticket": ticket}, headers={"Authorization": "Bearer " + token},
                                      timeout=(3, 6), allow_redirects=False)
                if reply.status_code != 200:
                    abort(403)
                if not enqueue(store, active, reply.json()):
                    return jsonify(message="Un contrôle est en cours ou vient de se terminer. Actualisez dans 30 secondes."), 409
            except requests.RequestException:
                return jsonify(message="Validation indisponible. Aucune opération lancée."), 503
            except (TypeError, ValueError, KeyError):
                return jsonify(message="La fiche ou le relevé a changé. Relancez la vérification."), 409
            return jsonify(message=MESSAGES["queued"]), 202
        snap = snapshot(store)
        with closing(store.connect()) as db, db:
            install(db)
            history = [audit(r) for r in db.execute("SELECT * FROM catalogue_requests ORDER BY created DESC LIMIT 10")]
        public = [{**{k: row[k] for k in ("offer", "action", "ref", "course", "city", "start", "end", "state", "registration")},
                   "key": key(row)} for row in snap.get("rows", [])]
        return jsonify(version=snap.get("version", ""), checked=snap.get("checked"), online=online,
                       complete=bool(snap.get("complete")), rows=public, history=history)
