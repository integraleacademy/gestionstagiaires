from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
import json
import os
import time

import pytest

import edof_catalogue as jobs
import edof_catalogue_portal as portal
from edof_server_browser import WORKSPACE_API_PREFIX as PREFIX
from edof_server_test import ServerTestStore
from edof_gmail import connector_key, Vault
from cpf_provider import ProviderStore

BASE=portal.ORIGIN+PREFIX+"organisms/current/"
TARGET=BASE+"trainings/OF/actions/PARIS/sessions"
ROW=dict(offer="OF",action="PARIS",city="paris",course="DIRIGEANT initial",ref="PREV",
         start="2099-01-03",end="2099-02-02",state="active",registration="open")
NEW=dict(start="2099-09-06",end="2099-10-21",reference="DESPPARIS20990906")
INTENT=dict(operation="create",key=jobs.key(ROW),version="v1",sid="demo",**NEW)


def snapshot():
    return dict(rows=[ROW],version="v1",complete=True,checked=time.time())


def test_duplicate_waits_for_identifier_without_a_second_click():
    page = MagicMock()
    field = page.locator.return_value
    field.count.side_effect = [0,1]
    page.get_by_role.return_value.count.return_value = 0
    field.filter.return_value.count.return_value = 1
    field.filter.return_value.input_value.return_value = NEW["reference"]
    page.get_by_role.return_value.filter.return_value.count.return_value = 1
    page.get_by_label.return_value.count.return_value = 0
    job = SimpleNamespace(intent=INTENT, diag={}, page=page, guard=MagicMock())
    portal.Catalogue.prepare_duplicate(job)
    field.or_.return_value.or_.return_value.filter.return_value.first.wait_for.assert_called_once()
    job.guard.assert_called_once()
    field.filter.return_value.fill.assert_called_once_with(NEW["reference"])
    page.get_by_role.return_value.filter.return_value.click.assert_called_once()


@pytest.mark.parametrize("code,sent,expected,detail", [
    ("catalogue_blocked",False,"catalogue_blocked","erreur à l’ouverture du formulaire"),
    ("catalogue_blocked",True,"catalogue_uncertain","Résultat non confirmé"),
    ("catalogue_unavailable",False,"catalogue_unavailable","avant la création"),
    ("catalogue_uncertain",False,"catalogue_uncertain","Résultat non confirmé"),
])
def test_automatic_attempt_history_contains_only_safe_details(tmp_path,code,sent,expected,detail):
    s = ServerTestStore(tmp_path)
    with s.connect() as db:
        jobs.install(db)
        now = time.time()
        intent = dict(operation="create",row=ROW,automatic=True,sid="demo",**NEW)
        db.execute("INSERT INTO catalogue_requests VALUES(?,?,?,?,?,?,?,?,NULL)",
                   ("req",now-2,now,1,"create",json.dumps(intent),code,"job"))
        metrics = dict(sent=sent,step="identifier",form_read_status=500,
                       controls_on_form=dict(labels=["erreur","private text"],inputs=0))
        db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?)",
                   ("job","owner",now-1,now,"catalogue",json.dumps({"diagnostics":{"catalogue":metrics}})))
        event, = jobs.history(db)
        assert event["code"] == expected and detail in event["message"]
        assert event["model_key"] == jobs.key(ROW) and event["requested"] == now-2
        assert "private" not in json.dumps(event) and "diagnostics" not in event
        assert bool(event.get("unsent")) == (code=="catalogue_unavailable" and not sent)
        if expected=="catalogue_blocked":
            assert "HTTP 500" in event["message"]
            db.execute("DELETE FROM jobs")
            assert jobs.history(db)[0]["message"] == jobs.MESSAGES[code]


def test_creation_needs_fresh_complete_read_and_unique_dates_and_ref():
    assert jobs.check_intent(INTENT,snapshot())["reference"]==NEW["reference"]
    for change in (dict(complete=False),dict(rows=[ROW,dict(ROW,ref=NEW["reference"].lower())]),
                   dict(rows=[ROW,dict(ROW,ref="ANOTHER",start=NEW["start"],action="OTHER")]),
                   dict(rows=[dict(ROW,city="")]),dict(rows=[dict(ROW,state="archivee")]),
                   dict(checked=time.time()-1810)):
        with pytest.raises(ValueError):
            jobs.check_intent(INTENT,dict(snapshot(),**change))
    for ref in ("","PREV","../x","Q"*33):
        with pytest.raises(ValueError):
            jobs.check_intent(dict(INTENT,reference=ref),snapshot())


