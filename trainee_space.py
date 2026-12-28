"""Read-only projections for the trainee portal and its contact form."""
from contextlib import closing
from datetime import datetime
import hashlib
import hmac
from html import escape
from pathlib import Path
import re
import secrets
import sqlite3
import time
import unicodedata

import desp_paris_venue
import security_exam_jury
import vtc_practice
from campus import INTEGRALE_PARTNER_ID
from campus.identity import _trainee_registration_is_cancelled
from training_days import french_public_holidays


SCHOOL = "ecole@integraleacademy.com"


def kickoff(training, trainee):
    """The first appointment is independent of the release of the slide deck."""
    if (training.get("individual_aps_access") or training.get("afc_enabled")
            or training.get("partner_id") not in (None, "", INTEGRALE_PARTNER_ID)
            or _trainee_registration_is_cancelled(trainee)):
        return None
    level = security_exam_jury.level(training)
    if level not in ("APS", "DESP initial"):
        return None

    def day(value):
        raw = str(value or "").strip()[:10]
        try:
            return datetime.strptime(raw, "%d/%m/%Y" if "/" in raw else "%Y-%m-%d").date()
        except ValueError:
            return None

    start = day(training.get("date_start") or training.get("date_debut"))
    if level == "APS":
        # Older records may use date_start for the first full day at the centre.
        remote = day(training.get("aps_remote_start"))
        start = min(filter(None, (start, remote)), default=None)
    else:
        start = day(training.get("dirigeant_remote_start")) or start
    if not start:
        return None
    hour = str(training.get("convocation_time") or training.get("heure_convocation") or "").strip()
    if not hour and level == "DESP initial" and desp_paris_venue.is_paris(training):
        hour = "9 h"
    hours = "8 h 30 – 10 h 30" if not hour or re.fullmatch(r"0?8\s*[:hH]\s*30", hour) else hour
    return dict(day=start.isoformat(), hours=hours, onsite=level == "APS")


def venue(training, trainee, paris_access=False):
    """Use the address supplied for this enrolment, then the session's site."""
    kind = str(training.get("training_type") or "").upper()
    if training.get("individual_aps_access"):
        return "À distance", ""
    if paris_access:
        return "Paris", "paris"
    own = training.get("partner_id") in (None, "", INTEGRALE_PARTNER_ID)
    locations = [trainee.get("lieu_formation")]
    locations.extend(training.get(key) for key in
                     ("training_location", "lieu_formation", "crm_center", "centre", "center"))
    site = next((str(s).strip() for s in locations if s and str(s).strip().lower() not in
                 ("", "à préciser", "intégrale academy", "à confirmer")), "")
    description = site or f"{kind} {training.get('name') or training.get('nom') or ''}"
    normalized = unicodedata.normalize("NFKD", description).encode("ascii", "ignore").decode().lower()
    if re.search(r"\bparis\b", normalized):
        return site or "Paris", ""
    if re.search(r"\b(puget|carreou|cote d[' ]?azur)\b", normalized):
        return ("Puget-sur-Argens", "puget") if own else (site or "Puget-sur-Argens", "")
    if site:
        return site, ""
    # The standard Intégrale invitations for these courses use the Puget venue.
    if own and "VAE" not in kind and any(k in kind for k in (
            "VTC", "APS", "A3P", "DESP", "DIRIGEANT", "SSIAP", "CHEF DE POSTE", "SST", "AFC")):
        return "Puget-sur-Argens", "puget"
    return "", ""


def holidays(training):
    years = set()
    for key in ("date_start", "date_end", "aps_in_person_start", "dirigeant_in_person_start"):
        match = re.search(r"\b(20\d{2})\b", str(training.get(key) or ""))
        if match:
            years.add(int(match[1]))
    return sorted(d.strftime("%d/%m/%Y") for year in years for d in french_public_holidays(year))


