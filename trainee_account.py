"""One public sign-in, with a separate authorization for the selected enrolment."""

import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import (
    abort,
    current_app,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

import trainee_attachments as files
from campus import INTEGRALE_PARTNER_ID
from campus.identity import (
    _norm_lastname,
    _public_trainee_birth_dates,
    _trainee_registration_is_cancelled,
)

ACCOUNT = "trainee_account"
PROFILE_FIELDS = (
    "birth_city",
    "birth_country",
    "nationality",
    "carte_vitale",
    "address",
    "zip_code",
    "city",
)
ADDRESS = ("address", "zip_code", "city")
DOCUMENTS = (
    "id",
    "photo",
    "carte_vitale_doc",
    "permis",
    "highest_diploma",
    "cnaps_doc",
)


def token(person):
    return str(person.get("public_token") or person.get("token") or "").strip()


def eligible(host, training, person):
    return (
        bool(token(person))
        and not host._is_wedof_leads_session(training)
        and not _trainee_registration_is_cancelled(person)
        and not host.afc_schedule.has_withdrawn(person)
        and (not person.get("partner_id") or person["partner_id"] == files.owner(host, training))
    )


def _identity(host, training, person):
    # A name alias can open its own record. Linking requires the same primary identity.
    first = _norm_lastname(str(person.get("first_name") or person.get("prenom") or ""))
    last = _norm_lastname(str(person.get("last_name") or person.get("nom") or ""))
    birth = _public_trainee_birth_dates(person)
    if (
        not first
        or not last
        or len(birth) != 1
        or not training.get("id")
        or not person.get("id")
        or not eligible(host, training, person)
    ):
        return None
    pending_request = (
        person.get("public_vae_request") or person.get("comment") == "Inscription via formulaire public VAE DESP"
    )
    if pending_request and not host._trainee_convention_is_signed(dict(person)):
        return None
    return files.owner(host, training), last, first, next(iter(birth))


def _contact(host, person):
    email = str(person.get("email") or "").strip().casefold()
    phone = host._crm_matching_phone(person.get("phone") or person.get("telephone"))
    return (
        email if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) else "",
        phone if 9 <= len(phone) <= 15 and len(set(phone)) > 2 else "",
        str(person.get("crm_contact_id") or "").strip(),
    )


def _rows(data):
    for training in data.get("sessions") or []:
        for person in training.get("trainees") or training.get("stagiaires") or []:
            yield training, person


def group(host, data, training, person):
    """No transitive matching, cross-tenant links, or ambiguous duplicate registrations."""
    identity = _identity(host, training, person)
    if not identity or not any(_contact(host, person)):
        return []
    members = []
    for course, row in _rows(data):
        if files.owner(host, course) != identity[0]:
            continue
        if _norm_lastname(str(row.get("last_name") or row.get("nom") or "")) != identity[1]:
            continue
        if _identity(host, course, row) == identity:
            members.append((course, row))
    if len(members) < 2 or len({s["id"] for s, _ in members}) != len(members):
        return []
    if not any((s["id"], t["id"], token(t)) == (training["id"], person["id"], token(person)) for s, t in members):
        return []
    contacts = [_contact(host, t) for _, t in members]
    columns = list(zip(*contacts))
    if any(len(set(col) - {""}) > 1 for col in columns) or not any(all(col) for col in columns):
        return []
    numbers = {re.sub(r"\D", "", str(t.get("carte_vitale") or "")) for _, t in members}
    if len({n for n in numbers if len(n) == 15}) > 1:
        return []
    # Legacy links can be stored in either field. A duplicate token must never
    # resolve to a different registration after the redirect.
    wanted = {token(t) for _, t in members}
    if len(wanted) != len(members):
        return []
    if sum(
        bool(wanted & {str(t.get(k) or "").strip() for k in ("public_token", "token")}) for _, t in _rows(data)
    ) != len(members):
        return []
    return members


def access_link(host, data, training, person):
    """Send the common entry point when the ordinary login resolves this group."""
    base = host.PUBLIC_STUDENT_PORTAL_BASE.rstrip("/")
    members = group(host, data, training, person)
    if members:
        matches = host._find_public_trainee_matches_by_identity(
            data,
            person.get("last_name") or person.get("nom"),
            next(iter(_public_trainee_birth_dates(person))),
        )
        if {token(t) for _, t in members} == {token(t) for _, t in matches}:
            return base + "/espacestagiaire"
    return base + "/espace/" + token(person)


def _mac(*values):
    raw = json.dumps(values, separators=(",", ":"), ensure_ascii=False).encode()
    return hmac.new(current_app.secret_key.encode(), raw, hashlib.sha256).hexdigest()


