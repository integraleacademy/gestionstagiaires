import json
from datetime import date
from pathlib import Path

import pymupdf
import pytest
from docx import Document
from academy_convocations.agenda import Agenda, entries
from academy_convocations.aps_calendar import CENTRE, OFF
from academy_convocations.dates import schedule_parts
from academy_convocations.source import Source

import app


@pytest.mark.parametrize("days,expected", [
    (["24", "25", "26"], "Du 24 au 26 février 2027"),
    (["16", "19", "24"], "Les 16, 19 et 24 février 2027"),
])
def test_maintenance_dates_and_hours_fit_the_printed_card(tmp_path, monkeypatch, days, expected):
    session = dict(training_type="SSIAP", name="SSIAP 1", date_start="2027-02-15", date_end="2027-02-26",
                   exam_date="2027-03-01", ssiap_pathways={"remise_a_niveau_dates": ["2027-02-" + d for d in days]})
    candidate = dict(first_name="Camille", last_name="Exemple", email="test@example.invalid", ssiap_pathway="remise_a_niveau")
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        word, pdf = app._generate_aps_convocation_files(session, candidate)
    hours = "08 h 30 – 12 h 30 · 13 h 30 – 16 h 30"
    with pymupdf.open(pdf) as book:
        page = book[1]
        caption, = page.search_for("Dates et horaires")
        card, = [draw["rect"] for draw in page.get_drawings() if draw["fill"]
                 and draw["rect"].width < page.rect.width / 2 and draw["rect"].contains(caption)]
        spans = [span for block in page.get_text("dict", clip=card)["blocks"]
                 for line in block.get("lines", []) for span in line["spans"]]
        date_span, = [s for s in spans if s["text"] == expected]
        time_span, = [s for s in spans if s["text"] == hours]
        assert date_span["size"] >= 15 and time_span["size"] >= 11
        assert caption.y1 <= date_span["bbox"][1] < date_span["bbox"][3] <= time_span["bbox"][1]
        assert card.contains(pymupdf.Rect(time_span["bbox"]))
        assert book[0].search_for(expected) and book[0].search_for(hours)
        assert book[2].search_for(expected) and book[2].search_for(hours)
        assert book[3].search_for(expected)
    editable = Document(word).element.xpath(".//w:t/text()")
    assert expected in editable and hours in editable


def test_two_modules_keep_their_own_dates_and_times(tmp_path, monkeypatch):
    session = dict(training_type="SSIAP", name="SSIAP 1", date_start="2027-02-15", date_end="2027-02-26",
                   exam_date="2027-03-01", ssiap_pathways={"sst_dates": ["2027-02-10", "2027-02-12"],
                                                          "sst_schedule": "09:00-12:00 et 13:15-17:15"})
    candidate = dict(first_name="Camille", last_name="Exemple", email="test@example.invalid", ssiap_pathway="ssiap_sst")
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        _, pdf = app._generate_aps_convocation_files(session, candidate)
    with pymupdf.open(pdf) as book:
        page = book[1]
        first_date, = page.search_for("Du 15 au 26 février 2027")
        first_hours, = page.search_for("08 h 30 – 12 h 30 · 13 h 30 – 16 h 30")
        second_date, = page.search_for("Les 10 et 12 février 2027")
        second_hours, = page.search_for("09 h 00 – 12 h 00 · 13 h 15 – 17 h 15")
        assert first_date.y1 <= first_hours.y0 < first_hours.y1 < second_date.y0
        assert second_date.y1 <= second_hours.y0
        assert page.search_for("Formation SST")[0].y0 == pytest.approx(second_date.y0, abs=3)


def test_schedule_formatting_retains_years_and_custom_instructions():
    assert schedule_parts("31/12/2027\n01/01/2028\nRendez-vous à 9 h à l’accueil") == (
        "Du 31 décembre 2027 au 1er janvier 2028", "Rendez-vous à 9 h à l’accueil")
    assert schedule_parts("31/02/2027\nEn attente de confirmation") == (
        "31/02/2027", "En attente de confirmation")


