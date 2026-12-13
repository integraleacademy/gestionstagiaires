from copy import deepcopy
from datetime import datetime
import json
from types import SimpleNamespace
import sqlite3
import threading
from unittest.mock import Mock

import pytest

import app
import quality_controls as q
import quality_sources as sources
import quality_dashboard as dash

NOW = datetime(2026, 12, 13, 9, 0, tzinfo=sources.PARIS)


def dossier(**kw):
    person = dict(id="T", first_name="Exemple", last_name="Essai", training_price="1650,00")
    person.update(kw)
    return dict(sessions=[dict(id="S", training_type="APS", date_start="2026-09-10", date_end="2026-10-12", trainees=[person])])


def scan(data, bank=None, chorus=None):
    original = deepcopy(data)
    result = q.analyze(app, data, NOW, (bank or {}, "lu" if bank is not None else "non connecté"), (chorus or [], "lu"), 12)
    assert data == original
    return result


def gaps(report):
    return [r["amount"] for r in report["rows"] if r["kind"] in ("activity","calendar")]


def titles(report):
    return [r["title"] for r in report["rows"]]


def linked(state="finalized", amount=1650, paid=600, **extra):
    d = dossier(personal_amount=amount, realized_training_hours=2)
    row = app._billing_lines(d)[0]
    row.update(qontoInvoiceId="q", qontoInvoiceNumber="F-TEST", invoiceStatus=state,
               qonto_status=state, qonto_total_amount_cents=amount*100, qonto_amount_paid_cents=paid*100,
               qonto_remaining_amount_cents=(amount-paid)*100, **extra)
    app._save_billing_line(d, row)
    return d


@pytest.mark.parametrize("personal", [None, 0, 650, 1650])
def test_audit_starts_from_registration(personal):
    d = dossier(personal_amount=personal)
    assert len(app._billing_lines(d)) == int(bool(personal))
    report = scan(d)
    assert gaps(report) == [165000]
    assert report["stats"]["ended"] == 1
    assert next(r for r in report["rows"] if r["kind"])["kind"] == "calendar"
    if personal == 650:
        assert any(r["amount"] == 100000 and r["domain"] == q.FIN for r in report["rows"])


def test_trace_not_planned_duration_and_no_nominal_logs():
    data = dossier(aps_elearning_tracking={"connection_log_total": "01:25:00"}, crm_contact_id="EXAMPLE-123")
    r = scan(data)
    assert r["rows"][0]["kind"] == "activity"
    assert r["stats"]["linked"] == 1
    safe = json.dumps(dash.counters(r))
    assert all(value not in safe for value in ("Exemple", "Essai", "EXAMPLE-123", "165000"))
    assert scan(dossier(training_hours=175))["rows"][0]["kind"] == "calendar"


def test_scope_and_partners():
    d = dossier()
    ss = d["sessions"]
    ss.append(dict(ss[0], id="secret", partner_id="other"))
    ss.append(dict(ss[0], id="leads", training_type="CPF/EDOF"))
    ss[0]["trainees"].append(dict(id="P",partner_id="other",first_name="Other",training_price=777))
    ss[0]["archived"] = True
    r = scan(d)
    assert gaps(r) == [165000] and r["stats"]["archived"] == 1
    assert "secret" not in json.dumps(r) and "Other" not in json.dumps(r)


@pytest.mark.parametrize("entry", [
    {"training_price": 0}, {"registration_cancelled": True},
    {"real_training_end_date":"2027-01-01"}, {"actual_training_end_date":"2026-12-13"},
    {"cpf_amount":1650}, {"training_price":"invalid"}, {"training_price":None}])
def test_no_false_gap(entry):
    assert gaps(scan(dossier(**entry))) == []


def test_explicit_free_and_unknown_tariffs_are_distinct():
    assert "Tarif et financement absents" in titles(scan(dossier(training_price=None)))
    assert "Tarif et financement absents" not in titles(scan(dossier(training_price=0)))


def test_before_billing_launch():
    data = dossier()
    data["sessions"][0].update(date_start="2026-02-11", date_end="2026-03-20")
    r = scan(data)
    assert not gaps(r) and r["stats"]["legacy"] == 1
    assert any(row["kind"]=="excluded" for row in r["rows"])


def test_issued_and_partly_paid_are_not_to_rebill():
    assert not gaps(scan(linked()))
    assert not gaps(scan(linked(paid=0)))
    assert not gaps(scan(linked(paid=1650)))
    assert gaps(scan(linked(amount=650,paid=0))) == [100000]
    assert not gaps(scan(linked(amount=650,paid=0,creditNoteStatus="requested")))


def test_draft_and_cancellation():
    assert gaps(scan(linked(state="draft", paid=0))) == [165000]
    assert gaps(scan(linked(state="canceled", paid=0))) == [165000]


