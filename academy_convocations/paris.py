"""Approved DESP Paris layout. Every printed paragraph comes from its personalized source."""

from .aps import cover, documents, rules
from .letters import aps_letter
from .drawing import (
    Book,
    BW,
    CREAM,
    INK,
    L,
    MUTED,
    ORANGE,
    R,
    LayoutDoesNotFit,
)


def letter(p, *, exam=False):
    section = p.ref.blocks[p.source_page]
    draw = aps_letter(section[0].text + section[1].text, section[2:], exam)
    if not draw:
        raise LayoutDoesNotFit("Lettre personnalisée DESP Paris")
    p.source_page += 1
    draw(p)


def calendar(p):
    p.begin()
    p.side("calendar")
    p.emit(2, L, 17, BW, "Cond", 24)
    p.emit(3, L, 54, BW, "Bar", 11.1, INK, 13.6)
    for i in range(3):
        x = L + 198 * i
        if i:
            p.line(x - 8, 96, x - 8, 148)
        p.emit(4 + i * 2, x, 91, 184, "Cond", 26, ORANGE)
        p.emit(5 + i * 2, x, 123, 184, "BarB", 9.8, INK, 11.1)
    p.line(L, 157, R, 157)
    p.emit(10, L, 166, BW, "BarB", 14.2)
    p.emit(11, L, 189, BW, "Bar", 10.9, INK, 13.2)
    p.rect(L, 230, BW, 46, CREAM)
    p.emit(12, L + 9, 237, BW - 19, "BarB", 10.9, INK, 13)
    p.emit(13, L, 289, BW, "Cond", 20.4)
    col = [(L + 3, 132), (L + 147, 157), (L + 314, 279)]
    for i, (x, w) in enumerate(col):
        p.emit(14 + i, x, 323, w, "BarB", 9.6, ORANGE)
    for j, (top, bottom) in enumerate([(344, 378), (387, 418), (426, 469), (478, 498)]):
        for i, (x, w) in enumerate(col):
            p.emit(
                17 + j * 3 + i, x, top, w, "BarB" if i == 0 else "Bar", 10.2, INK, 11
            )
        if j != 3:
            p.line(L, bottom + 2, R, bottom + 2)
    p.emit(29, L, 508, BW, "BarB", 10.1, ORANGE, 11.8)
    p.finish()


def access(p):
    p.begin()
    p.side("train")
    p.emit(2, L, 25, BW, "Cond", 26.7)
    p.emit(3, L, 66, BW, "BarB", 13.3, ORANGE)
    p.img("plan-paris.png", L, 106, 357)
    x = L + 375
    w = R - x
    p.emit(4, x, 108, w, "Cond", 19, INK, 21)
    p.emit(5, x, 160, w, "BarB", 11.1, INK, 14.2)
    p.emit(6, x, 213, w, "Bar", 11.1, INK, 14.2)
    p.line(L, 311, R, 311)
    p.emit(7, L, 329, 347, "Cond", 18.8)
    for i, y in enumerate([363, 402, 428, 455]):
        p.emit(8 + i, L, y, 355, "Bar", 10.7, INK, 13.3)
    p.line(x - 11, 330, x - 11, 508)
    p.qr(x, 331, 61)
    p.emit(12, x, 399, w, "BarB", 13.3)
    p.printed_link(13, x, 425, w, p.ref.maps, 11.1)
    p.emit(14, x, 450, w, "Bar", 10.8, MUTED, 13.2)
    p.emit(15, L, 500, BW, "BarB", 10.8, ORANGE)
    p.finish()


def make(ref, out):
    from . import guide
    p = guide.book(ref, out, "desp")
    p.total += len(ref.agenda.groups) if ref.agenda else 0
    if isinstance(p, guide.GuideBook):
        p.targets = dict(course=2, calendar=4, exam=p.total-3, docs=p.total-2, rules=p.total-1, map=p.total)
        p.source_page += 1
        guide.cover(p)
    else:
        cover(p, calendar_page=4 if ref.agenda else 3)
    letter(p)
    calendar(p)
    if ref.agenda:
        for months in ref.agenda.groups:
            ref.agenda.page(p, months, ref.course_label)
    letter(p, exam=True)
    for page in [documents, rules, access]:
        page(p)
    p.save()
