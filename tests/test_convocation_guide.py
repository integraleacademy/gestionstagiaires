"""Cross-check dates, navigation and individual instructions on the actual PDF output."""

import json
from copy import deepcopy

import pymupdf
import pytest

import app
from academy_convocations.exams import security_hours
from academy_convocations.guide import profile
from exam_retakes_documents import build_convocation

STUDENT = {"id": "sample", "first_name": "Camille", "last_name": "Exemple", "email": "test@example.invalid"}
SESSION = {
    "name": "APS + SSIAP 1",
    "training_type": "APS + SSIAP 1",
    "training_location": "Puget-sur-Argens",
    "date_start": "2027-04-06",
    "date_end": "2027-05-28",
    "exam_date": "2027-05-12",
    "ssiap_exam_date": "2027-05-31",
}


@pytest.mark.parametrize("fire_day", ["2027-05-31", "2027-04-26"])
def test_combined_course_keeps_earlier_aps_day_and_correct_exam_links(tmp_path, monkeypatch, fire_day):
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    training = dict(SESSION, ssiap_exam_date=fire_day)
    with app.app.test_request_context("/"):
        _, path = app._generate_aps_convocation_files(training, deepcopy(STUDENT))
    with pymupdf.open(path) as book:
        for subject, day in (("Examen APS", "12/05/2027"), ("Examen SSIAP 1", app.fr_date(fire_day))):
            (caption,) = book[0].search_for(subject)
            (link,) = [l for l in book[0].get_links() if l["from"].intersects(caption)]
            target = int(link["page"]) - int(isinstance(link["page"], str))
            assert book[0].search_for(day) and book[3].search_for(day)
            assert book[target].search_for(day) and book[target].search_for(subject.removeprefix("Examen "))
    assert training["exam_date"] == "2027-05-12"


def test_jury_and_personal_deadline_do_not_disclose_other_document_data():
    session = dict(SESSION, training_type="DIRIGEANT VAE", name="VAE DESP")
    person = dict(
        STUDENT,
        vae_jury_date="2027-06-11",
        documents=[
            {"label": "Justificatif d’activité", "status": "NON CONFORME", "original_name": "prive.pdf"},
            {"label": "Photo", "status": "CONFORME", "required": True},
            {"label": "Autre", "status": "NON DÉPOSÉ", "optional": True},
        ],
    )
    fields = app._build_aps_convocation_context(session, person)
    guide = fields["convocation_organisation"]["guide"]
    assert fields["convocations_examens"][0]["day"] == "11/06/2027"
    assert guide["deadline"] == "2027-03-30" and guide["missing"] == ["Justificatif d’activité"]
    assert "prive.pdf" not in json.dumps(guide) and STUDENT["email"] not in json.dumps(guide)
    done = profile(
        session, person, fields, app._automation_document_config(session), signed=True, complete=True
    )
    assert done["complete"] and done["signed"] and not done["deadline"] and not done["missing"]


def test_unconfirmed_desp_exam_does_not_appear_on_last_day(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    session = {
        "training_type": "DIRIGEANT initial",
        "name": "DESP Paris",
        "date_start": "2027-01-04",
        "date_end": "2027-02-18",
        "dirigeant_remote_start": "2027-01-04",
        "dirigeant_remote_end": "2027-02-05",
        "dirigeant_in_person_start": "2027-02-08",
        "dirigeant_in_person_end": "2027-02-18",
        "exam_date": "",
    }
    with app.app.test_request_context("/"):
        _, path = app._generate_aps_convocation_files(session, deepcopy(STUDENT))
    with pymupdf.open(path) as book:
        assert all(book[p].search_for("Date à confirmer") for p in (0, 2, 4))
        assert not book[3].search_for("Examen DESP")
        assert book[4].search_for("Examen à programmer") and not book[4].search_for("18/02/2027")
        assert not book[4].search_for("08h00")


@pytest.mark.parametrize(
    "course,arrival,end,expected",
    [
        ("aps", "08h00", "", "08h00 – 16h00"),
        ("a3p", "08h00", "", "08h00 – 18h00"),
        ("aps", "09h00", "", "Fin à confirmer"),
        ("aps", "09h00", "15h30", "09h00 – 15h30"),
    ],
)
def test_security_exam_hours(course, arrival, end, expected):
    assert security_hours(course, arrival, end) == expected


def test_retake_keeps_signature_with_the_appointment_and_cma_estimate():
    row = {
        "id": "demo",
        "kind": "VTC pratique",
        "person": STUDENT,
        "exam_date": "2027-02-22",
        "exam_time": "08h30",
        "location": "Selon convocation de la CMA",
        "target_name": "VTC",
        "days": [{"date": "2027-02-19", "start": "09h00", "end": "12h30", "topic": "Préparation"}],
    }
    with pymupdf.open(stream=build_convocation(row), filetype="pdf") as book:
        assert len(book) == 2 and book[0].search_for("Clément VAILLANT")
        for page in book:
            text = " ".join(page.get_text().split())
            estimate = "Date estimée semaine du 22/02/2027"
            assert estimate in text and "22/02/2027" not in text.replace(estimate, "")
            assert "08h30" not in text and "CMA" in text
