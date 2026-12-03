"""Employer watchlist and job sources."""
from __future__ import annotations

import csv
import io
import json
import time
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from app.adapters.base import SourceConfig
from app.adapters.http import FetchError, HttpClient
from app.adapters.registry import ADAPTERS, PLANNED_SOURCES, get_adapter
from app.api.deps import DB, CurrentUser, StaffActor, WatchlistAdmin
from app.api.serializers import company_out, source_out
from app.collectors.runner import collect_sources
from app.core.config import get_settings
from app.core.security import UnsafeURLError, validate_public_url
from app.core.text import normalize_company
from app.core.timeutil import utcnow
from app.db import session_scope
from app.matching.pipeline import awaiting_analysis
from app.models import CollectionRun, Company, JobPosting, JobSource
from app.services.scope_cleanup import apply_job_scope
from app.services.starter import ensure_starter_watchlist, upgrade_starter_watchlist
from app.workers.jobs import delivery_tick, matching_tick

router = APIRouter(tags=["watchlist"])
SOURCE_KINDS = ("greenhouse", "lever", "ashby", "rss", "manual")


class SourceIn(BaseModel):
    kind: str
    board_token: str = ""
    feed_url: str = ""
    region: str = "global"
    poll_minutes: int = Field(15, ge=5, le=1440)
    enabled: bool = True

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in SOURCE_KINDS:
            raise ValueError(f"kind must be one of {', '.join(SOURCE_KINDS)}")
        return v

    @field_validator("region")
    @classmethod
    def _region(cls, v: str) -> str:
        if v not in ("global", "eu"):
            raise ValueError("region must be global or eu")
        return v


class CompanyIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    website: str | None = None
    careers_url: str | None = None
    industry: str | None = Field(None, max_length=120)
    headquarters: str | None = Field(None, max_length=200)
    priority: int = Field(1, ge=0, le=3)
    notes: str | None = Field(None, max_length=4000)
    sources: list[SourceIn] = []

    @field_validator("website", "careers_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        if v:
            try:
                validate_public_url(v, resolve=False)
            except UnsafeURLError as exc:
                raise ValueError(str(exc)) from exc
        return v or None


class CompanyPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    website: str | None = None
    careers_url: str | None = None
    industry: str | None = None
    headquarters: str | None = None
    priority: int | None = Field(None, ge=0, le=3)
    notes: str | None = None


class SourcePatch(BaseModel):
    enabled: bool | None = None
    poll_minutes: int | None = Field(None, ge=5, le=1440)
    board_token: str | None = None
    feed_url: str | None = None
    region: str | None = None


def _validate_source(kind: str, board: str, feed: str, region: str, company: str) -> None:
    try:
        get_adapter(kind).validate_config(SourceConfig(id=0, kind=kind, board_token=board, feed_url=feed,
                                                       region=region, company_name=company))
    except (ValueError, UnsafeURLError) as exc:
        raise HTTPException(422, str(exc)) from exc


def _add_source(db: DB, company: Company, s: SourceIn) -> JobSource:
    _validate_source(s.kind, s.board_token.strip(), s.feed_url.strip(), s.region, company.name)
    src = JobSource(company_id=company.id, kind=s.kind, board_token=s.board_token.strip(), feed_url=s.feed_url.strip(),
                    region=s.region, poll_minutes=s.poll_minutes, enabled=s.enabled)
    try:
        with db.begin_nested():
            db.add(src)
    except IntegrityError as exc:
        raise HTTPException(409, f"A {s.kind} source for '{s.board_token or s.feed_url}' already exists") from exc
    return src


@router.get("/companies")
def list_companies(db: DB, user: CurrentUser) -> list[dict[str, Any]]:
    rows = db.scalars(select(Company).options(selectinload(Company.sources)).order_by(Company.name)).all()
    return [company_out(c) for c in rows]


@router.post("/companies", status_code=201)
def create_company(body: CompanyIn, db: DB, user: WatchlistAdmin) -> dict[str, Any]:
    c = Company(name=body.name.strip(), normalized_name=normalize_company(body.name), website=body.website,
                careers_url=body.careers_url, industry=body.industry, headquarters=body.headquarters,
                priority=body.priority, notes=body.notes)
    db.add(c)
    db.flush()
    for s in body.sources:
        _add_source(db, c, s)
    db.commit()
    db.refresh(c)
    return company_out(c)


@router.patch("/companies/{company_id}")
def update_company(company_id: int, body: CompanyPatch, db: DB, user: WatchlistAdmin) -> dict[str, Any]:
    c = db.get(Company, company_id)
    if c is None:
        raise HTTPException(404, "Company not found")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(c, k, v)
    if body.name:
        c.normalized_name = normalize_company(body.name)
    db.commit()
    return company_out(c)


@router.delete("/companies/{company_id}", status_code=204)
def delete_company(company_id: int, db: DB, user: WatchlistAdmin) -> None:
    c = db.get(Company, company_id)
    if c is None:
        raise HTTPException(404, "Company not found")
    db.delete(c)
    db.commit()


@router.post("/companies/{company_id}/sources", status_code=201)
def add_source(company_id: int, body: SourceIn, db: DB, user: WatchlistAdmin) -> dict[str, Any]:
    c = db.get(Company, company_id)
    if c is None:
        raise HTTPException(404, "Company not found")
    src = _add_source(db, c, body)
    db.commit()
    return source_out(src)


@router.post("/companies/import")
async def import_companies(db: DB, user: WatchlistAdmin, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    """Bulk import. CSV columns: name, website, careers_url, industry, headquarters, priority, ats, board, feed_url,
    region, poll_minutes. JSON: a list of objects with the same keys (or CompanyIn objects with `sources`)."""
    raw = await file.read()
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(413, "File too large (max 2 MB)")
    text = raw.decode("utf-8-sig", errors="replace")
    rows: list[dict[str, Any]]
    if (file.filename or "").lower().endswith(".json"):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise HTTPException(422, "Invalid JSON") from exc
        rows = data if isinstance(data, list) else data.get("companies", [])
    else:
        rows = list(csv.DictReader(io.StringIO(text)))
    created, added_sources, errors = 0, 0, []
    for i, row in enumerate(rows[:2000], start=1):
        try:
            name = str(row.get("name") or "").strip()
            if not name:
                raise ValueError("name is required")
            company = db.scalar(select(Company).where(Company.normalized_name == normalize_company(name)))
            if company is None:
                body = CompanyIn(name=name, website=row.get("website") or None, careers_url=row.get("careers_url") or None,
                                 industry=row.get("industry") or None, headquarters=row.get("headquarters") or None,
                                 priority=int(row.get("priority") or 1), notes=row.get("notes") or None)
                company = Company(name=body.name, normalized_name=normalize_company(body.name), website=body.website,
                                  careers_url=body.careers_url, industry=body.industry,
                                  headquarters=body.headquarters, priority=body.priority, notes=body.notes)
                db.add(company)
                db.flush()
                created += 1
            sources = row.get("sources") or ([{"kind": row.get("ats") or row.get("kind"), "board_token": row.get("board") or row.get("board_token") or "",
                                                "feed_url": row.get("feed_url") or "", "region": row.get("region") or "global",
                                                "poll_minutes": int(row.get("poll_minutes") or get_settings().default_poll_minutes)}]
                                              if (row.get("ats") or row.get("kind")) else [])
            for s in sources:
                spec = SourceIn(**s)
                exists = db.scalar(select(JobSource).where(JobSource.kind == spec.kind, JobSource.board_token == spec.board_token,
                                                           JobSource.feed_url == spec.feed_url))
                if exists is None:
                    _add_source(db, company, spec)
                    added_sources += 1
        except (ValueError, HTTPException) as exc:
            errors.append({"row": i, "error": getattr(exc, "detail", None) or str(exc)})
    db.commit()
    return {"companies_created": created, "sources_added": added_sources, "errors": errors}


@router.get("/sources")
def list_sources(db: DB, user: CurrentUser) -> list[dict[str, Any]]:
    rows = db.scalars(select(JobSource).options(selectinload(JobSource.company)).order_by(JobSource.id)).all()
    return [source_out(s) for s in rows]


@router.get("/sources/adapters")
def adapters(user: CurrentUser) -> dict[str, Any]:
    return {"available": [{"kind": a.kind, "label": a.label, "pollable": a.pollable, "docs_url": a.docs_url}
                          for a in ADAPTERS.values() if a.kind != "demo"],
            "planned": [{"kind": k, "reason": v} for k, v in PLANNED_SOURCES.items()]}


@router.patch("/sources/{source_id}")
def update_source(source_id: int, body: SourcePatch, db: DB, user: WatchlistAdmin) -> dict[str, Any]:
    s = db.get(JobSource, source_id)
    if s is None:
        raise HTTPException(404, "Source not found")
    data = body.model_dump(exclude_unset=True)
    if {"board_token", "feed_url", "region"} & set(data):
        _validate_source(s.kind, data.get("board_token", s.board_token), data.get("feed_url", s.feed_url),
                         data.get("region", s.region), s.company.name)
        if data.get("board_token", s.board_token) != s.board_token or data.get("feed_url", s.feed_url) != s.feed_url:
            s.baseline_completed_at = None  # a different board needs a fresh baseline
    for k, v in data.items():
        setattr(s, k, v)
    if body.enabled:
        s.next_poll_at = None
        if s.status == "disabled":
            s.status = "never_run"
    db.commit()
    return source_out(s)


@router.delete("/sources/{source_id}", status_code=204)
def delete_source(source_id: int, db: DB, user: WatchlistAdmin) -> None:
    s = db.get(JobSource, source_id)
    if s is None:
        raise HTTPException(404, "Source not found")
    db.delete(s)
    db.commit()


@router.post("/sources/{source_id}/test")
async def test_source(source_id: int, db: DB, user: WatchlistAdmin) -> dict[str, Any]:
    """Fetch without storing anything: confirms the board identifier works and shows a sample."""
    s = db.get(JobSource, source_id)
    if s is None:
        raise HTTPException(404, "Source not found")
    cfg = SourceConfig(id=s.id, kind=s.kind, board_token=s.board_token, feed_url=s.feed_url, region=s.region,
                       company_name=s.company.name)
    async with HttpClient(timeout=get_settings().http_timeout_seconds, max_retries=1) as http:
        try:
            jobs = await get_adapter(s.kind).fetch(cfg, http)
        except (FetchError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
    with_pub = sum(1 for j in jobs if j.published_at)
    return {"ok": True, "count": len(jobs), "with_publication_time": with_pub,
            "sample": [{"title": j.title, "location": j.location_text, "published_at": j.published_at.isoformat()
                        if j.published_at else None, "published_confidence": j.published_confidence}
                       for j in jobs[:5]]}


@router.post("/sources/run-all")
async def run_all_sources(db: DB, user: WatchlistAdmin) -> dict[str, Any]:
    """Poll every enabled source now, then match and send alerts. Useful where scheduled collection is
    infrequent (Vercel's free plan runs cron jobs once a day). Bounded like a cron tick; sources that did
    not fit stay due and can be run again."""
    settings = get_settings()
    ids = list(db.scalars(select(JobSource.id).where(JobSource.enabled.is_(True), JobSource.kind != "manual")
                          .order_by(JobSource.last_attempt_at.is_not(None), JobSource.last_attempt_at)))
    batch = ids[:settings.tick_max_sources]
    t0 = time.monotonic()
    results = await collect_sources(batch, force=True, deadline=t0 + settings.collect_budget_seconds) if batch else []
    deadline = t0 + settings.tick_budget_seconds
    matching = await run_in_threadpool(lambda: matching_tick(deadline=deadline))
    delivery = await run_in_threadpool(delivery_tick)
    return {"sources": len(results), "failed": sum(1 for r in results if r.status == "failed"),
            "remaining": max(0, len(ids) - len(results)), "matching": matching, "delivery": delivery}


@router.post("/sources/refresh")
async def refresh_sources(db: DB, user: StaffActor) -> dict[str, Any]:
    """Called when the app opens: fill an empty watchlist with the starter employers, then poll every
    source not checked within `auto_refresh_minutes`, oldest first. Bounded in time; when sources are
    left over (`remaining` > 0) the client calls again. Leases stop two open tabs polling one source."""
    settings = get_settings()
    starter_added, scope_deleted = await run_in_threadpool(_prepare)
    now = utcnow()
    cutoff = now - timedelta(minutes=settings.auto_refresh_minutes)
    stale = list(db.scalars(
        select(JobSource.id).where(JobSource.enabled.is_(True), JobSource.kind.notin_(("manual", "demo")),
                                   or_(JobSource.last_attempt_at.is_(None), JobSource.last_attempt_at < cutoff),
                                   # a failing source waits out its backoff instead of being retried on every visit
                                   or_(JobSource.consecutive_failures == 0, JobSource.next_poll_at.is_(None),
                                       JobSource.next_poll_at <= now))
        .order_by(JobSource.last_attempt_at.is_not(None), JobSource.last_attempt_at)))
    db.rollback()  # release the read transaction before the long-running work below
    out: dict[str, Any] = {"starter_added": starter_added, "scope_deleted": scope_deleted, "refreshed": bool(stale),
                           "sources": 0, "failed": 0, "new_jobs": 0, "remaining": 0}
    pending_before = _pending_analysis(db)
    if not stale and pending_before:
        # Nothing to poll, but a large first collection left postings unanalyzed: keep working through them.
        deadline = time.monotonic() + settings.tick_budget_seconds
        out["matching"] = await run_in_threadpool(lambda: matching_tick(deadline=deadline))
        db.rollback()
    elif stale:
        batch = stale[:settings.tick_max_sources]
        t0 = time.monotonic()
        results = await collect_sources(batch, deadline=t0 + settings.collect_budget_seconds)
        deadline = t0 + settings.tick_budget_seconds
        out["matching"] = await run_in_threadpool(lambda: matching_tick(deadline=deadline))
        await run_in_threadpool(delivery_tick)
        out.update(sources=len(results), failed=sum(1 for r in results if r.status == "failed"),
                   new_jobs=sum(r.stats.new for r in results if r.stats),
                   remaining=len(stale) - len(results))
    out["pending_analysis"] = _pending_analysis(db)
    # Clients keep calling only while the backlog actually shrinks (never loop on a stuck queue).
    out["analysis_progress"] = max(0, pending_before - out["pending_analysis"]) if not stale else 0
    out["last_checked_at"] = _iso(db.scalar(select(func.max(JobSource.last_success_at))))
    out["sources_total"] = db.scalar(select(func.count()).select_from(JobSource).where(
        JobSource.enabled.is_(True), JobSource.kind.notin_(("manual", "demo")))) or 0
    return out


def _pending_analysis(db: DB) -> int:
    return db.scalar(select(func.count()).select_from(JobPosting).where(*awaiting_analysis())) or 0


def _prepare() -> tuple[int, int]:
    """Seed the starter watchlist and apply the job scope to stored postings (each only once)."""
    with session_scope() as s:
        added = ensure_starter_watchlist(s) + upgrade_starter_watchlist(s)["added"]
        return added, apply_job_scope(s)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


@router.post("/sources/{source_id}/run")
async def run_source(source_id: int, db: DB, user: WatchlistAdmin) -> dict[str, Any]:
    if db.get(JobSource, source_id) is None:
        raise HTTPException(404, "Source not found")
    results = await collect_sources([source_id], force=True)
    matching = await run_in_threadpool(matching_tick)
    await run_in_threadpool(delivery_tick)  # send resulting alerts now rather than at the next scheduled tick
    r = results[0] if results else None
    return {"status": r.status if r else "skipped", "error": r.error if r else None,
            "stats": r.stats.__dict__ if r and r.stats else None, "matching": matching}


@router.get("/sources/{source_id}/runs")
def source_runs(source_id: int, db: DB, user: CurrentUser, limit: int = 20) -> list[dict[str, Any]]:
    runs = db.scalars(select(CollectionRun).where(CollectionRun.source_id == source_id)
                      .order_by(CollectionRun.id.desc()).limit(min(limit, 100))).all()
    return [{"id": r.id, "started_at": r.started_at.isoformat(), "finished_at": r.finished_at.isoformat() if r.finished_at else None,
             "status": r.status, "is_baseline": r.is_baseline, "fetched": r.fetched, "new": r.new_count,
             "updated": r.updated_count, "closed": r.closed_count, "reposted": r.reposted_count,
             "duplicates": r.duplicate_count, "http_requests": r.http_requests, "duration_ms": r.duration_ms,
             "error": r.error} for r in runs]
