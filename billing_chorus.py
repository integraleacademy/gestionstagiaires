"""Private CHORUS register. A deposit is recorded by the operator, never inferred
from Qonto's invoice lifecycle. No CHORUS action sends an invoice or a debit.
"""
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import wraps
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import abort, jsonify, request, send_file, session
from werkzeug.utils import secure_filename
from itsdangerous import URLSafeTimedSerializer, BadSignature

import chorus_pdf
import chorus_portal
import chorus_sync as portal_sync

import billing_debit_scheduling
import billing_invoice_parts
from bts_mobility_invoices import company_client, normalized

MAX_PDF = 10 * 1024 * 1024
BASE = '/api/admin/chorus'
PARIS = ZoneInfo('Europe/Paris')
CHORUS_STATUSES = ('to_deposit', 'deposited', 'rejected', 'redeposited')


class Invalid(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def available(host):
    return (session.get('admin_logged_in') and not session.get('assist_partner_id')
            and not host._is_external_partner_session() and host._financing_partner_module_enabled())


@contextmanager
def database(host):
    # Separate from data.json: a stale whole-dossier save cannot undo a deposit.
    with closing(sqlite3.connect(Path(host.PERSIST_DIR) / 'chorus.sqlite3', timeout=8)) as db:
        db.row_factory = sqlite3.Row
        db.executescript('''
            CREATE TABLE IF NOT EXISTS tracking (
                id TEXT PRIMARY KEY, line_id TEXT, qid TEXT UNIQUE, enabled INTEGER NOT NULL DEFAULT 1,
                details TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                fingerprint TEXT UNIQUE, created TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS pending_line ON tracking(line_id) WHERE qid IS NULL;
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY REFERENCES tracking(id), digest TEXT NOT NULL UNIQUE,
                number TEXT NOT NULL UNIQUE COLLATE NOCASE, original BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tracking_events (
                tracking_id TEXT NOT NULL REFERENCES tracking(id), revision INTEGER NOT NULL,
                event TEXT NOT NULL, PRIMARY KEY (tracking_id, revision)
            );
            CREATE TABLE IF NOT EXISTS recipients (
                id TEXT PRIMARY KEY, identity TEXT NOT NULL, service_key TEXT NOT NULL,
                name_key TEXT NOT NULL, details TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                UNIQUE(identity, service_key)
            );
            CREATE TABLE IF NOT EXISTS recipient_imports (digest TEXT PRIMARY KEY);
        ''' + chorus_portal.SCHEMA)
        with db:
            yield db


def now():
    return datetime.now(timezone.utc).isoformat()


def field(data, key, size=160, required=False):
    value = data.get(key, '')
    if not isinstance(value, str) or len(value) > size or '\x00' in value:
        raise Invalid('Un champ est invalide ou trop long.')
    if required and not value.strip():
        raise Invalid('Complétez les champs obligatoires.')
    return value.strip()


def day(data, key, *, future=False, required=False):
    raw = field(data, key, 10, required)
    if not raw:
        return ''
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        raise Invalid('Date invalide.') from None
    if parsed.isoformat() != raw or (not future and parsed > datetime.now(PARIS).date()):
        raise Invalid('La date saisie est invalide ou à venir.')
    return raw


def cents(data, key='amount', allow_zero=False):
    raw = field(data, key, 16, True).replace(',', '.')
    if not re.fullmatch(r'[0-9]{1,9}(?:\.[0-9]{1,2})?', raw) or (not allow_zero and not Decimal(raw)):
        raise Invalid('Indiquez un montant positif au centime près.')
    return int(Decimal(raw) * 100)


def destination(data, required=False):
    siret = re.sub(r'[\s.\-]', '', field(data, 'siret', 24))
    if (siret or required) and not re.fullmatch(r'[0-9]{14}', siret):
        raise Invalid('Le SIRET du destinataire doit compter 14 chiffres.')
    return dict(recipient=field(data, 'recipient', 160, required), siret=siret,
                service=field(data, 'service', 80), commitment=field(data, 'commitment', 80),
                contact=field(data, 'contact', 250))


ADDRESS_FIELDS = ('street', 'postcode', 'city')


def recipient_profile(data):
    """Keep only reusable fields. Purchase orders and invoice references belong to one file."""
    route = destination(data)
    if not normalized(route['recipient']):
        raise Invalid('Indiquez le nom de l’organisme.')
    return dict(recipient=route['recipient'], siret=route['siret'], service=route['service'],
                contact=route['contact'], street=field(data, 'street'),
                postcode=field(data, 'postcode', 12), city=field(data, 'city', 100))


def routed_details(details):
    route = details.get('routing')
    if not route:
        return details
    result = {**details, **route}
    # A different Chorus destination must never inherit the billed company's address.
    original = re.sub(r'[\s.\-]', '', str(details.get('siret') or ''))
    if (normalized(route.get('recipient')) != normalized(details.get('recipient')) or
            (original and original != route.get('siret'))):
        result.update(dict.fromkeys(ADDRESS_FIELDS, ''))
    return result


def recipient_keys(profile):
    name = normalized(profile['recipient'])
    identity = 's:' + profile['siret'] if profile['siret'] else 'n:' + name
    return identity, profile['service'].casefold(), name


def store_recipient(db, profile, existing=None):
    values = (*recipient_keys(profile), json.dumps(profile, ensure_ascii=False))
    key = existing['id'] if existing else uuid4().hex
    try:
        if existing:
            db.execute('''UPDATE recipients SET identity=?, service_key=?, name_key=?, details=?,
                          revision=revision+1 WHERE id=?''', (*values, key))
        else:
            db.execute('INSERT INTO recipients(identity,service_key,name_key,details,id) VALUES(?,?,?,?,?)',
                       (*values, key))
    except sqlite3.IntegrityError:
        raise Invalid('Ce destinataire existe déjà pour ce service. Modifiez la fiche existante.', 409) from None
    return key


def remember_recipients(db, rows):
    """Import each distinct set of coordinates once so corrections outlive the source invoices."""
    known = {row[0] for row in db.execute('SELECT digest FROM recipient_imports')}
    for row in rows:
        if row.get('state') == 'pending' or not row.get('recipient'):
            continue
        # Older linked dossiers can contain a SIREN, or no identifier at all.
        source = {k: str(row.get(k) or '').strip() for k in ('recipient','siret','service','contact',*ADDRESS_FIELDS)}
        if not re.fullmatch(r'[0-9]{14}', re.sub(r'[\s.\-]', '', source['siret'])):
            source['siret'] = ''
        try:
            profile = recipient_profile(source)
        except Invalid:
            continue
        digest = sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
        if digest in known:
            continue
        known.add(digest)
        if not db.execute('INSERT OR IGNORE INTO recipient_imports VALUES(?)', (digest,)).rowcount:
            continue
        identity, service, name = recipient_keys(profile)
        match = db.execute('SELECT * FROM recipients WHERE identity=? AND service_key=?',
                           (identity, service)).fetchone()
        if not match:
            # A name alone is not sufficient to choose between establishments.
            if not profile['siret'] and db.execute(
                    'SELECT 1 FROM recipients WHERE name_key=? AND service_key=?', (name, service)).fetchone():
                continue
            partial = db.execute('SELECT * FROM recipients WHERE identity=? AND service_key=?',
                                 ('n:' + name, service)).fetchone()
            if partial:
                # Only replace a partial profile if all its details are confirmed.
                prior = json.loads(partial['details'])
                if any(prior[k] and prior[k] != profile[k] for k in ('contact', *ADDRESS_FIELDS)):
                    partial = None
            store_recipient(db, profile, partial)
            continue
        saved = json.loads(match['details'])
        if match['name_key'] != name or not profile['siret']:
            continue
        # Only fill gaps in a known establishment. Never combine fragments of different addresses.
        updated = saved.copy()
        if not saved['contact']:
            updated['contact'] = profile['contact']
        if not any(saved[k] for k in ADDRESS_FIELDS):
            updated.update({k: profile[k] for k in ADDRESS_FIELDS})
        if updated != saved:
            store_recipient(db, updated, match)


def directory(db):
    return [dict(json.loads(row['details']), id=row['id'], revision=row['revision'])
            for row in db.execute('SELECT * FROM recipients ORDER BY name_key, service_key, identity')]


def plain_pdf(content):
    """Copy the visible pages into a fresh PDF, without the Factur-X catalogue,
    associated files, XML metadata, actions, links or file annotations.
    """
    import pymupdf
    if not content.startswith(b'%PDF-'):
        raise Invalid('Sélectionnez un fichier PDF valide.')
    try:
        with pymupdf.open(stream=content, filetype='pdf') as source, pymupdf.open() as out:
            if source.is_encrypted or not 1 <= source.page_count <= 200:
                raise Invalid('Le PDF doit être lisible sans mot de passe et contenir de 1 à 200 pages.')
            source.bake(annots=True, widgets=True)
            out.insert_pdf(source, links=False, annots=False, widgets=False)
            return out.tobytes(garbage=4, deflate=True)
    except Invalid:
        raise
    except Exception:
        raise Invalid('Ce PDF est endommagé ou illisible.') from None


def qid(line):
    return str(line.get('qontoInvoiceId') or line.get('qontoDraftId') or '')


def wedof_key(host, link):
    """Identify an existing invoice, never just a CPF registration."""
    invoice, number = host._cpf_wedof_invoice_reference(link)
    if not (number or invoice) or link.get('active') is not True:
        return ''
    fields = [str(link.get(k) or '') for k in ('session_id', 'trainee_id', 'external_id')]
    return 'wedof-' + sha256(json.dumps([*fields, number or invoice]).encode()).hexdigest()[:40]


def wedof_line(host, session_obj, trainee, link, key):
    line = host._cpf_virtual_invoice_line(session_obj, trainee, link=link)
    line['id'] = key
    # updated_at and synced_at are not issue dates. A deposit may predate either.
    line['invoiceGeneratedAt'] = ''
    if (str(host._cpf_wedof_invoice_view(link).get('billing_state')).lower() == 'paid'
            and line['invoiceStatus'] not in ('draft', 'cancelled', 'canceled')):
        line.update(invoiceStatus='paid', paymentStatus='paid',
                    qonto_amount_paid_cents=line['qonto_total_amount_cents'])
    return line


def wedof_lines(host, data, wanted):
    if not wanted:
        return []
    sessions = {str(s.get('id')): s for s in data.get('sessions', []) if isinstance(s, dict)}
    lines = []
    for link in data.get('wedof_links', []):
        if not isinstance(link, dict) or not link.get('active'):
            continue
        key = wedof_key(host, link)
        if key not in wanted:
            continue
        session_obj = sessions.get(str(link.get('session_id')))
        trainee = next((t for t in host._session_trainees_list(session_obj or {})
                        if str(t.get('id')) == str(link.get('trainee_id'))), None)
        if session_obj and trainee:
            lines.append(wedof_line(host, session_obj, trainee, link, key))
    return lines


def trainee_view(host, session_obj, trainee, link, lines):
    """Show the same switch on the CPF card even without a saved billing line."""
    view = host._cpf_wedof_invoice_view(link)
    key = wedof_key(host, link) if link and session_obj and trainee else ''
    if not key or any(qid(line) and host.is_cpf_billing_context(line) for line in lines):
        annotate(host, lines)
        return view
    virtual = wedof_line(host, session_obj, trainee, link, key)
    annotate(host, [*lines, virtual])
    if 'chorusId' in virtual:
        view['chorusLine'] = dict(id=key, qontoInvoiceId=qid(virtual), chorusId=virtual['chorusId'])
    return view


def snapshot(host, line):
    """Take only the fields needed here. Do not copy mandates or bank details."""
    state = line.get('invoiceStatus')
    total = line.get('qonto_total_amount_cents') or host.money_value_to_cents(line['amount'])
    trainee = f"{line.get('traineeFirstName', '')} {line.get('traineeLastName', '')}".strip()
    recipient = line.get('companyName') or line.get('clientName') or ''
    if normalized(recipient) == normalized(trainee):
        recipient = ''
    siret = line.get('siret') or ''
    if not siret and line.get('financingType') == 'CPF' and recipient == host.CPF_QONTO_CLIENT_NAME:
        siret = host.CPF_QONTO_CLIENT_TAX_ID
    return dict(
        trainee=trainee, wedof=bool(line.get('cpfWedofReferenceOnly')),
        traineeId=line['traineeId'], sessionId=line['sessionId'], training=line.get('formationName', ''),
        title=host.qonto_invoice_item_label(line), financing=line.get('financingType', ''),
        recipient=recipient, siret=siret,
        street=line.get('clientAddress') if line.get('companyName') else '',
        postcode=line.get('clientZipCode') if line.get('companyName') else '',
        city=line.get('clientCity') if line.get('companyName') else '',
        number=line.get('qontoInvoiceNumber') or '', issued=(line.get('invoiceGeneratedAt') or '')[:10],
        total=total, paid=line.get('qonto_amount_paid_cents') or 0,
        payment=line.get('paymentStatus') or 'unpaid', state=state,
        paidOn=(line.get('paidAt') or '')[:10], synced=line.get('qontoLastSyncedAt') or '',
        canIssue=(not qid(line) and not line.get('fundingConflict') and state == 'not_invoiced' and line.get('financingType') == 'AUTRE'
                  and not host.is_cpf_billing_context(line) and not line.get('registrationCancelled')
                  and not line.get('generationInProgress') and not line.get('directDebitInstallments')),
        vat=str(line.get('vatRate') or 0), warning=line.get('syncWarning') or '',
    )


def current(db, key, *, enabled=True):
    row = db.execute('SELECT * FROM tracking WHERE id=?', (key,)).fetchone()
    if not row or (enabled and not row['enabled']):
        raise Invalid('Suivi introuvable. Actualisez la page.', 404)
    return row


def save(db, row, details, **changes):
    values = dict(details=json.dumps(details, ensure_ascii=False), **changes)
    assignments = ', '.join(f'{key}=?' for key in values)
    result = db.execute(f'UPDATE tracking SET {assignments}, revision=revision+1 WHERE id=? AND revision=?',
                        (*values.values(), row['id'], row['revision']))
    if result.rowcount != 1:
        raise Invalid('Cette facture a été modifiée. Actualisez la page.', 409)


def chorus_status(details):
    """Older records only have a deposit date. Never derive a rejection from payment."""
    if details.get('chorusStatus') in CHORUS_STATUSES:
        return details['chorusStatus'], details.get('statusDate', '')
    deposit = details.get('deposited') or ''
    return ('deposited' if deposit else 'to_deposit'), deposit


def event_snapshot(details):
    status, when = chorus_status(details)
    return dict(status=status, date=when, reference=details.get('reference', ''))


def prior_event(details):
    # The old notes field had no author or timestamp. Do not invent either.
    if details.get('deposited') or details.get('reference') or details.get('notes'):
        return dict(event_snapshot(details), legacy=True, comment=details.get('notes', ''))


def record_event(db, key, revision, before, details, comment):
    """Append in the same transaction as the versioned save. Never copy a bank payload."""
    event = event_snapshot(details)
    payment_changed = (details.get('document') and before.get('document') and
                       any(before.get(k, '') != details.get(k, '') for k in ('paid', 'paidOn', 'payment')))
    if not comment and event == event_snapshot(before) and not payment_changed:
        return
    event.update(statusChanged=chorus_status(before) != chorus_status(details),
                 referenceChanged=event['reference'] != before.get('reference', ''))
    if payment_changed:
        event.update(payment=details['payment'], paid=details['paid'], paidOn=details.get('paidOn', ''))
    event.update(comment=comment, at=now(),
                 author=session.get('admin_username') or session.get('admin_email') or 'Administrateur')
    old = prior_event(before)
    if old and not db.execute('SELECT 1 FROM tracking_events WHERE tracking_id=?', (key,)).fetchone():
        db.execute('INSERT INTO tracking_events VALUES(?,?,?)', (key, 0, json.dumps(old, ensure_ascii=False)))
    db.execute('INSERT INTO tracking_events VALUES(?,?,?)', (key, revision, json.dumps(event, ensure_ascii=False)))


def update_status(row, details, data):
    previous, previous_day = chorus_status(details)
    if 'chorusStatus' in data:
        status = field(data, 'chorusStatus', 20, True)
        if status not in CHORUS_STATUSES:
            raise Invalid('Statut Chorus inconnu.')
        when = day(data, 'statusDate', required=status != 'to_deposit')
        if status == 'to_deposit' and when:
            raise Invalid('Une facture à déposer ne peut pas avoir de date de dépôt.')
    elif 'deposited' in data:
        # A tab using the old checkbox must not silently erase a rejection or redeposit.
        if previous in ('rejected', 'redeposited'):
            raise Invalid('Actualisez la page pour accéder aux nouveaux statuts Chorus.', 409)
        when = day(data, 'deposited')
        status = 'deposited' if when else 'to_deposit'
    else:
        status, when = previous, previous_day
    if when and (status, when) != (previous, previous_day):
        if (not (row['qid'] or details.get('document') or details.get('wedof'))
                or details.get('state') in ('draft', 'pending', 'canceled', 'cancelled', 'void', 'voided')):
            raise Invalid('La facture doit être définitive avant le dépôt.')
        # Correcting the latest date must not move it before the previous step.
        if status != previous:
            details['statusMinDate'] = previous_day if status in ('rejected', 'redeposited') else ''
        if when < details.get('statusMinDate', ''):
            raise Invalid('La date ne peut pas précéder celle du statut Chorus précédent.')
    if not when:
        details.pop('statusMinDate', None)
    # A rejection has its own date. Keep the last actual deposit date for reconciliation.
    deposit = details.get('deposited', '') if status == 'rejected' else when
    if when and deposit and when < deposit:
        raise Invalid('Le rejet ne peut pas précéder le dépôt.')
    if details.get('issued') and any(d and d < details['issued'] for d in (when, deposit)):
        raise Invalid('La date du suivi Chorus ne peut pas précéder la date de facture.')
    details.update(chorusStatus=status, statusDate=when, deposited=deposit)
    if 'reference' in data:
        details['reference'] = field(data, 'reference', 120)


def register_line(host, db, line, enabled):
    invoice = qid(line)
    found = db.execute('''SELECT * FROM tracking WHERE qid=? OR (line_id=? AND qid IS NULL)
                          ORDER BY qid IS NULL LIMIT 1''', (invoice, line['id'])).fetchone()
    if found:
        details = json.loads(found['details'])
        if details.get('state') == 'pending' and not invoice:
            raise Invalid('Vérifiez la création dans Qonto avant de retirer le suivi.', 409)
        if found['enabled'] != enabled or (invoice and (not found['qid'] or not found['line_id'])):
            if invoice and not found['qid']:
                details.update(snapshot(host, line))
            save(db, found, details, enabled=int(enabled), qid=invoice or None, line_id=line['id'])
        return found['id']
    if not enabled:
        return ''
    number = line.get('qontoInvoiceNumber')
    if number and db.execute('SELECT id FROM documents WHERE number=?', (number,)).fetchone():
        raise Invalid('Ce numéro est déjà suivi comme PDF importé dans CHORUS.', 409)
    key = uuid4().hex
    db.execute('INSERT INTO tracking(id,line_id,qid,details,created) VALUES(?,?,?,?,?)',
               (key, line['id'], invoice or None, json.dumps(snapshot(host, line)), now()))
    return key


def transfer_selection(host, data, person, source, target):
    """Only on a new, successful transfer. Return True when manual review is needed."""
    if not available(host) or not (Path(host.PERSIST_DIR) / 'chorus.sqlite3').is_file():
        return False

    candidates = {}
    for line in host._billing_lines_for_trainee_session(data, person, target):
        if (qid(line) or line.get('invoiceStatus') != 'not_invoiced'
                or line.get('registrationCancelled') or line.get('generationInProgress')
                or line.get('fundingConflict') or host.is_cpf_billing_context(line)):
            continue
        base = host._billing_line_id(source, person, line['financingType'], line['financingRef'])
        prior = billing_invoice_parts.line_id(base, line.get('invoicePartIndex') or 1)
        candidates.setdefault(prior, []).append(line)

    needs_review = False
    with database(host) as db:
        db.execute('BEGIN IMMEDIATE')
        rows = db.execute("""SELECT * FROM tracking WHERE enabled=1 AND qid IS NULL
                             AND line_id IS NOT NULL""").fetchall()
        for row in rows:
            details = json.loads(row['details'])
            if details.get('sessionId') != source or details.get('traineeId') != person:
                continue
            matches = candidates.get(row['line_id'], [])
            if (len(matches) != 1 or row['fingerprint'] or details.get('state') != 'not_invoiced'
                    or any(details.get(k) for k in ('assignment', 'deposited', 'document', 'number',
                                                     'issued', 'paid', 'wedof', 'reference'))):
                needs_review = True
                continue
            line = matches[0]
            updated = snapshot(host, line)
            if (details.get('total') != updated['total'] or details.get('financing') != updated['financing']
                    or db.execute('SELECT 1 FROM tracking WHERE line_id=?', (line['id'],)).fetchone()):
                needs_review = True
                continue
            # Keep the same tracking id, notes and explicit recipient routing.
            details.setdefault('transfers', []).append(dict(at=now(), previousLineId=row['line_id'],
                                                           fromSessionId=source, toSessionId=target))
            details.update(updated)
            save(db, row, details, line_id=line['id'])
    return needs_review


def annotate(host, lines):
    """Expose just checkbox state in the authenticated trainee view."""
    if not lines or not available(host):
        return
    try:
        with database(host) as db:
            keys = {row['qid'] or row['line_id']: row['id'] for row in
                    db.execute('SELECT id,qid,line_id FROM tracking WHERE enabled=1 AND line_id IS NOT NULL')}
    except sqlite3.Error:
        host.app.logger.exception('CHORUS indisponible sur la fiche stagiaire')
        return
    for line in lines:
        if qid(line) or line.get('cpfWedofReferenceOnly') or not host.is_cpf_billing_context(line):
            line['chorusId'] = keys.get(qid(line)) or keys.get(line['id'], '')


def listing(host, db):
    rows = db.execute('SELECT * FROM tracking WHERE enabled=1 ORDER BY created DESC').fetchall()
    linked = any(r['line_id'] for r in rows)
    data = host.load_data() if linked else {}
    wanted = {r['line_id'] for r in rows if (r['line_id'] or '').startswith('wedof-')}
    lines = wedof_lines(host, data, wanted)
    if any(r['line_id'] and (r['line_id'] not in wanted or r['qid']) for r in rows):
        lines.extend(host._billing_lines(data))
    by_id = {line['id']: line for line in lines}
    by_invoice = {qid(line): line for line in lines if qid(line)}
    ids = {row['qid'] for row in rows if row['qid']}
    result = []
    for row in rows:
        details = json.loads(row['details'])
        line = by_invoice.get(row['qid']) if row['qid'] else by_id.get(row['line_id'])
        # Keep an uncertain receipt visible even when the source line is still empty.
        pending = details.get('state') == 'pending' and (not line or not qid(line))
        linked = row['line_id'] and not details.get('document') and not pending
        if linked and line:
            live = snapshot(host, line)
            # A manual Qonto refresh is more precise than an undated WEDOF snapshot.
            if live['wedof'] and details.get('synced') and row['qid']:
                for name in ('payment', 'paid', 'paidOn', 'state', 'synced', 'issued', 'total'):
                    live[name] = details[name]
            if not live['recipient']:
                live['recipient'] = details.get('recipient', '')
            if not live['siret']:
                live['siret'] = details.get('siret', '')
            if not row['qid'] and qid(line):
                # Bind a pre-selected line once. A later reset or reissue must
                # never inherit the deposit date of a different invoice.
                if qid(line) in ids:
                    continue
                details.update(live)
                save(db, row, details, qid=qid(line))
                row = current(db, row['id'])
                ids.add(row['qid'])
            elif row['qid'] and details.get('state') == 'draft' and live['state'] != 'draft':
                details.update(live)
                save(db, row, details)
                row = current(db, row['id'])
            details.update(live)
        elif linked:
            details.update(canIssue=False, warning='Ligne d’origine indisponible. Vérifiez le dossier.')
        # Explicit CHORUS routing is independent from the invoice billing address.
        details = routed_details(details)
        details.pop('routing', None)
        details.pop('clientId', None)
        details['chorusStatus'], details['statusDate'] = chorus_status(details)
        result.append(dict(details, id=row['id'], revision=row['revision'], lineId=row['line_id'],
                           qontoId=row['qid'], created=row['created']))
    return result


def uploaded_pdf():
    if request.content_length and request.content_length > MAX_PDF + 65536:
        raise Invalid('Le PDF dépasse 10 Mo.', 413)
    file = request.files.get('pdf')
    if not file or not (file.filename or '').lower().endswith('.pdf'):
        raise Invalid('Sélectionnez une facture au format PDF.')
    content = file.read(MAX_PDF + 1)
    if len(content) > MAX_PDF:
        raise Invalid('Le PDF dépasse 10 Mo.', 413)
    if not content.startswith(b'%PDF-'):
        raise Invalid('Sélectionnez un fichier PDF valide.')
    name = chorus_pdf.clean(file.filename.replace(chr(92), '/').rsplit('/', 1)[-1])[:180]
    return content, name, sha256(content).hexdigest()


def preview_signer(host):
    return URLSafeTimedSerializer(host.app.secret_key, salt='chorus-preview-v1')


def extract(host, content, filename, digest):
    import pymupdf
    try:
        with pymupdf.open(stream=content, filetype='pdf') as doc:
            if doc.is_encrypted or not 1 <= doc.page_count <= 200:
                raise Invalid('Le PDF doit être lisible sans mot de passe et contenir de 1 à 200 pages.')
    except (RuntimeError, ValueError):
        raise Invalid('Ce PDF est endommagé ou illisible.') from None
    try:
        fields, method, printed = chorus_pdf.recognize(content, filename)
    except Exception:
        host.app.logger.warning('Lecture locale de la facture CHORUS indisponible')
        fields, method, printed = {}, 'PDF', False
    bank = {}
    try:
        suggestion, invoice = chorus_pdf.qonto_match(host, fields, filename)
        if invoice:
            # A filename can suggest fields. Only corroborating printed values
            # may establish a live payment link.
            match = (printed and fields.get('amount') == suggestion['amount']
                     and fields.get('issued') == suggestion['issued'])
            fields = {**suggestion, **fields, 'number':suggestion['number']}
            method += ' + Qonto'
            if match:
                provider = provider_details(host, invoice, {'total':cents(fields), 'issued':fields['issued']})
                bank = {k:provider[k] for k in ('number','issued','total','state','payment','paid','paidOn','synced')}
                bank['qid'] = invoice['id']
    except Exception:
        host.app.logger.warning('Rapprochement Qonto indisponible pour le PDF CHORUS')
    if fields.get('issued', '') > datetime.now(PARIS).date().isoformat():
        fields.pop('issued', None)
        bank = {}
    proof = preview_signer(host).dumps([digest, bank])
    return dict(fields=fields, method=method, proof=proof, linked=bool(bank))


def document_key(number, key):
    # A missing reference must not collide with another unrecognised invoice.
    return number or '#document-' + key


def import_pdf(host, db):
    content, filename, digest = uploaded_pdf()
    plain_pdf(content)
    form = request.form
    if form.get('id'):
        row = current(db, field(form, 'id', 36))
        existing = json.loads(row['details'])
        if existing.get('wedof'):
            # Attaching a copy is independent of payment and deposit tracking.
            lines = wedof_lines(host, host.load_data(), {row['line_id']})
            if (not lines or row['qid'] or qid(lines[0]) or not existing.get('number')
                    or existing.get('pdfAttached') or existing.get('state') == 'draft'):
                raise Invalid('Cette facture a changé. Actualisez le suivi.', 409)
            db.execute('INSERT INTO documents(id,digest,number,original) VALUES(?,?,?,?)',
                       (row['id'], digest, existing['number'], content))
            save(db, row, dict(existing, pdfAttached=True))
            return row['id']
    bank = {}
    if form.get('proof'):
        try:
            expected, bank = preview_signer(host).loads(form['proof'], max_age=3600)
        except BadSignature:
            raise Invalid('Sélectionnez à nouveau la facture pour actualiser la lecture.', 409) from None
        if expected != digest:
            raise Invalid('Le document a changé. Sélectionnez à nouveau le PDF.', 409)
    elif not any(form.get(k) for k in ('number', 'issued', 'amount')):
        preview = extract(host, content, filename, digest)
        form = {**preview['fields'], **{k:v for k,v in form.items() if v}}
        _, bank = preview_signer(host).loads(preview['proof'])
    number = field(form, 'number', 100)
    total = cents(form) if field(form, 'amount', 16) else None
    details = dict(**destination(form), number=number, issued=day(form, 'issued'),
                   title=field(form, 'title', 250), total=total, state='imported', sourceFile=filename,
                   document=True, paid=0, payment='unpaid' if total else 'control', notes=field(form, 'notes', 3000))
    key = field(form, 'id', 36) or uuid4().hex
    invoice = None
    if bank and all(details[k] == bank[k] for k in ('number','issued','total')):
        invoice = bank.pop('qid')
        details.update(bank)
    before = {}
    revision = 1
    if form.get('id'):
        row = current(db, key)
        line = host._find_billing_line(host.load_data(), row['line_id'])
        if (row['qid'] or not line or qid(line) or line['invoiceStatus'] != 'external_generated'
                or json.loads(row['details']).get('document')):
            raise Invalid('Seule une facture marquée « Générée ailleurs » peut recevoir ce PDF.', 409)
        before = json.loads(row['details'])
        revision = row['revision'] + 1
        details = {**before, **details}
        if not details['notes']:
            details['notes'] = before.get('notes', '')
        details.pop('routing', None)
        save(db, row, details, qid=invoice)
    else:
        db.execute('INSERT INTO tracking(id,details,created,qid) VALUES(?,?,?,?)',
                   (key, json.dumps(details), now(), invoice))
    if number and db.execute("""SELECT id FROM tracking WHERE id<>? AND enabled=1
                     AND json_extract(details,'$.number')=? COLLATE NOCASE""", (key, number)).fetchone():
        raise Invalid('Ce numéro de facture existe déjà dans CHORUS.', 409)
    db.execute('INSERT INTO documents(id,digest,number,original) VALUES(?,?,?,?)',
               (key, digest, document_key(number, key), content))
    if details['notes'] and details['notes'] != before.get('notes'):
        record_event(db, key, revision, before, details, details['notes'])
    remember_recipients(db, [details])
    return key


def trainee_options(host, *, query='', session_id='', trainee_id=''):
    """Use the same visibility rules as the admin search, without contact details or portal links."""
    words = list(filter(bool, map(normalized, query.split())))
    if not trainee_id and sum(map(len, words)) < 2:
        return []
    results = []
    for course in host._admin_searchable_sessions():
        sid = str(course.get('id') or '')
        if not sid or (session_id and sid != session_id):
            continue
        for person in host._session_trainees_list(course):
            if not isinstance(person, dict):
                continue
            tid = str(person.get('id') or '')
            if not tid or (trainee_id and tid != trainee_id):
                continue
            name = ' '.join((person.get('first_name') or '', person.get('last_name') or '')).strip()
            if not name:
                continue
            key = normalized(name) + ' ' + normalized(tid)
            if not all(word in key for word in words):
                continue
            training = host._session_get(course, 'name') or host._session_get(course, 'training_type') or ''
            period = host._quick_summary_period(host._session_get(course, 'date_start'),
                                                host._session_get(course, 'date_end'))
            results.append(dict(trainee=name, sessionId=sid, traineeId=tid, training=training,
                                period=period, archived=bool(course.get('archived')),
                                cancelled=host._trainee_registration_is_cancelled(person)))
    results.sort(key=lambda t: (t['cancelled'], t['archived'], normalized(t['trainee'])))
    return results[:20]


def assign_trainee(host, details, choice):
    # Keep manual attribution separate from the source financing line, including on Qonto sync.
    if choice is None:
        details.pop('assignment', None)
        return
    if not isinstance(choice, dict):
        raise Invalid('Sélectionnez une fiche ou saisissez un nom.')
    sid, tid = field(choice, 'sessionId', 100), field(choice, 'traineeId', 100)
    if sid or tid:
        if not sid or not tid:
            raise Invalid('Sélectionnez une fiche stagiaire complète.')
        found = trainee_options(host, session_id=sid, trainee_id=tid)
        if len(found) != 1:
            raise Invalid('Cette fiche est introuvable. Relancez la recherche.', 404)
        details['assignment'] = found[0]
    else:
        name = ' '.join(field(choice, 'trainee', 160, True).split())
        details['assignment'] = dict(trainee=name)


def edit(host, db, row, data):
    if data.get('revision') != row['revision']:
        raise Invalid('Le suivi a changé. Actualisez la page avant de recommencer.', 409)
    details = json.loads(row['details'])
    before = details.copy()
    comment = ''
    if details.get('state') == 'pending':
        raise Invalid('Vérifiez la création dans Qonto avant de modifier le suivi.', 409)
    if data.get('section') == 'trainee':
        if 'assignment' not in data:
            raise Invalid('Indiquez le stagiaire de cette facture.')
        assign_trainee(host, details, data['assignment'])
    elif data.get('section') == 'recipient':
        details['routing'] = destination(data)
    elif data.get('section') == 'comment':
        comment = field(data, 'comment', 3000, True)
    elif data.get('section') == 'tracking':
        if 'assignment' in data:
            assign_trainee(host, details, data['assignment'])
        manual = details.get('document') and not row['qid']
        if manual and 'number' in data:
            number = field(data, 'number', 100, bool(details.get('number')))
            if number and db.execute('''SELECT id FROM tracking WHERE id<>? AND enabled=1
                             AND json_extract(details,'$.number')=? COLLATE NOCASE''', (row['id'],number)).fetchone():
                raise Invalid('Ce numéro est déjà suivi dans CHORUS.', 409)
            db.execute('UPDATE documents SET number=? WHERE id=?', (document_key(number, row['id']), row['id']))
            total = cents(data) if details.get('total') or field(data,'amount',16) else None
            details.update(number=number, issued=day(data, 'issued', required=bool(details.get('issued'))),
                           total=total, title=field(data, 'title', 250))
        update_status(row, details, data)
        comment = field(data, 'comment', 3000)
        if 'comment' not in data and 'notes' in data:
            old_note = field(data, 'notes', 3000)
            if old_note != before.get('notes'):
                comment = old_note
        if manual and ('paid' in data or 'number' in data):
            paid = cents(data, 'paid', True)
            if paid > (details['total'] or 0):
                raise Invalid('Le règlement dépasse le montant de la facture.')
            details.update(paid=paid, paidOn=day(data, 'paidOn') if paid else '',
                           payment='control' if not details['total'] else 'paid' if paid == details['total'] else 'partially_paid' if paid else 'unpaid')
    else:
        raise Invalid('Modification inconnue.')
    if comment:
        details['notes'] = comment  # Last comment preview for the table and older clients.
    save(db, row, details)
    if data['section'] == 'recipient':
        remember_recipients(db, [routed_details(details)])
    if data['section'] in ('tracking', 'comment'):
        record_event(db, row['id'], row['revision'] + 1, before, details, comment)


def provider_details(host, invoice, details):
    paid = host.normalize_qonto_invoice_payment_data(invoice, {'qonto_total_amount_cents': details['total']})
    state = paid['qonto_status']
    if not invoice.get('id') or not invoice.get('status') or not paid['qonto_total_amount_cents']:
        raise Invalid('Réponse incomplète de Qonto. Vérifiez la facture avant toute nouvelle création.', 502)
    details.update(number=host._qonto_invoice_number(invoice) or details.get('number', ''),
                   issued=invoice.get('issue_date') or details['issued'],
                   total=paid['qonto_total_amount_cents'], paid=paid['qonto_amount_paid_cents'],
                   payment=paid['qonto_payment_status'], state=state,
                   paidOn=(paid['qonto_paid_at'] or '')[:10], synced=now(), warning='')
    client = invoice.get('client') or {}
    if isinstance(client, dict) and client.get('kind') != 'individual':
        if not details.get('recipient'):
            details['recipient'] = client.get('name') or ''
        # A nine-digit SIREN cannot identify the receiving establishment.
        siret = re.sub(r'[\s.\-]', '', str(client.get('tax_identification_number') or ''))
        if (not details.get('siret') and re.fullmatch(r'[0-9]{14}', siret)
                and normalized(details['recipient']) == normalized(client.get('name') or '')):
            details['siret'] = siret
    if not details.get('commitment'):
        details['commitment'] = invoice.get('purchase_order') or ''
    return details


def qonto_terms(data):
    issued = day(data, 'issued', required=True)
    due = day(data, 'due', future=True, required=True)
    vat = field(data, 'vat', 8, True)
    if due < issued:
        raise Invalid('L’échéance doit être postérieure ou égale à la date de facture.')
    if vat not in {'0', '2.1', '5.5', '10', '20'}:
        raise Invalid('Taux de TVA invalide.')
    return dict(**destination(data, True), title=field(data, 'title', 250, True),
                issued=issued, due=due, total=cents(data), vat=vat,
                street=field(data, 'street', 160, True), postcode=field(data, 'postcode', 12, True),
                city=field(data, 'city', 100, True), description=field(data, 'description', 1200))


def invoice_body(host, terms, client_id, iban, line):
    item = host._qonto_invoice_item_text(terms['title'], line.get('formationName') or 'Prestation de formation')
    # Retain short, explicit titles. Preserve longer ones in the description.
    item['description'] = '\n'.join(filter(None, (
        terms['title'] if item['title'] != terms['title'] else '', terms['description'],
        f"Service destinataire : {terms['service']}" if terms['service'] else '',
        f"SIRET destinataire : {terms['siret']}")))
    item.update(quantity='1', unit_price={'currency': 'EUR', 'value': billing_invoice_parts.unit_price(
        terms['total'], terms['vat'])}, vat_rate=host.format_qonto_vat_rate(terms['vat']))
    if terms['vat'] == '0':
        item['vat_exemption_reason'] = 'S261'
    body = dict(status='unpaid', currency='EUR', client_id=client_id, payment_methods={'iban': iban},
                issue_date=terms['issued'], due_date=terms['due'], items=[item])
    if terms['commitment']:
        body['purchase_order'] = terms['commitment']
    if line:
        body.update(performance_start_date=line['dateStart'], performance_end_date=line['dateEnd'])
    return body


def record_linked_invoice(host, data, line, details, invoice):
    """Reuse the existing billing and payment projection, never the debit workflow."""
    line.update(qontoInvoiceId=invoice['id'], qontoInvoiceNumber=details['number'],
                qontoClientId=details['clientId'], qontoCustomerId=details['clientId'],
                clientName=details['recipient'], companyName=details['recipient'], siret=details['siret'],
                clientAddress=details['street'], clientCity=details['city'], clientZipCode=details['postcode'],
                invoiceGeneratedAt=details['issued'], finalizedAt=now(), generationInProgress=False, syncWarning='')
    host._apply_qonto_invoice_payment_to_billing_line(line, invoice)
    host._billing_log(line, 'Facture Qonto créée pour CHORUS', 'success', details['number'], invoice['id'])
    host._save_billing_line(data, line)
    host.save_data(data)


def issue(host, db, payload):
    """Reserve the operation durably before calling Qonto. A lost response must
    be verified, never retried as a second invoice."""
    terms = qonto_terms(payload)
    linked_id = field(payload, 'id', 36)
    target = current(db, linked_id) if linked_id else None
    if target and (not target['line_id'] or target['qid'] or target['fingerprint']):
        raise Invalid('Cette ligne possède déjà une facture ou une création en cours.', 409)
    key = linked_id or field(payload, 'requestId', 32, True)
    if not re.fullmatch('[0-9a-f]{32}', key):
        raise Invalid('Identifiant de création invalide.')
    fingerprint = sha256(json.dumps([linked_id, terms], sort_keys=True).encode()).hexdigest()
    lock = target['line_id'] if target else 'chorus_' + fingerprint
    with billing_debit_scheduling.exclusive_operation(host.PERSIST_DIR, lock):
        prior = db.execute('SELECT * FROM tracking WHERE fingerprint=?', (fingerprint,)).fetchone()
        if prior:
            if prior['qid']:
                if prior['id'] == key:
                    return prior['id']
                raise Invalid('Une facture identique a déjà été créée. Consultez le suivi CHORUS.', 409)
            raise Invalid('Création déjà demandée. Vérifiez la facture dans Qonto.', 409)
        if not target and db.execute('SELECT id FROM tracking WHERE id=?', (key,)).fetchone():
            raise Invalid('Cette demande a déjà été traitée.', 409)
        line, data = {}, {}
        if target:
            data = host.load_data()
            line = host._find_billing_line(data, target['line_id'])
            if not line or not snapshot(host, line)['canIssue']:
                raise Invalid('Cette ligne n’est plus disponible pour la facturation. Vérifiez la fiche.', 409)
            if (terms['total'] != host.money_value_to_cents(line['amount'])
                    or Decimal(terms['vat']) != Decimal(str(line['vatRate']))):
                raise Invalid('Le montant ou la TVA du dossier a changé. Actualisez la page.', 409)
        iban = host.get_qonto_invoice_iban()
        client = company_client(host, {**terms, 'tax': terms['siret']}, terms['recipient'])
        if not client.get('id'):
            raise Invalid('Aucun client Qonto identifié.')
        if client.get('name') and normalized(client['name']) != normalized(terms['recipient']):
            raise Invalid(f"Ce SIRET correspond à « {client['name']} » dans Qonto. Vérifiez le destinataire et reprenez le nom de sa fiche.")
        address = client.get('billing_address') or {}
        actual = [address.get('street_address') or client.get('address'),
                  address.get('zip_code') or client.get('zip_code'), address.get('city') or client.get('city')]
        entered = [terms['street'], terms['postcode'], terms['city']]
        if all(actual) and list(map(normalized, actual)) != list(map(normalized, entered)):
            raise Invalid(f"Adresse différente dans Qonto. Vérifiez la fiche client et reprenez son adresse « {', '.join(actual)} » avant de créer la facture.")
        body = invoice_body(host, terms, client['id'], iban, line)
        old = json.loads(target['details']) if target else {}
        details = dict(old, **terms, state='pending', clientId=client['id'], payment='control', paid=0,
                       canIssue=False, warning='Création à vérifier dans Qonto avant toute nouvelle demande.')
        details['routing'] = destination(payload, True)
        with db:
            if target:
                save(db, target, details, fingerprint=fingerprint)
            else:
                db.execute('INSERT INTO tracking(id,details,fingerprint,created) VALUES(?,?,?,?)',
                           (key, json.dumps(details), fingerprint, now()))
        reserved = current(db, key)
        if line:
            line['generationInProgress'] = True
            host._save_billing_line(data, line)
            host.save_data(data)
        try:
            response = host._qonto_request('POST', '/v2/client_invoices', body, idempotency_key='chorus-' + key)
        except host.QontoApiError as exc:
            if exc.status_code in {400, 401, 403, 404, 422, 429}:
                with db:
                    if target:
                        save(db, reserved, old, fingerprint=None)
                    else:
                        db.execute('DELETE FROM tracking WHERE id=? AND qid IS NULL', (key,))
                if line:
                    line['generationInProgress'] = False
                    host._save_billing_line(data, line)
                    host.save_data(data)
                raise
            raise Invalid(details['warning'], 502) from None
        except RuntimeError:
            raise Invalid(details['warning'], 502) from None
        invoice = host._qonto_invoice_payload(response)
        provider_details(host, invoice, details)
        with db:
            save(db, reserved, details, qid=invoice['id'])
        if line:
            record_linked_invoice(host, data, line, details, invoice)
        return key


def sync(host, db, row, payload):
    details = json.loads(row['details'])
    if row['qid']:
        invoice = host._qonto_invoice_payload(host.get_qonto_invoice(row['qid']))
        if invoice.get('id') != row['qid']:
            raise Invalid('La facture reçue ne correspond pas au suivi.', 409)
    elif details.get('state') == 'pending':
        # The operator supplies the invoice number after checking the bank.
        found = host.find_qonto_invoice_by_number(field(payload, 'number', 100, True))
        if not found or not found.get('id'):
            raise Invalid('Numéro introuvable dans Qonto.', 404)
        invoice = host._qonto_invoice_payload(host.get_qonto_invoice(found['id']))
        if (invoice.get('id') != found['id'] or invoice.get('status') not in ('unpaid','paid','overdue')
                or host._qonto_invoice_number(invoice).casefold() != payload['number'].strip().casefold()
                or (invoice.get('client_id') or (invoice.get('client') or {}).get('id')) != details['clientId']
                or host._qonto_invoice_total_cents_for_discovery(invoice) != details['total']
                or invoice.get('issue_date') != details['issued']
                or (invoice.get('purchase_order') or '') != details['commitment']):
            raise Invalid('Le client, le montant, la date ou l’engagement ne correspondent pas.', 409)
    else:
        raise Invalid('Cette facture n’est pas liée à Qonto.')
    if not row['qid']:
        if db.execute('SELECT id FROM tracking WHERE qid=?', (invoice['id'],)).fetchone():
            raise Invalid('Cette facture est déjà liée à un autre suivi.', 409)
        if any(qid(item) == invoice['id'] and item.get('id') != row['line_id']
               for item in host._billing_existing_map(host.load_data()).values()):
            raise Invalid('Cette facture est déjà rattachée à un autre financement.', 409)
    provider_details(host, invoice, details)
    if row['line_id']:
        with billing_debit_scheduling.exclusive_operation(host.PERSIST_DIR, row['line_id']):
            data = host.load_data()
            line = host._find_billing_line(data, row['line_id'])
            if line and qid(line) == invoice['id']:
                host._apply_qonto_invoice_payment_to_billing_line(line, invoice)
                line['qontoInvoiceNumber'] = details['number']
                line['syncWarning'] = ''
                host._save_billing_line(data, line)
                host.save_data(data)
            elif line and not qid(line) and line.get('generationInProgress') and details.get('clientId'):
                record_linked_invoice(host, data, line, details, invoice)
    save(db, row, details, qid=invoice['id'])


def download(host, db, row):
    details = json.loads(row['details'])
    if row['qid'] and details.get('state') != 'draft' and not details.get('document'):
        content, _ = host.fetch_qonto_client_invoice_pdf(row['qid'])
    else:
        doc = db.execute('SELECT original FROM documents WHERE id=?', (row['id'],)).fetchone()
        if not doc:
            raise Invalid('Aucun PDF définitif disponible pour cette ligne.', 409)
        content = doc['original']
    filename = secure_filename('Facture_' + (details.get('number') or row['id'])) + '.pdf'
    result = send_file(BytesIO(plain_pdf(content)), mimetype='application/pdf', as_attachment=True,
                       download_name=filename, max_age=0)
    result.headers['X-Content-Type-Options'] = 'nosniff'
    return result


def register(host):
    app = host.app

    def protected(handler):
        @wraps(handler)
        @host.admin_login_required
        def wrapper(*args, **kwargs):
            if not available(host):
                abort(403)
            if request.method == 'POST':
                # Require a same-origin custom header, including for multipart forms.
                if (session.get('admin_role') == 'viewer' or request.headers.get('X-Chorus') != '1'
                        or request.headers.get('Sec-Fetch-Site', 'same-origin') != 'same-origin'):
                    abort(403)
            try:
                with database(host) as db:
                    return handler(db, *args, **kwargs)
            except Invalid as exc:
                return jsonify(ok=False, error=str(exc)), exc.status
            except host.QontoPdfUnavailableError as exc:
                return jsonify(ok=False, error=str(exc)), exc.status_code
            except (host.QontoConfigurationError, host.QontoApiError, RuntimeError) as exc:
                return jsonify(ok=False, error=host.format_qonto_error_for_front(exc)), 502
            except ValueError as exc:
                return jsonify(ok=False, error=str(exc)), 400
            except sqlite3.IntegrityError:
                return jsonify(ok=False, error='Cette facture ou ce PDF figure déjà dans CHORUS.'), 409
            except sqlite3.Error:
                app.logger.exception('Erreur de stockage CHORUS')
                return jsonify(ok=False, error='Le suivi est indisponible. Vérifiez Qonto avant de réessayer.'), 503
        return wrapper

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise Invalid('Requête invalide.')
        return data

    @app.get(BASE)
    @protected
    def chorus_index(db):
        today = datetime.now(PARIS).date()
        rows = listing(host, db)
        if session.get('admin_role') != 'viewer':
            remember_recipients(db, rows)
        response = jsonify(ok=True, rows=rows, portal=portal_sync.view(host, db, rows),
                           recipients=directory(db), today=today.isoformat(),
                           due=(today + timedelta(days=30)).isoformat())
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get(BASE + '/portal/status')
    @protected
    def chorus_portal_status(db):
        state = portal_sync.control(db)
        response = jsonify(ok=True, busy=bool(state['job'] or state['requested']))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.post(BASE + '/portal/command')
    @protected
    def chorus_connection(db):
        if not portal_sync.can_manage(host):
            abort(403)
        if not request.content_length or request.content_length > 8192:
            abort(400)
        portal_sync.command(host, db, body())
        return jsonify(ok=True, portalAction=True)

    @app.post(BASE + '/portal/initial')
    @protected
    def chorus_initial(db):
        if not portal_sync.can_manage(host):
            abort(403)
        if not request.content_length or request.content_length > chorus_portal.MAX_BYTES + 16384:
            abort(413)
        file = request.files.get('export')
        if not file:
            raise Invalid('Sélectionnez le fichier CSV de Chorus Pro.')
        try:
            batch = chorus_portal.parse_export(file.read(chorus_portal.MAX_BYTES + 1))
            db.execute('BEGIN IMMEDIATE')
            state = portal_sync.control(db)
            if state['success'] or state['sealed']:
                raise Invalid('Le suivi du portail a déjà été initialisé.', 409)
            chorus_portal.publish(db, batch, now(), 'initial')
        except chorus_portal.Incomplete:
            raise Invalid('Vérifiez le fichier CSV des factures émises et le fournisseur sélectionné.') from None
        return jsonify(ok=True, portalAction=True)

    @app.get(BASE + '/portal/history/<key>')
    @protected
    def chorus_portal_history(db, key):
        if not portal_sync.can_manage(host):
            abort(403)
        response = jsonify(ok=True, items=chorus_portal.history(db, key))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.post(BASE + '/recipients')
    @protected
    def chorus_save_recipient(db):
        data = body()
        profile = recipient_profile(data)
        key = field(data, 'id', 32)
        db.execute('BEGIN IMMEDIATE')
        existing = None
        if key:
            existing = db.execute('SELECT * FROM recipients WHERE id=?', (key,)).fetchone()
            if not existing or existing['revision'] != data.get('revision'):
                raise Invalid('Cette fiche a changé. Actualisez le répertoire avant de recommencer.', 409)
        return jsonify(ok=True, recipientId=store_recipient(db, profile, existing))

    @app.get(BASE + '/<key>/history')
    @protected
    def chorus_history(db, key):
        row = current(db, key)
        items = [json.loads(e['event']) for e in db.execute(
            'SELECT event FROM tracking_events WHERE tracking_id=? AND revision<=? ORDER BY revision DESC',
            (key, row['revision']))]
        if not items:
            legacy = prior_event(json.loads(row['details']))
            if legacy:
                items.append(legacy)
        response = jsonify(ok=True, items=items, revision=row['revision'])
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.post(BASE + '/link')
    @protected
    def chorus_link(db):
        data = body()
        key = field(data, 'lineId', 80, True)
        if key.startswith('wedof-'):
            line = next(iter(wedof_lines(host, host.load_data(), {key})), None)
        else:
            line = host._find_billing_line(host.load_data(), key)
        if not line or (not qid(line) and not line.get('cpfWedofReferenceOnly') and host.is_cpf_billing_context(line)):
            raise Invalid('Ligne de facturation introuvable.', 404)
        if type(data.get('enabled')) is not bool or data.get('qontoId', '') != qid(line):
            raise Invalid('La facture de cette ligne a changé. Actualisez la fiche.', 409)
        db.execute('BEGIN IMMEDIATE')
        key = register_line(host, db, line, data['enabled'])
        return jsonify(ok=True, id=key if data['enabled'] else '')

    @app.post(BASE + '/extract')
    @protected
    def chorus_extract(db):
        result = jsonify(ok=True, **extract(host, *uploaded_pdf()))
        result.headers['Cache-Control'] = 'private, no-store'
        return result

    @app.post(BASE + '/import')
    @protected
    def chorus_import(db):
        return jsonify(ok=True, id=import_pdf(host, db))

    @app.post(BASE + '/qonto')
    @protected
    def chorus_qonto_create(db):
        return jsonify(ok=True, id=issue(host, db, body()))

    @app.post(BASE + '/trainees')
    @protected
    def chorus_trainees(db):
        response = jsonify(ok=True, items=trainee_options(host, query=field(body(), 'query', 160)))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.post(BASE + '/<key>')
    @protected
    def chorus_edit(db, key):
        edit(host, db, current(db, key), body())
        return jsonify(ok=True)

    @app.post(BASE + '/<key>/sync')
    @protected
    def chorus_sync(db, key):
        sync(host, db, current(db, key), body())
        return jsonify(ok=True)

    @app.get(BASE + '/<key>/pdf')
    @protected
    def chorus_pdf(db, key):
        return download(host, db, current(db, key))
