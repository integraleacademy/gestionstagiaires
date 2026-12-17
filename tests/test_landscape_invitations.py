"""Check the published stationery through the same generator as the trainee portal."""

from pathlib import Path
from zipfile import ZipFile

import pymupdf
import pytest
from docx import Document
from docxtpl import DocxTemplate

import app
from academy_convocations import family
from academy_convocations.drawing import PALETTES
from academy_convocations.source import PORTAL, Source, puget_model


@pytest.mark.parametrize(
    "name,group",
    [
        ("Dirigeant DESP", "desp"),
        ("DESP VAE", "vae"),
        ("VTC", "vtc"),
        ("APS", "aps"),
        ("AFC APS SSIAP", "aps"),
        ("A3P", "a3p"),
        ("SSIAP 3", "ssiap"),
        ("MAC SST", "sst"),
        ("MAC APS", "mac_aps"),
        ("Habilitation électrique H0B0", "habilitation"),
    ],
)
def test_course_palette(name, group):
    assert family(name) == group


@pytest.mark.parametrize(
    "course,title,group",
    [
        ("DIRIGEANT initial", "DESP Paris", "desp"),
        ("APS", "APS", "aps"),
        ("SST", "Sauveteur secouriste du travail", "sst"),
    ],
)
def test_published_pair_keeps_personal_fields_and_links_the_course_sections(
    tmp_path, monkeypatch, course, title, group
):
    session = dict(
        id="invitation-sample",
        name=title,
        training_type=course,
        date_start="2027-01-04",
        date_end="2027-02-18",
        exam_date="2027-02-19",
        dirigeant_remote_start="2027-01-04",
        dirigeant_remote_end="2027-02-05",
        dirigeant_in_person_start="2027-02-08",
        dirigeant_in_person_end="2027-02-18",
    )
    trainee = dict(
        id="candidate",
        first_name="Alix & Lou",
        last_name="Exemple",
        email="candidate@example.invalid",
        city="Paris",
        zip_code="75002",
    )
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        docx, pdf = app._generate_aps_convocation_files(session, trainee)
        context = app._build_aps_convocation_context(session, trainee)
        path = app._ssiap_document_template(
            session, trainee, "convocation", app._aps_template_path
        )
    template = DocxTemplate(path)
    template.render(context, autoescape=True)
    original = tmp_path / "source.docx"
    template.save(original)
    source = Source(Document(original))

    with pymupdf.open(pdf) as book:
        added_page = 4 if group in {"desp", "sst"} else None
        if group == "sst":
            source.pages.append(puget_model().pages[-2])
        assert len(book) == len(source.pages) + int(added_page is not None) + (2 if group == "sst" else 0)
        links = {link.get("uri") for page in book for link in page.get_links()}
        assert PORTAL in links
        assert len(book.get_toc()) == len(book)
        assert {"mailto:ecole@integraleacademy.com", "tel:+33422470768"} <= links
        for i, page in enumerate(book, 1):
            assert page.rect.width > page.rect.height
            assert any(im[2:4] == (2048, 2048) for im in page.get_images())
            text = "".join(page.get_text().split())
            for field in [*source.header, *source.footer_contact, f"{i}/{len(book)}", *source.legal]:
                if group == "sst" and ("CNAPS" in field or "ADEF" in field):
                    assert "".join(field.split()) not in text
                else:
                    assert "".join(field.split()) in text
            assert "[:AFs]" not in text
            if i > 1:
                assert page.search_for("Retour au parcours")
                assert any(link.get("page") in (0, "1") for link in page.get_links())
        assert book[0].search_for("Vos dates clés")
        sections = [("Convocation", 2), ("Calendrier", 4), ("Mon dossier", 5 if group == "sst" else 6),
                    ("Règles de vie", 6 if group == "sst" else 7)]
        if group != "sst":
            sections.append(("Accès", len(book)))
        else:
            assert not book[0].search_for("Accès")
        for label, destination in sections:
            caption = [box for box in book[0].search_for(label) if box.y0 > 365]
            assert len(caption) == 1
            assert any(link["from"].intersects(caption[0]) and link.get("page") in (destination-1,str(destination))
                       for link in book[0].get_links())
        assert book[1].get_text().count("Alix & Lou EXEMPLE") == 1
        assert book[1].search_for("Nous avons le plaisir de vous informer")
        assert book[1].search_for("04/01/2027") and book[1].search_for("18/02/2027")
        assert book[1].search_for("Clément VAILLANT") and len(book[1].get_images()) >= (2 if group == "sst" else 3)
        assert book[3].search_for("Sous réserve de modifications.") and book[3].search_for("Janvier 2027")
        docs = book[4 if group == "sst" else 5]
        assert docs.search_for("Documents administratifs") and docs.search_for("28/12/2026")
        rules = book[5 if group == "sst" else 6]
        assert rules.search_for("Règles de vie en formation") and rules.search_for("ATTITUDE & RESPECT")
        if group == "sst":
            assert book[2].search_for("Modalités de formation") and book[2].search_for("Calendrier prévisionnel")
            assert not any(page.search_for("Examen final") for page in book)
        else:
            assert book[4].search_for("19/02/2027") and book[4].search_for("Horaires de l’épreuve")
            assert book[4].get_text().count("Alix & Lou EXEMPLE") == 1
        assert "Alix & Lou EXEMPLE" in book[0].get_text()
        fill = book[1].get_drawings()[1]["fill"]
        assert (
            bytes(round(value * 255) for value in fill).hex()
            == PALETTES[group][0][1:].lower()
        )
        if group == "desp":
            assert len(book) == 8
            assert any(link and "google.com/maps/dir/" in link for link in links)
            assert "Poissonnière" in book[-1].get_text()
    word = Document(docx)
    assert word.sections[0].page_width > word.sections[0].page_height
    assert word.element.xpath(".//w:framePr") and word.element.xpath(".//w:hyperlink")
    with ZipFile(Path(docx)) as archive:
        assert (
            len([part for part in archive.namelist() if part.endswith(".odttf")]) == 3
        )


