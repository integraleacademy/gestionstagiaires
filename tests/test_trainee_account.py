"""Public and administrator journeys on synthetic, isolated registrations."""

import copy
import json
from io import BytesIO
from unittest.mock import Mock

import pytest
from lxml import html
from PIL import Image

import app as host
import trainee_attachments as files

LOGIN = "/espacestagiaire"
COURSES = LOGIN + "/formations"
CREDENTIALS = {"last_name": "Le Brun", "birth": "19061999"}


def example():
    data = {"sessions": []}
    for i, kind in enumerate(("APS", "A3P", "SSIAP 1"), 1):
        person = {
            "id": f"T{i}",
            "public_token": f"link-{i}",
            "last_name": "LE-BRUN",
            "first_name": "Inès",
            "birth_date": "1999-06-19",
            "phone": "06 00 01 22 33",
            "email": "eleve@example.org",
        }
        course = {
            "id": f"S{i}",
            "training_type": kind,
            "name": f"Session {i}",
            "trainees": [person],
            "date_start": f"2090-0{i}-01",
            "date_end": f"2090-0{i}-23",
        }
        host.ensure_documents_schema_for_trainee(person, kind, course)
        data["sessions"].append(course)
    data["sessions"][1]["trainees"][0].update(
        first_name="INES",
        phone="+33 6 00 01 22 33",
        email="Eleve@Example.org",
        birth_date="19/06/1999",
    )
    return data


@pytest.fixture
def case(monkeypatch, tmp_path):
    data = example()
    monkeypatch.setattr(host, "load_data", lambda *args, **kw: data)
    monkeypatch.setattr(host, "save_data", lambda source: None)
    monkeypatch.setattr(host, "_atomic_update_data", lambda update: update(data))
    monkeypatch.setattr(host, "_refresh_trainee_hebergement_status", lambda *args: None)
    monkeypatch.setattr(host, "PERSIST_DIR", str(tmp_path))
    monkeypatch.setattr(host, "TRASH_DIR", str(tmp_path / "trash"))
    monkeypatch.setattr(host, "brevo_send_email", Mock(side_effect=AssertionError("unexpected email")))
    monkeypatch.setattr(host, "brevo_send_sms", Mock(side_effect=AssertionError("unexpected sms")))
    return host.app.test_client(), data, [s["trainees"][0] for s in data["sessions"]]


def login(client, path=LOGIN):
    response = client.post(path, data=CREDENTIALS)
    assert response.status_code == 303 and response.location == COURSES
    response = client.get(COURSES)
    assert response.status_code == 200 and "no-store" in response.headers["Cache-Control"]
    page = html.fromstring(response.text)
    choices = page.xpath('//button[@name="choice"]/@value')
    # Random signed form values can contain four consecutive digits by chance.
    for field in page.xpath('//button[@name="choice"] | //input[@name="nonce"]'):
        field.attrib.pop("value", None)
    markup = html.tostring(page, encoding="unicode").casefold()
    assert all(value not in markup for value in ("link-", "example.org", "1999", "inès", "le-brun"))
    return choices


def select(client, choices, i):
    response = client.post(COURSES, data={"choice": choices[i - 1]})
    assert response.status_code == 303 and response.location == f"/espace/link-{i}"
    response = client.get(response.location)
    assert response.status_code == 200 and "Changer de formation" in response.text
    return response


@pytest.mark.parametrize("path", [LOGIN, "/espace/link-1/login", "/espace/legacy/login"])
def test_one_login_then_switch_and_sign_out(case, path):
    client, data, people = case
    people[1]["token"] = "legacy"
    before = copy.deepcopy(data)
    choices = login(client, path)
    assert len(set(choices)) == 3 and before == data
    assert client.get("/espace/link-1").location.endswith("/login")
    assert client.get("/espace/link-1/login").location == COURSES
    for value in ("link-1", "f" * 64):
        assert client.post(COURSES, data={"choice": value}).status_code == 403
    assert before == data
    select(client, choices, 2)
    assert [t.get("public_has_logged_in", False) for t in people] == [
        False,
        True,
        False,
    ]
    response = select(client, choices, 1)
    assert "link-2" not in response.text
    assert client.post("/espace/link-2/infos/update", json={"city": "Paris"}).status_code == 403
    assert client.get("/espace/link-2").status_code == 302
    with client.session_transaction() as state:
        assert [k for k in state if k.startswith("public_auth_")] == ["public_auth_link-1"]
    page = html.fromstring(client.get(COURSES).data)
    nonce = page.xpath('//input[@name="nonce"]/@value')[0]
    assert client.post(LOGIN + "/deconnexion", data={"nonce": nonce}).location == LOGIN
    assert client.get(COURSES).location == LOGIN
    assert client.get("/espace/link-1").location.endswith("/login")


