"""Personalised exam letters for course booklets without a dedicated exam page."""

import re

import ssiap_qualifications
import vtc_practice
from .source import Block, Cell, puget_model


def exam_hours(settings):
    start, end = settings.get("time"), settings.get("end_time")
    return f"{start} – {end}" if start and end else ""


def security_hours(group, arrival, end=""):
    """Use one timetable for the booklet, the exam invitation and dossier inserts."""
    if not end:
        if arrival not in ("08:00", "08h00", "8h00", "08 h 00"):
            return "Fin à confirmer"
        end = {"aps":"16h00", "a3p":"18h00"}[group]
    return f"{arrival} – {end}"


def invitations(training, trainee, context, config, fr_date):
    template = config.get("convocation_template")
    family = context["convocation_famille"]
    if template not in ("convocationformation.docx", "convocationafc.docx", "convocationvtc.docx"):
        return None
    if context.get("maintien_ssiap") or ssiap_qualifications.maintenance(training) or family in ("sst", "habilitation", "mac_aps"):
        return None

    name = context.get("convocation_intitule") or context["formation_nom"]
    venue = context.get("convocation_site") or training.get("training_location") or training.get("crm_center") or ""
    if re.fullmatch(r"Puget(?:[ -]sur[ -]Argens)?|Côte d[’']Azur", venue.strip(), re.I):
        venue = context["lieu_formation"]
    rows = []

    def add(label, day, *, settings=None, kind="exam", instructions="", site=""):
        state = (training.get(settings) or {}) if settings else {}
        candidate = (state.get("candidates") or {}).get(str(trainee.get("id") or ""), {})
        if candidate.get("included") is False:
            return
        saved = state.get("config") or {}
        location = ", ".join(filter(None, (saved.get("location"), saved.get("address"))))
        day = fr_date(day) if day else ""
        time = saved.get("arrival_time") or saved.get("time") or ""
        # The common exam field in a combined session belongs to the APS examination.
        if not time and kind != "cma" and not (combined and settings == "ssiap_exam"):
            time = training.get("exam_time") or training.get("heure_examen") or ""
        rows.append(dict(label=label, day=day, kind=kind, instructions=instructions, time=time, duration=exam_hours(saved),
                         place=location or training.get("lieu_examen") or site))

    exam = training.get("exam_date") or training.get("date_examen")
    ssiap_day = training.get("ssiap_exam_date") or ((training.get("ssiap_exam") or {}).get("config") or {}).get("date")
    combined = config.get("slug") == "afc" or ssiap_qualifications.combined_aps_ssiap(" ".join(str(training.get(k) or "") for k in ("training_type", "type_formation", "name", "nom")))
    if combined:
        place = venue or context["lieu_formation"]
        add("APS", exam, settings="security_exam", site=place,
            instructions="Tenue d’examen APS : chemise blanche, veste et pantalon noirs, chaussures noires et cravate de sécurité.")
        add("SSIAP 1", ssiap_day, settings="ssiap_exam", site=place,
            instructions="Prévoyez un pantalon et des chaussures fermées adaptés aux épreuves pratiques.")
    elif family == "vtc":
        if vtc_practice.theory_pending(trainee):
            add("Examen théorique VTC", training.get("exam_theory_date") or training.get("date_examen_theorique"), kind="cma")
        # A CMA estimate must never become a dated event, including for practice-only offers.
        rows.append(dict(label="Examen pratique VTC", kind="cma", day="", time="", place="", duration="",
                         estimate=vtc_practice.exam_estimate(vtc_practice.exam_reference(training, trainee)),
                         instructions="Présentez votre convocation de la CMA et l’attestation de prêt du véhicule "
                                      "aux examinateurs le jour de l’épreuve."))
    elif family == "ssiap":
        number = ssiap_qualifications.level(training)
        course = ssiap_qualifications.COURSES.get(number, {})
        add(f"SSIAP {number}", ((training.get("ssiap_exam") or {}).get("config") or {}).get("date") or ssiap_day or exam, settings="ssiap_exam", site=venue or context["lieu_formation"],
            instructions=course.get("exams", ""))
        if rows and course.get("title"):
            rows[-1]["qualification"] = f"{course['title']} (SSIAP {number})"
    elif family == "vae":
        if exam:
            add(name, exam, kind="jury", site=venue)
    elif exam:
        add(name, exam, site=venue)
    return rows


