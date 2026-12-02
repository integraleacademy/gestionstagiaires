from contextlib import closing
from datetime import datetime
from html.parser import HTMLParser
import json
import time
from unittest.mock import Mock
from uuid import uuid4

import pytest

import edof_cancellation_mail as mail
import edof_directory as directory
from edof_day_session import PARIS
from integrale_edof_dashboard import operations_db
from test_integrale_edof_dashboard import site


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.urls.append(dict(attrs)["href"])


@pytest.fixture
def watch(site):
    site.store.request_directory(site.owner)
    site.legacy.app = site.client.application
    site.legacy.PUBLIC_BASE_URL = "https://gestionstagiaires-r5no.onrender.com"
    site.legacy.brevo_send_email = Mock(return_value={"ok": True, "message_id": "test"})
    return site


def row(folder, state="canceledByAttendee", when=""):
    return {"folder_id": folder, "first_name": "Alix", "last_name": "EXEMPLE", "title": "Secours & <formation>",
            "state": state, "state_at": when, "session_start_date": "2027-01-19", "session_end_date": "2027-03-16"}


def publish(site, checked, rows, *, full=False, owner=None):
    owner = owner or site.owner
    key = directory.record_key(owner) if full else directory.cancellations_key(owner)
    site.vault.put(key, {"checked": checked, "rows": {r["folder_id"]: r for r in rows}})
    code = "directory_ready" if full else "requests_ready"
    with closing(site.store.connect()) as db, db:
        db.execute("INSERT INTO jobs(id,owner,mode,created,finished,result) VALUES(?,?,'directory',?,?,?)",
                   (str(uuid4()), owner, checked-1, checked, json.dumps({"code": code})))


def run(site, now):
    with site.legacy.app.app_context():
        mail.process_due(site.store, site.legacy, now=now)


def test_native_watch_emails_only_future_unseen_cancellations(watch):
    t = time.time()
    existing = [row("100003"), row("100004"), row("100005"), row("100006")]
    publish(watch, t-90, existing, full=True)
    with closing(operations_db(watch.gate)) as db, db:
        db.execute("INSERT INTO dossier_seen_cancellations VALUES('100006','earlier','admin')")
    run(watch, t)
    watch.legacy.brevo_send_email.assert_not_called()
    old_date = datetime.fromtimestamp(t-86400, PARIS).date().isoformat()
    event_time = datetime.fromtimestamp(t+60, PARIS).isoformat()
    new = row("110001", when=event_time)
    publish(watch, t+65, [*existing, new, row("110002", "canceledByOrganism"), row("110003", when=old_date)])
    with closing(operations_db(watch.gate)) as db, db:
        db.execute("DELETE FROM dossier_seen_cancellations")
    run(watch, t+70)
    sends = watch.legacy.brevo_send_email.call_args_list
    assert {s.args[0] for s in sends} == {"clement@integraleacademy.com", "cassandre@integraleacademy.com"}
    assert len(sends) == 2
    assert len({s.kwargs["metadata"]["idempotency_key"] for s in sends}) == 2
    _, subject, html = sends[0].args
    assert "Alix EXEMPLE" in subject and "Annulation CPF à traiter" in subject
    assert "Secours &amp; &lt;formation&gt;" in html and "Du 19/01/2027 au 16/03/2027" in html
    links = Links()
    links.feed(html)
    queue_url = watch.legacy.PUBLIC_BASE_URL + "/admin/integrale-edof?section=state&group=all&tab=cancellations_pending"
    assert links.urls == [queue_url + "&folder=110001#dossier", queue_url]
    assert "Cochez « Vu »" in html and links.urls[0] in sends[0].kwargs["text_content"]
    # The canonical GET opens the real detail (the isolated app uses its test prefix).
    detail = watch.client.get("/admin/edof-test?" + links.urls[0].split("?", 1)[1])
    assert detail.status_code == 200 and 'aria-label="Vu pour le dossier 110001"' in detail.text
    second = row("110004", "canceledByAttendeeNotRealized")
    publish(watch, t+100, [*existing, new, second], full=True)
    publish(watch, t+101, [new, second], full=True, owner="another-admin")
    run(watch, t+105)
    run(watch, t+400)
    assert watch.legacy.brevo_send_email.call_count == 4
    assert all("folder=110004" in c.kwargs["text_content"] for c in watch.legacy.brevo_send_email.call_args_list[2:])


def test_retry_is_per_recipient_and_survives_another_observation(watch):
    t = time.time()
    run(watch, t)
    publish(watch, t+20, [row("120001")])
    send = watch.legacy.brevo_send_email
    send.side_effect = [{"ok": True}, {"ok": False, "status_code": 503}, {"ok": True}]
    run(watch, t+25)
    publish(watch, t+40, [row("120001")], full=True)
    run(watch, t+45)
    assert send.call_count == 2
    run(watch, t+330)
    run(watch, t+700)
    first, failed, retried = send.call_args_list
    assert failed.args[0] == retried.args[0] != first.args[0]
    assert failed.kwargs["metadata"]["idempotency_key"] == retried.kwargs["metadata"]["idempotency_key"]


def test_initial_empty_cache_filters_history_and_only_notifies_a_dated_new_event(watch):
    t = time.time()
    watch.vault.delete(directory.record_key(watch.owner))
    run(watch, t)
    past = datetime.fromtimestamp(t-1800, PARIS).isoformat()
    future = datetime.fromtimestamp(t+60, PARIS).isoformat()
    with closing(operations_db(watch.gate)) as db, db:
        db.execute("INSERT INTO dossier_seen_cancellations VALUES('130004','seen','admin')")
    publish(watch, t+70, [row("130001"), row("130002", when=past), row("130003", when=future),
                          row("130004", when=future)], full=True)
    run(watch, t+75)
    assert watch.legacy.brevo_send_email.call_count == 2
    assert all("folder=130003" in c.kwargs["text_content"] for c in watch.legacy.brevo_send_email.call_args_list)
