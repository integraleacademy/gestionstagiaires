"""One daily Chorus Pro consultation, claimed on disk across Gunicorn restarts."""
import base64
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
from uuid import uuid4
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
import chorus_portal as portal
from cpf_provider import on_production_service
import edof_gmail as mail

PARIS = ZoneInfo('Europe/Paris')
HOUR = 7
TIMEOUT = 240
NAME = 'chorus_portal_worker'
ERRORS = {
    'credentials': 'Connexion refusée. Vérifiez le mot de passe Chorus Pro pour reprendre la synchronisation.',
    'login': 'Connexion non confirmée. Vérifiez votre accès au portail avant de relancer.',
    'otp': 'Le code de connexion n’a pas pu être validé. Vérifiez la réception du courriel Chorus Pro.',
    'otp_submit': 'Le formulaire Chorus Pro n’a pas permis de valider le code reçu.',
    'otp_redirect': 'Chorus Pro n’a pas confirmé le retour au portail après la saisie du code.',
    'portal_return': 'La redirection vers le portail Chorus Pro n’a pas abouti.',
    'signed_out': 'Le service Factures émises demande à nouveau une connexion.',
    'invoices_page': 'Le service Factures émises n’a pas affiché le formulaire de recherche.',
    'mail': 'Vérifiez la connexion Gmail dans Intégrale EDOF.',
    'search': 'La recherche des factures émises n’a pas abouti sur Chorus Pro.',
    'results': 'Chorus Pro n’a pas affiché le tableau des factures émises.',
    'download': 'Le téléchargement du relevé Chorus Pro n’a pas abouti.',
    'scope': 'La recherche pour Intégrale Sécurité Formations n’a pas pu être vérifiée.',
    'export': 'L’export Chorus Pro est incomplet ou incompatible. Les données précédentes restent disponibles.',
    'timeout': 'Le portail n’a pas répondu dans le délai prévu.',
    'browser': 'Le navigateur de synchronisation est indisponible.',
    'interrupted': 'La consultation a été interrompue. Vous pouvez la relancer.',
    'failed': 'Synchronisation interrompue. Les données précédentes restent disponibles.',
}
PAUSE = {'credentials', 'login'}


def control(db):
    return db.execute('SELECT * FROM portal_control WHERE id=1').fetchone()


