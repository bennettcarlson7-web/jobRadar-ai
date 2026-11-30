"""Jobs without setup: starter watchlist, refresh-on-open, and time-bounded collection."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import routes_sources
from app.collectors.ingest import IngestStats
from app.collectors.runner import RunResult, collect_sources
from app.core.config import get_settings
from app.core.timeutil import utcnow
from app.main import create_app
from app.models import Company, JobSource
from app.services.starter import STARTER_COMPANIES, ensure_starter_watchlist


@pytest.fixture
def starter_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "starter_watchlist", True)


@pytest.fixture
def client(engine) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    with TestClient(create_app(start_scheduler=False)) as c:
        yield c


def test_starter_list_is_well_formed() -> None:
    boards = [(kind, board) for *_, kind, board in STARTER_COMPANIES]
    assert len(set(boards)) == len(boards) and len(boards) <= get_settings().tick_max_sources
    assert {kind for kind, _ in boards} <= {"greenhouse", "lever", "ashby"}


def test_empty_watchlist_is_seeded_once(db: Session, starter_on: None) -> None:
    assert ensure_starter_watchlist(db) == len(STARTER_COMPANIES)
    db.commit()
    assert db.scalar(select(func.count()).select_from(JobSource)) == len(STARTER_COMPANIES)
    db.query(JobSource).delete()
    db.query(Company).delete()
    db.commit()
    assert ensure_starter_watchlist(db) == 0  # removing them is respected: never re-added


def test_existing_watchlist_is_left_alone(db: Session, starter_on: None) -> None:
    db.add(Company(name="Mine", normalized_name="mine"))
    db.commit()
    assert ensure_starter_watchlist(db) == 0
    assert db.scalar(select(func.count()).select_from(Company)) == 1


def test_starter_is_off_when_disabled(db: Session) -> None:
    assert ensure_starter_watchlist(db) == 0  # conftest disables it
    assert db.scalar(select(func.count()).select_from(Company)) == 0


def test_refresh_seeds_and_polls_only_stale_sources(
        client: TestClient, db: Session, starter_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    polled: list[list[int]] = []

    async def fake_collect(ids: list[int], **_: Any) -> list[RunResult]:
        polled.append(list(ids))
        now = utcnow()
        from app.db import session_scope
        with session_scope() as s:
            for i in ids:
                src = s.get(JobSource, i)
                assert src is not None
                src.last_attempt_at = src.last_success_at = now
        return [RunResult(i, "success", stats=IngestStats(new=2)) for i in ids]

    monkeypatch.setattr(routes_sources, "collect_sources", fake_collect)
    first = client.post("/api/sources/refresh").json()
    assert first["starter_added"] == len(STARTER_COMPANIES)
    assert first["refreshed"] and first["sources"] == len(STARTER_COMPANIES) and first["remaining"] == 0
    assert first["new_jobs"] == 2 * len(STARTER_COMPANIES) and first["last_checked_at"]
    assert first["sources_total"] == len(STARTER_COMPANIES)

    second = client.post("/api/sources/refresh").json()  # everything was just checked
    assert second["refreshed"] is False and len(polled) == 1

    stale = db.scalars(select(JobSource)).first()
    assert stale is not None
    stale.last_attempt_at = utcnow() - timedelta(minutes=get_settings().auto_refresh_minutes + 1)
    db.commit()
    third = client.post("/api/sources/refresh").json()
    assert third["refreshed"] and polled[-1] == [stale.id]


def test_refresh_reports_sources_left_for_the_next_call(
        client: TestClient, starter_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    async def partial(ids: list[int], **_: Any) -> list[RunResult]:
        return [RunResult(ids[0], "success", stats=IngestStats())]  # the deadline stopped the rest

    monkeypatch.setattr(routes_sources, "collect_sources", partial)
    out = client.post("/api/sources/refresh").json()
    assert out["sources"] == 1 and out["remaining"] == len(STARTER_COMPANIES) - 1


def test_collection_starts_no_source_after_the_deadline(db: Session) -> None:
    c = Company(name="Acme", normalized_name="acme")
    db.add(c)
    db.flush()
    src = JobSource(company_id=c.id, kind="greenhouse", board_token="acme")
    db.add(src)
    db.commit()
    results = asyncio.run(collect_sources([src.id], force=True, deadline=time.monotonic() - 1))
    assert results == []
    db.refresh(src)
    assert src.last_attempt_at is None  # untouched: still due next time


def test_refresh_drains_the_analysis_backlog_when_nothing_is_stale(
        client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[float | None] = []

    def fake_matching(*, deadline: float | None = None) -> dict[str, int]:
        calls.append(deadline)
        return {"analyzed": 5, "matched": 5, "alerts": 0, "failed": 0}

    monkeypatch.setattr(routes_sources, "matching_tick", fake_matching)
    monkeypatch.setattr(routes_sources, "_pending_analysis", lambda db: 7)
    out = client.post("/api/sources/refresh").json()
    assert out["refreshed"] is False and out["matching"]["analyzed"] == 5 and out["pending_analysis"] == 7
    assert len(calls) == 1 and calls[0] is not None  # bounded in time
