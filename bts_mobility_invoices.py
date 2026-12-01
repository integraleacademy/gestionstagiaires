"""Issue and retrieve the one London mobility invoice attached to a BTS dossier."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import fcntl
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import unicodedata
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import abort, jsonify, request, send_file
from werkzeug.utils import secure_filename


SCOPE = b'bts:london-mobility-invoices:v1'
TITLE = 'Frais de mobilité internationale'
LABELS = {'first_name': 'Prénom de l’apprenti', 'last_name': 'Nom de l’apprenti',
          'deca': 'Numéro DECA', 'dossier': 'Numéro de dossier OPCO', 'payer': 'OPCO destinataire'}
ADDRESS = {'street': 'street_address', 'postcode': 'zip_code', 'city': 'city'}


class InputNeeded(ValueError):
    def __init__(self, message, fields=()):
        super().__init__(message)
        self.fields = list(fields)


def invoice_terms(data):
    result = {}
    for key, label in LABELS.items():
        value = data.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 160 or not value.strip().isprintable():
            raise InputNeeded(f'Complétez le champ « {label} ».', [key])
        result[key] = value.strip()
    amount = str(data.get('amount') or '').strip().replace(',', '.')
    if not re.fullmatch(r'[0-9]{1,9}(?:\.[0-9]{1,2})?', amount) or Decimal(amount) <= 0:
        raise InputNeeded('Saisissez un montant positif avec deux décimales au maximum.', ['amount'])
    return dict(result, amount=format(Decimal(amount), '.2f'))


def normalized(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', str(value)).casefold() if c.isalnum())


def company_client(host, data, name):
    """Use a unique company identity; collect missing billing data on the BTS form."""
    tax = re.sub(r'[\s.\-]', '', str(data.get('tax') or ''))
    if tax and not re.fullmatch(r'(?:[0-9]{9}|[0-9]{14})', tax):
        raise InputNeeded('Le SIREN compte 9 chiffres, le SIRET en compte 14.', ['tax'])
    tax = tax[:9]
    def find(key, value):
        response = host._qonto_request('GET', '/v2/clients', params={f'filter[{key}]': value, 'per_page': 100})
        matches = [c for c in response['clients'] if (c.get('kind') or c.get('type')) in ('company', 'freelancer')
                   and (host.normalize_french_company_tax_id(c.get(key)) == tax if key == 'tax_identification_number'
                        else normalized(c.get('name', '')) == normalized(name))]
        if len(matches) > 1 or (response.get('meta') or {}).get('next_page'):
            raise InputNeeded('Plusieurs fiches Qonto correspondent. Précisez le SIREN du destinataire.' if not tax
                              else 'Plusieurs fiches Qonto correspondent. Vérifiez le destinataire dans Qonto.',
                              [] if tax else ['tax'])
        return matches[0] if matches else {}

    existing = find('tax_identification_number', tax) if tax else {}
    if not existing:
        existing = find('name', name)
    stored_tax = host.normalize_french_company_tax_id(existing.get('tax_identification_number') or existing.get('tin_number'))
    if stored_tax and tax and stored_tax != tax:
        raise InputNeeded('Le SIREN saisi et celui de la fiche Qonto diffèrent. Vérifiez le destinataire.', ['tax'])
    if not (stored_tax or tax):
        raise InputNeeded('Indiquez le SIREN ou le SIRET de l’OPCO pour identifier sa fiche de facturation.', ['tax'])
    if existing and stored_tax and host.qonto_client_has_complete_billing_address(existing):
        return existing
    stored_address = existing.get('billing_address') or {}
    address = {key: str(stored_address.get(key) or existing.get('address' if key == 'street_address' else key)
                        or data.get(field) or '').strip() for field, key in ADDRESS.items()}
    missing = [field for field, key in ADDRESS.items() if not address[key] or len(address[key]) > 200]
    if missing:
        raise InputNeeded('Complétez l’adresse de facturation de l’OPCO.', missing)
    address['country_code'] = stored_address.get('country_code') or existing.get('country_code') or 'FR'
    payload = {'tax_identification_number': stored_tax or tax, 'billing_address': address}
    if existing:
        host.update_qonto_client(existing['id'], payload)
        return existing
    created = host.create_qonto_client(dict(payload, name=name, kind='company', type='company', locale='FR', currency='EUR'))
    return created.get('client') or created


def invoice_payload(terms, customer_id, iban, reference, issued):
    description = (f"Apprenti(e) : {terms['first_name']} {terms['last_name']}\n"
                   f"Numéro DECA : {terms['deca']}\nNuméro de dossier OPCO : {terms['dossier']}")
    return {'status': 'unpaid', 'client_id': customer_id, 'currency': 'EUR',
            'issue_date': issued.isoformat(), 'due_date': (issued + timedelta(days=30)).isoformat(),
            'purchase_order': reference, 'payment_methods': {'iban': iban},
            'items': [{'title': TITLE, 'description': description, 'quantity': '1',
                       'unit_price': {'value': terms['amount'], 'currency': 'EUR'},
                       'vat_rate': '0', 'vat_exemption_reason': 'S261'}]}


def database(host):
    conn = sqlite3.connect(Path(host.PERSIST_DIR) / 'bts_mobility_invoices.sqlite3', timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE IF NOT EXISTS invoices (
        candidate_id TEXT PRIMARY KEY, reference TEXT NOT NULL UNIQUE, terms TEXT NOT NULL,
        client_id TEXT NOT NULL, started TEXT NOT NULL, invoice_id TEXT UNIQUE, number TEXT)''')
    return conn


def current(conn, cid):
    return conn.execute('SELECT * FROM invoices WHERE candidate_id=?', (cid,)).fetchone()


def summary(row):
    if not row:
        return {'status': 'none'}
    return {**json.loads(row['terms']), 'status': 'issued' if row['invoice_id'] else 'pending',
            'number': row['number'] or '', 'reference': row['reference']}


def save_receipt(conn, row, inv):
    if (not inv.get('id') or not inv.get('number') or inv.get('status') not in ('unpaid', 'paid')
            or inv.get('purchase_order') != row['reference']):
        return
    with conn:
        conn.execute('UPDATE invoices SET invoice_id=?,number=? WHERE reference=? AND invoice_id IS NULL',
                     (inv['id'], inv['number'], row['reference']))


def reconcile(host, conn, row):
    """A lost POST response is reconciled by its unique Qonto reference, never by reissuing."""
    if not row or row['invoice_id']:
        return row
    started = datetime.fromisoformat(row['started'])
    if datetime.now(timezone.utc) - started < timedelta(seconds=5):
        return row
    for page in range(1, 21):
        response = host.list_qonto_invoices({'filter[created_at_from]': (started - timedelta(minutes=5)).isoformat(),
                                             'filter[created_at_to]': (started + timedelta(hours=1)).isoformat(),
                                             'per_page': 100, 'page': page})
        for item in response['client_invoices']:
            if item.get('purchase_order') == row['reference']:
                save_receipt(conn, row, item)
                return current(conn, row['candidate_id'])
        if not (response.get('meta') or {}).get('next_page'):
            break
    return row


def issue(host, conn, cid, data):
    row = current(conn, cid)
    if row:
        return reconcile(host, conn, row)
    terms = invoice_terms(data)
    iban = host.get_qonto_invoice_iban()
    # Two administrators can complete the same missing Qonto customer at the same time.
    lock_path = Path(host.PERSIST_DIR) / 'bts_mobility_customer.lock'
    with lock_path.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        row = current(conn, cid)
        if row:
            return row
        client = company_client(host, data, terms['payer'])
        terms['payer'] = client['name']
        reference = 'MOB-' + uuid4().hex
        now = datetime.now(timezone.utc)
        body = invoice_payload(terms, client['id'], iban, reference, now.astimezone(ZoneInfo('Europe/Paris')).date())
        # Commit before the POST, including if this process loses the response.
        with conn:
            conn.execute('INSERT INTO invoices(candidate_id,reference,terms,client_id,started) VALUES(?,?,?,?,?)',
                         (cid, reference, json.dumps(terms, ensure_ascii=False), client['id'], now.isoformat()))
        row = current(conn, cid)
    try:
        result = host._qonto_request('POST', '/v2/client_invoices', body, idempotency_key=reference)
    except host.QontoApiError as exc:
        if exc.status_code in (400, 401, 403, 404, 422, 429):
            with conn:
                conn.execute('DELETE FROM invoices WHERE reference=? AND invoice_id IS NULL', (reference,))
            raise
        return row
    except RuntimeError:
        return row
    save_receipt(conn, row, result.get('client_invoice') or result)
    return current(conn, cid)


def register(host):
    app = host.app
    prefix = '/api/integrations/bts/candidats/<cid>/london-invoice'

    def guard(cid):
        key = os.getenv('BTS_IMPORT_API_KEY', '').strip()
        if len(key) < 32:
            abort(503)
        expected = 'Bearer ' + hmac.digest(key.encode(), SCOPE, 'sha256').hex()
        if not hmac.compare_digest(request.headers.get('Authorization', '').encode(), expected.encode()):
            abort(401)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', cid):
            abort(404)

    @app.route(prefix, methods=['POST', 'GET'])
    def bts_london_invoice(cid):
        guard(cid)
        try:
            with closing(database(host)) as conn:
                if request.method == 'POST':
                    if request.content_length is None or request.content_length > 8192:
                        abort(413)
                    data = request.get_json()
                    if not isinstance(data, dict):
                        abort(400)
                    row = issue(host, conn, cid, data)
                else:
                    row = reconcile(host, conn, current(conn, cid))
                return jsonify(invoice=summary(row))
        except InputNeeded as exc:
            return jsonify(error=str(exc), fields=exc.fields), 422
        except host.QontoApiError as exc:
            if exc.status_code in (400, 422):
                return jsonify(error=host.format_qonto_error_for_front(exc)), 422
            return jsonify(error='La connexion de facturation Qonto est indisponible.'), 503
        except (ValueError, RuntimeError, sqlite3.Error, KeyError) as exc:
            app.logger.warning('BTS London invoicing unavailable (%s)', type(exc).__name__)
            return jsonify(error='Vérifiez la connexion Qonto et le compte de règlement dans Gestion Stagiaires.'), 503

    @app.get(prefix + '/pdf')
    def bts_london_invoice_pdf(cid):
        guard(cid)
        with closing(database(host)) as conn:
            row = current(conn, cid)
        if not row or not row['invoice_id']:
            abort(404)
        try:
            pdf, _ = host.fetch_qonto_client_invoice_pdf(row['invoice_id'])
        except host.QontoPdfUnavailableError as exc:
            return jsonify(error=str(exc)), exc.status_code
        except RuntimeError:
            return jsonify(error='Le PDF Qonto est momentanément indisponible.'), 503
        filename = 'Facture-mobilite-' + secure_filename(row['number']) + '.pdf'
        return send_file(BytesIO(pdf), mimetype='application/pdf', as_attachment=True, download_name=filename)
