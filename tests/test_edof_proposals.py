"""A private synthetic EDOF portal; no external requests or real notifications."""
from copy import deepcopy
import datetime as dt
import json
from types import SimpleNamespace
from unittest.mock import Mock
from werkzeug.datastructures import MultiDict

import pytest

import edof_directory as directory
import edof_proposal as offer
import edof_proposal_jobs as jobs
from cpf_provider import ProviderStore
from edof_gmail import Vault, connector_key
from edof_server_browser import API_PREFIX, EDOF_HOST
from test_integrale_edof_dashboard import site

FOLDER = "100002"
URL = "https://"+EDOF_HOST+API_PREFIX+FOLDER
DAY = (dt.datetime.now(offer.PARIS).date()+dt.timedelta(days=50)).isoformat()
END = (dt.date.fromisoformat(DAY)+dt.timedelta(days=10)).isoformat()
OPTIONS = {"trainingPaces":{"p":"Temps partiel"},"typeOfTrainingCourse":{"2":"Parcours individualisé"},
           "teachingModalities":{"0":"Présentiel","1":"Mixte","2":"À distance"},
           "countryCode":{"FR":"France"}, "roadType":{"R":"Rue"}, "repetitionIndex":{"BIS":"Bis"}}


def official():
    return {"id":FOLDER,"trainingId":directory.SIRET+"_offre","attendee":{"firstName":"Anne","lastName":"Exemple"},
            "currentState":"notProcessed","minDate":DAY,"ableToValidate":True,"changingStateDate":DAY,
            "trainingActionInfo":{"title":"Formation test","trainingGoal":"Objectifs du parcours","expectedResult":"Résultats du parcours",
             "content":"Programme du parcours","sessionStartDate":None,"sessionEndDate":None,"teachingModalities":"2",
             "typeOfTrainingCourse":2,"trainingPaces":["p"],"weeklyDuration":None,"indicativeDuration":None,
             "hoursInCenter":0,"hoursInCompany":0,"vat":1400,"totalIncl":1400,"doesPriceIncludeMontantFraisExam":"NONE",
             "sessionId":directory.SIRET+"_session","conditionsPrerequisitesDetails":"Conditions catalogue",
             "infosBlocsCompetences":{"blocsModifiables":True,"blocsRetenus":[{"code":"BC01","libelle":"Surveiller"}],"blocsExclus":[]}}}


def terms(raw):
    source=offer.project(raw)
    submitted={**source["values"],"priceTotal":"1500,00","sessionStartDate":DAY,"sessionEndDate":END,
               "indicativeDuration":"35","weeklyDuration":"35","hoursInCenter":"28","hoursInCompany":"7"}
    return offer.validate(submitted,source,OPTIONS)


class Portal:
    def __init__(self):
        self.raw=official()
        self.writes=[]
        self.refused=False
        self.drop_reply=False
        self.ignore_edit=False
    def response(self,url,state,data):
        return SimpleNamespace(status=state,url=url,json=lambda:deepcopy(data),body=lambda:json.dumps(data).encode(),dispose=lambda:None)
    def get(self,url,**args):
        assert args["max_redirects"]==0
        if url==URL:
            return self.response(url,200,self.raw)
        assert url.startswith("https://"+EDOF_HOST+"/edof-api/v1/api/public/")
        key = next(k for k,v in offer.ENUMS.items() if v==url.rsplit("/",1)[1])
        return self.response(url,200,[{"code":k,"label":v} for k,v in OPTIONS[key].items()])
    def put(self,url,**args):
        assert args["max_redirects"]==0 and args["headers"]["Current-Siret"]==directory.SIRET
        assert args["headers"]["x-icdc-dgefp-token"]=="synthetic"
        assert "cookie" not in args["headers"]
        body=args["data"]
        self.writes.append(url)
        if url==URL:
            assert body["attendee"]==self.raw["attendee"]
            if not self.ignore_edit:
                self.raw=deepcopy(body)
        else:
            assert url==URL+"/status" and body=={"state":"VALIDATED"}
            if self.refused:
                return self.response(url,422,{"message":"Certification non habilitée"})
            self.raw["currentState"]="validated"
            if self.drop_reply:
                raise TimeoutError()
        return self.response(url,200,self.raw)


