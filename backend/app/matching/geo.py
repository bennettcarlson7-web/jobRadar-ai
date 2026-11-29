"""Country, region and time-zone recognition for location strings and eligibility text."""
from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

COUNTRIES: dict[str, tuple[str, ...]] = {
    "US": ("united states", "united states of america", "usa", "u.s.", "u.s.a.", "us"),
    "CA": ("canada",), "GB": ("united kingdom", "uk", "u.k.", "great britain", "england", "scotland", "wales"),
    "IE": ("ireland",), "DE": ("germany", "deutschland"), "FR": ("france",), "NL": ("netherlands", "holland"),
    "ES": ("spain",), "PT": ("portugal",), "IT": ("italy",), "PL": ("poland",), "SE": ("sweden",),
    "NO": ("norway",), "DK": ("denmark",), "FI": ("finland",), "CH": ("switzerland",), "AT": ("austria",),
    "BE": ("belgium",), "CZ": ("czech republic", "czechia"), "RO": ("romania",), "UA": ("ukraine",),
    "GR": ("greece",), "HU": ("hungary",), "BG": ("bulgaria",), "HR": ("croatia",), "RS": ("serbia",),
    "EE": ("estonia",), "LT": ("lithuania",), "LV": ("latvia",), "SK": ("slovakia",), "SI": ("slovenia",),
    "IN": ("india",), "SG": ("singapore",), "AU": ("australia",), "NZ": ("new zealand",), "JP": ("japan",),
    "KR": ("south korea", "korea"), "CN": ("china",), "HK": ("hong kong",), "TW": ("taiwan",),
    "PH": ("philippines",), "VN": ("vietnam",), "ID": ("indonesia",), "MY": ("malaysia",), "TH": ("thailand",),
    "PK": ("pakistan",), "BD": ("bangladesh",), "IL": ("israel",), "AE": ("united arab emirates", "uae"),
    "TR": ("turkey", "türkiye"), "EG": ("egypt",), "ZA": ("south africa",), "NG": ("nigeria",), "KE": ("kenya",),
    "BR": ("brazil", "brasil"), "MX": ("mexico", "méxico"), "AR": ("argentina",), "CO": ("colombia",),
    "CL": ("chile",), "PE": ("peru",), "UY": ("uruguay",), "CR": ("costa rica",),
}
EU = {"AT", "BE", "BG", "HR", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "NL", "PL",
      "PT", "RO", "SK", "SI", "ES", "SE"}
REGIONS: dict[str, set[str]] = {
    "european union": EU, "eu": EU,
    "europe": EU | {"GB", "CH", "NO", "UA", "RS"},
    "emea": EU | {"GB", "CH", "NO", "UA", "RS", "IL", "AE", "TR", "EG", "ZA", "NG", "KE"},
    "latam": {"BR", "MX", "AR", "CO", "CL", "PE", "UY", "CR"}, "latin america": {"BR", "MX", "AR", "CO", "CL", "PE", "UY", "CR"},
    "south america": {"BR", "AR", "CO", "CL", "PE", "UY"},
    "apac": {"IN", "SG", "AU", "NZ", "JP", "KR", "CN", "HK", "TW", "PH", "VN", "ID", "MY", "TH"},
    "asia": {"IN", "SG", "JP", "KR", "CN", "HK", "TW", "PH", "VN", "ID", "MY", "TH", "PK", "BD"},
    "north america": {"US", "CA", "MX"}, "americas": {"US", "CA", "MX", "BR", "AR", "CO", "CL", "PE", "UY", "CR"},
    "nordics": {"SE", "NO", "DK", "FI"}, "dach": {"DE", "AT", "CH"},
}
US_STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC "
                "ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split())
CITIES = {
    "san francisco": "US", "new york": "US", "nyc": "US", "seattle": "US", "austin": "US", "boston": "US",
    "chicago": "US", "los angeles": "US", "denver": "US", "atlanta": "US", "miami": "US", "washington": "US",
    "toronto": "CA", "vancouver": "CA", "montreal": "CA", "london": "GB", "manchester": "GB", "dublin": "IE",
    "berlin": "DE", "munich": "DE", "hamburg": "DE", "paris": "FR", "amsterdam": "NL", "madrid": "ES",
    "barcelona": "ES", "lisbon": "PT", "warsaw": "PL", "krakow": "PL", "stockholm": "SE", "copenhagen": "DK",
    "zurich": "CH", "vienna": "AT", "prague": "CZ", "bangalore": "IN", "bengaluru": "IN", "hyderabad": "IN",
    "pune": "IN", "tel aviv": "IL", "sydney": "AU", "melbourne": "AU", "tokyo": "JP", "seoul": "KR",
    "são paulo": "BR", "sao paulo": "BR", "mexico city": "MX", "buenos aires": "AR", "bogota": "CO",
}
WORLDWIDE = re.compile(r"\b(anywhere|worldwide|world-wide|globally|global remote|remote[ -]?global|work from anywhere|"
                       r"any (country|location|timezone|time zone))\b", re.I)
