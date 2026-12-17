"""Shared practical pages in the actual trainee PDFs and their editable counterparts."""

import re
from collections import Counter
from pathlib import Path

import pymupdf
import pytest
from docx import Document
from docxtpl import DocxTemplate

import app
from academy_convocations.source import Source


def words(text):
    return Counter(re.findall(r"[^\W_]+", text.casefold()))


def body_text(page):
    return page.get_text(clip=pymupdf.Rect(210, 0, 820, 534))


@pytest.mark.parametrize(
    "course,name",
    [
        ("A3P", "A3P"),
        ("DIRIGEANT initial", "DESP Paris"),
        ("SSIAP 1", "SSIAP 1"),
        ("MAC APS", "MAC APS"),
        ("DIRIGEANT VAE", "VAE"),
    ],
)
def test_all_training_rules_follow_aps_geometry_and_keep_local_wording(
    tmp_path, monkeypatch, course, name
):
    session = {
        "id": "reference",
        "training_type": course,
        "name": name,
        "date_start": "2027-03-08",
        "date_end": "2027-05-06",
        "exam_date": "2027-05-07",
        "practice_training_date": "2027-04-05",
    }
    student = {
        "id": "reference-trainee",
        "first_name": "Claire",
        "last_name": "Exemple",
        "email": "specimen@example.invalid",
    }
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        docx, pdf = app._generate_aps_convocation_files(session, student)
        context = app._build_aps_convocation_context(session, student)
        path = app._ssiap_document_template(
            session, student, "convocation", app._aps_template_path
        )
    template = DocxTemplate(path)
    template.render(context, autoescape=True)
    raw = tmp_path / "original.docx"
    template.save(raw)
    model = Source(Document(raw))
    target = "Règles de vie en formation"
    original_rules = next(
        (r for r in model.pages if r[1].casefold() == target.casefold()), None
    )
    if original_rules is None:
        original_rules = Source(
            Document(Path(app.app.root_path) / "templates_word/convocationaps.docx")
        ).pages[-2]

    with pymupdf.open(pdf) as book:
        (rules,) = [p for p in book if p.search_for("ATTITUDE & RESPECT")]
        labels = [
            "ATTITUDE & RESPECT",
            "TENUE ADAPTÉE EN COURS",
            "LOCAUX & MATÉRIEL",
            "Règles complémentaires",
        ]
        boxes = [rules.search_for(label)[0] for label in labels]
        for rect, (x, y) in zip(
            boxes, [(245, 104), (557.5, 104), (245, 244), (557.5, 244)]
        ):
            assert rect.x0 == pytest.approx(x, abs=0.5) and rect.y0 == pytest.approx(
                y, abs=0.5
            )
        expected = " ".join(original_rules[2:]).replace(
            "Se présenter avec une tenue correcte et adaptée à la formation", "Se présenter en formation avec une tenue adaptée"
        )
        expected = re.sub(r"\b(le|au|du) centre\b(?! de formation)", r"\1 centre de formation", expected)
        assert words(body_text(rules)) == words(expected)
        assert all(
            "Les journées de présence figurent" not in p.get_text() for p in book
        )
        if course == "A3P":
            for original_page, heading in zip(
                model.pages[5:9],
                [
                    "Hébergement sur place",
                    "Règles à respecter",
                    "Services sur place & à proximité",
                    "À prévoir pour votre formation",
                ],
            ):
                page_no = next(n for _, title, n in book.get_toc() if title == heading)
                assert words(body_text(book[page_no - 1])) == words(
                    " ".join(original_page[2:]).replace("personnes étrangères à la formation", "personnes extérieures au groupe")
                )
        else:
            assert not any(p.search_for("dortoir collectif") for p in book)
    editable = " ".join(Document(docx).element.xpath(".//w:t/text()"))
    assert "Les journées de présence figurent" not in editable
    assert all(label in editable for label in labels)


def test_vtc_full_training_rules_and_preparation_are_easy_to_find(tmp_path, monkeypatch):
    session = dict(training_type="VTC", name="VTC", date_start="2027-03-08", date_end="2027-05-06", practice_training_date="2027-04-05")
    student = dict(id="specimen", first_name="Claire", last_name="Exemple", email="test@example.invalid")
    monkeypatch.setattr(app, "APS_CONVOCATION_DIR", str(tmp_path))
    with app.app.test_request_context("/"):
        docx, pdf = app._generate_aps_convocation_files(session, student)
    with pymupdf.open(pdf) as book:
        assert len(book) == 8
        assert book.get_toc()[-2][1:] == ["Règles de vie en formation", 7]
        links = [link for link in book[0].get_links() if book[0].search_for("Règles de vie")[0].intersects(link["from"])]
        assert len(links) == 1
        assert int(links[0]["page"]) == (7 if isinstance(links[0]["page"], str) else 6)
        invitation = " ".join(body_text(book[1]).split())
        rules = " ".join(body_text(book[-2]).split())
        assert "à la formation" not in " ".join(" ".join(page.get_text().split()) for page in book).casefold()
        assert all(label in body_text(book[-1]) for label in ("P1", "P2", "P3", "P4"))
    editable = " ".join(Document(docx).element.xpath(".//w:t/text()"))
    for label in ("permis de conduire", "pièce d’identité", "présence en formation", "Nous avons le plaisir de vous informer"):
        assert label in invitation and label in editable
    for label in ("ATTITUDE & RESPECT", "TENUE ADAPTÉE EN COURS", "LOCAUX & MATÉRIEL", "Règles complémentaires",
                  "chaussures fermées", "téléphone", "véhicule", "rappel à l’ordre", "exclusion temporaire ou définitive"):
        assert label in rules and label in editable
    assert "à la formation" not in editable.casefold() and "dortoir collectif" not in editable
