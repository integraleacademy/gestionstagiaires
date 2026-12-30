"""Navigation, personal dates and administrative steps for Academy course booklets."""

import re
from datetime import date, timedelta

from reportlab.pdfbase.pdfmetrics import stringWidth

from .agenda import DESP_OPENING, STYLES, iso
from .aps import MUTED, RULE
from .dates import display_hours
from .drawing import BW, WHITE, Book, L, R, simple


def profile(training, trainee, fields, config, *, signed, complete):
    """Printable data only. Do not copy contact details, uploads or private portal URLs."""
    start = iso(fields.get("date_debut_formation"))
    deadline = (date.fromisoformat(start) - timedelta(days=7)).isoformat() if start and not complete else ""
    missing = []
    for doc in trainee.get("documents") or []:
        if complete or not isinstance(doc, dict) or doc.get("optional"):
            continue
        status = str(doc.get("status") or "").upper().replace("_", " ").strip()
        requested = doc.get("requested_at") or doc.get("required") is True
        if status in {"NON CONFORME", "REFUSÉ", "REFUSE"} or (
            requested and status in {"NON DÉPOSÉ", "NON DEPOSE", "MANQUANT"}
        ):
            label = simple(str(doc.get("label") or doc.get("title") or ""))
            if label and len(label) <= 95 and label not in missing and not re.search(r"https?://|@", label):
                missing.append(label)
    kind = config["slug"]
    generic = config.get("convocation_template") == "convocationformation.docx"
    first = fields["date_convocation"]
    if kind in ("aps", "desp_puget", "desp_paris") and not generic:
        first = fields["date_ouverture"]
    hour = (
        (training.get("convocation_time") or training.get("heure_convocation") or "")
        if generic
        else fields["heure_convocation"]
    )
    venue = fields.get("convocation_lieu_detail") or fields["lieu_formation"]
    if kind == "desp_paris":
        venue = fields.get("lieu_presentiel_paris") or venue
    venue = venue.replace("Lieu à confirmer par le centre", "Lieu à confirmer par le centre de formation")
    return {
        "revision": 1,
        "name": fields["nom_complet"],
        "kind": kind,
        "first": first,
        "hour": str(hour).strip(),
        "place": venue,
        "single": fields["date_debut_formation"] == fields["date_fin_formation"],
        "signed": bool(signed),
        "complete": bool(complete),
        "missing": missing[:3],
        "extra": max(0, len(missing) - 3),
        "deadline": deadline,
        "elapsed": bool(deadline and iso(fields["date_jour"]) > deadline),
        "exam_time": fields["heure_examen"],
        "exam_end": training.get("exam_end_time") or training.get("heure_fin_examen") or "",
        "exam": fields["date_examen"],
        "period": fields["periode_formation"],
        "generic": generic,
        "maintenance": bool(fields.get("maintien_ssiap")),
    }


