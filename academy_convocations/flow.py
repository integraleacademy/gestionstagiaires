"""Lay out the course's existing paragraphs, tables, seals and access plans in format B."""

from functools import partial
from io import BytesIO
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image, Paragraph, Spacer, Table, TableStyle
from .drawing import Book, BW, L, HAIR, INK, WHITE
from .dates import display_hours
from .source import Block, Cell
from . import accommodation, aps, letters, vehicle


def icon_for(title):
    key = title.lower()
    for word, icon in [
        ("examen", "badge"),
        ("plan", "train"),
        ("centre de formation", "building"),
        ("parking", "parking"),
        ("modalit", "calendar"),
        ("calendrier", "calendar"),
        ("règles", "people"),
        ("hébergement", "bed"),
        ("formation", "building"),
        ("véhicule", "badge"),
    ]:
        if word in key:
            return icon
    return "paper"


def body_picture(pic):
    key = pic.description.lower()
    return not key or any(
        word in key
        for word in ["cachet", "signature", "trajet", "qr code", "photographie"]
    )


def par(text, book, size=11.3, font="Bar", color=INK, leading=1.25):
    value = escape(text).replace("\n", "<br/>")
    for caption, link in book.ref.links.items():
        if (
            caption
            and caption in text
            and link.startswith(("https://", "http://", "mailto:"))
        ):
            escaped = escape(caption)
            value = value.replace(
                escaped,
                '<link href="'
                + escape(link, {'"': "&quot;"})
                + '" color="'
                + book.accent
                + '"><u>'
                + escaped
                + "</u></link>",
                1,
            )
    if text == "[:AFs]":
        size, color = 1, WHITE
    return Paragraph(
        value,
        ParagraphStyle(
            "invitation",
            fontName=font,
            fontSize=size,
            leading=size * leading,
            textColor=colors.HexColor(color),
            spaceBefore=0,
            spaceAfter=0,
            splitLongWords=1,
            allowOrphans=1,
            allowWidows=1,
        ),
    )


def picture(pic, w, cap):
    scale = min(w / pic.width, cap / pic.height)
    return Image(
        BytesIO(pic.data),
        width=pic.width * scale,
        height=pic.height * scale,
        hAlign="LEFT",
    )


