"""Synthetic documents only. Exercise the same pypdf append as SCOTIA."""
from io import BytesIO

import fitz
from pypdf import PdfReader, PdfWriter
import pytest
from reportlab.pdfgen.canvas import Canvas

import desp_project_print as printing


def assemble(raw):
    reader = printing.project_reader(raw)
    reader.add_form_topname("piece4_1")
    buf = BytesIO()
    with PdfWriter() as writer:
        writer.append(reader, import_outline=False)
        writer.write(buf)
    return buf.getvalue()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_wide_slide_corners_crop_rotation_and_links(rotation):
    with fitz.open() as doc:
        page = doc.new_page(width=1300, height=800)
        page.insert_text((3, 25), "HIDDEN")
        for x, y, label in [(52, 70, "TL"), (1230, 70, "TR"), (52, 745, "BL"), (1230, 745, "BR")]:
            page.insert_text((x, y), label)
        page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(50, 52, 70, 76),
                          "uri": "https://example.org/"})
        page.set_cropbox(fitz.Rect(50, 50, 1250, 750))
        page.set_rotation(rotation)
        raw = doc.tobytes()
    with fitz.open(stream=assemble(raw), filetype="pdf") as out:
        p = out[0]
        assert p.mediabox.width == pytest.approx(595.276, abs=.01)
        assert p.mediabox.height == pytest.approx(841.89, abs=.01)
        assert p.rotation == (90 if rotation % 180 == 0 else 0)
        words = {w[4]: fitz.Rect(w[:4]) * p.rotation_matrix for w in p.get_text("words")}
        assert set(words) == {"TL", "TR", "BL", "BR"}
        assert all((p.rect + (22, 22, -22, -22)).contains(r) for r in words.values())
        assert min(words, key=lambda w: words[w].x0 + words[w].y0) == {0:"TL", 90:"BL", 180:"BR", 270:"TR"}[rotation]
        link, = p.get_links()
        assert link["from"].intersects(words["TL"])
        assert link["uri"] == "https://example.org/"


def test_standard_pages_remain_searchable_and_in_order():
    buf = BytesIO()
    c = Canvas(buf)
    for value in ("PROJECT PAGE ONE", "PROJECT PAGE TWO"):
        c.drawString(40, 700, value)
        c.showPage()
    c.save()
    result = PdfReader(BytesIO(assemble(buf.getvalue())))
    assert [p.extract_text().strip() for p in result.pages] == ["PROJECT PAGE ONE", "PROJECT PAGE TWO"]


@pytest.mark.parametrize("obstructed", [False, True])
def test_financial_panels_require_blank_gutters(obstructed):
    with fitz.open() as doc:
        page = doc.new_page(width=500, height=700)
        for i in range(3):
            x = 20 + i * 120
            page.draw_rect(fitz.Rect(x, 20, x + 98, 145))
            page.insert_text((x + 5, 35), f"Plan-{i+1}", fontsize=6)
            page.insert_text((x, 158), "Ce modèle de plan financier", fontsize=4)
            page.insert_text((x + 95, 158), str(i+1), fontsize=4)
        if obstructed:
            page.draw_line((108, 72), (161, 72))
        raw = doc.tobytes()
    with fitz.open(stream=assemble(raw), filetype="pdf") as out:
        assert len(out) == (1 if obstructed else 3)
        for i in range(3):
            page = out[0 if obstructed else i]
            assert f"Plan-{i+1}" in page.get_text()
            if not obstructed:
                assert page.get_text().count("Plan-") == 1