def prepare(ref, group):
    """Keep local safety, dress, diploma and accommodation instructions in their source model."""
    ref.guide = dict((ref.overview or {}).get("guide") or {})
    if not ref.guide:
        return
    details = ref.guide
    if group == "vae" and "dirigeant" in ref.pages[0][2].lower():
        ref.course_label = "PARCOURS VAE · DESP"
    if details["kind"] == "afc":
        ref.course_label = "PARCOURS AFC"
    if details["kind"] == "desp_paris":
        ref.guide["place"] = ref.pages[0][20]
    elif group == "ssiap" and not details["generic"] and "LIEU DU PRÉSENTIEL" in ref.pages[0]:
        details["place"] = ref.pages[0][ref.pages[0].index("LIEU DU PRÉSENTIEL") + 1]
    if (
        details["generic"]
        and "34 rue poissonnière" in details["place"].lower()
        and "paris" in details["place"].lower()
    ):
        from desp_paris_venue import DIRECTIONS_URL

        ref.maps = DIRECTIONS_URL
        details["paris_plan"] = group != "vae"
    if (
        group in {"sst", "habilitation", "other", "ssiap"}
        and details["generic"]
        and "APS" not in ref.pages[0][2].upper()
    ):
        ref.legal = [s for s in ref.legal if not ("CNAPS" in s or "ADEF" in s)]
    for i, page in enumerate(ref.pages):
        if i == 0:
            continue
        changes = {}
        if len(page) < 2:
            continue
        if (
            details["kind"] in {"aps", "a3p"}
            and not details["generic"]
            and page[1].casefold() == "convocation officielle à l’examen"
        ):
            from .exams import security_hours

            changes[page[11]] = security_hours(details["kind"], details["exam_time"], details["exam_end"])
        if (
            group == "desp"
            and not details["exam"]
            and page[1].casefold() == "convocation officielle à l’examen"
        ):
            changes.update(
                {
                    page[1]: "Examen à programmer",
                    page[
                        5
                    ]: "Le centre de formation vous adressera votre convocation dès que la date de l’examen sera confirmée.",
                    page[9]: "Date à confirmer",
                    page[11]: "À confirmer",
                }
            )
        for line in page:
            new = line.replace("[:AFs]", "").strip() if line != "[:AFs]" else line
            new = new.replace(
                "Se présenter avec une tenue correcte et adaptée à la formation :",
                "Se présenter en formation avec une tenue adaptée :",
            )
            if line.startswith("Suite à l’évolution de la réglementation applicable à la formation"):
                new = "Votre formation alterne des cours en ligne et des séances au centre de formation. Le calendrier précise les dates de chaque étape."
            new = new.replace("personnes étrangères à la formation", "personnes extérieures au groupe")
            new = new.replace("adaptée à la formation", "adaptée aux exercices")
            new = new.replace("l’accès à la formation", "l’entrée en formation")
            new = new.replace(
                "de votre entrée en formation présentielle", "de votre arrivée au centre de formation"
            )
            new = new.replace("Merci de vous présenter à la formation", "Merci de vous présenter en formation")
            new = re.sub(
                r"\b(le|au|du|un) centre\b(?! de formation| d[’']| de secours| commercial|[- ]ville| d’examen)",
                r"\1 centre de formation",
                new,
            )
            if group == "a3p" and line == details["first"] + " à 08h30":
                new = details["first"] + " à " + details["hour"]
            if line != new:
                changes[line] = new
        if changes:
            ref.replace_page_text(i, changes)


def fit(p, x, y, w, h, text, font, size, color):
    from .flow import fitted

    fitted(p, x, y, w, h, text, font, size, color)


def book(ref, path, group):
    if getattr(ref, "guide", None):
        return GuideBook(ref, path, group)
    return Book(ref, path, group)


class GuideBook(Book):
    """Same stationery and click targets for each route, including multi-page calendars."""

    def __init__(self, ref, out, group):
        super().__init__(ref, out, group)
        self.group = group
        self.details = ref.guide
        self.title = ref.pages[0][2]
        if group == "vae" and "dirigeant" in self.title.lower():
            self.title = "DESP par la VAE"
        self.c.setTitle(f"Convocation · {self.title} · Intégrale Academy")
        self.targets = {}
        self.exam_pages = []

    def index(self, title, page, label):
        title = title.casefold()
        for keyword, key in (
            ("convocation officielle en formation", "course"),
            ("calendrier mensuel", "calendar"),
            ("documents administratifs", "docs"),
            ("règles de vie en formation", "rules"),
            ("hébergement sur place", "stay"),
            ("à prévoir pour votre formation", "packing"),
            ("plan d’accès", "map"),
            ("venir au centre", "map"),
            ("lieu du présentiel", "map"),
        ):
            if keyword in title:
                self.targets.setdefault(key, page)
        if title in {
            "convocation officielle à l’examen",
            "convocation officielle au jury",
            "examen à programmer",
            "jury à programmer",
        }:
            self.exam_pages.append(page)
            self.targets["exam:" + label.casefold()] = page
            self.targets.setdefault("exam", page)

    def side(self, icon="paper"):
        super().side(icon)
        self.line(24, 508, 34, 508, WHITE, 1)
        for delta in (-3, 3):
            self.line(24, 508, 27, 508 + delta, WHITE, 1)
        self.txt(40, 511, "Retour au parcours", "BarB", 11.4, WHITE)
        self.link(19, 490, 153, 34, "#p1")

    def footer(self):
        y = self.H - 60
        self.line(33, y, self.W - 33, y, RULE)
        name, contact = (self.ref.footer_contact + ["", ""])[:2]
        self.txt(33, y + 15, name, "BarB", 10.4, self.ink)
        x = 46 + stringWidth(name, "BarB", 10.4)
        self.txt(x, y + 15, contact, "Bar", 10.4, self.ink)
        for part, url in (
            ("04 22 47 07 68", "tel:+33422470768"),
            ("ecole@integraleacademy.com", "mailto:ecole@integraleacademy.com"),
        ):
            if part in contact:
                offset = stringWidth(contact.split(part)[0], "Bar", 10.4)
                self.link(x + offset, y + 2, stringWidth(part, "Bar", 10.4), 17, url)
        self.txt(778, y + 31, f"{self.n} / {self.total}", "BarB", 11.2, self.accent)
        legal = self.ref.legal
        if legal:
            fit(self, 33, y + 20, 433, 36, "\n".join(legal[:-1]), "Bar", 8.05, MUTED)
            self.line(471, y + 8, 471, y + 51, RULE)
            fit(self, 482, y + 6, 279, 49, legal[-1], "Bar", 8.6, MUTED)

    def jump(self, x, y, w, h, key):
        page = self.targets.get(key)
        if page:
            self.link(x, y, w, h, f"#p{page}")


