"""Only synthetic invoices, messages and sign-in forms are used in these tests."""
import base64
import csv
from datetime import datetime, timezone
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import app as host
import billing_chorus as billing
import chorus_browser as browser
import chorus_portal as portal
import chorus_sync as sync
import edof_gmail as mail

ACCOUNT = 'ecole@example.test'
BASE = billing.BASE
HEADERS = {'X-Chorus': '1'}
STAMP = '2026-09-10T08:30:00+00:00'


def invoice(**updates):
    values = dict(id='12345', supplier=portal.SIRET, type='Facture', currency='Euro européen',
                  status='Mise à disposition du destinataire', number='FV-1', total='1200.4',
                  recipient='Ville Test', siret='12345678900010', issued='08/09/2026',
                  deposited='09/09/2026', statusDate='10/09/2026', commitment='BC-10')
    return {**values, **updates}


def export(*rows):
    buf = StringIO()
    writer = csv.writer(buf, delimiter=';')
    writer.writerow([*portal.COLUMNS.values(), 'Coordonnées bancaires'])
    for item in rows:
        writer.writerow([*(item.get(k, '') for k in portal.COLUMNS), 'never-stored-bank-value'])
    return buf.getvalue().encode('utf-8-sig')


def local(**updates):
    return dict({'id': 'local1', 'number': 'FV-1', 'issued': '2026-09-08', 'total': 120040,
                 'document': True, 'siret': '12345678900010', 'notes': 'Note interne',
                 'paid': 100, 'payment': 'partially_paid', 'deposited': '2026-09-10'}, **updates)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(host, 'PERSIST_DIR', str(tmp_path))
    monkeypatch.setattr(host.app, 'secret_key', 'private-test-placeholder-' * 2)
    monkeypatch.setattr(host, '_financing_partner_module_enabled', lambda: True)
    monkeypatch.setattr(sync, 'on_production_service', lambda: True)
    monkeypatch.setattr(sync, 'mailbox', lambda _: {'refresh_token': 'not-returned'})
    monkeypatch.setattr(sync, 'account', lambda: ACCOUNT)
    monkeypatch.setitem(host.app.extensions, sync.NAME, dict(thread=SimpleNamespace(is_alive=lambda: True),
                                                            wake=threading.Event()))
    c = host.app.test_client()
    with c.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role='admin')
    return c


def command(c, **changes):
    body = dict(action='connect', consent=True, password='synthetic-only', account=ACCOUNT)
    return c.post(BASE + '/portal/command', headers=HEADERS, json={**body, **changes})


def seed(c, *items):
    return c.post(BASE + '/portal/initial', headers=HEADERS,
                  data={'export': (BytesIO(export(*items)), 'export.csv')})


def test_export_preserves_dates_comments_and_skips_non_deposits():
    items, skipped = portal.parse_export(export(invoice(status='Rejetée', comment='Pièce ; absente\nMerci'),
        invoice(id='2', status='Brouillon', issued=''), invoice(id='3', status='Supprimée', issued='')), 3)
    assert len(items) == 1 and skipped == 2
    assert (items[0]['statusDate'], items[0]['deposited']) == ('2026-09-10', '2026-09-09')
    assert items[0]['category'] == 'rejected' and items[0]['message'] == 'Pièce ; absente Merci'
    assert items[0]['total'] == 120040 and 'bank-value' not in json.dumps(items)


@pytest.mark.parametrize('bad', [
    {'supplier': '12345678900010'}, {'id': ''}, {'currency': 'USD'}, {'type': 'Avoir'},
    {'issued': '31/02/2026'}, {'total': '1.0001'}, {'number': ''}, {'status': ''}, {'deposited': ''},
])
def test_bad_row_cancels_the_batch(bad):
    with pytest.raises(portal.Incomplete):
        portal.parse_export(export(invoice(id='2'), invoice(**bad)))


def test_count_and_id_checks():
    for source in (export(invoice()), export(invoice(), invoice()), b'bad;csv', b''):
        with pytest.raises(portal.Incomplete):
            portal.parse_export(source, 2)


