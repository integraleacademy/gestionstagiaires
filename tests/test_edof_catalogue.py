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


def test_catalogue_get_preserves_filters_and_scope():
    from edof_catalogue_pages import continuation, parent_url, Pages
    page = BASE+"trainings?state=active&max=10&page=0"
    assert continuation(page,10,1)==page[:-1]+"1"
    assert continuation(BASE+"trainings?offset=0&max=10",10,2)==BASE+"trainings?offset=20&max=10"
    assert not continuation(BASE+"trainings?name=APS",10,1)
    assert not parent_url(BASE+"trainings/APS/actions",("A",),("DESP",))
    assert not parent_url(BASE+"trainings/APS/actions",("APS",),("../",))
    assert not parent_url(BASE+"trainings/APS/actions",("APS",),("..",))
    assert parent_url(BASE+"trainings/APS/actions?scope=all",("APS",),("DESP",))==BASE+"trainings/DESP/actions?scope=all"
    pages = Pages(portal.ORIGIN+PREFIX,None,None,{})
    assert not pages.safe(BASE+"registration-folders/12/sessions")
    assert not pages.safe(BASE+"trainings/%2e%2e")
    assert not pages.safe(page.replace(portal.ORIGIN,portal.ORIGIN+".example.com"))
    assert not pages.safe(page.replace(portal.SIRET,"12345678901234"))


def test_private_lists_recover_second_page_and_three_keys_only():
    import json
    observed = []
    first = BASE+"trainings?max=10&page=0"
    other = BASE+"trainings?max=10&page=1"
    action = BASE+"trainings/APS/actions"
    session = action+"/AZUR/sessions"
    row = dict(id="S27",trainingId="SSIAP1",actionId="PUGET",beginDate=ROW["start"],endDate=ROW["end"],
               isOpenForRegistration=True,sessionState="ACTIVE")
    data = {other:{"trainings":[dict(id="SSIAP1",title="SSIAP 1 + SST")],"totalCount":11},
            BASE+"trainings/SSIAP1/actions":[dict(id="PUGET",trainingId="SSIAP1",city="Puget-sur-Argens")],
            BASE+"trainings/SSIAP1/actions/PUGET/sessions":[row,dict(row,id="other",trainingId="APS"),
                                                          dict(row,id="another",actionId="AZUR")]}
    def get(url, headers, max_redirects, timeout):
        observed.append(url)
        assert headers=={"accept":"application/json"} and max_redirects==0 and timeout<30000
        return SimpleNamespace(status=200,url=url,body=lambda:json.dumps(data[url]),dispose=lambda:None)
    def request(url):
        return SimpleNamespace(url=url,method="GET",all_headers=lambda:{"cookie":"ignored","accept":"application/json"})
    gate = portal.Catalogue(SimpleNamespace(url=portal.ORIGIN+"/espace-prive/html/#/catalogue"),
        dict(intent=dict(operation="check")),None,PREFIX,lambda _:None,client=SimpleNamespace(get=get))
    offers = [dict(id="APS",title="TFP APS")]+[dict(id="VTC"+str(i),title="VTC") for i in range(9)]
    gate.capture_descriptions(dict(trainings=offers,totalCount=11),request(first),stage="offers")
    source = dict(course="APS",line="APS",ref="APS")
    gate.capture_descriptions([dict(id="AZUR",trainingId="APS",city="Puget-sur-Argens")],request(action),
                              stage="actions",source=source)
    gate.capture_descriptions([dict(row,id="S2",trainingId="APS",actionId="AZUR")],request(session),
                              stage="sessions",source=source,item=dict(ref="AZUR",line="Puget"))
    gate.additional_lists()
    assert observed==list(data)
    assert ROW in gate.partial_rows([]) and len(gate.captured)==2
    paris = dict(ROW,action="PARIS",city="paris")
    assert len(gate.partial_rows([dict(ROW,registration="unknown"),paris]))==3
    assert ROW in gate.partial_rows([dict(ROW,state="unknown")])
    assert ROW not in gate.partial_rows([dict(ROW,start="2099-01-04")])
    change = portal.Catalogue(None,dict(intent=dict(operation="delete",row=ROW)),None,PREFIX,None)
    change.witness(dict(row,actionId="other"))
    assert not change.witnessed
    change.witness(row)
    assert change.witnessed=={"S27"}