def milestones(p):
    ref, info = p.ref, p.details
    cover = ref.pages[0]
    if info["kind"] in {"aps", "desp_paris", "desp_puget"} and not info["generic"]:
        return [
            (
                "clock",
                DESP_OPENING if info["kind"] in {"desp_paris", "desp_puget"} else "Accueil au centre de formation",
                cover[17],
                "course",
            ),
            ("laptop", cover[10], cover[11], "calendar"),
            ("building", cover[12], cover[13], "calendar"),
            ("badge", cover[14], cover[15] if info["exam"] else "Date à confirmer", "exam"),
        ]
    rows = []
    events = ref.agenda.events if ref.agenda else []
    if info["hour"] and info["kind"] not in ("vae", "afc") and not any(e.daily_hours for e in events):
        rows.append(("clock", "Premier rendez-vous", info["first"] + " à " + info["hour"], "course"))
    exams = 0
    for event in sorted(events, key=lambda e: (e.dates[0], e.kind != "opening")):
        label = event.label
        key = "calendar"
        if event.kind == "exam":
            key = "exam:" + label.casefold()
            if key not in p.targets:
                key = "exam"
            exams += 1
            if p.group == "a3p":
                label = "Examen A3P"
        if event.kind == "opening":
            label, key = "Accueil au centre de formation", "course"
        if event.kind == "period" and p.group == "vae":
            label = "Accompagnement VAE"
        if event.kind == "period" and info["single"]:
            label = "Journée de formation"
            if rows:
                continue
        value = event.value()
        if event.daily_hours:
            value += "\n" + display_hours(event.daily_hours)
        rows.append((STYLES[event.kind][1], label, value, key))
    if not rows:
        rows.append(("calendar", "Période de formation", info["period"], "course"))
    if not exams and p.exam_pages:
        rows.append(("badge", "Examen", "Date à confirmer", "exam"))
    if len(rows) <= 2 and info["deadline"]:
        rows.append(
            (
                "paper",
                "Dépôt des justificatifs" if not info["elapsed"] else "Échéance de dépôt passée",
                date.fromisoformat(info["deadline"]).strftime("%d/%m/%Y"),
                "docs",
            )
        )
    return rows


