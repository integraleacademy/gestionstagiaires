"""Reproduce the two save orders on an isolated JSON store and disposable files."""
from collections import Counter
import copy
import io
import json
from pathlib import Path
import time
from unittest.mock import Mock

import pytest
from werkzeug.datastructures import FileStorage
from PIL import Image

import app
import attachment_audit
import identity_photos
import trainee_attachments as files

KEY = "carte_vitale_doc"
BASE = "/admin/sessions/S/stagiaires/T/documents/" + KEY


@pytest.fixture
def store(monkeypatch, tmp_path):
    for name, path in (("DATA_FILE", "data.json"), ("PERSIST_DIR", "."), ("BACKUP_DIR", "backups"), ("TRASH_DIR", "trash")):
        monkeypatch.setattr(app, name, str(tmp_path / path))
    (tmp_path / "backups").mkdir()
    monkeypatch.setattr(app, "_partner_postgres_active", lambda: False)
    monkeypatch.setattr(app, "_partner_postgres_shadow", lambda: False)
    monkeypatch.setattr(app, "brevo_send_email", Mock(side_effect=AssertionError("unexpected email")))
    t = dict(id="T", first_name="Exemple", last_name="Essai", public_token="fake", city="A")
    s = dict(id="S", training_type="APS", date_start="2027-01-04", trainees=[t])
    app.ensure_documents_schema_for_trainee(t, "APS", s)
    app.save_data({"sessions": [s]})
    app.load_data()
    return tmp_path


def pair(data=None):
    s = app.find_session(app.load_data(run_background_tasks=False) if data is None else data, "S")
    return s, s["trainees"][0]


def upload(content=b"%PDF-synthetic"):
    return FileStorage(io.BytesIO(content), filename="test.pdf")


def submit(s, t, public="fake"):
    return files.store(app, s, t, KEY, [upload()], public=public,
                       checked=dict(results=[dict(status="unknown")], checked_at="now", summary={"status": "unknown"}))


def admin():
    client = app.app.test_client()
    with client.session_transaction() as state:
        state.update(admin_logged_in=True, admin_role="admin")
    return client


@pytest.mark.parametrize("admin_first", [False, True])
def test_contact_edit_and_upload_both_survive(store, admin_first):
    before = app.load_data()
    person = pair(before)[1]
    s, t = pair()
    person.update(city="B", updated_at="2026-01-01T10:00:00Z")
    app.append_trainee_history_event(person, "Coordonnées modifiées")
    if admin_first:
        app.save_data(before)
    submit(s, t)
    if not admin_first:
        app.save_data(before)
    saved = pair()[1]
    assert saved["city"] == "B"
    doc = files.document(saved, KEY)
    assert len(files.tokens(doc)) == 1 and (store / doc["file"]).read_bytes() == b"%PDF-synthetic"
    assert doc["status"] == "A CONTRÔLER"
    assert {"Document ajouté", "Coordonnées modifiées"} <= {x["label"] for x in saved["activity_history"]}


def test_second_upload_same_slot_refused_without_leftovers(store):
    s, t = pair()
    submit(s, t)
    with pytest.raises(files.Changed):
        submit(s, t)
    assert len(list(store.rglob("*.pdf"))) == 1
    assert not list(store.rglob(".upload-*"))


def test_new_token_or_different_tenant_blocks_upload(store):
    s, t = pair()
    s["partner_id"] = "different-tenant"
    with pytest.raises(files.Changed):
        submit(s, t)
    with pytest.raises(files.Changed):
        submit(*pair(), public="revoked")
    assert not list(store.rglob("*.pdf"))


def test_empty_batch_member_keeps_previous_references(store):
    with pytest.raises(ValueError):
        files.store(app, *pair(), "id", [upload(), upload(b"")])
    assert not list(store.rglob(".upload-*")) and not list(store.rglob("*.pdf"))
    assert not files.tokens(files.document(pair()[1], "id"))


def test_untracked_copy_cannot_drop_references(store):
    stale = dict(app.load_data())
    submit(*pair())
    with pytest.raises(app.roster_persistence.Conflict):
        app.save_data(stale)
    assert files.document(pair()[1], KEY)["file"]


def test_failed_delete_does_not_move_file(store, monkeypatch):
    submit(*pair())
    s, t = pair()
    doc = files.document(t, KEY)
    def failed(update):
        update(copy.deepcopy({"sessions": [s]}))
        raise OSError("write failed")
    monkeypatch.setattr(app, "_atomic_update_data", failed)
    with pytest.raises(OSError):
        files.remove(app, s, t, KEY, doc["file"], files.revision(doc))
    assert (store / doc["file"]).is_file()
    assert files.document(pair()[1], KEY)["file"] == doc["file"]