def test_creation_only_scoped_post_to_collection():
    intent=jobs.check_intent(INTENT,snapshot())
    body=dict(id=NEW["reference"],actionId="PARIS",trainingId="OF",beginDate=NEW["start"],endDate=NEW["end"])
    def permitted(url=TARGET,method="POST",data=body):
        return portal.allows_creation(url,PREFIX,method,data,intent)
    assert permitted() and permitted(url=BASE+"sessions")
    assert permitted(url=TARGET+"?validate=true")
    dates=dict(beginDate=NEW["start"],endDate=NEW["end"],guaranteed=False)
    qualified=TARGET+"?sessionId="+NEW["reference"]
    assert permitted(url=qualified,data=dates)
    assert permitted(url=qualified+"&draft=false",data=dict(session=dates))
    assert permitted(url=TARGET+"?validate=true",data=dict(session=dates,sessionId=NEW["reference"]))
    for address in (TARGET,qualified+"&sessionId=PREV",TARGET+"?sessionId=PREV",qualified+"&open=true",
                    qualified+"&draft=true",qualified+"&statusCode=ACTIVE",qualified+"&newSessionId=OTHER",
                    qualified+"&xyz=123",qualified.replace("PARIS/","OTHER/")):
        assert not permitted(url=address,data=dates)
    for conflict in (dict(sessionId="PREV"),dict(id="OTHER"),dict(beginDate=ROW["start"]),dict(isOpen=True)):
        assert not permitted(url=qualified,data=dict(dates,**conflict))
    assert not permitted(url=TARGET+"?validate=true&open=true")
    assert not permitted(url=TARGET+"?draft=true")
    assert permitted(url=BASE+"actions/"+portal.SIRET+"_OF_PARIS/sessions")
    assert not permitted(method="PUT")
    assert not permitted(url=BASE+"sessions",data={k:v for k,v in body.items() if k!="actionId"})
    for url in (TARGET+"/PREV",TARGET+"?open=true",TARGET.replace("PARIS","PUGET"),TARGET.replace("OF/","OF2/"),
                BASE+"registration-folders",TARGET.replace(portal.ORIGIN,"https://other.invalid")):
        assert not permitted(url=url)
    for change in (dict(id="PREV"),dict(id=None),dict(actionId="OTHER"),dict(trainingId="WRONG"),dict(isOpen=True),
                   dict(statusCode="ACTIVE"),dict(beginDate="2099-02-04"),dict(siret="00000000000000")):
        assert not permitted(data=dict(body,**change))


def test_scheduled_reads_calendar_weekends_retries_and_no_writes(tmp_path,monkeypatch):
    s=ServerTestStore(tmp_path)
    s.connector_key=connector_key("x"*40)
    active=ProviderStore(tmp_path).switch("integrale",0,"test")
    worker=SimpleNamespace(provider="integrale",owner="admin",process=SimpleNamespace(poll=lambda:None))
    now=datetime(2026,12,19,6,59,tzinfo=jobs.PARIS)  # Saturday
    monkeypatch.setattr(jobs,"available",lambda *a,**kw:True)
    monkeypatch.setattr(jobs,"time",SimpleNamespace(time=lambda:now.timestamp()))
    def run(status):
        spec=jobs.next_job(s,worker,active,now)
        assert spec["intent"]==dict(operation="check")
        assert jobs.claim(s,spec,spec["catalogue_id"])
        jobs.complete(s,spec,dict(code=status))
        with s.connect() as db:
            assert jobs.audit(jobs.latest(db))["automatic"]
    assert not jobs.next_job(s,worker,active,now)
    now+=timedelta(minutes=1)
    run("catalogue_partial")
    now+=timedelta(minutes=14)
    assert not jobs.next_job(s,worker,active,now)
    now+=timedelta(minutes=1)
    run("catalogue_unavailable")
    now+=timedelta(minutes=60)
    run("catalogue_partial")
    now+=timedelta(hours=3)
    assert not jobs.next_job(s,worker,active,now)
    now+=timedelta(days=1)
    run("catalogue_ready")
    now+=timedelta(hours=2)
    assert not jobs.next_job(s,worker,active,now)


