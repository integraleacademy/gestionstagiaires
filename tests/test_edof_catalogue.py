from datetime import datetime
import os
from types import SimpleNamespace
import time

from flask import Flask
import pytest

import edof_catalogue as jobs
import edof_catalogue_portal as portal
from edof_server_browser import WORKSPACE_API_PREFIX as PREFIX
from edof_gmail import connector_key, Vault
from edof_server_test import ServerTestStore
from cpf_provider import ProviderStore

ROW = dict(offer="SSIAP1", action="PUGET", ref="S27", start="2099-01-03", end="2099-01-15",
           course="SSIAP 1 + SST", city="puget", state="active", registration="open")
BASE = portal.ORIGIN + PREFIX + "organisms/current/"
TARGET = BASE + "sessions/" + portal.SIRET + "_SSIAP1_PUGET_S27"


def test_identification_and_french_dates():
    assert portal.dates("du 1er janv. 2099 au 20 février 2099") == ("2099-01-01", "2099-02-20")
    assert portal.dates("Séance du 31/02/2099 au 01/03/2099") == ("", "")
    assert portal.dates("Permanente") == ("", "")
    assert jobs.key(ROW) != jobs.key(dict(ROW, action="PARIS"))
    assert portal.city("Paris 75002") == "paris"
    assert portal.city("Paris / Puget") == ""


@pytest.mark.parametrize("invalid", [
    TARGET+"1", TARGET+"?cancel=true", TARGET.replace("PUGET", "PARIS"), TARGET.replace(portal.SIRET,"1234"),
    TARGET.replace("/sessions/", "/registration-folders/"), TARGET.replace("https:", "http:"),
    TARGET.replace(portal.ORIGIN, portal.ORIGIN+".example.com"), TARGET+"/other/operation"])
def test_scoped_write_gate(invalid):
    assert portal.match_path(invalid, PREFIX, ROW) is None
    assert portal.match_path(TARGET, PREFIX, ROW) == ""


def test_bad_dates_and_wrong_methods_fail_closed():
    intent = dict(operation="update", start="2099-02-01", end="2099-02-21", row=ROW)
    body = dict(startDate="2099-02-01", endDate="2099-02-21")
    assert portal.allows_body("update", "", "PUT", body, intent)
    for wrong in [dict(body, endDate="2099-02-15"), dict(body, id="other"), [], {}]:
        assert not portal.allows_body("update", "", "PUT", wrong, intent)
    assert not portal.allows_body("delete", "", "POST", {}, intent)
    assert not portal.allows_body("delete", "close", "DELETE", {}, intent)


def test_claim_and_expiry(tmp_path, monkeypatch):
    s = ServerTestStore(tmp_path)
    s.connector_key = connector_key("x"*40)
    v = Vault(tmp_path, s.connector_key)
    snap = dict(version="v1", checked=time.time(), rows=[ROW], complete=True)
    v.put(jobs.SNAPSHOT, snap)
    selection = ProviderStore(tmp_path).switch("integrale", 0, "test")
    worker = SimpleNamespace(provider="integrale", owner="admin", process=SimpleNamespace(poll=lambda:None))
    admin = Flask(__name__)
    jobs.register(admin, s)
    client = admin.test_client()
    monkeypatch.setenv("SESSION_CATALOG_TOKEN", "test-token")
    headers = {"Authorization":"Bearer test-token"}
    assert client.get(jobs.STATUS_URL).status_code == 401
    assert client.get(jobs.STATUS_URL, headers=headers).json["rows"] == [dict(ROW, key=jobs.key(ROW))]
    monkeypatch.setattr(jobs, "available", lambda *a:True)
    req = dict(operation="delete", key=jobs.key(ROW), version="v1", sid="demo")
    assert client.post(jobs.STATUS_URL, json=req, headers=headers).status_code == 400
    url = jobs.CLAIM_URL
    def forbidden(*args, **kwargs):
        assert args[0] == url and not kwargs["allow_redirects"]
        return SimpleNamespace(status_code=403)
    monkeypatch.setattr(jobs.requests, "post", forbidden)
    assert client.post(jobs.STATUS_URL, json={"ticket":"0"*64}, headers=headers).status_code == 403
    monkeypatch.setattr(jobs.requests, "post", lambda *args, **kw:SimpleNamespace(status_code=200,json=lambda:req))
    assert client.post(jobs.STATUS_URL, json={"ticket":"0"*64}, headers=headers).status_code == 202
    assert not jobs.enqueue(s, selection, req)
    spec = jobs.next_job(s, worker, selection, datetime.now(jobs.PARIS))
    assert spec["intent"]["row"] == ROW
    assert jobs.claim(s, spec, "unique")
    assert not jobs.claim(s, spec, "duplicate")
    jobs.complete(s,spec,{"code":"timeout"})
    assert client.get(jobs.STATUS_URL,headers=headers).json["history"][0]["code"] == "catalogue_uncertain"
    with pytest.raises(ValueError):
        jobs.enqueue(s, selection, req)
    for change in (dict(version="other"), dict(key="missing")):
        with pytest.raises(ValueError):
            jobs.check_intent({**req, **change}, snap)
    with pytest.raises(ValueError):
        jobs.check_intent(req, {**snap,"checked":time.time()-3600})