def _proof(host, members, nonce):
    # Bind the choice to the actual registrations, identity and current links.
    # No birth date, contact, list of tokens or document path in the cookie.
    return _mac(
        "trainee-account",
        nonce,
        sorted((s["id"], t["id"], token(t), _identity(host, s, t), _contact(host, t)) for s, t in members),
    )


def _choice(s, t):
    return _mac("trainee-course", session[ACCOUNT]["nonce"], s["id"], t["id"], token(t))


def clear():
    for key in list(session):
        if key.startswith("public_auth_") or key in {
            ACCOUNT,
            "_trainee_contact",
            "trainee_document_check_token",
            "document_upload_error",
            "uv_questionnaire_csrf",
        }:
            session.pop(key, None)


def begin(host, members):
    clear()
    host._stamp_authenticated_session()
    session.permanent = True
    nonce = secrets.token_urlsafe(24)
    training, person = members[0]
    session[ACCOUNT] = {
        "sid": training["id"],
        "tid": person["id"],
        "nonce": nonce,
        "proof": _proof(host, members, nonce),
    }
    return redirect(url_for("public_trainee_courses"), code=303)


def verified(host, data):
    state = session.get(ACCOUNT)
    if not state:
        return []
    for training, person in _rows(data):
        if (training.get("id"), person.get("id")) != (state["sid"], state["tid"]):
            continue
        members = group(host, data, training, person)
        if members and hmac.compare_digest(_proof(host, members, state["nonce"]), state["proof"]):
            return members
    return []


def course_cards(host, members, *, admin=False):
    today = dt.datetime.now(ZoneInfo("Europe/Paris")).date()
    cards = []

    def date(day):
        return day.strftime("%d/%m/%Y")

    for training, person in members:
        effective = host._trainee_training_session(training, person)
        kind = str(host._session_get(effective, "training_type", "")).strip()
        name = str(host._session_get(effective, "name", "")).strip()
        title = effective.get("_ssiap_pathway_label") or kind or name or "Formation"
        if effective.get("afc_enabled"):
            title = "AFC · APS et SSIAP 1"
        start = host._parse_flexible_date(host._session_get(effective, "date_start"))
        end = host._parse_flexible_date(host._session_get(effective, "date_end"))
        period = (
            f"Du {date(start)} au {date(end)}"
            if start and end and start != end
            else f"Le {date(start)}"
            if start and start == end
            else f"À partir du {date(start)}"
            if start
            else f"Jusqu’au {date(end)}"
            if end
            else "Dates à confirmer"
        )
        past = bool(end and end < today)
        upcoming = bool(start and start > today)
        status = "Terminée" if past else "À venir" if upcoming else "En cours" if start and end else ""
        order = (
            2 if past else 1 if upcoming else 0,
            -end.toordinal() if past else (start or dt.date.max).toordinal(),
        )
        key = _norm_lastname(title)
        scene = next(
            (
                scene
                for scene in (
                    "afc",
                    "a3p",
                    "mac",
                    "aps",
                    "ssiap1",
                    "ssiap2",
                    "ssiap3",
                    "vtc",
                    "vae",
                    "desp",
                    "chef",
                    "sst",
                )
                if scene in key
            ),
            "desp" if "dirigeant" in key else "autre",
        )
        card = {
            "title": title,
            "scene": scene,
            "name": name if name.casefold() != title.casefold() else "",
            "period": period,
            "status": status,
            "order": order,
        }
        if admin:
            card.update(
                sid=training["id"],
                tid=person["id"],
                preview=url_for("public_trainee_space", token=token(person)),
            )
        else:
            card.update(
                choice=_choice(training, person),
                selected=bool(session.get("public_auth_" + token(person))),
            )
        cards.append(card)
    return sorted(cards, key=lambda item: item["order"])


def reauthenticate():
    clear()
    return redirect(url_for("public_trainee_global_login", error="changed"), code=303)


