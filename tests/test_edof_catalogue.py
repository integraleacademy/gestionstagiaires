from datetime import datetime
import os
from types import SimpleNamespace
import time

from flask import Flask
import pytest

import edof_catalogue as jobs
import edof_catalogue_portal as portal
import edof_session_clock as clock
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
    for wrong in [dict(body, endDate="2099-02-15"), dict(body, id="other"),
                  dict(body,trainingId="other"),dict(body,trainingActionId="other"), [], {}]:
        assert not portal.allows_body("update", "", "PUT", wrong, intent)
    assert not portal.allows_body("delete", "", "POST", {}, intent)
    assert not portal.allows_body("delete", "close", "DELETE", {}, intent)


def test_short_session_id_requires_private_parent_and_dates():
    gate = portal.Catalogue(None,dict(intent=dict(operation="delete",row=ROW)),None,PREFIX,None)
    item = dict(sessionId=portal.SIRET+"_S27",trainingId=portal.SIRET+"_SSIAP1",
                trainingActionId=portal.SIRET+"_PUGET",sessionStartDate=ROW["start"],sessionEndDate=ROW["end"])
    short = BASE+"sessions/"+item["sessionId"]
    nested = BASE+"trainings/"+item["trainingId"]+"/actions/"+item["trainingActionId"]+"/sessions/"+item["sessionId"]
    assert portal.match_path(nested,PREFIX,ROW) == ""
    assert portal.match_path(nested.replace("PUGET","PARIS"),PREFIX,ROW) is None
    gate.witness({"items":[dict(item,trainingActionId="another"),dict(item,sessionStartDate="2099-01-02")]})
    assert portal.match_path(short,PREFIX,ROW,witnessed=gate.witnessed) is None
    gate.witness({"items":[item]})
    assert portal.match_path(short,PREFIX,ROW,witnessed=gate.witnessed) == ""
    assert portal.match_path(short+"2",PREFIX,ROW,witnessed=gate.witnessed) is None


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
    monkeypatch.setattr(jobs, "available", lambda *a, **kw:True)
    req = dict(operation="delete", key=jobs.key(ROW), version="v1", sid="demo")
    assert client.post(jobs.STATUS_URL, json=req, headers=headers).status_code == 400
    url = jobs.CLAIM_URL
    work = []
    def background(*,target,args,daemon):
        assert daemon
        return SimpleNamespace(start=lambda:work.append(lambda:target(*args)))
    monkeypatch.setattr(jobs,"threading",SimpleNamespace(Thread=background))
    def forbidden(*args, **kwargs):
        assert args[0] == url and not kwargs["allow_redirects"]
        return SimpleNamespace(status_code=403)
    monkeypatch.setattr(jobs.requests, "post", forbidden)
    assert client.post(jobs.STATUS_URL, json={"ticket":"0"*64}, headers=headers).status_code == 202
    assert not jobs.next_job(s,worker,selection,datetime.now(jobs.PARIS))
    assert client.post(jobs.STATUS_URL, json={"ticket":"0"*64}, headers=headers).status_code == 409
    work.pop()()
    assert client.get(jobs.STATUS_URL,headers=headers).json["history"][0]["code"]=="catalogue_rejected"
    assert jobs.enqueue(s,selection,{"operation":"check"})
    read=jobs.next_job(s,worker,selection,datetime.now(jobs.PARIS))
    assert jobs.claim(s,read,"read")
    jobs.complete(s,read,{"code":"catalogue_ready"})
    monkeypatch.setattr(jobs.requests, "post", lambda *args, **kw:SimpleNamespace(status_code=200,json=lambda:req))
    assert client.post(jobs.STATUS_URL, json={"ticket":"1"*64}, headers=headers).status_code == 202
    assert client.get(jobs.STATUS_URL,headers=headers).json["history"][0]["operation"]=="validate"
    work.pop()()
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
    clock.record(Vault(tmp_path,s.connector_key), w.owner, "verified", fresh=True)
    spec = jobs.next_job(s, w, selection, now)
    assert spec["intent"] == {"operation":"check"}
    assert jobs.claim(s, spec, "test")
    jobs.complete(s, spec, {"code":"catalogue_ready"})
    assert not jobs.next_job(s, w, selection, now)