@pytest.mark.parametrize("pagination",["native","numeric"])
def test_tab_finds_ssiap_after_first_page(tmp_path,pagination):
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
        writes = []
        pager = ('<ul class="pagination"><li class="active">1</li><li><a onclick="more()">2</a></li></ul>'
            if pagination=="numeric" else '<div class="pager">Formations par page <select onchange="more()">'
            '<option>10</option><option>20</option><option>50</option></select></div>')
        document = HTML.replace('async function catalog() {',"""async function catalog() {
           await fetch('"""+BASE+"""trainings?page=0')
           root.innerHTML = '<header>VTC <span>ID : VTC</span> <button>0 action</button><button>Opérations</button></header>"""+pager+"""'
        }
        async function more() {""")
        if pagination=="native":
            document=document.replace('<div>1 formation</div>','<header>VTC <span>ID : VTC</span> <button>0 action</button><button>Opérations</button></header>')
        def mock(route):
            if route.request.method!="GET":
                writes.append(route.request.method)
                return route.abort()
            if route.request.url.startswith(portal.ORIGIN+"/espace-prive/"):
                return route.fulfill(content_type="text/html; charset=utf-8",body=document)
            if route.request.url == BASE+"trainings?page=0":
                return route.fulfill(json={"trainings":[dict(id="VTC",title="VTC")],"totalCount":2})
            if route.request.url == BASE+"trainings":
                return route.fulfill(json={"items":[ROW],"numberOfItems":2})
            route.abort()
        page.route("**/*",mock)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/dossiers/en-cours")
        check=portal.Catalogue(page,dict(intent={"operation":"check"},expires=time.time()+180),vault,PREFIX,lambda _:None)
        page.on("response",check.capture)
        assert check.run()=="catalogue_ready",check.metrics()
        assert check.diag["pages"]==(1 if pagination=="native" else 2)
        assert vault.get(jobs.SNAPSHOT)["rows"]==[ROW]
        assert not writes
        browser.close()


