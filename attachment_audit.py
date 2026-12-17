"""Read-only checks on the centre's own storage. Never infer ownership from a filename."""
from collections import defaultdict
from pathlib import Path
import re
import time

from trainee_attachments import tokens

FOLDERS = {"documents", "public_documents", "identity_photo"}
EXEMPT = {"professional_experience_sheet", "candidate_info_sheet"}


def _links(person):
    for field in ("identity_photo", "identity_photo_original"):
        if person.get(field):
            yield person[field], "Portrait" if field == "identity_photo" else "Portrait d’origine"
    for doc in person.get("documents") or []:
        if isinstance(doc, dict):
            for token in tokens(doc):
                yield token, str(doc.get("label") or doc.get("key") or "Document")[:90]
    for token in person.get("scotia_complementary_documents") or []:
        yield token, "Complément de dossier"


def _other_links(value, prefixes):
    # Exclude files also used by other modules, including transfers to another session.
    if isinstance(value, dict):
        for item in value.values():
            yield from _other_links(item, prefixes)
    elif isinstance(value, list):
        for item in value:
            yield from _other_links(item, prefixes)
    elif isinstance(value, str) and value.startswith(prefixes):
        yield value


def _safe_path(root, relative):
    path = root / relative
    if path.resolve() != path or not path.is_relative_to(root):
        return None
    return path


def audit(root, tenant, registrations, active, note, metrics, *, clock=time.time):
    root = Path(root).resolve()
    prefixes = (f"partners/{tenant}/stagiaires/", "uploads/")
    known = set()
    linked = defaultdict(list)
    for key, (_, person) in registrations.items():
        known.update(_other_links(person, prefixes))
        for token, label in _links(person):
            if isinstance(token, str) and token.startswith(prefixes):
                linked[token].append((key, label))
                known.add(token)
            elif token:
                metrics["attachment_outside_scope"] += 1
    metrics["attachment_checked"] = len(linked)
    for token, sources in linked.items():
        try:
            path = _safe_path(root, token)
            if path and path.is_file() and path.stat().st_size:
                continue
            problem = "Fichier vide" if path and path.is_file() else "Fichier introuvable"
        except (OSError, RuntimeError, ValueError):
            problem = "Fichier inaccessible"
        metrics["attachment_broken"] += 1
        for key, label in sources:
            note(key, "Documents", f"{problem} · {label}",
                 "Vérifier chaque pièce et les sauvegardes avant de valider le dossier.", 1, kind="attachment")

    cutoff = clock() - 300
    for key in sorted(active):
        session, person = registrations[key]
        if session.get("archived") or not all(re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", x) for x in key):
            continue
        vacant = any(not tokens(d) and not d.get("optional") and d.get("key") not in EXEMPT
                     for d in person.get("documents") or [] if isinstance(d, dict) and d.get("key"))
        counts = defaultdict(int)
        for prefix in prefixes:
            for folder in FOLDERS:
                relative = prefix + "/".join((*key, folder))
                try:
                    directory = _safe_path(root, relative)
                    if directory is None or not directory.is_dir():
                        continue
                    for entry in directory.iterdir():
                        token = entry.relative_to(root).as_posix()
                        if token in known or entry.name.startswith(".") or entry.is_symlink() or not entry.is_file():
                            continue
                        if entry.stat().st_mtime > cutoff:
                            continue
                        if folder == "identity_photo" and not person.get("identity_photo"):
                            counts["Portrait"] += 1
                        elif folder != "identity_photo" and vacant:
                            counts["Document"] += 1
                        else:
                            metrics["attachment_other_versions"] += 1
                except (OSError, RuntimeError, ValueError):
                    metrics["attachment_scan_errors"] += 1
        if counts:
            metrics["attachment_cases"] += 1
        for category, count in counts.items():
            metrics["attachment_candidates"] += count
            note(key, "Documents", f"{category} à rapprocher · {count} fichier(s)",
                 "Une pièce est attendue et un fichier reste sans lien. Il peut s’agir d’une ancienne version. "
                 "Vérifier l’identité, la date et le type de pièce avant toute action.", 2, kind="attachment")
    if metrics.get("attachment_scan_errors") or metrics.get("attachment_outside_scope"):
        note((), "Documents", "Contrôle des fichiers partiel",
             "Certains emplacements ou liens ne peuvent pas être vérifiés automatiquement.", 2, kind="attachment")
