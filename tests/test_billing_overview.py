from datetime import datetime
from io import BytesIO
from unittest.mock import patch

from flask import session
from openpyxl import load_workbook
import pytest

import app
import billing_overview as overview


def sample():
    people = []
    invoices = []
    data = {"sessions": [{"id": "test", "name": "APS · Puget", "training_type": "APS",
                          "date_start": "2026-12-01", "date_end": "2027-03-01", "trainees": people}],
            "billing_lines": invoices, "partners": []}
    for key, name, total, received, state in [
        ("one", "Martin", 1700, 600, "finalized"), ("two", "Lopez", 900, 0, "sent"),
        ("three", "Durand", 400, 0, "draft"), ("four", "Durant", 300, 300, "paid"),
        ("five", "Dupont", 800, 0, "not_invoiced")]:
        people.append({"id": key, "first_name": "Exemple", "last_name": name, "personal_amount": total})
        if state == "not_invoiced":
            continue
        invoices.append(dict(id=app._billing_line_id("test", key, "PERSONNEL", "legacy"),
                             sessionId="test", traineeId=key, financingType="PERSONNEL", financingRef="legacy",
                             amount=total, qontoInvoiceId="q-"+key, qontoInvoiceNumber="F-"+key, invoiceStatus=state,
                             invoiceDueDate="2027-02-01", invoiceIssueDate="2026-11-15", qonto_status=state,
                             qonto_amount_paid_cents=received*100, qonto_total_amount_cents=total*100,
                             qonto_remaining_amount_cents=(total-received)*100))
    invoices[0].update(paymentMode="sepa_direct_debit", directDebitInstallments=[
        dict(index=1, amount=600, date="2026-11-10", status="completed", qonto_direct_debit_collection_id="a"),
        dict(index=2, amount=300, date="2026-12-10", status="rejected", qonto_direct_debit_collection_id="b"),
        dict(index=3, amount=800, date="2027-01-10", status="scheduled", qonto_direct_debit_subscription_id="c")])
    return data


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "PERSIST_DIR", str(tmp_path))
    monkeypatch.setattr(app, "DATA_FILE", str(tmp_path / "data.json"))
    return sample()


def snapshot(data):
    with app.app.test_request_context("/api/admin/billing-lines/overview"):
        session.update(admin_logged_in=True, admin_role="admin")
        result = overview.build(app, data, now=datetime(2026, 12, 26, tzinfo=overview.PARIS))
    return {r["tid"]: r for r in result["rows"]}


def test_amounts_include_only_net_due_on_issued_documents(store):
    rows = snapshot(store)
    assert sum(r["due"] for r in rows.values()) == 200000
    assert sum(r["late"] for r in rows.values()) == 30000
    assert sum(r["bill"] for r in rows.values()) == 120000
    assert rows["one"]["paid"] == 60000 and rows["one"]["nextAmount"] == 80000
    assert rows["one"]["state"] == "finalized"
    assert rows["one"]["issued"] == "2026-11-15" and rows["one"]["start"] == "2026-12-01"
    assert rows["three"]["bill"] == 40000 and rows["five"]["generate"]


def test_replaced_rejection_and_no_implicit_overdue(store):
    invoice, other = store["billing_lines"][:2]
    invoice["directDebitInstallments"][1]["rejection_treated"] = True
    invoice["directDebitInstallments"].append(dict(
        index=4, schedule_index=2, date="2027-01-02", amount=300,
        status="scheduled", is_rejection_retry=True, qonto_direct_debit_collection_id="retry"))
    other.pop("invoiceDueDate")
    other.update(invoiceGeneratedAt="2026-06-01", paymentMode="bank_transfer")
    rows = snapshot(store)
    assert rows["one"]["late"] == 0 and rows["one"]["nextAmount"] == 30000
    assert not rows["one"]["flags"].get("reject")
    assert rows["two"]["late"] == 0 and not rows["two"]["sepa"] and rows["two"]["flags"]["date"]


def test_real_due_day_and_schedule_warning(store):
    store["billing_lines"][0].update(qontoDirectDebitSyncWarning="mismatch")
    store["billing_lines"][1].update(invoiceDueDate="2026-12-25")
    rows = snapshot(store)
    assert rows["one"]["flags"]["plan"] and rows["one"]["late"] == 0
    assert rows["one"]["due"] == 110000 and rows["two"]["late"] == 90000


