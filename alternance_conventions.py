"""Trainee agreements for the security work-study pathway.

Keep each course's educational model, dates, annexes and signature area. Only
the new copy is adapted; AFC and ordinary individual agreements are untouched.
"""
from copy import deepcopy
import re
import unicodedata

from docx import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph


def enabled(session):
    session = session or {}
    name = str(session.get("name") or session.get("nom") or "")
    kind = str(session.get("training_type") or session.get("type_formation") or "")
    text = unicodedata.normalize("NFKD", name + " " + kind).encode("ascii", "ignore").decode().lower()
    return bool(re.search(r"\bparcours\s+(?:securite\s+)?(?:en\s+)?alternance\b", text)
                and re.search(r"\b(?:aps|a3p|ssiap)\b|\bssiap[123]\b", text)
                and not re.search(r"\b(?:afc|vae|mac)\b", text))


def zero_contribution():
    # Keep the actual course price and third-party financing in the ledger.
    return {
        "montant_cpf": "0", "montant_cpf_eur": "0 €",
        "montant_financement_personnel": "0", "montant_financement_personnel_eur": "0 €",
        "montant_personnel": "0", "montant_personnel_eur": "0 €",
        "montant_ttc": "0 €",
    }


def _write(paragraph, text):
    first = next((r for r in paragraph.runs if r.text.strip()), None)
    for run in paragraph.runs:
        run.text = ""
    (first if first is not None else paragraph.add_run()).text = text


def _article(doc, number):
    found = []
    for paragraph in doc.paragraphs:
        title = paragraph.text.strip()
        if title.startswith("Signature du contrat de formation"):
            break  # The attached règlement intérieur restarts the article numbering.
        if re.match(rf"^Article\s+{number}\s*[-–—]", title, re.I):
            found.append(paragraph)
    if len(found) != 1:
        raise ValueError(f"Modèle alternance : article {number} introuvable ou ambigu.")
    return found[0]


def adapt(path):
    doc = Document(path)
    body = doc.element.body
    article7, article8, article10 = (_article(doc, n) for n in (7, 8, 10))
    start, middle, end = (body.index(p._p) for p in (article7, article8, article10))
    if not start < middle < end:
        raise ValueError("Modèle alternance : structure financière inattendue.")
    # Replace the entire paid-contract block, including its tables, the
    # embedded Article 9 heading in APS, and the CPF cancellation appendix.
    prototype = next((p for p in doc.paragraphs
                      if start < body.index(p._p) < middle and p.text.strip()), None)
    if prototype is None:
        raise ValueError("Modèle alternance : paragraphe de référence manquant.")
    for node in list(body)[start:end]:
        body.remove(node)

    def add(source, value, heading=False):
        node = deepcopy(source._p)
        article10._p.addprevious(node)
        p = Paragraph(node, doc)
        _write(p, value)
        p.paragraph_format.page_break_before = False
        p.paragraph_format.keep_with_next = heading
        return p

    add(article7, "Article 7 - Admission et renoncement", True)
    add(prototype, "L’entrée en formation est organisée dans le cadre du parcours sécurité en alternance. En cas de renoncement, le stagiaire en informe sans délai Intégrale Academy afin d’examiner les suites de son parcours.")
    add(article8, "Article 8 - Dispositions financières", True)
    table = doc.add_table(rows=2, cols=2)
    for row, values in zip(table.rows, (("DISPOSITIF", "RESTE À CHARGE STAGIAIRE"),
                                       ("Parcours sécurité en alternance", "0 €"))):
        for cell, value in zip(row.cells, values):
            cell.text = value
    article10._p.addprevious(table._tbl)
    add(prototype, "La formation est prise en charge dans le cadre du parcours sécurité en alternance. Aucun frais pédagogique n’est dû par le stagiaire. Aucun montant n’est prélevé sur son compte personnel de formation au titre de cette convention.")
    add(prototype, "Les conditions de financement et de règlement relèvent des accords conclus entre les organismes concernés. Une modification ou un refus de prise en charge ne crée pas de dette de frais pédagogiques à la charge du stagiaire. Aucun acompte, échéancier ou paiement de frais pédagogiques n’est demandé.")
    add(prototype, "Le stagiaire s’engage à suivre les enseignements, respecter le planning et le règlement intérieur, signer les émargements et participer aux évaluations prévues.")
    add(article8, "Article 9 - Interruption de stage", True)
    add(prototype, "En cas d’absence, d’interruption, d’abandon ou de force majeure, le stagiaire prévient sans délai Intégrale Academy. Les possibilités de poursuite, de report ou d’interruption sont examinées avec les organismes concernés. Aucune pénalité ni facturation de frais pédagogiques n’est due par le stagiaire.")
    add(prototype, "En cas d’annulation ou d’interruption du fait de l’organisme de formation, le stagiaire est informé des suites proposées. Lorsque l’autorisation préalable CNAPS est nécessaire et n’a pas été obtenue avant l’entrée en formation, les possibilités de report ou d’annulation sont examinées avec le stagiaire.")

    # Remove financial liability also found in the pedagogical completion
    # clauses and fixed re-examination fees, outside Articles 7–9.
    for node in list(body.iter(qn("w:p"))):
        p = Paragraph(node, doc)
        value = p.text.strip()
        if value == "Contrat de formation professionnelle":
            _write(p, "Convention de formation professionnelle")
        elif re.search(r"(?i)articles?\s+L\.?\s*6353[-– ]", value) and value.startswith("("):
            _write(p, "Parcours sécurité en alternance")
        elif value.startswith(("En conséquence, les dispositions financières prévues", "Lorsque le défaut d’assiduité")):
            _write(p, "Les conséquences d’un défaut d’assiduité sont examinées dans le cadre du parcours, sans frais pédagogiques à la charge du stagiaire.")
        elif re.match(r"^(La représentation à l.examen|La journée de rattrapage).*factur", value, re.I):
            _write(p, "Les modalités de nouvelle présentation ou de rattrapage sont examinées avec l’équipe pédagogique dans le cadre du parcours.")
        elif value.startswith("Signature du contrat de formation"):
            _write(p, "Signature de la convention de formation")
        elif "présent contrat" in value or "Présent contrat" in value:
            new = value
            for old, replacement in (("du présent contrat", "de la présente convention"),
                                     ("au présent contrat", "à la présente convention"),
                                     ("le présent contrat", "la présente convention"),
                                     ("Le présent contrat", "La présente convention"),
                                     ("présent contrat", "présente convention")):
                new = new.replace(old, replacement)
            _write(p, new)

    # Fail closed if a subsequent edit of a standard model reintroduces
    # the usual personal-liability clauses outside the replaced articles.
    text = "\n".join(Paragraph(n, doc).text for n in body.iter(qn("w:p")))
    if "0 €" not in text or re.search(
        r"tenu de payer|part non financée devra être réglée|sommes non prises en charge restent dues|"
        r"prestations effectivement dispensées sont dues|sommes restant dus.*demeurent exigibles|"
        r"stagiaire s.engage à régler|solde restant dû|(?:est|sont) facturée?s?\s*:", text, re.I
    ):
        raise ValueError("Modèle alternance : clause financière individuelle résiduelle.")
    doc.save(path)
