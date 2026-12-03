"""Scheduled work over HTTP, for hosts without a long-running process (Vercel Cron).

Each endpoint runs one bounded tick of the same jobs the APScheduler worker runs, so running both is
safe: sources are leased, alerts and deliveries are idempotent. Requests must carry
`Authorization: Bearer <CRON_SECRET>`; without a configured secret the endpoints are disabled.
Handlers are synchronous on purpose: the ticks use asyncio.run() and blocking SDKs, which FastAPI then
runs in a worker thread instead of the event loop.
"""
from __future__ import annotations

import hmac
import time
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException

from app.core.config import get_settings
from app.db import session_scope
from app.services.scope_cleanup import apply_job_scope
from app.services.starter import ensure_starter_watchlist, upgrade_starter_watchlist
from app.workers.jobs import collection_tick, delivery_tick, maintenance_tick, retention_tick

router = APIRouter(tags=["cron"], prefix="/cron")


def _authorize(authorization: str | None) -> None:
    secret = get_settings().cron_secret
    if secret is None or not secret.get_secret_value():
        raise HTTPException(503, "Cron endpoints are disabled: set CRON_SECRET")
    expected = f"Bearer {secret.get_secret_value()}"
    if not authorization or not hmac.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(401, "Invalid cron credentials")


Auth = Annotated[str | None, Header()]


@router.get("/collect")
def cron_collect(authorization: Auth = None) -> dict[str, Any]:
    """Poll the sources that are due, match new postings, then send the resulting alerts."""
    _authorize(authorization)
    with session_scope() as session:
        starter_added = ensure_starter_watchlist(session) + upgrade_starter_watchlist(session)["added"]
        apply_job_scope(session)
    s = get_settings()
    deadline = time.monotonic() + s.tick_budget_seconds
    out = collection_tick(max_sources=s.tick_max_sources, deadline=deadline)
    out["delivery"] = delivery_tick()
    out["starter_added"] = starter_added
    return out


@router.get("/maintenance")
def cron_maintenance(authorization: Auth = None) -> dict[str, Any]:
    """Refresh priorities (freshness decays), build digests, and deliver anything pending."""
    _authorize(authorization)
    maintenance_tick()
    return {"delivery": delivery_tick()}


@router.get("/retention")
def cron_retention(authorization: Auth = None) -> dict[str, Any]:
    _authorize(authorization)
    return retention_tick()