def test_maintenance_dates_and_optional_jury():
    data = {
        "maintien_ssiap": True,
        "parcours_label": "Recyclage SSIAP 1",
        "dates_parcours": "05/04/2027, 08/04/2027",
    }
    agenda = Agenda(entries({}, {}, data, "ssiap"))
    assert agenda.color(date(2027, 4, 5)) == CENTRE
    assert agenda.color(date(2027, 4, 6)) == OFF
    assert agenda.color(date(2027, 4, 8)) == CENTRE
    vae = entries(
        {},
        {},
        {"date_debut_formation": "05/04/2027", "date_fin_formation": "06/05/2027"},
        "vae",
    )
    assert [r["kind"] for r in vae] == ["period"]


def test_vtc_two_formulas_and_individual_exam():
    training = {
        "date_examen_theorique": "2027-01-26",
        "practice_training_date": "2027-02-15",
        "exam_practice_date": "2027-02-22",
    }
    context = {
        "date_formation_pratique": "16/02/2027",
        "heure_formation_pratique": "09h00",
        "heure_fin_formation_pratique": "12h00",
        "mention_groupe_pratique": "Groupe 2",
    }
    full = entries(training, {}, context, "vtc")
    assert {day for row in full for day in row["days"]} == {
        "2027-01-26",
        "2027-02-16",
    }
    practice = entries(
        training,
        {"vtc_offer": "practice", "vtc_practice_exam_date": "2027-02-23"},
        context,
        "vtc",
    )
    agenda = Agenda(practice)
    assert agenda.color(date(2027, 1, 26)) == OFF
    assert agenda.color(date(2027, 2, 16)) == CENTRE
    assert agenda.color(date(2027, 2, 22)) == OFF
    assert agenda.color(date(2027, 2, 23)) == OFF


@pytest.mark.parametrize(
    "filename",
    sorted((Path(app.app.root_path) / "templates_word").glob("convocation*.docx")),
)
def test_model_certification_and_signer(filename):
    source = Source(Document(filename))
    assert "faire valider les acquis de l’expérience (VAE)" in source.legal[-1]
    assert any(
        b.pictures
        for section in source.blocks
        for b in section
        if any("Directeur général" in line for line in b.text)
    )


def test_vae_calendar_and_signature_below_name_are_present_in_word_and_pdf(
    tmp_path, monkeypatch
):
    training = dict(
        id="session",
        name="Accompagnement VAE",
        training_type="DIRIGEANT VAE",
        date_start="2027-05-03",
        date_end="2027-06-18",
        training_location="34 rue Poissonnière, 75002 Paris",
    )
    student = dict(
        id="demo",
        first_name="Camille",
        last_name="Exemple",
        email="exemple@example.invalid",
    )
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        doc, pdf = app._generate_aps_convocation_files(training, student)
    word = Document(doc)
    assert word.element.xpath('.//w:hyperlink[@w:anchor="Page4"]')
    with pymupdf.open(pdf) as book:
        assert (
            len(book) == 6
            and book[3].search_for("Mai 2027")
            and book[3].search_for("Juin 2027")
        )
        assert book[5].search_for("LORS DE VOTRE VENUE AU CENTRE")
        assert book[5].search_for("ATTITUDE & RESPECT")
        assert book[2].search_for("Modalités de formation") and book[4].search_for("7 jours")
        assert all(page.search_for("(VAE)") for page in book)
        role = book[1].search_for("Directeur général Intégrale Academy")[0]
        pen = next(
            i
            for i in book[1].get_image_info()
            if (i["width"], i["height"]) == (283, 158)
        )
        bbox = pymupdf.Rect(pen["bbox"])
        assert (
            75 <= bbox.width <= 82 and bbox.y0 > role.y1 and abs(bbox.x0 - role.x0) < 2
        )
        assert not book[3].search_for("Jury VAE")


