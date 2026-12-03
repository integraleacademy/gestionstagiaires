"""Public Paris room enquiries, room-ledger availability and staff notifications."""
from calendar import monthrange
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from uuid import UUID
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, redirect, render_template, request, session, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
import requests

import desp_paris_venue as venue
from manuals_seo import public_origin

PATH = '/34poissonniere'
RECIPIENT = 'clement@integraleacademy.com'
ROOM_FEED = 'https://inscriptionsbts.onrender.com/public/salles/34poissonniere/disponibilites'
PLANNING = 'https://inscriptionsbts.onrender.com/admin/salles'
SLOTS = {'day': ('Journée', '09:00', '17:00'), 'am': ('Matinée', '09:00', '13:00'), 'pm': ('Après-midi', '13:00', '17:00')}
TARIFFS = {'half': 'Demi-journée', 'day': 'Journée', 'two': '2 jours', 'three': '3 jours', 'five': '5 jours'}
DEFAULT_TARIFFS = {'half': '220', 'day': '350'}
PHOTOS = (
    ('salle', 'La salle côté fenêtres', 'La grande table, les chaises jaunes et l’écran face aux fenêtres.'),
    ('ecran', 'Autour de la grande table', 'Vue de la grande table vers l’écran de présentation.'),
    ('kitchenette', 'Du côté du café', 'La kitchenette ouverte sur la salle de réunion.'),
    ('formateur', 'Depuis le poste de présentation', 'La salle vue depuis le bureau du formateur.'),
    ('ensemble', 'La salle dans son ensemble', 'Vue d’ensemble de la salle, de la table et des places assises.'),
)


def today():
    return datetime.now(ZoneInfo('Europe/Paris')).date()


def month_dates(month):
    first = date.fromisoformat(month + '-01')
    if first.strftime('%Y-%m') != month or not today().replace(day=1) <= first <= today() + timedelta(days=731):
        raise ValueError('Ce mois est hors de la période de réservation.')
    return [first.replace(day=n) for n in range(1, monthrange(first.year, first.month)[1] + 1)]


class Availability:
    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()

    def read(self, key, fetch, ttl):
        now = time.monotonic()
        with self.lock:
            cached = self.cache.get(key, (0, None, False))
        if now < cached[0]:
            return cached[1:]
        try:
            value = fetch()
            entry = (now + ttl, value, True)
        except (requests.RequestException, ValueError, KeyError, TypeError):
            # Keep known conflicts, and qualify any apparently free dates until data recovers.
            entry = (now + 3, cached[1], False)
        with self.lock:
            self.cache[key] = entry
        return entry[1:]

    def month(self, month):
        days = month_dates(month)
        def room():
            try:
                response = requests.get(ROOM_FEED, params={'mois': month}, timeout=(4, 6))
            except (requests.ConnectionError, requests.Timeout):
                response = requests.get(ROOM_FEED, params={'mois': month}, timeout=(7, 9))
            response.raise_for_status()
            body = response.json()
            if body.get('month') != month or set(body['days']) != {d.isoformat() for d in days}:
                raise ValueError('Planning incomplet')
            for spans in body['days'].values():
                if spans is not None and (not isinstance(spans, list) or not all(
                        isinstance(pair, list) and len(pair) == 2 and all(isinstance(t, str) for t in pair)
                        and '00:00' <= pair[0] < pair[1] <= '24:00' for pair in spans)):
                    raise ValueError('Horaires invalides')
            return body['days']
        free, room_ok = self.read(month, room, 30)
        result = {}
        for day in days:
            key = day.isoformat()
            spans = (free or {}).get(key)
            result[key] = {}
            for slot, (_, start, end) in SLOTS.items():
                if spans is not None and not any(left <= start and end <= right for left, right in spans):
                    state = 'busy'
                elif spans is None or not room_ok:
                    state = 'unknown'
                else:
                    state = 'free'
                result[key][slot] = state
        return result


