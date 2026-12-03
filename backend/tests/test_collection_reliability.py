"""Phase 4: dead boards, adaptive polling, claim re-checks, timestamp semantics, alert groups, digests,
refresh backoff, Lever completeness and the starter-list upgrade."""
from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.ats import LeverAdapter
from app.adapters.base import SourceConfig
from app.adapters.http import FetchError, HttpClient
from app.api import routes_sources
from app.collectors import runner
from app.collectors.ingest import IngestStats
from app.core.config import get_settings
from app.core.timeutil import utcnow
from app.main import create_app
from app.matching.pipeline import process_pending
from app.models import Alert, AppSetting, Company, JobPosting, JobSource, NotificationDelivery, User
from app.notifications.service import build_digests
from app.services.starter import (
    RETIRED,
    STARTER_ADDITIONS_V2,
    STARTER_COMPANIES,
    upgrade_starter_watchlist,
)
from tests.conftest import NOW, hours, ingest, job, make_candidate, make_source


def _fail_with(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    async def fetch(cfg: Any, http: Any) -> list[Any]:
        raise FetchError(f"HTTP {status} from api.ashbyhq.com", status=status)
    monkeypatch.setattr(runner, "_fetch", fetch)


def test_dead_board_is_switched_off_after_three_404s(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    src = make_source(db, kind="ashby", board="gone")
    db.commit()
    _fail_with(monkeypatch, 404)
    for _ in range(3):
        asyncio.run(runner.collect_sources([src.id], force=True))
    db.expire_all()
    assert not src.enabled and src.status == "disabled" and "HTTP 404" in (src.disabled_reason or "")
    assert asyncio.run(runner.collect_sources([src.id], force=True)) == []  # never polled again


def test_temporary_errors_never_switch_a_source_off(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    src = make_source(db)
    db.commit()
    _fail_with(monkeypatch, 503)
    for _ in range(5):
        asyncio.run(runner.collect_sources([src.id], force=True))
    db.expire_all()
    assert src.enabled and src.status == "failing"


def test_busy_boards_are_polled_sooner(db: Session) -> None:
    busy, quiet = make_source(db, board="busy"), make_source(db, board="quiet", company="Quiet Co")
    busy.poll_minutes = quiet.poll_minutes = 60
    ingest(db, busy, [], NOW - timedelta(days=13))  # baseline
    ingest(db, busy, [job(str(i), f"Engineer {i}", published=NOW) for i in range(40)], NOW)
    ingest(db, quiet, [job("q1")], NOW)
    assert runner.adaptive_minutes(db, busy, IngestStats(), NOW) == 15
    assert runner.adaptive_minutes(db, quiet, IngestStats(), NOW) == 30  # employer-priority ceiling (priority 1)
    busy.poll_minutes = 10
    assert runner.adaptive_minutes(db, busy, IngestStats(), NOW) == 10


def test_claim_rechecks_due_and_enabled(db: Session) -> None:
    src = make_source(db)
    now = utcnow()
    src.next_poll_at = now + timedelta(minutes=30)  # just polled by another worker
    db.commit()
    assert not runner.claim(db, src.id, now)
    assert runner.claim(db, src.id, now, force=True)  # "check now" still works
    src.enabled = False
    src.lease_until = None
    db.commit()
    assert not runner.claim(db, src.id, now, force=True)


def test_lever_creation_time_is_not_a_publication_time(db: Session) -> None:
    src = make_source(db, kind="lever")
    ingest(db, src, [], NOW - hours(2))  # baseline
    ingest(db, src, [job("draft", published=NOW - timedelta(days=30), confidence="medium"),
                     job("late", "Backend Engineer", published=NOW - timedelta(days=30), confidence="high")], NOW)
    classes = dict(db.execute(select(JobPosting.external_id, JobPosting.discovery_class)).all())
    assert classes == {"draft": "new_unconfirmed", "late": "discovered_late"}


def test_one_alert_for_a_requisition_listed_in_several_locations(db: Session, user: User) -> None:
    cand = make_candidate(db, user)
    src = make_source(db)
    ingest(db, src, [], NOW)
    ingest(db, src, [job("ny", req="R-42", published=NOW, location="Remote - US (East)"),
                     job("sf", req="R-42", published=NOW, location="Remote - US (West)")], NOW)
    groups = set(db.scalars(select(JobPosting.group_key)))
    assert len(groups) == 1 and db.scalar(select(func.count()).select_from(JobPosting)) == 2
    process_pending(db, allow_llm=False)
    assert db.scalar(select(func.count()).select_from(Alert).where(Alert.candidate_id == cand.id)) == 1


@respx.mock
async def test_lever_never_returns_a_partial_listing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(LeverAdapter, "page_size", 2)
    monkeypatch.setattr(LeverAdapter, "max_postings", 2)
    page = [{"id": f"p{i}", "text": f"Engineer {i}", "categories": {}, "hostedUrl": f"https://jobs.lever.co/x/p{i}"}
            for i in range(2)]
    respx.get("https://api.lever.co/v0/postings/big").mock(return_value=httpx.Response(200, json=page))
    async with HttpClient(backoff_base=0) as http:
        with pytest.raises(FetchError, match="more than 2 postings"):
            await LeverAdapter().fetch(SourceConfig(id=1, kind="lever", board_token="big"), http)


def test_digest_alerts_wait_for_the_next_window_instead_of_vanishing(db: Session, user: User) -> None:
    cand = make_candidate(db, user, channels={"email": "me@example.com"})
    src = make_source(db)
    ingest(db, src, [job("1")], NOW)
    posting = db.scalar(select(JobPosting))
    assert posting is not None
    db.add(Alert(candidate_id=cand.id, posting_id=posting.id, idempotency_key="k1", kind="digest",
                 priority_score=50, payload={"priority_score": 50, "title": "Engineer", "company": "Acme"},
                 created_at=utcnow() - timedelta(days=2)))
    window = int(utcnow().timestamp() // (24 * 3600))
    db.add(NotificationDelivery(candidate_id=cand.id, channel="email", delivery_key=f"digest:{cand.id}:{window}:email",
                                subject="s", body="b", next_attempt_at=utcnow()))
    db.commit()
    assert build_digests(db) == 0
    alert = db.scalar(select(Alert))
    assert alert is not None and alert.digest_delivery_id is None  # still pending, not silently dropped


@pytest.fixture
def client(engine) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    with TestClient(create_app(start_scheduler=False)) as c:
        yield c


def test_app_open_refresh_waits_out_a_failing_sources_backoff(client: TestClient, db: Session,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    ok, failing = make_source(db, board="ok"), make_source(db, board="failing", company="Failing Co")
    old = utcnow() - timedelta(hours=3)
    ok.last_attempt_at = failing.last_attempt_at = old
    failing.consecutive_failures, failing.next_poll_at = 2, utcnow() + timedelta(hours=1)
    db.commit()
    polled: list[list[int]] = []

    async def fake(ids: list[int], **_: Any) -> list[runner.RunResult]:
        polled.append(ids)
        return []
    monkeypatch.setattr(routes_sources, "collect_sources", fake)
    client.post("/api/sources/refresh")
    assert polled == [[ok.id]]


def _seed_v1(db: Session) -> None:
    v1 = [c for c in STARTER_COMPANIES if c not in STARTER_ADDITIONS_V2] + [
        ("Cursor", "https://cursor.com", "AI", "ashby", "cursor")]
    for name, _, _, kind, board in v1:
        c = Company(name=name, normalized_name=name.lower())
        db.add(c)
        db.flush()
        db.add(JobSource(company_id=c.id, kind=kind, board_token=board))
    db.add(AppSetting(key="starter.seeded", value={"added": len(v1)}))
    db.flush()


def test_starter_upgrade_adds_new_boards_and_retires_dead_ones_once(db: Session,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "starter_watchlist", True)
    _seed_v1(db)
    first = upgrade_starter_watchlist(db)
    assert first == {"added": len(STARTER_ADDITIONS_V2), "retired": len(RETIRED)}
    cursor = db.scalar(select(JobSource).where(JobSource.board_token == "cursor"))
    assert cursor is not None and not cursor.enabled and "no longer publishes" in (cursor.disabled_reason or "")
    assert db.scalar(select(func.count()).select_from(JobSource).where(JobSource.enabled.is_(True))) == \
        len(STARTER_COMPANIES)
    assert upgrade_starter_watchlist(db) == {"added": 0, "retired": 0}  # once only


def test_starter_upgrade_leaves_a_hand_built_watchlist_alone(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "starter_watchlist", True)
    make_source(db)
    db.add(AppSetting(key="starter.seeded", value={"added": 0}))
    db.flush()
    assert upgrade_starter_watchlist(db) == {"added": 0, "retired": 0}
    assert db.scalar(select(func.count()).select_from(JobSource)) == 1
