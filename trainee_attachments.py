"""Publish verified uploads against the current registration, under the store lock."""
import hashlib
import json
import os
import tempfile
import uuid
from contextlib import contextmanager, ExitStack
from pathlib import Path


class Changed(Exception):
    """The target changed while the page was open or a file was being checked."""


RELOAD = "Cette pièce a changé. Rechargez la fiche et vérifiez les fichiers avant de réessayer."
FAILED = "Enregistrement non confirmé. Rechargez la fiche pour vérifier le dépôt avant de réessayer."


def tokens(doc):
    values = doc.get("files")
    result = list(dict.fromkeys(x for x in values if isinstance(x, str) and x)) if isinstance(values, list) else []
    first = doc.get("file")
    if isinstance(first, str) and first and first not in result:
        result.insert(0, first)
    return result


def revision(doc):
    return hashlib.sha256(json.dumps([doc.get("key"), tokens(doc)]).encode()).hexdigest()


def document(t, key):
    return next((d for d in t.get("documents") or [] if isinstance(d, dict) and d.get("key") == key), None)


def owner(host, s):
    return str(s.get("partner_id") or host.INTEGRALE_PARTNER_ID)


def current(host, data, original, tid, public=""):
    sid = original["id"]
    s = host.find_session(data, sid)
    if not s or owner(host, s) != owner(host, original):
        raise Changed()
    # Resolve once. Legacy "stagiaires" conversion allocates a new list on each call.
    people = host._session_trainees_list(s)
    matches = [p for p in people if p.get("id") == tid]
    if len(matches) != 1:
        raise Changed()
    t = matches[0]
    if t.get("partner_id") and t["partner_id"] != owner(host, s):
        raise Changed()
    if public:
        token_session, person = host.find_session_and_trainee_by_token(data, public)
        if token_session is not s or not person or person.get("id") != tid:
            raise Changed()
    s["trainees"] = people
    s.pop("stagiaires", None)
    return s, t


def target(host, s, t, key, public=False):
    training = host._session_get(s, "training_type", "")
    if public:
        host._sync_trainee_afc_medical_requirement(t, host._session_get(s, "name", ""), host.afc_schedule.enabled(s))
    other = [d for d in t.get("documents") or [] if isinstance(d, dict) and tokens(d)
             and d.get("key") not in {key, "complementary_documents"}]
    host.ensure_documents_schema_for_trainee(t, training, s)
    # A change in the list of required documents must not detach any other file.
    for saved in other:
        if document(t, saved.get("key")) is None:
            t["documents"].append(saved)
    if training.strip().upper() == "DIRIGEANT VAE":
        host._ensure_livret2_document_entry(t)
        private = host._ensure_complementary_documents_entry(t)
        if public:
            host._ensure_public_complementary_documents_upload_entry(t)
        elif key == "complementary_documents" and document(t, key) is None:
            # SCOTIA attachments stay private.
            return {"key": key, "files": list(private)}
    doc = document(t, key)
    if not doc or key not in host.allowed_doc_keys_for_training(training, t):
        raise Changed()
    return doc


def finish(host, s, t, label, details):
    t["updated_at"] = host._now_iso()
    host.append_trainee_history_event(t, label, details, "action")
    complete = host.dossier_is_complete_total(t, host._session_get(s, "training_type", ""),
                                              host._session_get(s, "date_start", ""))
    t["dossier_status"] = "complete" if complete else "incomplete"


def directory(host, s, tid, folder):
    sid = host._safe_upload_identifier(s["id"], "session_id")
    tid = host._safe_upload_identifier(tid, "trainee_id")
    base = Path(host.get_partner_storage_path(owner(host, s), "stagiaires"))
    dest = base / sid / tid / folder
    expected = Path(host.PERSIST_DIR).resolve() / "partners" / owner(host, s) / "stagiaires" / sid / tid / folder
    if dest.resolve() != expected:
        raise ValueError("Invalid storage directory")
    dest.mkdir(parents=True, exist_ok=True)
    return dest


@contextmanager
def stage(host, dest, upload):
    ext = host._safe_ext(host.secure_filename(upload.filename or "file"))
    if ext and ext not in host.ALLOWED_EXT:
        raise ValueError("extension_not_allowed")
    final = dest / (uuid.uuid4().hex + (ext or ""))
    # Hidden, same filesystem. Conversion, transfer and fsync precede the JSON lock.
    with tempfile.NamedTemporaryFile(dir=dest, prefix=".upload-") as stream:
        upload.save(stream)
        stream.flush()
        if not 0 < os.fstat(stream.fileno()).st_size <= host.MAX_UPLOAD_BYTES:
            raise ValueError("invalid_upload_size")
        os.fsync(stream.fileno())
        yield Path(stream.name), final


