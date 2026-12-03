"""Live job feed, job detail with match analysis, manual imports and per-candidate job actions."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from app.adapters.feeds import import_from_url, job_from_text
from app.adapters.http import FetchError, HttpClient
from app.api.deps import DB, CurrentUser, owned_candidate
from app.api.serializers import match_out, posting_out
from app.collectors.ingest import add_manual_posting
from app.core.security import UnsafeURLError
from app.core.text import normalize_company
from app.core.timeutil import utcnow
from app.db import session_scope
from app.matching.pipeline import awaiting_analysis, process_pending
from app.models import (
    Application,
    Company,
    JobMatch,
    JobPosting,
    JobRequirements,
    JobSkill,
    PostingVersion,
)

router = APIRouter(tags=["jobs"])


def _aware(value: datetime) -> datetime:
    """Treat a time sent without a zone as UTC (the column refuses naive values)."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@router.get("/jobs")
def feed(
    db: DB, user: CurrentUser,
    candidate_id: int | None = None,
    freshness_hours: Annotated[float | None, Query(gt=0, le=24 * 60)] = None,
    confirmed_only: bool = False,
    min_fit: Annotated[float | None, Query(ge=0, le=100)] = None,
    priority: Annotated[list[str] | None, Query()] = None,
    eligibility: Annotated[list[str] | None, Query()] = None,
    include_ineligible: bool = False,
    include_non_engineering: bool = False,
    include_closed: bool = False,
    q: Annotated[str | None, Query(max_length=100)] = None,
    skill: Annotated[str | None, Query(max_length=60)] = None,
    company: Annotated[str | None, Query(max_length=100)] = None,
    workplace: Annotated[list[str] | None, Query()] = None,
    location: Annotated[str | None, Query(max_length=100)] = None,
    salary_min: Annotated[float | None, Query(ge=0)] = None,
    include_unknown_salary: bool = True,
    bookmarked: bool = False,
    discovery: Annotated[list[str] | None, Query()] = None,
    since: datetime | None = None,
    count_new_since: datetime | None = None,
    include_other_tracks: bool = False,
    sort: Literal["priority", "fit", "published", "discovered"] = "priority",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    now = utcnow()
    cand = owned_candidate(db, user, candidate_id) if candidate_id is not None else None
    stmt = select(JobPosting, JobMatch).where(JobPosting.canonical_id.is_(None))
    if cand is not None:
        stmt = stmt.outerjoin(JobMatch, and_(JobMatch.posting_id == JobPosting.id, JobMatch.candidate_id == cand.id))
    else:
        stmt = stmt.outerjoin(JobMatch, JobMatch.id == -1)
    if not (cand and cand.is_demo):
        stmt = stmt.where(JobPosting.is_demo.is_(False))
    if not include_closed:
        stmt = stmt.where(JobPosting.status == "open")
    if freshness_hours:
        cutoff = now - timedelta(hours=freshness_hours)
        confirmed = and_(JobPosting.published_at >= cutoff, JobPosting.published_confidence.in_(("high", "medium")),
                         JobPosting.discovery_class.in_(("new_confirmed", "manual", "discovered_late")))
        stmt = stmt.where(confirmed if confirmed_only else or_(confirmed, and_(
            JobPosting.first_seen_at >= cutoff, JobPosting.discovery_class.in_(("new_unconfirmed", "new_confirmed", "manual")))))
    if discovery:
        stmt = stmt.where(JobPosting.discovery_class.in_(discovery))
    if cand is not None:
        if not include_non_engineering:
            stmt = stmt.where(or_(JobMatch.id.is_(None), JobMatch.stage != "metadata_filtered"))
        if eligibility:
            stmt = stmt.where(JobMatch.eligibility.in_(eligibility))
        elif not include_ineligible:
            stmt = stmt.where(or_(JobMatch.id.is_(None), JobMatch.eligibility != "ineligible"))
        if min_fit is not None:
            stmt = stmt.where(JobMatch.fit_score >= min_fit)
        if priority:
            stmt = stmt.where(JobMatch.priority_label.in_(priority))
        if bookmarked:
            stmt = stmt.where(JobMatch.bookmarked.is_(True))
        if not include_other_tracks:
            # Hide roles on a track the candidate doesn't want (e.g. management for IC); unknown stays visible.
            wanted = cand.role_tracks or ["ic"]
            stmt = stmt.where(~JobPosting.requirements.has(and_(JobRequirements.role_track.is_not(None),
                                                                JobRequirements.role_track.not_in(wanted))))
        stmt = stmt.where(or_(JobMatch.id.is_(None), JobMatch.dismissed.is_(False)))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(
            JobPosting.title.ilike(like), JobPosting.company.has(Company.name.ilike(like)),
            exists().where(JobRequirements.posting_id == JobPosting.id, JobSkill.requirements_id == JobRequirements.id,
                           JobSkill.skill.ilike(like))))
    if company:
        stmt = stmt.where(JobPosting.company.has(Company.name.ilike(f"%{company.strip()}%")))
    if skill:
        stmt = stmt.where(exists().where(JobRequirements.posting_id == JobPosting.id,
                                         JobSkill.requirements_id == JobRequirements.id,
                                         JobSkill.skill.ilike(skill.strip())))
    if workplace:
        stmt = stmt.where(JobPosting.workplace_type.in_(workplace))
    if location:
        stmt = stmt.where(JobPosting.location_text.ilike(f"%{location.strip()}%"))
    if salary_min is not None:
        known = and_(func.coalesce(JobPosting.salary_max, JobPosting.salary_min) >= salary_min,
                     or_(JobPosting.salary_interval.is_(None), JobPosting.salary_interval == "year"))
        stmt = stmt.where(or_(known, JobPosting.salary_min.is_(None)) if include_unknown_salary else known)

    # "New since your last visit": the count is taken before `since` narrows the list, so the chip can show it.
    new_count = None
    if count_new_since is not None:
        new_count = db.scalar(select(func.count()).select_from(
            stmt.where(JobPosting.first_seen_at > _aware(count_new_since)).subquery())) or 0
    if since is not None:
        stmt = stmt.where(JobPosting.first_seen_at > _aware(since))

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order: list[Any] = {
        "priority": [JobMatch.priority_score.desc().nulls_last(), JobPosting.first_seen_at.desc()],
        "fit": [JobMatch.fit_score.desc().nulls_last(), JobPosting.first_seen_at.desc()],
        "published": [JobPosting.published_at.desc().nulls_last(), JobPosting.first_seen_at.desc()],
        "discovered": [JobPosting.first_seen_at.desc(), JobPosting.id.desc()],
    }[sort]
    rows = db.execute(stmt.options(selectinload(JobPosting.company), selectinload(JobPosting.source),
                                   selectinload(JobPosting.requirements).selectinload(JobRequirements.skills))
                      .order_by(*order).limit(limit).offset(offset)).all()
    items = []
    for p, m in rows:
        item = posting_out(p)
        item["skills"] = [s.skill for s in (p.requirements.skills if p.requirements else []) if s.kind == "required"][:8]
        item["match"] = None if m is None else {
            "fit_score": m.fit_score, "priority_score": m.priority_score, "priority_label": m.priority_label,
            "eligibility": m.eligibility, "matching_skills": m.matching_skills[:8],
            "missing_required": m.missing_required[:5], "bookmarked": m.bookmarked, "stage": m.stage,
            "confidence_label": m.confidence_label}
        item["role_track"] = p.requirements.role_track if p.requirements else None
        items.append(item)
    return {"total": total, "items": items, "limit": limit, "offset": offset, "generated_at": now.isoformat(),
            "new_count": new_count,
            "pending_analysis": db.scalar(select(func.count()).select_from(JobPosting).where(
                *awaiting_analysis())) or 0}


