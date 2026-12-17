from collections import Counter
from copy import deepcopy
from unittest.mock import Mock
from zipfile import ZipFile

from lxml import etree, html
import pytest

import app
import training_convocations
import vtc_practice


DAY = "2026-10-21"
SLOTS = [{"start": "08:30", "end": "12:00"}, {"start": "13:30", "end": "17:00"}]


def training(size):
    trainees = [{"id": f"T{i:02}", "first_name": f"Camille{i}", "last_name": "EXEMPLE",
                 "email": f"camille{i}@example.test", "phone": "0600000000", "public_token": f"public{i}"}
                for i in range(size)]
    return {"id": "S1", "partner_id": app.INTEGRALE_PARTNER_ID, "training_type": "VTC", "name": "Chauffeur VTC",
            "date_start": "2026-09-01", "date_end": "2026-09-30", "trainees": trainees,
            "exam_theory_date": "2026-10-02", "practice_training_date": DAY, "exam_practice_date": "2026-11-12"}


@pytest.fixture
def case(monkeypatch):
    data = {"sessions": [training(9)]}
    monkeypatch.setattr(app, "load_data", lambda **kw: deepcopy(data))
    monkeypatch.setattr(app, "save_data", Mock())
    monkeypatch.setattr(app, "_atomic_update_data", lambda mutate: mutate(data))
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role="admin")
    return data["sessions"][0], client


def post(client, slots=SLOTS, **extra):
    return client.post("/api/sessions/S1/update", json={"vtc_practice_slots": slots, **extra})


@pytest.mark.parametrize("kind,size,cancelled,allowed", [
    ("VTC", 8, 0, False), ("VTC", 9, 1, False), ("APS", 12, 0, False),
    ("VTC", 9, 0, True), ("CHAUFFEUR VTC", 12, 0, True)])
