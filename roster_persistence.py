"""Protect concurrent edits to JSON rosters under the existing file lock.

The baseline is private, ephemeral, and never written to the JSON document.
PostgreSQL partner bundles keep their own optimistic version checks.
"""
from copy import deepcopy
from datetime import datetime

from trainee_attachments import tokens as attachment_tokens
import json

try:
    from msgspec.json import encode as _encode, decode as _decode
except ImportError:
    def _encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()

    _decode = json.loads


class Conflict(Exception):
    """The operation requires a fresh view. Never include a field value."""


_MISSING = object()
_FINANCE = frozenset('enrolment_pathway aps_pathway training_price sales_tracking_amount personal_amount cpf_amount '
                     'other_amount financings personal_financing_amount other_financing_amount '
                     'cpf_validated financement_status cash_payment_installments '
                     'cash_payment_settled cash_payment_settled_date registration_cancelled'.split())
_ROSTERS = ('trainees', 'stagiaires')


def capture(payload):
    if isinstance(payload.get('sessions'), list):
        payload._roster_baseline = _encode(payload['sessions'])
    else:
        payload._roster_baseline = None


def _index(rows, default_owner):
    indexed = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get('id'):
            raise Conflict()
        key = str(row.get('partner_id') or default_owner), str(row['id'])
        if key in indexed:
            raise Conflict()
        indexed[key] = row
    return indexed


def _select(old, proposed, stored):
    if stored == old or stored == proposed:
        return proposed
    if proposed == old:
        return stored
    raise Conflict()


def _fields(row, keys):
    return {k: row[k] for k in keys if k in row}


def _merge_activity(before, local, disk):
    """Combine prepended events only. An edit or removal needs review."""
    if local == before or disk == before or local == disk:
        return _select(before, local, disk)
    original = [] if before is _MISSING else before
    if not all(isinstance(events, list) for events in (original, local, disk)):
        raise Conflict()
    def additions(events):
        n = len(events) - len(original)
        if n <= 0 or events[n:] != original:
            raise Conflict()
        return events[:n]
    current, incoming = additions(disk), additions(local)
    # The report handler can already have copied a canonical event.
    extra = [event for event in incoming if event not in current]
    return (extra + disk)[:1000]


def _row(old, proposed, stored, owner, is_session):
    if not is_session:
        # Never silently combine two independently changed funding plans.
        _select(*(_fields(row, _FINANCE) for row in (old, proposed, stored)))
    elif (any(k in proposed and k not in old for k in _ROSTERS)
          and any(k in stored and k not in old for k in _ROSTERS)
          and set(proposed).intersection(_ROSTERS) != set(stored).intersection(_ROSTERS)):
        raise Conflict()
    result = {}
    for k in proposed.keys() | stored.keys() | old.keys():
        before, local, disk = (row.get(k, _MISSING) for row in (old, proposed, stored))
        if (is_session and k in _ROSTERS and isinstance(local, list) and isinstance(disk, list)
                and (isinstance(before, list) or before is _MISSING)):
            value = _collection([] if before is _MISSING else before, local, disk, owner, False)
        elif (not is_session and k == 'updated_at' and local != disk and before not in (local, disk)
              and all(isinstance(v, str) and v.endswith("Z") for v in (local, disk))):
            # Two independent edits both stamp _now_iso(). Resolve only this derived
            # timestamp. Disagreements on business fields still raise Conflict.
            try:
                value = max((local, disk), key=lambda v: datetime.fromisoformat(v[:-1] + "+00:00"))
            except ValueError:
                raise Conflict() from None
        elif not is_session and k == 'activity_history':
            value = _merge_activity(before, local, disk)
        else:
            value = _select(before, local, disk)
        if value is not _MISSING:
            result[k] = value
    return result


def _collection(old, proposed, stored, owner, is_session):
    if old == stored or proposed == stored:
        return proposed
    if old == proposed:
        return stored
    base, local, disk = (_index(rows, owner) for rows in (old, proposed, stored))
    result = []
    # Keep one deliberate order, without dropping independent insertions.
    common = base.keys() & local.keys() & disk.keys()
    orders = [[k for k in mapping if k in common] for mapping in (base, local, disk)]
    _select(*orders)
    first, second = (local, disk) if orders[1] != orders[0] else (disk, local)
    for key in dict.fromkeys([*first, *second]):
        left, right, before = local.get(key), disk.get(key), base.get(key)
        if None in (left, right, before) or left == before or right == before or left == right:
            # Deletion against a changed record, or two different creations
            # with the same ID, is ambiguous. A stale copy must not resurrect it.
            value = _select(before, left, right)
        else:
            value = _row(before, left, right, key[0], is_session)
        if value is not None:
            result.append(value)
    return result