def test_complete_vtc_booklet_shows_only_estimated_week_and_one_page_loan(tmp_path, monkeypatch):
    session = dict(training_type="VTC", name="VTC", date_start="2027-01-04", date_end="2027-02-22",
                   remote_start="2027-01-04", remote_end="2027-01-25", practice_training_date="2027-02-19",
                   exam_theory_date="2027-01-26", exam_practice_date="2027-02-22", exam_date="2027-02-22")
    student = dict(id="sample", first_name="Camille", last_name="Exemple", email="test@example.invalid")
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        word, path = app._generate_aps_convocation_files(session, student)
    editable = " ".join(Document(word).element.body.xpath(".//w:t/text()"))
    estimate = "Date estimée semaine du 22/02/2027"
    assert editable.count(estimate) == 3
    assert "22/02/2027" not in editable.replace(estimate, "") and "2027-02-22" not in editable
    with pymupdf.open(path) as book:
        cover = " ".join(book[0].get_text().split())
        for label in ("Votre parcours VTC", "Formation à distance", "Examen théorique VTC",
                      "26/01/2027", "Formation pratique VTC", "19/02/2027", "Examen pratique VTC", estimate):
            assert label in cover
            cover = cover.split(label, 1)[1]
        pages = [" ".join(page.get_text().split()) for page in book]
        assert all("22/02/2027" not in text.replace(estimate, "") and "2027-02-22" not in text for text in pages)
        assert [i for i, page in enumerate(pages, 1) if estimate in page] == [1, 3, 4]
        assert len(book) == len(book.get_toc()) == 8
        assert "CNAPS" not in " ".join(pages) and "ADEF" not in " ".join(pages)
        assert all("VTC-2021-001" in page and "Qualiopi" in page for page in pages)
        assert pages[1].count("Camille EXEMPLE") == 1
        assert "Examen blanc" in pages[1] and "Répondre à ma convocation" in pages[1]
        assert not any("presence-vtc" in link.get("uri", "") for page in book for link in page.get_links())
        assert {"https://integraleconnect.com/espacestagiaire", "https://www.exament3p.fr/"} <= {
            link.get("uri") for link in book[5].get_links()
        }
        for number in (1, 3, 4):
            assert "CMA" in pages[number - 1] and estimate in pages[number - 1]
        assert "Chambre de métiers et de l’artisanat" in pages[3]
        loan = book[4]
        assert "Attestation de prêt de véhicule" in pages[4]
        assert "Document à imprimer et à présenter aux examinateurs" in pages[4]
        assert "EXEMPLE" in pages[4] and "Assurance" in pages[4]
        assert abs(loan.search_for("ES-511-GF")[0].y0 - loan.search_for("SKODA")[0].y0) < 3
        assert len(loan.get_image_info()) >= 4  # logo, illustration, signature and seal


@pytest.mark.parametrize("individual, expected", [
    ("2027-03-15", "Date estimée semaine du 15/03/2027"), ("", "Date à confirmer par la CMA"),
])
def test_practice_only_estimate_is_separate_from_booked_lesson_and_theory(individual, expected):
    session = dict(training_type="VTC", name="VTC", date_start="2027-01-04", date_end="2027-02-17",
                   practice_training_date="2027-02-17",
                   exam_theory_date="2027-01-26", exam_date="2027-01-26")
    student = dict(id="sample", first_name="Camille", last_name="Exemple", email="test@example.invalid",
                   vtc_offer="practice", vtc_practice_exam_date=individual)
    context = app._build_aps_convocation_context(session, student)
    assert context["date_examen_pratique"] == expected
    assert {d for event in json.loads(context["calendrier_session"]) for d in event["days"]} == {"2027-02-17"}
    letter, = context["convocations_examens"]
    assert letter["day"] == letter["time"] == ""
    assert letter["estimate"] == ("semaine du 15/03/2027" if individual else "")


