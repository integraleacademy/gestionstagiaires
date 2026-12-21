"""Paris rentals use the real room schedule, durable mail and a private staff inbox."""
from datetime import date
import json
import os
import re
import tempfile
from unittest.mock import Mock
from uuid import UUID

import pytest
import requests

os.environ.setdefault('PERSIST_DIR', tempfile.mkdtemp(prefix='room-rental-tests-'))
os.environ.setdefault('NATIVE_ELEARNING_ENABLED', '0')
import app as host
import room_rental as rental


@pytest.fixture
def office(monkeypatch, tmp_path):
    monkeypatch.setattr(host, 'PERSIST_DIR', str(tmp_path))
    monkeypatch.setattr(rental, 'today', lambda: date(2026, 12, 3))
    monkeypatch.setattr(host, 'load_data', lambda *args, **kwargs: {'partners': [], 'sessions': [], 'users': []})
    send = Mock(return_value={'ok': True})
    monkeypatch.setattr(host, 'brevo_send_email', send)
    host.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
    return host.app.test_client(), send


def test_calendar_distinguishes_partial_dates_and_offline_planning(office, monkeypatch):
    def fetch(url, params, timeout):
        month = params['mois']
        days = {d.isoformat(): [['00:00', '24:00']] for d in rental.month_dates(month)}
        days[month + '-04'] = [['00:00', '09:00'], ['13:00', '24:00']]
        days[month + '-05'] = []
        days[month + '-06'] = None
        days[month + '-07'] = [['08:00','19:00']]
        days[month + '-08'] = [['07:00','12:00'], ['13:00','18:00']]
        days[month + '-09'] = [['07:00','18:00']]
        return Mock(json=lambda: {'month': month, 'days': days})
    monkeypatch.setattr(rental.requests, 'get', fetch)
    calendar = rental.Availability()
    states = calendar.month('2027-01')
    assert states['2027-01-04'] == {'am': 'busy', 'day': 'busy', 'pm': 'free'}
    assert set(states['2027-01-05'].values()) == {'busy'}
    assert set(states['2027-01-06'].values()) == {'unknown'}
    assert states['2027-01-07'] == {'am': 'busy', 'day': 'busy', 'pm': 'free'}
    assert states['2027-01-08'] == {'am': 'free', 'day': 'busy', 'pm': 'free'}
    assert states['2027-01-09'] == {'am': 'free', 'day': 'busy', 'pm': 'free'}
    monkeypatch.setattr(rental.requests, 'get', Mock(side_effect=requests.Timeout))
    assert set(calendar.month('2027-02')['2027-02-01'].values()) == {'unknown'}
    calendar.cache['2027-01'] = (0, calendar.cache['2027-01'][1], True)
    assert calendar.month('2027-01')['2027-01-04'] == {'am': 'busy', 'day': 'busy', 'pm': 'unknown'}


