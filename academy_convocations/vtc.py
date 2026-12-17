"""Personalised VTC booklet. The CMA estimate is never a calendar appointment."""
from datetime import date, timedelta
import re

from reportlab.graphics.barcode import qrencoder
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth

import vtc_practice
from . import aps, aps_calendar as grid, vehicle
from .agenda import STYLES, iso
from .drawing import Book, L, R, BW, WHITE
from .flow import fitted

MUTED = "#534E60"
RULE = "#DBD6E4"
T3P = "https://www.exament3p.fr/"
WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


def student_details(trainee, slot, entry, *, issued, signed, complete, presence):
    """Only keep the printable information. Never embed an RSVP token in the file."""
    practical = (trainee.get("vtc_offer") or "").strip().lower() == "practice"
    passed = not practical and vtc_practice.theory_passed(trainee)
    missing = []
    # Empty default slots for other courses are not outstanding VTC requests.
    for doc in trainee.get("documents") or []:
        if complete or not isinstance(doc, dict) or doc.get("optional") or doc.get("key") == "cnaps_doc":
            continue
        label = (doc.get("label") or doc.get("title") or "").strip()
        status = (doc.get("status") or "").replace("_", " ").strip().upper()
        requested = doc.get("requested_at") or doc.get("required") is True
        if status in ("NON CONFORME", "REFUSÉ", "REFUSE") or (
            requested and status in ("NON DÉPOSÉ", "NON DEPOSE", "MANQUANT")
        ):
            if label and label not in missing:
                missing.append(label)
    # Only the change of wording at the deadline needs to invalidate a cached file.
    start = iso(entry)
    due = (date.fromisoformat(start) - timedelta(days=7)).isoformat() if start and not complete else ""
    return dict(passed=passed, practice_only=practical, slot=slot,
                deadline=due, elapsed=bool(due and iso(issued) > due), signed=bool(signed), complete=bool(complete),
                missing=missing, presence=presence if presence in ("present", "absent") else "")


def long_date(day, weekday=False):
    if not day:
        return "Date à confirmer"
    text = f"{day.day} {grid.MONTHS[day.month]} {day.year}"
    return f"{WEEKDAYS[day.weekday()].capitalize()} {text}" if weekday else text


def draw_qr(p, x, y, width, url):
    """Vector QR, with four clear modules on all sides for printing."""
    code = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    code.addData(url)
    code.make()
    n = code.getModuleCount()
    unit = width / (n + 8)
    path = p.c.beginPath()
    p.rect(x, y, width, width, WHITE)
    for row in range(n):
        for col in range(n):
            if code.isDark(row, col):
                path.rect(x + (col + 4) * unit, p.H - y - (row + 5) * unit, unit + .02, unit + .02)
    p.c.saveState()
    p.c.setFillColor(HexColor(p.ink))
    p.c.drawPath(path, stroke=0, fill=1)
    p.c.restoreState()
    p.link(x, y, width, width, url)


