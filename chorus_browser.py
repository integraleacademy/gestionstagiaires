"""One isolated consultation of the ISF issued-invoices list, with no invoice actions."""
import json
import re
import sys
import time
from urllib.parse import parse_qs, urlsplit

import edof_gmail as mail
from chorus_portal import SIRET, MAX_BYTES, Incomplete, parse_export

PORTAL = 'https://portail.chorus-pro.gouv.fr'
IDP = 'https://idp.chorus-pro.gouv.fr'
CPRO = 'https://cpro.chorus-pro.gouv.fr'
ISSUED = CPRO + '/cpp/rechercheFacturesEmises'
REALM = '/auth/realms/chorus-pro/'
CRITERIA = '#GDP_RechercheDemandePaiement_Criteres_'
RESULTS = '#GDP_Recherche_Resultats_Conteneur'


class Stop(Exception):
    pass


class ChorusMail:
    senders = ('ne-pas-repondre@chorus-pro.gouv.fr',)
    domain = 'chorus-pro.gouv.fr'

    @staticmethod
    def parse(subjects, texts):
        if len(subjects) != 1:
            return None
        subject = mail.normal_text(subjects[0]).replace('’', "'")
        if not (subject.startswith("aife - service d'authentification") and 'chorus pro' in subject
                and 'code' in subject and not re.search(r'reinitialis|reset|mot de passe|password', subject)):
            return None
        matches = set()
        for value in texts:
            value = mail.normal_text(value).replace('’', "'")
            matches.update(re.findall(
                r"\b(?:authentication code|code d'authentification|code d'acces|code de securite)"
                r"(?: est| is)?\s*:\s*([0-9]{6})\b", value))
        return next(iter(matches)) if len(matches) == 1 else None


class Inbox(mail.GmailCodes):
    """Use only the existing read-only grant. Never change EDOF credentials or sessions."""
    issuer = ChorusMail

    def __init__(self, account, token):
        if not re.fullmatch(r'[a-z0-9._%+-]+@[a-z0-9.-]+', account):
            raise Stop('mail')
        self.recipient = account
        self.headers = {'Authorization': 'Bearer ' + token}
        self.baseline = set(self.list_ids(time.time() - 180))


def origin(url):
    u = urlsplit(url)
    return u.scheme + '://' + u.netloc


def auth_form(page, *, second=False):
    u = urlsplit(page.url)
    if origin(page.url) != IDP or not u.path.startswith(REALM):
        raise Stop('login')
    if not second:
        params = parse_qs(u.query)
        if params.get('redirect_uri') != [PORTAL + '/navpage.do']:
            raise Stop('login')
    form = page.locator('form:visible').filter(has=page.locator(
        'input:not([type=hidden]):visible' if second else 'input[type=password]:visible'))
    if form.count() != 1:
        raise Stop('login')
    if form.evaluate("el => el.method.toLowerCase()") != "post":
        raise Stop('login')
    target = form.evaluate("el => el.action")
    if origin(target) != IDP or not urlsplit(target).path.startswith(REALM + 'login-actions/authenticate'):
        raise Stop('login')
    return form


def login(page, config):
    from playwright.sync_api import TimeoutError as BrowserTimeout

    page.goto(PORTAL + '/aife_csm', wait_until='domcontentloaded')
    page.locator('#login_button').click()
    page.locator('input[type=password]:visible').wait_for()
    form = auth_form(page)
    inbox = Inbox(config['account'], config['access'])
    form.locator('input:is([type=email],[type=text],[name=username]):visible').fill(config['account'])
    form.locator('input[type=password]:visible').fill(config['password'])
    started = int(time.time())  # provider timestamps may have one-second precision
    form.get_by_role('button', name=re.compile(r'^(?:se connecter|connexion|log in|sign in)$', re.I)).click()
    # OTP is expected at each new login. No password retry, session extraction or replay.
    page.wait_for_function("""() => location.host === 'portail.chorus-pro.gouv.fr'
        || document.querySelector('#submit') && !document.querySelector('input[type=password]')
        || document.querySelector('[role=alert], .fr-alert--error, .alert-error')""", timeout=25000)
    if origin(page.url) == IDP:
        if page.locator('input[type=password]:visible').count():
            raise Stop('credentials')
        form = auth_form(page, second=True)
        field = form.locator('input:not([type=hidden],[type=checkbox],[type=submit],[type=button]):visible')
        if field.count() != 1 or form.locator('#submit').count() != 1:
            raise Stop('otp')
        code = inbox.wait_for_code(started, timeout=70)
        form = auth_form(page, second=True)
        try:
            # The IdP can enable submission from its keyboard validation
            # handler. Send the six digits once, in the verified form.
            field.press_sequentially(code, delay=45, timeout=8000)
            if origin(page.url) == IDP and form.locator('#submit').count():
                if form.locator('#submit').is_disabled():
                    field.press('Tab', timeout=3000)
                form = auth_form(page, second=True)
                form.locator('#submit').click(timeout=15000)
        except BrowserTimeout:
            if origin(page.url) == IDP:
                raise Stop('otp_submit') from None
    try:
        page.wait_for_url(PORTAL + '/**', wait_until='domcontentloaded', timeout=35000)
    except BrowserTimeout:
        raise Stop('otp_redirect' if origin(page.url) == IDP else 'portal_return') from None
    # The account menu is responsive and may be hidden or absent. The
    # authenticated invoice search below is the authoritative access check.
    # Allow the portal to finish its SSO redirects before following its link.
    try:
        page.locator('#profile-dropdown, a[href="' + ISSUED + '"]').first.wait_for(
            state='attached', timeout=12000)
    except BrowserTimeout:
        if origin(page.url) != PORTAL:
            raise Stop('portal_return') from None


