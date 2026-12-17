"""Build a monthly calendar from the dates that apply to the individual invitation."""

from dataclasses import dataclass
from datetime import date

from training_days import is_aps_working_day
from vtc_practice import EXAM_NOTICE, estimated_label, theory_pending

from . import aps_calendar as grid
from .dates import display_hours, selected_days_label
from .drawing import BW, L, R

PERIOD = ("#E3E6F2", "#344560")
SST = ("#C9EBDD", "#19513F")
STYLES = {
    "remote": (grid.REMOTE, "laptop"),
    "centre": (grid.CENTRE, "building"),
    "period": (PERIOD, "calendar"),
    "sst": (SST, "people"),
    "exam": (grid.EXAM, "badge"),
    "opening": (("#FFE8AA", "#57421A"), "clock"),
}


def iso(value):
    value = str(value or "").strip()
    try:
        if "/" in value:
            day, month, year = value.split("/")
            return date(int(year), int(month), int(day)).isoformat()
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        return ""


def desp_periods(training, first, last):
    """Read each actual phase. A single known boundary can still appear on the cover."""
    remote_start = iso(training.get("dirigeant_remote_start"))
    remote_end = iso(training.get("dirigeant_remote_end"))
    centre_start = iso(training.get("dirigeant_in_person_start"))
    centre_end = iso(training.get("dirigeant_in_person_end"))
    remote = (remote_start or (iso(first) if remote_end else ""), remote_end)
    centre = (centre_start, centre_end or (iso(last) if centre_start else ""))
    return tuple(("", "") if a and b and a > b else (a, b) for a, b in (remote, centre))


def entries(training, trainee, context, slug):
    """The serialized rows also enter the cache key for existing trainee downloads."""
    rows = []

    def period(kind, label, start, end, *, daily_hours=""):
        a, b = iso(start), iso(end)
        if a and b and a <= b:
            rows.append(dict(kind=kind, label=label, start=a, end=b, daily_hours=daily_hours))

    def days(kind, label, dates, time="", *, daily_hours=""):
        selected = sorted({d for v in dates if (d := iso(v))})
        if selected:
            rows.append(dict(kind=kind, label=label, days=selected, time=time or "", daily_hours=daily_hours))

    first, last = context.get("date_debut_formation"), context.get("date_fin_formation")
    exam = context.get("date_examen")
    if slug == "vtc":
        if theory_pending(trainee):
            period(
                "remote",
                "Formation à distance",
                training.get("remote_start"),
                training.get("remote_end"),
            )
            days(
                "exam",
                "Examen théorique VTC",
                [
                    training.get("exam_theory_date")
                    or training.get("date_examen_theorique")
                ],
            )
        start, end = (
            context.get("heure_formation_pratique"),
            context.get("heure_fin_formation_pratique"),
        )
        times = " – ".join(t for t in (start, end) if t)
        if training.get("practice_training_date") or context.get(
            "mention_groupe_pratique"
        ):
            days(
                "centre",
                "Formation pratique VTC",
                [context.get("date_formation_pratique")],
                times,
            )
    elif slug.startswith("desp_"):
        remote, centre = desp_periods(training, first, last)
        period("remote", "Formation à distance", *remote)
        period("centre", "Au centre de formation", *centre)
        if not rows:
            period("period", "Période de formation", first, last)
        paris = slug == "desp_paris"
        days(
            "opening",
            "Lancement sur Zoom" if paris else "Accueil au centre de formation",
            [context.get("date_ouverture")],
            context.get("heure_convocation") or ("09h00" if paris else "08h30"),
        )
        days("exam", "Examen DESP", [exam], context.get("heure_examen") or "08h00")
    elif slug == "afc":
        period("period", "Période individuelle AFC", first, last)
        days(
            "opening",
            "Accueil au centre de formation",
            [context.get("date_convocation")],
            context.get("heure_convocation"),
        )
        days("exam", "Examen APS", [context.get("date_examen_aps")])
        days("exam", "Examen SSIAP 1", [context.get("date_examen_ssiap")])
    elif context.get("maintien_ssiap"):
        days("centre", context["parcours_label"], context["dates_parcours"].split(", "),
             daily_hours=context.get("horaires_ssiap", ""))
    elif slug == "ssiap":
        from ssiap_qualifications import level
        qualification = f"SSIAP {level(training)}"
        if context.get("periode_ssiap"):
            span = grid.numeric_dates(context["periode_ssiap"], 2)
            if span:
                period("centre", "Formation " + qualification, *span, daily_hours=context.get("horaires_ssiap", ""))
        else:
            period("centre", "Au centre de formation", first, last)
        if context.get("avec_sst"):
            days("sst", "Formation SST", context["dates_sst"].split(" et "), daily_hours=context.get("horaires_sst", ""))
        days("exam", "Examen " + qualification, [exam], context.get("heure_examen"))
    else:
        label = "Période du parcours VAE" if slug == "vae" else "Période de formation"
        # For a date range alone the calendar shows the extent of the session;
        # it makes no claim about individual attendance, including for split A3P cohorts.
        period("period", label, first, last)
        days(
            "exam",
            "Jury VAE" if slug == "vae" else "Examen",
            [exam],
            (context.get("heure_examen") or "08h00") if slug == "a3p" else "",
        )
    # Cover, calendar and personalised letters draw from the same examinations.
    letters = context.get("convocations_examens")
    if letters is not None:
        rows = [r for r in rows if r["kind"] != "exam"]
        for letter in letters:
            if "estimate" in letter:
                continue
            label = letter["label"]
            if letter["kind"] == "jury":
                label = "Jury VAE"
            elif letter["kind"] != "cma":
                label = "Examen " + label
            days("exam", label, [letter["day"]], letter["time"])
    if slug == "vtc":
        rows.sort(key=lambda event: event.get("start") or event["days"][0])
    return rows