class VtcBook(Book):
    def __init__(self, ref, out):
        super().__init__(ref, out, "vtc")
        self.exam = 3 + len(ref.agenda.groups)
        self.loan = self.exam + 1
        self.total = self.exam + 4
        self.estimate = vtc_practice.estimated_label(ref.agenda.practice_estimate)
        self.address = ref.blocks[0][5].text[1].replace(" - ", " · ")
        self.c.setTitle("Convocation · Chauffeur VTC · Intégrale Academy")
        match = re.search(r"VTC-\d{4}-\d+", " ".join(ref.pages[2]))
        self.approval = "Agrément VTC n° " + match[0] if match else ""

    def side(self, icon="paper"):
        super().side(icon)
        self.line(24, 508, 33, 508, WHITE, 1)
        self.line(24, 508, 27, 505, WHITE, 1)
        self.line(24, 508, 27, 511, WHITE, 1)
        self.txt(40, 511, "Retour au parcours", "BarB", 11.4, WHITE)
        self.link(20, 491, 146, 33, "#p1")

    def footer(self):
        y = self.H - 60
        self.line(33, y, self.W - 33, y, RULE)
        name, contacts = self.ref.footer_contact[:2]
        self.txt(33, y + 16, name, "BarB", 10.4, self.ink)
        x = 47 + stringWidth(name, "BarB", 10.4)
        self.txt(x, y + 16, contacts, "Bar", 10.4, self.ink)
        self.link(x, y + 3, 65, 16, "tel:+33422470768")
        self.link(x + 68, y + 3, 142, 16, "mailto:ecole@integraleacademy.com")
        self.txt(33, y + 32, self.ref.legal[0], "Bar", 8.6, MUTED)
        self.txt(33, y + 47, self.approval, "BarB", 9.2, MUTED)
        self.line(462, y + 10, 462, y + 49, RULE)
        fitted(self, 478, y + 7, 280, 46, self.ref.legal[-1], "Bar", 8.8, MUTED)
        self.txt(783, y + 32, f"{self.n} / {self.total}", "BarB", 11.4, self.accent)

    def start_section(self, title, icon, kicker="CHAUFFEUR VTC"):
        self.begin(items=[kicker, title], outline=title)
        self.side(icon)

    def action(self, y, text, target, icon="paper"):
        self.rect(L, y, BW, 44, self.ink)
        self.icon(icon, L + 15, y + 11, 22, self.bright)
        self.txt(L + 51, y + 27, text, "BarB", 14, WHITE)
        self.line(R - 32, y + 22, R - 18, y + 22, self.bright, 1.4)
        for offset in (-5, 5):
            self.line(R - 18, y + 22, R - 23, y + 22 + offset, self.bright, 1.4)
        self.link(L, y, BW, 44, target)


def cover(p, info):
    p.begin(True, items=[], outline="Votre parcours VTC")
    p.txt(34, 118, "CENTRE DE PUGET-SUR-ARGENS", "BarB", 11.5, p.bright)
    p.txt(32, 174, "Convocation", "Cond", 51, WHITE)
    p.txt(32, 237, "Chauffeur VTC", "Cond", 63, p.bright)
    p.txt(34, 266, "Formation pratique et prêt de véhicule", "Bar", 16.4, WHITE)
    p.line(34, 286, 391, 286, "#5C506B")
    p.txt(34, 308, "STAGIAIRE", "BarB", 10.5, p.bright)
    fitted(p, 34, 312, 360, 40, p.ref.blocks[0][2].text[0], "BarB", 19, WHITE)

    p.txt(453, 46, "Votre parcours VTC", "Cond", 32, p.ink)
    p.icon("calendar", 780, 23, 26, p.accent)
    p.line(454, 60, 810, 60, RULE)
    rows = [(STYLES[e.kind][1], e.label, e.value(), 2 if e.kind == "centre" else p.exam if e.kind == "exam" else 3)
            for e in p.ref.agenda.events]
    if info["passed"]:
        rows.insert(0, ("badge", "Résultat", "Examen théorique validé", p.exam))
    if not info["practice_only"] and not info["passed"] and not any(e.kind == "exam" for e in p.ref.agenda.events):
        rows.insert(0, ("badge", "Examen théorique VTC", "Date à confirmer par la CMA", p.exam))
    if not any(e.kind == "centre" for e in p.ref.agenda.events):
        rows.append(("building", "Formation pratique VTC", "Rendez-vous à confirmer", 2))
    step = 164 / len(rows)
    for i, (icon, label, value, page) in enumerate(rows):
        y = 63 + step * i
        mid = y + step / 2
        p.icon(icon, 456, mid - 12, 24, p.accent)
        p.txt(495, mid - 5, label, "BarB", 13, p.accent)
        fitted(p, 495, mid - 4, 314, 28, value, "Cond", 21 if len(rows) > 2 else 24, p.ink)
        p.link(452, y, 358, step, f"#p{page}")
        if i:
            p.line(454, y, 810, y, RULE)
    p.rect(451, 230, 361, 112, p.light)
    p.txt(466, 251, "Examen pratique VTC", "BarB", 13, p.accent)
    p.txt(465, 277, p.estimate, "Cond", 22.5, p.ink)
    p.paragraph(466, 285, 324, vtc_practice.EXAM_NOTICE, "Bar", 12.8, p.ink, 15)
    p.link(451, 230, 361, 112, f"#p{p.exam}")

    shortcuts = [("clock", "Convocation", 2)]
    if p.ref.agenda.groups:
        shortcuts.append(("calendar", "Calendrier", 3))
    shortcuts += [("paper", "Attestation de prêt", p.loan), ("people", "Règles de vie", p.total - 1),
                  ("pin", "Accès et parkings", p.total)]
    step = 777 / len(shortcuts)
    for i, (icon, label, page) in enumerate(shortcuts):
        x = 33 + i * step
        if i:
            p.line(x - 9, 382, x - 9, 424, RULE)
        p.icon(icon, x + 1, 392, 22, p.accent)
        p.txt(x + 30, 399, label, "BarB", 13, p.ink)
        p.txt(x + 30, 418, f"Voir page {page}", "BarB", 12, p.accent)
        p.link(x - 6, 373, step - 8, 63, f"#p{page}")
    p.line(33, 443, 810, 443, RULE)
    p.txt(34, 468, "LIEU DE LA FORMATION PRATIQUE", "BarB", 10.6, p.accent)
    fitted(p, 34, 477, 458, 42, p.address, "BarB", 14.5, p.ink)
    p.link(33, 453, 452, 69, p.ref.maps)
    p.rect(509, 459, 301, 60, p.light)
    p.icon("laptop", 522, 477, 25, p.accent)
    p.txt(560, 485, "Votre espace stagiaire", "BarB", 14.4, p.accent)
    p.txt(560, 505, p.ref.portal.removeprefix("https://"), "Bar", 12.4, p.ink)
    p.link(509, 459, 301, 60, p.ref.portal)
    p.finish()