def _reserve(directory, key):
    """Limit attempts across workers. Keep only a digest and timestamps for one hour."""
    now = int(time.time())
    with closing(sqlite3.connect(Path(directory) / "trainee_contact.sqlite3", timeout=3)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS attempts (sender TEXT, at INTEGER)")
        db.execute("DELETE FROM attempts WHERE at <= ?", (now - 3600,))
        count, last = db.execute("SELECT COUNT(*), MAX(at) FROM attempts WHERE sender=?", (key,)).fetchone()
        if count >= 5 or (last and now - last < 30):
            return False
        db.execute("INSERT INTO attempts VALUES (?,?)", (key, now))
    return True


def register(host):
    from flask import jsonify, request, session

    def form_key(token, create=False):
        if create and not session.get("_trainee_contact"):
            session["_trainee_contact"] = secrets.token_hex(24)
        nonce = session.get("_trainee_contact")
        return hmac.new(nonce.encode(), token.encode(), hashlib.sha256).hexdigest() if nonce else ""

    def portal(training, trainee, token, paris_access=False):
        # A SSIAP pathway replaces the title, even on a second effective_session call.
        if training.get("_ssiap_group_name"):
            training = {**training, "name": training["_ssiap_group_name"]}
        place, plan = venue(training, trainee, paris_access)
        week = vtc_practice.exam_week_start(vtc_practice.exam_reference(training, trainee))
        return dict(place=place, plan=plan, holidays=holidays(training), kickoff=kickoff(training, trainee),
                    vtc_week=week.strftime("%d/%m/%Y") if week else "",
                    alternance=host._is_alternance_convention(training, trainee),
                    contact_key=form_key(token, create=True) if token else "")

    host.app.jinja_env.globals["trainee_portal_details"] = portal

    @host.app.post("/espace/<token>/message")
    def public_trainee_message(token):
        def error(text, code=400):
            return jsonify(ok=False, message=text), code

        if not host._public_is_authed(token) or session.get("admin_role") == "viewer":
            return error("Reconnectez-vous à votre espace pour envoyer un message.", 403)
        if not request.content_length or request.content_length > 24000 or request.mimetype != "application/x-www-form-urlencoded":
            return error("Format du message invalide.", 400)
        key = form_key(token)
        if not key or not hmac.compare_digest(key.encode(), request.form.get("contact_key", "").encode()):
            return error("Votre session a expiré. Rechargez la page puis réessayez.", 403)
        email = request.form.get("email", "").strip()
        message = request.form.get("message", "").strip()
        if len(email) > 254 or not re.fullmatch(r'[^@\s<>,;:\x00-\x1f\x7f"]+@[\w.-]+\.[\w-]{2,}', email):
            return error("Vérifiez votre adresse e-mail.")
        if not 1 <= len(message) <= 2000 or "\x00" in message:
            return error("Écrivez un message de 1 à 2 000 caractères.")
        training, trainee = host.find_session_and_trainee_by_token(
            host.load_data(run_background_tasks=False, persist_normalization=False), token)
        if not training or not trainee:
            return error("Cet espace n’est plus disponible.", 404)

        name = " ".join(str(trainee.get(k) or "").strip() for k in ("first_name", "last_name")).strip()
        course = " · ".join(str(training[k]) for k in ("training_type", "name") if training.get(k))
        body = f"{name} · {email}\n{course}\n\n{message}"
        digest = hashlib.sha256(token.encode()).hexdigest()
        delivery = hashlib.sha256((digest + body + str(int(time.time()) // 600)).encode()).hexdigest()
        try:
            if not _reserve(host.PERSIST_DIR, digest):
                return error("Envois trop rapprochés. Réessayez plus tard ou appelez le 04 22 47 07 68.", 429)
            result = host.brevo_send_email(
                SCHOOL, "Message depuis l’espace stagiaire",
                "<p>" + escape(body).replace("\n", "<br>") + "</p>", text_content=body,
                reply_to={"name": name or "Stagiaire", "email": email},
                metadata={"purpose": "trainee_support", "idempotency_key": "support-" + delivery})
            session.pop("_mail_sent_notice", None)
        except Exception:
            host.app.logger.error("Échec du service de contact de l’espace stagiaire.")
            result = None
        if not isinstance(result, dict) or not result.get("ok"):
            return error("Envoi impossible pour le moment. Réessayez plus tard ou écrivez à " + SCHOOL + ".", 502)
        return jsonify(ok=True, message="Votre message a été envoyé à " + SCHOOL + ".")