def _chooser(cards, **context):
    response = make_response(render_template("public_trainee_courses.html", cards=cards, **context))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def register(host):
    @host.app.after_request
    def prevent_cached_trainee_view(response):
        if request.endpoint in {"public_trainee_space", "public_download_file"}:
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @host.app.get("/admin/sessions/<session_id>/stagiaires/<trainee_id>/formations")
    @host.admin_login_required
    def admin_trainee_courses(session_id, trainee_id):
        # The administrator previews the chooser within the existing tenant scope.
        # Never sign in as the learner or run a login transaction for a preview.
        data = host.load_data()
        training = host.find_session(data, session_id)
        person = host.find_trainee(training, trainee_id) if training else None
        if not person:
            abort(404)
        members = group(host, data, training, person)
        if not members:
            return redirect(url_for("admin_trainee_page", session_id=session_id, trainee_id=trainee_id))
        return _chooser(
            course_cards(host, members, admin=True),
            back=url_for("admin_trainee_page", session_id=session_id, trainee_id=trainee_id),
        )

    @host.app.route("/espacestagiaire/formations", methods=["GET", "POST"])
    def public_trainee_courses():
        if session.get("admin_logged_in"):
            return redirect(url_for("admin_sessions"))
        if not session.get(ACCOUNT):
            return redirect(url_for("public_trainee_global_login"))
        if request.method == "GET":
            members = verified(host, host.load_data())
            if not members:
                return reauthenticate()
            return _chooser(course_cards(host, members), nonce=session[ACCOUNT]["nonce"])

        supplied = request.form.get("choice", "")
        if not re.fullmatch("[a-f0-9]{64}", supplied):
            abort(403)

        def select(data):
            members = verified(host, data)
            if not members:
                raise AccountChanged
            for training, person in members:
                if hmac.compare_digest(_choice(training, person), supplied):
                    fill_missing(host, training, person, members)
                    person.update(public_has_logged_in=True, public_last_login_at=host._now_iso())
                    return token(person)
            abort(403)

        try:
            selected = host._atomic_update_data(select)
        except AccountChanged:
            return reauthenticate()
        state = session[ACCOUNT]
        clear()
        session[ACCOUNT] = state
        session["public_auth_" + selected] = True
        return redirect(url_for("public_trainee_space", token=selected), code=303)

    @host.app.post("/espacestagiaire/deconnexion")
    def public_trainee_sign_out():
        nonce = (session.get(ACCOUNT) or {}).get("nonce")
        if not nonce or not hmac.compare_digest(nonce.encode(), request.form.get("nonce", "").encode()):
            abort(403)
        clear()
        return redirect(url_for("public_trainee_global_login"), code=303)


class AccountChanged(Exception):
    """Re-authenticate if a registration changed between display and selection."""


def experience_draft(members, person):
    """Reuse the latest answers only. The learner must review and certify each new sheet."""
    if person.get("professional_experience_sheet"):
        return {}
    sheets = [
        t.get("professional_experience_sheet")
        for _, t in members
        if not t.get("public_hide_infos") and not t.get("public_hide_docs")
    ]
    sheets = [
        s
        for s in sheets
        if isinstance(s, dict)
        and s.get("certified") is True
        and _norm_lastname(s.get("status", "")) in {"conforme", "acontroler", "validated"}
    ]
    if not sheets:
        return {}
    latest = max(sheets, key=lambda sheet: str(sheet.get("submitted_at") or ""))
    return {
        key: latest[key]
        for key in (
            "current_situation",
            "current_situation_other",
            "qualification_level",
            "qualification_other",
            "qualification_since",
            "last_certification",
            "experiences",
        )
        if key in latest
    }


def _text(person, key):
    value = person.get(key)
    return value.strip() if isinstance(value, str) else ""


def _kind(host, training):
    return str(host._session_get(training, "training_type") or "").strip().upper()


def _open(host, training):
    end = host._parse_flexible_date(host._session_get(training, "date_end"))
    return not (
        training.get("archived")
        or training.get("is_archived")
        or (end and end < dt.datetime.now(ZoneInfo("Europe/Paris")).date())
    )


def _profile(host, training, person, sources, fields):
    if person.get("public_hide_infos"):
        return {}
    kind = _kind(host, training)
    updates = {}
    for key in fields:
        if _text(person, key):
            continue
        if key == "pre_number" and kind not in {"APS", "A3P", "MAC APS"}:
            continue
        candidates = {}
        for course, other in sources:
            if other.get("public_hide_infos"):
                continue
            value = _text(other, key)
            if not value:
                continue
            if key == "pre_number" and (_kind(host, course) != kind or not host._is_valid_pre_car(value)):
                continue
            if key == "carte_vitale" and len(re.sub(r"\D", "", value)) != 15:
                continue
            # Never complete an address with a postcode from a different one.
            if key in ADDRESS and any(
                _text(person, k) and _text(other, k) and _text(person, k).casefold() != _text(other, k).casefold()
                for k in ADDRESS
            ):
                continue
            candidates[value.casefold()] = value
        if len(candidates) == 1:
            updates[key] = next(iter(candidates.values()))
    if any(key in updates for key in ADDRESS):
        address = {key: (updates.get(key) or _text(person, key)).casefold() for key in ADDRESS}
        if not any(
            all(not value or _text(other, key).casefold() == value for key, value in address.items())
            for _, other in sources
            if not other.get("public_hide_infos")
        ):
            for key in ADDRESS:
                updates.pop(key, None)
    return updates