def response_text(info):
    if not iso(info["slot"]["date"]):
        return "Le centre vous communiquera votre créneau de formation dès qu’il sera fixé."
    if info["presence"] == "present":
        return "Votre présence est confirmée. En cas de changement, prévenez le centre dès que possible."
    if info["presence"] == "absent":
        return "Votre absence a été signalée. Contactez le centre pour faire le point sur votre formation."
    return ("Pour confirmer votre présence en formation ou signaler votre absence, "
            "cliquez sur « Répondre à ma convocation » dans l’e-mail reçu.")


def lesson(p, info):
    p.start_section("Convocation officielle en formation", "clock", "FORMATION PRATIQUE VTC")
    blocks = p.ref.blocks[1]
    name, _, city = blocks[1].text[0].partition("\n")
    fitted(p, L, 15, BW, 39, name, "Cond", 28, p.ink)
    fitted(p, L, 54, BW, 19, city, "Bar", 13, MUTED)
    slot = info["slot"]
    day = iso(slot["date"])
    # Keep the original letter's introduction and display the appointment just once.
    intro = blocks[3].text[0].rstrip(" :") if day else "Votre créneau de formation pratique VTC reste à fixer."
    p.rect(L, 81, BW, 126, p.light)
    fitted(p, L + 15, 93, BW - 30, 22, intro, "Bar", 13.3, p.ink)
    when = (long_date(date.fromisoformat(day), True).lower() + f" de {slot['start']} à {slot['end']}"
            if day else "Date et horaires à confirmer")
    p.txt(L + 15, 141, when, "Cond", 23.5, p.accent)
    duration = slot["duration"]
    if slot.get("group"):
        duration += f"  ·  Groupe {slot['group']}"
    p.txt(R - 15 - stringWidth(duration, "BarB", 14), 140, duration, "BarB", 14, p.ink)
    p.line(L + 15, 156, R - 15, 156, p.bright)
    p.icon("pin", L + 13, 169, 21, p.accent)
    fitted(p, L + 44, 170, BW - 56, 32, p.address, "BarB", 14, p.ink)
    p.link(L, 157, BW, 50, f"#p{p.total}")
    p.txt(L, 237, "Au programme de votre séance", "Cond", 23, p.ink)
    for i, line in enumerate(("Prise en main du véhicule à doubles commandes.",
                              "Mise en situation professionnelle de chauffeur VTC.",
                              "Examen blanc et conseils personnalisés du formateur.")):
        y = 262 + i * 23
        p.txt(L, y, f"0{i+1}", "BarB", 13, p.accent)
        p.txt(L + 32, y, line, "Bar", 14.5, p.ink)
    p.line(L, 324, R, 324, RULE)
    p.icon("paper", L, 336, 22, p.accent)
    p.txt(L + 34, 352, "Apportez votre permis de conduire, une pièce d’identité et cette convocation.", "BarB", 13.6, p.ink)
    p.icon("mail", L, 373, 22, p.accent)
    fitted(p, L + 34, 366, BW - 37, 40, response_text(info), "Bar", 13.6, p.ink)
    p.txt(L + 34, 423, "En cas de retard ou d’absence, prévenez-nous au 04 22 47 07 68.", "Bar", 13, MUTED)
    p.line(L, 441, R, 441, RULE)
    issued = blocks[-2].text[0].rstrip(",").replace("PUGET SUR ARGENS", "Puget-sur-Argens")
    fitted(p, L, 453, 320, 18, issued, "Bar", 11.6, MUTED)
    fitted(p, L, 476, 320, 20, blocks[-1].text[0], "BarB", 14, p.ink)
    fitted(p, L, 497, 320, 21, blocks[-1].text[1], "Bar", 12, MUTED)
    for pic, x, width in zip(blocks[-1].pictures, (R - 246, R - 144), (83, 144)):
        p.bitmap(pic, x, 482 - width * pic.height / pic.width / 2, width)
    p.finish()