def cipher(host):
    secret = host.app.secret_key
    if not mail.connector_key(secret):
        raise InvalidToken
    key = hmac.new(secret.encode(), b'chorus-portal-credentials-v1', sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def account():
    return os.environ.get('EDOF_EFP_USERNAME', '').strip().lower()


def mailbox(host):
    key = mail.connector_key(host.app.secret_key)
    if not (on_production_service() and account() and key and mail.oauth_configured()):
        return None
    try:
        return mail.Vault('/data', key).get('gmail')
    except (OSError, sqlite3.Error):
        return None  # The manual ledger is independent of the Gmail connector.


def can_manage(host):
    return host._is_super_admin_session() and on_production_service()


def worker_ready(host):
    worker = host.app.extensions.get(NAME)
    return bool(worker and worker['thread'].is_alive())


def view(host, db, rows):
    items = portal.annotate(db, rows)
    state = control(db)
    admin = can_manage(host)
    data = dict(enabled=bool(state['sealed']), busy=bool(state['job'] or state['requested']),
                success=state['success'], source=state['source'], hour=HOUR,
                error=ERRORS.get(state['error'], ''), paused=state['error'] in PAUSE,
                retry=bool(state['sealed'] and state['error'] != 'credentials'),
                manage=admin, worker=worker_ready(host))
    if admin:
        data.update(items=items, changes=state['changes'], skipped=state['skipped'],
                    account=account(), mailReady=bool(mailbox(host)))
    return data


def command(host, db, data):
    from billing_chorus import Invalid
    action = data.get('action')
    db.execute('BEGIN IMMEDIATE')
    state = control(db)
    if state['job']:
        raise Invalid('Une consultation est en cours. Attendez la fin de la vérification.', 409)
    if action == 'disconnect':
        db.execute('PRAGMA secure_delete=ON')
        db.execute('UPDATE portal_control SET sealed=NULL, requested=0, error=NULL WHERE id=1')
        return
    if not worker_ready(host):
        raise Invalid('Le service de synchronisation n’est pas démarré.', 503)
    if state['requested']:
        raise Invalid('Une consultation est déjà programmée.', 409)
    if state['attempt'] and datetime.now(timezone.utc) - datetime.fromisoformat(state['attempt']) < timedelta(minutes=5):
        raise Invalid('Patientez cinq minutes entre deux connexions à Chorus Pro.', 429)
    if action == 'connect':
        password = data.get('password')
        if not isinstance(password, str) or not 1 <= len(password) <= 512 or '\x00' in password:
            raise Invalid('Indiquez le mot de passe Chorus Pro.')
        if data.get('consent') is not True or data.get('account') != account() or not mailbox(host):
            raise Invalid('Confirmez l’adresse et l’accès à la boîte Gmail associée à Intégrale EDOF.')
        sealed = cipher(host).encrypt(json.dumps([account(), password]).encode())
        db.execute('UPDATE portal_control SET sealed=?, requested=1, error=NULL WHERE id=1', (sealed,))
    elif action == 'sync' and state['sealed'] and state['error'] != 'credentials':
        db.execute('UPDATE portal_control SET requested=1, error=NULL WHERE id=1')
    else:
        raise Invalid('Configurez la connexion Chorus Pro avant la synchronisation.')
    db.commit()
    host.app.extensions[NAME]['wake'].set()


def claim(db, now):
    db.execute('BEGIN IMMEDIATE')
    state = control(db)
    if state['job']:
        if now - datetime.fromisoformat(state['attempt']) > timedelta(seconds=TIMEOUT + 180):
            db.execute("UPDATE portal_control SET job=NULL, error='interrupted' WHERE id=1")
        return
    if not state['sealed'] or state['error'] in PAUSE:
        return
    local = now.astimezone(PARIS)
    today = local.date().isoformat()
    if not state['requested'] and (local.hour < HOUR or state['last_auto'] == today):
        return
    job = uuid4().hex
    # Reserve the Paris calendar date before connecting. A crash or failed OTP
    # cannot cause a second unattended sign-in on that day.
    db.execute('UPDATE portal_control SET job=?,requested=0,attempt=?,last_auto=?,error=NULL WHERE id=1',
               (job, now.isoformat(), today))
    return job, state['sealed']


def fetch(host, sealed):
    try:
        username, password = json.loads(cipher(host).decrypt(sealed))
        if not username or username != account():
            return {'error': 'credentials'}
    except (InvalidToken, ValueError):
        return {'error': 'credentials'}
    saved = mailbox(host)
    if not saved:
        return {'error': 'mail'}
    token = mail.token_request({'grant_type': 'refresh_token', 'refresh_token': saved['refresh_token']})
    access = token.get('access_token')
    if not access or (token.get('scope') and mail.SCOPE not in token['scope'].split()):
        return {'error': 'mail'}
    profile = mail.google_json('GET', mail.GMAIL_URL + '/profile', headers={'Authorization': 'Bearer ' + access})
    if profile.get('emailAddress', '').strip().lower() != username:
        return {'error': 'mail'}
    # No app secrets, private database keys or refresh tokens in the browser process.
    with tempfile.TemporaryDirectory(prefix='chorus-read-') as tmp:
        env = {k: os.environ[k] for k in ('PATH', 'LANG', 'HOME', 'PLAYWRIGHT_BROWSERS_PATH') if k in os.environ}
        env.update(TMPDIR=tmp, PYTHONDONTWRITEBYTECODE='1')
        process = subprocess.Popen([sys.executable, str(Path(__file__).with_name('chorus_browser.py'))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, env=env, start_new_session=True)
        try:
            out, _ = process.communicate(json.dumps(dict(account=username, password=password, access=access)), timeout=TIMEOUT)
            if process.returncode == 0 and len(out) < 3 * portal.MAX_BYTES:
                return json.loads(out)
            return {'error': 'browser'}
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()


def tick(host):
    from billing_chorus import database, now
    with database(host) as db:
        work = claim(db, datetime.now(timezone.utc))
    if not work:
        return
    job, sealed = work
    try:
        result = fetch(host, sealed)
        if 'error' not in result:
            with database(host) as db:
                db.execute('BEGIN IMMEDIATE')
                if control(db)['job'] == job:
                    portal.publish(db, (result['invoices'], result['skipped']), now(), 'portal')
                    host.app.logger.info('CHORUS consultation terminée, %d factures', len(result['invoices']))
            return
        error = result['error'] if result['error'] in ERRORS else 'failed'
    except mail.GmailError:
        error = 'mail'
    except portal.Incomplete:
        error = 'export'
    except subprocess.TimeoutExpired:
        error = 'timeout'
    except Exception:
        error = 'failed'
    with database(host) as db:
        db.execute('UPDATE portal_control SET job=NULL,error=? WHERE job=?', (error, job))
    host.app.logger.warning('CHORUS consultation interrompue (%s)', error)


def start_worker(host):
    if not on_production_service() or NAME in host.app.extensions:
        return
    stop, wake = threading.Event(), threading.Event()

    def loop():
        while not stop.is_set():
            wake.clear()
            try:
                tick(host)
            except Exception:
                host.app.logger.error('CHORUS contrôle du suivi indisponible')
            wake.wait(60)

    thread = threading.Thread(target=loop, name=NAME, daemon=True)
    host.app.extensions[NAME] = dict(thread=thread, stop=stop, wake=wake)
    thread.start()