def cover(p):
    items, info = p.ref.pages[0], p.details
    p.begin(True, items=[], outline="Votre parcours · " + p.title)
    site = items[0]
    if "puget" in info["place"].lower():
        site = "CENTRE DE PUGET-SUR-ARGENS"
    elif "paris" in info["place"].lower():
        site = "CENTRE DE PARIS"
    subtitle = items[3] if items[3] not in ("STAGIAIRE", "DESTINATAIRE") else ""
    if not subtitle:
        subtitle = p.ref.overview.get("title", "")
        if subtitle.casefold() == p.title.casefold():
            subtitle = ""
    if p.group == "vae":
        subtitle = "Validation des acquis de l’expérience"
    p.txt(34, 109, site, "BarB", 11.6, p.bright)
    p.txt(32, 158, "Convocation", "Cond", 47, WHITE)
    fit(p, 32, 161, 362, 73, p.title, "Cond", 60, p.bright)
    if subtitle:
        fit(p, 34, 238, 358, 43, subtitle, "Bar", 15.4, WHITE)
    p.line(34, 286, 391, 286, p.bright, 0.45)
    p.txt(34, 307, "DESTINATAIRE" if p.group == "vae" else "STAGIAIRE", "BarB", 10.5, p.bright)
    fit(p, 34, 311, 358, 42, info["name"], "BarB", 19, WHITE)
    p.txt(452, 45, "Vos dates clés", "Cond", 32, p.ink)
    p.icon("calendar", 780, 22, 26, p.accent)
    p.line(452, 59, R, 59, RULE)
    rows = milestones(p)
    height = 276 / len(rows)
    for i, (icon, label, value, key) in enumerate(rows):
        top = 65 + i * height
        mid = top + height / 2
        if i == 0:
            p.rect(451, top, 361, height - 2, p.light)
        elif i > 1:
            p.line(452, top, 810, top, RULE)
        p.icon(icon, 462, mid - 12, 22, p.accent)
        multiline = "\n" in value
        y = mid - (31 if multiline else 23)
        fit(p, 495, y, 308, 18, label, "BarB", 13, p.accent)
        if multiline:
            day, hours = value.split("\n", 1)
            fit(p, 495, y + 17, 307, 27, day, "Cond", 20, p.ink)
            fit(p, 495, y + 42, 307, 18, hours, "BarB", 12, MUTED)
        else:
            fit(p, 495, y + 17, 307, 31, value, "Cond", 23, p.ink)
        p.jump(452, top, 358, height, key)
    tabs = [
        ("course", "paper", "Convocation"),
        ("calendar", "calendar", "Calendrier"),
        ("exam", "badge", "Jury" if p.group == "vae" else "Examens" if len(p.exam_pages) > 1 else "Examen"),
        ("docs", "list", "Mon dossier"),
        ("rules", "people", "Règles de vie"),
        ("map", "pin", "Accès"),
    ]
    visible = [t for t in tabs if t[0] in p.targets]
    step = 778 / len(visible)
    for i, (key, icon, label) in enumerate(visible):
        x = 33 + step * i
        if i:
            p.line(x - 7, 382, x - 7, 424, RULE)
        p.icon(icon, x + 2, 391, 21, p.accent)
        p.txt(x + 29, 399, label, "BarB", 12.6, p.ink)
        p.txt(x + 29, 418, f"Voir page {p.targets[key]}", "BarB", 11.6, p.accent)
        p.jump(x - 5, 373, step - 5, 62, key)
    p.line(33, 443, 810, 443, RULE)
    p.txt(34, 466, "LIEU DU PRÉSENTIEL" if p.group == "desp" else "LIEU DE FORMATION", "BarB", 10.7, p.accent)
    address = info["place"].replace(" - ", " · ")
    if info["kind"] == "desp_paris" and len(items) > 21 and "Métro" in items[21]:
        address = info["place"].split(" - ")[0] + "\n" + items[21].replace("\n", " · ")
    fit(p, 34, 472, 455, 53, address, "BarB", 14, p.ink)
    p.link(33, 451, 460, 74, p.ref.maps)
    p.rect(509, 459, 301, 60, p.light)
    p.icon("laptop", 522, 477, 25, p.accent)
    p.txt(560, 485, "Votre espace stagiaire", "BarB", 14, p.accent)
    p.txt(560, 505, p.ref.portal.removeprefix("https://"), "Bar", 12.4, p.ink)
    p.link(509, 459, 301, 60, p.ref.portal)
    p.finish()


