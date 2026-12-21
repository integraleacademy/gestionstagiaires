"""Vector A4 print copies of DESP projects, only for the assembled SCOTIA PDF."""
from io import BytesIO
import logging
import re
from threading import Lock

import fitz
from PIL import Image
from pypdf import PdfReader
from pypdf.generic import RectangleObject

log = logging.getLogger(__name__)
_A4 = (210 * 72 / 25.4, 297 * 72 / 25.4)
_MARGIN = 8 * 72 / 25.4
_lock = Lock()  # Render runs threaded workers. Keep MuPDF jobs serial here.


def _basic_reader(raw):
    """Keep live fields, notes and their appearance streams with the original page."""
    reader = PdfReader(BytesIO(raw))
    for page in reader.pages:
        box = page.cropbox
        cropped = box != page.mediabox
        width, height = _A4 if box.width <= box.height else _A4[::-1]
        unit = float(page.user_unit)
        width, height = width / unit, height / unit
        if abs(float(box.width) - width) <= 1 and abs(float(box.height) - height) <= 1:
            continue
        scale = min((width - 2 * _MARGIN / unit) / float(box.width),
                    (height - 2 * _MARGIN / unit) / float(box.height), 1)
        if scale < 1:
            page.scale_by(scale)  # includes the annotation rectangles
        if cropped:
            continue  # Never reveal content outside an explicit crop.
        box = page.cropbox
        x = (float(box.left) + float(box.right) - width) / 2
        y = (float(box.top) + float(box.bottom) - height) / 2
        page.mediabox = page.cropbox = RectangleObject((x, y, x + width, y + height))
    return reader


# Some presentation exporters draw in units smaller than 1/500 pt. Poppler
# treats their gradient matrices as singular, leaving white titles on white.
# Change the units only for isolated solid paths painted with these patterns.
_PATTERN = re.compile(
    rb"(/Pattern\s+cs\s+/Paint\d+\s+scn\s+(?:/Paint\d+Mask\s+gs\s+)?)"
    rb"([0-9.\smlchre-]{1,8192})(f\*?)(?=\s|$)"
)


def _path_units(match):
    path = re.sub(rb"-?\d+(?:\.\d+)?", lambda n: b"%.11f" % (float(n[0]) / 256), match[2])
    return match[1] + b"q\n256 0 0 256 0 0 cm\n" + path + match[3] + b"\nQ\n"


def _title(page, data):
    """Join a split 'Présentatio' / 'n …' by positioning existing glyphs only."""
    runs = page.get_texttrace()[:2]
    if len(runs) != 2 or any(t["dir"] != (1, 0) for t in runs):
        return data
    a, b = runs
    first, second = ("".join(chr(c[0]) for c in r["chars"]).casefold() for r in runs)
    if first != "présentatio" or not re.fullmatch("n(?: d[’'])?", second):
        return data
    left, right = fitz.Rect(a["bbox"]), fitz.Rect(b["bbox"])
    if (a["font"] != b["font"] or a["size"] != b["size"] or a["size"] < 20
            or abs(left.x1 - right.x1) > 1 or not 0 < right.y0 - left.y0 < 1.5 * a["size"]):
        return data
    # Only the simple right-aligned, unrotated pair of text matrices.
    pos = list(re.finditer(rb"1\.0\s+0\s+0\s+-1\.0\s+([\d.]+)\s+([\d.]+)\s+Tm\b", data))
    if len(pos) < 2:
        return data
    x1, y1 = map(float, pos[0].groups())
    x2, y2 = map(float, pos[1].groups())
    if y2 <= y1 or x2 <= x1:
        return data
    unit = (right.y0 - left.y0) / (y2 - y1)
    if abs((x2 - x1) * unit - (right.x0 - left.x0)) > 0.1:
        return data
    ratio = left.width / (left.width + right.width)
    for match, x in ((pos[1], x1 + left.width * ratio / unit), (pos[0], x1)):
        matrix = b"%.7f 0 0 -%.7f %.7f %.7f Tm" % (ratio, ratio, x, y2)
        data = data[:match.start()] + matrix + data[match.end():]
    return data