def test_overlay_preserves_every_internal_field_and_history(client):
    with billing.database(host) as db:
        db.execute('INSERT INTO tracking(id,details,created) VALUES(?,?,?)', ('local1',json.dumps(local()), STAMP))
    assert seed(client, invoice(status='Mise en paiement'), invoice(id='2', number='FV-2')).status_code == 200
    assert seed(client, invoice()).status_code == 409
    resp = client.get(BASE)
    assert 'no-store' in resp.headers['Cache-Control']
    row = resp.json['rows'][0]
    assert row['portal']['category'] == 'payment' and row['portal']['trackingId'] == 'local1'
    assert row['deposited'] == '2026-09-10' and row['portal']['deposited'] == '2026-09-09'
    assert row['paid'] == 100 and row['payment'] == 'partially_paid' and row['revision'] == 1
    assert row['notes'] == 'Note interne' and len(resp.json['portal']['items']) == 2
    assert b'not-returned' not in resp.data and b'bank-value' not in resp.data
    assert client.post(BASE+'/local1', headers=HEADERS, json=dict(section='comment', revision=1, comment='Suivi')).status_code == 200
    assert client.get(BASE+'/local1/history').json['items'][0]['comment'] == 'Suivi'
    assert len(client.get(BASE+'/portal/history/12345').json['items']) == 1


@pytest.mark.parametrize('values', [dict(siret='12345678900000'), dict(total=120041), dict(state='draft'),
                                    dict(issued='2026-09-07'), dict(siret=''), dict(commitment='OTHER')])
def test_conflicting_matches_are_not_linked(client, values):
    with billing.database(host) as db:
        portal.publish(db, portal.parse_export(export(invoice())), STAMP, 'initial')
        row = local(**values)
        remote = portal.annotate(db, [row])
        assert remote[0]['portalConflict'] and 'portal' not in row


def test_only_unique_matches_with_identical_invoice_values(client):
    with billing.database(host) as db:
        portal.publish(db, portal.parse_export(export(invoice())), STAMP, 'initial')
        row = local(siret='', commitment='BC-10')
        assert portal.annotate(db, [row])[0]['trackingId'] == 'local1'
        assert portal.annotate(db, [local(), local(id='local2')])[0]['portalConflict']
        assert 'trackingId' not in portal.annotate(db, [local(number='FV1')])[0]
        portal.publish(db, portal.parse_export(export(invoice(), invoice(id='2'))), STAMP, 'portal')
        assert all(i['portalConflict'] for i in portal.annotate(db, [local()]))


def test_outdated_status_rolls_back_even_after_other_updates(client):
    original = portal.parse_export(export(invoice(),invoice(id='2', number='B')))
    with billing.database(host) as db:
        portal.publish(db, original, STAMP, 'portal')
    with pytest.raises(portal.Incomplete), billing.database(host) as db:
        batch = portal.parse_export(export(invoice(status='Rejetée'), invoice(id='2', number='B', statusDate='09/09/2026')))
        portal.publish(db, batch, '2026-09-11', 'portal')
    with billing.database(host) as db:
        assert len(portal.history(db,'12345')) == 1
        assert sync.control(db)['success'] == STAMP
        portal.publish(db, original, '2026-09-12', 'portal')
        assert len(portal.history(db, '12345')) == 1
        portal.publish(db, portal.parse_export(export(invoice(status='Suspendue'))), '2026-09-13', 'portal')
        assert len(portal.history(db,'12345')) == 2


def test_connection_is_opt_in_encrypted_and_separate_from_edof(client, tmp_path):
    assert command(client, consent=False).status_code == 400
    assert command(client, account='another@example.test').status_code == 400
    assert command(client).status_code == 200
    assert b'synthetic-only' not in (tmp_path/'chorus.sqlite3').read_bytes()
    response = client.get(BASE)
    assert response.json['portal']['enabled'] and response.json['portal']['busy']
    assert b'synthetic-only' not in response.data
    assert seed(client, invoice()).status_code == 409
    assert command(client, action='disconnect').status_code == 200
    with billing.database(host) as db:
        assert sync.control(db)['sealed'] is None