def test_threshold_in_session_editor_and_api(case, kind, size, cancelled, allowed):
    session, client = case
    session.update(training(size), training_type=kind)
    if cancelled:
        session["trainees"][-1]["registration_canceled"] = "oui"
    page = html.fromstring(client.get("/admin/sessions").data)
    if page.xpath('//*[@data-ended-session="S1"]'):
        page = html.fragment_fromstring(client.get("/admin/sessions/ended-cards").data, create_parent=True)
    button = page.xpath('//*[@data-edit-session="S1"]')[0]
    assert ("data-vtc-slots" in button.attrib) == allowed
    response = post(client)
    if allowed:
        assert response.status_code == 200
        groups = session[vtc_practice.KEY]["members"]
        assert Counter(groups.values()) == {1: (size + 1) // 2, 2: size // 2}
    else:
        assert response.status_code == 400
        assert vtc_practice.KEY not in session


@pytest.mark.parametrize("slots", [
    [{**SLOTS[0], "start": "27:30"}, SLOTS[1]], [SLOTS[0], {**SLOTS[1], "end": "12:00"}],
    [SLOTS[0], {**SLOTS[1], "start": "11:00"}], [SLOTS[0], {**SLOTS[1], "date": "2026-02-30"}], []])
def test_invalid_slots_do_not_partially_update_session(case, slots):
    session, client = case
    before = deepcopy(session)
    assert post(client, slots, name="Modifiée").status_code == 400
    assert session == before


def test_membership_survives_roster_changes_and_stale_saves(case):
    session, client = case
    stale = deepcopy(session)
    assert post(client).status_code == 200
    members = dict(session[vtc_practice.KEY]["members"])
    stale["trainees"].reverse()
    stale["trainees"].append({"id": "new", "created_at": "2026-10-02"})
    vtc_practice.reconcile({"sessions": [stale]}, app._registered_trainees, {"sessions": [session]})
    assert stale[vtc_practice.KEY]["members"] == {**members, "new": 2}
    session["trainees"][0]["registration_cancelled"] = True
    session["trainees"].reverse()
    assert post(client, [SLOTS[0], {**SLOTS[1], "start": "14:00"}]).status_code == 200
    assert session[vtc_practice.KEY]["members"] == members
    assert post(client, None).status_code == 200
    assert vtc_practice.KEY not in session
    assert post(client).status_code == 400
    vtc_practice.reconcile({"sessions": [stale]}, app._registered_trainees, {"sessions": [session]})
    assert vtc_practice.KEY not in stale


def test_two_individual_documents_messages_and_views(case, tmp_path, monkeypatch):
    session, client = case
    second = {**SLOTS[1], "date": "2026-10-22"}
    assert post(client, [SLOTS[0], second]).status_code == 200
    email = Mock(return_value=True)
    sms = Mock(return_value=True)
    monkeypatch.setattr(app, "brevo_send_email", email)
    monkeypatch.setattr(app, "brevo_send_sms", sms)
    attachment = tmp_path / "convocation.pdf"
    attachment.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(app, "_generate_aps_convocation_files", lambda *args: ("generated.docx", str(attachment)))
    roster = html.fromstring(client.get("/admin/sessions/S1/trainees").data)
    for i, date, start, end, other in [(0, "21/10/2026", "08h30", "12h00", "13h30"),
                                       (1, "22/10/2026", "13h30", "17h00", "08h30")]:
        trainee = session["trainees"][i]
        group = i + 1
        context = app._build_aps_convocation_context(session, trainee)
        docx = tmp_path / f"groupe-{group}.docx"
        app._render_docx_with_python_template(app._aps_template_path(session), str(docx), context)
        with ZipFile(docx) as doc:
            document = etree.fromstring(doc.read("word/document.xml"))
            text = "".join(document.xpath('//*[local-name()="t"]/text()'))
        assert f"{date} de {start} à {end}" in text and "3 h 30" in text
        assert other not in text and "Matinée" not in text and f"Groupe {group}" in text
        app._send_vtc_theory_exam_notification(session, trainee)
        for message in (email.call_args.args[2], sms.call_args.args[1],
                        app._build_aps_convocation_email(trainee["first_name"], session_obj=session, trainee=trainee)[1]):
            assert f"de {start} à {end}" in message and date in message and other not in message
        assert "attachments" in email.call_args.kwargs
        public = html.fromstring(client.get(f"/espace/{trainee['public_token']}").data)
        assert start in public.xpath('//*[@data-vtc-date="practice_training"]')[0].text_content()
        row = roster.xpath(f'//tr[@data-trainee-id="{trainee["id"]}"]')[0]
        assert f"Groupe {group}" in row.text_content() and start in row.text_content()
        assert context["date_examen_pratique"] == "Date estimée semaine du 09/11/2026"


def test_changing_one_slot_refreshes_only_affected_documents(case):
    session, client = case
    assert post(client).status_code == 200
    def revisions():
        return [training_convocations.current_source_hash(app, session, t) for t in session["trainees"][:2]]
    previous = revisions()
    assert post(client, [SLOTS[0], {**SLOTS[1], "start": "14:00"}]).status_code == 200
    current = revisions()
    assert previous[0] == current[0] and previous[1] != current[1]

def test_legacy_roster_has_stable_ids_and_excludes_cancelled_registrations(case):
    session, client = case
    session.pop("trainees")
    session["type_formation"] = session.pop("training_type")
    session["stagiaires"] = [{"nom": f"Ancien{i}", "prenom": "Camille"} for i in range(10)]
    session["stagiaires"][-1]["inscription_annulee"] = "oui"
    assert post(client).status_code == 200
    active = app._registered_trainees(session)
    assert len(active) == 9
    assert set(session[vtc_practice.KEY]["members"]) == {t["id"] for t in active}
    assert active == app._registered_trainees(session)


def test_roster_lists_preview_then_confirmed_slots_and_name_badges(case):
    session, client = case
    session["trainees"].reverse()

    def roster():
        return html.fromstring(client.get("/admin/sessions/S1/trainees").data)

    def group_lists(page):
        return {int(card.get("data-group")): card.xpath(".//li/a/text()")
                for card in page.xpath('//article[@class="vtc-roster-group"]')}

    preview = roster()
    expected = {1: [f"Camille{i} EXEMPLE" for i in (0, 2, 4, 6, 8)],
                2: [f"Camille{i} EXEMPLE" for i in (1, 3, 5, 7)]}
    assert group_lists(preview) == expected
    assert "Répartition proposée" in preview.text_content()
    assert not preview.xpath('//*[@class="vtc-roster-time" or @class="vtc-roster-badge"]')
    assert vtc_practice.KEY not in session
    assert post(client, [SLOTS[0], {**SLOTS[1], "date": "2026-10-22"}]).status_code == 200

    confirmed = roster()
    assert group_lists(confirmed) == expected
    assert "Répartition proposée" not in confirmed.text_content()
    assert confirmed.xpath('//*[@class="vtc-roster-time"]/text()') == [
        "21/10/2026 · 08h30 – 12h00", "22/10/2026 · 13h30 – 17h00"]
    for row in confirmed.xpath('//tr[@data-trainee-id]'):
        trainee_id = row.get("data-trainee-id")
        group = session[vtc_practice.KEY]["members"][trainee_id]
        badge = row.xpath('.//td[@class="col-last-name"]//*[@class="vtc-roster-badge"]')[0]
        assert badge.text == f"Groupe {group}"
        assert row.xpath(f'.//td/strong[text()="Groupe {group}"]')
        assert confirmed.xpath(f'//article[@data-group="{group}"]//a[@href="/admin/sessions/S1/stagiaires/{trainee_id}"]')

    session["trainees"][0]["registration_cancelled"] = True
    with client.session_transaction() as auth:
        auth["admin_role"] = "viewer"
    page = roster()
    expected[1].remove("Camille8 EXEMPLE")
    assert group_lists(page) == expected
    assert not page.xpath('//*[@id="vtcRosterForm"]')
    assert not page.xpath('//tr[@data-trainee-id="T08"]//*[contains(text(),"Groupe")]')


@pytest.mark.parametrize("kind,size,cancelled", [("VTC", 8, False), ("VTC", 9, True), ("APS", 9, False)])
def test_roster_only_proposes_groups_for_eligible_vtc_sessions(case, kind, size, cancelled):
    session, client = case
    session.update(training(size), training_type=kind)
    session["trainees"][-1]["registration_cancelled"] = cancelled
    page = html.fromstring(client.get("/admin/sessions/S1/trainees").data)
    assert not page.xpath('//*[@id="vtc-roster-title" or @id="vtcRosterForm"]')
    all_vtc = html.fromstring(client.get("/admin/trainees/vtc").data)
    assert not all_vtc.xpath('//*[@id="vtc-roster-title" or @id="vtcRosterForm"]')


def test_group_badge_moves_only_one_active_candidate_and_updates_their_appointment(case):
    session, client = case
    assert post(client).status_code == 200
    before = dict(session[vtc_practice.KEY]["members"])
    tid = session["trainees"][0]["id"]
    url = f"/api/sessions/S1/stagiaires/{tid}/vtc-practice-group"
    target = 3 - before[tid]
    roster = html.fromstring(client.get("/admin/sessions/S1/trainees").data)
    assert roster.xpath(f'//button[@data-move-url="{url}"]')
    for _ in range(2):
        assert client.post(url, json={"group":target}).json == {"ok":True, "group":target}
    assert session[vtc_practice.KEY]["members"] == {**before, tid:target}
    assert app._vtc_practice_appointment(session, session["trainees"][0])["group"] == target
    assert client.post(url, json={"group":3}).status_code == 400
    session["trainees"][0]["registration_cancelled"] = True
    assert client.post(url, json={"group":1}).status_code == 404
    session["training_type"] = "APS"
    assert client.post(url, json={"group":1}).status_code == 404
    with client.session_transaction() as auth:
        auth["admin_role"] = "viewer"
    assert client.post(url, json={"group":1}).status_code == 403


def test_individual_manual_vtc_convocation_before_theory_sends_the_pdf_without_claiming_a_pass(case, tmp_path, monkeypatch):
    session, client = case
    trainee = session["trainees"][0]
    pdf = tmp_path / "convocation.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(app, "_aps_convocation_allowed_pdf_roots", lambda: [str(tmp_path)])
    sender = Mock(return_value=True)
    monkeypatch.setattr(app, "brevo_send_email", sender)
    monkeypatch.setattr(app, "_automation_is_enabled", lambda *args:True)
    monkeypatch.setattr(app, "_generate_aps_convocation_files", lambda *args:("unused.docx", str(pdf)))
    url = f"/admin/sessions/S1/stagiaires/{trainee['id']}/convocation-aps/send"
    assert client.post(url, json={}).status_code == 200
    assert sender.call_count == 1 and sender.call_args.kwargs["attachments"]
    assert "félicitations" not in sender.call_args.args[2].casefold()
    assert "formation pratique" in sender.call_args.args[2].casefold()
    saved = app.save_data.call_args.args[0]["sessions"][0]["trainees"][0]
    assert saved["vtc_practice_convocation_sent_at"] and not saved.get("vtc_theory_exam_sent_at")
    session["practice_training_date"] = ""
    assert client.post(url, json={}).status_code == 400 and sender.call_count == 1
    session["training_type"], session["name"] = "APS", "Session APS"
    assert client.post(url, json={}).status_code == 400 and sender.call_count == 1


@pytest.mark.parametrize("day,expected", [
    ("2027-02-22", "Date estimée semaine du 22/02/2027"),
    ("28/02/2027", "Date estimée semaine du 22/02/2027"),
    ("2027-01-01", "Date estimée semaine du 28/12/2026"),
    ("2027-02-29", "Date à confirmer par la CMA"),
    ("", "Date à confirmer par la CMA"),
])
def test_practical_exam_week_always_starts_on_monday(day, expected):
    assert vtc_practice.exam_label(day) == expected
