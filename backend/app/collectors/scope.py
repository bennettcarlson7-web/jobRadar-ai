"""Which postings JobRadar keeps at all (`JOBRADAR_JOB_SCOPE`).

`remote_us` keeps remote jobs a person in the United States can take: the location names the US (or
"North America"/"Americas"), or the role is remote without any country restriction ("Remote", "Global",
"Anywhere"). Everything else is dropped before it is stored, which keeps collection fast and the database
small. When a location lists several places, only its remote parts count: "Remote, Canada; San Francisco,
CA" is a remote job for Canada, not for the US.
"""
from __future__ import annotations

import re

US_STATES = (
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK "
    "OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC").split()
_US_WORDS = re.compile(
    r"united states|\bamerica(s)?\b|\bnorth america\b|\bu\.s\.(a\.)?|\bnationwide\b|"
    r"\b(california|new york|texas|washington|massachusetts|illinois|colorado|florida|georgia|oregon|"
    r"virginia|north carolina|pennsylvania|new jersey|arizona|utah|ohio|michigan|minnesota)\b", re.I)
_US_CODES = re.compile(r"\b(US|USA|AMER|NAMER|NA)\b")  # case-sensitive: never matches the word "us"
_STATE_CODE = re.compile(r",\s*(" + "|".join(US_STATES) + r")\b")
_REMOTE = re.compile(r"remote|anywhere|worldwide|distributed|work from home|wfh", re.I)
_GLOBAL = re.compile(r"^\W*(remote|anywhere|worldwide|global|distributed)(\W+(global|worldwide|anywhere|first))?\W*$"
                     r"|\b(global|worldwide|anywhere)\b", re.I)
_SPLIT = re.compile(r";|\||\n| / |\bor\b(?=\s+remote)", re.I)


def _mentions_us(text: str) -> bool:
    return bool(_US_WORDS.search(text) or _US_CODES.search(text) or _STATE_CODE.search(text))


def is_remote_us(workplace_type: str | None, location_text: str | None) -> bool:
    location = (location_text or "").strip()
    parts = [p.strip() for p in _SPLIT.split(location) if p and p.strip()]
    remote_parts = [p for p in parts if _REMOTE.search(p)]
    if workplace_type != "remote" and not remote_parts:
        return False  # on-site or hybrid
    if not location:
        return True  # remote, no restriction stated
    considered = remote_parts or parts
    return any(_mentions_us(p) or _GLOBAL.search(p) for p in considered)


def in_scope(scope: str, workplace_type: str | None, location_text: str | None) -> bool:
    return scope != "remote_us" or is_remote_us(workplace_type, location_text)