@pytest.fixture
def conn(tmp_path):
    gate=ProviderStore(tmp_path)
    gate.switch("integrale",0,"admin")
    vault=Vault(tmp_path,connector_key("synthetic-private-connector"*2))
    portal=Portal()
    witness=Mock(method="GET",url=URL)
    witness.all_headers.return_value={"x-icdc-dgefp-token":"synthetic","cookie":"do-not-forward"}
    return SimpleNamespace(path=tmp_path,gate=gate,vault=vault,portal=portal,witness=witness,ctx=SimpleNamespace(request=portal))


def run(c,spec):
    return jobs.perform(c.ctx,c.witness,spec,c.path,c.vault,API_PREFIX,EDOF_HOST)


def prepare(c):
    row=directory.project(c.portal.raw)
    token=jobs.request_read(c.path,"owner",row)
    assert token==jobs.request_read(c.path,"owner",row)
    read=jobs.next_job(c.path,c.gate.state())
    assert read["mode"]=="proposal_read" and jobs.reading(c.path,read)
    assert run(c,read)["code"]=="proposal_loaded" and not c.portal.writes
    jobs.finish_read(c.path,read,"OK")
    source=c.vault.get(jobs.source_key("owner",FOLDER))
    values=terms(c.portal.raw)
    assert jobs.enqueue(c.path,"owner",1,row,source,values)=="queued"
    spec=jobs.next_job(c.path,c.gate.state())
    assert jobs.enqueue(c.path,"owner",1,row,source,values)=="queued"
    assert jobs.next_job(c.path,c.gate.state())==spec
    return spec


def test_real_proposal_edit_then_validate_and_apply_verified_receipt(conn):
    spec=prepare(conn)
    result=run(conn,spec)
    assert result["code"]=="proposal_confirmed" and conn.portal.writes==[URL,URL+"/status"]
    assert conn.portal.raw["trainingActionInfo"]["totalIncl"]==1500
    assert conn.portal.raw["trainingActionInfo"]["conditionsPrerequisitesDetails"]=="Conditions catalogue"
    jobs.complete(conn.path,spec,result,"Confirmée")
    assert jobs.next_job(conn.path,conn.gate.state()) is None
    snap={"checked":0,"rows":{FOLDER:directory.project(official())},"pending_ids":{FOLDER}}
    latest=jobs.with_receipts(conn.path,"owner",snap)
    assert latest["rows"][FOLDER]["state"]=="validated" and FOLDER not in latest["pending_ids"]
    assert jobs.with_receipts(conn.path,"other",snap)==snap


def test_ambiguous_validation_reconciles_without_repeating_a_write(conn):
    spec=prepare(conn)
    conn.portal.drop_reply=True
    with pytest.raises(TimeoutError):
        run(conn,spec)
    jobs.complete(conn.path,spec,{"code":"timeout"},"Vérification nécessaire")
    assert jobs.record(conn.path,FOLDER,"owner")["status"]=="uncertain"
    jobs.recheck(conn.path,FOLDER,"owner")
    rec=jobs.next_job(conn.path,conn.gate.state())
    assert rec["mode"]=="proposal_check"
    result=run(conn,rec)
    jobs.complete(conn.path,rec,result,"OK")
    assert jobs.record(conn.path,FOLDER,"owner")["status"]=="confirmed"
    assert conn.portal.writes==[URL,URL+"/status"]


@pytest.mark.parametrize("case",["other_state","stale","edit_not_recorded","refused","paused","wrong_witness"])
def test_no_false_confirmation_or_extra_write(conn,case):
    spec=prepare(conn)
    if case=="other_state":conn.portal.raw["currentState"]="canceled"
    if case=="stale":conn.portal.raw["trainingActionInfo"]["trainingGoal"]="Une autre proposition"
    if case=="edit_not_recorded":conn.portal.ignore_edit=True
    if case=="refused":conn.portal.refused=True
    if case=="paused":conn.gate.switch("wedof",1,"admin")
    if case=="wrong_witness":conn.witness.url=URL.replace(EDOF_HOST,"example.invalid")
    result=run(conn,spec)
    assert result["code"]!="proposal_confirmed"
    assert conn.portal.writes==([URL,URL+"/status"] if case=="refused" else [URL] if case=="edit_not_recorded" else [])
    if case=="refused": assert result["proposal_message"]=="Certification non habilitée"