def calendar_page(p, months):
    """Keep booked days above the grid. The CMA estimate has no day or colour key."""
    schedule = p.ref.agenda
    title = grid.span_title(months)
    p.begin(items=[p.ref.course_label, "Calendrier mensuel"], outline="Calendrier mensuel · " + title)
    p.side("calendar")
    p.txt(L, 42, title if len(months) > 1 else "Vos rendez-vous", "Cond", 29, p.ink)
    count = len(schedule.events)
    width = (BW + 10) / count - 10
    for i, event in enumerate(schedule.events):
        x = L + (width + 10) * i
        (fill, ink), icon = STYLES[event.kind]
        grid.rounded(p, x, 60, width, 59, fill)
        if count <= 2:
            p.icon(icon, x + 13, 77, 24, ink)
        left = 47 if count <= 2 else 9
        fitted(p, x + left, 68, width - left - 7, 21, event.label, "BarB", 13.2, ink)
        fitted(p, x + left, 90, width - left - 7, 24, event.value(), "Bar", 13.2, ink)
        if event.kind in ("centre", "exam"):
            p.link(x, 60, width, 59, "#p2" if event.kind == "centre" else f"#p{p.exam}")
    grid.month_grids(p, months, schedule)
    y = 436 if len(months) > 2 else 408
    p.rect(L, y, BW, 58, p.light)
    p.icon("calendar", L + 13, y + 17, 23, p.accent)
    p.txt(L + 49, y + 23, "Examen pratique VTC  ·  " + p.estimate, "BarB", 14, p.accent)
    p.txt(L + 49, y + 43, "La CMA vous enverra une convocation avec la date exacte.", "Bar", 13, p.ink)
    p.link(L, y, BW, 58, f"#p{p.exam}")
    grid.rounded(p, L, 506, 13, 12, grid.OFF[0], 2)
    p.txt(L + 20, 516, "Autres jours", "Bar", 11.6, MUTED)
    grid.holiday_mark(p, L + 121, 512, 3.8)
    p.txt(L + 132, 516, "Jour férié", "Bar", 11.6, MUTED)
    p.txt(R - 161, 516, "Sous réserve de modifications.", "BarB", 11.6, MUTED)
    p.finish()