def test_restart_does_not_leave_stale_active_status_or_replay_writes(tmp_path, monkeypatch):
    s = ServerTestStore(tmp_path)
    s.connector_key = connector_key("x"*40)
    vault = Vault(tmp_path,s.connector_key)
    selection = ProviderStore(tmp_path).switch("integrale",0,"test")
    w = SimpleNamespace(provider="integrale", owner="user", process=SimpleNamespace(poll=lambda:None))
    now = datetime.now(jobs.PARIS).replace(hour=10)
    monkeypatch.setattr(jobs,"working_hours",lambda *a:True)
    s.use_directory(w.owner,enable=True)
    def finish_directory(code):
        s.finish(s.reserve(w.owner,"directory",day_session=True),dict(code=code,day_session=True))
    finish_directory("requests_ready")
    assert not jobs.available(s, selection)
    clock.record(vault,w.owner,"verified",fresh=True)
    assert jobs.available(s,selection)
    assert not jobs.available(s,selection,owner="other")
    pending = s.reserve(w.owner,"directory",day_session=True)
    assert not jobs.next_job(s,w,selection,now)
    s.finish(pending,dict(code="directory_ready", day_session=True))
    first = jobs.next_job(s,w,selection,now)
    assert first["intent"] == {"operation":"check"}
    clock.record(vault,w.owner,"server_restart")
    assert not jobs.available(s,selection)
    finish_directory("day_login_wait")
    assert not jobs.available(s,selection)
    with s.connect() as db:
        db.execute("UPDATE catalogue_requests SET created=created-305")
        jobs.install(db)
        db.execute("UPDATE catalogue_requests SET updated=updated-31")
    clock.record(vault,w.owner,"verified",fresh=True)
    assert not jobs.available(s,selection)
    finish_directory("directory_ready")
    second=jobs.next_job(s,w,selection,now)
    assert second["intent"] == {"operation":"check"} and second["catalogue_id"] != first["catalogue_id"]
    assert jobs.claim(s,second,"read")
    jobs.complete(s,second,{"code":"catalogue_ready"})
    assert not jobs.next_job(s,w,selection,now)
    vault.put(jobs.SNAPSHOT,dict(version="v1",checked=time.time(),rows=[ROW],complete=True))
    assert jobs.enqueue(s,selection,dict(operation="delete",key=jobs.key(ROW),version="v1",sid="demo"))
    write=jobs.next_job(s,w,selection,now)
    job_id=s.reserve(w.owner,"catalogue",shared_session=True)
    assert jobs.claim(s,write,job_id)
    assert s.recover_directory_reads()
    with s.connect() as db:
        assert jobs.latest(db)["code"] == "catalogue_uncertain"
    clock.record(vault,w.owner,"verified",fresh=True)
    finish_directory("directory_ready")
    assert not jobs.next_job(s,w,selection,now)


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