def paperwork(p, items=None):
    """Replace the generic checklist with the applicable deadline and recorded requests."""
    from .vtc import draw_qr

    p.begin(items=items, outline="Documents administratifs")
    p.side("paper")
    info = p.details
    label = "Dossier complet" if info["complete"] else "Votre dossier de formation"
    if info["signed"]:
        label += "  ·  Convention signée"
    p.txt(L, 44, label, "Cond", 26, p.ink)
    p.rect(L, 62, BW, 107, p.light)
    p.icon("paper" if info["complete"] else "clock", L + 15, 80, 24, p.accent)
    if info["complete"]:
        title = "Aucun justificatif à renvoyer"
        note = "Les pièces de votre dossier sont consultables dans votre espace stagiaire. Si votre situation change, contactez le centre de formation."
    else:
        title = "Dépôt des pièces  ·  7 jours avant l’entrée en formation"
        if info["deadline"]:
            title = (
                "Échéance passée le " if info["elapsed"] else "À déposer au plus tard le "
            ) + date.fromisoformat(info["deadline"]).strftime("%d/%m/%Y")
            title += "  ·  7 jours avant l’entrée"
        if info["missing"]:
            note = "Pièces à déposer ou à corriger  ·  " + ", ".join(info["missing"])
            if info["extra"]:
                extra = info["extra"]
                note += " et un autre justificatif." if extra == 1 else f" et {extra} autres justificatifs."
        else:
            note = (
                "Consultez la liste des pièces dans votre espace stagiaire. Si vous avez déjà déposé vos justificatifs, "
                "vérifiez leur statut avant de les renvoyer."
            )
        if info["elapsed"]:
            note += " En cas de pièce manquante, contactez le centre de formation."
    fit(p, L + 51, 76, BW - 68, 28, title, "BarB", 15.6, p.ink)
    fit(p, L + 51, 107, BW - 68, 55, note, "Bar", 13.2, p.ink)
    p.txt(L, 202, "Votre espace stagiaire", "Cond", 22.5, p.ink)
    p.paragraph(
        L,
        211,
        BW - 142,
        "Scannez le QR code ou ouvrez le lien. Connectez-vous avec votre nom de famille et votre date de naissance.",
        "Bar",
        13,
        p.ink,
        17,
    )
    p.txt(L, 276, p.ref.portal.removeprefix("https://"), "BarB", 14, p.accent)
    p.link(L, 254, BW - 143, 30, p.ref.portal)
    draw_qr(p, R - 117, 173, 117, p.ref.portal)
    p.line(L, 294, R, 294, RULE)
    p.icon("list", L, 307, 18, p.accent)
    p.txt(
        L + 27,
        321,
        "Avant votre venue" if info["complete"] else "Justificatifs à vérifier",
        "BarB",
        14.2,
        p.accent,
    )
    detail = p.items[5].replace(
        "La liste complète des documents à fournir est indiquée directement dans votre espace stagiaire. ", ""
    )
    detail = detail.replace(
        "À titre d’exemple, il peut notamment s’agir de", "Selon votre parcours, il peut s’agir de"
    )
    if not info["complete"]:
        detail += " Transmettez des documents complets, lisibles et en cours de validité."
    if info["complete"]:
        detail = "Vérifiez les dates et le lieu de votre rendez-vous sur votre convocation. Vous pouvez retrouver vos documents dans votre espace."
    fit(p, L, 330, BW, 66, detail, "Bar", 12.1, p.ink)
    if len(p.items) >= 12:
        first_day = p.items[9]
        if "enveloppe timbrée" in first_day:
            day = (
                "le premier jour de la période présentielle"
                if "période présentielle" in first_day
                else "le premier jour de formation"
            )
            first_day = f"Apportez {day} une grande enveloppe timbrée à votre nom et à votre adresse pour l’envoi de votre diplôme."
        p.rect(L, 401, BW, 53, p.ink)
        p.icon("mail", L + 13, 417, 20, p.bright)
        fit(p, L + 45, 411, BW - 58, 37, first_day, "BarB", 12.1, WHITE)
        warning = p.items[11]
        if info["complete"]:
            warning = "Le délai de dépôt est de 7 jours avant l’entrée en formation. Conservez vos justificatifs et signalez tout changement à l’accueil."
        elif "obligatoires pour pouvoir entrer" in p.items[10]:
            warning = "Votre dossier doit être complet pour entrer en formation"
            if "se présenter à l’examen" in p.items[10]:
                warning += " et vous présenter à l’examen"
            warning += ". Si vos pièces sont manquantes, illisibles, non conformes ou transmises hors délai, l’entrée en formation pourra vous être refusée sans remboursement."

        fit(p, L, 466, BW, 58, warning, "Bar", 11.6, MUTED)
    p.next = len(p.items)
    p.finish()


def heading_line(p):
    info = p.details
    label = "votre accompagnement VAE" if p.group == "vae" else "votre formation"
    if info["single"]:
        return f"Nous avons le plaisir de vous informer que {label} se déroulera le {info['first']}."
    return f"Nous avons le plaisir de vous informer que {label} se déroulera {info['period']}."


