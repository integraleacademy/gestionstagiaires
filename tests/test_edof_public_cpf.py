from types import SimpleNamespace
import os
import time

import pytest

import edof_public_cpf as public
from edof_gmail import Vault, connector_key


ROW = dict(offer="SSIAP1RS7845", action="SSIAP1RS7845", course="SSIAP 1", state="active",
           start="2099-02-15", end="2099-02-26")


def test_only_dated_current_actions_and_our_own_url():
    candidates = [ROW, ROW, dict(ROW, offer="A", course="SSIAP 1 + SST"),
                  dict(ROW, offer="B", state="archivee"), dict(ROW, offer="C", end="2023-12-01"),
                  dict(ROW, action="X?next=abc"), dict(ROW, action="../foo")]
    assert public.targets(candidates, "2099-02-15") == [("SSIAP1RS7845", "SSIAP1RS7845")]
    assert public.url("desp", "despinitialparis") == (
        "https://www.moncompteformation.gouv.fr/espace-prive/html/#/formation/recherche/"
        "84089988400026_desp/84089988400026_despinitialparis?contexteFormation=ACTIVITE_PROFESSIONNELLE")


def test_incomplete_list_never_proves_absence():
    one = {"label": "Du 15/02/2027 au 26/02/2027\nSession garantie", "disabled": False}
    bad = dict(one, label="Du 31/02/2027 au 28/02/2027")
    assert public.options([one], 2, None)["result"] == "partial"
    assert public.options([one, bad], 2, None)["result"] == "partial"
    assert public.options([], None, None)["result"] == "partial"
    assert public.price("Tarif 1 230,00 €") == 123000
    assert public.price("participation 980 €") is None


def test_read_only_offline_browser():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv("EDOF_TEST_CHROMIUM"))
        ctx = browser.new_context(offline=True)
        urls = []
        pages = ["""<body>Tarif 1&thinsp;230,00&nbsp;€ 2 sessions disponibles.
          <button onclick="this.hidden=true; document.getElementById('items').hidden=false">
            Choisir une session</button>
          <div id="items" hidden>
            <input id="radio-session-0" type="radio" style="opacity:0">
            <label for="radio-session-0">Du 15/02/2027 au 26/02/2027<br>Session garantie</label>
            <input id="radio-session-1" type="radio" disabled>
            <label for="radio-session-1">Du 18/03/2027 au 01/04/2027</label>
          </div></body>""",
          "Cette formation est indisponible", "Aucune session de formation disponible",
          "Accès refusé"]
        def answer(route):
            urls.append(route.request.url)
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=pages.pop(0))
        ctx.route("**/*", answer)
        page = ctx.new_page()
        result = public.read_action(page,"A","B")
        assert result == dict(result="complete", price_cents=123000, dates=[["2027-02-15","2027-02-26"]],
                              disabled=[["2027-03-18","2027-04-01"]])
        assert not page.locator("input:checked").count()
        for status in ("unavailable","empty"):
            assert public.read_action(ctx.new_page(),"A","B")["result"] == status
        with pytest.raises(public.StopPublicRead):
            public.read_action(ctx.new_page(),"A","B")
        assert len(urls) == 4 and all(s == public.ROOT.split("#")[0] for s in urls)
        browser.close()


def test_expiry_and_no_reuse_across_versions(tmp_path, monkeypatch):
    s = SimpleNamespace(directory=tmp_path, connector_key=connector_key("x"*40))
    snap = dict(version="one", checked=time.time(), rows=[ROW])
    monkeypatch.setattr(public, "production_edof_ready", lambda: True)
    work = []
    def enqueue(**kw):
        return SimpleNamespace(start=lambda:work.append(lambda:kw["target"](*kw["args"])))
    monkeypatch.setattr(public, "threading", SimpleNamespace(Thread=enqueue))
    monkeypatch.setattr(public, "collect", lambda pairs: [dict(result="unavailable")])
    assert public.report(s,snap,allow_start=False) == {"busy":False}
    assert public.report(s,snap) == public.report(s,snap) == {"busy":True}
    assert len(work)==1
    work.pop()()
    assert public.report(s,snap)["actions"] == [{"result":"unavailable"}]
    assert "actions" not in public.report(s,dict(snap,version="two"))
    assert not work
    assert not public.report(s,dict(snap,checked=time.time()-86401))
    assert Vault(s.directory,s.connector_key).get(public.CACHE)["version"] == "one"
