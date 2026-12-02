"""Display the dates selected for an invitation without filling gaps in attendance."""

import re
from itertools import takewhile

from .aps_calendar import DATE_FIELD, MONTHS, numeric_dates


def _day_label(day, following=None):
    label = "1er" if day.day == 1 else str(day.day)
    if following and (day.year, day.month) == (following.year, following.month):
        return label
    label += " " + MONTHS[day.month]
    return label if following and day.year == following.year else f"{label} {day.year}"


def period_label(start, end):
    if start == end:
        return "Le " + _day_label(start)
    return f"Du {_day_label(start, end)} au {_day_label(end)}"


def selected_days_label(days):
    # Callers provide individual, ordered days. A range is truthful only if every day is present.
    if all((later - earlier).days == 1 for earlier, later in zip(days, days[1:])):
        return period_label(days[0], days[-1])
    labels = [_day_label(day, following) for day, following in zip(days, days[1:])]
    return "Les " + ", ".join(labels) + " et " + _day_label(days[-1])


_DATE_LIST_LINE = re.compile(rf"{DATE_FIELD.pattern}(?:(?:,\s*| et ){DATE_FIELD.pattern})*")
_TIME = r"([01]?\d|2[0-3])\s*[h:]\s*([0-5]\d)"
_SLOT = re.compile(rf"{_TIME}\s*(?:[-–—]|à)\s*{_TIME}", re.I)


def display_hours(hours):
    slots = [_SLOT.fullmatch(part.strip()) for part in re.split(r"\s*(?:/|\n|\bet\b)\s*", hours)]
    if not all(slots):
        return hours
    formatted = []
    for slot in slots:
        start, start_minutes, end, end_minutes = slot.groups()
        formatted.append(f"{start} h {start_minutes} – {end} h {end_minutes}")
    return " · ".join(formatted)


def schedule_parts(value):
    """Keep arbitrary Word wording intact. Only reformat unambiguous date and time lists."""
    lines = value.splitlines()
    if not lines:
        return "", ""
    date_lines = list(takewhile(_DATE_LIST_LINE.fullmatch, lines))
    headline, details = lines[0], lines[1:]
    if date_lines:
        raw = " ".join(date_lines)
        days = numeric_dates(raw, len(DATE_FIELD.findall(raw)))
        if days and all(a < b for a, b in zip(days, days[1:])):
            headline, details = selected_days_label(days), lines[len(date_lines):]
    elif re.fullmatch(rf"du {DATE_FIELD.pattern} au {DATE_FIELD.pattern}", headline, re.I):
        if dates := numeric_dates(headline, 2):
            headline = period_label(*dates)
    return headline, display_hours("\n".join(details))