@pytest.mark.parametrize(
    "change",
    [
        {"first_name": "Alice"},
        {"email": "other@example.org"},
        {"phone": "0645321234"},
        {"partner_id": "other-tenant"},
        {"birth_date": "1999-09-10"},
        {"public_token": "rotated"},
        {"registration_cancelled": True},
    ],
)
def test_changed_choice_cannot_write(case, change):
    client, data, people = case
    choices = login(client)
    people[1].update(change)
    before = copy.deepcopy(data)
    response = client.post(COURSES, data={"choice": choices[1]})
    assert response.location == LOGIN + "?error=changed"
    assert data == before
    assert client.get(COURSES).location == LOGIN


@pytest.mark.parametrize(
    "difference",
    ["first", "contact", "partner", "no-contact", "token", "social", "request"],
)
def test_no_automatic_link_for_uncertain_or_cross_tenant_records(case, difference):
    client, data, people = case
    if difference == "first":
        people[1]["first_name"] = "Marion"
    elif difference == "contact":
        people[1]["email"] = "other@example.org"
    elif difference == "partner":
        data["sessions"][1]["partner_id"] = "other-tenant"
    elif difference == "token":
        people[1]["public_token"] = "link-1"
    elif difference == "social":
        people[1]["carte_vitale"], people[0]["carte_vitale"] = "1" * 15, "2" * 15
    elif difference == "request":
        people[1]["public_vae_request"] = True
    else:
        people[1].update(email="", phone="")
    response = client.post(LOGIN, data=CREDENTIALS)
    assert "error=multiple" in response.location
    assert client.get(COURSES).location == LOGIN
    assert not any(t.get("public_has_logged_in") for t in people)


def test_one_eligible_registration_is_direct_and_old_sign_in_is_cleared(case):
    client, data, people = case
    people[1]["registration_cancelled"] = True
    data["sessions"][2]["id"] = host.WEDOF_LEADS_SESSION_ID
    with client.session_transaction() as state:
        state["public_auth_previous"] = True
    assert client.post(LOGIN, data=CREDENTIALS).location == "/espace/link-1"
    assert "Changer de formation" not in client.get("/espace/link-1").text
    assert client.post("/espace/link-2/login", data=CREDENTIALS).status_code == 404
    with client.session_transaction() as state:
        assert state["public_auth_link-1"] and "public_auth_previous" not in state


def test_reuse_verified_files_and_fields_without_overwriting_local_review(case, tmp_path):
    client, _data, (a, b, c) = case
    a.update(
        birth_city="NICE",
        birth_country="France",
        address="10 rue A",
        zip_code="06000",
        city="NICE",
        carte_vitale="1" * 15,
        nationality="Française",
        pre_number="2026-0002805-PRE-3P-1050370",
        vtc_cm_password="SENSITIVE",
        convention_signature={"signed_pdf_token": "sensitive-convention"},
        professional_experience_sheet={"status": "CONFORME"},
    )
    b.update(city="LYON", birth_country="Belgique")
    (tmp_path / "uploads").mkdir()
    for name in ("front", "back", "vitale", "photo", "cnaps"):
        (tmp_path / "uploads" / f"{name}.pdf").write_bytes(b"synthetic")
    identity = ["uploads/front.pdf", "uploads/back.pdf"]
    files.document(a, "id").update(files=identity, status="CONFORME", comment="private-comment")
    files.document(a, "photo").update(file="uploads/photo.pdf", status="NON CONFORME")
    files.document(a, "carte_vitale_doc").update(file="uploads/vitale.pdf", status="A CONTRÔLER")
    files.document(a, "cnaps_doc").update(file="uploads/cnaps.pdf", status="CONFORME")
    files.document(b, "carte_vitale_doc").update(file="uploads/own.pdf", status="NON CONFORME")
    before = copy.deepcopy(a)
    choices = login(client)
    page = select(client, choices, 2)
    assert a == before
    assert b["birth_country"] == "Belgique" and b["city"] == "LYON" and not b.get("address")
    assert b["birth_city"] == "NICE" and b["carte_vitale"] == a["carte_vitale"]
    assert not b.get("pre_number") and not b.get("professional_experience_sheet")
    assert "SENSITIVE" not in page.text and "sensitive-convention" not in page.text
    doc = files.document(b, "id")
    assert doc["status"] == "A CONTRÔLER" and doc["files"] == identity and doc["files"] is not identity
    assert not doc.get("comment") and "Pièce reprise" in page.text
    assert files.document(b, "carte_vitale_doc")["file"] == "uploads/own.pdf"
    assert not files.tokens(files.document(b, "photo")) and not files.tokens(files.document(b, "cnaps_doc"))
    assert client.get("/espace/link-2/download/uploads/back.pdf").data == b"synthetic"
    assert client.get("/espace/link-1/download/uploads/back.pdf").status_code == 403
    select(client, choices, 3)
    assert files.document(c, "carte_vitale_doc")["file"] == "uploads/vitale.pdf"
    assert len(list(tmp_path.rglob("*.pdf"))) == 5
    assert not c.get("pre_number") and not c.get("private_documents")
    assert files.document(c, "cnaps_doc") is None


