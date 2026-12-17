"""VTC vehicle loan certificates, standalone and within the training booklet."""

from functools import partial
from .aps import fitted
from .drawing import BW, L, R, WHITE, Book
from .agenda import grid


def loan_page(section):
    """Keep the personalised declaration, vehicle data and seals from the Word model."""
    if (len(section) != 14 or not section[0].text
            or not section[0].text[-1].startswith("Prêt de véhicule à doubles commandes")
            or len(section[-1].pictures) != 2 or len(section[-1].text) != 2
            or not all(len(block.text) == 1 for block in section[1:-1])):
        return None  # Custom templates still use the general flow layout.
    fields = [block.text[0].partition(":") for block in section[5:10]]
    labels = ["Véhicule", "Immatriculation", "Propriétaire carte grise", "Doubles commandes", "Assurance"]
    if [key.strip() for key, _, _ in fields] != labels or not all(value.strip() for _, _, value in fields):
        return None
    name, _, city = section[1].text[0].partition("\n")
    values = [value.strip() for _, _, value in fields]
    issued = section[12].text[0].rstrip(",").replace("PUGET SUR ARGENS", "Puget-sur-Argens")
    items = ["EXAMEN PRATIQUE VTC", "Attestation de prêt de véhicule", name, city,
             *values, section[4].text[0], section[10].text[0], issued, *section[-1].text]
    return partial(draw_loan, items=items, pictures=section[-1].pictures,
                   art=next(iter(section[0].pictures), None))


def draw_loan(p, items, pictures, art):
    p.begin(items=items, outline="Attestation de prêt de véhicule")
    p.side("paper")
    p.txt(L, 30, "BÉNÉFICIAIRE DU PRÊT", "BarB", 10, p.accent)
    fitted(p, 2, L, 34, BW - 135, 35, "Cond", 28, p.ink)
    fitted(p, 3, L, 72, BW - 135, 16, "Bar", 11.5, grid.MUTED)
    if art:
        width = min(117, 65 * art.width / art.height)
        p.bitmap(art, R - width, 20, width)

    p.rect(L, 97, BW, 46, p.ink)
    p.icon("paper", L + 12, 109, 21, p.bright)
    p.txt(L + 46, 116, "Document à imprimer et à présenter aux examinateurs", "BarB", 14, WHITE)
    p.txt(L + 46, 133, "Présentez aussi votre convocation officielle de la CMA le jour de l’épreuve.", "Bar", 11.6, WHITE)

    p.rect(L, 155, BW, 66, p.light)
    split = L + 351
    p.line(split, 166, split, 210, p.bright)
    for i, (x, width, label) in enumerate(((L + 15, 320, "Véhicule à doubles commandes"),
                                           (split + 16, R - split - 28, "Immatriculation"))):
        p.txt(x, 176, label, "BarB", 11.5, p.accent)
        fitted(p, 4 + i, x, 180, width, 33, "Cond", 23.5, p.ink)
    for i, label in enumerate(("Titulaire de la carte grise", "Doubles commandes", "Assurance")):
        y = 230 + i * 30
        p.txt(L + 15, y + 15, label, "Bar", 11.5, grid.MUTED)
        fitted(p, 6 + i, L + 185, y + 2, BW - 197, 22, "BarB", 12, p.ink)
        p.line(L, y + 25, R, y + 25, grid.LINE)

    fitted(p, 9, L, 331, BW, 71, "Bar", 11.5, p.ink)
    fitted(p, 10, L, 407, BW, 19, "Bar", 11.5, p.ink)
    p.line(L, 438, R, 438, grid.LINE)
    fitted(p, 11, L, 451, 320, 17, "Bar", 10.8, grid.MUTED)
    fitted(p, 12, L, 476, 320, 19, "BarB", 13, p.ink)
    fitted(p, 13, L, 496, 320, 18, "Bar", 11, grid.MUTED)
    for pic, x, width in zip(pictures, (R - 246, R - 144), (83, 144)):
        p.bitmap(pic, x, 482 - width * pic.height / pic.width / 2, width)
    p.finish()


def make(ref, out):
    # The standalone loan certificate inherits the generic school footer from Word.
    if len(ref.legal) >= 3 and "CNAPS" in ref.legal[1]:
        ref.legal[1] = "Prêt de véhicule à doubles commandes pour l’examen pratique VTC"
    p = Book(ref, out, "vtc")
    p.total += len(ref.agenda.groups) if ref.agenda else 0
    p.begin()
    p.side("badge")
    p.emit(2, L, 18, BW - 130, "Cond", 20, p.ink)
    for i in range(3, 6):
        p.emit(i, L, 46 + (i - 3) * 16, BW - 118, "Bar", 10.8, grid.MUTED)
    art = next(pic for block in ref.blocks[0] for pic in block.pictures)
    p.bitmap(art, R - 106, 28, 100)
    p.rect(L, 108, BW, 118, p.light)
    p.icon("people", L + 12, 119, 20, p.accent)
    p.emit(6, L + 42, 118, BW - 55, "BarB", 12, p.accent)
    fitted(p, 7, L + 13, 146, BW - 26, 26, "BarB", 13, p.ink)
    fitted(p, 8, L + 13, 176, BW - 26, 21, "Bar", 11.5, p.ink)
    fitted(p, 9, L + 13, 199, BW - 26, 24, "Bar", 11.5, p.ink)
    p.emit(10, L, 244, BW, "Cond", 21, p.ink)
    fitted(p, 11, L, 278, BW, 40, "Bar", 11.5, p.ink)
    fitted(p, 12, L, 319, BW, 39, "Bar", 11.5, p.ink)
    fitted(p, 13, L, 360, BW, 31, "Bar", 11, p.ink)
    p.line(L, 399, R, 399, grid.LINE)
    p.emit(14, L, 408, 279, "Bar", 10, grid.MUTED)
    fitted(p, 15, L + 301, 410, BW - 301, 33, "Bar", 10, grid.MUTED)
    fitted(p, 16, L + 301, 453, BW - 301, 40, "BarB", 10.5, p.accent)
    p.link(L + 301, 451, BW - 301, 39, ref.portal)
    p.emit(17, L, 431, 280, "BarB", 13, p.ink)
    p.emit(18, L, 453, 280, "Bar", 10.8, grid.MUTED)
    signature, seal = ref.blocks[0][-1].pictures
    p.bitmap(signature, L, 478, 77)
    p.bitmap(seal, L + 90, 478, 134)
    p.finish()
    if ref.agenda:
        for months in ref.agenda.groups:
            ref.agenda.page(p, months, ref.course_label)
    p.save()