def test_admin_must_review_current_files_and_cannot_approve_empty_file(store):
    client = admin()
    doc = files.document(pair()[1], KEY)
    request = dict(key=KEY, field="status", value="CONFORME", attachment_revision=files.revision(doc))
    submit(*pair())
    url = "/api/sessions/S/stagiaires/T/documents/update"
    assert client.post(url, json=request).status_code == 409
    current = files.document(pair()[1], KEY)
    request["attachment_revision"] = files.revision(current)
    assert client.post(url, json=request).status_code == 200
    (store / current["file"]).write_bytes(b"")
    assert client.post(url, json=request).status_code == 409
    assert client.post(BASE + "/delete", data={"attachment_revision": request["attachment_revision"]}).status_code == 302
    assert files.document(pair()[1], KEY)["file"] == current["file"]


@pytest.mark.parametrize("shared", [False, True])
def test_only_selected_file_moves_after_commit(store, shared):
    submit(*pair())
    first = files.document(pair()[1], KEY)["file"]
    submit(*pair(), public="")
    if shared:
        data = app.load_data()
        pair(data)[1]["scotia_complementary_documents"] = [first]
        app.save_data(data)
    doc = files.document(pair()[1], KEY)
    assert len(doc["files"]) == 2
    response = admin().post(BASE + "/delete", query_string={"file_token": first},
                            data={"attachment_revision": files.revision(doc)})
    assert response.status_code == 302
    saved = files.document(pair()[1], KEY)
    assert saved["files"] == doc["files"][1:] and saved["file"] == doc["files"][1]
    assert saved["status"] == "A CONTRÔLER"
    assert (store / first).is_file() == shared
    assert shared or len(list((store / "trash").iterdir())) == 1


def test_photo_survives_error_after_replace_and_stale_editor(store, monkeypatch):
    client = admin()
    url = "/api/admin/sessions/S/trainees/T/identity-photo"
    state = client.get(url).get_json()
    def post():
        buf = io.BytesIO()
        Image.new("RGB", (350, 450), "blue").save(buf, "PNG")
        buf.seek(0)
        return client.post(url + "/upload", data={"photo": (buf, "photo.png"), "revision": state["revision"]},
                           headers={"X-CSRF-Token": state["csrf"]})
    atomic = app._atomic_update_data
    def uncertain(update):
        atomic(update)
        raise OSError("post-commit failure")
    with monkeypatch.context() as m:
        m.setattr(app, "_atomic_update_data", uncertain)
        assert post().status_code == 503
    t = pair()[1]
    assert (store / t["identity_photo"]).stat().st_size
    assert t["activity_history"][0]["label"] == "Portrait ajouté"
    assert post().status_code == 409
    assert len(list(store.rglob("*.jpg"))) == 1
    assert identity_photos.revision(pair()[1]) == identity_photos.revision(t)


def test_audit_no_reassignment_cross_tenant_or_old_version_noise(store):
    submit(*pair())
    s, t = pair()
    token = files.document(t, KEY)["file"]
    path = store / token
    path.write_bytes(b"")
    (path.parent / "orphan.pdf").write_bytes(b"file")
    (path.parent / "other.pdf").write_bytes(b"file")
    t["scotia_complementary_documents"] = [str(Path(token).with_name("other.pdf"))]
    photo = path.parent.parent / "identity_photo"
    photo.mkdir()
    (photo / "orphan.jpg").write_bytes(b"file")
    foreign = store / "partners/another-tenant/stagiaires/S/T/documents"
    foreign.mkdir(parents=True)
    (foreign / "other.pdf").write_bytes(b"private")
    (photo / "symlink.jpg").symlink_to(foreign / "other.pdf")
    before = copy.deepcopy(t)
    rows, counts = [], Counter()
    attachment_audit.audit(store, app.INTEGRALE_PARTNER_ID, {("S", "T"): (s, t)}, {("S", "T")},
                           lambda *a, **k: rows.append(a), counts, clock=lambda: time.time() + 600)
    assert t == before and counts["attachment_broken"] == 1
    assert counts["attachment_candidates"] == 2 and counts["attachment_cases"] == 1
    assert "Fichier vide" in json.dumps(rows, ensure_ascii=False)
    assert token not in str(rows) and "orphan" not in str(rows)


def test_parallel_deposits_different_documents(store):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    ready = Barrier(2)
    def send(key):
        s, t = pair()
        ready.wait(timeout=10)
        files.store(app, s, t, key, [upload()])
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(send, [KEY, "id"]))
    saved = pair()[1]
    assert all((store / files.document(saved, key)["file"]).stat().st_size for key in [KEY, "id"])
    assert len([e for e in saved["activity_history"] if e["label"] == "Document ajouté"]) == 2


def test_deposit_does_not_detach_an_unrelated_legacy_document(store):
    data = app.load_data()
    pair(data)[1]["documents"].append(dict(key="previous_requirement", file="uploads/older.pdf"))
    app.save_data(data)
    submit(*pair())
    raw = json.loads((store / "data.json").read_text())
    assert files.document(pair(raw)[1], "previous_requirement")["file"] == "uploads/older.pdf"


def test_legacy_registration_uses_the_same_converted_row_for_the_write():
    person = dict(id="T", public_token="test")
    old = dict(id="S", stagiaires=[person])
    s, t = files.current(app, dict(sessions=[old]), old, "T", "test")
    assert s["trainees"][0] is t
    assert "stagiaires" not in s