def training_letter(p, items, pictures):
    """The first appointment and venue come from the same fields as the signed letter."""
    from . import aps

    p.begin(items=items)
    p.side("building")
    aps.name_and_city(p, 2, 15)
    p.next = 8
    fit(p, L, 70, BW, 30, heading_line(p), "Bar", 13.2, p.ink)
    fit(p, L, 103, BW, 48, p.items[5], "Cond", 22, p.ink)
    note = "Retrouvez les dates de votre parcours dans le calendrier mensuel."
    if p.details["kind"] in {"desp_paris", "desp_puget"}:
        city = "Paris" if p.details["kind"] == "desp_paris" else "Puget-sur-Argens"
        note = f"La réunion de démarrage se déroule sur Zoom. Vous rejoindrez ensuite le centre de formation à {city} pour la période en présentiel."
    elif p.group == "vae":
        note = "Vos rendez-vous d’accompagnement sont organisés avec votre référent VAE."
    elif p.details["kind"] == "afc":
        note = (
            "Votre planning individuel précise les horaires de chaque module et les dates de vos évaluations."
        )
    elif p.group == "a3p":
        note = "Consultez les informations sur l’hébergement et la liste du matériel à prévoir à la fin de ce livret."
    elif p.group in ("aps", "desp"):
        note = "Présentez-vous au centre de formation pour l’accueil. Les dates de la formation à distance et en présentiel figurent dans votre calendrier."
    fit(p, L, 151, BW, 31, note, "Bar", 11.8, MUTED)
    half = (BW - 10) / 2
    if p.group == "vae":
        p.items[10] = "Début de l’accompagnement"
        p.items[12] = "Fin de l’accompagnement"
        p.items[9] = "DESP par la VAE" if "dirigeant" in p.items[9].lower() else p.items[9]
    elif p.details["kind"] == "afc":
        p.items[10] = "Accueil au centre de formation"
        p.items[11] = p.details["first"] + " à " + p.details["hour"]
    elif p.details["generic"] and not p.details["hour"]:
        p.items[10] = "Premier jour"
    aps.field(p, 8, L, 190, half, 59, 1, "paper", 17)
    aps.field(p, 10, L + half + 10, 190, half, 59, 1, "calendar", 20)
    aps.field(p, 12, L, 256, half, 72, 1, "clock", 18)
    aps.field(p, 14, L + half + 10, 256, half, 72, 3, "pin")
    if "map" in p.targets:
        p.jump(L + half + 10, 256, half, 72, "map")
    p.next = 21
    p.icon("mail", L, 348, 19, p.accent)
    p.paragraph(
        L + 30,
        342,
        BW - 30,
        "En cas d’absence ou de retard, prévenez le centre de formation dès que possible au 04 22 47 07 68 ou à ecole@integraleacademy.com.",
        "Bar",
        12,
        p.ink,
        15.2,
    )
    target = "stay" if "stay" in p.targets else "calendar"
    if target in p.targets:
        caption = "Hébergement et matériel" if target == "stay" else "Calendrier mensuel"
        p.txt(L, 396, f"{caption}  ·  Voir page {p.targets[target]}", "BarB", 12.3, p.accent)
        p.jump(L, 376, 258, 31, target)
    p.txt(L + 316, 396, f"Justificatifs  ·  Voir page {p.targets['docs']}", "BarB", 12.3, p.accent)
    p.jump(L + 309, 376, 270, 31, "docs")
    aps.sign(p, 21, 420, pictures)
    p.finish()


