import copy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import app
import convocation_jobs


PREVIEW = "/admin/sessions/S1/stagiaires/T1/convention/preview"
SEND = "/api/sessions/S1/stagiaires/T1/convention/signature/create"
BROWSER = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


@pytest.fixture
def dossier(tmp_path, monkeypatch):
    person = {"id": "T1", "first_name": "Camille", "last_name": "Exemple", "phone": "0612345678",
              "email": "camille@example.test", "training_price": "1700"}
    training = {"id": "S1", "name": "APS JANVIER 2027 (Parcours Alternance)", "training_type": "APS",
                "date_start": "2027-01-08", "date_end": "2027-02-11", "trainees": [person]}
    data = {"sessions": [training]}
    started, release = threading.Event(), threading.Event()
    calls, uploads = [], []
    def load(*args, **kwargs):
        return copy.deepcopy(data)

    monkeypatch.setattr(app, "load_data", load)
    monkeypatch.setattr(app, "_atomic_update_data", lambda action: action(data))
    monkeypatch.setattr(app, "PERSIST_DIR", str(tmp_path))
    monkeypatch.setattr(app, "YOUSIGN_CONVENTION_DIR", str(tmp_path / "signatures"))
    monkeypatch.setattr(app, "_yousign_is_configured", lambda: True)
    monkeypatch.setattr(app, "_automation_is_enabled", lambda *args: True)
    for name in ("alternance_convention_cache", "convocation_previews", "convocation_jobs"):
        monkeypatch.delitem(app.app.extensions, name, raising=False)

    def convert(training, person, sid, tid, *, output_dir, replacements):
        calls.append((sid, tid, person["last_name"]))
        started.set()
        assert release.wait(8), "PDF conversion was supposed to run off the web threads"
        pdf = Path(output_dir) / "convention.pdf"
        pdf.with_suffix(".docx").write_bytes(b"Word")
        pdf.write_bytes(b"%PDF-1.4 " + person["last_name"].encode())
        return str(pdf.with_suffix(".docx")), str(pdf)

    def prepare(path):
        source = Path(path)
        clean = source.with_name("convention_clean.pdf")
        clean.write_bytes(source.read_bytes() + b" for signature")
        return str(clean), [{"type": "signature", "page": n, "x": 20, "y": 20, "width": 160, "height": 80}
                            for n in (2, 5)]

    def yousign(method, path, **kwargs):
        if path == "/signature_requests":
            return {"id": "request1"}
        if path.endswith("/documents"):
            uploads.append(kwargs["files"]["file"][1].read())
            return {"id": "document1"}
        if path.endswith("/signers"):
            assert [field["page"] for field in kwargs["json"]["fields"]] == [2, 5]
            return {"id": "signer1", "signature_link": "https://example.test/sign"}
        if path.endswith(("/signers/signer1", "/activate")):
            return {}
        raise AssertionError(path)

    monkeypatch.setattr(app, "_generate_aps_convention_files", convert)
    monkeypatch.setattr(app, "_prepare_yousign_pdf_and_fields", prepare)
    monkeypatch.setattr(app, "_yousign_json", yousign)
    mail = Mock(return_value=True)
    monkeypatch.setattr(app, "brevo_send_email", mail)

    def client():
        browser = app.app.test_client()
        with browser.session_transaction() as state:
            state.update(admin_logged_in=True, admin_role="admin")
        return browser

    yield SimpleNamespace(client=client, person=person, started=started, release=release,
                          calls=calls, uploads=uploads, mail=mail)
    release.set()
    worker = app.app.extensions.pop("convocation_jobs", None)
    if worker:
        worker["stop"].set()
        worker["wake"].set()
        worker["thread"].join(timeout=5)
    app.app.extensions.pop("convocation_previews", None)
    app.app.extensions.pop("alternance_convention_cache", None)


def finished(client, url):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        reply = client.get(url)
        if reply.status_code != 202:
            return reply
        time.sleep(0.01)
    pytest.fail("document job did not finish")


def send(client, key, *, renewal=False):
    return client.post(SEND, json={"force_new": renewal},
                       headers={"Prefer": "respond-async", "Idempotency-Key": key})