def publish(files):
    # No replacement, even on a name collision. Never unlink a published file on an
    # ambiguous commit failure. The read-only audit can locate it for recovery.
    for temp, final in files:
        os.link(temp, final)
    fd = os.open(files[0][1].parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def store(host, original, trainee, key, uploads, *, public="", checked=None):
    tid = trainee["id"]
    folder = "public_documents" if public else "documents"
    dest = directory(host, original, tid, folder)
    before = document(trainee, key)
    if before is None and key == "complementary_documents" and not public:
        before = {"key": key, "files": list(trainee.get("scotia_complementary_documents") or [])}
    if not before or not uploads:
        raise Changed()
    expected = revision(before), before.get("status")
    with ExitStack() as stack:
        files = [stack.enter_context(stage(host, dest, upload)) for upload in uploads]
        added = [host._tokenize_path(str(path)) for _, path in files]

        def attach(data):
            s, t = current(host, data, original, tid, public)
            doc = target(host, s, t, key, bool(public))
            if (revision(doc), doc.get("status")) != expected:
                raise Changed()
            old = tokens(doc)
            replace = public and str(doc.get("status") or "").upper() in {"NON CONFORME", "NON_CONFORME"}
            kept = [] if replace else old
            all_files = kept + added
            if public and key not in {"livret_2", "complementary_documents"} and len(all_files) > (2 if key == "id" else 1):
                raise Changed()
            checks = {k: v for k, v in (doc.get("auto_checks") or {}).items() if k in kept}
            doc.pop("auto_check_summary", None)
            if public:
                for index, token in enumerate(added):
                    checks[token] = dict(checked["results"][index], checked_at=checked["checked_at"])
                doc["auto_check_summary"] = dict(checked["summary"], checked_at=checked["checked_at"], files=all_files[:])
            doc.update(files=all_files, file=all_files[0], status="A CONTRÔLER", auto_checks=checks)
            doc.pop("reused", None)
            doc.pop("reuse_blocked", None)
            for k in ("file_token", "file_tokens"):
                doc.pop(k, None)
            event = None
            if key in {"livret_2", "complementary_documents"}:
                event = host._record_vae_deposit(data, s, t, doc, bool(public))
            source = "espace stagiaire" if public else "administration"
            finish(host, s, t, "Document remplacé" if replace else "Document ajouté",
                   f"{doc.get('label') or key} · {source} · {len(added)} fichier(s)")
            publish(files)
            # Share references only after publishing the files, under the same lock.
            host.trainee_account.share_changes(host, data, s, t, key=key)
            return {"event": event, "session": s, "trainee": t} if event else {}

        return host._atomic_update_data(attach)


def available(host, token):
    try:
        path = Path(host._detokenize_path(token))
        return path.is_file() and path.stat().st_size > 0
    except Exception:
        return False


def remove(host, original, trainee, key, token, expected):
    if not token or not expected:
        raise Changed()

    def detach(data):
        s, t = current(host, data, original, trainee["id"])
        doc = target(host, s, t, key)
        existing = tokens(doc)
        if revision(doc) != expected or token not in existing:
            raise Changed()
        remaining = [v for v in existing if v != token]
        doc.update(files=remaining, file=remaining[0] if remaining else "",
                   status="A CONTRÔLER" if remaining else "NON DÉPOSÉ")
        if key in host.trainee_account.DOCUMENTS:
            doc.pop("reused", None)
            doc["reuse_blocked"] = True
        for field in ("file_token", "file_tokens", "auto_check_summary"):
            doc.pop(field, None)
        if isinstance(doc.get("auto_checks"), dict):
            doc["auto_checks"].pop(token, None)
        if key == "complementary_documents":
            t["scotia_complementary_documents"] = remaining
        finish(host, s, t, "Document supprimé", f"{doc.get('label') or key} · 1 fichier")
        # Transfers, duplicates and other features can still refer to the same file.
        return {"shared": token in json.dumps(data, ensure_ascii=False)}

    result = host._atomic_update_data(detach)
    if result["shared"]:
        return
    # The reference was committed first. A failed move must never become an unlink.
    try:
        path = Path(host._detokenize_path(token))
        if path.parent.name not in {"documents", "public_documents"}:
            return
        if path.parent != directory(host, original, trainee["id"], path.parent.name):
            return
        if host._tokenize_path(str(path)) != token:
            return
        trash = Path(host.TRASH_DIR)
        trash.mkdir(parents=True, exist_ok=True)
        path.rename(trash / (uuid.uuid4().hex + "_" + path.parent.name + "_" + path.name))
    except Exception:
        host.app.logger.warning("attachment_trash_deferred")
