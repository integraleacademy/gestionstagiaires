from pathlib import Path
import copy
import re

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

import alternance_conventions as conventions
import app


@pytest.mark.parametrize("kind,template", [
    ("APS", "conventionaps.docx"),
    ("A3P", "conventiona3p.docx"),
    ("SSIAP 1", "conventionssiap.docx"),
    ("SSIAP 1", "conventionssiap_parcours.docx"),
    ("SSIAP 1", "conventionssiap_maintien.docx"),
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
    assert "{{s1|signature|160|60}}" in text
    assert not re.search(r"France Travail|Marché AFC|CPF mobilisé|Article 9 bis|tenu de payer|montant_financement_personnel|facturée :", text)
    assert source.read_bytes() == original
    assert app._automation_document_config({"training_type": kind, "name": kind + " (Parcours Alternance)"})["slug"] != "afc"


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