HTML="""<!doctype html><meta charset="utf-8">
<button onclick="catalog()">Voir le catalogue</button><main></main>
<script>
const root=document.querySelector('main'), base="BASEURL", path="COLLECTION"
async function catalog() {
  await fetch(base+'trainings')
  root.innerHTML='<div>1 formation</div><article><header>Formation dirigeant d\\'une entreprise de sécurité privée (DESP) <span>ID : OF</span><button onclick="actions()">1 action</button><button>Opérations</button></header><div id="actions"></div></article>'
}
async function actions() {
  const parents=await (await fetch(base+'trainings/OF/actions')).json()
  document.querySelector('#actions').innerHTML='<header>Paris <span>ID : PARIS</span><button onclick="sessions()">'+parents[0].numberOfSessions+' sessions</button><button>Opérations</button></header><div id="sessions"></div>'
}
async function sessions() {
  const rows=await (await fetch(path)).json()
  document.querySelector('#sessions').innerHTML=rows.map(r=>'<header>'+r.beginDate+' au '+r.endDate+' <span>ID : '+r.id+'</span> '+(r.id==='PREV'?'Active Ouverte':'Validée')+' <button onclick="menu()">Opérations</button></header>').join('')
}
function menu() {root.insertAdjacentHTML('beforeend','<button onclick="duplicate()">Dupliquer</button>')}
function duplicate(){
  root.innerHTML='<label>Identifiant interne<input name="sessionId"></label><button onclick="dates()">Vérifier</button>'
}
function dates(){
  root.insertAdjacentHTML('beforeend','<label>Dates fixes<input type="radio" checked></label><input type="date"><input type="date"><textarea>Anciennes informations</textarea><button onclick="save()">Valider</button>')
}
function save(){
  const fields=document.querySelectorAll('input')
  if(document.querySelector('textarea').value)throw Error('Stale description')
  fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({id:fields[0].value,
     trainingId:"OF",actionId:"PARIS",beginDate:fields[2].value,endDate:fields[3].value})})
}
</script>""".replace("BASEURL",BASE).replace("COLLECTION",TARGET)


@pytest.mark.parametrize("collision,hover",[
    (False,False),(True,False),(False,True),(False,"query"),(False,"group"),(False,"native"),
    (False,"sibling"),(True,"sibling"),(False,"wrong_parent"),
])
def test_create_offline_real_form_readback_and_collision(tmp_path,collision,hover):
    pw=pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        try:
            browser=driver.chromium.launch(executable_path=os.getenv("EDOF_TEST_CHROMIUM"))
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium absent")
            raise
        page=browser.new_page(offline=True)
        vault=Vault(tmp_path,connector_key("t"*40))
        snap=snapshot()
        vault.put(jobs.SNAPSHOT,snap)
        intent=jobs.check_intent(INTENT,snap)
        data=[dict(id="PREV",actionId="PARIS",trainingId="OF",beginDate=ROW["start"],endDate=ROW["end"])]
        if collision:
            data.append(dict(data[0],id="OTHER",beginDate=NEW["start"],endDate=NEW["end"]))
        html=HTML
        sibling = hover in ("sibling","wrong_parent")
        if sibling:
            # The next action has a last-modified date but no numeric session count.
            html = html.replace('1 action</button>', '2 actions</button>').replace(
                '<div id="sessions"></div>', '<div id="sessions"></div>'
                '<article>Puget <span>ID : PUGET</span> Mise à jour le 02/01/2099 · Aucune session</article>')
        if hover:
            html=html.replace('onclick="menu()"','onmouseenter="menu()"').replace(
                'onclick="duplicate()">Dupliquer</button>', 'onclick="duplicate()"><i>content_copy</i> Dupliquer la session</button>').replace(
                '<button onclick="save()">Valider</button>', '<a onclick="save()"><i>check_circle_outline</i> Valider la session</a>')
        if hover=="query":
            html=html.replace('<button onmouseenter="menu()">Opérations</button>',
                '<div class="dropdown-toggle" style="height:0" onmouseenter="menu()"><span>Opérations</span></div>')
            html=html.replace('fetch(path,{method:"POST"', 'fetch(path+"?sessionId="+fields[0].value+"&validate=true",{method:"POST"')
            html=html.replace("id:fields[0].value,","")
        if hover=="native":
            html=html.replace('fetch(path,{method:"POST"', 'fetch(path+"?targetStatus=VALIDATED",{method:"POST"')
            html=html.replace("id:fields[0].value,","customId:fields[0].value,").replace('trainingId:"OF",actionId:"PARIS",','guaranteed:false,')
        if hover=="group":
            data.insert(0,dict(data[0],id="FIRST",beginDate="2098-01-03",endDate="2098-02-02"))
            data.append(dict(data[1],id="LAST",beginDate="2099-04-04",endDate="2099-05-04"))
            html=html.replace('<div id="sessions">','<div id="sessions" aria-expanded="true">').replace(
                '<button onmouseenter="menu()">Opérations</button>',
                """<div onclick="if(this.dataset.id===\\'PREV\\')menu()" data-id="'+r.id+'"><span>Opérations</span></div>""")
        writes=[]
        def intercept(route):
            req=route.request
            if req.method=="GET":
                if req.url.startswith(portal.ORIGIN+"/espace-prive/"):
                    return route.fulfill(content_type="text/html; charset=utf-8",body=html)
                if req.url==BASE+"trainings":
                    return route.fulfill(json={"items":[{"id":"OF","title":"Formation dirigeant d'entreprise de sécurité privée (DESP)"}],"numberOfItems":1})
                if req.url==BASE+"trainings/OF/actions":
                    actions=[dict(id="PARIS",trainingId="OF",numberOfSessions=len(data))]
                    if sibling:
                        actions.append(dict(id="PUGET",trainingId="OTHER" if hover=="wrong_parent" else "OF",
                                            numberOfSessions=0))
                    return route.fulfill(json=actions)
                if req.url==TARGET:
                    return route.fulfill(json=data)
                return route.abort()
            if not gate.allows(req):
                return route.abort()
            writes.append(req.method)
            posted=req.post_data_json
            if hover=="query":
                assert req.url==TARGET+"?sessionId="+NEW["reference"]+"&validate=true"
                posted["id"]=NEW["reference"]
            if hover=="native":
                assert req.url==TARGET+"?targetStatus=VALIDATED"
                assert gate.diag["attempt"]["native"]
                posted.update(id=posted["customId"],trainingId="OF",actionId="PARIS")
            data.append(posted)
            return route.fulfill(status=201,json={})
        page.route("**/*",intercept)
        page.goto(portal.ORIGIN+"/espace-prive/html/#/tableau-de-bord")
        gate=portal.Catalogue(page,dict(intent=intent,expires=time.time()+180),vault,PREFIX,lambda _:None)
        page.on("response",gate.capture)
        page.on("response",gate.observe)
        result=gate.run()
        blocked = collision or hover=="wrong_parent"
        assert result==("catalogue_stale" if blocked else "catalogue_confirmed"),gate.metrics()
        assert writes==([] if blocked else ["POST"])
        original=data[1 if hover=="group" else 0]
        assert original["id"]=="PREV" and original["beginDate"]==ROW["start"]
        if not blocked:
            assert sum(r["ref"]==NEW["reference"] for r in vault.get(jobs.SNAPSHOT)["rows"])==1
        browser.close()