def module_letter(p, items, pictures, modules):
    """Keep distinct SSIAP/SST days and the timetable belonging to each module."""
    from . import aps
    from .dates import schedule_parts

    p.begin(items=items, outline="Convocation officielle en formation")
    p.side("building")
    aps.name_and_city(p, 2, 15)
    fit(
        p,
        L,
        68,
        BW,
        29,
        "Nous avons le plaisir de vous informer que votre formation se déroulera aux dates indiquées ci-dessous.",
        "Bar",
        13.2,
        p.ink,
    )
    fit(p, L, 97, BW, 48, items[5], "Cond", 21.5, p.ink)
    y = 154
    for name, when, hours, _ in modules:
        if name == items[5]:
            name = "Durée de formation"
        day, schedule = schedule_parts(when)
        p.rect(L, y, 201, 82, p.light)
        p.rect(L + 209, y, BW - 209, 82, p.light)
        p.icon("calendar", L + 12, y + 23, 21, p.accent)
        fit(p, L + 41, y + 23, 156, 28, name, "Cond", 17, p.ink)
        fit(p, L + 41, y + 52, 156, 24, hours.replace("\n", " · "), "BarB", 11.6, p.accent)
        p.txt(L + 221, y + 20, "Dates et horaires", "BarB", 10.9, p.accent)
        fit(p, L + 221, y + 23, BW - 232, 28, day, "Cond", 19, p.ink)
        fit(p, L + 221, y + 53, BW - 232, 24, schedule, "BarB", 12.3, MUTED)
        y += 89
    address = " · ".join(dict.fromkeys(simple(m[3]) for m in modules))
    p.icon("pin", L, y + 6, 19, p.accent)
    fit(p, L + 30, y + 6, BW - 31, 30, address, "BarB", 12.4, p.ink)
    p.jump(L, y, BW, 31, "map")
    if len(modules) == 2:
        fit(
            p,
            L,
            356,
            BW,
            18,
            "En cas de retard ou d’absence, prévenez le centre de formation au 04 22 47 07 68.",
            "Bar",
            11.6,
            p.ink,
        )
    if len(modules) == 1:
        p.line(L, 293, R, 293, RULE)
        p.icon("mail", L, 315, 20, p.accent)
        fit(
            p,
            L + 30,
            311,
            BW - 32,
            49,
            "En cas d’absence ou de retard, prévenez le centre de formation au 04 22 47 07 68 ou à ecole@integraleacademy.com.",
            "Bar",
            12.2,
            p.ink,
        )
    p.txt(L, 393, f"Calendrier mensuel  ·  Voir page {p.targets['calendar']}", "BarB", 12.3, p.accent)
    p.jump(L, 372, 265, 33, "calendar")
    p.txt(L + 316, 393, f"Justificatifs  ·  Voir page {p.targets['docs']}", "BarB", 12.3, p.accent)
    p.jump(L + 309, 372, 270, 33, "docs")
    p.next = len(items) - 3
    aps.sign(p, p.next, 420, pictures)
    p.finish()


def tips(p):
    """Two useful actions tied to the pages actually present for this learner."""
    if p.group == "a3p":
        return [
            (
                "stay",
                "Hébergement sur place",
                "Consultez les équipements du dortoir et les règles de vie avant de préparer votre séjour.",
            ),
            (
                "packing",
                "Matériel et tenues",
                "Vérifiez la liste du matériel obligatoire, des tenues de sport et des vêtements à prévoir pour les mises en situation.",
            ),
        ]
    if p.group == "vae":
        return [
            (
                "docs",
                "Préparer votre dossier",
                "Consultez les justificatifs demandés et conservez une copie des documents déposés.",
            ),
            (
                "exam" if "exam" in p.targets else "course",
                "Passage devant le jury" if "exam" in p.targets else "Suivre votre parcours",
                "Retrouvez les informations sur votre passage devant le jury."
                if "exam" in p.targets
                else "Consultez votre espace stagiaire pour le suivi des livrets. Le centre de formation vous communiquera votre date de jury.",
            ),
        ]
    if p.details["kind"] == "afc" or len(p.exam_pages) > 1:
        return [
            (
                "course",
                "Votre planning individuel",
                "Consultez le planning remis par le centre de formation pour connaître les horaires de chaque module.",
            ),
            (
                "exam",
                "Vos épreuves",
                "Chaque examen a sa propre convocation. Vérifiez le lieu, l’heure et la tenue demandée sur chacune d’elles.",
            ),
        ]
    return [
        (
            "docs",
            "Votre dossier",
            "Vérifiez les pièces demandées dans votre espace stagiaire. Consultez le statut de chaque document avant de le déposer à nouveau.",
        ),
        (
            "exam",
            "Le jour de l’examen",
            "Relisez votre convocation d’examen pour vérifier le lieu, l’heure d’arrivée et les consignes propres à l’épreuve.",
        )
        if "exam" in p.targets
        else (
            "rules",
            "En formation",
            "Pensez à la tenue adaptée aux exercices et consultez les règles de vie avant votre arrivée.",
        ),
    ]