def _adopt(target, merged, owner, is_session):
    """Retain live dictionary references across a caller's repeated saves."""
    if target is merged:
        return
    original = _index(target, owner)
    revised = []
    for row in merged:
        key = str(row.get('partner_id') or owner), str(row['id'])
        keep = original.get(key)
        if keep is None:
            keep = deepcopy(row)
        elif keep is not row:
            for field in list(keep):
                if field not in row:
                    del keep[field]
            for field,value in row.items():
                if keep.get(field, _MISSING) == value:
                    continue
                if is_session and field in _ROSTERS and isinstance(value, list) and isinstance(keep.get(field), list):
                    _adopt(keep[field], value, key[0], False)
                else:
                    keep[field] = deepcopy(value)
        revised.append(keep)
    target[:] = revised


def _guard_untracked(proposed, stored, default_owner, platform_only):
    """A plain dict lacks a read revision. It cannot safely detach a linked file."""
    def rows(sessions):
        for session in sessions:
            if not isinstance(session, dict) or not session.get("id"):
                continue
            owner = session.get("partner_id") or default_owner
            if platform_only and owner != default_owner:
                continue
            for t in session.get("trainees", session.get("stagiaires")) or []:
                if isinstance(t, dict) and t.get("id"):
                    yield (owner, session["id"], t["id"]), t

    def links(t):
        result = {(k, t[k]) for k in ("identity_photo", "identity_photo_original") if isinstance(t.get(k), str) and t[k]}
        for doc in t.get("documents") or []:
            if isinstance(doc, dict):
                result.update((doc.get("key"), token) for token in attachment_tokens(doc))
        result.update(("complementary_documents", token) for token in
                      t.get("scotia_complementary_documents") or [] if isinstance(token, str))
        return result

    targets = dict(rows(proposed))
    for key, t in rows(stored):
        if key in targets and not links(t).issubset(links(targets[key])):
            raise Conflict()


def merge(payload, canonical, default_owner, *, platform_only=False, preserve_reports=None):
    """Merge using the committed disk image while holding both storage locks."""
    snapshot = getattr(payload, '_roster_baseline', None)
    if 'sessions' not in payload:
        return
    proposed, stored = payload['sessions'], canonical.get('sessions', [])
    if not isinstance(proposed, list) or not isinstance(stored, list):
        raise Conflict()
    if snapshot is None:
        _guard_untracked(proposed, stored, default_owner, platform_only)
        return
    if not platform_only and snapshot == _encode(stored):
        return
    old = _decode(snapshot)
    def internal(row):
        return isinstance(row, dict) and (row.get('partner_id') or default_owner) == default_owner
    if platform_only:
        old, stored = ([row for row in rows if internal(row)] for rows in (old, stored))
        local = [row for row in proposed if internal(row)]
    else:
        local = proposed
    if old == stored:
        return
    # A replaced document invalidates its old signature as a group. Resolve
    # that evidence before treating the individual fields as independent edits.
    if preserve_reports is not None:
        preserve_reports({'sessions': local}, {'sessions': stored})
    merged = _collection(old, local, stored, default_owner, True)
    if platform_only:
        merged = [*merged, *(row for row in proposed if not internal(row))]
    _adopt(proposed, merged, default_owner, True)


_CONTACTS = frozenset('first_name last_name phone email address city zip_code birth_city comment'.split())


def revisions(person):
    """Opaque comparison values for the same form's editable fields only."""
    from hashlib import sha256
    def digest(value):
        return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    result = {key: digest([key, person.get(key)]) for key in _CONTACTS}
    funding = digest({k: person.get(k) for k in _FINANCE if k != 'registration_cancelled'})
    for field in _FINANCE - {'registration_cancelled'}:
        result[field] = funding
    return result


def check_revision(person, change, token):
    if not token or len(change) != 1:
        return
    key = next(iter(change))
    expected = revisions(person).get(key)
    if expected and expected != token:
        raise Conflict()