def exams_page(p, info):
    practice = info["practice_only"]
    p.start_section("L’examen pratique" if practice else "Vos examens VTC", "badge")
    p.txt(L, 46, "Les épreuves organisées par la CMA" if not practice else
          "Votre épreuve de conduite", "Cond", 29, p.ink)
    if not practice:
        p.line(L, 65, R, 65, RULE)
        p.icon("badge", L, 87, 27, p.accent)
        if info["passed"]:
            p.txt(L + 44, 108, "Examen théorique validé", "Cond", 23, p.ink)
            p.txt(L + 44, 137, "Vous pouvez maintenant préparer l’épreuve pratique.", "Bar", 14.5, MUTED)
        else:
            theory = next((e for e in p.ref.agenda.events if e.kind == "exam"), None)
            p.txt(L + 44, 106, "Examen théorique VTC", "Cond", 22.5, p.ink)
            when = long_date(theory.dates[0], True) if theory else "Date à confirmer par la CMA"
            p.txt(L + 44, 134, when, "BarB", 16, p.accent)
            p.paragraph(L + 44, 143, BW - 60, "Vérifiez l’heure et le lieu de l’épreuve sur votre convocation officielle. "
                        "Munissez-vous de cette convocation et de votre pièce d’identité.", "Bar", 13.6, MUTED)
    y = 75 if practice else 202
    p.rect(L, y, BW, 147, p.light)
    p.icon("calendar", L + 15, y + 18, 24, p.accent)
    p.txt(L + 53, y + 38, "Examen pratique VTC", "Cond", 23, p.ink)
    p.txt(L + 53, y + 67, p.estimate, "BarB", 16, p.accent)
    p.paragraph(L + 53, y + 78, BW - 76, vtc_practice.EXAM_NOTICE, "Bar", 14.8, p.ink, 19)
    if practice:
        p.txt(L, 263, "Votre séance de conduite", "Cond", 22, p.ink)
        p.paragraph(L, 275, BW, "Intégrale Academy vous prépare à l’épreuve. Retrouvez les détails "
                    "de votre séance sur votre convocation de formation, page 2.", "Bar", 14.2, MUTED)
        p.link(L, 232, BW, 88, "#p2")
        p.line(L, 335, R, 335, RULE)
    p.txt(L, 380, "Le jour de l’examen pratique", "Cond", 22, p.ink)
    p.paragraph(L, 392, BW, "Imprimez l’attestation de prêt et présentez-la avec votre convocation officielle. "
                "Si la CMA vous demande qui fournit le véhicule, indiquez « Intégrale Sécurité Formations ».", "Bar", 14, p.ink)
    p.action(464, f"Attestation de prêt à imprimer  ·  page {p.loan}", f"#p{p.loan}")
    p.finish()


