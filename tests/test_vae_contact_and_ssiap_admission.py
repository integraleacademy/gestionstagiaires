from copy import deepcopy

import pytest

import app
from manual_document_reminders import document_actions
from ssiap_qualifications import ADMISSION_EXPERIENCE, ADMISSION_LEVEL4


@pytest.mark.parametrize("kind,name,expected", [
    ("SSIAP 3", "Avril 2027", True), ("SSIAP", "SSIAP-3 printemps", True),
    ("SSIAP 2", "Avril", False), ("SSIAP 3", "Recyclage SSIAP 3", False),
    ("DIRIGEANT initial", "Dirigeant", False),
])
def test_admission_applies_only_to_initial_ssiap3(kind, name, expected):
    trainee = {}
    app.ensure_documents_schema_for_trainee(trainee, kind, {"training_type": kind, "name": name})
    assert (ADMISSION_LEVEL4 in app.allowed_doc_keys_for_training(kind, trainee)) == expected


def test_either_complete_admission_route_is_enough_for_deposit_validation_and_reminders():
    kind = "SSIAP 3"
    trainee = {}
    app.ensure_documents_schema_for_trainee(trainee, kind)
    docs = {d["key"]: d for d in trainee["documents"]}
    for key, doc in docs.items():
        if not key.startswith("ssiap3_"):
            doc.update(status="CONFORME", file=key)

    def remaining():
        return document_actions(trainee, app.required_docs_for_training(kind, trainee),
                                training_type=kind, experience_required=False)

    assert len(remaining()) == 1 and "ou les deux" in remaining()[0]["label"]
    assert not app.required_docs_are_deposited(trainee, kind)
    diploma = docs[ADMISSION_LEVEL4]
    diploma.update(file="bac.pdf", status="A CONTRÔLER")
    assert app.required_docs_are_deposited(trainee, kind) and not remaining()
    assert not app.dossier_is_complete(trainee, kind)
    diploma["status"] = "CONFORME"
    assert app.dossier_is_complete(trainee, kind)
    diploma.update(file="", status="NON DÉPOSÉ")

    qualification, experience = (docs[key] for key in ADMISSION_EXPERIENCE)
    qualification.update(file="qualification.pdf", status="CONFORME")
    assert not app.required_docs_are_deposited(trainee, kind)
    assert [action["label"] for action in remaining()] == [experience["label"]]
    diploma.update(file="refuse.pdf", status="NON CONFORME")
    assert app.required_docs_are_deposited(trainee, kind) and not app.dossier_is_complete(trainee, kind)
    assert [action["label"] for action in remaining()] == [experience["label"]]
    experience.update(file="employeur.pdf", status="A CONTRÔLER")
    assert app.required_docs_are_deposited(trainee, kind) and not remaining()
    assert not app.dossier_is_complete(trainee, kind)
    experience["status"] = "CONFORME"
    diploma.update(file="autre.pdf", status="NON CONFORME")
    assert app.dossier_is_complete(trainee, kind) and not remaining()
    app.ensure_documents_schema_for_trainee(trainee, kind)
    assert all(docs[k]["file"] for k in (ADMISSION_LEVEL4, *ADMISSION_EXPERIENCE))


def test_vae_flag_is_independent_and_limited_to_the_eligible_stages(monkeypatch):
    member = {"id":"t", "vae_status":"livret_1_todo"}
    group = {"id":"s", "training_type":"DIRIGEANT VAE", "trainees":[member]}
    data = {"sessions":[group]}
    monkeypatch.setattr(app, "load_data", lambda *a, **kw: deepcopy(data))
    monkeypatch.setattr(app, "_atomic_update_data", lambda mutate: mutate(data))
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role="admin")
    url = "/api/sessions/s/stagiaires/t/update"
    for stage in ("livret_1_todo", "livret_1_analysis", "livret_1_validated", "livret_2_todo", "livret_2_validated"):
        member["vae_status"] = stage
        for flag in (True, False):
            assert client.post(url, json={"vae_unresponsive":flag}).json["vae_unresponsive"] is flag
            assert member["vae_status"] == stage
    for stage in ("livret_2_analysis", "financement_l2_validated", "jury"):
        member.update(vae_status=stage, vae_unresponsive=True)
        app._sync_vae_status_with_actions(member)
        assert not member.get("vae_unresponsive")
        assert client.post(url, json={"vae_unresponsive":True}).status_code == 409
    group["training_type"] = "SSIAP 3"
    member["vae_status"] = "livret_1_todo"
    assert client.post(url, json={"vae_unresponsive":True}).status_code == 409
