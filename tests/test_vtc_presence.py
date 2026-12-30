"""The mail is the only holder of a usable personal attendance link."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from lxml import html
import pytest

import app
import vtc_presence as presence


ROSTER = "/admin/sessions/S1/trainees"
SEND = "/admin/sessions/S1/stagiaires/T1/convocation-aps/send"


@pytest.fixture
def case(monkeypatch, tmp_path):
    people = [{"id": f"T{n}", "first_name": name, "last_name": "EXEMPLE", "email": f"test{n}@example.test"}
              for n, name in enumerate(("Camille", "Sacha", "Alix"), 1)]
    training = dict(id="S1", training_type="VTC", name="Chauffeur VTC", partner_id=app.INTEGRALE_PARTNER_ID,
                    date_start="2099-01-05", date_end="2099-01-25", practice_training_date="2099-02-16",
                    exam_practice_date="2099-02-25", trainees=people)
    data = {"sessions": [training]}
    pdf = tmp_path / "convocation.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    mailer = Mock(return_value=True)
    mutate = Mock(side_effect=lambda fn, **kw: fn(data))
    monkeypatch.setattr(app, "brevo_send_email", mailer)
    monkeypatch.setattr(app, "brevo_send_sms", Mock(return_value=True))
    monkeypatch.setattr(app, "load_data", lambda **kw: data)
    monkeypatch.setattr(app, "save_data", Mock())
    monkeypatch.setattr(app, "_atomic_update_data", mutate)
    def generate(group, person, *args):
        person["convocation_aps_source_hash"] = app.training_convocations.current_source_hash(app, group, person)
        return "unused.docx", str(pdf)
    monkeypatch.setattr(app, "_generate_aps_convocation_files", generate)
    monkeypatch.setattr(app, "_aps_convocation_allowed_pdf_roots", lambda: [str(tmp_path)])
    monkeypatch.setattr(app, "_store_public_file_token", lambda path: "not-an-attendance-token")
    monkeypatch.setattr(app, "_automation_is_enabled", lambda *args: True)
    monkeypatch.setattr(app, "_public_base_url", lambda: "https://school.example")
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role="admin")
    return SimpleNamespace(training=training, people=people, admin=client, public=app.app.test_client(),
                           mailer=mailer, mutate=mutate)


def link(case):
    message = case.mailer.call_args.args[2]
    assert ("confirmer votre présence" in message or "avez confirmé votre présence" in message) and case.mailer.call_args.kwargs["attachments"]
    url, = html.fromstring(message).xpath('//a[contains(@href,"/presence-vtc?")]/@href')
    assert url.startswith("https://school.example/presence-vtc?cle=")
    key, = parse_qs(urlsplit(url).query)["cle"]
    assert key not in str(case.people) and key not in presence.history_html(message)
    return url, key


def reply(case, key, answer="present"):
    return case.public.post("/presence-vtc", data={"cle": key, "choix":answer}, follow_redirects=True)


def test_manual_invitation_get_is_read_only_post_is_personal_and_editable(case):
    one, two, old = case.people
    old["vtc_practice_convocation_sent_at"] = "2026-03-01T10:00:00Z"
    assert case.admin.post(SEND, json={}).status_code == 200
    subject, body = case.mailer.call_args.args[1:3]
    assert "Convocation en formation pratique" in subject
    assert "à la formation" not in html.fromstring(body).text_content().casefold()
    url, key = link(case)
    before = deepcopy(one)
    for suffix in ("", "&choix=present", "&choix=absent"):
        page = case.public.get(url + suffix)
        assert page.status_code == 200 and page.headers["Cache-Control"] == "no-store"
        assert b"16/02/2099" in page.data and b"25/02/2099" not in page.data
        assert b"Sacha" not in page.data and b"example.test" not in page.data
        assert len(html.fromstring(page.data).xpath('//form[@method="post"]/button')) == 2
    assert reply(case, key, "x").status_code == 400
    assert reply(case, "x" * 43).status_code == 410
    assert one == before and not case.mutate.called
    assert reply(case, key).status_code == 200
    previous = deepcopy(one[presence.RESPONSE])
    assert previous["choice"] == "present"
    assert "Votre présence est confirmée" in reply(case, key).text
    assert one[presence.RESPONSE] == previous and case.mutate.call_count == 1
    assert "Votre absence a été signalée" in reply(case, key, "absent").text
    assert presence.RESPONSE not in two and presence.RESPONSE not in old
    assert "vtc_practice_result" not in one and not one.get("registration_cancelled")
    assert case.public.get(ROSTER).status_code == 302
    page = html.fromstring(case.admin.get(ROSTER).data)
    assert page.xpath('//tr[@data-trainee-id="T1" and @data-presence-code="absent"]//time')
    assert page.xpath('//li[@data-presence-member="T3" and @data-presence-code="unsent"]')
    assert page.xpath('//*[@data-presence-filter="absent"]/strong/text()') == ["1"]
    assert key not in page.text_content()


def test_automatic_invitation_and_resends_keep_answer_for_same_slot_only(case):
    training, one = case.training, case.people[0]
    training["vtc_practice_groups"] = {
        "slots": [{"date":"2099-02-16","start":"08:30","end":"12:00"},
                  {"date":"2099-02-17","start":"13:30","end":"17:00"}],
        "members":{"T1":2,"T2":1,"T3":1},
    }
    app._send_vtc_theory_exam_notification(training, one)
    url, key = link(case)
    assert "17/02/2099" in case.mailer.call_args.args[2]
    assert "Groupe 2" in case.public.get(url).text and "13h30" in case.public.get(url).text
    assert reply(case, key).status_code == 200
    now = app.datetime.datetime(2099, 2, 10, 9, tzinfo=app.datetime.timezone.utc)
    assert app.run_training_convocation_reminders(now=now)["emails_accepted"] == 1
    url2, key2 = link(case)
    assert key != key2
    for target in (url, url2):
        assert "Votre présence est confirmée" in case.public.get(target).text
    training["vtc_practice_groups"]["members"]["T1"] = 1
    assert reply(case, key, "absent").status_code == 410
    assert 'data-presence-code="changed"' in case.admin.get(ROSTER).text
    assert case.admin.post(SEND, json={}).status_code == 200
    url3, key3 = link(case)
    assert "Groupe 1" in case.public.get(url3).text
    assert "Votre présence est confirmée" not in case.public.get(url3).text
    assert reply(case, key2).status_code == 410
    assert reply(case, key3, "absent").status_code == 200


@pytest.mark.parametrize("change", ["cancelled", "email", "vehicle", "time", "date", "transfer", "archived", "type"])
def test_stale_link_cannot_record_a_reply(case, change):
    training, one = case.training, case.people[0]
    app._send_vtc_theory_exam_notification(training, one)
    url, key = link(case)
    if change == "cancelled":
        one["registration_cancelled"] = True
    elif change == "email":
        one["email"] = "other@example.test"
    elif change == "vehicle":
        one["vtc_offer"] = "vehicle"
    elif change == "time":
        training["practice_training_time"] = "10:00"
    elif change == "date":
        training["practice_training_date"] = "2099-02-20"
    elif change == "transfer":
        training["id"] = "OTHER"
    elif change == "archived":
        training["archived"] = True
    else:
        training["training_type"] = "APS"
    assert case.public.get(url).status_code == reply(case, key).status_code == 410
    assert not case.mutate.called and presence.RESPONSE not in one


def test_recheck_inside_write_lock(case):
    assert case.admin.post(SEND, json={}).status_code == 200
    _, key = link(case)
    def race(fn, **kw):
        case.training["practice_training_date"] = "2099-02-20"
        return fn({"sessions":[case.training]})
    case.mutate.side_effect = race
    assert reply(case, key).status_code == 410
    assert presence.RESPONSE not in case.people[0]


def test_no_false_request_on_failed_delivery_missing_date_vehicle_or_sms_only(case):
    training, one = case.training, case.people[0]
    app._send_vtc_theory_exam_notification(training, one, send_notifications=False)
    assert not case.mailer.called and presence.INVITATION not in one
    case.mailer.return_value = False
    app._send_vtc_theory_exam_notification(training, one)
    assert presence.INVITATION not in one
    assert case.admin.post(SEND, json={}).status_code == 400
    assert presence.INVITATION not in one
    case.mailer.reset_mock()
    case.mailer.return_value = True
    training["practice_training_date"] = ""
    assert case.admin.post(SEND, json={}).status_code == 400
    assert not case.mailer.called
    one["vtc_offer"] = "vehicle"
    assert case.admin.post(SEND, json={}).status_code == 200
    assert "/presence-vtc" not in case.mailer.call_args.args[2]
    assert presence.INVITATION not in one


def test_closed_after_training_day(case):
    case.training["practice_training_date"] = "2001-02-03"
    assert case.admin.post(SEND, json={}).status_code == 200
    url, key = link(case)
    assert case.public.get(url).status_code == reply(case, key).status_code == 410
    assert not case.mutate.called


def test_queued_send_persists_invitation_without_overwriting_other_edits(case):
    training, one = case.training, case.people[0]
    with app.app.test_request_context("/"):
        app.g.convocation_job = True
        prepared = deepcopy(one)
        app.convocation_jobs.remember_fields(prepared)
        _, _, request_record = app._prepare_convocation_mail(training, prepared)
        presence.sent(prepared, request_record, app._now_iso())
        one["comment"] = "Ajouté entre-temps"
        app.convocation_jobs.save_result(app, None, training, prepared)
    assert one["comment"] == "Ajouté entre-temps"
    assert one[presence.INVITATION] == prepared[presence.INVITATION]
