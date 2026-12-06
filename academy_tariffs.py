"""Public TTC tuition per trainee, based on the session's start date."""
import re

PUBLIC_YEAR = 2027
RATES_2026 = {
    "APS": 1650, "A3P": 4200, "DIRIGEANT INITIAL": 4300, "DIRIGEANT VAE": 3800,
    "VTC": 1500, "VTC PRATIQUE": 600, "SSIAP 1": 980, "SSIAP 1 + SST": 1230,
    "PACK APS + A3P": 5300, "PACK APS + SSIAP 1": 2630,
}
RATES_2027 = {
    **RATES_2026, "APS": 1700, "A3P": 4250, "DIRIGEANT INITIAL": 4350, "DIRIGEANT VAE": 3850,
    "SSIAP 3": 3900, "RECYCLAGE SSIAP 1": 250, "REMISE À NIVEAU SSIAP 1": 350,
}
_ALIASES = {
    "DIRIGEANT": "DIRIGEANT INITIAL", "DESP": "DIRIGEANT INITIAL", "DESP INITIAL": "DIRIGEANT INITIAL",
    "DESP VAE": "DIRIGEANT VAE", "VAE DESP": "DIRIGEANT VAE", "CHAUFFEUR VTC": "VTC",
    "APR": "A3P", "APS + SSIAP 1": "PACK APS + SSIAP 1", "APS + A3P": "PACK APS + A3P",
    "SSIAP1": "SSIAP 1", "SSIAP3": "SSIAP 3",
}


def start_year(value):
    match = re.search(r"(?<!\d)(20\d{2})(?!\d)", str(value or ""))
    return int(match[1]) if match else None


def public_fee(course, start=None, *, default_year=PUBLIC_YEAR):
    year = start_year(start) or default_year
    if year is None or year > PUBLIC_YEAR:
        return None
    rates = RATES_2027 if year == PUBLIC_YEAR else RATES_2026
    key = " ".join(str(course or "").upper().split())
    return rates.get(_ALIASES.get(key, key))