_ALIAS_RE: list[tuple[re.Pattern[str], str]] = []
for code, names in COUNTRIES.items():
    for n in names:
        flags = 0 if n in ("us", "uk") else re.I
        pat = n.upper() if n in ("us", "uk") else re.escape(n)
        _ALIAS_RE.append((re.compile(rf"(?<![A-Za-z]){pat}(?![A-Za-z])", flags), code))
_REGION_RE = [(re.compile(rf"(?<![A-Za-z]){re.escape(r)}(?![A-Za-z])", re.I if r != "eu" else 0), r)
              for r in REGIONS if r != "eu"] + [(re.compile(r"(?<![A-Za-z])EU(?![A-Za-z])"), "eu")]
_STATE_RE = re.compile(r",\s*(" + "|".join(sorted(US_STATES)) + r")\b")


def countries_in(text: str) -> set[str]:
    found: set[str] = set()
    if not text:
        return found
    for pattern, code in _ALIAS_RE:
        if pattern.search(text):
            found.add(code)
    if _STATE_RE.search(text):
        found.add("US")
    low = text.lower()
    for city, code in CITIES.items():
        if re.search(rf"(?<![a-z]){re.escape(city)}(?![a-z])", low):
            found.add(code)
    return found


def regions_in(text: str) -> dict[str, set[str]]:
    return {name: REGIONS[name] for pattern, name in _REGION_RE if pattern.search(text or "")}


TZ_ABBR = {"PST": -8, "PDT": -7, "PT": -8, "MST": -7, "MT": -7, "CST": -6, "CT": -6, "EST": -5, "EDT": -4, "ET": -5,
           "GMT": 0, "UTC": 0, "BST": 1, "CET": 1, "CEST": 2, "EET": 2, "IST": 5.5, "SGT": 8, "JST": 9, "AEST": 10}
_TZ_RANGE = re.compile(r"(?:UTC|GMT)\s?([+-−]\s?\d{1,2}(?::?30)?)\s*(?:to|-|–|and)\s*(?:UTC|GMT)?\s?([+-−]\s?\d{1,2}(?::?30)?)", re.I)
_TZ_PLUSMINUS = re.compile(r"(?:\+/-|±|within)\s?(\d{1,2})\s?(?:hours?|hrs?)\s+(?:of\s+)?(PST|PDT|PT|MST|MT|CST|CT|EST|EDT|ET|GMT|UTC|BST|CET|CEST|EET|IST|SGT|JST|AEST)\b", re.I)
_TZ_NAMED = re.compile(r"\b(PST|PDT|MST|CST|EST|EDT|CET|CEST|EET|GMT|BST|IST|SGT|JST|AEST)\b(?:\s*(?:time ?zone|hours|overlap))", re.I)


def _offset(s: str) -> float:
    s = s.replace("−", "-").replace(" ", "")
    sign = -1 if s.startswith("-") else 1
    s = s.lstrip("+-")
    if ":" in s:
        h, m = s.split(":")
        return sign * (int(h) + int(m) / 60)
    if s.endswith("30") and len(s) > 2:
        return sign * (int(s[:-2]) + 0.5)
    return sign * float(s)


def timezone_range(text: str) -> dict[str, float] | None:
    """Detect an allowed UTC offset range, e.g. "UTC-5 to UTC+1" or "within 3 hours of EST"."""
    m = _TZ_RANGE.search(text or "")
    if m:
        a, b = sorted((_offset(m.group(1)), _offset(m.group(2))))
        return {"min": a, "max": b}
    m = _TZ_PLUSMINUS.search(text or "")
    if m:
        center = TZ_ABBR[m.group(2).upper()]
        hours = float(m.group(1))
        return {"min": center - hours, "max": center + hours}
    m = _TZ_NAMED.search(text or "")
    if m:
        center = TZ_ABBR[m.group(1).upper()]
        return {"min": center - 3, "max": center + 3}
    return None


def utc_offset_hours(tz: str) -> float | None:
    try:
        off = datetime.now(ZoneInfo(tz)).utcoffset()
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return off.total_seconds() / 3600 if off is not None else None
