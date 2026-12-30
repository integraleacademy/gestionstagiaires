"""Personalised pre-course reminder. Reuse the official PDF's individual schedule."""
import json
from datetime import date

from academy_convocations.agenda import DESP_OPENING, Event, iso
from academy_convocations.dates import display_hours, period_label, selected_days_label
from email_design import _templates


_TITLE = "Nous vous attendons dans quelques jours"
_WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")

# Keep the Academy header and signature. Only the venue printed on the individual
# invitation belongs in this message, not the directory of other training sites.
_TEMPLATE = _templates.from_string("""
{% extends "emails/_base.html" %}
{% block email_styles %}<style>h1.academy-title{max-width:390px;margin:0 auto!important;text-wrap:balance}</style>{% endblock %}
{% block email_content %}
<p style="margin:0 0 12px;font-size:19px;color:#102c5c"><strong>Bonjour{% if first %} {{ first }}{% endif %},</strong></p>
<p style="margin:0 0 22px">Nous avons hâte de vous retrouver pour votre {% if vae %}parcours{% else %}formation{% endif %} <strong>{{ course }}</strong>. Vous trouverez votre convocation en pièce jointe.</p>
{% if appointment %}
<table role="presentation" width="100%" border="0" cellpadding="0" cellspacing="0" style="width:100%;margin:0 0 24px">
  <tr><td bgcolor="#eef4ff" style="padding:18px 20px;background:#eef4ff;border-left:4px solid #285ac8;border-radius:0 12px 12px 0">
    <p style="margin:0 0 6px;font-size:12px;line-height:1.45;letter-spacing:1.3px;font-weight:bold;text-transform:uppercase;color:#2754b6">{{ appointment.label }}</p>
    <p style="margin:0;font-size:21px;line-height:1.35;color:#102c5c"><strong>{{ appointment.when }}</strong></p>
    {% if aps_opening %}<p style="margin:9px 0 0;font-size:15px;line-height:1.55">Votre présence au centre de formation est obligatoire pour cette réunion, même si les cours à distance commencent le même jour.</p>{% endif %}
    {% if appointment.detail %}<p style="margin:9px 0 0;font-size:15px;line-height:1.55">{{ appointment.detail }}</p>{% endif %}
  </td></tr>
</table>
{% endif %}
{% if dates %}
<h2 style="margin:0 0 8px;color:#102c5c;font-size:21px;line-height:1.4">Votre calendrier de formation</h2>
<table role="presentation" width="100%" border="0" cellpadding="0" cellspacing="0" style="width:100%;margin:0 0 20px">
  {% for label, when, details in dates %}
  <tr>
    <td width="38" valign="top" style="width:38px;padding:15px 0;border-bottom:1px solid #e3eaf4">
      <div style="width:27px;line-height:27px;text-align:center;border-radius:8px;font-size:13px;font-weight:bold;background:#e8f4f0;color:#16604d">{{ "%02d"|format(loop.index) }}</div>
    </td>
    <td style="padding:13px 0;border-bottom:1px solid #e3eaf4;line-height:1.5">
      <strong style="font-size:16px;color:#102c5c">{{ label }}</strong><br>
      {{ when }}{% if details %}<br><span style="font-size:14px;color:#4a5e79">{{ details }}</span>{% endif %}
    </td>
  </tr>
  {% endfor %}
</table>
{% endif %}
{% if site %}<p style="margin:0 0 20px;font-size:15px"><strong style="color:#102c5c">Lieu du présentiel</strong><br>{{ site }}</p>{% endif %}
{% if presence_url %}
<p style="margin:0 0 16px">{{ response }} Vous pouvez modifier votre réponse jusqu’au jour de la formation inclus.</p>
<p style="margin:0 0 22px"><a class="cta" href="{{ presence_url }}" style="display:block;text-align:center;background:#285ac8;border-radius:10px;padding:15px 20px;color:#fff;text-decoration:none;font-weight:bold">Répondre à ma convocation</a></p>
<p style="margin:0 0 16px">Vous prendrez en main le véhicule à doubles commandes et vous vous entraînerez en conditions d’examen avec votre formateur.</p>
<p style="margin:0 0 16px">{{ exam_notice }} <strong>Présentez au jury l’attestation de prêt du véhicule jointe à votre convocation.</strong> Sans elle, le jury peut prononcer un ajournement.</p>
{% if theory_passed %}<p style="margin:0 0 16px">Si la Chambre de métiers et de l’artisanat vous demande le nom de l’établissement qui fournit le véhicule, indiquez <strong>Intégrale Sécurité Formations</strong>.</p>{% endif %}
<p style="margin:0"><a style="color:#285ac8" href="{{ portal }}">Accéder à mon espace stagiaire</a></p>
{% else %}
<p style="margin:0 0 18px">Avant votre formation, pensez à lire votre convocation pour vérifier les horaires, les documents à apporter et les consignes à suivre.</p>
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>
  <td align="center" bgcolor="#285ac8" style="background:#285ac8;border-radius:10px;text-align:center"><a href="{{ portal }}" class="cta" style="display:block;background:#285ac8;border-radius:10px;padding:15px 18px;line-height:1.45;text-align:center;color:#fff;font-weight:bold;text-decoration:none">Accéder à mon espace stagiaire</a></td>
</tr></table>
{% endif %}
{% endblock %}
{% block email_footer %}
<tr><td bgcolor="#102c5c" align="center" style="background:#102c5c;text-align:center;padding:20px 24px;border-radius:0 0 20px 20px;font-size:12px;line-height:1.7;color:#dce7ff">
  <a style="color:#fff;text-decoration:none" href="https://www.integraleacademy.com"><strong>Intégrale Academy</strong></a>
  <br>SIREN 840 899 884 · NDA 93830600283<br>La déclaration d’activité ne vaut pas agrément de l’État.
</td></tr>
{% endblock %}
""")