def test_daily_only_with_verified_connection(tmp_path, monkeypatch):
    s = ServerTestStore(tmp_path)
    s.connector_key = connector_key("x"*40)
    selection = ProviderStore(tmp_path).switch("integrale", 0, "test")
    w = SimpleNamespace(provider="integrale", owner="user", process=SimpleNamespace(poll=lambda:None))
    now = datetime.now(jobs.PARIS).replace(hour=10)
    monkeypatch.setattr(jobs, "working_hours", lambda *a:True)
    assert not jobs.next_job(s, w, selection, now)
    s.use_directory(w.owner,enable=True)
    s.finish(s.reserve(w.owner, "directory",day_session=True), {"code":"requests_ready","day_session":True})
    spec = jobs.next_job(s, w, selection, now)
    assert spec["intent"] == {"operation":"check"}
    assert jobs.claim(s, spec, "test")
    jobs.complete(s, spec, {"code":"catalogue_ready"})
    assert not jobs.next_job(s, w, selection, now)


HTML = """<!doctype html><meta charset="utf-8">
<button onclick="catalog()">Voir le catalogue</button><main></main>
<script>
let root = document.querySelector('main');
async function catalog() {
  const data = await (await fetch('LIST')).json()
  window.rows = data.items
  root.innerHTML = '<div>1 formation</div><section><header>Formation SSIAP 1 + SST <span>ID : SSIAP1</span> Active <button onclick="actions()">1 action</button><button>Opérations</button></header><div id="actions"></div></section>'
}
function actions() {
  document.querySelector('#actions').innerHTML = '<header>Puget-sur-Argens <span>ID : PUGET</span> Active <button onclick="sessions()">'+rows.length+' sessions</button><button>Opérations</button></header><section id="sessions"></section>'
}
function sessions() {
  document.querySelector('#sessions').innerHTML = rows.map(r => '<header>'+r.start+' au '+r.end+' <span>ID : S27</span> Active '+ (r.registration==='open'?'Ouverte':'Fermée') +' <button onclick="menu()">Opérations</button></header>').join('')
}
function menu() {
  root.insertAdjacentHTML('beforeend', '<button onclick="edit()">Modifier</button><button onclick="removeOne()">Supprimer</button><button onclick="closeOne()">Fermer à l’inscription</button>')
}
function removeOne() {
  root.insertAdjacentHTML('beforeend','<section role="dialog">Supprimer cette session ?<button onclick="erase()">Confirmer</button></section>')
}
function edit() {
  root.innerHTML = '<input type="date" value="'+rows[0].start+'"><input type="date" value="'+rows[0].end+'"><button onclick="save()">Enregistrer les modifications</button>'
}
function erase() { fetch('TARGET',{method:'DELETE'}) }
function closeOne() { fetch('TARGET/close',{method:'PUT'}) }
function save() {
  let inputs=document.querySelectorAll('input')
  fetch('TARGET',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({startDate:inputs[0].value,endDate:inputs[1].value})})
}
</script>""".replace("LIST", BASE+"trainings").replace("TARGET", TARGET)


@pytest.mark.parametrize("op", ["update", "delete", "close", "stale"])
def test_offline_portal_and_confirmation(tmp_path, op):
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(executable_path=os.getenv("EDOF_TEST_CHROMIUM"))
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium absent")
            raise
        page = browser.new_page()
        vault = Vault(tmp_path, connector_key("t"*40))
        writes, rows = [], [dict(ROW)]
        def intercept(route):
            request = route.request
            if request.method == "GET":
                if request.url.startswith(portal.ORIGIN+"/espace-prive/"):
                    return route.fulfill(content_type="text/html; charset=utf-8",body=HTML)
                if request.url == BASE+"trainings":
                    return route.fulfill(json={"items":rows,"numberOfItems":1})
                return route.abort()
            if not gate.allows(request):
                return route.abort()
            writes.append(request.method)
            if request.method == "DELETE":
                rows.clear()
            elif request.url.endswith("/close"):
                rows[0]["registration"] = "closed"
            else:
                body = request.post_data_json
                rows[0].update(start=body["startDate"],end=body["endDate"])
            route.fulfill(status=200, json={})
        page.route("**/*", intercept)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/tableau-de-bord")
        def run(intent):
            nonlocal gate
            gate = portal.Catalogue(page,dict(intent=intent,expires=time.time()+180),vault,PREFIX,lambda _:None)
            page.on("response",gate.observe)
            page.on("response",gate.capture)
            try:
                return gate.run()
            finally:
                page.remove_listener("response",gate.observe)
                page.remove_listener("response",gate.capture)
        gate = None
        assert run({"operation":"check"}) == "catalogue_ready", gate.metrics()
        snap = vault.get(jobs.SNAPSHOT)
        assert snap["rows"] == [ROW]
        assert not writes
        if op == "stale":
            rows[0]["end"] = "2099-01-16"
        intent = dict(operation=op if op!="stale" else "delete", version=snap["version"],row=ROW,start="2099-02-01",end="2099-02-21")
        result = run(intent)
        assert result == ("catalogue_stale" if op=="stale" else "catalogue_confirmed"), gate.metrics()
        assert len(writes) == (0 if op=="stale" else 1)
        browser.close()