@router.get("/jobs/{posting_id}")
def job_detail(posting_id: int, db: DB, user: CurrentUser, candidate_id: int | None = None) -> dict[str, Any]:
    p = db.get(JobPosting, posting_id)
    if p is None:
        raise HTTPException(404, "Job not found")
    cand = owned_candidate(db, user, candidate_id) if candidate_id is not None else None
    if p.is_demo and not (cand and cand.is_demo) and candidate_id is not None:
        raise HTTPException(404, "Job not found")
    out = posting_out(p, full=True)
    out["versions"] = [{"observed_at": v.observed_at.isoformat(), "change_type": v.change_type,
                        "changed_fields": v.changed_fields, "published_at": v.published_at.isoformat() if v.published_at else None,
                        "source_updated_at": v.source_updated_at.isoformat() if v.source_updated_at else None,
                        "note": v.note}
                       for v in db.scalars(select(PostingVersion).where(PostingVersion.posting_id == p.id)
                                           .order_by(PostingVersion.observed_at))]
    out["duplicates"] = [{"id": d.id, "source_kind": d.source.kind, "reason": d.duplicate_reason, "apply_url": d.apply_url}
                         for d in db.scalars(select(JobPosting).where(JobPosting.canonical_id == p.id))]
    if cand is not None:
        out["match"] = match_out(db.scalar(select(JobMatch).where(JobMatch.candidate_id == cand.id,
                                                                  JobMatch.posting_id == p.id)))
        app = db.scalar(select(Application).where(Application.candidate_id == cand.id, Application.posting_id == p.id))
        out["application"] = {"id": app.id, "status": app.status} if app else None
    return out