def exam_qualification(label):
    return {
        "APS": "Agent de Prévention et de Sécurité (APS)",
        "A3P": "Agent de Protection Physique des Personnes (A3P)",
        "DESP": "Dirigeant d’entreprise de sécurité privée (DESP)",
        **{f"SSIAP {level}": f"{course['title']} (SSIAP {level})"
           for level, course in ssiap_qualifications.COURSES.items()},
        "SSIAP 1": "Agent de sécurité incendie et d’assistance à personnes (SSIAP 1)",
    }.get(label, label)


def exam_opening(qualification):
    reference = puget_model().pages[4]
    return reference[5].replace(exam_qualification("APS"), qualification)


def align_template_letters(source):
    """Use the APS wording in the dedicated A3P, DESP and SSIAP 1 letters as well."""
    reference = puget_model().pages[4]
    for index, page in enumerate(source.pages):
        if len(page) < 14 or page[1].casefold() != "convocation officielle à l’examen":
            continue
        qualification = (exam_qualification("SSIAP 1") if "SSIAP 1" in page[0] else
                         re.sub(r"^(?:Titre |TFP )", "", page[2]))
        source.replace_page_text(index, {page[5]: exam_opening(qualification),
                                         "Formation / épreuve": reference[6], "Examen final": reference[6],
                                         "Date / heure": reference[8]})


def add_pages(source, exams, person):
    position = 2
    if exams is None:
        return
    if len(source.pages) > position and "CALENDRIER DES EXAMENS" in source.pages[position][:2]:
        del source.pages[position]
        del source.blocks[position]
    if not exams:
        return

    def block(*lines):
        return Block([[Cell(list(lines), [])]])

    def fields(*pairs):
        return Block([[Cell([label, value], []) for label, value in pairs]])

    training_letter = source.blocks[1]
    signature = training_letter[-1]
    dated = next((b for b in reversed(training_letter) if b.text and b.text[0].startswith(("Fait à ", "Le "))), None)
    reference = puget_model().pages[4]
    address = next((line for block in training_letter for line in block.text
                    if line.split("\n")[0] == person), person)
    for exam in exams:
        label, date, kind = exam["label"], exam["day"], exam["kind"]
        if "estimate" in exam:
            title = "Informations sur l’examen VTC"
            invite = vtc_practice.EXAM_NOTICE
        elif kind == "cma":
            title = "Informations sur l’examen VTC"
            invite = "La Chambre de métiers et de l’artisanat vous adresse votre convocation officielle. Présentez-la le jour de l’épreuve. Elle précise votre horaire de passage et votre centre d’examen."
        elif not date:
            title = "Examen à programmer" if kind != "jury" else "Jury à programmer"
            invite = "Nous vous adresserons votre convocation dès que la date de passage aura été confirmée."
        elif kind == "jury":
            title = "Convocation officielle au jury"
            invite = "Nous avons le plaisir de vous convoquer devant le jury de validation des acquis de l’expérience pour votre certification."
        else:
            title = "Convocation officielle à l’examen"
            invite = exam_opening(exam.get("qualification") or exam_qualification(label))
        qualification = exam.get("qualification") or exam_qualification(label)
        section = [block("EXAMEN " + label if kind == "exam" else label, title), block(qualification), block(address), block(person + ","), block(invite)]
        fallback = "Voir la convocation de la CMA" if kind == "cma" else "À confirmer par le centre"
        when = date or "Date à confirmer"
        if exam["time"]:
            when += " à " + exam["time"]
        elif date:
            when += " · horaire " + ("communiqué par la CMA" if kind == "cma" else "à confirmer")
        if "estimate" in exam:
            section.append(fields((reference[6], label), ("Date estimée", exam["estimate"] or "À confirmer par la CMA")))
            section.append(fields(("Horaire de passage", fallback), (reference[12], fallback)))
        else:
            section.append(fields((reference[6], label), (reference[8], when)))
            section.append(fields((reference[10], exam.get("duration") or fallback), (reference[12], exam["place"] or fallback)))
        instructions = exam["instructions"]
        if kind != "cma" and date:
            instructions = (instructions + " " if instructions else "") + "Présentez-vous avec cette convocation et une pièce d’identité en cours de validité."
        if not instructions:
            instructions = ("Suivez les consignes figurant sur votre convocation de la CMA." if kind == "cma"
                            else "Conservez ce document jusqu’à la confirmation de votre passage.")
        section.extend([block("Consignes pour l’épreuve"), block(instructions),
                        block(reference[17])])
        if dated:
            section.append(dated)
        section.append(signature)
        source.blocks.insert(position, section)
        source.pages.insert(position, [line for item in section for line in item.text])
        position += 1