def test_edof_loads_10_10_8_before_opening_offers(tmp_path):
    """The append button goes away when a previously folded offer is opened."""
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
        <button onclick="catalog()">Voir le catalogue</button><main></main>
        <script>
        const list = 'BASEURL', root = document.querySelector("main")
        let n=0
        async function catalog(){
          if(!n) root.innerHTML='<div>28 formations</div>'
          const batch=await (await fetch(list+'trainings?batch='+n++)).json()
          document.querySelector('#more')?.remove()
          for (const offer of batch.trainings.content) {
            root.insertAdjacentHTML('beforeend','<article><header>'+offer.title+'<span> ID : '+offer.id+
              '</span></header><button onclick="openOffer(this)">1 action</button><section></section></article>')
          }
          if(n<3)root.insertAdjacentHTML('beforeend','<button id="more" onclick="catalog()">Afficher plus</button>')
        }
        function openOffer(btn) {
          document.querySelector('#more')?.remove()
          const k=btn.parentNode.querySelector('span').innerText.split(': ').pop()
          btn.nextElementSibling.innerHTML='<article><header>Puget-sur-Argens <span>ID : P'+k+'</span></header>' +
            '<button onclick="openAction(this)">1 session</button><section></section></article>'
          btn.remove()
        }
        function openAction(btn) {
          const k=btn.parentNode.querySelector('span').innerText.split(': ').pop()
          btn.nextElementSibling.innerHTML='<article>Du 03/01/2099 au 15/01/2099 <span>ID : S'+k+'</span> Active Ouverte</article>'
          btn.remove()
        }
        </script>""".replace("BASEURL", BASE)
        def fake(route):
            history.append(route.request.method)
            url = route.request.url
            if url.startswith(portal.ORIGIN+"/espace-prive/"):
                return route.fulfill(content_type="text/html; charset=utf-8",body=doc)
            if url.startswith(BASE+"trainings?batch="):
                offset = 10*int(url[-1])
                titles = {1:"TFP APS",15:"SSIAP 1 + SST",27:"SSIAP 3"}
                return route.fulfill(json={"trainings":{"content":[dict(id="F"+str(i),title=titles.get(i,"VTC"))
                    for i in range(offset,min(offset+10,28))]}})
            return route.abort()
        page.route("**/*",fake)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/tableau-de-bord")
        check = portal.Catalogue(page,dict(intent={"operation":"check"},expires=time.time()+180),vault,
                                 PREFIX,lambda _:None,client=page.context.request)
        page.on("response",check.capture)
        result = check.run()
        assert result=="catalogue_ready", check.metrics()
        assert check.diag["batches"]==[10,20,28]
        assert [r["course"] for r in vault.get(jobs.SNAPSHOT)["rows"]]==["SSIAP 1 + SST","SSIAP 3","APS"]
        assert history==["GET"]*4 and not check.sent
        browser.close()


def test_catalogue_proof_requires_every_parent_count():
    gate=portal.Catalogue(None,dict(intent={"operation":"check"}),None,PREFIX,None)
    gate.total=1
    gate.descriptions={"SSIAP1":"SSIAP 1 + SST"}
    gate.offer_counts={"SSIAP1":1}
    gate.action_ids={"SSIAP1":{"PUGET"}}
    pair=("SSIAP1","PUGET")
    gate.by_action[pair]={"S27":ROW}
    assert not gate.verified_tree([ROW])
    gate.unpaged[pair]=1
    assert gate.verified_tree([ROW])
    gate.action_counts[pair]=2
    assert not gate.verified_tree([ROW])
    gate.action_counts[pair]=1
    assert gate.verified_tree([ROW])
    gate.total=2
    assert not gate.verified_tree([ROW])
    gate.total=1
    gate.conflicts.add(jobs.key(ROW))
    assert not gate.verified_tree([ROW])

def test_hidden_menu_requires_identified_action_and_matching_session(tmp_path):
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
        doc = HTML.replace('function sessions() {',"""async function sessions() {
          await fetch('"""+BASE+"""trainings/SSIAP1/actions/PUGET/sessions')
          document.querySelector('#sessions').innerHTML =
            '<header>Du 03/01/2098 au 15/01/2098 <span>ID : S26</span> Active Ouverte <button>Opérations</button></header>'+
            '<button onclick="moreDates(this)">Afficher plus de sessions</button>'
        }
        function moreDates(btn) {
          btn.remove()
          document.querySelector('#sessions').insertAdjacentHTML('beforeend',
             '<header>Du 03/01/2099 au 15/01/2099 <span>ID : S27</span> Active Ouverte <button>Opérations</button></header>')
        }
        function unused() {""")
        def fake(route):
            history.append(route.request.method)
            url = route.request.url
            if url.startswith(portal.ORIGIN+"/espace-prive/"):
                return route.fulfill(content_type="text/html; charset=utf-8",body=doc)
            if url==BASE+"trainings":
                return route.fulfill(json={"items":[{},{}],"numberOfItems":1})
            if url.endswith("/sessions"):
                return route.fulfill(json=[dict(id="S27",trainingId="SSIAP1",actionId="PUGET",
                    beginDate=ROW["start"],endDate=ROW["end"]),dict(id="S26",trainingId="SSIAP1",
                    actionId="PUGET",beginDate="2098-01-03",endDate="2098-01-15")])
            route.abort()
        page.route("**/*",fake)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/tableau-de-bord")
        check = portal.Catalogue(page,dict(intent={"operation":"update","row":ROW},expires=time.time()+180),vault,PREFIX,lambda _:None)
        page.on("response",check.capture)
        item, _ = check.traversal(ROW)
        assert item["ref"]=="S27" and item["menu"]
        assert history==["GET"]*3 and not check.sent and not check.armed
        browser.close()


@pytest.mark.parametrize("failure,continue_other", [(500, True), (403, False), (401, False), (302, False)])
def test_one_broken_action_does_not_repeat_or_conceal_another(failure,continue_other):
    from edof_catalogue_pages import Pages
    called=[]
    sample=SimpleNamespace(url=BASE+"trainings/OLD/actions/OLDER/sessions",method="GET",all_headers=lambda:{})
    def get(url,**kwargs):
        called.append(url)
        assert not kwargs["max_redirects"]
        status=failure if "/A1/" in url else 200
        return SimpleNamespace(status=status,url=url,body=lambda:b'[{"id":"ok"}]',dispose=lambda:None)
    helper=Pages(portal.ORIGIN+PREFIX,SimpleNamespace(get=get),lambda:None,{})
    helper.remember("sessions",sample,("OLD","OLDER"),10)
    assert helper.more("sessions",("ONE","A1")) is None
    assert helper.more("sessions",("ONE","A1")) is None
    assert helper.more("sessions",("TWO","A2"))==([{"id":"ok"}] if continue_other else None)
    assert len(called)==(2 if continue_other else 1)
    assert len(set(called))==len(called)


@pytest.mark.parametrize("initial", ["error", "empty_workspace", "already_open"])
def test_next_read_reenters_private_workspace_after_error(tmp_path, initial):
    pw=pytest.importorskip("playwright.sync_api")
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
        doc = HTML.replace('<button onclick="catalog()">Voir le catalogue</button>',"""
         <script>window.onhashchange=()=>{
            if(location.hash==='#/dossiers/en-cours')document.querySelector('main').innerHTML =
                '<nav hidden><a href="#/catalogue/liste">Voir le catalogue</a></nav>'
            if(location.hash==='#/catalogue/liste')catalog()
         }</script>""")
        def fake(route):
            history.append(route.request.method)
            url = route.request.url
            if url.startswith(portal.ORIGIN+"/espace-prive/"):
                if initial=="empty_workspace" and len(history)==1:
                    return route.fulfill(content_type="text/html",body="<main></main>")
                html = doc
                if initial != "error":
                    html += '<nav hidden><a href="#/catalogue/liste">Voir le catalogue</a></nav>'
                return route.fulfill(content_type="text/html; charset=utf-8",body=html)
            if url==BASE+"trainings":
                return route.fulfill(json={"items":[ROW],"numberOfItems":1})
            route.abort()
        page.route("**/*",fake)
        route = {"error":"erreur", "empty_workspace":"dossiers/en-cours", "already_open":"catalogue/liste"}[initial]
        page.goto(portal.ORIGIN+"/espace-prive/html/#/"+route)
        gate=portal.Catalogue(page,dict(intent={"operation":"check"},expires=time.time()+180),vault,PREFIX,lambda _:None)
        page.on("response",gate.capture)
        assert gate.run()=="catalogue_ready",gate.metrics()
        if initial!="already_open":
            assert gate.diag["workspace_restored"]
        assert bool(gate.diag.get("workspace_reload"))==(initial=="empty_workspace")
        assert len(history)==(3 if initial=="empty_workspace" else 2)
        assert vault.get(jobs.SNAPSHOT)["rows"]==[ROW]
        assert set(history)=={"GET"} and not gate.sent
        browser.close()


def test_sibling_without_a_counter_is_not_a_session(tmp_path):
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
        <button onclick="catalog()">Voir le catalogue</button><main></main>
        <script>
        const list = 'BASEURL', root = document.querySelector("main")
        async function catalog(){
          await fetch(list+'trainings')
          root.innerHTML='<header>Formation SSIAP 1 + SST <span>ID : SSIAP1</span><button onclick="actions()">2 actions</button></header><main id="actions"></main>'
        }
        async function actions() {
          await fetch(list+'trainings/SSIAP1/actions')
          document.querySelector('#actions').innerHTML =
            '<article>Puget-sur-Argens <span>ID : PUGET</span><button onclick="sessions()">1 session</button></article>' +
            '<section id="rows"></section><article>Paris <span>ID : PARIS</span> Mise à jour le 02/01/2099 · Aucune session</article>'
        }
        async function sessions() {
          await fetch(list+'trainings/SSIAP1/actions/PUGET/sessions')
          document.querySelector('#rows').innerHTML='<article>Du 03/01/2099 au 15/01/2099 <span>ID : S27</span> Active Ouverte</article>'
        }
        </script>""".replace("BASEURL", BASE)
        def fake(route):
            history.append(route.request.method)
            url = route.request.url
            if url.startswith(portal.ORIGIN+"/espace-prive/"):
                return route.fulfill(content_type="text/html; charset=utf-8",body=doc)
            if url==BASE+"trainings":
                return route.fulfill(json={"trainings":[dict(id="SSIAP1",title="SSIAP 1 + SST")],"totalCount":1})
            if url.endswith("/actions"):
                return route.fulfill(json=[dict(id=name,trainingId="SSIAP1") for name in ("PUGET","PARIS")])
            if url.endswith("/sessions"):
                return route.fulfill(json=[dict(id="S27",trainingId="SSIAP1",actionId="PUGET",
                    beginDate=ROW["start"],endDate=ROW["end"])])
            return route.abort()
        page.route("**/*",fake)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/tableau-de-bord")
        check = portal.Catalogue(page,dict(intent={"operation":"check"},expires=time.time()+180),vault,
                                 PREFIX,lambda _:None)
        page.on("response",check.capture)
        result = check.run()
        assert result=="catalogue_ready", check.metrics()
        assert check.diag["sibling_headers"]==1
        assert [r["ref"] for r in vault.get(jobs.SNAPSHOT)["rows"]]==["S27"]
        assert history==["GET"]*4 and not check.sent
        browser.close()


@pytest.mark.parametrize("title,reference,expected",[
    ("Agent de protection rapprochée", "macaprsst", "MAC A3P"),
    ("Agent de protection physique des personnes", "MAC-APR-SST", "MAC A3P"),
    ("MAC APR avec SST", "ref2027", "MAC A3P"),
    ("Maintien et actualisation des compétences en protection rapprochée", "ref2027", "MAC A3P"),
    ("Agent de protection rapprochée", "apr2024", "A3P"),
    ("TFP APS", "tfpaps", "APS"),
    ("SSIAP 1 + SST","SSIAP12022","SSIAP 1 + SST"),
])
def test_separate_mac_from_initial_titles_and_references(title,reference,expected):
    assert portal.course_of(title,reference)==expected
    offer = dict(id=reference,title=title,actions=[dict(id="PUGET",city="Puget-sur-Argens",
        sessions=[dict(id="A",beginDate=ROW["start"],endDate=ROW["end"])])])
    rows = list(portal.from_payload({"items":[offer]}))
    if expected.startswith("MAC "):
        assert not rows
    else:
        assert len(rows)==1 and rows[0]["course"]==expected


def test_unfiltered_empty_list_requires_both_known_parents():
    def get(url,**kwargs):
        return SimpleNamespace(status=200,url=url,body=lambda:b"[]",dispose=lambda:None)
    gate=portal.Catalogue(SimpleNamespace(url=portal.ORIGIN+"/espace-prive/html/#/catalogue"),
        dict(intent=dict(operation="check")),None,PREFIX,lambda _:None,client=SimpleNamespace(get=get))
    gate.descriptions={"SSIAP1":"SSIAP 1 + SST","ref":"Agent de protection rapprochée"}
    gate.action_ids={"SSIAP1":{"PUGET"},"ref":{"A2"}}
    gate.total=2
    gate.offer_counts={"SSIAP1":1,"ref":1}
    gate.by_action[("SSIAP1","PUGET")]={"S27":ROW}
    gate.action_counts[("SSIAP1","PUGET")]=1
    sample=SimpleNamespace(method="GET",url=BASE+"trainings/SSIAP1/actions/PUGET/sessions",all_headers=lambda:{})
    gate.pages.remember("sessions",sample,("SSIAP1","PUGET"),1)
    assert not gate.verified_tree([ROW])
    gate.additional_lists()
    assert gate.verified_tree([ROW])
    gate.action_counts[("ref","A2")]=1
    assert not gate.verified_tree([ROW])


@pytest.mark.parametrize("path,valid",[
    ("trainings/OLD/actions/OLDER/sessions",True),
    ("trainings/OLD/actions/OLDER/sessions?page=0",False),
    ("actions/OLDER/sessions",False),
    ("trainings/OLD_OLDER/sessions",True),
    ("trainings/"+portal.SIRET+"_OLD_OLDER/sessions",True),
])
def test_empty_list_requires_both_parents_and_no_filter(path,valid):
    from edof_catalogue_pages import Pages
    sample=SimpleNamespace(url=BASE+path,method="GET",all_headers=lambda:{})
    def get(url,**kwargs):
        assert not kwargs["max_redirects"]
        return SimpleNamespace(status=200,url=url,body=lambda:b'[]',dispose=lambda:None)
    helper=Pages(portal.ORIGIN+PREFIX,SimpleNamespace(get=get),lambda:None,{})
    helper.remember("sessions",sample,("OLD","OLDER"),10)
    assert helper.more("sessions",("ONE","A1"))==[]
    assert (("ONE","A1") in helper.empty_actions)==valid


def test_unfiltered_combined_key_can_identify_equal_offer_and_action_ids():
    def get(url,**kwargs):
        assert url==BASE+"actions/"+portal.SIRET+"_SAME_SAME/sessions"
        return SimpleNamespace(status=200,url=url,body=lambda:b"[]",dispose=lambda:None)
    gate=portal.Catalogue(SimpleNamespace(url=portal.ORIGIN+"/espace-prive/html/#/catalogue"),
        dict(intent=dict(operation="check")),None,PREFIX,lambda _:None,client=SimpleNamespace(get=get))
    gate.descriptions={"SSIAP1":"SSIAP 1 + SST","SAME":"TFP APS"}
    gate.action_ids={"SSIAP1":{"PUGET"},"SAME":{"SAME"}}
    gate.total=2
    gate.offer_counts={"SSIAP1":1,"SAME":1}
    gate.by_action[("SSIAP1","PUGET")]={"S27":ROW}
    gate.action_counts[("SSIAP1","PUGET")]=1
    sample=SimpleNamespace(method="GET",url=BASE+"actions/"+portal.SIRET+"_SSIAP1_PUGET/sessions",all_headers=lambda:{})
    gate.pages.remember("sessions",sample,("SSIAP1","PUGET"),1)
    gate.additional_lists()
    assert gate.verified_tree([ROW])
    assert gate.diag["empty_actions"]==1 and not gate.sent
    gate.action_counts[("SAME","SAME")]=1
    assert not gate.verified_tree([ROW])
    assert gate.diag["coverage_gap"][:4]==["sessions","APS",1,0]
    assert "SAME" not in repr(gate.metrics())


@pytest.mark.parametrize("title",[
    "SSIAP 1 par équivalence",
    "Module complémentaire SSIAP 1",
    "Module complémentaire pour agent de protection rapprochée",
])
def test_complementary_pathways_are_identified_separately_from_initial_sessions(title):
    gate=portal.Catalogue(None,dict(intent={"operation":"check"}),None,PREFIX,None)
    gate.total=2
    gate.descriptions={"SSIAP1":"SSIAP 1 + SST","SSIAP2":title}
    gate.offer_counts={"SSIAP1":1,"SSIAP2":1}
    gate.action_ids={"SSIAP1":{"PUGET"}}
    gate.by_action[("SSIAP1","PUGET")]={"S27":ROW}
    gate.action_counts[("SSIAP1","PUGET")]=1
    assert portal.course_of(title,"SSIAP2") not in portal.COURSES
    assert gate.verified_tree([ROW])
    other=dict(id="SSIAP2",title=title,actions=[dict(id="PUGET",city="Puget-sur-Argens",
        sessions=[dict(id="S27",beginDate=ROW["start"],endDate=ROW["end"])])])
    assert not list(portal.from_payload({"items":[other]}))
    gate.descriptions["SSIAP2"]="SSIAP 2"
    assert not gate.verified_tree([ROW])
    del gate.descriptions["SSIAP2"]
    gate.descriptions["MISC"]="Protection rapproch."
    gate.offer_counts["MISC"]=gate.offer_counts.pop("SSIAP2")
    assert not gate.verified_tree([ROW])
    assert gate.diag["coverage_gap"]==["course",False]


def test_catalogue_get_keeps_its_original_scope_while_body_arrives():
    gate=portal.Catalogue(None,dict(intent={"operation":"check"}),None,PREFIX,None)
    gate.diag["stage"]="offers"
    request=SimpleNamespace(method="GET",url=BASE+"trainings")
    def first_page():
        gate.diag["stage"]="actions"
        gate.current_offer=dict(ref="F1",course="A3P",line="A3P")
        return b'{"trainings":[{"id":"F1","title":"A3P"}],"totalCount":1}'
    gate.capture(SimpleNamespace(request=request,url=request.url,status=200,body=first_page))
    assert gate.descriptions=={"F1":"A3P"} and gate.total==1 and not gate.action_ids
    gate.diag["stage"]="sessions"
    gate.current_action=dict(ref="ONE",line="Puget")
    def listing():
        gate.current_offer=dict(ref="F2",course="A3P",line="A3P")
        gate.current_action=dict(ref="TWO",line="Paris")
        return b'[{"trainingId":"F1","actionId":"ONE","id":"S","beginDate":"2099-01-03","endDate":"2099-01-15"}]'
    gate.capture(SimpleNamespace(request=request,url=BASE+"trainings/F1/actions/ONE/sessions",status=200,body=listing))
    assert list(gate.by_action)==[("F1","ONE")]
    assert gate.by_action[("F1","ONE")]["S"]["city"]=="puget"


@pytest.mark.parametrize("reason",["sent","armed","redirect","denied","form","already_reloaded","stopped"])
def test_workspace_timeout_cannot_restart_a_form_or_login(tmp_path,reason):
    pw=pytest.importorskip("playwright.sync_api")
    from edof_server_browser import LIST_URL
    class NoMenu:
        def wait_for(self,**kwargs):
            raise pw.TimeoutError("no menu")
        def count(self):
            return int(reason=="form")
    missing = NoMenu()
    class PrivatePage:
        url=LIST_URL
        def locator(self,selector):
            if reason=="redirect":
                self.url=portal.ORIGIN+"/espace-prive/html/#/other"
            return SimpleNamespace(first=missing,count=missing.count)
        def reload(self,**kwargs):
            pytest.fail("unexpected reload")
    gate=portal.Catalogue(PrivatePage(),dict(intent={"operation":"check"},expires=time.time()+180),
        Vault(tmp_path,connector_key("t"*40)),PREFIX,lambda _:None)
    gate.sent = reason=="sent"
    gate.armed = reason=="armed"
    gate.workspace_denied = reason=="denied"
    gate.pages.stopped = reason=="stopped"
    gate.diag["workspace_reload"] = reason=="already_reloaded"
    with pytest.raises(portal.Incomplete):
        gate.enter_workspace()


@pytest.mark.parametrize("data,expected", [
    ({"statusCode": 12}, "unknown"),
    ({"sessionStatus":"ACTIVE"}, "unknown"),
    ({"isOpenToRegistration": False, "sessionStatus":"ACTIVE"}, "closed"),
    ({"openForSubscription": True}, "open"),
    ({"openForSubscription": "false"}, "unknown"),
    ({"registrationStatus": "FERMÉE"}, "closed"),
    ({"registrationStatus": "OPEN", "registrationOpen":False}, "unknown"),
    ({"statusCode": "REGISTRATION_CLOSED"}, "closed"),
])
def test_registration_is_not_publication(data, expected):
    assert portal.flags(data)["registration"] == expected


@pytest.mark.parametrize("caption,expected", [
    ("Active", "unknown"), ("Active · non ouverte à l’inscription", "closed"),
    ("Inscriptions ouvertes", "open"), ("Ouvrir à l'inscription", "unknown"),
    ("Active · Inscriptions fermées", "closed"), ("Fermée Ouverte", "unknown"),
])
def test_session_registration_badges(caption,expected):
    item = dict(ref="OUVERTE", line="ID : OUVERTE 12/06/2099 au 30/06/2099 "+caption)
    row = portal.session_row(dict(ref="F",course="APS",line="Active Ouverte"),
                             dict(ref="A",line="Puget · Inscriptions ouvertes"),item)
    assert row["registration"]==expected


@pytest.mark.parametrize("inline,as_of", [(False,None), (True,None), (True,"2099-02-15")],
                         ids=["floating-menu", "edof-session-cards", "last-day-on-next-page"])
def test_catalogue_reads_visible_and_collapsed_registration_without_selecting_any_action(tmp_path, inline, as_of):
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
        doc = HTML.replace('function sessions() {',"""async function sessions() {
          await fetch('"""+BASE+"""trainings/SSIAP1/actions/PUGET/sessions')
          document.querySelector('#sessions').innerHTML =
            '<header>Du 03/01/2098 au 15/01/2098 <span>ID : S26</span> Active <i aria-label="Inscriptions ouvertes">●</i><button>Opérations</button></header>'+
            '<button onclick="moreDates(this)">Afficher plus de sessions</button>'
        }
        function moreDates(btn) {
          btn.remove()
          document.querySelector('#sessions').insertAdjacentHTML('beforeend',
             '<header>Du 03/01/2099 au 15/01/2099 <span>ID : S27</span> Active <button onclick="show(this)">Opérations</button></header>'+
             '<header>Du 03/02/2099 au 15/02/2099 <span>ID : S28</span> Active <button onclick="show(this)">Opérations</button></header>')
        }
        document.addEventListener('keydown',e=>{ if(e.key==='Escape')document.querySelector('[role=menu]')?.remove() })
        function show(btn) {
          const verb=btn.parentNode.innerText.includes('S27')?'Ouvrir':'Fermer'
          document.body.insertAdjacentHTML('beforeend','<div role="menu"><button onclick="closeOne()">'+verb+' à l’inscription</button></div>')
        }
        function unused() {""")
        if inline:
            doc = HTML.split('function actions() {')[0] + """
            function actions() {
              document.querySelector('#actions').innerHTML =
                '<article class="action card"><header><a>ID : PUGET</a> Active</header><div>Puget-sur-Argens '+
                '<p>Opérations</p>Dernière modification : 23 décembre 2026</div>'+
                '<div id="sessions"></div><button onclick="sessions()">3 sessions programmées</button></article>'
            }
            function card(ref,month,cmd) {
              return `<article class="session card">
                <div><a>03 ${month} au 15 ${month}</a><p>ID&nbsp;: <span>${ref}</span></p></div>
                <div>Active (La session est garantie)
                  <span class="dropdown__title"><p>Opérations</p>arrow_drop_down</span>
                  <ul class="dropdown__list"><li><a href="#" class="dropdown__list__item"
                    onclick="closeOne()"><span>${cmd} À l'inscription</span></a></li></ul></div></article>`
            }
            async function sessions() {
              await fetch('"""+BASE+"""trainings/SSIAP1/actions/PUGET/sessions')
              document.querySelector('#sessions').innerHTML =
                card('S26','janvier 2098','Fermer')+card('S27','janvier 2099','Ouvrir')+
                '<button class="accordion__title" onclick="moreDates(this)">Afficher plus de sessions</button>'
            }
            function moreDates(btn) {
              btn.remove()
              document.querySelector('#sessions').insertAdjacentHTML('beforeend',card('S28','février 2099','Fermer'))
            }
            function closeOne() { fetch('"""+TARGET+"""/close',{method:'PUT'}) }
            </script>"""
        def handle(route):
            history.append(route.request.method)
            url = route.request.url
            if url.startswith(portal.ORIGIN+"/espace-prive/"):
                return route.fulfill(content_type="text/html; charset=utf-8",body=doc)
            if url == BASE+"trainings":
                return route.fulfill(json={"items":[{},{},{}],"numberOfItems":1})
            if url.endswith("/sessions"):
                return route.fulfill(json=[dict(id=ref,trainingId="SSIAP1",actionId="PUGET",statusCode=12,
                    beginDate=month+"-03",endDate=month+"-15")
                    for ref,month in [("S26","2098-01"),("S27","2099-01"),("S28","2099-02")]])
            route.abort()
        page.route("**/*",handle)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/tableau-de-bord")
        check = portal.Catalogue(page,dict(intent={"operation":"check"},expires=time.time()+180),vault,PREFIX,lambda _:None)
        if as_of:
            check.today = as_of
        page.on("response",check.capture)
        assert check.run()=="catalogue_ready", check.metrics()
        expected = {"S26":"open", "S27":"closed", "S28":"open"}
        if as_of:
            # Only S28 is still in progress. Do not read historical menus
            # or count this last-day session among the upcoming dates.
            expected.update(S26="unknown", S27="unknown")
            assert sum(check.diag["upcoming_registrations"].values()) == 0
        assert {r["ref"]:r["registration"] for r in vault.get(jobs.SNAPSHOT)["rows"]} == expected, check.metrics()
        assert history==["GET"]*3 and not check.sent and not check.armed
        if inline:
            assert check.diag.get("registration_expansions")==1
            assert not check.diag.get("registration_menus")
        browser.close()