def test_public_submission_and_retries(office, monkeypatch):
    client, send = office
    monkeypatch.setattr(rental.Availability, 'month', lambda self, month: {
        d.isoformat(): dict(day='busy' if d.day == 6 else 'free', am='free', pm='free') for d in rental.month_dates(month)})
    page = client.get(rental.PATH)
    assert page.status_code == 200 and 'no-store' in page.headers['Cache-Control']
    assert '24 h maximum' in page.text and 'plan-salle.pdf' in page.text
    assert all(text in page.text for text in ('179 €', '299 €', '31 janvier 2027', 'Écran 65 pouces'))
    assert 'non cumulable' in page.text and '1\u202f575 €' not in page.text
    assert 'sur devis' not in page.text.lower() and 'bureau indépendant' not in page.text.lower()
    assert 'ensemble.webp' in re.search(r'<img class="hero-photo".*?>', page.text, re.S)[0]
    token = lambda name: re.search(r'name="' + name + r'" value="([^"]+)"', page.text)[1]
    form = dict(csrf=token('csrf'), ticket=token('ticket'), slot='day', days=['2027-01-04', '2027-01-07'],
                name='Test <Client>', company='Exemple', email='contact@example.test', phone='06 00 00 00 00',
                purpose='Formation', people='10', message='Écran & Wi-Fi', catering=['breakfast', 'caterer'])
    endpoint = rental.PATH + '/demande'
    for change, code in (({'csrf':''},400), ({'ticket':'invalid'},400), ({'days':'2027-01-06'},422),
                         ({'days':'2026-01-01'},422), ({'days':'2027-02-31'},422), ({'people':'14'},422),
                         ({'website':'spam'},400), ({'email':'a@b'},422), ({'people':'9'},422),
                         ({'catering':'unlisted'},422), ({'tariff_revision':'outdated'},409)):
        assert client.post(endpoint, data={**form, **change}).status_code == code
    send.assert_not_called()
    send.return_value = {'ok': False}
    response = client.post(endpoint, data=form, follow_redirects=True)
    assert response.status_code == 200 and 'Votre demande est bien reçue' in response.text
    assert '598 € HT' in response.text and 'Petit-déjeuner, Service traiteur' in response.text
    reference = re.search(r'P34-[0-9A-F]{10}', response.text)[0]
    args, kwargs = send.call_args
    delivery_id = kwargs['metadata']['idempotency_key']
    assert str(UUID(delivery_id)) == delivery_id and UUID(delivery_id).version == 4
    assert args[0] == rental.RECIPIENT and kwargs['reply_to']['email'] == form['email']
    assert all(v in args[2] for v in ('04/01/2027','07/01/2027','Test &lt;Client&gt;','Écran &amp; Wi-Fi'))
    for version in (args[2], kwargs['text_content']):
        assert all(v in version for v in ('07 h 00 – 19 h 00', '598 € HT', 'Petit-déjeuner, Service traiteur'))
    assert client.post(endpoint, data=form).status_code == 303 and send.call_count == 1
    with rental.database(host) as db:
        db.execute('UPDATE inquiries SET next_attempt=0')
    send.return_value = {'ok': True}
    with host.app.app_context():
        rental.deliver(host, reference)
        rental.deliver(host, reference)
    assert send.call_count == 2 and send.call_args.kwargs['metadata']['idempotency_key'] == delivery_id
    with rental.database(host) as db:
        assert db.execute('SELECT count(*) FROM inquiries WHERE sent=1').fetchone()[0] == 1
    assert client.get('/admin/location-poissonniere').status_code in (302, 403)
    with client.session_transaction() as state:
        state.update(admin_logged_in=True, admin_role='admin', assist_partner_id='external')
    assert client.get('/admin/location-poissonniere').status_code == 403
    with client.session_transaction() as state:
        state.pop('assist_partner_id',None)
    response = client.get('/admin/location-poissonniere')
    assert response.status_code == 200 and reference in response.text and 'contact@example.test' in response.text
    assert '598 € HT' in response.text and 'Service traiteur' in response.text


def test_tariff_publication_is_private_and_existing_edits_are_preserved(office, monkeypatch):
    client, _ = office
    monkeypatch.setattr(rental, 'today', lambda: date(2027, 2, 1))
    url = '/admin/location-poissonniere'
    with client.session_transaction() as state:
        state.update(admin_logged_in=True, admin_role='admin')
    editor = client.get(url)
    token = re.search(r'name="csrf" value="([^"]+)"', editor.text)[1]
    form = {'csrf': token, 'revision':'0', 'half':'199,50', 'day':'300', 'five':'1250'}
    assert client.post(url, data={**form, 'day':'-1'}).status_code == 400
    assert client.post(url, data=form).status_code == 303
    assert client.post(url, data={**form, 'day':'500'}).status_code == 409
    page = host.app.test_client().get(rental.PATH).text
    assert '199,50 €' in page and '300 €' in page and '1\u202f350 €' in page and '1\u202f250 €' not in page


@pytest.mark.parametrize('slot,count,percent,total', [
    ('day', 1, 0, 35000), ('am', 1, 0, 22000), ('day', 4, 0, 140000),
    ('day', 5, 10, 157500), ('day', 9, 10, 283500), ('day', 10, 15, 297500),
    ('day', 11, 15, 327250), ('am', 9, 0, 198000), ('am', 10, 10, 198000),
    ('pm', 20, 15, 374000),
])
def test_price_for_entire_booking(slot, count, percent, total):
    price = rental.rental_price(rental.pricing_rules(rental.DEFAULT_TARIFFS), slot, count)
    assert price['discount'] == percent and price['total'] == total


def test_legacy_tariffs_use_published_base_for_missing_rates(office):
    with rental.database(host) as db:
        db.execute("""INSERT INTO tariffs VALUES(1, '{"day":"300","five":"1000"}', 3)""")
        amounts, revision = rental.tariff_settings(db)
    assert amounts == {'day':'300', 'half':'220'} and revision == 3


@pytest.mark.parametrize('day,active', [(date(2027, 1, 31), True), (date(2027, 2, 1), False)])
def test_launch_offer_deadline_and_non_cumulative_pricing(monkeypatch, day, active):
    monkeypatch.setattr(rental, 'today', lambda: day)
    rules = rental.public_pricing(rental.DEFAULT_TARIFFS)
    assert bool(rules.get('launch')) == active
    assert rental.rental_price(rules, 'am', 1)['total'] == (17900 if active else 22000)
    assert rental.rental_price(rules, 'day', 5)['total'] == (149500 if active else 157500)
    assert rental.rental_price(rules, 'day', 5)['discount'] == (0 if active else 10)
    assert rental.public_revision(3, rules) == ('3:launch-2027-01-31' if active else '3')