def _day(value):
    day = date.fromisoformat(iso(value))
    return _WEEKDAYS[day.weekday()].capitalize() + " " + period_label(day, day).removeprefix("Le ")


def _dates(context, guide, appointment):
    events = [Event.load(row) for row in json.loads(context["calendrier_session"])]
    # Share the exact date and time with the header. APS has no independent
    # opening event in the PDF agenda. AFC keeps its individual welcome.
    rows = []
    if appointment.get("opening"):
        rows.append(("Réunion de démarrage", appointment["when"], appointment["opening"]))
    # The APS calendar is rendered by its own PDF template. Its general agenda
    # only has the overall period, which would hide the move to on-site classes.
    if context.get("aps_distance_longue") and context.get("aps_centre_longue"):
        rows.append(("Formation à distance", context["aps_distance_longue"].capitalize(), ""))
        rows.append(("Au centre de formation", context["aps_centre_longue"].capitalize(), ""))
        events = [event for event in events if event.kind == "exam"]
    for event in sorted(events, key=lambda e: (e.dates[0], e.kind != "opening")):
        if event.kind == "opening" and appointment.get("opening"):
            continue
        if guide.get("single") and event.kind == "period" and guide.get("hour"):
            continue
        if event.interval:
            when = period_label(*event.dates)
        else:
            when = selected_days_label(event.dates)
        detail = display_hours(event.daily_hours or event.time)
        if event.kind == "exam" and guide.get("kind") == "aps" and not guide["generic"]:
            detail = guide.get("exam_time") or detail
        rows.append((event.label, when, detail))
    return rows


def _first_meeting(context, guide, *, individual_aps=False):
    kind = guide["kind"]
    zoom = kind in {"desp_paris", "desp_puget"}
    when = _day(guide["first"])
    if guide["hour"] and kind != "vae" and not (context.get("horaires_ssiap") or context.get("horaires_sst")):
        when += " à " + guide["hour"]
    label = "Premier jour de formation"
    opening = ""
    if kind == "vae":
        label = "Début de votre accompagnement"
    elif zoom:
        label = DESP_OPENING
        opening = "En visioconférence sur Zoom"
    elif kind == "aps" and not guide["generic"] and not individual_aps:
        label = "Réunion de démarrage au centre de formation"
        opening = "En présentiel au centre de formation"
    site = guide.get("place", "")
    if kind == "desp_paris" and not context.get("lieu_presentiel_paris"):
        # Historical Paris records may have a generic Puget fallback.
        site = ""
    if kind == "vae" or individual_aps:
        site = ""
    return {"label": label, "when": when, "detail": "" if zoom else site, "opening": opening}, site if zoom else ""


def build_email(host, session, trainee):
    """Return the subject, HTML and optional VTC invitation for the usual send path."""
    if host.vtc_individual_offers.is_vtc(session) and host.vtc_individual_offers.vehicle(trainee):
        # A vehicle loan is not a class. Keep the specific instructions for examiners.
        return host._prepare_convocation_mail(session, trainee)
    context = host._build_aps_convocation_context(session, trainee)
    short, course = host._convocation_email_training_labels(session)
    invitation = None
    extra = {}
    if host.vtc_practice.supported(session):
        slot = host._vtc_practice_appointment(session, trainee)
        url, invitation = host.vtc_presence.prepare(host._public_base_url(), session, trainee, slot)
        answer = (host.vtc_presence.status(session, trainee, slot) or {}).get("code")
        response = {
            "present": "Vous avez déjà utilisé ce lien pour confirmer votre présence. Merci !",
            "absent": "Vous avez signalé votre absence.",
        }.get(answer, "Merci de confirmer votre présence ou de nous signaler votre absence.")
        extra.update(presence_url=url, response=response, exam_notice=host.vtc_practice.EXAM_NOTICE,
                     theory_passed=host.vtc_practice.theory_passed(trainee))
        short, course = "VTC", "pratique VTC"
        appointment = {
            "label": "Formation pratique VTC" + (f" · Groupe {slot['group']}" if slot["group"] else ""),
            "when": f"{_day(slot['date'])} de {slot['start']} à {slot['end']}",
            "detail": context["lieu_formation"],
        }
        site, rows = "", []
    else:
        guide = context["convocation_organisation"]["guide"]
        short = context.get("parcours_label") or context.get("convocation_intitule") or short
        extra["vae"] = guide["kind"] == "vae"
        individual_aps = bool(session.get("individual_aps_access"))
        if guide["kind"].startswith("desp_"):
            short = "DESP"
        elif guide["kind"] == "afc":
            short = "AFC"
        if guide["generic"] or context.get("parcours_label"):
            course = short
        appointment, site = _first_meeting(context, guide, individual_aps=individual_aps)
        extra["aps_opening"] = guide["kind"] == "aps" and bool(appointment["opening"])
        rows = _dates(context, guide, appointment)
    subject = " ".join(f"Rappel · Votre convocation {short} · {appointment['when']} – Intégrale Academy".split())
    body = _TEMPLATE.render(
        email_heading=_TITLE, email_eyebrow="VOTRE CONVOCATION", email_subtitle=short,
        email_preheader=appointment["label"] + " · " + appointment["when"],
        first=context["prenom"], course=course, appointment=appointment,
        dates=rows, site=site, portal=context["espace_stagiaire_url"], **extra,
    )
    return subject, body, invitation