def test_overlapping_preview_and_send_keep_sessions_available_and_share_one_pdf(dossier):
    client = dossier.client()
    preview = client.get(PREVIEW, headers=BROWSER)
    assert preview.status_code == 202
    job_id = re.search(rb'data-job-id="([a-f0-9]+)"', preview.data)[1].decode()
    poll_preview = PREVIEW + "?preparation=" + job_id
    assert dossier.started.wait(2)
    delivery = send(client, "first")
    assert delivery.status_code == 202
    assert send(client, "other-tab").json["job_id"] == delivery.json["job_id"]
    assert send(client, "renewal", renewal=True).status_code == 409
    assert not dossier.uploads

    def get(path):
        return dossier.client().get(path, headers=BROWSER if path != PREVIEW else {"Accept": "application/pdf"})

    # Even raw PDF downloads arriving mid-conversion must leave threads for navigation.
    paths = [PREVIEW] * 4 + ["/healthz", "/admin/sessions", poll_preview, delivery.json["status_url"]]
    with ThreadPoolExecutor(max_workers=4) as http:
        replies = [future.result(timeout=3) for future in [http.submit(get, path) for path in paths]]
    assert [r.status_code for r in replies] == [202] * 4 + [200, 200, 202, 202]
    assert b'id="sessionsGrid"' in replies[5].data
    dossier.person["internal_note"] = "edited elsewhere during conversion"
    dossier.release.set()
    assert finished(client, poll_preview).json == {"ok": True}
    result = finished(client, delivery.json["status_url"])
    assert result.status_code == 200 and result.json["email_ok"]
    displayed = client.get(PREVIEW, headers=BROWSER)
    assert displayed.mimetype == "application/pdf"
    assert dossier.uploads == [displayed.data]
    assert dossier.calls == [("S1", "T1", "Exemple")]
    assert "no-store" in displayed.headers["Cache-Control"]
    assert dossier.person["internal_note"] == "edited elsewhere during conversion"
    state = dossier.person["convention_signature"]
    assert Path(state["unsigned_pdf_path"]).read_bytes() == displayed.data
    assert Path(state["unsigned_docx_path"]).is_file() and Path(state["source_pdf_with_anchors_path"]).is_file()
    assert send(client, "other-tab").json == result.json
    repeat = send(client, "later-click")
    assert finished(client, repeat.json["status_url"]).json == result.json
    assert dossier.mail.call_count == 1 and len(dossier.uploads) == 1


def test_new_version_refreshes_preview_and_original_is_retained(dossier):
    dossier.release.set()
    client = dossier.client()
    first = client.get(PREVIEW)
    assert first.status_code == 200
    delivery = send(client, "send")
    assert finished(client, delivery.json["status_url"]).status_code == 200
    original = Path(dossier.person["convention_signature"]["unsigned_pdf_path"])
    dossier.person["last_name"] = "Modifie"
    assert client.get(PREVIEW).data != first.data
    assert original.read_bytes() == first.data == dossier.uploads[0]
    assert len(dossier.calls) == 2


def test_webhook_that_arrives_during_delivery_keeps_its_signed_status():
    current = {"convocation_signature": {"signature_request_id": "new", "status": "done", "signed_at": "today"}}
    previous = {"signature_request_id": "old", "status": "ongoing", "document_id": "old-document"}
    prepared = {"signature_request_id": "new", "status": "ongoing", "document_id": "doc"}
    convocation_jobs._merge_signature(app, current, previous, prepared)
    assert current["convention_signature"] == {
        "signature_request_id": "new", "status": "done", "signed_at": "today", "document_id": "doc",
    }


def test_identical_document_data_in_two_partner_spaces_has_separate_cache_entries(dossier, monkeypatch):
    from flask import session
    monkeypatch.setattr(app, "_current_partner_id", lambda: session.get("test_space", "academy"))
    dossier.release.set()
    academy = dossier.client()
    other = dossier.client()
    with other.session_transaction() as state:
        state["test_space"] = "other"
    assert academy.get(PREVIEW).mimetype == "application/pdf"
    assert other.get(PREVIEW).mimetype == "application/pdf"
    assert academy.get(PREVIEW).mimetype == "application/pdf"
    assert len(dossier.calls) == 2