def test_scope_and_amount_duration_validation_before_sending():
    raw=official()
    row=directory.project(raw)
    assert directory.in_scope(row)
    assert not directory.in_scope({**row,"request_date":"2025-12-31"})
    assert not directory.in_scope({**row,"session_start_date":"2025-12-31"})
    assert FOLDER in directory.with_pending({"checked":2,"rows":{}},{"checked":1,"rows":{FOLDER:row}})["rows"]
    src=offer.project(raw)
    good=terms(raw)
    for updates in ({"hoursInCompany":"25"},{"sessionEndDate":""},{"sessionStartDate":"2026-01-01"},
                    {"exam":"INCLUDED","montantFraisCertificationInclus":"1700"},{"weeklyDuration":"0"},
                    {"additionalFees":"70","additionalFeesDetails":""},{"teachingModalities":"0","roadName":""},
                    {"priceTotal":"50","vatInclTax20":"60"},{"blocks":[]},{"trainingPaces":["fake"]}):
        with pytest.raises(ValueError):
            offer.validate({**good,**updates},src,OPTIONS)


def test_dashboard_draft_load_send_auth_and_waiting_tab(site):
    client=site.client
    base=f"/admin/edof-test/dossiers/{FOLDER}/proposal/"
    detail=f"/admin/edof-test?section=requests&tab=request&folder={FOLDER}"
    assert "Proposition de commande EDOF" in client.get(detail).text
    assert client.post(base+"read").status_code==403
    result=client.post(base+"draft",data={"csrf":site.csrf,"priceTotal":"1510","sessionStartDate":DAY},follow_redirects=True)
    assert "Brouillon enregistré" in result.text and 'value="1510"' in result.text
    result=client.post(base+"read",data={"csrf":site.csrf},follow_redirects=True)
    assert "attente du connecteur" in result.text
    raw=official();source=offer.project(raw)
    site.vault.put(jobs.source_key(site.owner,FOLDER),source)
    site.vault.put(jobs.option_key(site.owner),OPTIONS)
    values=terms(raw)
    submitted=MultiDict({k:v for k,v in values.items() if k not in {"blocks","trainingPaces"}})
    submitted.update({"blocks":"BC01","trainingPaces":"p","csrf":site.csrf,"signature":source["signature"],"confirm":"yes","priceTotal":"1500"})
    assert "désactivé" in client.post(base+"submit",data=submitted,follow_redirects=True).text
    site.gate.switch("integrale",0,"admin")
    assert "Préparation de la transmission" in client.post(base+"submit",data=submitted,follow_redirects=True).text
    rec=jobs.record(site.store.directory,FOLDER,site.owner)
    updated={**raw,"currentState":"validated","trainingActionInfo":offer.amended(raw,values,OPTIONS)["trainingActionInfo"]}
    jobs.complete(site.store.directory,rec,{"code":"proposal_confirmed","proposal_receipt":directory.project(updated)},"Confirmée")
    assert FOLDER in client.get("/admin/edof-test?section=requests&tab=waiting").text
    assert FOLDER not in client.get("/admin/edof-test?section=requests&tab=request").text
    with client.session_transaction() as session:
        session["admin_role"]="viewer"
    for endpoint in ("draft","submit","read","recheck"):
        assert client.post(base+endpoint,data=submitted).status_code==403


def test_tax_breakdown_and_selected_catalogue_blocks_are_preserved():
    raw=official()
    raw["trainingActionInfo"]["infosBlocsCompetences"]["blocsExclus"]=[{"code":"BC02","libelle":"Intervenir"}]
    src=offer.project(raw)
    values={**terms(raw),"priceTotal":"1700","vatInclTax5":"105,50","vatInclTax20":"120","blocks":["BC02"],
            "teachingModalities":"0","countryCode":"FR","roadType":"R","roadName":"du Centre","city":"Puget-sur-Argens",
            "zipCode":"83480","exam":"INCLUDED","montantFraisCertificationInclus":"100"}
    v=offer.validate(values,src,OPTIONS)
    a=offer.amended(raw,v,OPTIONS)["trainingActionInfo"]
    assert (a["vat"],a["vatExclTax5"],a["vatExclTax20"],a["totalIncl"],a["totalExcl"])==(1474.5,100,100,1700,1674.5)
    assert a["presenceFraisCertification"] and a["fraisCertificationInclus"]
    assert a["infosBlocsCompetences"]["blocsRetenus"]==[{"code":"BC02","libelle":"Intervenir"}]
    assert a["address"]["city"]=="Puget-sur-Argens"