@dataclass(frozen=True)
class Event:
    kind: str
    label: str
    dates: tuple
    interval: bool
    time: str
    daily_hours: str = ""

    @classmethod
    def load(cls, item):
        interval = "start" in item
        values = [item["start"], item["end"]] if interval else item["days"]
        return cls(
            item["kind"],
            item["label"],
            tuple(date.fromisoformat(d) for d in values),
            interval,
            item.get("time", ""),
            item.get("daily_hours", ""),
        )

    def includes(self, day):
        if not self.interval:
            return day in self.dates
        return self.dates[0] <= day <= self.dates[-1] and (
            self.kind != "centre" or is_aps_working_day(day)
        )

    def value(self):
        values = [d.strftime("%d/%m/%Y") for d in self.dates]
        if self.interval and values[0] != values[-1]:
            return "Du " + values[0] + " au " + values[-1]
        if len(values) > 3:
            return f"{len(values)} journées · du {values[0]} au {values[-1]}"
        if not self.interval and len(self.dates) > 1:
            text = selected_days_label(self.dates)
        else:
            text = values[0]
        return text + (" · " + self.time if self.time else "")


class Agenda:
    def __init__(self, rows, *, practice_estimate=None):
        self.events = [Event.load(e) for e in rows]
        self.practice_estimate = practice_estimate
        self.opening = next(
            (e.dates[0] for e in self.events if e.kind == "opening"), None
        )
        dates = [d for e in self.events for d in e.dates]
        self.groups = [] if not dates and practice_estimate is not None else grid.month_groups(dates)

    def color(self, day):
        # An examination or a specifically booked appointment takes precedence over a period.
        events = sorted(self.events, key=lambda e: (e.kind != "exam", e.interval))
        for e in events:
            if e.kind != "opening" and e.includes(day):
                return STYLES[e.kind][0]
        return grid.OFF

    def cover(self, p, page_number, period=None):
        """Show each individual training phase and examination on the first page."""
        from .flow import fitted

        phases = sorted((e for e in self.events if e.kind != "opening"), key=lambda e: e.dates[0])
        if not phases and self.practice_estimate is None:
            return False
        # A single group of selected days is already printed in full below.
        if period and not (len(phases) == 1 and phases[0].daily_hours and not phases[0].interval):
            fitted(p, 455, 20, 343, 17, period[0], "BarB", 9.5, p.accent)
            fitted(p, 455, 38, 342, 22, " ".join(period[1:]), "Bar", 12, p.ink)
        fitted(p, 455, 55, 318, 40, "Vos dates de formation", "Cond", 31, p.ink)
        p.icon("calendar", 781, 60, 25, p.accent)
        p.line(455, 98, 808, 98)
        available = 163 if self.practice_estimate is not None else 242
        step = min(81, available / max(1, len(phases)))
        for i, event in enumerate(phases):
            y = 110 + i * step
            p.icon(STYLES[event.kind][1], 456, y + 9, 25, p.accent)
            fitted(p, 499, y, 309, 22, event.label, "BarB", 12, p.accent)
            fitted(p, 499, y + 20, 309, step - 27, event.value(), "Cond", 24, p.ink)
            if i + 1 < len(phases):
                p.line(455, y + step - 9, 808, y + step - 9)
        if self.practice_estimate is not None:
            y = 110 + len(phases) * step
            p.rect(455, y, 353, 72, p.light)
            p.icon("badge", 464, y + 9, 22, p.accent)
            p.txt(495, y + 17, "Examen pratique VTC", "BarB", 12, p.accent)
            fitted(p, 495, y + 19, 305, 24, estimated_label(self.practice_estimate), "Cond", 18, p.ink)
            fitted(p, 495, y + 42, 300, 27, "La Chambre de métiers et de l’artisanat (CMA) vous enverra une convocation avec la date exacte.", "Bar", 10.6, p.ink)
        if page_number:
            p.link(455, 52, 353, 50 + len(phases) * step, f"#p{page_number}")
        return True

    def organisation(self, p, overview, calendar_number):
        """Course-specific counterpart to the APS page preceding the monthly calendar."""
        if getattr(p.ref, "guide", None):
            from .guide import organisation
            return organisation(p, overview, calendar_number)
        from .flow import fitted

        p.begin(items=[p.ref.course_label, "Modalités de formation"], outline="Modalités de formation")
        p.side("calendar")
        fitted(p, L, 18, BW, 49, overview["title"], "Cond", 27, p.ink)
        y = 81
        if overview.get("programme"):
            p.rect(L, y, BW, 95, p.light)
            p.icon("paper", L + 15, y + 22, 23, p.accent)
            p.txt(L + 52, y + 25, "Programme", "BarB", 12, p.accent)
            fitted(p, L + 52, y + 36, BW - 68, 51, overview["programme"], "Bar", 11.6, p.ink)
            y += 116
        p.txt(L, y + 20, "Calendrier prévisionnel", "Cond", 23, p.ink)
        p.rect(L, y + 34, BW, 26, p.light)
        p.txt(L + 37, y + 51, "Étape du parcours", "BarB", 11, p.accent)
        p.txt(L + 292, y + 51, "Dates et horaires", "BarB", 11, p.accent)
        y += 66
        events = sorted(self.events, key=lambda event: event.dates[0])
        bottom = 390 if self.practice_estimate is not None else 458
        step = min(58, (bottom - y) / max(1, len(events)))
        for event in events:
            p.icon(STYLES[event.kind][1], L + 5, y + 5, 18, p.accent)
            fitted(p, L + 37, y + 3, 244, step - 8, event.label, "BarB", 12, p.ink)
            when = event.value()
            if event.daily_hours:
                when += "\n" + display_hours(event.daily_hours)
            fitted(p, L + 292, y + 3, BW - 299, step - 8, when, "Bar", 12, p.ink)
            p.line(L, y + step - 3, R, y + step - 3)
            y += step
        if self.practice_estimate is not None:
            p.icon("badge", L + 5, y + 9, 18, p.accent)
            p.txt(L + 37, y + 23, "Examen pratique VTC", "BarB", 12, p.ink)
            p.txt(L + 292, y + 23, estimated_label(self.practice_estimate), "BarB", 12, p.accent)
            fitted(p, L + 37, y + 31, BW - 46, 36, EXAM_NOTICE, "Bar", 11.6, p.ink)
        p.rect(L, 477, BW, 39, p.ink)
        p.icon("calendar", L + 12, 485, 20, p.bright)
        p.txt(L + 44, 502, f"Consulter le calendrier mensuel en page {calendar_number}", "BarB", 12, "#FFFFFF")
        p.link(L, 477, BW, 39, f"#p{calendar_number}")
        p.finish()

    def page(self, p, months, family_name):
        title = grid.span_title(months)
        p.begin(
            items=[family_name, "Calendrier mensuel"],
            outline="Calendrier mensuel · " + title,
        )
        p.side("calendar")
        self.body(p, months)
        p.finish()

    def body(self, p, months):
        title = grid.span_title(months)
        p.txt(L, 45, title, "Cond", 29, grid.INK)
        half = (BW - 12) / 2
        count = min(2, len(self.events))
        for i, event in enumerate(self.events[:count]):
            x = L + i * (half + 12)
            w = BW if count == 1 else half
            (fill, ink), icon = STYLES[event.kind]
            grid.rounded(p, x, 62, w, 57, fill)
            p.icon(icon, x + 12, 78, 21, ink)
            if event.kind == "opening":
                grid.opening_mark(p, x + 2, 64, 9)
            p.paragraph(x + 43, 69, w - 51, event.label, "BarB", 11.2, ink)
            p.paragraph(x + 43, 88, w - 51, event.value(), "Bar", 11.2, ink, 12)
        grid.month_grids(p, months, self)
        p.line(L, 434, R, 434, grid.LINE)
        if self.practice_estimate is not None:
            x = L + (half + 12 if len(self.events) > 2 else 0)
            p.txt(x, 452, "Examen pratique VTC · " + estimated_label(self.practice_estimate), "BarB", 10.8, p.accent)
            p.paragraph(x, 457, R - x, "La CMA vous enverra une convocation avec la date exacte.", "Bar", 10.4, grid.MUTED)
        for i, event in enumerate(self.events[2:]):
            x = L + i % 2 * (half + 12)
            y = 443 + 30 * (i // 2)
            (fill, ink), icon = STYLES[event.kind]
            if event.kind == "opening":
                grid.opening_mark(p, x, y + 4, 11)
            else:
                grid.rounded(p, x, y + 1, 16, 15, fill, 2)
            p.paragraph(x + 22, y - 3, half - 24, event.label, "BarB", 10.5, grid.INK)
            p.paragraph(
                x + 22, y + 12, half - 24, event.value(), "Bar", 10.6, grid.MUTED
            )
        grid.rounded(p, L, 490, 12, 11, grid.OFF[0], 2)
        p.txt(L + 18, 500, "Autres jours", "Bar", 10.2, grid.MUTED)
        grid.holiday_mark(p, L + 117, 495, 3.5)
        p.txt(L + 128, 500, "Jour férié", "Bar", 10.2, grid.MUTED)
        p.txt(R - 147, 521, "Sous réserve de modifications.", "BarB", 10.3, grid.MUTED)