@pytest.mark.parametrize("offer,result", [("practice", ""), ("full", "admissible")])
def test_vtc_personalised_training_and_exam_reminders(tmp_path, monkeypatch, offer, result):
    session = dict(training_type="CHAUFFEUR VTC", name="VTC", date_start="2026-10-25", date_end="2027-02-19",
                   remote_start="2027-01-04", remote_end="2027-01-25", exam_theory_date="2027-01-26",
                   practice_training_date="2027-02-19", exam_practice_date="2027-02-22")
    student = dict(id="sample", first_name="Camille", last_name="Exemple", email="test@example.invalid",
                   vtc_offer=offer, vtc_theory_result=result, vtc_real_training_dates="04/01/2027 au 19/02/2027",
                   convention_legacy_signed=True, vtc_practice_exam_date="2027-03-16",
                   documents=[dict(key="cnaps_doc", label="CNAPS", status="NON CONFORME"),
                              dict(key="photo", label="Photo officielle", status="NON DÉPOSÉ"),
                              dict(key="id", label="Pièce d’identité recto verso", status="NON CONFORME")])
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        _, path = app._generate_aps_convocation_files(session, student)
    with pymupdf.open(path) as book:
        pages = [" ".join(page.get_text().split()) for page in book]
        assert len(pages) == 8
        assert ("Examen théorique validé" in pages[0]) == (offer == "full")
        assert ("théorique" in " ".join(pages)) == (offer == "full")
        assert "26/01/2027" not in " ".join(pages) and "Formation à distance" not in pages[0]
        assert "19/02/2027" in pages[0] and "Date estimée semaine du 15/03/2027" in pages[3]
        assert all("16/03/2027" not in page and "22/02/2027" not in page for page in pages)
        due = "12 février 2027" if offer == "practice" else "28 décembre 2026"
        assert "Convention de formation signée" in pages[5] and due in pages[5]
        assert "Pièce d’identité recto verso" in pages[5]
        assert "Photo officielle" not in pages[5] and "CNAPS" not in pages[5]


def test_vtc_no_dates_no_fictitious_slot_and_correct_links(tmp_path, monkeypatch):
    session = dict(training_type="VTC", name="VTC", date_start="2027-01-04", date_end="2027-02-19")
    student = dict(id="sample", first_name="Camille", last_name="Exemple", email="test@example.invalid",
                   vtc_offer="practice", force_dossier_complete=True)
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        _, path = app._generate_aps_convocation_files(session, student)
    with pymupdf.open(path) as book:
        pages = [" ".join(page.get_text().split()) for page in book]
        assert len(pages) == 7
        assert "Date à confirmer par la CMA" in pages[0] and "08h30" not in pages[1]
        assert "Calendrier" not in pages[0] and "Voir page 4" in pages[0] and "Voir page 7" in pages[0]
        assert "Attestation de prêt de véhicule" in pages[3]
        assert "Dossier complet auprès du centre" in pages[4] and "Date limite" not in pages[4]
        assert "Répondre à ma convocation" not in pages[1]


def test_vtc_response_status_and_result_are_bound_to_booked_class():
    from vtc_presence import INVITATION, RESPONSE, prepare
    session = dict(id="course", training_type="VTC", name="VTC", date_start="2027-01-04", date_end="2027-02-19", practice_training_date="2027-02-19")
    student = dict(id="sample", first_name="Camille", last_name="Exemple", email="test@example.invalid",
                   vtc_theory_status_manual="failed", vtc_theory_exam_sent_at="2027-01-30")
    _, invite = prepare("https://example.invalid", session, student, app._vtc_practice_appointment(session, student))
    student[INVITATION] = invite
    for choice in ("present", "absent"):
        student[RESPONSE] = dict(id=invite["id"], choice=choice, at="2027-01-30")
        details = app._build_aps_convocation_context(session, student)["convocation_organisation"]["vtc"]
        assert details["presence"] == choice and not details["passed"]
        assert invite["hashes"][0] not in json.dumps(details)
    session["practice_training_date"] = "2027-02-20"
    details = app._build_aps_convocation_context(session, student)["convocation_organisation"]["vtc"]
    assert not details["presence"]