def test_interrupted_edit_can_be_reloaded_without_another_put(conn):
    spec=prepare(conn)
    assert jobs.fence(conn.path,spec,"saving")
    jobs.complete(conn.path,spec,{"code":"timeout"},"Connexion interrompue")
    jobs.recheck(conn.path,FOLDER,"owner")
    rec=jobs.next_job(conn.path,conn.gate.state())
    assert run(conn,rec)["code"]=="proposal_resume"
    assert not conn.portal.writes


def test_duplicate_validation_of_unchanged_offer_sends_only_the_status(conn):
    values=terms(conn.portal.raw)
    conn.portal.raw=offer.amended(conn.portal.raw,values,OPTIONS)
    src=offer.project(conn.portal.raw)
    jobs.enqueue(conn.path,"owner",1,directory.project(conn.portal.raw),src,values)
    assert run(conn,jobs.next_job(conn.path,conn.gate.state()))["code"]=="proposal_confirmed"
    assert conn.portal.writes==[URL+"/status"]


def test_form_visible_during_offer_read_and_on_failure(site):
    path = f"/admin/edof-test/dossiers/{FOLDER}/proposal/read"
    row = site.vault.get(directory.record_key(site.owner))["rows"][FOLDER]
    site.vault.put(directory.pending_key(site.owner), {"checked":20000, "rows":{
        FOLDER:{**row, "offer_summary":{"indicativeDuration":"35", "priceTotal":"1525.50"}}}})
    ticket = site.client.post(path, data={"csrf":site.csrf}, headers={"Accept":"application/json"}).json["poll_url"]
    pending = site.client.get(ticket)
    assert pending.json["status"] == "queued" and pending.headers["Cache-Control"] == "no-store"
    detail = pending.json["detail_url"]
    for status in ("queued", "reading", "finished"):
        html = site.client.get(detail).text
        assert '<meta http-equiv="refresh"' not in html
        assert 'name="sessionStartDate" value="2026-02-02"' in html
        assert 'name="sessionEndDate" value="2026-02-06"' in html
        assert 'name="indicativeDuration" value="35"' in html
        assert 'name="priceTotal" value="1525.50"' in html
        assert "Enregistrer le brouillon" in html
        assert "disabled>Valider et envoyer" in html
        if status == "queued":
            spec = jobs.next_job(site.store.directory, site.gate.state())
            assert jobs.reading(site.store.directory, spec)
        elif status == "reading":
            jobs.finish_read(site.store.directory, spec, "Connexion à EDOF indisponible.")
        else:
            assert "Connexion à EDOF indisponible." in html
    assert site.client.get(ticket.replace(FOLDER,"100000")).status_code == 404
    with site.client.session_transaction() as session:
        session["admin_username"] = "second"
    assert site.client.get(ticket).status_code == 404


def test_offer_uses_known_values_without_inventing_a_price(site):
    url = f"/admin/edof-test?section=requests&tab=request&folder={FOLDER}"
    html = site.client.get(url).text
    assert 'name="priceTotal" value=""' in html and 'tarif TTC n’a pas été récupéré' in html
    jid = site.store.reserve(site.owner,"read")
    fields = {"folder_id":FOLDER, "first_name":"Anne","last_name":"Exemple","session_start_date":"2026-02-02",
              "total_incl":"1820.50", "duration_hours":"42", "center_hours":"30"}
    site.store.finish(jid, {"code":"read_success","fields":fields})
    raw = official()
    for k in ("vat","totalIncl"):
        raw["trainingActionInfo"].pop(k)
    site.vault.put(jobs.source_key(site.owner,FOLDER),offer.project(raw))
    html = site.client.get(url).text
    assert 'name="priceTotal" value="1820.50"' in html
    assert 'name="indicativeDuration" value="42"' in html
    assert 'name="sessionStartDate" value="2026-02-02"' in html
    for mismatch in ({"last_name":"Autre"}, {"session_start_date":"2027-06-15"}):
        site.store.finish(jid, {"code":"read_success","fields":{**fields, **mismatch}})
        assert 'name="priceTotal" value=""' in site.client.get(url).text


