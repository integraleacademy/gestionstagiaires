"""Fiscal history uses issued documents and cached dates only."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

import app
import wedof_matching


def session(sid, start="2026-03-02", training="APS"):
    return {
        "id": sid, "date_start": start, "training_type": training,
        "trainees": [{"id": "T", "last_name": "Test", "personal_amount": 500}],
    }


def issued(sid):
    return {
        "id": app._billing_line_id(sid, "T", "PERSONNEL", "legacy"),
        "sessionId": sid, "traineeId": "T", "financingType": "PERSONNEL",
        "qontoInvoiceId": f"inv-{sid}", "qontoInvoiceNumber": f"TEST-{sid}",
        "invoiceStatus": "sent", "invoiceDate": "2026-03-21", "amount": 500,
    }


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    for name in ("_qonto_request", "get_qonto_invoice", "save_data"):
        monkeypatch.setattr(app, name, Mock(side_effect=AssertionError(name)))


def test_invoice_date_survives_payment_in_next_year_then_resets():
    data = {"sessions": [session("S", "2026-12-01")]}
    line, = app._billing_lines(data)
    invoice = {"id": "test-inv", "number": "TEST-1", "status": "sent", "issue_date": "2026-12-31"}
    app._refresh_billing_line_invoice_from_qonto(line, invoice)
    app._save_billing_line(data, line)
    line, = app._billing_lines(data)
    assert line["invoiceDate"] == "2026-12-31"
    payment = dict(invoice, status="paid", paid_at="2027-01-03T10:00:00Z")
    payment.pop("issue_date")
    app._apply_qonto_invoice_payment_to_billing_line(line, payment)
    assert line["invoiceDate"] == "2026-12-31"
    app._apply_qonto_invoice_payment_to_billing_line(line, dict(payment, issueDate="2026-12-30"))
    assert line["invoiceDate"] == "2026-12-30"
    line.update(invoice_date="2026-12-31", issue_date="2026-12-31", invoice_issue_date="2026-12-31")
    app._reset_missing_qonto_invoice(line)
    app._save_billing_line(data, line)
    assert not app._billing_issue_date(line)
    assert not app._billing_lines(data)[0]["invoiceDate"]


@pytest.mark.parametrize("date", ["2026-12-31", "", "2026-02-30"])
def test_wedof_snapshot_never_uses_sync_update_or_payment_as_issue_date(date):
    raw = {"externalId": "REF-1", "updatedAt": "2027-01-13", "billingState": "billed",
           "invoice": {"number": "TEST-1", "issueDate": date, "paidAt": "2027-01-10"}}
    cached = wedof_matching.extract_folder(raw)
    snapshot = app._cpf_public_snapshot(wedof_matching.extract_folder(cached))
    snapshot["synced_at"] = "2027-01-14"
    link = {"active": True, "session_id": "S", "trainee_id": "T", "cpf_snapshot": snapshot}
    data = {"sessions": [session("S")], "wedof_links": [link]}
    row, = app._cpf_wedof_invoice_lines(data, [])
    assert row["invoiceDate"] == ("2026-12-31" if date == "2026-12-31" else "")
    assert not row["invoiceGeneratedAt"]
    assert row["cpfWedofSyncedAt"] == "2027-01-14"


def test_wedof_only_enriches_same_invoice_without_overwriting_qonto():
    snapshot = {"invoice_number": "TEST-S", "invoice_issue_date": "2026-12-31"}
    link = {"active": True, "session_id": "S", "trainee_id": "T", "cpf_snapshot": snapshot}
    row = dict(issued("S"), financingType="CPF", invoiceDate="")
    data = {"wedof_links": [link]}
    for number, date, expected in [
        ("TEST-S", "", "2026-12-31"), ("TEST-OTHER", "", ""), ("TEST-S", "2026-12-30", "2026-12-30"),
    ]:
        source = dict(row, qontoInvoiceNumber=number, invoiceDate=date)
        result, = app._cpf_wedof_invoice_lines(data, [source])
        assert result.get("invoiceDate") == expected
        assert source["invoiceDate"] == date


def test_history_excludes_drafts_new_lines_and_vae_already_in_operational_scope():
    sessions = [session("OLD"), session("NEW"), session("DRAFT"), session("LEGACY"),
                session("VAE", training="DESP VAE"), session("JUNE", "2026-06-01")]
    sessions[3]["trainees"][0]["qonto_invoice"] = {
        "qonto_invoice_id": "legacy", "qonto_invoice_status": "paid", "amount_ttc": 500,
    }
    data = {"sessions": sessions, "billing_lines": [
        issued("OLD"), dict(issued("DRAFT"), invoiceStatus="draft"), issued("VAE"), issued("JUNE"),
    ]}
    original = deepcopy(data)
    history = app.buildBillingLinesFromSessions(sessions, app._billing_existing_map(data), history_only=True)
    assert {row["sessionId"] for row in app._billing_lines(data)} == {"VAE", "JUNE"}
    assert sorted(row["sessionId"] for row in history) == ["LEGACY", "OLD"]
    assert all(row["historicalReadOnly"] for row in history)
    assert not next(row for row in history if row["sessionId"] == "LEGACY")["invoiceGeneratedAt"]
    assert all(app._find_billing_line(data, row["id"]) is None for row in history)
    assert data == original


@pytest.fixture
def api(monkeypatch):
    data = {"sessions": [session("OLD"), session("LIVE", "2026-06-03")],
            "billing_lines": [issued("OLD")]}
    monkeypatch.setattr(app, "load_data", lambda **kw: data)
    monkeypatch.setattr(app, "_financing_partner_module_enabled", lambda: True)
    monkeypatch.setattr(app, "_sepa_recalculation_reported", True)
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role="admin")
    return client, data


def test_get_admin_history_separate_read_only_without_detached_duplicates(api):
    client, data = api
    before = deepcopy(data)
    response = client.get("/api/admin/billing-lines")
    assert response.status_code == 200
    payload = response.get_json()
    old, = payload["historical_invoice_lines"]
    assert old["historicalReadOnly"] and old["invoiceDate"] == "2026-03-21"
    assert [row["sessionId"] for row in payload["lines"]] == ["LIVE"]
    assert not payload["billing_review"]
    assert data == before
    app.save_data.assert_not_called()
    app._qonto_request.assert_not_called()


def test_history_restricts_sessions_trainees_and_saved_lines_to_internal_tenant(api):
    client, data = api
    for sid in ("SESSION", "TRAINEE", "INVOICE", "INTERNAL"):
        course, line = session(sid), issued(sid)
        if sid == "SESSION":
            course["partner_id"] = "external"
        elif sid == "TRAINEE":
            course["trainees"][0]["partner_id"] = "external"
        else:
            line["partner_id"] = "external" if sid == "INVOICE" else app.INTEGRALE_PARTNER_ID
        data["sessions"].append(course)
        data["billing_lines"].append(line)
    history = client.get("/api/admin/billing-lines").get_json()["historical_invoice_lines"]
    assert sorted(row["sessionId"] for row in history) == ["INTERNAL", "OLD"]


@pytest.mark.parametrize("role,assisted_partner,enabled", [
    ("viewer", "", True), ("super_admin", "external", True), ("admin", "", False),
])
def test_history_requires_internal_financing_access(api, monkeypatch, role, assisted_partner, enabled):
    client, _ = api
    with client.session_transaction() as auth:
        auth.update(admin_role=role, assist_partner_id=assisted_partner)
    monkeypatch.setattr(app, "_financing_partner_module_enabled", lambda: enabled)
    response = client.get("/api/admin/billing-lines")
    assert response.status_code == 200
    assert response.get_json()["historical_invoice_lines"] == []
    assert response.get_json()["billing_review"] == []