def check_search(page):
    if (origin(page.url) != CPRO or urlsplit(page.url).path != urlsplit(ISSUED).path
            or not page.locator(CRITERIA + 'Destinataire_Tous').is_checked()
            or not page.locator('#GDP_SaisieFacture_Entete_Reference_TypeFacture_Facture').is_checked()
            or page.locator('#GDP_SaisieFacture_Entete_Reference_TypeFacture_Avoir').is_checked()
            or any(page.locator(CRITERIA + name).input_value().strip()
                   for name in ('PeriodeEmission_Du', 'PeriodeEmission_Au', 'NumeroFacture'))
            or not page.locator(CRITERIA + 'Fournisseur option:checked').inner_text().strip().startswith(SIRET + ' -')):
        raise Stop('scope')


def read_invoices(page):
    from playwright.sync_api import TimeoutError as BrowserTimeout

    # The portal's official deep link uses the SSO session we just opened.
    page.goto(ISSUED, wait_until='domcontentloaded')
    try:
        page.locator(CRITERIA + 'BoutonRechercher').wait_for()
    except BrowserTimeout:
        raise Stop('signed_out' if origin(page.url) in (IDP, PORTAL) else 'invoices_page') from None
    if origin(page.url) != CPRO:
        raise Stop('scope')
    english = page.get_by_role('button', name=re.compile('English language', re.I))
    if english.count():
        english.first.click()
        page.get_by_role('button', name=re.compile('Langue française', re.I)).click()
        page.get_by_role('button', name='Rechercher', exact=True).first.wait_for()
    # Chorus positions the native radio outside the viewport. Only its
    # associated label is on screen. The click posts and rebuilds the form.
    all_recipients = page.locator(CRITERIA + 'Destinataire_Tous')
    if not all_recipients.is_checked():
        label = page.locator('label[for="' + CRITERIA[1:] + 'Destinataire_Tous"]:visible')
        if label.count() != 1:
            raise Stop('scope')
        label.click()
    # Both filter controls can refresh the search form. Settle the updated DOM
    # before selecting the issuer, then verify every criterion again on results.
    page.wait_for_load_state('load')
    page.wait_for_function("() => !window.jQuery || !window.jQuery.active", timeout=12000)
    if not all_recipients.is_checked():
        raise Stop('scope')
    supplier = page.locator(CRITERIA + 'Fournisseur')
    options = [label for label in supplier.locator('option').all_text_contents()
               if label.strip().startswith(SIRET + ' -')]
    if len(options) != 1:
        raise Stop('scope')
    if not supplier.locator('option:checked').inner_text().strip().startswith(SIRET + ' -'):
        supplier.select_option(label=options[0].strip())
    page.wait_for_load_state('load')
    page.wait_for_function("() => !window.jQuery || !window.jQuery.active", timeout=12000)
    check_search(page)
    page.locator(CRITERIA + 'BoutonRechercher').click()
    results = page.locator(RESULTS)
    try:
        results.locator('#SyntheseDemandePaiement_Resultat_tableau').wait_for()
    except BrowserTimeout:
        raise Stop('results') from None
    check_search(page)
    counts = re.findall(r'lignes?\s+par\s+page\s*\(\s*([\d\s]+)\s+ligne', results.inner_text(), re.I)
    if not counts or len(set(counts)) != 1:
        raise Incomplete
    expected = int(''.join(counts[0].split()))
    try:
        with page.expect_download(timeout=40000) as event:
            results.get_by_role('link', name=re.compile(r'Exporter les résultats', re.I)).click()
    except BrowserTimeout:
        raise Stop('download') from None
    export = event.value
    path = export.path()
    if origin(export.url) != CPRO or not path or path.stat().st_size > MAX_BYTES:
        raise Incomplete
    return parse_export(path.read_bytes(), expected=expected)


def run(config):
    from playwright.sync_api import sync_playwright
    stage = 'browser'
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(locale='fr-FR', timezone_id='Europe/Paris', viewport={'width': 1440, 'height': 950},
                                      service_workers='block', accept_downloads=True)
            def guard(route):
                req = route.request
                site = origin(req.url)
                allowed = site in (PORTAL, IDP, CPRO) and req.method in ('GET', 'POST', 'HEAD', 'OPTIONS')
                if site == CPRO and req.method == 'POST':
                    path = urlsplit(req.url).path
                    allowed = path == '/cpp/rechercheFacturesEmises' or 'saml' in path.lower()
                if not allowed:
                    return route.abort()
                return route.continue_()
            ctx.route('**/*', guard)
            page = ctx.new_page()
            page.set_default_timeout(30000)
            stage = 'login'
            login(page, config)
            stage = 'search'
            # The portal opens Factures émises in a separate tab.
            invoices_page = ctx.new_page()
            invoices_page.set_default_timeout(30000)
            items, skipped = read_invoices(invoices_page)
            ctx.close()
            browser.close()
            return dict(invoices=items, skipped=skipped)
    except Incomplete:
        return {'error': 'export'}
    except mail.GmailError as exc:
        return {'error': 'otp' if exc.code in ('gmail_messages_ambiguous', 'gmail_code_missing') else 'mail'}
    except Stop as exc:
        return {'error': str(exc)}
    except Exception:
        return {'error': stage}


if __name__ == '__main__':
    # The parent supplies a single-use job over a private pipe, never in argv.
    print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=True))