def test_cpf_share_not_automatic_income():
    d = dossier(cpf_amount=1000,personal_amount=650)
    r = scan(d)
    assert gaps(r) == [65000]
    cpf = next(x for x in r["rows"] if x["title"]=="CPF · pièce non visible dans le suivi local")
    assert cpf["priority"] == 3 and cpf["amount"] is None


def test_duplicate_registration_and_crm():
    d = dossier(crm_contact_id="r")
    a = d["sessions"][0]
    a["trainees"] += [dict(a["trainees"][0]), dict(a["trainees"][0],id="2")]
    r = scan(d)
    assert r["stats"]["duplicates"] == 1 and not gaps(r)
    assert "Piste liée à plusieurs inscriptions" in titles(r)


def test_old_date_and_errors():
    r=scan(dossier(cnaps="ACCEPTE",cnaps_valid_until="2026-07-01",convocation_aps_last_error="PRIVATE"))
    assert "Validité antérieure à l’entrée" in titles(r)
    assert "Échec de convocation signalé" in titles(r)
    assert "PRIVATE" not in json.dumps(r)


def test_compare_invoice_and_schedule():
    data = linked(directDebitInstallments=[
        dict(status="scheduled",amount=3425,date="2027-01-15", index=1),
        dict(status="cancelled",amount=5000,date="2027-02-15", index=2)])
    row = next(r for r in scan(data)["rows"] if r["title"]=="Échéancier à confirmer")
    assert row["priority"] == 1 and row["amount"] is None and "3425,00 €" in row["action"] and "1050,00 €" in row["action"]
    r = scan(data, {"q":{"total":165000,"paid":165000,"state":"paid"}})
    assert r["stats"]["matched"] == 1 and "Écart entre Qonto et la fiche" in titles(r)


def test_chorus_absent_deposit_and_manual_assignment():
    data = linked()
    report = scan(data,chorus=[("", "q", {"number":"F-TEST", "sessionId":"S","traineeId":"T"})])
    assert "Dépôt non renseigné" in titles(report)
    report = scan(dossier(), chorus=[("",None,dict(document=True,number="A",assignment=dict(sessionId="S",traineeId="T")))])
    assert not gaps(report)
    assert "Pièce à rapprocher" not in titles(report)
    assert [r["title"] for r in report["explained"]] == ["Facture importée et affectée"]
    assert "Dépôt non renseigné" in titles(report)


def test_chorus_database_read_only(tmp_path):
    path = tmp_path / "chorus.sqlite3"
    assert sources.chorus_snapshot(tmp_path) == ([], "absent") and not path.exists()
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE tracking(line_id TEXT,qid TEXT,details TEXT,enabled INTEGER)")
        con.execute("INSERT INTO tracking VALUES('T', 'Q', '{}', 1)")
    con.close()
    old = path.read_bytes()
    assert sources.chorus_snapshot(tmp_path) == ([("T","Q",{})], "lu")
    assert path.read_bytes() == old


def test_provider_is_get_only_and_explicitly_partial(monkeypatch):
    item=dict(id="Q",number="F",status="paid",total_amount={"value":"500.00","currency":"EUR"},extra="hidden")
    get=Mock(side_effect=[Mock(status_code=200,json=lambda:dict(client_invoices=[item],meta={"total_pages":2})),
                          Mock(status_code=429)])
    monkeypatch.setattr(sources.requests,"get",get)
    monkeypatch.setattr(app,"_qonto_is_configured",lambda:True)
    monkeypatch.setattr(app,"_qonto_base_url",lambda:app.QONTO_API_BASE_URL_DEFAULT)
    monkeypatch.setattr(app,"get_qonto_headers",lambda:{})
    invoices,state=sources.qonto_snapshot(app,threading.Event())
    assert state=="partiel" and invoices["Q"]["paid"]==50000 and "hidden" not in str(invoices)
    assert all(c.kwargs["allow_redirects"] is False for c in get.call_args_list)


@pytest.mark.parametrize("month,day",[(3,29),(10,25)])
def test_daily_clock(month,day):
    t = NOW.replace(month=month,day=day)
    assert dash.business_day(t.replace(hour=6,minute=29)).day==day-1
    assert dash.business_day(t.replace(hour=6,minute=30)).day==day


@pytest.fixture
def local(monkeypatch,tmp_path):
    f = tmp_path/"data.json"
    f.write_text(json.dumps(dossier()))
    monkeypatch.setattr(app,"DATA_FILE",str(f))
    monkeypatch.setattr(app,"PERSIST_DIR",str(tmp_path))
    monkeypatch.setattr(app,"BACKUP_DIR",str(tmp_path))
    for name in ("load_data","save_data","_qonto_request"):
        monkeypatch.setattr(app,name,Mock(side_effect=AssertionError(name)))
    monkeypatch.setattr(sources.requests.sessions.Session,"request",Mock(side_effect=AssertionError("network")))
    monkeypatch.setattr(app,"_qonto_is_configured",lambda:False)
    m=dash.Monitor(app)
    monkeypatch.setattr(m.thread,"is_alive",lambda:True)
    monkeypatch.setitem(app.app.extensions,"quality_monitor",dict(monitor=m))
    return app.app.test_client(),m,f