def elements(block, book, scale):
    rows = block.rows
    active = [
        i
        for i in range(max(map(len, rows)))
        if any(
            i < len(row)
            and (row[i].paragraphs or any(body_picture(p) for p in row[i].pictures))
            for row in rows
        )
    ]
    if not active:
        return []
    gap = 4 * scale
    stamps = [pic for pic in block.pictures if body_picture(pic)]
    if stamps and any("irecteur" in line for line in block.text):
        if len(stamps) == 1 and book.ref.venue_stamp:
            stamps.append(book.ref.venue_stamp)
        writer = [
            par(line, book, 11.8 * scale, "BarB" if i == 0 else "Bar")
            for i, line in enumerate(block.text)
        ]
        images = [picture(stamps[0], 77, 44)]
        if len(stamps) > 1:
            images.append(picture(stamps[1], 137, 49))
        signature = Table(
            [[writer] + [""] * (len(images) - 1), images],
            colWidths=[90, BW - 90] if len(images) > 1 else [BW],
            hAlign="LEFT",
        )
        signature.setStyle(
            TableStyle(
                [
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("SPAN", (0, 0), (-1, 0)),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, 0), 5),
                    ("VALIGN", (0, 1), (-1, -1), "MIDDLE"),
                ]
            )
        )
        return [signature]
    if len(rows) == 1 and len(active) == 1:
        cell = rows[0][active[0]]
        result = []
        for i, s in enumerate(cell.paragraphs):
            short = len(s) < 72 and not s.endswith((".", ",", ":"))
            accented = s.isupper() and len(s) < 73
            size = 13.2 if short else 11.35
            result.extend(
                [
                    par(
                        s,
                        book,
                        size * scale,
                        "BarB" if short or accented else "Bar",
                        book.accent if accented else INK,
                    ),
                    Spacer(1, gap),
                ]
            )
        for pic in cell.pictures:
            if body_picture(pic):
                result.append(picture(pic, BW - 8, 310 * scale))
        return result
    nr, nc = len(rows), len(active)
    widths = [BW / nc] * nc
    module_dates = nr > 1 and nc == 4 and any("date" in s.casefold() for s in rows[0][active[1]].paragraphs)
    if nr > 1 and nc == 3:
        widths = [137, 155, BW - 292]
    if nr > 1 and nc == 4:
        widths = [115, 214, 75, BW - 404] if module_dates else [147, 123, 83, BW - 353]
    data = []
    for j, row in enumerate(rows):
        cells = []
        for col, idx in enumerate(active):
            cell = row[idx] if idx < len(row) else Cell([], [])
            content = []
            for k, s in enumerate(cell.paragraphs):
                if module_dates and j > 0 and col == 1:
                    content.extend(letters.schedule_values(s, book, scale, table=True))
                    continue
                title = (
                    k == 0 and nr == 1 and len(cell.paragraphs) > 1 and len(s) < 70
                ) or (j == 0 and nr > 1)
                content.append(
                    par(
                        s,
                        book,
                        (10.2 if title else 11.1) * scale,
                        "BarB" if title else "Bar",
                        book.accent if title else INK,
                        1.2,
                    )
                )
                if k + 1 < len(cell.paragraphs):
                    content.append(Spacer(1, 2 * scale))
            pics = [p for p in cell.pictures if body_picture(p)]
            if len(pics) > 1 and all(p.width > p.height for p in pics):
                stampw = widths[col] - 13
                fractions = [
                    stampw * (0.3 if i == 0 else 0.7 / max(1, len(pics) - 1))
                    for i in range(len(pics))
                ]
                inner = Table(
                    [[picture(pic, wi - 5, 43) for pic, wi in zip(pics, fractions)]],
                    colWidths=fractions,
                )
                inner.setStyle(
                    TableStyle(
                        [
                            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                            ("LEFTPADDING", (0, 0), (-1, -1), 0),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                        ]
                    )
                )
                content.append(inner)
            else:
                content.extend(
                    picture(pic, widths[col] - 13, 125 * scale) for pic in pics
                )
            cells.append(content or "")
        data.append(cells)
    tab = Table(
        data,
        colWidths=widths,
        repeatRows=1 if nr > 1 else 0,
        hAlign="LEFT",
        splitByRow=1,
        splitInRow=1,
    )
    rules = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6 * scale),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6 * scale),
        ("TOPPADDING", (0, 0), (-1, -1), 4 * scale),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4 * scale),
    ]
    if nr > 1:
        rules += [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(book.light)),
            ("LINEBELOW", (0, 0), (-1, -1), 0.45, colors.HexColor(HAIR)),
        ]
    elif not block.pictures or not any(body_picture(p) for p in block.pictures):
        rules.append(("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(book.light)))
    tab.setStyle(TableStyle(rules))
    return [tab]


def height(flow):
    return sum(x.wrap(BW, 10000)[1] for x in flow)


def form_flow(blocks, book, scale):
    story = []
    for block in blocks:
        values = elements(block, book, scale)
        if values:
            story.extend([*values, Spacer(1, 6 * scale)])
    return story


def paginate(story, available):
    pages = []
    current = []
    used = 0
    queue = list(story)
    while queue:
        item = queue.pop(0)
        _, h = item.wrap(BW, 10000)
        if used + h <= available + 0.02:
            current.append(item)
            used += h
            continue
        if isinstance(item, Spacer):
            continue
        if current:
            pages.append(current)
            current = []
            used = 0
            queue.insert(0, item)
            continue
        parts = item.split(BW, available)
        if len(parts) < 2:
            raise ValueError("Le bloc de la convocation dépasse la page")
        pages.append([parts[0]])
        queue[:0] = parts[1:]
    if current:
        pages.append(current)
    return pages


def interior(section, book):
    items = [text for block in section for text in block.text]
    if (getattr(book.ref, "guide", None) and book.group == "ssiap"
            and (not book.details["generic"] or book.details["maintenance"]) and len(items) > 14
            and items[1].casefold() == "convocation officielle en formation"
            and section[-1].pictures):
        from .guide import module_letter
        modules = []
        for block in section:
            if len(block.rows) == 3 and all(len(r) == 4 for r in block.rows):
                modules = [["\n".join(cell.paragraphs) for cell in row] for row in block.rows[1:]]
        if not modules and items[7] == "Intitulé" and items[13] == "Lieu":
            end = next((i for i, t in enumerate(items) if t.startswith("En cas d’indisponibilité")), 15)
            address = items[14:end]
            modules = [[items[8], items[10], items[12], " ".join(line for line in address if line != "[:AFs]")]]
        if modules:
            return [partial(module_letter, items=items, pictures=section[-1].pictures, modules=modules)]
    if book.ref.course_label == "CHAUFFEUR VTC" and (loan := vehicle.loan_page(section)):
        return [loan]
    designs = {
        "règles de vie en formation": aps.rules,
        "documents administratifs": aps.documents,
        "hébergement sur place": accommodation.stay,
        "règles à respecter": accommodation.house_rules,
        "services sur place & à proximité": accommodation.services,
        "à prévoir pour votre formation": accommodation.packing,
    }
    if len(items) >= 2 and (design := designs.get(items[1].casefold())):
        return [partial(design, items=items)]
    titleblock = section[0]
    if len(titleblock.text) == 1 and len(section) > 1 and len(section[1].text) == 1:
        # Some models keep their kicker and title in two separate Word paragraphs.
        titleblock = Block([[Cell(titleblock.text + section[1].text, [])]])
        section = [titleblock, *section[2:]]
    titles = titleblock.text[:2]
    if not titles:
        titles = [""]
    if len(titles) == 1:
        titles = ["", titles[0]]
    blocks = section[1:]
    remainder = titleblock.text[len([x for x in titles if x]) :]
    if remainder:
        blocks = [Block([[Cell(remainder, [])]]), *blocks]
    if "convocation officielle" in titles[1].casefold() or titles[1].casefold() in {
        "informations sur l’examen vtc", "examen à programmer", "jury à programmer"
    }:
        signed = letters.plan(book, titles, blocks)
        if signed:
            return [signed]
    for scale in (1.05, 1, 0.94, 0.88, 0.82):
        flow = form_flow(blocks, book, scale)
        if height(flow) <= 489:
            break
    return [
        partial(draw_flow, titles=titles, story=page)
        for page in (paginate(flow, 489) or [[]])
    ]


def draw_flow(p, titles, story):
    p.begin(items=titles, outline=titles[-1] or "Convocation")
    p.side(icon_for(titles[-1]))
    draw_story(p, story, 29)
    p.finish()


def draw_story(p, story, top):
    for item in story:
        _, h = item.wrap(BW, 10000)
        item.drawOn(p.c, L, p.H - top - h)
        top += h


def fitted(p, x, y, w, h, text, font, size, color):
    while size > 8 and par(text, p, size, font, color).wrap(w, 10000)[1] > h:
        size -= 0.5
    flow = par(text, p, size, font, color, 1.14)
    _, ht = flow.wrap(w, 10000)
    flow.drawOn(p.c, x, p.H - y - ht)


def cover(p, blocks, calendar_number=None):
    p.begin(True, items=[], outline="Convocation")
    hero = blocks[0].text
    if len(hero) < 3:
        return False
    values = [
        (34, 101, 355, 24, hero[0], "BarB", 10, p.bright),
        (29, 122, 370, 61, hero[1], "Cond", 59, WHITE),
        (29, 188, 370, 72, hero[2], "Cond", 71, p.bright),
    ]
    if len(hero) > 3:
        values.append((34, 261, 368, 45, "\n".join(hero[3:]), "Bar", 16, WHITE))
    for args in values:
        fitted(p, *args)
    text = [b.text for b in blocks[1:] if b.text]
    if len(text) >= 2:
        fitted(p, 34, 313, 360, 13, " ".join(text[0]), "BarB", 9.5, p.bright)
        fitted(p, 34, 329, 365, 26, " ".join(text[1]), "BarB", 15.5, WHITE)
    groups = []
    for block in blocks[3:]:
        for row in block.rows:
            groups.extend(c.paragraphs for c in row if c.paragraphs)
    # Icon and text are sometimes in separate cells; keep each original label with its value.
    linked = next(
        (i for i, g in enumerate(groups) if any(p.ref.portal in s for s in g)),
        len(groups),
    )
    if (
        linked
        and linked < len(groups)
        and len(groups[linked]) == 1
        and len(groups[linked - 1]) == 1
    ):
        groups[linked - 1 : linked + 1] = [groups[linked - 1] + groups[linked]]
    practical = groups[-2:] if len(groups) > 2 else groups[-1:]
    top = groups[: -len(practical)] if practical else groups
    period = next((g for g in top if "période" in g[0].lower()), None)
    if p.ref.agenda and (calendar_number or p.ref.agenda.practice_estimate is not None) and p.ref.agenda.cover(p, calendar_number, period):
        notes = [g for g in top if g is not period]
    else:
        notes = []
        step = 310 / max(1, len(top))
        for i, group in enumerate(top):
            y = 30 + i * step
            p.icon(icon_for(group[0]), 456, y + 1, 18, p.accent)
            fitted(p, 482, y, 326, 32, group[0], "BarB", 10.1, p.accent)
            fitted(p, 456, y + 24, 352, step - 31, "\n".join(group[1:]), "Cond", 22, p.ink)
            if i + 1 < len(top):
                p.line(456, y + step - 12, 808, y + step - 12)

    p.line(34, 359, 808, 359)
    if notes:
        width = 774 / len(notes)
        for i, group in enumerate(notes):
            x = 34 + i * width
            fitted(p, x, 367, width - 18, 19, group[0], "BarB", 9.5, p.accent)
            value = "\n".join(group[1:])
            if "horaires" in group[0].casefold():
                value = display_hours(value)
            fitted(p, x, 385, width - 18, 40, value, "BarB", 12.5, p.ink)
        p.line(34, 431, 808, 431)

    y = 440 if notes else 387
    for i, group in enumerate(practical):
        x, w = (34, 445) if i == 0 else (536, 270)
        if i:
            p.line(512, y - 2, 512, y + 51)
        url_group = any(p.ref.portal in line for line in group)
        p.icon("laptop" if url_group else "pin", x, y, 18, p.accent)
        fitted(p, x + 26, y + 2, w - 26, 19, group[0], "BarB", 10.5, p.accent)
        fitted(p, x, y + 23, w, 46, "\n".join(group[1:]), "BarB", 10.6 if url_group else 14, p.ink)
    if calendar_number:
        p.icon("calendar", 34, 504, 15, p.accent)
        p.txt(57, 517, f"Calendrier mensuel · Voir page {calendar_number}", "BarB", 11.5, p.accent)
        p.link(33, 502, 330, 23, f"#p{calendar_number}")
    p.c.showPage()
    return True


def render(ref, out, family):
    from . import guide
    p = guide.book(ref, out, family)
    phase_cover = family in {"desp", "vae"} and any(
        title in ref.pages[0]
        for title in ("Vos dates de formation", "Vos dates de parcours")
    )
    standard = phase_cover or (
        len(ref.blocks[0][0].text) >= 3 and len(ref.blocks[0]) >= 4
    )
    sections = list(enumerate(ref.blocks))[int(standard) :]
    if ref.puget_parking:
        sections = sections[:-1]
    after_section = 2 if family == "desp" and standard else int(standard)
    before, after = [], []
    sections_at = []
    for i, section in sections:
        target = before if i <= after_section else after
        if len(ref.pages[i]) > 1:
            sections_at.append((ref.pages[i][1], ref.pages[i][0], target is after, len(target)))
        target.extend(interior(section, p))
    agenda_pages = ref.agenda.groups if ref.agenda else []
    existing_overview = any(len(page) > 1 and page[1].casefold() == "distanciel & présentiel" for page in ref.pages)
    if agenda_pages and ref.overview and not existing_overview:
        calendar_number = len(before) + 3
        before.append(partial(ref.agenda.organisation, overview=ref.overview, calendar_number=calendar_number))
    plans = before + after
    p.total = len(plans) + int(standard) + len(agenda_pages) + int(ref.puget_parking)
    calendar_number = len(before) + 2 if agenda_pages else None
    if standard and isinstance(p, guide.GuideBook):
        for title, label, later, offset in sections_at:
            p.index(title, 2 + offset + (len(before) + len(agenda_pages) if later else 0), label)
        if calendar_number:
            p.targets["calendar"] = calendar_number
        if ref.puget_parking:
            p.targets["map"] = p.total
        elif p.details.get("paris_plan"):
            plans.append(guide.paris_access)
            p.total += 1
            p.targets["map"] = p.total
        guide.cover(p)
    elif phase_cover:
        cover_items = ref.pages[0]
        if family == "vae" and ref.puget_parking:
            cover_items = [*cover_items, f"Voir le plan des parkings en page {p.total}"]
        aps.cover(
            p,
            items=cover_items,
            calendar_page=calendar_number or (3 if family == "desp" else None),
            vae=family == "vae",
        )
    elif standard:
        cover(p, ref.blocks[0], calendar_number)
    for index in range(len(plans) + 1):
        if index == len(before):
            for months in agenda_pages:
                ref.agenda.page(p, months, ref.course_label)
        if index == len(plans):
            break
        plans[index](p)
    if ref.puget_parking:
        from .aps import parking

        parking(p, ref.pages[-1])
    p.save()
