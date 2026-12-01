import copy
from pathlib import Path

import pymupdf
import pytest
from docx import Document

import app


CANDIDATE = dict(id="sample", first_name="Camille", last_name="Exemple", email="camille@example.test",
                 training_price="3900", cpf_amount="3500", personal_amount="400")
SESSION = dict(date_start="2027-04-19", date_end="2027-06-02", exam_date="2027-06-03",
               crm_center="Puget-sur-Argens")


@pytest.mark.parametrize("kind,name,settings,hours,qualification", [
    ("SSIAP 3", "Avril", {}, "216", "Chef de service"),
    ("SSIAP", "SSIAP-3 avril", {"ssiap_pathways": {"ssiap_hours": "70"}}, "216", "Chef de service"),
    ("SSIAP 2", "Avril", {}, "70", "Chef d’équipe"),
])
def test_contract_includes_the_right_syllabus_and_financing(tmp_path, kind, name, settings, hours, qualification):
    session = dict(SESSION, training_type=kind, name=name, **settings)
    source = app._ssiap_document_template(session, CANDIDATE, "convention", app._aps_convention_template_path)
    destination = tmp_path / Path(source).name
    destination.write_bytes(Path(source).read_bytes())
    values = app._aps_convention_replacements(session, CANDIDATE)
    app._replace_docx_xml_placeholders(str(destination), values)
    body = " ".join(Document(destination).element.body.xpath(".//w:t/text()"))
    assert qualification in body and f"{hours} heures" in body
    assert "03/06/2027" in body and "SSIAP 1" not in body
    assert ("notice technique" if hours == "216" else "séquence pédagogique") in body
    assert values["montant_formation"] == "3900" and values["montant_cpf"] == "3500"
    assert values["montant_financement_personnel"] == "400"
    assert app._assert_aps_convention_has_no_business_placeholders(str(destination))[1]


@pytest.mark.parametrize("course,details,expected", [
    ("APS", {}, [("APS", "03/06/2027")]),
    ("SSIAP 1", {}, [("SSIAP 1", "03/06/2027")]),
    ("SSIAP 2", {}, [("SSIAP 2", "03/06/2027")]),
    ("SSIAP 3", {"ssiap_exam_date": "2027-06-04"}, [("SSIAP 3", "04/06/2027")]),
    ("APS + SSIAP 1", {"ssiap_exam_date": "2027-06-09"}, [("APS", "03/06/2027"), ("SSIAP 1", "09/06/2027")]),
    ("AFC APS + SSIAP 1", {"afc_enabled": True, "ssiap_exam_date": "2027-06-09"},
     [("APS", "03/06/2027"), ("SSIAP 1", "09/06/2027")]),
    ("Recyclage SSIAP 1", {}, []),
])
def test_each_exam_has_its_own_personal_letter(tmp_path, monkeypatch, course, details, expected):
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    session = dict(SESSION, training_type=course, name=course, **details)
    with app.app.test_request_context("/"):
        editable, pdf = app._generate_aps_convocation_files(session, copy.deepcopy(CANDIDATE))
    with pymupdf.open(pdf) as book:
        pages = [" ".join(p.get_text().split()) for p in book]
    letters = [page for page in pages if "convocation officielle à l’examen" in page.lower()]
    assert sum("documents administratifs" in page.casefold() and "7 jours" in page for page in pages) == 1
    assert len(letters) == len(expected)
    for letter, (exam, date) in zip(letters, expected):
        assert "Nous avons le plaisir de vous convoquer à l’examen final de votre formation" in letter
        assert "Nous restons à votre disposition pour tout renseignement complémentaire" in letter
        assert exam in letter and date in letter and "Camille EXEMPLE" in letter
        assert all(other not in letter for _, other in expected if other != date)
    assert len(Document(editable).element.xpath(".//w:framePr")) > 0


def test_unknown_exam_details_and_cma_are_never_guessed():
    session = dict(SESSION, training_type="SSIAP 3", name="SSIAP 3", exam_date="")
    letter, = app._build_aps_convocation_context(session, CANDIDATE)["convocations_examens"]
    assert not letter["day"] and not letter["time"]
    session.update(training_type="VTC", name="VTC", exam_theory_date="2027-05-19")
    rows = app._build_aps_convocation_context(session, {**CANDIDATE, "vtc_offer": "practice"})["convocations_examens"]
    assert len(rows) == 1 and rows[0]["kind"] == "cma" and not rows[0]["day"]


