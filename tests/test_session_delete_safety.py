"""Destructive actions on a disposable on-disk dossier, never a remote service."""
import pytest

import app


@pytest.fixture
def store(tmp_path, monkeypatch):
    for name, path in (("PERSIST_DIR", tmp_path), ("DATA_FILE", tmp_path / "data.json"),
                       ("BACKUP_DIR", tmp_path / "backups")):
        monkeypatch.setattr(app, name, str(path))
    (tmp_path / "backups").mkdir()
    monkeypatch.setattr(app, "_partner_postgres_active", lambda: False)
    monkeypatch.setattr(app, "_partner_postgres_shadow", lambda: False)
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role="admin", admin_username="test")

    def setup(people, *, invoice=False, archived=False):
        data = {"sessions": [{"id": "S", "training_type": "APS", "date_start": "2027-01-04", "archived": archived,
                              "trainees": people}, {"id": "U", "trainees": []}]}
        if invoice:
            data["billing_lines"] = [{"id": app._billing_line_id("S", "T", "PERSONNEL", "legacy"),
                                      "traineeId": "T", "sessionId": "S", "financingType": "PERSONNEL",
                                      "qontoInvoiceId": "fixture", "invoiceStatus": "sent", "amount": 1700}]
        app.save_data(data)
        return client
    return setup


@pytest.mark.parametrize("archived", [True, False])
def test_keep_enrolled_session_even_without_an_invoice(store, archived):
    client = store([{"id": "T"}], archived=archived)
    response = client.post("/api/sessions/S/delete")
    assert response.status_code == 409 and not response.json["ok"]
    assert app.find_session(app.load_data(), "S")["trainees"][0]["id"] == "T"


def test_session_keeps_orphaned_billing_history(store):
    client = store([], invoice=True)
    assert client.post("/api/sessions/S/delete").status_code == 409
    assert app.find_session(app.load_data(), "S")


@pytest.mark.parametrize("endpoint", ["/api/sessions/S/trainees/T/delete", "/api/sessions/S/stagiaires/T/delete",
                                      "/admin/sessions/S/stagiaires/T/delete"])
def test_keep_billed_trainee_on_all_three_forms(store, endpoint):
    client = store([{"id": "T", "last_name": "Exemple", "personal_amount": 1700}], invoice=True)
    response = client.post(endpoint)
    if endpoint.startswith("/api"):
        assert response.status_code == 409 and not response.json["ok"]
    else:
        assert response.status_code == 302 and response.location.endswith("/stagiaires/T")
    data = app.load_data()
    assert app.find_session(data, "S")["trainees"][0]["id"] == "T"
    assert app._billing_lines(data)[0]["qontoInvoiceId"] == "fixture"


def test_keep_recorded_cash_without_an_invoice(store):
    client = store([{"id": "T", "cash_payment_installments": [{"amount": 150}]}])
    assert client.post("/api/sessions/S/trainees/T/delete").status_code == 409
    assert app.find_session(app.load_data(), "S")["trainees"]


def test_empty_session_and_uncommitted_registration_can_be_removed(store):
    client = store([{"id": "T"}])
    assert client.post("/api/sessions/S/trainees/T/delete").json["deleted"]
    assert client.post("/api/sessions/S/delete").json["deleted"]
    assert not client.post("/api/sessions/S/delete").json["deleted"]
    assert [s["id"] for s in app.load_data()["sessions"]] == ["U"]


def test_refuse_empty_session_deletion_if_local_backup_failed(store, monkeypatch):
    client = store([])
    monkeypatch.setattr(app, "_force_backup_snapshot", lambda *args, **kwargs: None)
    assert client.post("/api/sessions/S/delete").status_code == 503
    assert app.find_session(app.load_data(), "S")


def test_keep_invoice_linked_only_by_legacy_billing_key(store):
    client = store([{"id": "T", "last_name": "Exemple", "personal_amount": 1700}], invoice=True)
    data = app.load_data()
    line = data["billing_lines"][0]
    line.pop("sessionId")
    line.pop("traineeId")
    app.save_data(data)
    assert app._billing_lines(app.load_data())[0]["qontoInvoiceId"] == "fixture"
    assert client.post("/api/sessions/S/trainees/T/delete").status_code == 409


def test_repeated_session_deletion_does_not_write_an_empty_payload(store, monkeypatch):
    client = store([])
    monkeypatch.setattr(app, "_force_backup_snapshot", lambda *args, **kwargs: pytest.fail("unexpected write"))
    assert not client.post("/api/sessions/absent/delete").json["deleted"]