def _credit(page, data, links):
    """Keep a wrapped photo credit and its links together above the slide edge."""
    bottom = page.rect.height
    if page.rotation or not any(link["uri"].startswith("https://creativecommons.org/licenses/")
                                and link["from"].y0 < bottom < link["from"].y1 < bottom + 10
                                for link in links):
        return data
    # This exporter positions the last text box at 96 dpi, in a 72 dpi page.
    frames = list(re.finditer(rb"381\.0\s+0\s+0\s+381\.0\s+0\s+0\s+cm\s+q"
                              rb"\s+1\.0\s+0\s+0\s+1\.0\s+([\d.]+)\s+([\d.]+)\s+cm", data))
    if not frames:
        return data
    frame = frames[-1]
    x, y = (float(v) * .75 for v in frame.groups())
    if not (x > page.rect.width / 2 and bottom - 20 < y < bottom):
        return data
    group = [link for link in links if link["from"].x0 >= x and link["from"].y0 >= y]
    if len(group) < 2 or not bottom < max(link["from"].y1 for link in group) < bottom + 10:
        return data
    dy = bottom - 2 - max(link["from"].y1 for link in group)
    # Some PDFs store annotations inline (xref 0). Move their copies in
    # memory and insert them once on the final sheet, never on the source.
    for link in group:
        link["from"] += (0, dy, 0, dy)
    return data[:frame.start(2)] + b"%.6f" % ((y + dy) / .75) + data[frame.end(2):]


def _presentation(page, links):
    doc = page.parent
    refs = page.get_contents()
    if len(refs) != 1:
        return
    data = doc.xref_stream(refs[0])
    if (len(data) > 2_000_000 or b"0.001968504" not in data[:160]
            or re.search(rb"\bBI\s", data)):
        return
    original = data
    data = _credit(page, data, links)
    if page.number == 0:
        data = _title(page, data)
    data, count = _PATTERN.subn(_path_units, data)
    if data == original:
        return
    doc.update_stream(refs[0], data)
    if not count:
        return
    for ref, name, *_ in page.get_xobjects():
        if re.fullmatch(r"Paint\d+MaskGroup", name):
            mask = doc.xref_stream(ref)
            if mask.startswith(b"/Pattern"):
                doc.update_stream(ref, _PATTERN.sub(_path_units, mask))


class _Sheet:
    """Locate completely blank gutters. Only the measurement is rasterized."""
    def __init__(self, page):
        self.zoom = min(4, 2400 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(self.zoom, self.zoom), colorspace=fitz.csGRAY)
        self.ink = Image.frombytes("L", (pix.width, pix.height), pix.samples).point(
            lambda v: 255 if v < 249 else 0)
        self.columns, self.rows = self.ink.getprojection()
        self.index = page.number

    def gap(self, pos, *, vertical=False):
        axis = self.columns if vertical else self.rows
        mid = round(pos * self.zoom)
        if not 0 < mid < len(axis) - 1 or any(axis[mid - 1:mid + 2]):
            raise _UncertainLayout
        return mid

    def region(self, left=0, top=0, right=None, bottom=None):
        box = (left, top, right or self.ink.width, bottom or self.ink.height)
        ink = self.ink.crop(box).getbbox()
        if not ink:
            raise _UncertainLayout
        region = fitz.Rect(ink) + (left, top, left, top) + (-3, -3, 3, 3)
        return self.index, (region & fitz.Rect(box)) / self.zoom


class _UncertainLayout(Exception):
    pass