def test_placeholder_cannot_replace_previous_catalogue(tmp_path,monkeypatch):
    vault=Vault(tmp_path,connector_key("t"*40))
    original=snapshot()
    vault.put(jobs.SNAPSHOT,original)
    gate=portal.Catalogue(SimpleNamespace(url=portal.ORIGIN+"/espace-prive/html/"),
                       dict(intent={"operation":"check"},expires=time.time()+180),vault,PREFIX,lambda _:None)
    monkeypatch.setattr(gate,"traversal",lambda:([], True))
    assert gate.run()=="catalogue_unavailable"
    assert vault.get(jobs.SNAPSHOT)==original
    assert not gate.sent


def test_hidden_badge_never_overrides_an_observed_status_or_date():
    hidden=dict(ROW,state="unknown",registration="unknown")
    for op in ("create","update"):
        assert portal.enrich_status(hidden,ROW,op)==ROW
        for changes in (dict(state="brouillon"),dict(state="archivee"),dict(start="2099-01-05"),
                        dict(ref="OTHER"),dict(city="puget"),dict(action="OTHER")):
            assert portal.enrich_status(hidden,dict(ROW,**changes),op) is None
        assert portal.enrich_status(ROW,dict(ROW,state="validee"),op) is None
        assert portal.enrich_status(ROW,dict(ROW,registration="closed"),op) is None
    for op in ("open","close","delete"):
        assert portal.enrich_status(hidden,ROW,op) is None


