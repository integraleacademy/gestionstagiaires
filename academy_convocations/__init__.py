"""Publish Academy training invitations using the approved landscape stationery."""

import re
import unicodedata

VERSION = "convocations-livret-aps-2027-5"


def family(value):
    value = unicodedata.normalize("NFKD", str(value or "").upper())
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    if re.search(r"\bMAC\b.*\bAPS\b|\bAPS\b.*\bMAC\b", value):
        return "mac_aps"
    for pattern, key in [
        (r"\bAFC\b", "aps"),
        (r"\bVAE\b", "vae"),
        (r"DIRIGEANT|\bDESP\b", "desp"),
        (r"\bA3P\b|\bAPR\b", "a3p"),
        (r"\bVTC\b", "vtc"),
        (r"SSIAP", "ssiap"),
        (r"\bAPS\b", "aps"),
        (r"\bSST\b", "sst"),
        (r"HABILITATION|H0B0|MAN.OEUVRE|\bBS\b", "habilitation"),
    ]:
        if re.search(pattern, value):
            return key
    return "other"


def publish(
    document, template_name, group, docx_path, pdf_path, *, calendar_rows=None, site="", exams=None, recipient="", ssiap_level=None, overview=None
):
    from . import editable, flow, paris
    from .exams import add_pages, align_template_letters
    from .drawing import LayoutDoesNotFit
    from .source import Source, use_puget_plan, include_training_rules, include_administrative_page
    from .agenda import Agenda

    source = Source(document)
    source.overview = overview
    estimate = next((e["estimate"] for e in exams or () if "estimate" in e), None)
    source.agenda = Agenda(calendar_rows, practice_estimate=estimate) if calendar_rows is not None else None
    source.course_label = dict(
        desp="FORMATION DESP",
        vae="PARCOURS VAE",
        vtc="CHAUFFEUR VTC",
        a3p="FORMATION A3P",
        ssiap="SÉCURITÉ INCENDIE",
        aps="PRÉVENTION ET SÉCURITÉ",
        sst="SECOURISME",
        mac_aps="MAINTIEN DES COMPÉTENCES",
    ).get(group, "FORMATION PROFESSIONNELLE")
    if template_name != "convocationaps.docx":
        use_puget_plan(source, template_name, site)
    if template_name == "convocationvtc.docx" and group == "vtc" and (overview or {}).get("vtc"):
        from . import vtc
        if vtc.render(source, pdf_path, overview["vtc"]):
            editable.write(pdf_path, docx_path)
            return
    if template_name == "convocationformation.docx":
        include_training_rules(source, group)
    if template_name not in ("convocationaps.docx", "vtc-vehicule"):
        align_template_letters(source)
    add_pages(source, exams, recipient)
    if template_name != "vtc-vehicule":
        include_administrative_page(source, ssiap_level)
    from .guide import prepare
    prepare(source, group)
    if template_name == "convocationaps.docx":
        from . import aps

        aps.make(source, pdf_path)
    elif template_name == "vtc-vehicule":
        from . import vehicle

        vehicle.make(source, pdf_path)
    elif template_name == "convocationdespparis_2027.docx":
        try:
            paris.make(source, pdf_path)
        except LayoutDoesNotFit:
            flow.render(source, pdf_path, group)
    else:
        flow.render(source, pdf_path, group)
    editable.write(pdf_path, docx_path)