def test_background_offer_preserves_input_and_focus_in_chromium(site):
    import os
    from pathlib import Path
    from urllib.parse import urlsplit
    pw = pytest.importorskip("playwright.sync_api")
    site.client.application.static_folder = str(Path(__file__).resolve().parents[1] / "static")
    with pw.sync_playwright() as runner:
        executable = os.environ.get("EDOF_TEST_CHROMIUM")
        if not executable and not Path(runner.chromium.executable_path).exists():
            pytest.skip("Chromium is not installed")
        browser = runner.chromium.launch(executable_path=executable, args=["--no-sandbox"])
        page = browser.new_page()
        def local(route):
            req = route.request
            url = urlsplit(req.url)
            if url.hostname != "fixture.local":
                return route.abort()
            response = site.client.open(url.path, query_string=url.query, method=req.method,
                                        data=req.post_data_buffer, content_type=req.headers.get("content-type"),
                                        headers={"Accept":req.headers.get("accept","")})
            route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.data)
        page.route("**/*", local)
        page.goto("http://fixture.local/admin/edof-test?section=requests&tab=request")
        with page.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/proposal/read")):
            page.get_by_role("link",name="Ouvrir le dossier").click()
        price = page.locator("[name=priceTotal]")
        assert page.locator("[name=sessionStartDate]").input_value() == "2026-02-02"
        assert price.is_visible()
        price.fill("1875.25")
        page.locator(".step-programme > summary").click()
        price.focus()
        ticket = jobs.next_job(site.store.directory, site.gate.state())
        site.vault.put(jobs.source_key(site.owner,FOLDER),offer.project(official()))
        site.vault.put(jobs.option_key(site.owner),OPTIONS)
        jobs.finish_read(site.store.directory,ticket,"Conditions chargées.")
        page.get_by_text("Conditions chargées.",exact=True).wait_for()
        assert price.input_value() == "1875.25" and price.evaluate("(el) => el === document.activeElement")
        assert page.locator("[name=trainingGoal]").input_value() == "Objectifs du parcours"
        assert page.locator(".step-programme").evaluate("(e) => e.open")
        assert "proposal_read=" not in page.url
        browser.close()


@pytest.mark.parametrize("phase", ["", "saving", "validating"])
def test_missing_read_reports_which_write_was_possible(conn, phase):
    spec = prepare(conn)
    if phase:
        assert jobs.fence(conn.path, spec, phase)
    jobs.complete(conn.path, spec, {"code":"read_unconfirmed"}, jobs.LEGACY_READ_MESSAGE)
    record = jobs.record(conn.path, FOLDER, "owner")
    assert record["status"] == ("uncertain" if phase else "error")
    assert record["message"] == jobs.read_failure_message(phase)
    assert jobs.LEGACY_READ_MESSAGE not in record["message"]
    with jobs.database(conn.path) as db:
        db.execute("UPDATE inscription_proposals SET message=? WHERE token=?", (jobs.LEGACY_READ_MESSAGE,spec["token"]))
    assert jobs.record(conn.path, FOLDER, "owner")["message"] == record["message"]


@pytest.mark.parametrize("url", [URL.replace(directory.SIRET, "another-siret"), URL.replace(EDOF_HOST, "example.invalid"),
                                 URL.replace("https:", "http:"), URL.replace("/private/", "/public/")])
def test_proposal_cannot_use_unrelated_workspace_credentials(conn, url):
    spec = prepare(conn)
    conn.witness.url = url
    conn.portal.get = Mock(side_effect=AssertionError("unexpected request"))
    result = jobs.perform(conn.ctx,conn.witness,spec,conn.path,conn.vault,API_PREFIX,EDOF_HOST,workspace_witness=True)
    assert result["code"] == "identity_mismatch" and not conn.portal.writes


def test_workspace_read_failure_before_and_after_edit(conn):
    spec = prepare(conn)
    conn.witness.url = URL.rsplit("/", 1)[0] + "/pad"
    original_get = conn.portal.get
    def unavailable(url, **kwargs):
        return conn.portal.response(url, 503, {})
    conn.portal.get = unavailable
    def perform():
        return jobs.perform(conn.ctx, conn.witness, spec, conn.path, conn.vault, API_PREFIX,
                            EDOF_HOST, workspace_witness=True)
    assert perform()["code"] == "proposal_read_unavailable"
    assert jobs.record(conn.path, FOLDER, "owner")["phase"] == "" and not conn.portal.writes
    def lose_read_after_edit(url, **kwargs):
        return unavailable(url) if conn.portal.writes else original_get(url, **kwargs)
    conn.portal.get = lose_read_after_edit
    with pytest.raises(jobs.FolderUnavailable):
        perform()
    assert jobs.record(conn.path, FOLDER, "owner")["phase"] == "saving" and conn.portal.writes == [URL]


