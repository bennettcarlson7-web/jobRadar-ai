"""Collection orchestration: leasing due sources, bounded-concurrency fetching, health tracking."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.adapters.base import NormalizedJob, SourceConfig
from app.adapters.http import FetchError, HttpClient
from app.adapters.registry import get_adapter
from app.collectors.ingest import IngestStats, ingest_jobs
from app.collectors.scope import in_scope
from app.core.config import get_settings
from app.core.events import emit
from app.core.logging import log
from app.core.timeutil import utcnow
from app.db import session_scope
from app.models import CollectionRun, JobPosting, JobSource

logger = logging.getLogger("jobradar.collector")
LEASE = timedelta(minutes=10)
MAX_BACKOFF = timedelta(hours=6)


@dataclass
class RunResult:
    source_id: int
    status: str
    stats: IngestStats | None = None
    error: str | None = None


def due_source_ids(session: Session, now: datetime) -> list[int]:
    q = select(JobSource.id).where(
        JobSource.enabled.is_(True), JobSource.kind != "manual",
        or_(JobSource.next_poll_at.is_(None), JobSource.next_poll_at <= now),
        or_(JobSource.lease_until.is_(None), JobSource.lease_until < now),
    ).order_by(JobSource.next_poll_at.is_not(None), JobSource.next_poll_at)
    return list(session.scalars(q))


def claim(session: Session, source_id: int, now: datetime, *, force: bool = False) -> bool:
    """Atomically lease a source so concurrent workers never poll it twice."""
    cond = [JobSource.id == source_id, JobSource.enabled.is_(True)]
    if not force:
        # Re-check due-ness at claim time: another worker may have polled it since the due list was read.
        cond += [or_(JobSource.lease_until.is_(None), JobSource.lease_until < now),
                 or_(JobSource.next_poll_at.is_(None), JobSource.next_poll_at <= now)]
    res = session.execute(update(JobSource).where(*cond).values(lease_until=now + LEASE, last_attempt_at=now))
    return bool(getattr(res, "rowcount", 0))


def _config(src: JobSource) -> SourceConfig:
    return SourceConfig(id=src.id, kind=src.kind, board_token=src.board_token, feed_url=src.feed_url,
                        region=src.region, company_name=src.company.name)


DEAD_AFTER = 3  # consecutive "not found" answers before a source is switched off
ADAPTIVE_WINDOW = timedelta(days=14)
# (new postings per day at least, minutes between polls). Busy boards are polled sooner; the source's own
# poll_minutes stays the longest interval, so adaptive polling only ever makes detection faster.
ADAPTIVE_TIERS = ((2.0, 15), (0.5, 30), (0.0, 60))


def record_failure(session: Session, src: JobSource, run: CollectionRun, error: str, now: datetime,
                   *, status: int | None = None) -> None:
    src.consecutive_failures += 1
    src.last_error = error[:1000]
    src.status = "degraded" if src.consecutive_failures < 3 else "failing"
    if status in (404, 410) and src.consecutive_failures >= DEAD_AFTER:
        # The board no longer exists (e.g. the employer moved ATS). Retrying forever only costs requests.
        src.enabled = False
        src.status = "disabled"
        src.disabled_reason = (f"Switched off automatically: the job board answered HTTP {status} "
                               f"{src.consecutive_failures} times in a row. Check the board identifier, then re-enable.")
    backoff = min(timedelta(minutes=src.poll_minutes) * (2 ** min(src.consecutive_failures, 8)), MAX_BACKOFF)
    src.next_poll_at = now + backoff
    src.lease_until = None
    run.status = "failed"
    run.error = error[:1000]
    run.finished_at = utcnow()
    emit(session, "source.failed", {"source_id": src.id, "error": error[:200]})
    if src.status in ("failing", "disabled"):
        try:
            from app.team import notify

            with session.begin_nested():
                notify.source_failure(session, src, now.date())
        except Exception:  # notifying must never break collection
            logging.getLogger("jobradar.collect").exception("source failure notification failed")


def priority_minutes(session: Session | None, src: JobSource) -> int:
    """The longest interval for this employer, from the configurable per-priority setting."""
    if session is None:
        return src.poll_minutes
    from app.services.settings import get_setting

    table = get_setting(session, "polling.priority_minutes")
    prio = str(max(0, min(3, int(src.company.priority if src.company else 1))))
    return int(table.get(prio, 30))


def adaptive_minutes(session: Session | None, src: JobSource, stats: IngestStats, now: datetime) -> int:
    """Minutes until the next poll: the employer-priority interval, shortened for boards that publish often.

    (Before the team edition this was capped by each source's own poll_minutes, which left every starter
    employer at 60 minutes; poll_minutes now only sets the failure-backoff base.)"""
    if session is None:
        return src.poll_minutes
    recent = session.scalar(select(func.count()).select_from(JobPosting).where(
        JobPosting.source_id == src.id, JobPosting.first_seen_at >= now - ADAPTIVE_WINDOW,
        JobPosting.discovery_class.in_(("new_confirmed", "new_unconfirmed", "reposted")))) or 0
    per_day = (recent + stats.new) / ADAPTIVE_WINDOW.days
    tier = next(minutes for floor, minutes in ADAPTIVE_TIERS if per_day >= floor)
    return max(5, min(tier, priority_minutes(session, src), src.poll_minutes))


def record_success(src: JobSource, run: CollectionRun, stats: IngestStats, now: datetime,
                   session: Session | None = None) -> None:
    src.consecutive_failures = 0
    src.last_error = "; ".join(stats.warnings) or None
    src.status = "healthy" if not stats.warnings else "degraded"
    src.disabled_reason = None
    src.last_success_at = now
    src.next_poll_at = now + timedelta(minutes=adaptive_minutes(session, src, stats, now))
    src.lease_until = None
    run.status = "success"
    run.finished_at = utcnow()
    run.fetched, run.new_count, run.updated_count = stats.fetched, stats.new, stats.updated
    run.closed_count, run.reposted_count, run.duplicate_count = stats.closed, stats.reposted, stats.duplicates
    if stats.warnings:
        run.error = "; ".join(stats.warnings)


async def _fetch(src_cfg: SourceConfig, http: HttpClient) -> list[NormalizedJob]:
    return await get_adapter(src_cfg.kind).fetch(src_cfg, http)


def _start_run(source_id: int, now: datetime, force: bool) -> tuple[SourceConfig, int, bool] | None:
    with session_scope() as s:
        if not claim(s, source_id, now, force=force):
            return None
        src = s.get(JobSource, source_id)
        if src is None:
            return None
        run = CollectionRun(source_id=src.id, started_at=now, is_baseline=src.baseline_completed_at is None)
        s.add(run)
        s.flush()
        return _config(src), run.id, src.company.is_demo or src.kind == "demo"


def _finish_run(source_id: int, run_id: int, jobs: list[NormalizedJob] | None, error: str | None,
                started: float, requests: int, is_demo: bool, error_status: int | None = None) -> RunResult:
    now = utcnow()
    with session_scope() as s:
        src = s.get(JobSource, source_id)
        run = s.get(CollectionRun, run_id)
        assert src is not None and run is not None
        run.duration_ms = int((time.monotonic() - started) * 1000)
        run.http_requests = requests
        if error is not None or jobs is None:
            record_failure(s, src, run, error or "Unknown error", now, status=error_status)
            log(logger, logging.WARNING, "collection failed", source_id=source_id, error=error)
            return RunResult(source_id, "failed", error=error)
        try:
            with s.begin_nested():
                stats = ingest_jobs(s, src, jobs, run, now=now, is_demo=is_demo)
        except Exception as exc:  # a bad payload must not take down the scheduler
            logger.exception("ingestion failed for source %s", source_id)
            record_failure(s, src, run, f"Ingestion error: {type(exc).__name__}: {exc}", now)
            return RunResult(source_id, "failed", error=str(exc))
        record_success(src, run, stats, now, session=s)
        log(logger, logging.INFO, "collection finished", source_id=source_id, fetched=stats.fetched,
            new=stats.new, updated=stats.updated, closed=stats.closed, reposted=stats.reposted,
            duplicates=stats.duplicates, baseline=run.is_baseline)
        return RunResult(source_id, "success", stats=stats)



async def collect_sources(source_ids: list[int] | None = None, *, force: bool = False,
                          http: HttpClient | None = None, deadline: float | None = None) -> list[RunResult]:
    """Poll the given sources (or every due source) with bounded concurrency. No source starts after
    `deadline` (a time.monotonic() value); those are skipped and stay due for the next call."""
    settings = get_settings()
    now = utcnow()
    if source_ids is None:
        with session_scope() as s:
            source_ids = due_source_ids(s, now)
    if not source_ids:
        return []
    own_http = http is None
    client = http or HttpClient(timeout=settings.http_timeout_seconds,
                                rate_per_second=settings.per_host_requests_per_second)
    sem = asyncio.Semaphore(settings.max_concurrent_sources)
    ingest_lock = asyncio.Lock()

    async def one(source_id: int) -> RunResult | None:
        async with sem:
            if deadline is not None and time.monotonic() > deadline:
                return None
            started = await asyncio.to_thread(_start_run, source_id, now, force)
            if started is None:
                return None
            cfg, run_id, is_demo = started
            t0 = time.monotonic()
            before = client.requests
            jobs: list[NormalizedJob] | None = None
            error: str | None = None
            error_status: int | None = None
            try:
                jobs = await _fetch(cfg, client)
            except FetchError as exc:
                error, error_status = str(exc), exc.status
            except ValueError as exc:
                error = str(exc)
            except Exception as exc:  # adapters must never crash the collector
                logger.exception("adapter crashed for source %s", source_id)
                error = f"{type(exc).__name__}: {exc}"
            if jobs is not None and not is_demo and settings.job_scope != "all":
                # Out-of-scope jobs are never stored; ones stored earlier are closed like any vanished job.
                jobs = [j for j in jobs if in_scope(settings.job_scope, j.workplace_type, j.location_text)]
            async with ingest_lock:  # serialize writes (SQLite has a single writer)
                return await asyncio.to_thread(_finish_run, source_id, run_id, jobs, error, t0,
                                               client.requests - before, is_demo, error_status)

    try:
        results = await asyncio.gather(*(one(i) for i in source_ids))
    finally:
        if own_http:
            await client.aclose()
    return [r for r in results if r is not None]