def test_public_save_upload_and_removal_are_shared_safely(case, tmp_path, monkeypatch):
    client, data, (a, b, c) = case
    c["public_hide_docs"] = True
    choices = login(client)
    select(client, choices, 1)
    response = client.post("/espace/link-1/infos/update", json={"city": "Fréjus", "no_permis": True})
    assert response.status_code == 200
    assert a["city"] == b["city"] == c["city"] == "FRÉJUS"
    assert not b.get("no_permis")
    with client.session_transaction() as state:
        csrf = state["trainee_document_check_token"]
    image = BytesIO()
    Image.new("RGB", (250, 350), "blue").save(image, format="PNG")
    image.seek(0)
    monkeypatch.setattr(host.trainee_checks, "analyze_file", lambda *args: {"status": "success"})
    response = client.post(
        "/espace/link-1/documents/photo/upload",
        data={"document_check_token": csrf, "files": (image, "photo.png")},
    )
    assert "uploaded=photo" in response.location
    doc = files.document(b, "photo")
    assert files.document(a, "photo")["file"] == doc["file"] and doc["reused"]
    assert not files.tokens(files.document(c, "photo"))
    path = tmp_path / doc["file"]
    assert path.is_file()
    files.remove(host, data["sessions"][1], b, "photo", doc["file"], files.revision(doc))
    assert path.is_file()
    select(client, choices, 2)
    assert not files.tokens(files.document(b, "photo"))


def test_missing_hidden_private_and_conflicting_versions_are_not_imported(case, tmp_path):
    client, _data, (a, b, c) = case
    a["public_hide_infos"] = True
    a["nationality"] = "Autre"
    files.document(a, "id").update(status="CONFORME", file="uploads/missing.pdf")
    files.document(a, "photo").update(status="CONFORME", file="partners/other/stagiaires/other.jpg")
    for person, filename in ((a, "one.pdf"), (c, "two.pdf")):
        path = tmp_path / "uploads" / filename
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"synthetic")
        files.document(person, "carte_vitale_doc").update(file=f"uploads/{filename}", status="CONFORME")
    select(client, login(client), 2)
    assert not any(files.tokens(doc) for doc in b["documents"])
    assert not b.get("nationality")


def test_actual_json_store_and_fresh_reads(monkeypatch, tmp_path):
    for name, path in (
        ("DATA_FILE", "data.json"),
        ("PERSIST_DIR", "."),
        ("BACKUP_DIR", "backups"),
    ):
        monkeypatch.setattr(host, name, str(tmp_path / path))
    (tmp_path / "backups").mkdir()
    monkeypatch.setattr(host, "_partner_postgres_active", lambda: False)
    monkeypatch.setattr(host, "_partner_postgres_shadow", lambda: False)
    monkeypatch.setattr(host, "_refresh_trainee_hebergement_status", lambda *args: None)
    data = example()
    data["sessions"][0]["trainees"][0]["birth_city"] = "LYON"
    host.save_data(data)
    client = host.app.test_client()
    choices = login(client)
    latest = json.loads((tmp_path / "data.json").read_text())
    latest["sessions"][1]["trainees"][0]["address"] = "3 rue B"
    (tmp_path / "data.json").write_text(json.dumps(latest))
    select(client, choices, 2)
    saved = json.loads((tmp_path / "data.json").read_text())["sessions"]
    assert saved[1]["trainees"][0]["address"] == "3 rue B"
    assert saved[1]["trainees"][0]["birth_city"] == "LYON"
    assert not saved[0]["trainees"][0].get("public_has_logged_in")