def test_tiny_worksheet_keeps_the_heading_with_its_continuation():
    with fitz.open() as doc:
        first = doc.new_page()
        first.insert_text((50, 50), "Saisissez le plan financier", fontsize=5)
        for n in range(1, 7):
            first.insert_text((50, 50 + 70*n), f"{n}) Rubrique", fontsize=5)
            if n < 6:
                first.draw_rect(fitz.Rect(50, 60 + 70*n, 300, 90 + 70*n))
        second = doc.new_page()
        second.insert_text((50, 30), "Suite du tableau de trésorerie", fontsize=5)
        for n in range(7, 11):
            second.insert_text((50, 50 + 70*(n-7)), f"{n}) Rubrique", fontsize=5)
        raw = doc.tobytes()
    with fitz.open(stream=assemble(raw), filetype="pdf") as out:
        assert [p.get_text().count("Rubrique") for p in out] == [1, 2, 2, 5]
        assert "6) Rubrique" in out[3].get_text() and "Suite du tableau" in out[3].get_text()


def test_form_value_and_widget_survive_the_print_copy():
    buf = BytesIO()
    c = Canvas(buf, pagesize=(1280, 720))
    c.acroForm.textfield(name="project", value="Active", x=900, y=50, width=170)
    c.showPage()
    c.save()
    result = PdfReader(BytesIO(assemble(buf.getvalue())))
    assert result.get_fields()["piece4_1.project"]["/V"] == "Active"
    page = result.pages[0]
    widget = page["/Annots"][0].get_object()
    assert page.mediabox.left < widget["/Rect"][0] < widget["/Rect"][2] < page.mediabox.right


def test_pattern_rebases_only_the_filled_path():
    paints = b"/Pattern cs /Paint2 scn /Paint2Mask gs -256 512 m 0 0 l h f*\nQ\n"
    converted = printing._PATTERN.sub(printing._path_units, paints)
    assert b"256 0 0 256 0 0 cm" in converted and b"-1.00000000000 2.00000000000 m" in converted
    assert converted.endswith(b"f*\nQ\n\nQ\n")
    assert not printing._PATTERN.search(paints.replace(b"f*", b"S"))


def test_unusual_export_keeps_all_pages_if_normalisation_fails(monkeypatch):
    def unsupported(*args):
        raise ValueError("unsupported layout")

    buf = BytesIO()
    c = Canvas(buf, pagesize=(1280, 720))
    for label in ("First", "Second"):
        c.drawString(40, 100, label)
        c.showPage()
    c.save()
    monkeypatch.setattr(printing, "_print_copy", unsupported)
    for fallback in (False, True):
        if fallback:
            monkeypatch.setattr(printing, "_basic_reader", unsupported)
        reader = PdfReader(BytesIO(assemble(buf.getvalue())))
        assert [p.extract_text().strip() for p in reader.pages] == ["First", "Second"]


def test_inline_photo_credit_links_do_not_cancel_the_whole_presentation():
    with fitz.open() as doc:
        page = doc.new_page(width=960, height=540)
        ref = doc.get_new_xref()
        doc.update_object(ref, "<<>>")
        doc.update_stream(ref, (
            b"q 1.0 0 0 -1.0 0 540 cm q 0.001968504 0 0 0.001968504 0 0 cm "
            b"q 381.0 0 0 381.0 0 0 cm q 1.0 0 0 1.0 1000 700 cm "
            b"10 3 30 8 re f 40 14 15 10 re f Q Q Q Q"
        ))
        page.set_contents(ref)
        # Direct dictionary annotations, deliberately without indirect object IDs.
        doc.xref_set_key(page.xref, "Annots", """[
            << /Subtype /Link /Rect [758 6 780 13]
               /A << /S /URI /URI (https://example.org/photo) >> >>
            << /Subtype /Link /Rect [780 -4 792 5]
               /A << /S /URI /URI (https://creativecommons.org/licenses/by/3.0/) >> >>
        ]""")
        raw = doc.tobytes()
    with fitz.open(stream=raw, filetype="pdf") as source:
        assert [link["xref"] for link in source[0].get_links()] == [0, 0]
    with fitz.open(stream=assemble(raw), filetype="pdf") as out:
        p = out[0]
        assert p.rotation == 90
        links = p.get_links()
        assert len(links) == 2
        slide_bottom = (p.rect.height + (p.rect.width - 2 * printing._MARGIN) * 540 / 960) / 2
        assert max(link["from"].y1 for link in links) < slide_bottom - 1