@pytest.mark.parametrize('role', ['viewer','secretary'])
def test_private_controls(client, role):
    with client.session_transaction() as auth:
        auth['admin_role'] = role
    assert command(client).status_code == 403
    assert seed(client, invoice()).status_code == 403
    assert client.get(BASE+'/portal/history/12345').status_code == 403
    assert 'account' not in client.get(BASE).json['portal']


def test_cross_origin_and_partner_blocks(client):
    assert client.post(BASE+'/portal/command',json={}).status_code == 403
    assert client.post(BASE+'/portal/command',json={},headers={**HEADERS, 'Sec-Fetch-Site':'cross-site'}).status_code == 403
    with client.session_transaction() as auth:
        auth['assist_partner_id'] = 'another'
    assert client.get(BASE).status_code == 403 and command(client).status_code == 403


@pytest.mark.parametrize('start', ('2026-12-15T06:00:00+00:00','2027-03-28T05:00:00+00:00','2027-10-31T06:00:00+00:00'))
def test_paris_daily_claim_across_restarts(client, start):
    at = datetime.fromisoformat(start)
    with billing.database(host) as db:
        assert not sync.claim(db, at)
    assert command(client).status_code == 200
    with billing.database(host) as db:
        db.execute('UPDATE portal_control SET requested=0')
    with billing.database(host) as db:
        assert not sync.claim(db, at - sync.timedelta(seconds=1))
    with billing.database(host) as db:
        assert sync.claim(db, at)
    with billing.database(host) as db:
        assert not sync.claim(db, at + sync.timedelta(hours=2))
    with billing.database(host) as db:
        assert not sync.claim(db, at + sync.timedelta(hours=3))
    with billing.database(host) as db:
        assert sync.claim(db, at + sync.timedelta(days=1))


def test_error_leaves_records_and_no_automatic_credentials_retry(client, monkeypatch):
    assert seed(client, invoice()).status_code == 200
    assert command(client).status_code == 200
    fetch = Mock(return_value={'error':'credentials'})
    monkeypatch.setattr(sync, 'fetch', fetch)
    sync.tick(host)
    sync.tick(host)
    with billing.database(host) as db:
        assert not sync.claim(db, datetime.now(timezone.utc)+sync.timedelta(days=1))
        assert sync.control(db)['source'] == 'initial'
        assert len(portal.annotate(db, [])) == 1
    assert fetch.call_count == 1
    state = client.get(BASE).json['portal']
    assert state['paused'] and not state['retry']


def test_manual_resume_without_resubmitting_credentials(client, monkeypatch):
    assert command(client).status_code == 200
    with billing.database(host) as db:
        db.execute("UPDATE portal_control SET requested=0, attempt=?, error='login'", (STAMP,))
        original = sync.control(db)['sealed']
    state = client.get(BASE).json['portal']
    assert state['paused'] and state['retry']
    assert client.post(BASE+'/portal/command', headers=HEADERS, json={'action':'sync'}).status_code == 200
    with billing.database(host) as db:
        assert sync.control(db)['sealed'] == original
    items, skipped = portal.parse_export(export(invoice()))
    fetch = Mock(return_value=dict(invoices=items, skipped=skipped))
    monkeypatch.setattr(sync, 'fetch', fetch)
    sync.tick(host)
    sync.tick(host)
    state = client.get(BASE).json['portal']
    assert state['source'] == 'portal' and not state['paused'] and not state['error']
    assert fetch.call_count == 1


def test_one_complete_consultation(client, monkeypatch):
    assert command(client).status_code == 200
    items, skipped = portal.parse_export(export(invoice()))
    fetch = Mock(return_value=dict(invoices=items,skipped=skipped))
    monkeypatch.setattr(sync, 'fetch', fetch)
    sync.tick(host)
    sync.tick(host)
    assert fetch.call_count == 1
    assert command(client,action='sync').status_code == 429
    result = client.get(BASE).json['portal']
    assert result['items'] == items and not result['busy'] and result['source'] == 'portal'