def test_admin_preview_and_links_never_create_public_authorizations(case):
    client, data, people = case
    root = "/admin/sessions/S1/stagiaires/T1"
    assert client.get(root + "/formations").status_code == 302
    with client.session_transaction() as state:
        state.update(admin_logged_in=True, admin_role="admin")
    page = client.get(root)
    assert page.status_code == 200 and "3 formations dans cet espace" in page.text
    assert root + "/formations" in page.text
    before = copy.deepcopy(data)
    preview = client.get(root + "/formations")
    assert preview.status_code == 200 and before == data
    assert html.fromstring(preview.data).xpath('//div[@class="courses"]/a/@href') == [
        "/espace/link-1",
        "/espace/link-2",
        "/espace/link-3",
    ]
    assert "Changer de formation" in client.get("/espace/link-2").text
    with client.session_transaction() as state:
        assert not any(key.startswith("public_auth_") for key in state)
    assert not any(t.get("public_has_logged_in") for t in people)


def test_draft_reuses_answers_not_attestations_or_current_course(case):
    client, _data, (a, b, _c) = case
    a["professional_experience_sheet"] = {
        "certified": True,
        "status": "A CONTRÔLER",
        "submitted_at": "2026-03-01",
        "last_certification": "Diplôme fictif",
        "current_situation": "employed",
        "experiences": [{"job_title": "Titre précédent"}],
        "signature": "OLD-SIGNATURE",
        "validation_date": "2000-02-01",
        "validation_name": "OLD-NAME",
        "training_name": "OLD-COURSE",
    }
    page = select(client, login(client), 2)
    assert "Diplôme fictif" in page.text and "Titre précédent" in page.text
    assert not any(v in page.text for v in ("OLD-SIGNATURE", "2000-02-01", "OLD-NAME", "OLD-COURSE"))
    assert not html.fromstring(page.data).xpath('//input[@name="certified" and @checked]')
    assert not b.get("professional_experience_sheet")
    assert 'value="1999-06-19"' in page.text


def test_autosave_does_not_freeze_partial_values_or_replace_existing_data(case):
    client, _data, (a, b, c) = case
    c["birth_city"] = "AVIGNON"
    choices = login(client)
    select(client, choices, 1)
    for city in ("PA", "PARIS"):
        assert client.post("/espace/link-1/infos/update", json={"birth_city": city}).status_code == 200
        assert b["birth_city"] == city
        assert c["birth_city"] == "AVIGNON"
    select(client, choices, 2)
    assert client.post("/espace/link-2/infos/update", json={"birth_city": "LYON"}).status_code == 200
    assert b["birth_city"] == "LYON" and a["birth_city"] == "PARIS"


def test_finished_courses_remain_readable_without_a_profile_write(case):
    client, data, (a, b, c) = case
    data["sessions"][2].update(date_start="2020-04-04", date_end="2020-05-04")
    c["birth_country"] = "France"
    select(client, login(client), 1)
    assert a["birth_country"] == "France"
    assert "Terminée" in client.get(COURSES).text
    assert client.post("/espace/link-1/infos/update", json={"city": "Lyon"}).status_code == 200
    assert b["city"] == "LYON" and "city" not in c


def test_two_browsers_cannot_exchange_choices(case):
    client, _data, people = case
    choice = login(client)[0]
    other = host.app.test_client()
    login(other)
    assert other.post(COURSES, data={"choice": choice}).status_code == 403
    assert not any(t.get("public_has_logged_in") for t in people)


def test_legacy_registration_uses_existing_alias_without_changing_ownership(case):
    client, data, people = case
    second = data["sessions"][1]
    second["stagiaires"] = second.pop("trainees")
    row = people[1]
    for key, old in (
        ("public_token", "token"),
        ("last_name", "nom"),
        ("first_name", "prenom"),
        ("birth_date", "date_naissance"),
        ("phone", "telephone"),
    ):
        row[old] = row.pop(key)
    choices = login(client)
    select(client, choices, 2)
    assert row["public_has_logged_in"] and row["token"] == "link-2"


def test_automatic_reuse_for_a_new_registration_without_email_or_sms(case):
    client, data, (a, _b, _c) = case
    a.update(birth_city="NICE", address="1 rue A", city="NICE", zip_code="06000")
    data["sessions"][1]["trainees"] = []
    with client.session_transaction() as state:
        state.update(admin_logged_in=True, admin_role="admin")
    result = client.post(
        "/api/sessions/S2/trainees/create",
        json={
            "first_name": "Inès",
            "last_name": "LE BRUN",
            "birth_date": "1999-06-19",
            "email": a["email"],
            "phone": a["phone"],
            "send_access": False,
        },
    )
    assert result.status_code == 200
    assert result.json["public_link"].endswith("/espacestagiaire")
    new = data["sessions"][1]["trainees"][0]
    assert new["birth_city"] == "NICE" and new["address"] == "1 rue A"
    assert new["id"] != a["id"] and not new.get("public_has_logged_in")
    host.brevo_send_email.assert_not_called()
    host.brevo_send_sms.assert_not_called()