@pytest.mark.parametrize("change",[
    dict(qontoInvoiceId="q-one"), dict(qontoInvoiceNumber="F-one"), dict(creditNoteStatus="requested"),
    dict(invoiceStatus="cancelled", qonto_status="cancelled"), dict(qontoCreditNoteId="cr-1")])
def test_unconfirmed_documents_are_not_summed(store, change):
    store["billing_lines"][1].update(change)
    r = snapshot(store)["two"]
    assert r["due"] == 0 and r["excluded"]


def test_tolerance_is_strictly_less_than_ten_cents(store):
    inv = store["billing_lines"][1]
    for gap in (9,10,500):
        inv.update(qonto_amount_paid_cents=90000-gap, qonto_remaining_amount_cents=gap)
        assert snapshot(store)["two"]["due"] == (0 if gap < 10 else gap)


def test_confirmed_cash_is_counted_once(store):
    person = store["sessions"][0]["trainees"][1]
    person.update(cash_payment_enabled=True,cash_payment_amount=200,cash_payment_settled=True,
                  cash_payment_installments=[dict(amount=200)])
    rows = snapshot(store)
    assert rows["two"]["due"] == 70000
    assert rows["two"]["paid"] == 20000


def test_cpf_and_chorus_share_the_same_piece(store):
    import json
    line = store["billing_lines"][1]
    line.update(financingType="CPF", id=app._billing_line_id("test","two","CPF","legacy"))
    person = store["sessions"][0]["trainees"][1]
    person.update(cpf_amount=900,personal_amount=0)
    with app.billing_chorus.database(app) as db:
        db.execute("""INSERT INTO tracking(id,line_id,qid,details,created) VALUES(?,?,?,?,?)""",
                   ("ch",line["id"],line["qontoInvoiceId"],json.dumps(dict(chorusStatus="rejected")),"2026-10-01"))
    with app.app.test_request_context("/"):
        session.update(admin_logged_in=True, admin_role="admin")
        rows=overview.build(app,store)["rows"]
    matched = [r for r in rows if r["number"]=="F-two"]
    assert len(matched)==1 and matched[0]["funding"]=="CPF" and matched[0]["chorus"]=="rejected"
    assert matched[0]["due"]==90000 and matched[0]["flags"]["chorus"]


def test_read_only_api_export_and_stale_selection(store,monkeypatch):
    client=app.app.test_client()
    path="/api/admin/billing-lines/overview"
    assert client.get(path).status_code in (302,401,403)
    with client.session_transaction() as s:
        s.update(admin_logged_in=True,admin_role="viewer")
    store["sessions"][0]["trainees"][1]["last_name"]="=TEST"
    with patch.object(app,"load_data",return_value=store) as read, \
            patch.object(app,"save_data",side_effect=AssertionError), \
            patch.object(app,"get_qonto_invoice",side_effect=AssertionError), \
            patch.object(app,"_repair_logged_qonto_rejection_retries",side_effect=AssertionError):
        response=client.get(path)
        assert response.status_code==200 and "no-store" in response.headers["Cache-Control"]
        read.assert_any_call(persist_normalization=False)
        row=next(r for r in response.json["rows"] if r["tid"]=="two")
        assert "logs" not in row and "source" not in row and "plan" not in row
        assert client.get(path,query_string=dict(detail=row["id"])).json["training"]["remaining_total_cents"]==90000
        assert client.get(path+"?detail=other-tenant").status_code==404
        item=[row[k] for k in ("id","total","paid","due","late")]
        assert client.post(path+"/export",json=dict(items=[item])).status_code==403
        with client.session_transaction() as s:
            s.update(admin_role="admin")
        result=client.post(path+"/export",json=dict(items=[item]))
        assert result.status_code==200
        ws=load_workbook(BytesIO(result.data)).active
        assert ws["J2"].value==900 and ws["J3"].value==900
        assert ws["B2"].data_type=="s" and ws["B2"].value.startswith("=")
        assert client.post(path+"/export",json=dict(items=[item,item])).status_code==409
        item[-2]=1
        assert client.post(path+"/export",json=dict(items=[item])).status_code==409
        monkeypatch.setattr(app, "_financing_partner_module_enabled", lambda:False)
        assert client.get(path).status_code==403



