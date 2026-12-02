#!/usr/bin/env python3
"""Verify the real work-study agreement models before the image can go live."""
from pathlib import Path
import shutil
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
import fitz

import alternance_conventions
import convention_design

ROOT = Path(__file__).resolve().parents[1]
MODELS = (
    "conventionaps.docx", "conventiona3p.docx", "conventionssiap.docx",
    "conventionssiap_parcours.docx", "conventionssiap_maintien.docx", "conventionssiap_encadrement.docx",
)


def main():
    office = shutil.which("libreoffice") or shutil.which("soffice")
    if not office:
        raise RuntimeError("LibreOffice unavailable")
    for model in MODELS:
        source = ROOT / "templates_word" / model
        original = source.read_bytes()
        with tempfile.TemporaryDirectory(prefix="alternance-check-") as directory:
            target = Path(directory) / "convention.docx"
            target.write_bytes(original)
            alternance_conventions.adapt(target)
            doc = Document(target)
            text = "\n".join(Paragraph(n, doc).text for n in doc.element.body.iter(qn("w:p")))
            for phrase in ("Convention de formation professionnelle", "Parcours sécurité en alternance",
                           "Tableau de prise en charge financière", "Engagement du stagiaire",
                           "OPCO de l’employeur", "Non mobilisé", "0 €", "Aucun frais pédagogique n’est dû par le stagiaire",
                           "Article 11", "RÈGLEMENT INTÉRIEUR", "{{s1|signature|160|60}}"):
                if phrase not in text:
                    raise RuntimeError(f"{model}: missing {phrase}")
            if "CPF mobilisé" in text or "Article 9 bis" in text or "Marché AFC" in text:
                raise RuntimeError(f"{model}: unexpected paid-contract or AFC clause")
            convention_design.restyle_file(target)
            # Exercise the actual Word/PDF conversion and signature marker,
            # without loading Flask or sending anything to Yousign.
            subprocess.run([office, "-env:UserInstallation=" + (Path(directory) / "profile").as_uri(),
                            "--headless", "--convert-to", "pdf", "--outdir", directory, str(target)],
                           check=True, capture_output=True, timeout=120)
            with fitz.open(target.with_suffix(".pdf")) as pdf:
                pages = [p.get_text() for p in pdf]
                combined = "\n".join(pages)
                funding_page, = (text for text in pages if "FINANCEUR" in text)
                if "Engagement du stagiaire" not in funding_page or "Article 9 - Interruption" in funding_page:
                    raise RuntimeError(f"{model}: financial terms must occupy their own page")
                if not re.search(r"0\s*€", combined) or re.sub(r"\s+", "", combined).count("{{s1|signature|160|60}}") != 2:
                    raise RuntimeError(f"{model}: missing price or signatures on the agreement and règlement intérieur")
        if source.read_bytes() != original:
            raise RuntimeError(f"{model}: source modified")
        print(f"OK: alternance agreement and PDF signature marker – {model}", flush=True)


if __name__ == "__main__":
    main()