@pytest.mark.parametrize("layout",["inline","arrow","disabled"])
def test_scoped_operations_never_choose_another_session(tmp_path,layout):
    pw=pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        try:
            browser=driver.chromium.launch(executable_path=os.getenv("EDOF_TEST_CHROMIUM"))
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium absent")
            raise
        page=browser.new_page(offline=True)
        def card(ref,kind):
            display="none" if kind=="arrow" else "block"
            disabled='aria-disabled="true"' if kind=="disabled" else ""
            return f"""<section><b>ID : {ref}</b> 03/01/2099 au 02/02/2099 Active
               <div><p>Opérations</p><button aria-haspopup="menu" onclick="this.nextElementSibling.style.display='block'">expand_more</button>
               <nav style="display:{display}"><a {disabled} onclick="document.title='{ref}'">Modifier</a>
               <a onclick="document.title='wrong'">Dupliquer</a></nav></div></section>"""
        html='<main aria-expanded="true">'+card("FIRST","inline")+card("PREV",layout)+card("NEXT","inline")+'</main>'
        page.route("**/*",lambda route: route.fulfill(content_type="text/html; charset=utf-8",body=html))
        page.goto(portal.ORIGIN+"/espace-prive/html/#/tableau-de-bord")
        intent=dict(operation="update",row=ROW,start=NEW["start"],end=NEW["end"])
        gate=portal.Catalogue(page,dict(intent=intent,expires=time.time()+180),None,PREFIX,lambda _:None)
        gate.page_number=1
        item=gate.scan()["records"][1]
        assert item["ref"]=="PREV"
        menu=gate.session_menu(item)
        gate.menu_number=item["i"]
        if layout=="disabled":
            with pytest.raises(portal.Incomplete):
                gate.menu_choice(menu)
            assert not page.title()
        else:
            gate.menu_choice(menu).click(timeout=2400)
            assert page.title()=="PREV"
        assert not gate.sent and not gate.armed
        browser.close()


def test_validated_portal_form_with_provider_reference_and_explicit_status():
    intent=jobs.check_intent(INTENT,snapshot())
    target=TARGET+"?targetStatus=VALIDATED"
    data=dict(customId=NEW["reference"],guaranteed=False,beginDate=NEW["start"],endDate=NEW["end"])
    def permitted(url=target,method="POST",body=data,verified=ROW):
        return portal.native_form_address(url,PREFIX,method,body,intent,verified)
    assert permitted()==TARGET
    assert not permitted(method="PUT")
    assert not permitted(verified=dict(ROW,state="archivee"))
    assert not permitted(verified=dict(ROW,city="puget"))
    for url in (target.replace("PARIS","PUGET"),target.replace("OF/","OTHER/"),target.replace("VALIDATED","ACTIVE"),
                target+"&open=true",target+"&targetStatus=VALIDATED",target.replace("targetStatus","registrationStatus"),
                target.replace("targetStatus","publish"),target.replace("targetStatus","delete"),target+"#session"):
        assert not permitted(url)
    for change in (dict(id="PREV"),dict(customId="PREV"),dict(customId="WRONG"),dict(beginDate=ROW["start"]),
                   dict(isOpen=True),dict(actionId="OTHER"),dict(trainingId="WRONG"),dict(statusCode="ACTIVE")):
        assert not permitted(body=dict(data,**change))
    for k in ("contactId","comment","address","referenceInfo","wrong"):
        assert not permitted(body={k if name=="customId" else name:v for name,v in data.items()})


def test_native_update_preserves_active_state_and_three_identifiers():
    row=dict(ROW,offer="COURSE",action="COURSE")
    intent=dict(operation="update",row=dict(row,state="unknown"),start=NEW["start"],end=NEW["end"])
    target=portal.ORIGIN+PREFIX+"trainings/COURSE/actions/COURSE/sessions/PREV"
    url=target+"?newStatus=ACTIVE"
    body=dict(customId="PREV",id="PREV",actionId="COURSE",trainingId="COURSE",statusCode=12,
              guaranteed=False,beginDate=NEW["start"],endDate=NEW["end"])
    def permitted(address=url,method="PUT",data=body,verified=row):
        return portal.native_form_address(address,PREFIX,method,data,intent,verified)
    assert permitted()==target
    assert not permitted(verified=dict(row,state="validee"))
    assert not permitted(verified=None)
    assert not permitted(method="POST")
    for address in (url+"&close=true",url.replace("ACTIVE","VALIDATED"),url.replace("newStatus","registrationStatus"),
                    url.replace("PREV","OTHER"),url.replace("actions/COURSE","actions/OTHER")):
        assert not permitted(address)
    for change in (dict(id="OTHER"),dict(trainingId="OTHER"),dict(actionId="OTHER"),dict(statusCode="VALIDATED"),
                   dict(endDate=ROW["end"]),dict(isOpen=False)):
        assert not permitted(data=dict(body,**change))