def test_generic_invitation_does_not_start_other_automations():
    course = {"training_type": "SST", "name": "Formation SST"}
    config = app._automation_document_config(course)
    assert config["manual_invitation"] and config["convocation_only"]
    assert not config["enabled"]
    assert not app._convention_triggers_convocation(course)


def test_aps_cover_uses_session_phases_and_both_letters_sign_below_the_director(
    tmp_path, monkeypatch
):
    # The phase dates deliberately differ from those of the January reference.
    session = dict(
        id="sample-september",
        name="APS septembre",
        training_type="APS",
        date_start="2027-09-01",
        date_end="2027-10-05",
        exam_date="2027-10-06",
        aps_remote_start="2027-09-01",
        aps_remote_end="2027-09-13",
        aps_in_person_start="2027-09-15",
        aps_in_person_end="2027-10-05",
        convocation_time="09h15",
        exam_time="08h45",
    )
    trainee = dict(
        id="sample",
        first_name="Camille",
        last_name="Exemple",
        email="test@example.invalid",
    )
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        editable, path = app._generate_aps_convocation_files(session, trainee)
    word = Document(editable)
    assert word.element.xpath('.//w:hyperlink[@w:anchor="Page8"]')
    assert word.element.xpath('.//w:hyperlink[@w:anchor="Page4"]')
    with pymupdf.open(path) as pdf:
        assert len(pdf) == 8
        cover = pdf[0].get_text()
        expected = [
            "Du 1er au 13 septembre 2027",
            "Du 15 septembre au 5 octobre 2027",
            "Le 6 octobre 2027 à 08h45",
            "01/09/2027 à 09h15",
        ]
        assert all(value in cover for value in expected)
        assert "01/09/2027 à 09h15" in pdf[1].get_text()
        assert "06/10/2027 à 08h45" in pdf[4].get_text()
        for value in (
            "Septembre 2027",
            "Octobre 2027",
            "Sous réserve de modifications.",
            "01/09/2027 à 09h15",
            "06/10/2027 à 08h45",
        ):
            assert pdf[3].search_for(value)
        assert any(link.get("page") in (7, "8") for link in pdf[0].get_links())
        for page in (pdf[0], pdf[2]):
            assert any(link.get("page") in (3, "4") for link in page.get_links())
        for page in (pdf[1], pdf[4]):
            (role,) = page.search_for("Directeur général Intégrale Academy")
            seals = [
                pymupdf.Rect(im["bbox"])
                for im in page.get_image_info()
                if (im["width"], im["height"]) in [(283, 158), (469, 159)]
            ]
            assert len(seals) == 2
            for seal in seals:
                assert role.y1 < seal.y0 < seal.y1 < page.rect.height - 60
                assert role.x0 - 1 <= seal.x0 < role.x1
        access = pdf[-1]
        for label in [
            "P1",
            "Parking principal",
            "P2",
            "Parking secondaire",
            "P3",
            "Parking public",
            "P4",
            "aux formateurs",
            "aux PMR",
        ]:
            assert access.search_for(label)
        links = {link.get("uri", "") for link in access.get_links()}
        assert any("54+chemin+du+Carreou" in link for link in links)
        assert any(link.endswith("/parking-puget.svg") for link in links)
        assert not any(
            (im["width"], im["height"]) == (1385, 779) for im in access.get_image_info()
        )