def _cover_logo(page, words, cover):
    """Scale a single clipped workbook logo when it covers its right-hand legend."""
    legend = [w for w in words if w[4] in ("Informations", "Accompagnement", "Conseil")
              and cover.contains(fitz.Rect(w[:4]))]
    if len(legend) != 3 or len(page.get_contents()) != 1:
        return
    images = page.get_images()
    if len(images) != 1:
        return
    rects = page.get_image_rects(images[0])
    if len(rects) != 1 or not (cover + (-2, -2, 2, 2)).contains(rects[0]):
        return
    rect = rects[0]
    ratio = (min(w[0] for w in legend) - rect.x0 - 1) / rect.width
    if not 0.5 < ratio < 1 or not all(rect.intersects(fitz.Rect(w[:4])) for w in legend):
        return
    # Change just the local image matrix, keeping its left edge and centreline.
    name = re.escape(images[0][7].encode("ascii"))
    data = page.read_contents()
    matches = list(re.finditer(rb"\bq\s+([\d.]+)\s+0\s+0\s+-([\d.]+)\s+0\s+([\d.]+)"
                               rb"\s+cm\s+/" + name + rb"\s+Do\s+Q\b", data))
    if len(matches) == 1:
        match = matches[0]
        w, h, y = map(float, match.groups())
        matrix = b"q\n%.6f 0 0 -%.6f 0 %.6f" % (w * ratio, h * ratio, y - h * (1 - ratio) / 2)
        page.parent.update_stream(page.get_contents()[0], data[:match.start()] + matrix + data[match.end(3):])


def _panels(page, words):
    # The financial plan sometimes arrives as an entire row of miniature
    # pages on one sheet. Require aligned repeated footers, consecutive page
    # numbers and a clear full-height gutter at every proposed boundary.
    starts = [w for i, w in enumerate(words) if w[4] == "Ce"
              and [x[4] for x in words[i+1:i+5]] == ["modèle", "de", "plan", "financier"]]
    if not 2 <= len(starts) <= 12 or max(w[1] for w in starts) - min(w[1] for w in starts) > 1:
        return None
    numbers = [w for w in words if abs(w[1] - starts[0][1]) < 1 and w[4].isdigit()]
    if [n[4] for n in numbers] != [str(i + 1) for i in range(len(starts))]:
        return None
    sheet = _Sheet(page)
    edges = [0]
    for num, start in zip(numbers, starts[1:]):
        if num[2] >= start[0]:
            return None
        edges.append(sheet.gap((num[2] + start[0]) / 2, vertical=True))
    edges.append(sheet.ink.width)
    if any(b <= a for a, b in zip(edges, edges[1:])):
        return None
    sections = [sheet.region(left=a, right=b) for a, b in zip(edges, edges[1:])]
    if not all(0.35 < r.width / r.height < 1 for _, r in sections):
        return None
    _cover_logo(page, words, sections[0][1])
    return [[section] for section in sections]


def _inputs(page, words):
    # The two-page data-entry worksheet of the same workbook. Keep section 6
    # with its continuation. Margins and row heights vary across exports.
    if page.number + 1 >= len(page.parent) or not any(w[4] == "Saisissez" for w in words):
        return None
    following = page.parent[page.number + 1]
    if following.rotation:
        return None

    def headings(items):
        return [w for w in items if re.fullmatch(r"(?:[1-9]|10)\)", w[4])]

    first = headings(words)
    second = headings(following.get_text("words"))
    if ([w[4] for w in first] != [f"{i})" for i in range(1, 7)]
            or [w[4] for w in second] != [f"{i})" for i in range(7, 11)]
            or "plan financier" not in page.get_text().casefold()
            or "trésorerie" not in following.get_text().casefold()
            or any(w[3] - w[1] > 8 for w in first)):
        return None
    sheet = _Sheet(page)
    cuts = [sheet.gap(w[1] - (w[3] - w[1]) * 0.5) for w in first if w[4] in ("1)", "2)", "4)", "6)")]
    a, b, c, d = cuts
    if not a < b < c < d:
        return None
    heading, body = sheet.region(top=d), _Sheet(following).region()
    if heading[1].height > 2 * (first[-1][3] - first[-1][1]):
        return None
    heading[1].x1 = min(page.rect.width, heading[1].x0 + max(heading[1].width, body[1].width))
    return [[sheet.region(bottom=a), sheet.region(top=a, bottom=b)],
            [sheet.region(top=b, bottom=c)], [sheet.region(top=c, bottom=d)],
            [heading, body]]