@pytest.mark.parametrize("auth", [{},{"admin_role":"viewer"},{"admin_role":"admin","partner_id":"other"},
     {"admin_role":"super_admin","assist_partner_id":"other"},{"admin_role":"admin","assist_partner_id":"other"}])
def test_private(local,auth):
    c,_,_=local
    with c.session_transaction() as s:
        if auth: s.update(admin_logged_in=True,**auth)
    for endpoint in ["/admin/controle-qualite","/api/admin/controle-qualite"]:
        assert c.get(endpoint).status_code in (401,403,302)
    assert not app.load_data.called


@pytest.mark.parametrize("visible", [True, False])
def test_quality_menu_only_in_tools_without_notifications(visible):
    badge = Mock(return_value=7)
    with app.app.test_request_context("/admin/sessions"):
        html = app.app.jinja_env.get_template("admin_sidebar.html").render(
            quality_visible=lambda: visible, quality_badge=badge, partner_has_module=lambda _: True,
            is_read_only=False, sales_today_notification_count=3)
    tools = html.split('aria-label="Outils">', 1)[1].split('</details>', 1)[0]
    link = 'href="/admin/controle-qualite"'
    assert html.count(link) == tools.count(link) == int(visible)
    assert 'aria-label="AFC"' in tools and 'aria-label="Facturation"' in tools
    assert "location-poissonniere" not in html and "parcours-alternance" not in html
    badge.assert_not_called()
    assert '>3</span>' in tools.split('id="sidebarSalesTodayBadge"', 1)[1].split('</a>', 1)[0]
    assert '>3</span>' in html.split('id="sidebarToolsConventionsSignedBadge"', 1)[1].split('</summary>', 1)[0]
    if visible:
        assert 'partner-sidebar__badge' not in tools.split(link, 1)[1].split('</a>', 1)[0]


def test_does_not_save_or_normalize_even_on_error(local):
    c,m,f=local
    old=f.read_bytes()
    with c.session_transaction() as s:
        s.update(admin_logged_in=True,admin_role="admin")
    assert c.get("/api/admin/controle-qualite").status_code==202
    m.scan(True)
    assert not m.failed
    assert c.get("/admin/controle-qualite").status_code==200
    view=c.get("/api/admin/controle-qualite")
    assert view.status_code==200 and "no-store" in view.headers["Cache-Control"]
    assert gaps(view.json["report"]) == [165000]
    assert f.read_bytes()==old and not app.save_data.called and not app.load_data.called
    f.write_text("invalid")
    m.scan(False)
    assert m.failed and c.get("/api/admin/controle-qualite").json["stale"]
    assert f.read_text()=="invalid" and not app.save_data.called

def test_bank_missing_is_not_proof_and_partial_is_distinct():
    d=linked(amount=650, paid=0)
    r=scan(d,{})
    assert not gaps(r) and "Référence non retrouvée dans la liste Qonto" in titles(r)
    r=scan(d)
    assert "Référence non retrouvée dans la liste Qonto" not in titles(r)
    assert gaps(r) == [100000]


def test_short_course_cannot_mark_an_early_end_as_full_attendance():
    d = dossier(actual_training_end_date="2026-10-10")
    r = next(x for x in scan(d)["rows"] if x["kind"]=="calendar")
    assert r["trace"]=="Fin individuelle saisie"


def test_invalid_bill_does_not_hide_unrelated_enrolments():
    data = dossier(training_price="??")
    data["sessions"][0]["trainees"].append(dict(id="T2",first_name="Test",training_price=10))
    r=scan(data)
    assert r["stats"]["unreadable"] and gaps(r)==[1000]


def test_dashboard_does_not_wake_order_processing(local,monkeypatch):
    c,m,_=local
    with c.session_transaction() as auth:
        auth.update(admin_logged_in=True,admin_role="admin")
    hook=next(fn for fn in app.app.before_request_funcs[None] if fn.__name__=="start_order_worker")
    cell=dict(zip(hook.__code__.co_freevars,hook.__closure__))["kick_worker"]
    spy=Mock()
    monkeypatch.setattr(cell,"cell_contents",spy)
    m.scan(True)
    assert c.get("/admin/controle-qualite").status_code==200
    assert c.get("/api/admin/controle-qualite").status_code==200
    spy.assert_not_called()
