"""Source adapter interface and the normalized job shape every adapter produces."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.adapters.http import HttpClient


@dataclass
class SourceConfig:
    id: int
    kind: str
    board_token: str = ""
    feed_url: str = ""
    region: str = "global"
    company_name: str = ""


@dataclass
class NormalizedJob:
    external_id: str
    title: str
    apply_url: str
    description_html: str = ""
    description_text: str = ""
    location_text: str = ""
    workplace_type: str = "unknown"  # remote|hybrid|onsite|unknown
    employment_type: str = "unknown"  # full_time|part_time|contract|internship|temporary|unknown
    department: str | None = None
    requisition_id: str | None = None
    published_at: datetime | None = None
    published_at_source: str | None = None
    published_confidence: str = "none"  # high|medium|low|none
    source_updated_at: datetime | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_interval: str | None = None
    salary_text: str | None = None
    company_name: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class SourceAdapter(ABC):
    kind: ClassVar[str]
    label: ClassVar[str]
    pollable: ClassVar[bool] = True
    docs_url: ClassVar[str] = ""

    @abstractmethod
    async def fetch(self, source: SourceConfig, http: HttpClient) -> list[NormalizedJob]:
        """Return every currently listed vacancy. Raise FetchError on failure (never return partial data)."""

    def validate_config(self, source: SourceConfig) -> None:
        if not source.board_token:
            raise ValueError(f"{self.label} sources need a board identifier")
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,200}", source.board_token):
            raise ValueError("Board identifiers may only contain letters, digits, '.', '_' and '-'")


_TRACKING = re.compile(r"^(utm_|gh_src|lever-|source$|ref$|src$)", re.I)


def canonicalize_url(url: str) -> str:
    """Normalize an application URL so the same posting reached via different links compares equal."""
    if not url:
        return ""
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False) if not _TRACKING.match(k)]
    path = re.sub(r"/(apply|application)/?$", "", parts.path.rstrip("/"))
    return urlunsplit((parts.scheme.lower() or "https", (parts.hostname or "").lower(), path,
                       urlencode(sorted(query)), ""))


_EMPLOYMENT = {
    "fulltime": "full_time", "full-time": "full_time", "full time": "full_time", "permanent": "full_time",
    "parttime": "part_time", "part-time": "part_time", "part time": "part_time",
    "contract": "contract", "contractor": "contract", "freelance": "contract",
    "intern": "internship", "internship": "internship", "temporary": "temporary", "temp": "temporary",
}


def normalize_employment(value: str | None) -> str:
    if not value:
        return "unknown"
    v = value.strip().lower()
    for key, norm in _EMPLOYMENT.items():
        if key in v:
            return norm
    return "unknown"


def normalize_workplace(value: str | None, location: str = "") -> str:
    v = (value or "").lower().replace("-", "").replace("_", "").replace(" ", "")
    if v in ("remote",):
        return "remote"
    if v in ("hybrid",):
        return "hybrid"
    if v in ("onsite", "inoffice", "office"):
        return "onsite"
    loc = location.lower()
    if "hybrid" in loc:
        return "hybrid"
    if "remote" in loc or "anywhere" in loc:
        return "remote"
    return "unknown"