ORIGIN = 'https://www.integraleconnect.com'


def quote_form(client, origin=ORIGIN):
    page = client.get(rental.PATH + '?gclid=test-click', base_url=origin)
    assert page.status_code == 200 and 'room-rental-receipt.js' not in page.text
    fields = {k: re.search(r'name="' + k + r'" value="([^"]+)"', page.text)[1]
              for k in ('csrf', 'quote_ticket')}
    return dict(**fields, kind='quote', name='Test devis', email='contact@example.test', people='8')


def test_quote_without_dates_does_not_reserve_or_price(office, monkeypatch):
    client, send = office
    monkeypatch.setattr(rental.Availability, 'month', Mock(side_effect=AssertionError))
    form = quote_form(client)
    endpoint = rental.PATH + '/demande'
    for changed, expected in (({'csrf':''}, 400), ({'quote_ticket':'invalid'}, 400), ({'website':'spam'}, 400),
                              ({'name':''}, 422), ({'email':'a@b'}, 422), ({'people':'14'}, 422)):
        failure = client.post(endpoint, data={**form, **changed}, base_url=ORIGIN)
        assert failure.status_code == expected
        assert 'room-rental-receipt.js' not in failure.text
        if expected == 422:
            assert 'quote-error' in failure.text
    send.assert_not_called()
    result = client.post(endpoint, data=form, base_url=ORIGIN, follow_redirects=True)
    assert 'Aucune date n’a été réservée' in result.text and 'room-rental-receipt.js' not in result.text
    assert send.call_count == 1 and send.call_args.args[0] == rental.RECIPIENT
    assert 'Demande de devis' in send.call_args.args[1] and 'Dates à préciser' in send.call_args.kwargs['text_content']
    with rental.database(host) as db:
        item = json.loads(db.execute('SELECT details FROM inquiries').fetchone()[0])
    assert item['kind'] == 'quote' and not item['days'] and not item['slot'] and 'price' not in item
    with client.session_transaction() as state:
        state.update(admin_logged_in=True, admin_role='admin')
    inbox = client.get('/admin/location-poissonniere')
    assert 'Devis · Test devis' in inbox.text and 'Aucune date bloquée' in inbox.text


@pytest.mark.parametrize('kind', ['booking', 'quote'])
def test_only_first_confirmation_measures_opted_in_request(office, monkeypatch, kind):
    client, send = office
    monkeypatch.setattr(rental.Availability, 'month', lambda self, month: {'2027-01-04': {'day':'free'}})
    form = quote_form(client)
    if kind == 'booking':
        page = client.get(rental.PATH, base_url=ORIGIN)
        ticket = re.search(r'name="ticket" value="([^"]+)"', page.text)[1]
        form.update(kind='booking', ticket=ticket, days=['2027-01-04'], slot='day', purpose='Atelier')
    form.update(ads_consent='yes', ads_key='gclid', ads_click='sample-click')
    endpoint = rental.PATH + '/demande'
    bad = client.post(endpoint, data={**form, 'email':''}, base_url=ORIGIN)
    assert bad.status_code == 422 and 'room-rental-receipt.js' not in bad.text
    result = client.post(endpoint, data=form, base_url=ORIGIN, follow_redirects=True)
    assert 'room-rental-receipt.js' in result.text and 'data-click="sample-click"' in result.text
    assert 'no-store' in result.headers['Cache-Control'] and 'contact@example.test' not in result.text
    assert 'room-rental-receipt.js' not in client.get(rental.PATH, base_url=ORIGIN).text
    replay = client.post(endpoint, data=form, base_url=ORIGIN, follow_redirects=True)
    assert 'room-rental-receipt.js' not in replay.text
    assert send.call_count == 1 and 'sample-click' not in str(send.call_args)
    with rental.database(host) as db:
        assert 'sample-click' not in db.execute('SELECT details FROM inquiries').fetchone()[0]


@pytest.mark.parametrize('change,headers,origin', [
    ({'ads_consent':''}, {}, ORIGIN), ({'ads_key':'other'}, {}, ORIGIN),
    ({'ads_click':'<script>'}, {}, ORIGIN), ({}, {'DNT':'1'}, ORIGIN),
    ({}, {'Sec-GPC':'1'}, ORIGIN), ({}, {}, 'https://localhost'),
])
def test_quote_privacy_choices_do_not_block_delivery(office, change, headers, origin):
    client, send = office
    form = dict(quote_form(client, origin), ads_consent='yes', ads_key='gclid', ads_click='sample-click')
    result = client.post(rental.PATH + '/demande', data={**form, **change}, headers=headers,
                         base_url=origin, follow_redirects=True)
    assert send.call_count == 1 and 'Aucune date n’a été réservée' in result.text
    assert 'room-rental-receipt.js' not in result.text and 'sample-click' not in result.text