def test_workspace_read_wrong_holder_never_writes(conn):
    spec = prepare(conn)
    conn.witness.url = URL.rsplit("/", 1)[0] + "/pad"
    conn.portal.raw["attendee"]["lastName"] = "Autre personne"
    with pytest.raises(jobs.FolderIdentityMismatch):
        jobs.perform(conn.ctx, conn.witness, spec, conn.path, conn.vault, API_PREFIX,
                     EDOF_HOST, workspace_witness=True)
    assert not conn.portal.writes


def test_academy_defaults_complete_a_2026_vtc_offer_without_adding_exam_twice():
    raw = official()
    raw["trainingActionInfo"].update(title="Chauffeur VTC complet", sessionStartDate="01/12/2026",
                                    totalIncl=0, vat=0, doesPriceIncludeMontantFraisExam="INCLUDED", montantFraisCertificationInclus=241)
    source = offer.project(raw)
    v = offer.displayed(source, directory.project(raw), OPTIONS)
    assert (v["priceTotal"], v["indicativeDuration"], v["weeklyDuration"]) == ("1500", "105", "35")
    assert (v["exam"], v["montantFraisCertificationInclus"], v["typeOfTrainingCourse"]) == ("INCLUDED", "250", "2")
    v.update(sessionStartDate=DAY, sessionEndDate=END)
    payload = offer.amended(raw, offer.validate(v, source, OPTIONS), OPTIONS)
    assert payload["trainingActionInfo"]["totalIncl"] == 1500
    assert payload["trainingActionInfo"]["montantFraisCertificationInclus"] == 250


@pytest.mark.parametrize("title,year,amount,hours,center", [
    ("APS", 2026, "1650", "175", "124"), ("A3P", 2026, "4200", "328", "328"),
    ("Dirigeant de sécurité privée", 2026, "4300", "245", "70"),
    ("Dirigeant VAE", 2026, "3800", "", "0"),
    ("SSIAP 1 + SST", 2026, "1230", "81", "81"), ("SSIAP 1", 2026, "980", "67", "67"),
    ("SSIAP 1", 2027, "1230", "67", "67"), ("SSIAP 1", 2028, "1230", "67", "67"),
    ("Remise à niveau SSIAP 1", 2026, "", "21", "21"), ("Recyclage SSIAP 2", 2026, "", "14", "14"),
    ("SSIAP 3", 2026, "", "216", "216"), ("SST", 2026, "", "14", "14"),
    ("VTC pratique + véhicule", 2026, "600", "", ""), ("VTC", 2027, "1500", "105", ""), ("A3P", 2027, "4250", "328", "328"),
    ("APS", 2027, "1700", "175", "124"), ("Dirigeant de sécurité privée", 2027, "4350", "245", "70"),
    ("Dirigeant VAE", 2027, "3850", "", "0"), ("SSIAP 3", 2027, "3900", "216", "216"),
])
def test_catalogue_uses_stated_durations_and_session_start_year_prices(title, year, amount, hours, center):
    v = offer.displayed(None, dict(title=title, session_start_date=f"{year}-12-01"))
    assert (v["priceTotal"], v["indicativeDuration"], v["hoursInCenter"], v["weeklyDuration"]) == (amount, hours, center, "35")
    expected = ("INCLUDED", "250") if title.startswith("VTC") else ("NONE", "")
    assert (v["exam"], v["montantFraisCertificationInclus"]) == expected


def test_missing_official_totals_preserve_quote_or_session_specific_terms():
    upcoming = dict(title="SSIAP 1", session_start_date="2027-02-15")
    assert offer.displayed(None, upcoming, OPTIONS, {"price":980})["priceTotal"] == "980"
    assert offer.displayed(None, dict(upcoming, offer_summary={"priceTotal":"1090"}), OPTIONS)["priceTotal"] == "1090"
    source = offer.project(official())
    source["values"].update(title="SSIAP 1", indicativeDuration="0", hoursInCenter="0", vat="0")
    source["total"] = "0"
    quote = dict(title="SSIAP 1", session_start_date="2026-12-01",
                 offer_summary={"indicativeDuration":"70", "priceTotal":"1120"})
    v = offer.displayed(source, quote, OPTIONS)
    assert (v["indicativeDuration"], v["hoursInCenter"], v["priceTotal"]) == ("70", "70", "1120")
    v = offer.displayed(None, dict(title="SSIAP 1 + SST", session_start_date="2026-12-01"),
                        OPTIONS, {"hours":84, "price":1290})
    assert (v["indicativeDuration"], v["hoursInCenter"], v["priceTotal"]) == ("84", "84", "1290")
