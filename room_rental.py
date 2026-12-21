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
SLOTS = {'day': ('Journée', '07:00', '19:00'), 'am': ('Matinée', '07:00', '12:00'), 'pm': ('Après-midi', '13:00', '18:00')}
TARIFFS = {'half': 'Demi-journée', 'day': 'Journée'}
DEFAULT_TARIFFS = {'half': '220', 'day': '350'}
LAUNCH_TARIFFS = {'half': '179', 'day': '299'}
LAUNCH_END = date(2027, 1, 31)
DISCOUNTS = ((5, 10), (10, 15))
HALF_DAY_UNITS = {'day': 2, 'am': 1, 'pm': 1}
CATERING_MINIMUM = 10
CATERING = {'breakfast': 'Petit-déjeuner', 'lunch': 'Déjeuner', 'caterer': 'Service traiteur'}
PHOTOS = (
    ('ensemble', 'Vue d’ensemble', 'Vue d’ensemble de la salle, de la grande table et des places assises.', 1500),
    ('salle', 'La salle côté fenêtres', 'La grande table et les chaises jaunes, face aux fenêtres.', 1920),
    ('ecran', 'Autour de la grande table', 'Vue de la grande table vers l’écran de présentation.', 1500),
    ('kitchenette', 'Du côté du café', 'La kitchenette ouverte sur la salle de réunion.', 1500),
    ('formateur', 'Depuis le poste de présentation', 'La salle vue depuis le poste du formateur.', 1448),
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
    saved = json.loads(row['amounts']) if row else {}
    # Older settings can omit a base price and contain superseded fixed multi-day packages.
    return {key: saved.get(key) or value for key, value in DEFAULT_TARIFFS.items()}, row['revision'] if row else 0


def pricing_rules(amounts):
    return {
        'cents': {key: int(Decimal(value) * 100) for key, value in amounts.items()},
        'discounts': DISCOUNTS,
        'halfDays': HALF_DAY_UNITS,
    }


def launch_offer_active():
    return today() <= LAUNCH_END


def public_pricing(amounts):
    if launch_offer_active():
        rules = pricing_rules(LAUNCH_TARIFFS)
        rules['discounts'] = ()
        rules['launch'] = True
        return rules
    return pricing_rules(amounts)


def public_revision(revision, rules):
    return f'{revision}:launch-2027-01-31' if rules.get('launch') else str(revision)


def rental_price(rules, slot, count):
    rate = rules['cents']['day' if slot == 'day' else 'half']
    half_days = count * rules['halfDays'][slot]
    percent = max((pct for days, pct in rules['discounts'] if half_days >= days * 2), default=0)
    base = rate * count
    return {'base': base, 'discount': percent, 'total': (base * (100 - percent) + 50) // 100}


def euros(cents):
    whole, fraction = divmod(cents, 100)
    amount = f'{whole:,}'.replace(',', '\u202f')
    return (f'{amount},{fraction:02d}' if fraction else amount) + ' €'


def hours(slot):
    _, start, end = SLOTS[slot]
    return f'{start} – {end}'.replace(':', ' h ')


def clean_inquiry(form):
    kind = form.get('kind', 'booking')
    if kind not in ('booking', 'quote'):
        raise ValueError('Choisissez une demande de devis ou de réservation.')
    data = {'kind': kind}
    for key, label, maximum in [('name','votre nom',110), ('company','votre organisme ou entreprise',160),
                                ('email','votre adresse e-mail',254), ('phone','votre téléphone',32),
                                ('purpose','l’usage de la salle',80), ('message','votre message',2000)]:
        value = form.get(key, '').strip()
        if len(value) > maximum or (key != 'message' and any(ord(c) < 32 for c in value)):
            raise ValueError(f'Veuillez vérifier {label}.')
        if (key in ('name', 'email') or (key == 'purpose' and kind == 'booking')) and not value:
            raise ValueError(f'Veuillez renseigner {label}.')
        data[key] = value
    if not re.fullmatch(r'[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+', data['email']):
        raise ValueError('Veuillez vérifier votre adresse e-mail.')
    if data['phone'] and not re.fullmatch(r'[+0-9().\s-]{6,32}', data['phone']):
        raise ValueError('Veuillez vérifier votre numéro de téléphone.')
    try:
        count = int(form.get('people', ''))
    except ValueError:
        count = 0
    if not 1 <= count <= 13:
        raise ValueError('Indiquez un effectif de 1 à 13 personnes, intervenant compris.')
    data['people'] = count
    if kind == 'quote':
        # A quote never holds a date, triggers a planning lookup or locks in a rate.
        data.update(days=[], slot='', schedule='Dates à préciser', catering=[],
                    purpose=data['purpose'] or 'À préciser')
        return data
    data['slot'] = form.get('slot', '')
    if data['slot'] not in SLOTS:
        raise ValueError('Choisissez votre créneau.')
    catering = set(form.getlist('catering'))
    if catering.difference(CATERING) or (catering and count < CATERING_MINIMUM):
        raise ValueError(f'La restauration est proposée à partir de {CATERING_MINIMUM} personnes.')
    data['catering'] = [label for key, label in CATERING.items() if key in catering]
    data['schedule'] = f"{SLOTS[data['slot']][0]} · {hours(data['slot'])}"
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
    quote = item.get('kind') == 'quote'
    dates = ', '.join(map(french_date, item['days'])) or 'À définir'
    label = item.get('schedule') or SLOTS[item['slot']][0]
    subject = (f"Demande de devis · 34 rue Poissonnière · {item['company'] or item['name']} · {reference}"
               if quote else f"Location du 34 rue Poissonnière · {item['company'] or item['name']} · {dates.split(',')[0]} · {reference}")
    html = host.app.jinja_env.get_template('room_rental/email.html').render(item=item, dates=dates, slot=label, reference=reference, planning=PLANNING, euros=euros)
    summary = [subject, dates, label, f"{item['people']} personne(s) · {item['purpose']}"]
    if item.get('price'):
        summary.append('Location hors restauration · ' + euros(item['price']['total']) + ' HT')
        if item['price']['discount']:
            summary.append(f"Remise appliquée · {item['price']['discount']} %")
    if item.get('catering'):
        summary.append('Restauration demandée · ' + ', '.join(item['catering']))
    plain = '\n'.join([*summary, item['name'], item['company'], item['email'], item['phone'], item['message'], 'Réponse attendue sous 24 h.', PLANNING])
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


def _measurement_allowed():
    return (request.host.lower() in {'www.integraleconnect.com', 'integraleconnect.com'}
            and request.headers.get('DNT') != '1' and request.headers.get('Sec-GPC') != '1')


def _ad_receipt(form, reference):
    # Only a newly committed, opted-in request can create the one-use receipt.
    # The click is not part of the rental record, admin view or notification.
    if not _measurement_allowed() or form.get('ads_consent') != 'yes':
        return None
    key, value = form.get('ads_key', ''), form.get('ads_click', '')
    if key not in ('gclid', 'wbraid', 'gbraid') or not re.fullmatch(r'[a-zA-Z0-9._~+/=-]{1,512}', value):
        return None
    return dict(reference=reference, created=int(time.time()), key=key, click=value, order=secrets.token_hex(16))


def register(host):
    bp = Blueprint('room_rental', __name__)
    availability = Availability()
    signer = URLSafeTimedSerializer(host.app.secret_key, salt='room-rental-inquiry')
    quote_signer = URLSafeTimedSerializer(host.app.secret_key, salt='room-rental-quote')

    def csrf():
        return session.setdefault('room_rental_csrf', secrets.token_urlsafe(24))

    def page(*, error='', values=None, status=200, receipt='', measurement=None):
        start_month = max(today().strftime('%Y-%m'), '2027-01')
        with database(host) as db:
            amounts, revision = tariff_settings(db)
            row = db.execute('SELECT details FROM inquiries WHERE reference=?', (receipt,)).fetchone() if receipt else None
        receipt_item = json.loads(row['details']) if row else {}
        if not (receipt_item and measurement and measurement.get('reference') == receipt
                and 0 <= time.time() - measurement['created'] < 300 and _measurement_allowed()):
            measurement = None
        rules = public_pricing(amounts)
        quote_error = bool(error and values is not None and values.get('kind') == 'quote')
        return render_template('room_rental/page.html', photos=PHOTOS, slots=SLOTS, venue=venue, error=error,
            values={} if quote_error else (values or {}), quote_values=values if quote_error else {},
            quote_error=quote_error, quote_ticket=quote_signer.dumps(secrets.token_urlsafe(22)), measurement=measurement,
            pricing=rules, euros=euros, hours=hours, revision=public_revision(revision, rules), catering=CATERING, catering_minimum=CATERING_MINIMUM,
            daily_examples=[(days, percent, rental_price(rules, 'day', days)['total']) for days, percent in rules['discounts']],
            csrf=csrf(), ticket=signer.dumps(secrets.token_urlsafe(22)), receipt=receipt, receipt_item=receipt_item,
            first_month=today().strftime('%Y-%m'), start_month=start_month, last_month=(today()+timedelta(days=731)).strftime('%Y-%m'),
            today=today().isoformat(), canonical=public_origin()+PATH, end_day=(today()+timedelta(days=731)).isoformat()), status

    @bp.get(PATH, strict_slashes=False)
    def landing():
        return page(receipt=session.pop('room_rental_receipt', ''), measurement=session.pop('room_ads_once', None))

    @bp.after_request
    def protect_inquiry(response):
        if request.endpoint in ('room_rental.landing', 'room_rental.submit'):
            response.headers['Cache-Control'] = 'private, no-store'
            response.headers['Referrer-Policy'] = 'no-referrer'
        return response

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
            validator = quote_signer if form.get('kind') == 'quote' else signer
            field = 'quote_ticket' if validator is quote_signer else 'ticket'
            key = validator.loads(form.get(field, ''), max_age=86400)
        except BadData:
            return page(error='Le formulaire a expiré. Vous pouvez renvoyer votre demande.', values=form, status=400)
        if form.get('website'):
            abort(400)
        with database(host) as db:
            prior = db.execute('SELECT reference FROM inquiries WHERE submission_key=?', (key,)).fetchone()
        if prior:
            session.pop('room_ads_once', None)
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
                amounts, revision = tariff_settings(db)
                rules = public_pricing(amounts)
                if item['kind'] == 'booking' and form.get('tariff_revision') is not None and form['tariff_revision'] != public_revision(revision, rules):
                    return page(error='Les tarifs viennent d’être mis à jour. Vérifiez le montant avant de renvoyer votre demande.', values=form, status=409)
                if item['kind'] == 'booking':
                    item['price'] = rental_price(rules, item['slot'], len(item['days']))
                db.execute('INSERT INTO inquiries(reference, submission_key, created, sender_key, details) VALUES(?,?,?,?,?)',
                           (reference, key, now, sender_key, json.dumps(item, ensure_ascii=False)))
        deliver(host, reference)
        session['room_rental_receipt'] = reference
        measurement = _ad_receipt(form, reference) if not prior else None
        if measurement:
            session['room_ads_once'] = measurement
        else:
            session.pop('room_ads_once', None)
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
                if not re.fullmatch(r'[0-9]{1,6}(?:\.[0-9]{1,2})?', value) or Decimal(value) <= 0:
                    abort(400, 'Renseignez un tarif HT positif pour la demi-journée et la journée.')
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
                               tariffs=TARIFFS, amounts=amounts, revision=revision, discounts=DISCOUNTS, euros=euros, csrf=csrf(),
                               launch_active=launch_offer_active())

    host.app.register_blueprint(bp)
