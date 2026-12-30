"""Simulate the complete protected documents job. No network or real roster."""
import copy
import datetime as dt
from unittest.mock import Mock

import pytest

import app
import training_convocation_reminders as reminders


NOW = dt.datetime(2026, 12, 30, 17, tzinfo=reminders.PARIS)


@pytest.fixture()
def dataset(monkeypatch, tmp_path):
    person = dict(id="T1", first_name="Zoé", last_name="Test", email="test@example.org",
                  convocation_aps_sent_at="2026-10-12T12:05:00Z", convocation_aps_pdf_token="old")
    session = dict(id="G1", name="APS JANVIER 2027", training_type="APS",
                   date_start="2027-01-04", date_end="2027-02-08", exam_date="2027-02-09",
                   aps_remote_start="2027-01-04", aps_remote_end="2027-01-13",
                   aps_in_person_start="2027-01-14", aps_in_person_end="2027-02-08", trainees=[person])
    data = {"sessions": [session]}
    monkeypatch.setattr(app, "load_data", lambda **kwargs: copy.deepcopy(data))
    monkeypatch.setattr(app, "_atomic_update_data", lambda change: change(data))
    monkeypatch.setattr(app, "_now_iso", lambda: NOW.astimezone(dt.timezone.utc).isoformat())
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    monkeypatch.setattr(app, "_store_public_file_token", lambda path: "new")
    def pdf(group, student, sid, tid):
        path = tmp_path / "convocation.pdf"
        path.write_bytes(b"%PDF-1.7\n" + b" " * 2048 + b"\n%%EOF")
        student["convocation_aps_source_hash"] = app.training_convocations.current_source_hash(app, group, student)
        return str(path.with_suffix(".docx")), str(path)
    monkeypatch.setattr(app, "_generate_aps_convocation_files", pdf)
    monkeypatch.setattr(app, "brevo_send_email", Mock(return_value={"ok": True, "message_id": "id-1"}))
    return session, person


def test_catch_up_and_idempotence(dataset):
    group, person = dataset
    assert reminders.display(app, group, person, now=NOW)["status"] == "pending"
    result = reminders.run(app, now=NOW)
    assert result["emails_accepted"] == 1
    assert reminders.run(app, now=NOW)["due"] == 0
    app.brevo_send_email.assert_called_once()
    request = app.brevo_send_email.call_args
    assert request.args[0] == person["email"]
    assert request.kwargs["attachments"][0]["content"].startswith("JVBER")
    assert request.kwargs["metadata"]["idempotency_key"] == person[reminders.STATE]["id"]
    assert person[reminders.INITIAL] == "2026-10-12T12:05:00Z"
    assert person[reminders.SENT] and person["convocation_aps_pdf_token"] == "new"
    assert person["convocation_aps_previous_pdf_tokens"] == ["old"]
    assert len(person["sent_email_history"]) == 1
    assert person["sent_email_history"][0]["message_id"] == "id-1"
    assert "Nous vous attendons dans quelques jours" in person["sent_email_history"][0]["html"]
    assert reminders.display(app, group, person, now=NOW)["status"] == "sent"


@pytest.mark.parametrize("days,hour,expected", [(8, 10, 0), (7, 7, 0), (7, 8, 1), (6, 19, 1), (4, 20, 0),
                                                (1, 16, 1), (0, 10, 0), (-1, 15, 0)])
def test_dates(dataset, days, hour, expected):
    group, person = dataset
    now = dt.datetime(2027, 1, 4, hour, tzinfo=reminders.PARIS) - dt.timedelta(days=days)
    assert reminders.run(app, now=now.astimezone(dt.timezone.utc))["emails_accepted"] == expected


@pytest.mark.parametrize("key,value", [(reminders.INITIAL, ""), (reminders.SENT, "2026-12-28T12:00:00Z"),
                                        (reminders.INITIAL, "2026-12-30T15:00:00Z"), ("registration_cancelled", True)])
def test_not_eligible(dataset, key, value):
    group, person = dataset
    person[key] = value
    assert reminders.run(app, now=NOW)["due"] == 0
    app.brevo_send_email.assert_not_called()


def test_exclude_archives_and_other_organisations(dataset):
    group, person = dataset
    group["archived"] = True
    assert reminders.run(app, now=NOW)["due"] == 0
    group.update(archived=False, partner_id="other")
    assert reminders.run(app, now=NOW)["due"] == 0


@pytest.mark.parametrize("changes", [{"email":"someoneelse@example.org"}, {"registration_cancelled":True},
                                     {"first_name":"Autre"}, {reminders.SENT:"2026-12-30T15:30:00Z"}])
def test_changes_during_preparation(dataset, monkeypatch, changes):
    group, person = dataset
    generate = app._generate_aps_convocation_files
    def changed(*args):
        person.update(changes)
        return generate(*args)
    monkeypatch.setattr(app, "_generate_aps_convocation_files", changed)
    assert reminders.run(app, now=NOW)["skipped"] == 1
    app.brevo_send_email.assert_not_called()


def test_refusal_retains_key_for_retry(dataset):
    group, person = dataset
    app.brevo_send_email.side_effect = [{"ok":False, "status_code":400}, {"ok":True}]
    assert reminders.run(app, now=NOW)["failed"] == 1
    assert reminders.SENT not in person
    assert reminders.run(app, now=NOW + dt.timedelta(minutes=5))["due"] == 0
    assert reminders.run(app, now=NOW + dt.timedelta(minutes=31))["emails_accepted"] == 1
    assert len({call.kwargs["metadata"]["idempotency_key"] for call in app.brevo_send_email.call_args_list}) == 1


def test_timeout_not_replayed(dataset):
    group, person = dataset
    app.brevo_send_email.side_effect = TimeoutError
    assert reminders.run(app, now=NOW)["unknown"] == 1
    assert reminders.run(app, now=NOW + dt.timedelta(days=1))["due"] == 0
    assert reminders.display(app, group, person, now=NOW)["status"] == "error"
    app.brevo_send_email.assert_called_once()


def test_concurrent_worker_is_excluded(dataset):
    group, person = dataset
    def nested(*args, **kwargs):
        assert reminders.run(app, now=NOW)["due"] == 0
        return {"ok": True}
    app.brevo_send_email.side_effect = nested
    assert reminders.run(app, now=NOW)["emails_accepted"] == 1
    app.brevo_send_email.assert_called_once()


def test_document_cron(dataset, monkeypatch):
    group, person = dataset
    monkeypatch.setenv("CRON_SECRET", "testing-only")
    for name in ("run_ssiap_exam_reminders", "run_automatic_document_reminders", "run_automatic_training_attestations"):
        monkeypatch.setattr(app, name, lambda *args, **kwargs: {"ok": True})
    monkeypatch.setattr(app, "run_training_convocation_reminders", lambda **kw: reminders.run(app, now=NOW, **kw))
    with app.app.test_request_context("/internal/cron/document-reminders", method="POST"):
        assert app.internal_cron_document_reminders()[1] == 403
    for preview in (True, False):
        with app.app.test_request_context("/internal/cron/document-reminders", method="POST",
                                          headers={"X-Cron-Secret": "testing-only"}, json={"dry_run":preview}):
            response, status = app.internal_cron_document_reminders()
            report = response.get_json()
            assert status == 200 and report["training_convocations"]["due"] == 1
            assert report["emails_accepted"] == int(not preview)
            assert bool(person.get(reminders.SENT)) is not preview
    app.brevo_send_email.assert_called_once()
