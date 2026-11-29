"""Adapter registry. New sources (Workday, Wellfound, employer sites...) register here.

Only add adapters for official APIs, authorized feeds or pages whose terms permit automated access.
Adapters must never bypass authentication, CAPTCHAs, access restrictions or rate limits.
"""
from __future__ import annotations

from app.adapters.ats import AshbyAdapter, GreenhouseAdapter, LeverAdapter
from app.adapters.base import SourceAdapter
from app.adapters.feeds import DemoAdapter, ManualAdapter, RSSAdapter

ADAPTERS: dict[str, SourceAdapter] = {a.kind: a for a in (
    GreenhouseAdapter(), LeverAdapter(), AshbyAdapter(), RSSAdapter(), ManualAdapter(), DemoAdapter(),
)}

# Sources from the brief that have no authorized public API wired up yet. Shown in the UI as
# "not available" so users know why, instead of being silently absent.
PLANNED_SOURCES = {
    "linkedin": "Requires a LinkedIn partner agreement (Job Posting / Talent APIs); scraping is prohibited.",
    "indeed": "Indeed's publisher job search API is closed to new partners; needs an authorized feed.",
    "workday": "Per-employer CXS endpoints; add only for employers whose terms permit automated access.",
    "wellfound": "No public API; needs an authorized data feed.",
    "hiringcafe": "No public API; needs an authorized data feed.",
    "jobright": "No public API; needs an authorized data feed.",
}


def get_adapter(kind: str) -> SourceAdapter:
    try:
        return ADAPTERS[kind]
    except KeyError as exc:
        raise ValueError(f"Unknown source kind: {kind}") from exc
