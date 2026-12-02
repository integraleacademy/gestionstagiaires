"""Build work-study agreements from the funded AFC model and the selected course."""
from copy import deepcopy
from pathlib import Path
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


AFC_TEMPLATE = Path(__file__).parent / "templates_word" / "conventionafc.docx"

# The funded model provides the parties, financial tables, commitments, signature
# panels and règlement intérieur. Only its scheme-specific wording changes.
SCHEME_TERMS = {
    "Parcours AFC - Action de formation conventionnée France Travail": "Parcours sécurité en alternance",
    "parcours AFC": "parcours sécurité en alternance",
    "son conseiller France Travail": "son employeur",
    "Marché AFC": "Contrat d’apprentissage",
    "dans le cadre d’un marché France Travail - Action de formation conventionnée (AFC). Référence du dispositif : {{ reference_marche_afc }}.":
        "au titre du contrat d’apprentissage.",
    "Prise en charge dans le cadre du marché AFC.": "Selon l’accord de financement du contrat d’apprentissage.",
    "relèvent du marché France Travail": "figurent dans l’accord de financement du contrat d’apprentissage",
    "le centre et France Travail": "le centre et l’employeur",
    "en lien avec France Travail": "en lien avec l’employeur",
    "avec le stagiaire et France Travail": "avec le stagiaire et son employeur",
    "informe France Travail des absences": "informe l’employeur des absences",
    "au dispositif AFC": "au parcours en alternance",
    "du présent contrat": "de la présente convention",
    "au présent contrat": "à la présente convention",
    "le présent contrat": "la présente convention",
    "Le présent contrat": "La présente convention",
}


def _article(document, number):
    # The règlement intérieur restarts the numbering after the signature.
    for paragraph in document.paragraphs:
        title = paragraph.text.strip()
        if title.startswith(("Signature du contrat", "Signature de la convention")):
            break
        if re.match(rf"^Article\s+{number}\s*[-–—]", title, re.I):
            return paragraph._p
    raise ValueError(f"Article {number} introuvable dans le modèle de convention.")


def _use_course_articles(agreement, course, first, following):
    """Keep the original course paragraphs and tables up to the next heading."""
    course_body = course.element.body
    start = course_body.index(_article(course, first))
    end = course_body.index(_article(course, following))
    body = agreement.element.body
    next_article = _article(agreement, following)
    for node in list(body)[body.index(_article(agreement, first)):body.index(next_article)]:
        body.remove(node)
    for node in list(course_body)[start:end]:
        next_article.addprevious(deepcopy(node))


def adapt(path):
    course = Document(path)
    agreement = Document(AFC_TEMPLATE)
    _use_course_articles(agreement, course, 1, 7)    # Programme, dates, assessment and award
    _use_course_articles(agreement, course, 10, 11)  # Course-specific resits or attendance validation

    body = agreement.element.body
    for node in list(body.iter(qn("w:p"))):
        paragraph = Paragraph(node, agreement)
        value = paragraph.text.strip()
        if value == "France Travail":  # Payer cells in both financial tables.
            _write(paragraph, "OPCO de l’employeur")
        elif value.startswith("En conséquence, les dispositions financières prévues"):
            _write(paragraph, "Les conséquences d’un défaut d’assiduité sont examinées avec l’équipe pédagogique et l’employeur. Aucun frais pédagogique n’est dû par le stagiaire.")
        elif (value.startswith(("Lorsque le défaut d’assiduité", "De plus, conformément à l’article R6341-45"))
              or re.match(r"^(La représentation à l.examen|La journée de rattrapage).*factur", value, re.I)):
            node.getparent().remove(node)
        else:
            updated = value
            for original, replacement in SCHEME_TERMS.items():
                updated = updated.replace(original, replacement)
            if updated != value:
                _write(paragraph, updated)

    text = "\n".join(Paragraph(n, agreement).text for n in body.iter(qn("w:p")))
    if "0 €" not in text or re.search(
        r"\bAFC\b|France Travail|\{\{\s*(?:afc_|reference_marche)|tenu de payer|"
        r"part non financée devra être réglée|sommes non prises en charge restent dues|"
        r"prestations effectivement dispensées sont dues|sommes restant dus.*demeurent exigibles|"
        r"stagiaire s.engage à régler|solde restant dû|(?:est|sont) facturée?s?\s*:", text, re.I
    ):
        raise ValueError("Modèle alternance : vérifiez les clauses de financement de la convention.")
    agreement.save(path)
