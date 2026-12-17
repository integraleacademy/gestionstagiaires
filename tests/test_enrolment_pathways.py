"""Regression cases for individual apprentices sharing a course with standard trainees."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

import app
import enrolment_pathways as modes
import roster_persistence
import ssiap_pathways as schedules


CREATE = "/api/sessions/S1/trainees/create"
CHANGE = "/api/sessions/S1/stagiaires/P1/parcours"
NEW = {"first_name": "Lou", "last_name": "Exemple", "send_access": False}


@pytest.fixture
def roster(monkeypatch):
    group = {"id": "S1", "training_type": "APS", "name": "APS FÉVRIER 2027",
             "date_start": "2027-02-04", "date_end": "2027-03-10", "exam_date": "2027-03-11",
             "trainees": [{"id": f"P{i}", "first_name": "Test", "last_name": f"Exemple{i}"} for i in range(1, 5)]}
    data = {"sessions": [group]}
    monkeypatch.setattr(app, "load_data", lambda *a, **k: data)
    monkeypatch.setattr(app, "save_data", Mock())
    monkeypatch.setattr(app, "_atomic_update_data", lambda mutate: mutate(data))
    monkeypatch.setattr(app, "_automation_is_enabled", lambda *a: True)
    for name in ("brevo_send_email", "brevo_send_sms", "_yousign_json"):
        monkeypatch.setattr(app, name, Mock(side_effect=AssertionError(name)))
    client = app.app.test_client()
    with client.session_transaction() as state:
        state.update(admin_logged_in=True, admin_role="admin")
    yield group, client, data
    for name in ("brevo_send_email", "brevo_send_sms", "_yousign_json"):
        getattr(app, name).assert_not_called()


def setup_group(group, course):
    group.update(training_type=course, name=f"{course} FÉVRIER 2027")
    if course == "SSIAP 1":
        group.update(date_start="2027-02-15", date_end="2027-02-26", exam_date="2027-03-01")
        group["ssiap_pathways"] = schedules.validate(group, {
            **schedules.DEFAULTS, "sst_dates": ["2027-02-11", "2027-02-12"],
            "ssiap_price": "980", "ssiap_sst_price": "1230"})


@pytest.mark.parametrize("kind,choice,price", [
    ("APS", None, 1700), ("A3P", None, 4250), ("SSIAP 1", "ssiap", 980), ("SSIAP 1", "ssiap_sst", 1230)])
def test_mixed_group_forms_dates_and_documents(roster, kind, choice, price):
    group, client, _ = roster
    setup_group(group, kind)
    payload = {**NEW, **({"ssiap_pathway": choice} if choice else {})}
    regular = client.post(CREATE, json=payload).get_json()
    assert regular["ok"] and not regular["alternance_convention"]
    assert int(regular["training_price"]) == price
    apprentice = client.post(CREATE, json={**payload, "first_name": "Alex", "enrolment_pathway": "alternance"}).get_json()
    assert apprentice["ok"] and apprentice["alternance_convention"]
    assert len(group["trainees"]) == 6 and group["name"] == f"{kind} FÉVRIER 2027"
    assert all(modes.selected(group, t) == "standard" for t in group["trainees"] if t["id"] != apprentice["id"])
    person = app.find_trainee(group, apprentice["id"])
    assert person["financement_status"] == "validated"
    assert person["cpf_amount"] == person["personal_amount"] == "0"
    assert app._certificate_realization_nature(group, person) == "apprenticeship"
    values = app._aps_convention_replacements(group, person)
    assert values["montant_ttc"] == "0 €"
    assert values["montant_cpf"] == values["montant_financement_personnel"] == "0"
    if choice:
        assert person["ssiap_pathway"] == choice
        assert (values["h_total"], values["date_debut_formation"]) == (
            ("84", "11/02/2027") if choice == "ssiap_sst" else ("70", "15/02/2027"))
    listing = client.get("/admin/sessions/S1/trainees")
    assert listing.status_code == 200 and 'id="enrolmentChoice"' in listing.text
    assert f"{kind} classique (hors alternance)" in listing.text and "Parcours alternance · Financement validé" in listing.text
    detail = client.get(apprentice["trainee_url"])
    assert detail.status_code == 200 and 'id="changeEnrolment"' in detail.text
    assert 'id="enrolmentLabel">Parcours alternance' in detail.text


@pytest.mark.parametrize("kind", ["APS", "A3P", "SSIAP 1"])
def test_switch_one_existing_trainee_and_restore_draft(roster, kind):
    group, client, _ = roster
    setup_group(group, kind)
    person = group["trainees"][0]
    person.update(training_price="1450", personal_amount="300", cpf_amount="150", other_amount="1000",
                  financement_status="in_review", convention_signature={"status": "completed", "signed_pdf_path": "old.pdf"})
    if kind == "SSIAP 1":
        person.update(ssiap_pathway="ssiap_sst")
    previous = deepcopy(group)
    token = roster_persistence.revisions(person)["enrolment_pathway"]
    response = client.post(CHANGE, json={"enrolment_pathway": "alternance"}, headers={"X-Trainee-Revision": token})
    assert response.status_code == 200, response.json
    assert person["cpf_amount"] == person["personal_amount"] == "0"
    assert person["other_amount"] == "1000" and person["training_price"] == "1450"
    assert person["financement_status"] == "validated" and app._is_alternance_convention(group, person)
    assert person["convention_signature"] == previous["trainees"][0]["convention_signature"]
    assert person.get("ssiap_pathway") == previous["trainees"][0].get("ssiap_pathway")
    assert group["trainees"][1:] == previous["trainees"][1:] and len(group["trainees"]) == 4
    assert client.post(CHANGE, json={"enrolment_pathway": "standard"}, headers={"X-Trainee-Revision": token}).status_code == 409
    assert client.post(CHANGE, json={"enrolment_pathway": "alternance"}).status_code == 200
    assert client.post(CHANGE, json={"enrolment_pathway": "standard"}).status_code == 200
    assert not app._is_alternance_convention(group, person)
    assert person["financement_status"] == "in_review"
    assert (person["personal_amount"], person["cpf_amount"]) == ("300", "150")
    assert "funding_before_alternance" not in person


@pytest.mark.parametrize("kind,price", [("APS", 1700), ("A3P", 4250), ("SSIAP 1", 980)])
def test_existing_alternance_defaults_and_classic_override(roster, kind, price):
    group, client, _ = roster
    setup_group(group, kind)
    group["name"] += " (Parcours Alternance)"
    group["training_price"] = "0"
    legacy = group["trainees"][0]
    assert app._is_alternance_convention(group, legacy)
    assert modes.options(group)["default"] == "alternance"
    assert client.post(CREATE, json=NEW).json["alternance_convention"]
    assert client.post(CHANGE, json={"enrolment_pathway": "standard"}).status_code == 200
    assert not app._is_alternance_convention(group, legacy)
    assert int(legacy["training_price"]) == price and legacy["financement_status"] == "soon"
    assert app._is_alternance_convention(group, app.find_trainee(group, "P2"))
    assert not app._is_alternance_convention(group, app._new_session_trainee(group, {**NEW, "edof_folder": "cpf"}))
    with pytest.raises(ValueError, match="CPF"):
        modes.creation(group, {"edof_folder": "cpf", "enrolment_pathway": "alternance"})


@pytest.mark.parametrize("field,value", [
    ("registration_cancelled", True), ("edof_registration", {"folder_id": "cpf"}),
    ("company_convention", {"active": True}), ("cash_payment_installments", [{"amount": 100}]),
    ("convention_signature", {"status": "ongoing", "signature_request_id": "request1"})])
def test_conflicts_leave_original_registration_intact(roster, field, value):
    group, client, _ = roster
    group["trainees"][0][field] = value
    before = deepcopy(group)
    assert client.post(CHANGE, json={"enrolment_pathway": "alternance"}).status_code == 409
    assert group == before


def test_permission_and_invoice_protection(roster):
    group, client, data = roster
    data["billing_lines"] = [{"sessionId": "S1", "traineeId": "P1", "financingType": "PERSONNEL",
                              "invoiceStatus": "paid", "qontoInvoiceId": "test-invoice"}]
    before = deepcopy(data)
    assert client.post(CHANGE, json={"enrolment_pathway": "alternance"}).status_code == 409
    assert client.post(CHANGE, json={"enrolment_pathway": "invalid"}).status_code == 400
    with client.session_transaction() as state:
        state["admin_role"] = "viewer"
    assert client.post(CHANGE, json={"enrolment_pathway": "alternance"}).status_code == 403
    assert data == before


@pytest.mark.parametrize("kind", ["MAC APS", "AFC APS", "SSIAP 2", "SSIAP 3", "VTC", "PACK APS + A3P", "Recyclage SSIAP 1"])
def test_other_groups_do_not_offer_apprenticeships(kind):
    group = {"training_type": kind, "name": kind + " FÉVRIER"}
    assert not modes.options(group)
    with pytest.raises(ValueError, match="parcours"):
        modes.creation(group, {"enrolment_pathway": "alternance"})