def test_ssiap3_cover_and_letters_match_the_aps_layout(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    layouts = []
    with app.app.test_request_context("/"):
        for course in ("APS", "SSIAP 3"):
            session = dict(SESSION, training_type=course, name=course)
            _, pdf = app._generate_aps_convocation_files(session, copy.deepcopy(CANDIDATE))
            with pymupdf.open(pdf) as book:
                if course == "SSIAP 3":
                    assert "Chef de service de sécurité incendie" in " ".join(book[0].get_text().split())
                    assert book[2].search_for("Modalités de formation") and book[2].search_for("Phénomènes du feu")
                    assert book[3].search_for("Calendrier mensuel")
                    assert "formation Chef de service de sécurité incendie et d’assistance à personnes (SSIAP 3)" in " ".join(book[4].get_text().split())
                    assert book[5].search_for("Diplôme de niveau 4") and book[5].search_for("contrat de travail")
                    assert any(link.get("uri") == "https://integraleconnect.com/espacestagiaire" for link in book[5].get_links())
                cards = []
                for page in book:
                    text = " ".join(page.get_text().lower().split())
                    if "convocation officielle" not in text:
                        continue
                    boxes = [tuple(round(x) for x in drawing["rect"])
                             for drawing in page.get_drawings()
                             if drawing["fill"] and 285 < drawing["rect"].width < 300
                             and 50 < drawing["rect"].height < 75]
                    assert len(boxes) == 4
                    cards.append(boxes)
                assert len(cards) == 2
                layouts.append(cards)
    assert layouts[0] == layouts[1]


@pytest.mark.parametrize("start,end,exam", [
    ("2027-02-15", "2027-02-26", "2027-03-01"), ("2027-05-24", "2027-06-04", "2027-06-07"),
    ("2027-09-13", "2027-09-24", "2027-09-27"), ("2027-11-08", "2027-11-22", "2027-11-23"),
])
def test_one_initial_ssiap1_model_uses_the_selected_session(tmp_path, monkeypatch, start, end, exam):
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    training = dict(SESSION, name="SSIAP", training_type="SSIAP", date_start=start, date_end=end,
                    ssiap_exam_date=exam, ssiap_exam={"config":{"time":"09h15"}})
    with app.app.test_request_context("/"):
        configured = dict(training, ssiap_pathways={"sst_dates":["2027-02-11","2027-02-12"]})
        for session in (training, configured):
            assert app._ssiap_document_template(session, CANDIDATE, "convocation", app._aps_template_path).endswith("convocationssiap_parcours.docx")
            _, pdf = app._generate_aps_convocation_files(session, copy.deepcopy(CANDIDATE))
            with pymupdf.open(pdf) as book:
                text = " ".join(" ".join(page.get_text().split()) for page in book)
                assert "SSIAP seul" not in text and "11/02/2027" not in text
                for day in (start, end, exam):
                    assert app.fr_date(day) in book[0].get_text()
                assert app.fr_date(exam) + " à 09h15" in " ".join(book[4].get_text().split())


@pytest.mark.parametrize("level", [1, 3])
def test_exam_letter_uses_the_confirmed_venue_arrival_and_test_hours(tmp_path, monkeypatch, level):
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    training = dict(SESSION, name=f"SSIAP {level}", training_type=f"SSIAP {level}", ssiap_exam_date="2027-06-02",
                    ssiap_exam={"config":{"date":"2027-06-04", "time":"09:00", "end_time":"16:45",
                                          "arrival_time":"08:45", "location":"Centre d’examen", "address":"12 rue de Paris"}})
    with app.app.test_request_context("/"):
        _, path = app._generate_aps_convocation_files(training, copy.deepcopy(CANDIDATE))
    with pymupdf.open(path) as book:
        exam = " ".join(book[4].get_text().split())
        for field in ("04/06/2027", "08:45", "09:00", "16:45", "12 rue de Paris"):
            assert field in exam
        assert "03/06/2027" not in exam and "02/06/2027" not in exam
        assert book[0].search_for("04/06/2027")