@contextmanager
def database(host):
    path = Path(host.PERSIST_DIR) / 'location-34-poissonniere.sqlite3'
    with closing(sqlite3.connect(path, timeout=8)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('''CREATE TABLE IF NOT EXISTS inquiries (
            reference TEXT PRIMARY KEY, submission_key TEXT UNIQUE NOT NULL, created INTEGER NOT NULL,
            sender_key TEXT NOT NULL, details TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0,
            next_attempt INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0)''')
        db.execute("CREATE TABLE IF NOT EXISTS tariffs (id INTEGER PRIMARY KEY CHECK(id=1), amounts TEXT NOT NULL, revision INTEGER NOT NULL)")
        yield db


def tariff_settings(db):
    row = db.execute('SELECT amounts,revision FROM tariffs WHERE id=1').fetchone()
    return (json.loads(row['amounts']), row['revision']) if row else (DEFAULT_TARIFFS.copy(), 0)


def display_prices(amounts):
    prices = []
    for key, name in TARIFFS.items():
        amount = amounts.get(key)
        if amount:
            value = Decimal(amount)
            precision = 0 if value == value.to_integral_value() else 2
            number = f'{value:,.{precision}f}'.replace(',', '\u202f').replace('.', ',')
            prices.append((name, number + ' €', 'HT'))
        elif key in ('half', 'day'):
            prices.append((name, 'Sur devis', ''))
    if len(prices) <= 2:
        prices.append(('Plusieurs jours', 'Sur devis', ''))
    return prices


def clean_inquiry(form):
    data = {}
    for key, label, maximum in [('name','votre nom',110), ('company','votre organisme ou entreprise',160),
                                ('email','votre adresse e-mail',254), ('phone','votre téléphone',32),
                                ('purpose','l’usage de la salle',80), ('message','votre message',2000)]:
        value = form.get(key, '').strip()
        if len(value) > maximum or (key != 'message' and any(ord(c) < 32 for c in value)):
            raise ValueError(f'Veuillez vérifier {label}.')
        if key in ('name', 'email', 'purpose') and not value:
            raise ValueError(f'Veuillez renseigner {label}.')
        data[key] = value
    if not re.fullmatch(r'[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+', data['email']):
        raise ValueError('Veuillez vérifier votre adresse e-mail.')
    if data['phone'] and not re.fullmatch(r'[+0-9().\s-]{6,32}', data['phone']):
        raise ValueError('Veuillez vérifier votre numéro de téléphone.')
    data['slot'] = form.get('slot', '')
    if data['slot'] not in SLOTS:
        raise ValueError('Choisissez votre créneau.')
    try:
        count = int(form.get('people', ''))
    except ValueError:
        count = 0
    if not 1 <= count <= 13:
        raise ValueError('Indiquez un effectif de 1 à 13 personnes, intervenant compris.')
    data['people'] = count
    selected = form.getlist('days')
    if not selected:
        try:
            first = date.fromisoformat(form.get('first', ''))
            last = date.fromisoformat(form.get('last') or first.isoformat())
        except ValueError:
            raise ValueError('Sélectionnez au moins une date dans le calendrier.') from None
        if not 0 <= (last-first).days < 62:
            raise ValueError('Vérifiez la période demandée. Pour une longue série, précisez vos besoins dans le message.')
        selected = [(first + timedelta(days=n)).isoformat() for n in range((last-first).days + 1)]
    if len(selected) > 62:
        raise ValueError('Pour plus de 62 dates, précisez vos besoins dans le message.')
    try:
        days = sorted({date.fromisoformat(d) for d in selected})
    except ValueError:
        raise ValueError('Une date est invalide.') from None
    if days[0] < today() or days[-1] > today() + timedelta(days=731):
        raise ValueError('Choisissez des dates à venir dans les deux prochaines années.')
    data['days'] = [d.isoformat() for d in days]
    return data


def french_date(key):
    return date.fromisoformat(key).strftime('%d/%m/%Y')


def deliver(host, reference):
    now = int(time.time())
    with database(host) as db:
        claim = db.execute('UPDATE inquiries SET next_attempt=?, attempts=attempts+1 WHERE reference=? AND sent=0 AND next_attempt<=?',
                           (now + 180, reference, now))
        if not claim.rowcount:
            return
        row = db.execute('SELECT * FROM inquiries WHERE reference=?', (reference,)).fetchone()
    item = json.loads(row['details'])
    dates = ', '.join(map(french_date, item['days']))
    label = SLOTS[item['slot']][0]
    subject = f"Location du 34 rue Poissonnière · {item['company'] or item['name']} · {dates.split(',')[0]} · {reference}"
    html = host.app.jinja_env.get_template('room_rental/email.html').render(item=item, dates=dates, slot=label, reference=reference, planning=PLANNING)
    plain = '\n'.join((subject, dates, label, f"{item['people']} personne(s) · {item['purpose']}", item['name'],
                       item['company'], item['email'], item['phone'], item['message'], 'Réponse attendue sous 24 h.', PLANNING))
    # Brevo expects a UUID. The saved random form token makes it stable for every retry.
    delivery_id = UUID(bytes=hashlib.sha256(row['submission_key'].encode()).digest()[:16], version=4)
    try:
        result = host.brevo_send_email(RECIPIENT, subject, html, text_content=plain, sender_name='Intégrale Academy',
            reply_to={'name': item['name'], 'email': item['email']}, metadata={'purpose':'poissonniere_booking', 'idempotency_key':str(delivery_id)})
    except Exception as exc:
        result = {'ok': False, 'error': type(exc).__name__}
    sent = isinstance(result, dict) and result.get('ok') is True
    with database(host) as db:
        db.execute('UPDATE inquiries SET sent=?, next_attempt=? WHERE reference=?',
                   (int(sent), now + min(3600, 60 * 2 ** min(6, row['attempts'] - 1)), reference))
    if not sent:
        details = result if isinstance(result, dict) else {}
        host.app.logger.warning('room_mail_pending reference=%s status=%s error=%s',
                                reference, details.get('status_code'), str(details.get('error', '')).replace('\n', ' ')[:180])


def retry_worker(host):
    if 'room_rental_worker' in host.app.extensions:
        return
    stop = threading.Event()
    def run():
        while not stop.wait(60):
            try:
                with host.app.app_context():
                    with database(host) as db:
                        due = db.execute('SELECT reference FROM inquiries WHERE sent=0 AND next_attempt<=? ORDER BY created LIMIT 5', (int(time.time()),)).fetchall()
                    for row in due:
                        deliver(host, row['reference'])
            except Exception:
                host.app.logger.exception('room_mail_retry_failed')
    thread = threading.Thread(target=run, daemon=True, name='room-rental-mail')
    host.app.extensions['room_rental_worker'] = {'stop': stop, 'thread': thread}
    thread.start()


def register(host):
    bp = Blueprint('room_rental', __name__)
    availability = Availability()
    signer = URLSafeTimedSerializer(host.app.secret_key, salt='room-rental-inquiry')

    def csrf():
        return session.setdefault('room_rental_csrf', secrets.token_urlsafe(24))

    def page(*, error='', values=None, status=200, receipt=''):
        start_month = max(today().strftime('%Y-%m'), '2027-01')
        with database(host) as db:
            amounts, _ = tariff_settings(db)
        return render_template('room_rental/page.html', photos=PHOTOS, slots=SLOTS, venue=venue, error=error,
            values=values or {}, prices=display_prices(amounts), price_note='Le devis précise le montant de votre réservation et les éventuelles prestations complémentaires.', csrf=csrf(), ticket=signer.dumps(secrets.token_urlsafe(22)), receipt=receipt,
            first_month=today().strftime('%Y-%m'), start_month=start_month, last_month=(today()+timedelta(days=731)).strftime('%Y-%m'),
            today=today().isoformat(), canonical=public_origin()+PATH, end_day=(today()+timedelta(days=731)).isoformat()), status

    @bp.get(PATH, strict_slashes=False)
    def landing():
        return page(receipt=session.pop('room_rental_receipt', ''))

    @bp.get(PATH + '/disponibilites')
    def calendar():
        try:
            return {'days': availability.month(request.args.get('mois', ''))}, 200, {'Cache-Control':'no-store'}
        except ValueError:
            return {'error':'Mois invalide.'}, 400

    @bp.post(PATH + '/demande')
    def submit():
        if request.content_length and request.content_length > 24000:
            abort(413)
        form = request.form
        if not session.get('room_rental_csrf') or not secrets.compare_digest(csrf().encode(), form.get('csrf', '').encode()):
            return page(error='Le formulaire a expiré. Vérifiez vos informations et renvoyez votre demande.', values=form, status=400)
        try:
            key = signer.loads(form.get('ticket', ''), max_age=86400)
        except BadData:
            return page(error='Le formulaire a expiré. Vous pouvez renvoyer votre demande.', values=form, status=400)
        if form.get('website'):
            abort(400)
        with database(host) as db:
            prior = db.execute('SELECT reference FROM inquiries WHERE submission_key=?', (key,)).fetchone()
        if prior:
            session['room_rental_receipt'] = prior['reference']
            return redirect(url_for('room_rental.landing', _anchor='reservation'), code=303)
        try:
            item = clean_inquiry(form)
            for month in sorted({d[:7] for d in item['days']}):
                states = availability.month(month)
                for d in item['days']:
                    if d in states and states[d][item['slot']] == 'busy':
                        raise ValueError(f'Le créneau du {french_date(d)} est occupé. Choisissez une autre date.')
        except ValueError as exc:
            return page(error=str(exc), values=form, status=422)
        now = int(time.time())
        sender_key = hmac.new(host.app.secret_key.encode() if isinstance(host.app.secret_key, str) else host.app.secret_key,
            f'{request.remote_addr}:{today()}'.encode(), hashlib.sha256).hexdigest()
        reference = 'P34-' + secrets.token_hex(5).upper()
        with database(host) as db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT reference FROM inquiries WHERE submission_key=?', (key,)).fetchone()
            if prior:
                reference = prior['reference']
            elif db.execute('SELECT COUNT(*) FROM inquiries WHERE sender_key=? AND created>?', (sender_key, now-3600)).fetchone()[0] >= 12:
                return page(error='Plusieurs demandes ont déjà été reçues. Pour nous joindre, appelez le 04 22 47 07 68.', values=form, status=429)
            else:
                db.execute('INSERT INTO inquiries(reference, submission_key, created, sender_key, details) VALUES(?,?,?,?,?)',
                           (reference, key, now, sender_key, json.dumps(item, ensure_ascii=False)))
        deliver(host, reference)
        session['room_rental_receipt'] = reference
        return redirect(url_for('room_rental.landing', _anchor='reservation'), code=303)

    @bp.route('/admin/location-poissonniere', methods=['GET', 'POST'])
    @host.admin_login_required
    def inbox():
        if not host._is_super_admin_session() or session.get('assist_partner_id'):
            abort(403)
        if request.method == 'POST':
            if not session.get('room_rental_csrf') or not secrets.compare_digest(csrf().encode(), request.form.get('csrf', '').encode()):
                abort(400)
            amounts = {}
            for key in TARIFFS:
                value = request.form.get(key, '').strip().replace(',', '.')
                if value:
                    if not re.fullmatch(r'[0-9]{1,6}(?:\.[0-9]{1,2})?', value) or Decimal(value) <= 0:
                        abort(400, 'Indiquez un montant HT positif ou laissez le champ vide.')
                    amounts[key] = value
            with database(host) as db:
                db.execute('BEGIN IMMEDIATE')
                _, revision = tariff_settings(db)
                if request.form.get('revision') != str(revision):
                    abort(409, 'Les tarifs ont changé entre-temps. Rechargez la page.')
                db.execute('INSERT OR REPLACE INTO tariffs VALUES(1,?,?)', (json.dumps(amounts), revision + 1))
            return redirect(url_for('room_rental.inbox', saved='1'), code=303)
        with database(host) as db:
            amounts, revision = tariff_settings(db)
            rows = db.execute('SELECT * FROM inquiries ORDER BY created DESC LIMIT 100').fetchall()
        items = [dict(reference=row['reference'], item=json.loads(row['details']), sent=row['sent'],
                      created=datetime.fromtimestamp(row['created'], ZoneInfo('Europe/Paris')).strftime('%d/%m/%Y à %H:%M')) for row in rows]
        return render_template('room_rental/admin.html', items=items, slots=SLOTS, french_date=french_date, planning=PLANNING,
                               tariffs=TARIFFS, amounts=amounts, revision=revision, csrf=csrf())

    host.app.register_blueprint(bp)
