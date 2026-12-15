"""Invitation and declared attendance for a specific VTC training appointment."""
import datetime as dt
import hashlib
import json
import re
import secrets
from zoneinfo import ZoneInfo

from flask import redirect, render_template, request, url_for

from campus import INTEGRALE_PARTNER_ID
import vtc_individual_offers
import vtc_practice


INVITATION = "vtc_practice_invitation"
RESPONSE = "vtc_practice_response"
MISSING_DATE = "Renseignez d’abord la date de formation pratique dans la session."
LABELS = {
    "present": "Présence confirmée", "absent": "Absence signalée",
    "pending": "Sans réponse", "unsent": "Lien non envoyé", "changed": "À reconvoquer",
}


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _binding(training, trainee, slot):
    # A move, a change of recipient or a rescheduled class requires a new invitation.
    return _digest(json.dumps([
        training.get("partner_id") or INTEGRALE_PARTNER_ID, training.get("id"), trainee.get("id"),
        (trainee.get("email") or "").strip().lower(), vtc_individual_offers.offer(trainee),
        slot["date"], slot["start"], slot["end"], slot["group"],
    ]))


def prepare(base, training, trainee, slot):
    """Build a personal link without changing the saved record before successful delivery."""
    try:
        dt.date.fromisoformat(slot["date"])
    except (ValueError, TypeError):
        raise ValueError(MISSING_DATE) from None
    token = secrets.token_urlsafe(32)
    binding = _binding(training, trainee, slot)
    previous = trainee.get(INVITATION) or {}
    if previous.get("binding") != binding:
        previous = {}
    record = {
        "binding": binding,
        "id": previous.get("id") or secrets.token_hex(16),
        "hashes": [_digest(token), *previous.get("hashes", [])[:4]],
    }
    return f"{base.rstrip('/')}/presence-vtc?cle={token}", record


def sent(trainee, record, at):
    if record:
        trainee[INVITATION] = {**record, "sent_at": at}
        trainee["vtc_practice_convocation_sent_at"] = at


def history_html(body):
    """Keep the original button visible in mail history without a usable bearer link."""
    if "/presence-vtc?cle=" not in body:
        return body
    return re.sub(r'href="[^"]*/presence-vtc\?cle=[\w-]+"', 'aria-disabled="true"', body)


def status(training, trainee, slot):
    if vtc_individual_offers.vehicle(trainee) or not slot:
        return None
    invitation = trainee.get(INVITATION)
    reply = trainee.get(RESPONSE) or {}
    when = ""
    if not invitation:
        code = "unsent"
    elif invitation["binding"] != _binding(training, trainee, slot):
        code = "changed"
    elif reply.get("id") == invitation["id"]:
        code, when = reply["choice"], reply["at"]
    else:
        code = "pending"
    return {"code": code, "label": LABELS[code], "at": when}


class InvalidInvitation(Exception):
    pass


def _resolve(host, data, digest):
    for training in data.get("sessions", []):
        if not vtc_practice.supported(training) or training.get("archived"):
            continue
        for trainee in host._session_trainees_list(training):
            invite = trainee.get(INVITATION)
            if not invite or digest not in invite["hashes"]:
                continue
            if not host._registered_trainees([trainee]) or vtc_individual_offers.vehicle(trainee):
                continue
            slot = host._vtc_practice_appointment(training, trainee)
            if invite["binding"] != _binding(training, trainee, slot):
                continue
            if dt.date.fromisoformat(slot["date"]) < dt.datetime.now(ZoneInfo("Europe/Paris")).date():
                raise InvalidInvitation
            return training, trainee, slot
    raise InvalidInvitation


def respond(host):
    headers = {
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex, nofollow", "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    }
    posting = request.method == "POST"
    token = (request.form if posting else request.args).get("cle", "")
    choice = request.form.get("choix", "")
    if posting and choice not in ("present", "absent"):
        return render_template("vtc_presence.html"), 400, headers
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise InvalidInvitation
        digest = _digest(token)
        training, trainee, slot = _resolve(host, host.load_data(persist_normalization=False), digest)
        reply = status(training, trainee, slot)
        if not posting:
            return render_template("vtc_presence.html", token=token, slot=slot, reply=reply), 200, headers

        def record(data):
            # Recheck the assignment under the write lock, even after an open form.
            current, person, appointment = _resolve(host, data, digest)
            if status(current, person, appointment)["code"] != choice:
                person[RESPONSE] = {"id": person[INVITATION]["id"], "choice": choice, "at": host._now_iso()}
            return {}

        if reply["code"] != choice:
            host._atomic_update_data(record, partner_id=training.get("partner_id") or INTEGRALE_PARTNER_ID)
        response = redirect(url_for("public_vtc_presence", cle=token), code=303)
        response.headers.update(headers)
        return response
    except InvalidInvitation:
        return render_template("vtc_presence.html"), 410, headers