def administration(p, info):
    p.start_section("Vos démarches", "list")
    p.txt(L, 44, "Votre dossier de formation", "Cond", 29, p.ink)
    if info["complete"]:
        label = "Dossier complet auprès du centre"
        if info["signed"]:
            label += "  ·  Convention signée"
    else:
        label = "Convention de formation signée" if info["signed"] else "Pièces demandées par le centre"
    p.rect(L, 61, BW, 136, p.light)
    p.icon("paper", L + 15, 76, 25, p.accent)
    p.txt(L + 53, 96, label, "BarB", 16.3, p.ink)
    if info["complete"]:
        p.paragraph(L + 53, 110, BW - 71, "Vous avez fourni les pièces nécessaires pour la formation. "
                    "Vérifiez séparément votre inscription à l’examen sur ExamenT3P.", "Bar", 14, p.ink)
    else:
        due = long_date(date.fromisoformat(info["deadline"])) if info["deadline"] else "7 jours avant l’entrée en formation"
        line = (f"La date limite de dépôt au centre était le {due}." if info["elapsed"] else
                "Date limite de dépôt au centre  ·  " + due)
        p.txt(L + 53, 123, line, "BarB", 14.6, p.accent)
        if info["missing"]:
            text = "À transmettre ou à corriger auprès du centre — " + ", ".join(info["missing"]) + "."
        else:
            text = ("Si vous avez déjà transmis toutes les pièces demandées, vous n’avez rien à renvoyer. "
                    "S’il vous reste un document à fournir, contactez le centre dès maintenant.")
        fitted(p, L + 53, 135, BW - 72, 56, text, "Bar", 13.6, p.ink)
        p.paragraph(L, 204, BW, "En cas de dossier incomplet, de pièces non conformes ou de dépôt hors délai, "
                    "le centre peut refuser votre entrée en formation sans remboursement.", "Bar", 12.2, MUTED, 15)
    p.txt(L, 272, "Votre espace stagiaire", "Cond", 23, p.ink)
    p.paragraph(L, 282, BW - 136, "Scannez le QR code ou ouvrez le lien pour suivre votre formation. "
                "Utilisez votre nom de famille et votre date de naissance pour vous connecter.", "Bar", 13.6, p.ink, 17)
    p.txt(L, 354, p.ref.portal.removeprefix("https://"), "BarB", 14.4, p.accent)
    p.link(L, 335, BW - 136, 28, p.ref.portal)
    draw_qr(p, R - 120, 239, 125, p.ref.portal)
    p.line(L, 371, R, 371, RULE)
    p.txt(L, 403, "Votre dossier d’examen auprès de la CMA", "Cond", 23, p.ink)
    p.paragraph(L, 412, BW, "Déposez vos justificatifs d’examen sur ExamenT3P. Votre compte précise les pièces "
                "demandées et les délais fixés par la Chambre de métiers et de l’artisanat.", "Bar", 13.8, p.ink, 17)
    p.action(464, "Accéder à mon dossier d’examen  ·  www.exament3p.fr", T3P, "laptop")
    p.finish()


def training_rules(p):
    """Use the full rules from the VTC template, with reminders specific to driving."""
    items = list(p.ref.pages[-2])
    items[6] = items[6].replace(
        "Se présenter avec une tenue correcte et adaptée à la formation : t-shirt ou haut correct, pantalon et chaussures.",
        "Se présenter en formation avec un t-shirt ou un haut correct, un pantalon et des chaussures fermées adaptées à la conduite.",
    )
    items[8] = items[8].replace("le matériel pédagogique et", "le véhicule, le matériel pédagogique et")
    items[12] += " Ranger le téléphone avant de conduire."
    aps.rules(p, items)


def render(ref, out, info):
    """Use the VTC stationery only on the recognised Puget training template."""
    if not ref.agenda or not ref.puget_parking or len(ref.blocks) != 5:
        return False
    if (len(ref.blocks[0]) != 7 or not ref.blocks[0][2].text or len(ref.blocks[0][5].text) != 2
            or len(ref.blocks[1]) != 12 or not ref.blocks[1][3].text or len(ref.blocks[1][-1].pictures) != 2
            or len(ref.pages[-2]) != 15 or ref.pages[-2][1].casefold() != "règles de vie en formation"
            or len(ref.blocks[1][-1].text) != 2 or len(ref.footer_contact) != 2 or len(ref.legal) < 3):
        return False
    loan = vehicle.loan_page(ref.blocks[2])
    if not loan:
        return False
    book = VtcBook(ref, out)
    cover(book, info)
    lesson(book, info)
    for months in ref.agenda.groups:
        calendar_page(book, months)
    exams_page(book, info)
    loan(book)
    administration(book, info)
    training_rules(book)
    aps.parking(book, ref.pages[-1])
    book.save()
    return True
