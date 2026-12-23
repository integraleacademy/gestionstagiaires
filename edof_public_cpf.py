"""Read the public session picker without any EDOF or learner credentials.

One anonymous visit per offer/action, never one per learner or session. Results
are cached independently and cannot change the references used for EDOF writes.
"""
from datetime import datetime
import logging
import re
import threading
import time

from cpf_provider import production_edof_ready
from edof_day_session import PARIS
from edof_gmail import Vault
from edof_readonly_test import SIRET

CACHE = "cpf-public-picker-v1"
ROOT = "https://www.moncompteformation.gouv.fr/espace-prive/html/#/formation/recherche/"
COURSES = {"APS", "A3P", "DIRIGEANT initial", "SSIAP 1", "SSIAP 2", "SSIAP 3"}
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,139}")
DAYS = re.compile(r"\bdu\s+(\d{2}/\d{2}/\d{4})\s+au\s+(\d{2}/\d{2}/\d{4})\b", re.I)
COUNT = re.compile(r"\b(\d+)\s+sessions?\s+disponibles?\b", re.I)
DENIED = re.compile(r"captcha|access denied|vérifiez que vous êtes humain|accès refusé|trop de requêtes", re.I)
LOCK = threading.Lock()  # The production web service runs a single gthread worker.
LOG = logging.getLogger(__name__)


def url(offer, action):
    if not all(isinstance(s, str) and IDENT.fullmatch(s) for s in (offer, action)):
        raise ValueError("Identifiant public non reconnu")
    return f"{ROOT}{SIRET}_{offer}/{SIRET}_{action}?contexteFormation=ACTIVITE_PROFESSIONNELLE"


def targets(rows, today):
    pairs = set()
    for r in rows:
        if (r.get("course") not in COURSES or r.get("state") in ("brouillon", "archivee")
                or not r.get("start") or (r.get("end") or "") < today):
            continue
        pair = r.get("offer"), r.get("action")
        try:
            url(*pair)
        except ValueError:
            continue
        pairs.add(pair)
    return sorted(pairs)


def price(text):
    m = re.search(r"\btarif\s*:?\s*(\d{1,3}(?: \d{3})*|\d+)(?:[,.](\d{2}))?\s*€", text, re.I)
    if m:
        return int(m[1].replace(" ", "")) * 100 + int(m[2] or 0)


def period(text):
    match = DAYS.search(text)
    if match:
        try:
            dates = [datetime.strptime(s, "%d/%m/%Y").date().isoformat() for s in match.groups()]
            if dates[0] <= dates[1]:
                return dates
        except ValueError:
            pass


def options(items, expected, cents):
    """Missing dates are conclusive only if every advertised option was read."""
    dates = []
    disabled = []
    complete = bool(items and expected == len(items))
    for item in items:
        pair = period(item["label"])
        if not pair:
            complete = False
        else:
            (disabled if item["disabled"] else dates).append(pair)
    return dict(result="complete" if complete else "partial", dates=dates, disabled=disabled,
                price_cents=cents)


class StopPublicRead(Exception):
    pass


def read_action(page, offer, action):
    target = url(offer, action)
    response = page.goto(target, wait_until="domcontentloaded", timeout=16000)
    if response and response.status in (401, 403, 429):
        raise StopPublicRead
    if response and response.status >= 400:
        return {"result":"unknown"}
    page.set_default_timeout(2500)
    choose = page.get_by_role("button", name=re.compile(r"^\s*Choisir une session\s*$", re.I))
    picker = page.locator('input[type="radio"][id^="radio-session-"]:visible')
    opened = False
    expected = cents = None
    limit = time.monotonic() + 14
    while time.monotonic() < limit:
        text = " ".join(page.locator("body").inner_text().split())
        if DENIED.search(text):
            raise StopPublicRead
        if page.url.split("?")[0].rstrip("/") != target.split("?")[0]:
            return {"result":"unknown"}
        cents = price(text) or cents
        if "cette formation est indisponible" in text.lower():
            return {"result":"unavailable"}
        if "aucune session de formation disponible" in text.lower():
            return dict(result="empty", price_cents=cents)
        number = COUNT.search(text)
        if number:
            expected = int(number[1])
        if picker.count():
            # DSFR radios have opacity 0. Read their associated visible labels,
            # respecting disabled inputs without selecting or submitting one.
            items = picker.evaluate_all("""inputs => inputs
              .filter(i => i.getClientRects().length && getComputedStyle(i).visibility !== 'hidden')
              .map(i => ({
                label: Array.from(i.labels || []).filter(l => l.getClientRects().length)
                    .map(l => l.innerText).join(' '),
                disabled: i.matches(':disabled') || !!i.closest('[aria-disabled="true"]')
              }))""")
            if items and (len(items) == expected or time.monotonic() > limit-1):
                return options(items, expected, cents)
        elif not opened and choose.count() == 1 and choose.is_enabled():
            # Only reveal the list. Never press an enrolment or sign-in control.
            choose.press("Enter")
            opened = True
        page.wait_for_timeout(300)
    return {"result":"unknown"}


def collect(pairs):
    from playwright.sync_api import sync_playwright
    results = []
    deadline = time.monotonic() + 155
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            context = browser.new_context(locale="fr-FR", timezone_id="Europe/Paris",
                                          accept_downloads=False)
            for offer, action in pairs:
                if time.monotonic() >= deadline:
                    break
                page = context.new_page()
                try:
                    value = read_action(page, offer, action)
                except StopPublicRead:
                    break
                except Exception:
                    value = {"result":"unknown"}
                finally:
                    page.close()
                results.append(dict(offer=offer, action=action, **value))
        finally:
            browser.close()
    return results


def _worker(vault, version, pairs):
    try:
        try:
            actions = collect(pairs)
        except Exception as exc:
            LOG.warning("CPF public read unavailable (%s)", type(exc).__name__)
            actions = []
        vault.put(CACHE, dict(version=version, checked=time.time(), actions=actions), ttl=86400)
        LOG.info("CPF public read actions=%d complete=%d unavailable=%d", len(pairs),
                 sum(a["result"] == "complete" for a in actions),
                 sum(a["result"] in ("unavailable","empty") for a in actions))
    except Exception as exc:
        LOG.warning("CPF public cache unavailable (%s)", type(exc).__name__)
    finally:
        LOCK.release()


def report(store, snap, *, allow_start=True):
    """Called only by the authenticated catalogue bridge. Never wait for the public site."""
    if not production_edof_ready() or not store.connector_key or not snap.get("version"):
        return {}
    now = time.time()
    if not 0 <= now - (snap.get("checked") or 0) < 86400:
        return {}
    try:
        vault = Vault(store.directory, store.connector_key)
        cached = vault.get(CACHE) or {}
        same = cached.get("version") == snap["version"]
        age = now - (cached.get("checked") or 0)
        pairs = targets(snap["rows"], datetime.fromtimestamp(now, PARIS).date().isoformat())
        if not pairs:
            return {}
        # A new catalogue version is a fresh check. Coalesce successive
        # automatic writes and limit repeat visits to the same public pages.
        if same and 0 <= age < 6*3600:
            return cached
        if not allow_start or (not same and 0 <= age < 60):
            return {"busy": allow_start}
        if LOCK.acquire(blocking=False):
            try:
                threading.Thread(target=_worker, args=(vault, snap["version"], pairs),
                                 name="public-cpf-sessions", daemon=True).start()
            except Exception:
                LOCK.release()
                raise
        return {"busy": True}
    except Exception as exc:
        LOG.warning("CPF public check skipped (%s)", type(exc).__name__)
        return {}