def test_cancelled_registration_keeps_history_out_of_all_totals(store):
    store["sessions"][0]["trainees"][0].update(registration_cancelled=True)
    row=snapshot(store)["one"]
    assert row["inactive"] and row["excluded"] and row["due"]==row["late"]==row["bill"]==0
    assert row["pdf"] and row["flags"]["inactive"]


def test_references_without_payment_are_not_overdue_or_invoiced_twice(store):
    store["sessions"][0]["trainees"][1]["cpf_amount"]=500
    store["wedof_links"]=[dict(active=True,session_id="test",trainee_id="two",external_id="test-ref",
                               cpf_snapshot=dict(billing_state="billed",invoice_number="F-test-cpf"))]
    with app.app.test_request_context("/"):
        session.update(admin_logged_in=True,admin_role="admin")
        result=overview.build(app,store,detail=store["billing_lines"][1]["id"])
        rows=result["rows"]
    assert len(rows)==2 and sum(r["due"] for r in rows)==90000
    cpf=next(r for r in rows if r["funding"]=="CPF")
    assert cpf["flags"]["unknown"] and cpf["excluded"] and not cpf["generate"]
    assert result["training"]["planned_total_cents"]==90000


def test_debit_cannot_be_aged_by_invoice_or_unconfirmed_transaction(store):
    store["billing_lines"][0].update(invoiceDueDate="2026-11-30")
    store["billing_lines"][0]["directDebitInstallments"][1].update(status="processing")
    r=snapshot(store)["one"]
    assert r["flags"]["pending"] and r["due"]==110000 and r["late"]==0


def test_issue_dates_survive_normal_rebuild_and_reset(store):
    line=app._billing_lines(store)[0]
    overview.invoice_dates(line,{"due_date":"2027-01-03T00:00:00Z","issue_date":"2026-12-03"})
    app._save_billing_line(store,line)
    restored=app._find_billing_line(store,line["id"])
    assert restored["invoiceIssueDate"]=="2026-12-03" and restored["invoiceDueDate"]=="2027-01-03"
    app._reset_missing_qonto_invoice(restored)
    assert not restored.get("invoiceIssueDate") and not restored.get("invoiceDueDate")


def test_bulk_rejects_stale_amount_before_any_creation(store):
    client=app.app.test_client()
    with client.session_transaction() as s:
        s.update(admin_logged_in=True,admin_role="admin")
    key=snapshot(store)["five"]["id"]
    with patch.object(app,"load_data",return_value=store), \
            patch.object(app,"_create_invoice_for_billing_line",side_effect=AssertionError):
        response=client.post("/api/admin/billing-lines/bulk-generate",json={"ids":[key],"expected":{key:50000}})
    assert response.status_code==200 and len(response.json["ignored"])==1


def test_possible_overpayment_stays_separate_from_other_balances(store):
    store["billing_lines"][1].update(qonto_amount_paid_cents=91000, qonto_remaining_amount_cents=0)
    rows=snapshot(store)
    assert rows["two"]["flags"]["excess"] and rows["two"]["excess"]==1000
    assert rows["two"]["excluded"] and rows["two"]["due"]==0 and rows["one"]["due"]==110000