def _available(host, owner, path):
    # Only existing learner uploads. Never link generated documents, private
    # administrative files, a different partner's files or a symlink.
    if not (
        path.startswith(f"partners/{owner}/stagiaires/")
        or (owner == INTEGRALE_PARTNER_ID and path.startswith("uploads/"))
    ):
        return False
    try:
        full = Path(host.PERSIST_DIR).resolve() / path
        return full == full.resolve() and full.is_file() and 0 < full.stat().st_size <= host.MAX_UPLOAD_BYTES
    except (OSError, RuntimeError, ValueError):
        return False


def _document(host, training, person, sources, required):
    key = required["key"]
    current = files.document(person, key)
    if current and (
        current.get("reuse_blocked")
        or current.get("comment")
        or files.tokens(current)
        or _norm_lastname(current.get("status", "")) not in {"", "nondepose"}
    ):
        return False
    if key == "permis" and person.get("no_permis"):
        return False
    # Prefer a reviewed source. Do not select arbitrarily among competing versions.
    candidates = {}
    refused = set()
    for course, other in sources:
        if other.get("public_hide_docs") or "VTC" in _kind(host, course):
            continue
        if key == "cnaps_doc" and _kind(host, training) != _kind(host, course):
            continue
        doc = files.document(other, key)
        if not doc:
            continue
        paths = tuple(files.tokens(doc))
        state = _norm_lastname(doc.get("status") or "")
        if state == "nonconforme":
            refused.update(paths)
        if state not in {"conforme", "acontroler"} or not 1 <= len(paths) <= (2 if key == "id" else 1):
            continue
        summary = doc.get("auto_check_summary")
        if state != "conforme" and isinstance(summary, dict) and summary.get("status") == "invalid":
            continue
        if all(_available(host, files.owner(host, course), path) for path in paths):
            candidates[paths] = candidates.get(paths, False) or state == "conforme"
    choices = [paths for paths in candidates if not refused.intersection(paths)]
    reviewed = [paths for paths in choices if candidates[paths]]
    if len(reviewed or choices) != 1:
        return False
    paths = (reviewed or choices)[0]
    if current is None:
        current = dict(required, comment="")
        if person.get("documents") is None:
            person["documents"] = []
        person["documents"].append(current)
    # Share immutable file references only. Review, comments and validation
    # remain independent of the source registration.
    current.update(files=list(paths), file=paths[0], status="A CONTRÔLER", reused=True)
    for field in ("auto_checks", "auto_check_summary", "file_token", "file_tokens"):
        current.pop(field, None)
    return True


def fill_missing(
    host,
    training,
    person,
    members,
    *,
    fields=(*PROFILE_FIELDS, "pre_number"),
    keys=DOCUMENTS,
):
    if not members or not _open(host, training):
        return
    sources = [(s, t) for s, t in members if s.get("id") != training.get("id")]
    if not sources:
        return
    changes = _profile(host, training, person, sources, fields)
    person.update(changes)
    if changes:
        person["reused_profile_fields"] = sorted(set(person.get("reused_profile_fields") or []) | changes.keys())
    labels = []
    kind = _kind(host, training)
    if keys and "VTC" not in kind and not person.get("public_hide_docs"):
        for required in host.required_docs_for_training(kind, person, for_deposit=True):
            if required["key"] in keys and _document(host, training, person, sources, required):
                labels.append(required["label"])
    if changes or labels:
        details = (["Informations personnelles"] if changes else []) + labels
        files.finish(
            host,
            training,
            person,
            "Éléments repris d’une autre formation",
            " · ".join(details),
        )


def share_changes(host, data, training, person, *, previous=None, key=None):
    """Run inside the existing save transaction. Do not expand an old login's rights."""
    fields = set(previous or {}).intersection((*PROFILE_FIELDS, "pre_number"))
    if not fields and key not in DOCUMENTS:
        return
    if not host.has_request_context():
        return
    if session.get("admin_logged_in"):
        members = group(host, data, training, person)
    else:
        members = verified(host, data)
        if not any(s is training and t is person for s, t in members):
            return
    if fields and person.get("reused_profile_fields"):
        person["reused_profile_fields"] = sorted(set(person["reused_profile_fields"]) - fields)
    for target, other in members:
        if target is training or not _open(host, target):
            continue
        # The form saves progressively while typing. A previously imported
        # fragment may follow its source until the target is edited independently.
        if fields and not person.get("public_hide_infos") and not other.get("public_hide_infos"):
            for name in fields.intersection(other.get("reused_profile_fields") or ()):
                if _text(other, name) == _text(previous, name) and _text(person, name):
                    if name == "pre_number" and _kind(host, training) != _kind(host, target):
                        continue
                    if name == "carte_vitale" and len(re.sub(r"\D", "", _text(person, name))) != 15:
                        continue
                    other[name] = person[name]
                    other["updated_at"] = host._now_iso()
        # For a field just entered, use the actual edit, not older records.
        sources = [(training, person)] if fields else members
        fill_missing(host, target, other, sources, fields=fields, keys=(key,) if key else ())