def organisation(p, overview, calendar_number):
    p.begin(items=[p.ref.course_label, "Modalités de formation"], outline="Modalités de formation")
    p.side("calendar")
    fit(p, L, 17, BW, 53, overview.get("title") or p.title, "Cond", 26, p.ink)
    y = 78
    if overview.get("programme"):
        p.rect(L, y, BW, 84, p.light)
        p.icon("paper", L + 14, y + 16, 20, p.accent)
        p.txt(L + 47, y + 22, "Au programme", "BarB", 12, p.accent)
        fit(p, L + 47, y + 30, BW - 60, 48, overview["programme"], "Bar", 11.8, p.ink)
        y += 94
    p.txt(L, y + 19, "Calendrier prévisionnel", "Cond", 21.5, p.ink)
    y += 32
    events = sorted(p.ref.agenda.events, key=lambda e: (e.dates[0], e.kind != "opening"))
    available = 330 - y
    step = min(65, available / max(1, len(events)))
    for event in events:
        (fill, ink), icon = STYLES[event.kind]
        value = event.value()
        if event.daily_hours:
            value += "\n" + display_hours(event.daily_hours)
        if (
            event.kind in ("period", "centre")
            and not event.daily_hours
            and p.details["hour"]
            and len(events) == 1
        ):
            value += "\nAccueil à " + p.details["hour"]
        p.rect(L, y + step / 2 - 13, 28, 26, fill)
        p.icon(icon, L + 5, y + step / 2 - 9, 18, ink)
        label = event.label
        fit(p, L + 41, y + step / 2 - 9, 207, step - 7, label, "BarB", 12.4, p.ink)
        fit(
            p,
            L + 255,
            y + step / 2 - (17 if "\n" in value else 10),
            BW - 256,
            step - 4,
            value,
            "BarB",
            13.1,
            p.ink,
        )
        p.line(L, y + step - 1, R, y + step - 1, RULE)
        y += step
    y = max(257, y + 13)
    for i, (target, label, note) in enumerate(tips(p)):
        page = p.targets.get(target)
        x = L + i * 304
        p.rect(x, y, 291, 454 - y, p.light)
        p.icon("list" if i == 0 else "badge", x + 15, y + 16, 20, p.accent)
        fit(p, x + 44, y + 15, 234, 25, label, "BarB", 14.1, p.ink)
        fit(p, x + 15, y + 45, 261, 454 - y - 78, note, "Bar", 13.2, p.ink)
        if page:
            p.txt(x + 15, 438, f"Voir page {page}", "BarB", 11.8, p.accent)
            p.jump(x, y, 291, 454 - y, target)
    p.rect(L, 475, BW, 41, p.ink)
    p.icon("calendar", L + 13, 485, 20, p.bright)
    p.txt(L + 45, 501, f"Consulter le calendrier mensuel en page {calendar_number}", "BarB", 13, WHITE)
    p.link(L, 475, BW, 41, f"#p{calendar_number}")
    p.finish()


def paris_access(p):
    from desp_paris_venue import (
        BUS,
        FULL_ADDRESS,
        MAP_PATH,
        OTHER_METROS,
        PARKING,
        PRIMARY_METRO,
        SENTIER,
        WALK,
    )

    from .vtc import draw_qr

    p.begin(items=[p.ref.course_label, "Venir au centre de formation"])
    p.side("train")
    p.txt(L, 44, "Intégrale Academy Paris", "Cond", 27, p.ink)
    fit(p, L, 60, BW, 30, FULL_ADDRESS, "BarB", 14, p.accent)
    p.c.drawImage(str(MAP_PATH), L, p.H - 307, 390, 207, mask="auto")
    x = L + 410
    p.txt(x, 120, "Métro Bonne Nouvelle", "Cond", 19, p.ink)
    fit(p, x, 134, BW - 410, 52, PRIMARY_METRO.split(" · ", 1)[-1].capitalize(), "BarB", 12.5, p.accent)
    fit(p, x, 190, BW - 410, 110, WALK, "Bar", 12.5, p.ink)
    p.line(L, 329, R, 329, RULE)
    p.txt(L, 365, "Autres accès", "Cond", 21, p.ink)
    for i, line in enumerate([OTHER_METROS, SENTIER, "Bus " + BUS, PARKING]):
        fit(p, L, 380 + i * 32, 398, 30, line, "Bar", 12, p.ink)
    draw_qr(p, x + 36, 340, 122, p.ref.maps)
    p.txt(x + 24, 487, "Ouvrir l’itinéraire", "BarB", 14, p.accent)
    p.link(x, 335, BW - 410, 170, p.ref.maps)
    p.finish()


def standalone_portal(sheet):
    """Offer the same safe, public sign-in link on single-sheet invitations."""
    from .vtc import draw_qr

    sheet.line(24, 321, 167, 321, sheet.bright)
    sheet.txt(24, 351, "Votre espace stagiaire", "BarB", 12.3, WHITE)
    draw_qr(sheet, 43, 367, 105, sheet.ref.portal)
    sheet.txt(24, 495, "Scanner ou cliquer ici", "BarB", 11.3, WHITE)
    sheet.link(24, 475, 143, 32, sheet.ref.portal)
