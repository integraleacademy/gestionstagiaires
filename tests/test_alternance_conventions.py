from pathlib import Path
import copy
import re

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

import alternance_conventions as conventions
import app
from convention_design import style_document


@pytest.mark.parametrize("kind,template", [
    ("APS", "conventionaps.docx"),
    ("A3P", "conventiona3p.docx"),
    ("SSIAP 1", "conventionssiap.docx"),
    ("SSIAP 1", "conventionssiap_parcours.docx"),
    ("SSIAP 1", "conventionssiap_maintien.docx"),
    ("SSIAP 3", "conventionssiap_encadrement.docx"),
])
def test_alternance_agreement_keeps_course_and_signature_without_personal_fees(tmp_path, kind, template):
    source = Path(app.app.root_path) / "templates_word" / template
    original = source.read_bytes()
    target = tmp_path / template
    target.write_bytes(original)
    conventions.adapt(target)
    doc = Document(target)
    text = "\n".join(Paragraph(n, doc).text for n in doc.element.body.iter(qn("w:p")))
    assert "Convention de formation professionnelle" in text
    assert "Parcours sécurité en alternance" in text
    assert "0 €" in text
    assert "Aucun frais pédagogique n’est dû par le stagiaire" in text
    assert "Article 11" in text
    assert "RÈGLEMENT INTÉRIEUR" in text
    assert text.count("{{s1|signature|160|60}}") == 2  # Convention and règlement intérieur.
    assert not re.search(r"France Travail|Marché AFC|CPF mobilisé|Article 9 bis|tenu de payer|montant_financement_personnel|facturée :", text)
    assert "Et le stagiaire : {{ nom_complet }}, {{ adresse }}, {{ code_postal }} {{ ville }}" in text
    original_doc = Document(source)
    course_headings = [p.text for p in original_doc.paragraphs if p.text.startswith(("Article 4 bis", "Article 4 ter", "Article 10 -"))]
    assert all(heading in text for heading in course_headings)
    assert source.read_bytes() == original
    assert app._automation_document_config({"training_type": kind, "name": kind + " (Parcours Alternance)"})["slug"] != "afc"


def _funding_tables(document):
    body = document.element.body
    start = next(p._p for p in document.paragraphs if p.text.startswith("Article 8 - Dispositions financières"))
    end = next(p._p for p in document.paragraphs if p.text.startswith("Article 9 - Interruption"))
    return [Table(node, document) for node in list(body)[body.index(start):body.index(end)] if node.tag == qn("w:tbl")]


def test_funding_panels_match_the_afc_agreement(tmp_path):
    models = Path(app.app.root_path) / "templates_word"
    reference = models / "conventionafc.docx"
    original = reference.read_bytes()
    target = tmp_path / "convention.docx"
    target.write_bytes((models / "conventionaps.docx").read_bytes())
    conventions.adapt(target)
    afc = _funding_tables(Document(reference))
    alternance = _funding_tables(Document(target))
    assert [(len(t.rows), len(t.columns)) for t in alternance] == [(len(t.rows), len(t.columns)) for t in afc]
    summary, explanation, coverage, commitment = alternance
    assert [c.text.splitlines()[0] for c in summary.rows[0].cells] == [c.text.splitlines()[0] for c in afc[0].rows[0].cells]
    assert [c.text.splitlines()[1] for c in summary.rows[0].cells] == ["OPCO de l’employeur", "Contrat d’apprentissage", "0 €"]
    assert "Aucun frais pédagogique n’est dû par le stagiaire" in explanation.cell(0, 0).text
    assert [row.cells[0].text for row in coverage.rows] == [row.cells[0].text for row in afc[2].rows]
    assert [row.cells[1].text for row in coverage.rows] == ["OPCO de l’employeur", "Non mobilisé", "0 €"]
    assert commitment.cell(0, 0).text == afc[3].cell(0, 0).text
    for path in (reference, target):
        styled = style_document(Document(path))
        assert any(p.text.startswith("La formation est prise en charge ") for p in styled.paragraphs)
        assert any(t.cell(0, 0).text.startswith("Engagement du stagiaire") for t in styled.tables)
        interruption = next(p for p in styled.paragraphs if p.text.startswith("Article 9 - Interruption de stage"))
        assert interruption.paragraph_format.page_break_before
    assert reference.read_bytes() == original


@pytest.mark.parametrize("kind", ["APS", "A3P", "SSIAP 1"])
def test_zero_personal_context_and_unchanged_ledger(kind):
    session = {"training_type": kind, "name": kind + " (Parcours Alternance)", "date_start": "2027-01-08", "date_end": "2027-02-11"}
    trainee = {"first_name": "Camille", "last_name": "Test", "training_price": "1700", "cpf_amount": "700", "personal_amount": "1000", "other_amount": "800"}
    original = copy.deepcopy(trainee)
    assert app._is_alternance_convention(session)
    values = app._aps_convention_replacements(session, trainee)
    assert values["montant_financement_personnel_eur"] == "0 €"
    assert values["montant_cpf_eur"] == "0 €"
    assert values["date_debut_formation"] == "08/01/2027"
    app._apply_convention_financing_payload(trainee, {"personal_amount": "9999"}, session)
    assert trainee == original
    assert not app._is_alternance_convention({**session, "name": kind + " JANVIER 2027"})
    assert not app._is_alternance_convention({**session, "afc_enabled": True})


def test_scope_and_legacy_keys():
    assert conventions.enabled({"nom": "APS JANVIER 2027 (Parcours Alternance)", "type_formation": "APS"})
    assert conventions.enabled({"name": "A3P - Parcours sécurité en alternance"})
    assert not conventions.enabled({"name": "AFC APS + SSIAP"})
    assert not conventions.enabled({"name": "BTS MOS - Parcours alternance"})