@pytest.mark.parametrize('case', ['ok', 'wrong domain', 'other sender', 'stale', 'other account', 'several'])
def test_only_fresh_mail_for_this_portal_and_account(case):
    subject = "AIFE - Service d'authentification Chorus Pro access code"
    body = 'Here is the authentication code: 123456.'
    if case == 'several':
        body += ' Authentication code: 456789.'
    name = 'emploi.gouv.fr' if case == 'wrong domain' else browser.ChorusMail.domain
    headers = {'From':'no-reply@emploi.gouv.fr' if case == 'other sender' else browser.ChorusMail.senders[0],
               'To':ACCOUNT if case != 'other account' else 'someone@example.org', 'Subject':subject,
               'Authentication-Results': 'mx.google.com; dkim=pass header.i=@' + name}
    message = dict(internalDate=int(time.time()*1000), payload=dict(mimeType='text/plain',
        headers=[dict(name=k,value=v) for k,v in headers.items()], body={'data':base64.urlsafe_b64encode(body.encode()).decode()}))
    start = time.time() + (5 if case == 'stale' else -5)
    assert not mail.extract_code(message, ACCOUNT, start)
    assert mail.extract_code(message, ACCOUNT, start, issuer=browser.ChorusMail) == ('123456' if case == 'ok' else None)


@pytest.mark.parametrize('responsive', (False, True))
def test_chromium_issued_invoice_search_and_csv(monkeypatch, responsive):
    pw = pytest.importorskip('playwright.sync_api')
    with pw.sync_playwright() as runtime:
        exe = os.getenv('EDOF_TEST_CHROMIUM')
        if not exe and not Path(runtime.chromium.executable_path).exists():
            pytest.skip('Chromium unavailable')
        launch = runtime.chromium.launch(executable_path=exe)
        ctx = launch.new_context(locale='fr-FR', service_workers='block', accept_downloads=True)
        page = ctx.new_page()
        page.set_default_timeout(3000)
        gate = browser.IDP + browser.REALM
        signin = gate+'protocol/openid-connect/auth?redirect_uri='+browser.PORTAL+'/navpage.do'
        action = gate+'login-actions/authenticate'
        prefix = browser.CRITERIA[1:]
        search = f'''<input type="radio" style="position:absolute;left:-10000px" id="{prefix}Destinataire_Tous">
         <label for="{prefix}Destinataire_Tous">Toutes structures
          <span>La page se rechargera après sélection de la case à cocher</span></label>
         <select id="{prefix}Fournisseur"><option>Tous</option><option>
             {portal.SIRET} - École
         </option></select>
         <input id="{prefix}PeriodeEmission_Du"><input id="{prefix}PeriodeEmission_Au"><input id="{prefix}NumeroFacture">
         <input type="checkbox" checked id="GDP_SaisieFacture_Entete_Reference_TypeFacture_Facture">
         <input type="checkbox" id="GDP_SaisieFacture_Entete_Reference_TypeFacture_Avoir">
         <button id="{prefix}BoutonRechercher" onclick="document.querySelector('section').hidden=false">Rechercher</button>
         <section hidden id="{browser.RESULTS[1:]}">50 lignes par page (1 ligne(s))
         <table id="SyntheseDemandePaiement_Resultat_tableau"><tr><td>Résultats</td></tr></table>
         <a href="{browser.ISSUED}?export">Exporter les résultats</a></section>'''
        routes = {
            browser.PORTAL+'/aife_csm': f'<a id="login_button" href="{signin}">Se connecter</a>',
            signin: f'<form method="post" action="{action}"><input type="text"><input type="password"><button>Log In</button></form>',
            action: f'<form method="post" action="{action}?confirm"><input type="text"><button id="submit">Valider</button></form>',
            action+'?confirm': f'<script>location.replace("{browser.PORTAL}/navpage.do")</script>',
            browser.PORTAL+'/navpage.do': '<button id="profile-dropdown">Profil</button>',
            browser.ISSUED: search,
        }
        if responsive:
            routes[action] = f'''<form method="post" action="{action}?confirm">
                <input type="text" onkeyup="document.querySelector('#submit').disabled=this.value.length!==6">
                <button disabled id="submit">Valider</button></form>'''
            routes[browser.PORTAL+'/navpage.do'] = f'''<button hidden id="profile-dropdown">Profil</button>
                <a target="_blank" href="{browser.ISSUED}">Factures émises</a>'''
        seen=[]
        def intercept(route):
            url = route.request.url
            seen.append(url)
            if url == browser.ISSUED+'?export':
                return route.fulfill(content_type='text/csv', headers={'Content-Disposition':'attachment; filename=test.csv'},body=export(invoice()))
            if url in routes:
                return route.fulfill(content_type='text/html;charset=utf-8',body=routes[url])
            route.abort()
        ctx.route('**/*', intercept)
        monkeypatch.setattr(browser,'Inbox',lambda *a:SimpleNamespace(wait_for_code=lambda *a,**kw:'123456'))
        browser.login(page, dict(account=ACCOUNT, password='test',access='example'))
        items, _ = browser.read_invoices(ctx.new_page() if responsive else page)
        assert items[0]['number'] == 'FV-1' and set(seen) <= set(routes) | {browser.ISSUED+'?export'}
        launch.close()