class ImportIn(BaseModel):
    candidate_id: int | None = None
    url: str | None = Field(None, max_length=2048)
    title: str | None = Field(None, max_length=300)
    company: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=100_000)
    apply_url: str | None = Field(None, max_length=2048)
    location: str | None = Field(None, max_length=300)
    workplace_type: Literal["remote", "hybrid", "onsite", "unknown"] | None = None
    employment_type: str | None = None


@router.post("/jobs/import", status_code=201)
async def import_job(body: ImportIn, db: DB, user: CurrentUser) -> dict[str, Any]:
    if body.candidate_id is not None:
        owned_candidate(db, user, body.candidate_id, "work")
    if body.url:
        try:
            async with HttpClient(max_retries=1) as http:
                job, company_name, _ats = await import_from_url(body.url, http)
        except (UnsafeURLError, FetchError, ValueError) as exc:
            raise HTTPException(422, f"Could not import that URL: {exc}") from exc
        company_name = body.company or company_name
    else:
        if not (body.title and body.description and body.company):
            raise HTTPException(422, "Provide a URL, or a title, company and description")
        job = job_from_text(body.title, body.description, body.apply_url or "", body.location or "",
                            body.employment_type, body.workplace_type)
        company_name = body.company
    if not company_name:
        raise HTTPException(422, "Could not determine the company; please provide it")
    if body.location and not job.location_text:
        job.location_text = body.location

    def _store() -> tuple[int, bool]:
        with session_scope() as s:
            norm = normalize_company(company_name)
            comp = s.scalar(select(Company).where(Company.normalized_name == norm))
            if comp is None:
                comp = Company(name=company_name.strip()[:200], normalized_name=norm)
                s.add(comp)
                s.flush()
            posting, created = add_manual_posting(s, comp, job)
            s.flush()
            if created or posting.analysis_status != "done":
                process_pending(s, posting_ids=[posting.id], allow_llm=True)
            return posting.id, created

    pid, created = await run_in_threadpool(_store)
    return {"posting_id": pid, "created": created}


class FlagIn(BaseModel):
    candidate_id: int
    value: bool = True


def _match_for(db: DB, user: CurrentUser, posting_id: int, candidate_id: int, need: str = "work") -> JobMatch:
    owned_candidate(db, user, candidate_id, need)
    m = db.scalar(select(JobMatch).where(JobMatch.candidate_id == candidate_id, JobMatch.posting_id == posting_id))
    if m is None:
        raise HTTPException(404, "This job has not been matched for the candidate yet")
    return m


@router.post("/jobs/{posting_id}/bookmark")
def bookmark(posting_id: int, body: FlagIn, db: DB, user: CurrentUser) -> dict[str, Any]:
    m = _match_for(db, user, posting_id, body.candidate_id)
    m.bookmarked = body.value
    db.commit()
    return {"bookmarked": m.bookmarked}


@router.post("/jobs/{posting_id}/dismiss")
def dismiss(posting_id: int, body: FlagIn, db: DB, user: CurrentUser) -> dict[str, Any]:
    m = _match_for(db, user, posting_id, body.candidate_id)
    m.dismissed = body.value
    db.commit()
    return {"dismissed": m.dismissed}


@router.post("/jobs/{posting_id}/referral")
def referral(posting_id: int, body: FlagIn, db: DB, user: CurrentUser) -> dict[str, Any]:
    m = _match_for(db, user, posting_id, body.candidate_id)
    m.referral_available = body.value
    db.flush()
    process_pending(db, posting_ids=[posting_id], candidate_ids=[body.candidate_id], allow_llm=False)
    db.commit()
    return {"referral_available": m.referral_available, "priority_score": m.priority_score,
            "priority_label": m.priority_label}


@router.post("/jobs/{posting_id}/rematch")
def rematch(posting_id: int, body: FlagIn, db: DB, user: CurrentUser) -> dict[str, Any]:
    owned_candidate(db, user, body.candidate_id, "view")
    if db.get(JobPosting, posting_id) is None:
        raise HTTPException(404, "Job not found")
    stats = process_pending(db, posting_ids=[posting_id], candidate_ids=[body.candidate_id], allow_llm=True)
    db.commit()
    return stats