def test_day_worker_reuses_only_verified_tab(tmp_path, monkeypatch):
    import edof_server_browser as runner
    pw = pytest.importorskip("playwright.sync_api")
    key = connector_key("local-only"*6)
    monkeypatch.setenv("EDOF_CONNECTOR_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("EDOF_CONNECTOR_KEY", key)
    monkeypatch.setattr(runner, "on_production_service", lambda: True)
    spec = dict(mode="catalogue", owner="test", provider="integrale", shared_job=True,
                intent={"operation":"check"}, expires=time.time()+180)
    with pw.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(executable_path=os.getenv("EDOF_TEST_CHROMIUM"))
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium absent")
            raise
        context = browser.new_context(offline=True)
        page = context.new_page()
        requests = []
        def fake(route):
            requests.append((route.request.method, route.request.url))
            if route.request.url.startswith(portal.ORIGIN+"/espace-prive/"):
                return route.fulfill(content_type="text/html; charset=utf-8",body=HTML)
            if route.request.url == BASE+"trainings":
                return route.fulfill(json={"items":[ROW],"numberOfItems":1})
            route.abort()
        page.route("**/*", fake)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/tableau-de-bord")
        requests.clear()
        live = {"browser":browser, "pw":driver, "page":(context,page)}
        assert runner.run_browser(spec,live=live)["code"] == "catalogue_offline"
        assert not requests
        live["verified"]=True
        check = runner.run_browser(spec,live=live)
        assert check["code"] == "catalogue_ready",check
        assert requests == [("GET", BASE+"trainings")]
        assert Vault(tmp_path,key).get(jobs.SNAPSHOT)["rows"] == [ROW]
        assert live["page"][1] is page and len(context.pages)==1
        browser.close()


def test_catalogue_links_are_unique_same_origin_and_read_only():
    home=portal.ORIGIN+"/espace-prive/html/#"
    links = [[home+"/catalogue/creer","Créer une formation"],
             [home+"/catalogue/import","Importer le catalogue"],
             [home+"/catalogue/historique","Historique"],
             ["https://example.invalid/#/catalogue","Voir le catalogue"],
             [home+"/catalogue/export","Exporter le catalogue"]]
    page=SimpleNamespace(locator=lambda selector:SimpleNamespace(evaluate_all=lambda _:links))
    assert portal.catalogue_target(page,{}) is None
    target = home+"/catalogue/consultation"
    links.extend([[target,"chevron_right Voir le catalogue"], [target,"Voir le catalogue"]])
    assert portal.catalogue_target(page,{})==target
    links.append([home+"/catalogue/liste","Consulter le catalogue"])
    assert portal.catalogue_target(page,{}) is None


def test_nested_catalogue_response_never_uses_registration_folders():
    info = dict(trainingId=portal.SIRET+"_SSIAP1",title="SSIAP 1 + SST",trainingActions=[
        dict(trainingActionId=portal.SIRET+"_PUGET", address=dict(city="Puget-sur-Argens"),
             sessions=[dict(sessionId=portal.SIRET+"_S27",state="ACTIVE", registrationOpen=True,
                            sessionStartDate="03/01/2099",sessionEndDate="15/01/2099")])])
    assert list(portal.from_payload({"items":[info]})) == [ROW]
    assert not list(portal.from_payload({"items":[dict(info,siret="12345678901234")]}))
    assert not list(portal.from_payload({"items":[dict(info,trainingActions=[],trainingActionInfo=info["trainingActions"][0])]}))


@pytest.mark.parametrize("collapse",[False,True])
def test_duplicate_hidden_menu_opens_list_in_verified_tab(tmp_path,collapse):
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(executable_path=os.getenv("EDOF_TEST_CHROMIUM"))
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium absent")
            raise
        page = browser.new_page(offline=True)
        vault = Vault(tmp_path, connector_key("t"*40))
        menu = """<div hidden><a href="#/catalogue/import">Importer</a>
          <a href="#/catalogue/creation">Créer une formation</a>
          <a href="#/catalogue/consultation">Voir le catalogue</a>
          <a href="#/catalogue/consultation">Voir le catalogue</a>
          <a href="#/catalogue/export">Exporter</a></div>
          <script>window.onhashchange=()=>{if(location.hash==='#/catalogue/consultation')catalog()}</script>"""
        document=HTML.replace('<button onclick="catalog()">Voir le catalogue</button>',menu)
        if collapse:
            document = document.replace('<button>Opérations</button>','<div><span>Opérations</span></div>')
            document = document.replace('function actions() {','function actions() { document.querySelector("header button").remove();')
            document = document.replace('function sessions() {','function sessions() { document.querySelector("#actions button").remove();')
        def mock(route):
            if route.request.url.startswith(portal.ORIGIN+"/espace-prive/"):
                return route.fulfill(content_type="text/html; charset=utf-8",body=document)
            if route.request.url == BASE+"trainings":
                return route.fulfill(json={"items":[ROW],"numberOfItems":1})
            route.abort()
        page.route("**/*",mock)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/dossiers/en-cours")
        check=portal.Catalogue(page,dict(intent={"operation":"check"},expires=time.time()+180),vault,PREFIX,lambda _:None)
        page.on("response",check.capture)
        assert check.run()=="catalogue_ready",check.metrics()
        assert check.diag["catalogue_links"]==5
        if collapse:
            assert check.diag["restored"] >= 2
            assert check.diag["controls"][1] >= 1
        assert vault.get(jobs.SNAPSHOT)["rows"]==[ROW]
        browser.close()


def test_training_totals_ignore_action_counts_and_conflicting_totals():
    body = {"trainings":{"content":[{"total":50}], "page":{"totalElements":19}}}
    assert portal.offer_total(body,1) == 19
    assert portal.offer_total({"data":body,"totalItems":20},1) is None
    assert portal.offer_total({"trainings":{"content":[{"total":3}]}},1) is None


@pytest.mark.parametrize("pager",[
    '<nav class="fr-pagination"><button aria-current="page">1</button><button onclick="catalog(2)">2</button></nav>',
    '<button title="Aller à la page suivante" onclick="catalog(2)">›</button>',
    '<button onclick="catalog(2)">Afficher plus de formations</button>',
])
def test_read_all_training_pages_and_unrendered_sessions(tmp_path,pager):
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(executable_path=os.getenv("EDOF_TEST_CHROMIUM"))
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium absent")
            raise
        page = browser.new_page(offline=True)
        vault = Vault(tmp_path, connector_key("t"*40))
        history = []
        doc = """<!doctype html><meta charset="utf-8">
        <button onclick="catalog(1)">Voir le catalogue</button><main></main>
        <script>
        const list = 'BASEURL', root = document.querySelector("main")
        async function catalog(n) {
          await fetch(list+'trainings?page='+n)
          root.innerHTML = n===1 ? '<article>VTC <span>ID : CTA</span> 1 action</article>PAGER' :
            '<article><header>Formation SSIAP 1 + SST <span>ID : SSIAP1</span></header>' +
            '<button onclick="actions(this)">1 action</button><section id="actions"></section></article>'
        }
        async function actions(btn) {
          await fetch(list+'trainings/SSIAP1/actions')
          document.querySelector('#actions').innerHTML =
            '<article><header>Puget-sur-Argens <span>ID : PUGET</span></header>' +
            '<button onclick="sessions(this)">2 sessions</button><section id="sessions"></section></article>'
        }
        async function sessions(btn) {
          await fetch(list+'trainings/SSIAP1/actions/PUGET/sessions')
          document.querySelector('#sessions').innerHTML =
            '<article><span>Du 03/01/2099 au 15/01/2099</span> <span>ID : S27</span> Active Ouverte</article>'
        }
        </script>""".replace("BASEURL", BASE).replace("PAGER",pager)
        def fake(route):
            history.append(route.request.method)
            url = route.request.url
            if url.startswith(portal.ORIGIN+"/espace-prive/"):
                return route.fulfill(content_type="text/html; charset=utf-8",body=doc)
            if url.startswith(BASE+"trainings?page="):
                offer = {"id":"CTA","title":"VTC"} if url.endswith("1") else {"id":"SSIAP1","title":"SSIAP 1 + SST"}
                return route.fulfill(json={"trainings":{"content":[offer],"page":{"totalElements":2}}})
            if url.endswith("/actions"):
                return route.fulfill(json=[{"id":"PUGET","trainingId":"SSIAP1"}])
            if url.endswith("/sessions"):
                return route.fulfill(json=[dict(id="S27",trainingId="SSIAP1",actionId="PUGET",
                    beginDate=ROW["start"],endDate=ROW["end"]),dict(id="S28",trainingId="SSIAP1",
                    actionId="PUGET",beginDate="2099-02-01",endDate="2099-02-15")])
            return route.abort()
        page.route("**/*",fake)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/tableau-de-bord")
        check = portal.Catalogue(page,dict(intent={"operation":"check"},expires=time.time()+180),vault,PREFIX,lambda _:None)
        page.on("response",check.capture)
        result = check.run()
        assert result == "catalogue_ready", check.metrics()
        assert check.diag["pages"]==2
        assert [r["ref"] for r in vault.get(jobs.SNAPSHOT)["rows"]] == ["S27","S28"]
        assert history==["GET"]*5 and not check.sent
        browser.close()
