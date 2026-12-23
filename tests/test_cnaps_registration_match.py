"""Authenticated CNAPS checks on the roster and on the individual trainee sheet."""
import json

import pytest

import app as legacy
import cnaps_unknown_sync as sync
from cnaps_read_jobs import CnapsQueue


BASE = "/api/sessions/S/stagiaires/T/"
ROSTER = BASE + "refresh-external"
SHEET = ROSTER + "?cnaps_only=1"
AUTO = SHEET + "&automatic=1"
ROW = {"nom": "DU TEST", "prenom": "Jean-Louis", "statut_cnaps": "TRANSMIS",
       "email": "jl@example.test", "date_naissance": "2000-02-01",
       "formation": "APS", "session_date": "2027-01-04", "nub": "1234567"}


@pytest.fixture
def registration(tmp_path, monkeypatch):
    path = tmp_path / "data.json"
    monkeypatch.setattr(legacy, "DATA_FILE", str(path))
    (tmp_path / "backups").mkdir()
    monkeypatch.setattr(legacy, "BACKUP_DIR", str(tmp_path / "backups"))
    person = {"id": "T", "last_name": "DU TEST", "first_name": "Jean", "birth_date": "01/02/2000",
              "email": "jl@example.test", "cnaps": "INCONNU"}
    course = {"id": "S", "training_type": "APS", "date_start": "2027-01-04", "trainees": [person]}
    path.write_text(json.dumps({"sessions": [course]}))
    client = legacy.app.test_client()
    with client.session_transaction() as session:
        session.update(admin_logged_in=True, admin_role="admin")
    monkeypatch.setattr(legacy, "fetch_cnaps_status_by_name", lambda *_: pytest.fail("unsafe name fallback"))
    monkeypatch.setattr(legacy.cnaps_tracking_source, "fetch_tracking_requests",
                        lambda _, **kw: [ROW] if kw.get("include_review") else [])
    return client, path


def person(path):
    return json.loads(path.read_text())["sessions"][0]["trainees"][0]


@pytest.mark.parametrize("url", [AUTO, SHEET, ROSTER, ROSTER + "?automatic=1"])
def test_compound_name_status_persists_without_renaming(registration, url):
    client, path = registration
    response = client.post(url)
    assert response.status_code == 200
    result = response.get_json()
    assert result["cnaps_status"] == "TRANSMIS" and result["cnaps_changed"]
    assert "example.test" not in response.text and "2000" not in response.text
    final = person(path)
    assert final["first_name"] == "Jean" and final["cnaps"] == "TRANSMIS"
    assert [entry["status"] for entry in final["cnaps_history"]] == ["TRANSMIS"]
    assert not client.post(AUTO).get_json()["cnaps_changed"]
    assert len(person(path)["cnaps_history"]) == 1


def test_authenticated_sheet_async_read_is_scoped_and_excludes_contact_info(registration, monkeypatch):
    client, path = registration
    calls = []
    def fetch(args, *, include_review):
        calls.append((args, include_review))
        return [ROW]
    monkeypatch.setattr(legacy.cnaps_tracking_source, "fetch_tracking_requests", fetch)
    queue = CnapsQueue(legacy.app)
    monkeypatch.setitem(legacy.app.extensions, "cnaps_read_jobs", queue)
    headers = {"Prefer": "respond-async"}
    accepted = client.post(AUTO, headers=headers)
    assert accepted.status_code == 202
    queue.pending.join()
    assert client.get(accepted.get_json()["status_url"]).get_json()["cnaps_status"] == "TRANSMIS"
    assert calls == [({"nom": "DU TEST", "prenom": "Jean"}, True)]
    with client.session_transaction() as session:
        session["admin_role"] = "viewer"
    assert client.post(AUTO, headers=headers).status_code == 403
    assert len(calls) == 1


def test_no_overwrite_on_conflict_unavailable_or_unconfirmed(registration, monkeypatch):
    client, path = registration
    data = json.loads(path.read_text())
    data["sessions"][0]["trainees"][0]["cnaps"] = "ENREGISTRÉ"
    path.write_text(json.dumps(data))
    def unavailable(_):
        raise legacy.cnaps_tracking_source.TrackingError("Indisponible")
    for lookup in [unavailable, lambda _: [{**ROW, "email": "other@example.test"}],
                   lambda _: [{**ROW, "statut_cnaps": "INCONNU"}],
                   lambda _: [ROW, {**ROW, "prenom": "Jean Pierre"}]]:
        monkeypatch.setattr(sync, "fetch_requests", lookup)
        result = client.post(SHEET).get_json()
        assert result["cnaps_message"] and not result["cnaps_changed"]
        assert person(path)["cnaps"] == "ENREGISTRÉ" and "cnaps_history" not in person(path)


@pytest.mark.parametrize("change", [{"birth_date": "10/10/1995"}, {"first_name": "Pierre"},
                                     {"cnaps": "REFUSÉ"}, {"email": "other@example.test"}])
def test_conflicting_update_while_checking(registration, monkeypatch, change):
    client, path = registration
    def concurrent(_):
        data = json.loads(path.read_text())
        data["sessions"][0]["trainees"][0].update(change)
        path.write_text(json.dumps(data))
        return [ROW]
    monkeypatch.setattr(sync, "fetch_requests", concurrent)
    assert client.post(AUTO).status_code == 409
    assert person(path)["cnaps"] == change.get("cnaps", "INCONNU")
    assert "cnaps_history" not in person(path)


def test_same_identity_proof_required_for_nub_and_tracking_table(registration, monkeypatch):
    client, path = registration
    assert client.get(BASE + "cnaps-nub").get_json()["nub"] == "1234567"
    monkeypatch.setattr(sync, "fetch_requests", lambda _: [{**ROW, "date_naissance": "1990-01-01"}])
    assert client.get(BASE + "cnaps-nub").status_code == 409
    source = {"last_name": "DU TEST", "first_name": "Jean Louis", "email": ROW["email"]}
    resolve = legacy.enrich_cnaps_tracking_rows_with_enrollment
    data = json.loads(path.read_text())
    assert resolve([source], data)[0]["enrollment"]["trainee_id"] == "T"
    assert not resolve([{**source, "email": ""}], data)[0]["is_enrolled"]
    assert not any(r["is_enrolled"] for r in resolve([source, {**source, "first_name": "Jean Paul"}], data))
    data["sessions"][0]["partner_id"] = "external"
    assert not resolve([source], data)[0]["is_enrolled"]


def test_unknown_list_uses_the_same_read_only_source(registration):
    _, path = registration
    with legacy.app.test_request_context("/admin/sessions/cnaps-inconnu"):
        assert sync.sync_unknown_statuses(legacy)["updated"] == 1
    assert person(path)["cnaps"] == "TRANSMIS"
