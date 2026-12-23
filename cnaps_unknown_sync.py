"""Rapprochement des demandes CNAPSV3 avec les inscriptions de Gestion Stagiaires.

Les données ne sont jamais réécrites si l'identité est incertaine. L'API CNAPS
utilisée est en lecture seule : aucune relance de dossier n'est déclenchée.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from functools import wraps
import re
import unicodedata

from campus import INTEGRALE_PARTNER_ID
from campus.identity import _birth_to_ddmmyyyy


PAGE_PATH = "/admin/sessions/cnaps-inconnu"
MAX_CHECKS_PER_PAGE = 16


def _normalized(value):
    value = unicodedata.normalize("NFKD", str(value or "")).casefold()
    return "".join(character for character in value if character.isalnum())


def _date(value):
    value = str(value or "").strip()
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value[:10], pattern).date().isoformat()
        except ValueError:
            continue
    return ""


def _email(value):
    value = str(value or "").strip().casefold()
    return value if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value) else ""


def _status(value):
    normalized = re.sub(r"\s+", " ", unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii").upper()).strip()
    mapping = {
        "TRANSMIS": "TRANSMIS",
        "ENREGISTRE": "ENREGISTRÉ",
        "INSTRUCTION": "INSTRUCTION",
        "ACCEPTE": "ACCEPTÉ",
        "REFUSE": "REFUSÉ",
        "DOCS COMPLEMENTAIRES": "DOCS COMPLEMENTAIRES",
    }
    return mapping.get(normalized)


def _unknown(value):
    return _normalized(value) in {"", "inconnu", "unknown", "nonrenseigne"}


def _training(value):
    value = _normalized(value)
    if "a3p" in value or "protectionphysique" in value or "protectionrapprochee" in value:
        return "A3P"
    if value.startswith("aps") or "preventionetsecurite" in value or "securiteprivee" in value:
        return "APS"
    return ""


def _candidate(item):
    return {
        "nom": item.get("last_name") or "",
        "prenom": item.get("first_name") or "",
        "email": item.get("email") or "",
        "date_naissance": item.get("birth_date") or item.get("date_naissance") or "",
        "formation": item.get("training_type") or "",
        "session_date": item.get("date_start") or "",
        "nub": item.get("nub") or "",
    }


def _birth(value):
    raw = str(value or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]", raw):
        raw = raw[:10]
    return _birth_to_ddmmyyyy(raw)


def _given_names(value):
    plain = "".join(c for c in unicodedata.normalize("NFKD", str(value or "")).casefold()
                    if not unicodedata.combining(c))
    return tuple(re.findall(r"[^\W_]+", plain))


def _compatible_names(candidate, row):
    surname = _normalized(candidate.get("nom"))
    if not surname or surname != _normalized(row.get("nom")):
        return False
    left, right = candidate.get("prenom"), row.get("prenom")
    if _normalized(left) and _normalized(left) == _normalized(right):
        return True
    # The shorter spelling must be a prefix composed of whole given names.
    # Jean / Jean-Louis is possible. Jean / Jeanne and Jean-Paul / Jean-Louis are not.
    a, b = _given_names(left), _given_names(right)
    common = min(len(a), len(b))
    return bool(common and len(a[0]) > 1 and a[:common] == b[:common])


def select_request(candidate, source_rows, *, require_proof=True):
    """Choose one compatible request before looking at its status or NUB."""
    email = _email(candidate.get("email"))
    birth = _birth(candidate.get("date_naissance"))
    family = _training(candidate.get("formation"))
    matches = []
    for row in source_rows:
        if not isinstance(row, dict) or not _compatible_names(candidate, row):
            continue
        remote_family = _training(row.get("formation"))
        if family and remote_family and family != remote_family:
            continue
        remote_birth = _birth(row.get("date_naissance"))
        remote_email = _email(row.get("email"))
        if candidate.get("date_naissance") and row.get("date_naissance") and (not birth or birth != remote_birth):
            continue
        if candidate.get("email") and row.get("email") and (not email or email != remote_email):
            continue
        if candidate.get("nub") and row.get("nub") and candidate["nub"] != row["nub"]:
            continue
        exact = _normalized(candidate["prenom"]) == _normalized(row["prenom"])
        confirmed = (birth and birth == remote_birth) or (email and email == remote_email)
        if not confirmed and (require_proof or not exact):
            continue
        matches.append(row)

    # A shared family address must not collapse distinct identities. Only the
    # session may distinguish successive applications by the same person.
    if len(matches) > 1:
        for field, normalize in (("prenom", _normalized), ("date_naissance", _birth),
                                 ("email", _email), ("nub", _normalized)):
            if len({v for row in matches if (v := normalize(row.get(field)))}) > 1:
                return None
        start = _date(candidate.get("session_date"))
        if start:
            same = [row for row in matches if _date(row.get("session_date")) == start]
            matches = same or matches
        if family:
            same = [row for row in matches if _training(row.get("formation")) == family]
            matches = same or matches
    return matches[0] if len(matches) == 1 else None


def request_status(row):
    return _status(row.get("statut_cnaps")) if row else None


def verified_status(candidate, source_rows, *, require_proof=True):
    return request_status(select_request(candidate, source_rows, require_proof=require_proof))


def fetch_requests(candidate):
    # CNAPSV3's authenticated review mode also returns expanded given names
    # when there is no exact match. Never send local email or birth date.
    from bts_cnaps_tracking_api import fetch_tracking_requests
    return fetch_tracking_requests({"nom": candidate["nom"], "prenom": candidate["prenom"]}, include_review=True)


def _lookup(item, fetcher):
    candidate = _candidate(item)
    source_rows = fetcher(candidate)
    if not isinstance(source_rows, list):
        raise ValueError("Réponse de suivi CNAPS invalide")
    return verified_status(candidate, source_rows)


def sync_unknown_statuses(legacy, fetcher=None, *, cursor=None):
    """Ne modifie que les statuts encore inconnus, sans toucher aux autres champs."""
    if fetcher is None:
        fetcher = fetch_requests
    data = legacy.load_data()
    internal = {str(s.get("id")) for s in data.get("sessions", []) if isinstance(s, dict)
                and (s.get("partner_id") or INTEGRALE_PARTNER_ID) == INTEGRALE_PARTNER_ID}
    pending = [row for row in legacy._collect_cnaps_unknown_trainees(data)
               if str(row.get("session_id")) in internal]
    # Do not let the first unresolved names block all later registrations.
    offset = int((cursor or {}).get("cnaps_unknown_offset", 0))
    if not 0 <= offset < len(pending):
        offset = 0
    checked = (pending[offset:] + pending[:offset])[:MAX_CHECKS_PER_PAGE]
    if cursor is not None:
        if len(pending) > MAX_CHECKS_PER_PAGE:
            cursor["cnaps_unknown_offset"] = (offset + len(checked)) % len(pending)
        else:
            cursor.pop("cnaps_unknown_offset", None)
    result = {"checked": len(checked), "updated": 0, "errors": 0,
              "remaining": max(0, len(pending) - len(checked))}
    if not checked:
        return result

    proposed = {}
    with ThreadPoolExecutor(max_workers=min(4, len(checked))) as executor:
        futures = {executor.submit(_lookup, item, fetcher): item for item in checked}
        for future in as_completed(futures):
            item = futures[future]
            try:
                status = future.result()
            except Exception:
                # Le CNAPS est indisponible ou une identité est ambiguë : ne pas
                # modifier la fiche, ne pas exposer d'identité dans les logs.
                result["errors"] += 1
                continue
            if status:
                key = (str(item.get("session_id") or ""), str(item.get("trainee_id") or ""))
                if all(key) and key not in proposed:
                    proposed[key] = (_candidate(item), status)
    if not proposed:
        return result

    # Mutation atomique : update_data recharge les données canoniques sous le
    # verrou partagé. Une modification concurrente ne peut pas être écrasée.
    def apply(data):
        changed = 0
        current = {(str(row["session_id"]), str(row["trainee_id"])): _candidate(row)
                   for row in legacy._collect_cnaps_unknown_trainees(data)}
        for session in data.get("sessions", []):
            if (not isinstance(session, dict) or session.get("archived")
                    or (session.get("partner_id") or INTEGRALE_PARTNER_ID) != INTEGRALE_PARTNER_ID):
                continue
            sid = str(session.get("id") or "")
            for trainee in legacy._registered_trainees(session):
                key = (sid, str(trainee.get("id") or ""))
                if key in proposed and _unknown(trainee.get("cnaps")) and current.get(key) == proposed[key][0]:
                    trainee["cnaps"] = proposed[key][1]
                    legacy.record_cnaps_status_change(trainee, proposed[key][1])
                    changed += 1
        return changed

    result["updated"] = legacy.update_data(apply)
    return result


def register_cnaps_unknown_sync(legacy):
    """S'accroche à la route existante sans modifier le gigantesque app.py."""
    from flask import g, request, session

    app = legacy.app
    rule = next((rule for rule in app.url_map.iter_rules() if rule.rule == PAGE_PATH and "GET" in rule.methods), None)
    if rule is None:
        app.logger.error("Synchronisation CNAPS : route CNAPS inconnu introuvable")
        return False
    original_view = app.view_functions[rule.endpoint]

    @wraps(original_view)
    def view_with_cnaps_sync(*args, **kwargs):
        first_response = app.make_response(original_view(*args, **kwargs))
        if request.path != PAGE_PATH or first_response.status_code != 200 or first_response.mimetype != "text/html":
            return first_response
        # CNAPSV3 suit les dossiers Intégrale : jamais ceux d'un partenaire tiers.
        try:
            partner_resolver = getattr(legacy, "_current_partner_id", None)
            integrale_id = getattr(legacy, "INTEGRALE_PARTNER_ID", None)
            if session.get("admin_role") == "viewer":
                return first_response
            if callable(partner_resolver) and integrale_id and partner_resolver() not in ("", integrale_id):
                return first_response
        except Exception:
            app.logger.warning("Synchronisation CNAPS ignorée : partenaire indéterminé")
            return first_response
        try:
            result = sync_unknown_statuses(legacy, cursor=session)
        except Exception:
            app.logger.exception("Synchronisation CNAPSV3 indisponible sur CNAPS inconnu (sans modification)")
            result = {"updated": 0, "errors": 1, "remaining": 0}
        g.cnaps_unknown_sync = result
        if result["updated"] or result["errors"] or result["remaining"]:
            app.logger.info("CNAPS inconnu : updated=%d errors=%d remaining=%d",
                            result["updated"], result["errors"], result["remaining"])
            return original_view(*args, **kwargs)
        return first_response

    app.view_functions[rule.endpoint] = view_with_cnaps_sync
    return True