def _layout(src):
    index = 0
    while index < len(src):
        page = src[index]
        if not page.rotation and page.rect.width <= page.rect.height:
            words = page.get_text("words")
            try:
                panels = _panels(page, words)
                if panels:
                    yield from panels
                    index += 1
                    continue
                inputs = _inputs(page, words)
                if inputs:
                    yield from inputs
                    index += 2
                    continue
            except _UncertainLayout:
                pass  # Keep the entire page if even one gutter is unclear.
        yield [(index, None)]
        index += 1


def _place(out, src, regions, page_links):
    """One A4 sheet, including rotated input and clickable source links."""
    page = src[regions[0][0]]
    if regions[0][1] is None:
        landscape = page.rect.width > page.rect.height
    else:
        landscape = sum(r.height / r.width for _, r in regions) < 1
    width, height = _A4[::-1] if landscape else _A4
    # Use one physical paper size for the entire print job. /Rotate keeps
    # wide pages upright in the viewer, even for portrait-only print queues.
    dest = out.new_page(width=_A4[0], height=_A4[1])
    orientation = 90 if landscape else 0
    physical = fitz.Matrix(0, -1, 1, 0, 0, width) if landscape else fitz.Identity
    blocks = []
    for index, box in regions:
        page = src[index]
        turn = page.rotation
        if not box:
            box = page.rect * page.derotation_matrix
        rotated = box * fitz.Matrix(turn)
        blocks.append((index, box, rotated, turn))
    gap = 9
    available = height - 2 * _MARGIN - (len(blocks) - 1) * gap
    aspect = sum(r.height / r.width for _, _, r, _ in blocks)
    w = min(width - 2 * _MARGIN, available / aspect)
    y = _MARGIN + (available - w * aspect) / 2
    for index, box, rotated, turn in blocks:
        page = src[index]
        links = [(link["from"] * page.derotation_matrix, link["uri"]) for link in page_links[index]]
        if turn:
            page.set_rotation(0)
        h = w * rotated.height / rotated.width
        target = fitz.Rect((width - w) / 2, y, (width + w) / 2, y + h)
        if page.get_contents():
            dest.show_pdf_page(target * physical, src, index, rotate=orientation - turn, clip=box)
        for bounds, uri in links:
            area = bounds & box
            if area.is_empty:
                continue
            rect = area * fitz.Matrix(turn) * rotated.torect(target) * physical
            dest.insert_link({"kind": fitz.LINK_URI, "from": rect, "uri": uri})
        y += h + gap
    dest.set_rotation(orientation)


def _print_copy(raw):
    with _lock:
        with fitz.open(stream=raw, filetype="pdf") as src, fitz.open() as out:
            if src.is_form_pdf or any(next(p.annots(), None) is not None for p in src):
                return None
            page_links = [p.get_links() for p in src]
            if any(link["kind"] != fitz.LINK_URI for links in page_links for link in links):
                return None
            for page in src:
                if page.rect.width > page.rect.height:
                    _presentation(page, page_links[page.number])
            for sheet in _layout(src):
                _place(out, src, sheet, page_links)
            if len(out) < len(src):
                raise _UncertainLayout
            return out.tobytes(garbage=2, deflate=True)


def project_reader(raw):
    """Create the print copy in memory. An unusual PDF must not block a dossier."""
    try:
        converted = _print_copy(raw)
        if converted:
            return PdfReader(BytesIO(converted))
    except Exception:
        log.warning("SCOTIA: adaptation simple du projet de cadrage")
    try:
        return _basic_reader(raw)
    except Exception:
        log.warning("SCOTIA: conservation du format du PDF fourni")
        return PdfReader(BytesIO(raw))