def test_dashboard_shows_state_without_changing_internal_payment_or_history(client, tmp_path):
    pw = pytest.importorskip('playwright.sync_api')
    with billing.database(host) as db:
        db.execute('INSERT INTO tracking(id,details,created) VALUES(?,?,?)', ('local1',json.dumps(local()), STAMP))
    assert seed(client, invoice(status='Rejetée',comment='Pièce <absente>'), invoice(id='2', number='FV-2')).status_code == 200
    view = client.get('/admin/sessions/facturation?view=chorus')
    assert view.status_code == 200
    payload = client.get(BASE).json
    with pw.sync_playwright() as runtime:
        exe = os.getenv('EDOF_TEST_CHROMIUM')
        if not exe and not Path(runtime.chromium.executable_path).exists():
            pytest.skip('Chromium unavailable')
        launch = runtime.chromium.launch(executable_path=exe)
        page = launch.new_page(viewport={'width':1400, 'height':900})
        page.set_default_timeout(4000)
        errors=[]
        page.on('pageerror', lambda e: errors.append(str(e)))
        def intercept(route):
            from urllib.parse import urlsplit
            path = urlsplit(route.request.url).path
            if path == '/':
                # Render the actual Jinja page with unrelated global JS offline.
                return route.fulfill(content_type='text/html;charset=utf-8',body=view.data)
            if path == BASE:
                return route.fulfill(json=payload)
            if path.endswith('/history'):
                return route.fulfill(json={'ok':True, 'items':[], 'revision':1})
            if path.endswith('/chorus.js') or path.endswith('/chorus.css'):
                return route.fulfill(path=Path(path[1:]))
            if path.endswith('.css'):
                return route.fulfill(content_type='text/css',body='')
            if path.endswith('.js'):
                return route.fulfill(content_type='application/javascript',body='')
            return route.abort()
        page.route('**/*',intercept)
        page.goto('http://localhost/')
        page.get_by_text('Factures du portail (2)').wait_for()
        assert 'Pièce <absente>' in page.locator('#ch-rows').inner_text()
        assert 'Partielle' in page.locator('#ch-rows').inner_text()
        assert '09/09/2026' in page.locator('#ch-rows').inner_text()
        page.locator('[data-action="history"]').click()
        assert 'Déposée 10/09/2026' in page.locator('#ch-fields').inner_text()
        page.keyboard.press('Escape')
        page.get_by_text('Factures du portail (2)').click()
        page.locator('#ch-portal-filter').select_option('tracked')
        assert page.locator('.ch-portal-line').count() == 1
        page.get_by_text('Voir dans le suivi').click()
        page.get_by_text('Activer la synchronisation').click()
        assert page.locator('input[type=password]').count() == 1
        page.locator('input[type=password]').fill('synthetic')
        page.keyboard.press('Escape')
        page.wait_for_function("() => !document.querySelector('[name=portalPassword]').value")
        for width in (1340,390):
            page.set_viewport_size(dict(width=width,height=870))
            assert page.locator('#chorus').evaluate('el => el.scrollWidth <= el.clientWidth + 2')
        assert not [e for e in errors if 'chorus' in e.lower()]
        launch.close()