def test_quick_cards_reuse_identical_amounts_without_exposing_logs(store, tmp_path):
    import json
    store["unrelated_collection"] = [{"text": "not a financial field"}]
    store["billing_lines"][0]["logs"] = [
        dict(at="2026-12-26", message="kept for history only", action="sync", token="not exposed")]
    store["qonto_background_sync_status"] = dict(remaining_count=1)
    original = json.dumps(store)
    path = tmp_path / "data.json"
    path.write_text(original)
    with app.app.test_request_context("/"):
        session.update(admin_logged_in=True, admin_role="admin")
        expected = overview.build(app, store)
    client = app.app.test_client()
    with client.session_transaction() as s:
        s.update(admin_logged_in=True, admin_role="admin")
    url = "/api/admin/billing-lines/overview"
    with patch.object(app, "load_data", side_effect=AssertionError), \
            patch.object(app, "save_data", side_effect=AssertionError), \
            patch.object(app, "get_qonto_invoice", side_effect=AssertionError):
        with app.app.test_request_context("/"):
            session.update(admin_logged_in=True, admin_role="admin")
            assert "unrelated_collection" not in overview.read_source(app)
        result = client.get(url + "?cards=1")
        assert result.status_code == 200 and "no-store" in result.headers["Cache-Control"]
        assert b"kept for history only" not in result.data and b"not exposed" not in result.data
        fast = result.json
        assert fast["notices"] == expected["notices"]
        assert len(fast["rows"]) == len(expected["rows"])
        for row, original_row in zip(fast["rows"], expected["rows"]):
            assert {k: row[k] for k in original_row} == original_row
        row = next(r for r in fast["rows"] if r["tid"] == "one")
        assert row["historyCount"] == 1 and "history" not in row
        detail = client.get(url, query_string={"detail": row["id"], "cards": "1"}).json
        assert fast["accounts"][row["account"]] == {k: detail[k] for k in ("training", "cash")}
        assert row["plan"] == detail["rows"][0]["plan"]
        event = detail["rows"][0]["history"][0]
        assert event["message"] == "kept for history only" and "token" not in event
        assert path.read_text() == original
        # A separate read sees the newest snapshot, including a change of due date.
        store["billing_lines"][1]["invoiceDueDate"] = "2026-01-01"
        path.write_text(json.dumps(store))
        updated = client.get(url + "?cards=1").json
        assert next(r for r in updated["rows"] if r["tid"] == "two")["deadline"] == "2026-01-01"


def test_external_and_assisted_accounts_keep_isolated_read(store, tmp_path):
    import json
    (tmp_path / "data.json").write_text(json.dumps(store))
    with app.app.test_request_context("/"), patch.object(app, "load_data", return_value={"sessions": []}) as read:
        for ident in (dict(admin_role="admin", partner_id="other"),
                      dict(admin_role="super_admin", assist_partner_id="other")):
            session.clear()
            session.update(admin_logged_in=True, **ident)
            assert overview.read_source(app) == {"sessions": []}
            read.assert_called_with(persist_normalization=False)


def test_wedof_references_do_not_rescan_unrelated_invoices(store):
    sources = [{"id": str(i), "invoiceStatus": "not_invoiced", "sessionId": "s", "traineeId": str(i),
                "financingType": "CPF"} for i in range(50)]
    refs = [dict(r, id="ref-" + r["id"], invoiceStatus="sent") for r in sources]
    with patch.object(app, "_cpf_wedof_invoice_lines", return_value=refs), \
            patch.object(app, "is_cpf_billing_context", wraps=app.is_cpf_billing_context) as detect:
        rows = overview.with_cpf(app, store, sources)
        assert len(rows) == len(refs)
        assert all(r["id"].startswith("ref-") for r in rows)
        assert detect.call_count == len(refs)


@pytest.mark.parametrize("linked", [True, False])
def test_orphan_sepa_alert_is_actionless_and_has_no_financial_effect(store, linked):
    previous = snapshot(store)
    sid, tid = ("test", "one") if linked else ("old", "absent")
    old = dict(id="old-12345678", sessionId=sid, traineeId=tid, paymentMode="sepa_direct_debit",
               invoiceStatus="not_invoiced", amount=745, qontoDirectDebitSyncWarning="écart",
               directDebitInstallments=[dict(date="2027-01-15", amount=900, status="scheduled")])
    store["billing_lines"].extend([old, dict(old, id="foreign", partner_id="other")])
    with app.app.test_request_context("/"):
        session.update(admin_logged_in=True, admin_role="admin")
        result = overview.build(app, store, cards=True)
        orphans = [r for r in result["rows"] if r.get("orphanPlan")]
        assert len(orphans) == 1
        row = orphans[0]
        assert row["flags"]["plan"] and row["excluded"] and not row["generate"] and not row["pdf"]
        assert row["due"] == row["bill"] == row["late"] == 0 and not row["invoiced"]
        assert "source" not in row and "12345678" in row["note"]
        assert bool(row["tid"]) == linked and bool(row.get("plan")) == linked
        for key in ("due", "late", "bill"):
            assert sum(r[key] for r in previous.values()) == sum(r[key] for r in result["rows"])
        session.update(admin_role="viewer")
        assert not any(r.get("orphanPlan") for r in overview.build(app, store)["rows"])
