"""Analytics computed from recorded data only. A metric with no underlying data is reported as
value=None with a reason, never as 0, so "no data" is never confused with "zero"."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Integer, cast, exists, func, select, true
from sqlalchemy.orm import Session

from app.ai.providers import budget_status
from app.applications.service import INTERVIEW_STATUSES, RESPONSE_STATUSES
from app.core.timeutil import utcnow
from app.models import (
    AIUsage,
    Application,
    ApplicationEvent,
    Candidate,
    CollectionRun,
    JobMatch,
    JobPosting,
    JobSource,
    ResumeVersion,
)
from app.notifications.service import delivery_summary

FRESH_CLASSES = ("new_confirmed", "new_unconfirmed")


def metric(value: Any, n: int | None = None, note: str | None = None, unit: str | None = None) -> dict[str, Any]:
    return {"value": value, "n": n, "note": note, "unit": unit}


def _rate(num: int, den: int, what: str) -> dict[str, Any]:
    if den == 0:
        return metric(None, 0, f"No {what} yet", "ratio")
    return metric(round(num / den, 4), den, None, "ratio")


def _day_start(tz: str, now: datetime) -> datetime:
    local = now.astimezone(ZoneInfo(tz))
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(ZoneInfo("UTC"))


def dashboard(session: Session, candidate: Candidate) -> dict[str, Any]:
    now = utcnow()
    tz = candidate.timezone or "UTC"
    today = _day_start(tz, now)
    day_ago = now - timedelta(hours=24)
    demo_filter = JobPosting.is_demo.is_(False) if not candidate.is_demo else true()
    runs_today = session.scalar(select(func.count()).select_from(CollectionRun)
                                .where(CollectionRun.started_at >= today, CollectionRun.status == "success")) or 0
    runs_24h = session.scalar(select(func.count()).select_from(CollectionRun)
                              .where(CollectionRun.started_at >= day_ago, CollectionRun.status == "success")) or 0
    base = select(func.count()).select_from(JobPosting).where(
        JobPosting.discovery_class.in_(FRESH_CLASSES), JobPosting.canonical_id.is_(None), demo_filter)
    new_today = session.scalar(base.where(JobPosting.first_seen_at >= today)) or 0
    new_24h = session.scalar(base.where(JobPosting.first_seen_at >= day_ago)) or 0

    match_rows = session.execute(
        select(JobMatch.eligibility, JobMatch.priority_label, func.count())
        .join(JobPosting, JobPosting.id == JobMatch.posting_id)
        .where(JobMatch.candidate_id == candidate.id, JobPosting.status == "open", JobMatch.fit_score.is_not(None))
        .group_by(JobMatch.eligibility, JobMatch.priority_label)).all()
    elig: dict[str, int] = defaultdict(int)
    labels: dict[str, int] = defaultdict(int)
    for e, label, n in match_rows:
        elig[e] += n
        labels[label] += n
    high_24h = session.scalar(
        select(func.count()).select_from(JobMatch).join(JobPosting, JobPosting.id == JobMatch.posting_id)
        .where(JobMatch.candidate_id == candidate.id, JobMatch.priority_label == "apply_now",
               JobPosting.first_seen_at >= day_ago, JobPosting.status == "open")) or 0

    lat = session.execute(select(JobPosting.first_seen_at, JobPosting.published_at).where(
        JobPosting.discovery_class == "new_confirmed", JobPosting.first_seen_at >= now - timedelta(days=7),
        JobPosting.published_at.is_not(None), JobPosting.canonical_id.is_(None))).all()
    latencies = [(fs - pub).total_seconds() / 60 for fs, pub in lat if pub is not None and fs >= pub]
    apps_today = session.scalar(select(func.count()).select_from(Application).where(
        Application.candidate_id == candidate.id, Application.applied_at >= today)) or 0
    # Newly *published* (the employer's own timestamp says so) vs newly *discovered* (first seen by us).
    published_24h = session.scalar(select(func.count()).select_from(JobPosting).where(
        JobPosting.published_at >= day_ago, JobPosting.published_confidence.in_(("high", "medium")),
        JobPosting.canonical_id.is_(None), JobPosting.status == "open", demo_filter)) or 0
    return {
        "jobs_published_24h": metric(published_24h if runs_24h else None, runs_24h,
                                     None if runs_24h else "No successful collection runs in the last 24 hours"),
        "next_actions": next_actions(session, candidate),
        "source_problems": source_problems(session),
        "notifications": delivery_summary(session, candidate),
        "jobs_discovered_today": metric(new_today if runs_today else None, runs_today,
                                        None if runs_today else "No successful collection runs today"),
        "jobs_discovered_24h": metric(new_24h if runs_24h else None, runs_24h,
                                      None if runs_24h else "No successful collection runs in the last 24 hours"),
        "high_priority_24h": metric(high_24h, None),
        "average_detection_minutes": metric(round(sum(latencies) / len(latencies), 1) if latencies else None,
                                            len(latencies),
                                            None if latencies else "Needs confirmed new postings (with publication times) from the last 7 days",
                                            "minutes"),
        "applications_today": metric(apps_today, None),
        "eligibility": {"eligible": elig.get("eligible", 0), "needs_review": elig.get("needs_review", 0),
                        "ineligible": elig.get("ineligible", 0)},
        "priority": dict(labels),
    }


def full_analytics(session: Session, candidate: Candidate, days: int = 30) -> dict[str, Any]:
    now = utcnow()
    since = now - timedelta(days=days)
    out: dict[str, Any] = {"window_days": days, "dashboard": dashboard(session, candidate)}

    apps = list(session.scalars(select(Application).where(Application.candidate_id == candidate.id)))
    events = session.execute(select(ApplicationEvent.application_id, ApplicationEvent.to_status)
                             .join(Application, Application.id == ApplicationEvent.application_id)
                             .where(Application.candidate_id == candidate.id)).all()
    reached: dict[int, set[str]] = defaultdict(set)
    for aid, status in events:
        reached[aid].add(status)
    applied = [a for a in apps if a.applied_at is not None]
    responded = [a for a in applied if reached[a.id] & RESPONSE_STATUSES]
    interviewed = [a for a in applied if reached[a.id] & INTERVIEW_STATUSES]
    offers = [a for a in applied if "offer_received" in reached[a.id]]
    out["applications_per_day"] = _series([a.applied_at for a in applied if a.applied_at and a.applied_at >= since],
                                          since, now, candidate.timezone or "UTC")
    gaps = [(a.applied_at - a.job_published_at).total_seconds() / 3600 for a in applied
            if a.applied_at and a.job_published_at and a.applied_at >= a.job_published_at]
    out["avg_posting_to_application_hours"] = metric(round(sum(gaps) / len(gaps), 1) if gaps else None, len(gaps),
                                                     None if gaps else "No applications with a known publication time",
                                                     "hours")
    out["recruiter_response_rate"] = _rate(len(responded), len(applied), "submitted applications")
    out["interview_conversion_rate"] = _rate(len(interviewed), len(applied), "submitted applications")
    out["offer_conversion_rate"] = _rate(len(offers), len(interviewed), "interviews")

    by_source: dict[str, dict[str, int]] = defaultdict(lambda: {"applied": 0, "responses": 0, "interviews": 0})
    by_resume: dict[str, dict[str, int]] = defaultdict(lambda: {"applied": 0, "responses": 0, "interviews": 0})
    names = {v.id: v.name for v in session.scalars(select(ResumeVersion).where(ResumeVersion.candidate_id == candidate.id))}
    for a in applied:
        for bucket, key in ((by_source, a.source_kind or "external"),
                            (by_resume, names.get(a.resume_version_id or -1, "Not recorded"))):
            bucket[key]["applied"] += 1
            bucket[key]["responses"] += int(a in responded)
            bucket[key]["interviews"] += int(a in interviewed)
    jobs_by_source = dict(session.execute(
        select(JobSource.kind, func.count()).join(JobPosting, JobPosting.source_id == JobSource.id)
        .where(JobPosting.first_seen_at >= since, JobPosting.discovery_class.in_(FRESH_CLASSES))
        .group_by(JobSource.kind)).all())
    out["by_source"] = [{"source": k, "new_jobs": jobs_by_source.get(k, 0), **by_source.get(k, {"applied": 0, "responses": 0, "interviews": 0})}
                        for k in sorted(set(jobs_by_source) | set(by_source))]
    out["by_resume_version"] = [{"resume_version": k, **v} for k, v in sorted(by_resume.items())]

    ai = session.execute(select(AIUsage.purpose, func.count(), func.sum(AIUsage.input_tokens + AIUsage.output_tokens),
                                func.sum(AIUsage.cost_usd), func.sum(cast(AIUsage.cached, Integer)))
                         .where(AIUsage.at >= since).group_by(AIUsage.purpose)).all()
    out["ai"] = {"budget": budget_status(session),
                 "by_purpose": [{"purpose": p, "calls": n, "tokens": int(t or 0), "cost_usd": round(float(c or 0), 4),
                                 "cache_hits": int(h or 0)} for p, n, t, c, h in ai]}
    runs = session.execute(select(JobSource.id, JobSource.kind, JobSource.board_token, CollectionRun.status, func.count())
                           .join(CollectionRun, CollectionRun.source_id == JobSource.id)
                           .where(CollectionRun.started_at >= now - timedelta(days=7))
                           .group_by(JobSource.id, JobSource.kind, JobSource.board_token, CollectionRun.status)).all()
    per: dict[int, dict[str, Any]] = {}
    for sid, kind, board, status, n in runs:
        row = per.setdefault(sid, {"source_id": sid, "kind": kind, "board": board, "runs": 0, "failed": 0})
        row["runs"] += n
        if status == "failed":
            row["failed"] += n
    for row in per.values():
        row["failure_rate"] = round(row["failed"] / row["runs"], 4) if row["runs"] else None
    out["source_failure_rates"] = sorted(per.values(), key=lambda r: -(r["failure_rate"] or 0))
    return out


def _series(times: list[datetime], since: datetime, now: datetime, tz: str) -> list[dict[str, Any]]:
    zone = ZoneInfo(tz)
    counts: dict[str, int] = defaultdict(int)
    for t in times:
        counts[t.astimezone(zone).date().isoformat()] += 1
    out = []
    day = since.astimezone(zone).date()
    end = now.astimezone(zone).date()
    while day <= end:
        out.append({"date": day.isoformat(), "count": counts.get(day.isoformat(), 0)})
        day += timedelta(days=1)
    return out


def next_actions(session: Session, candidate: Candidate, limit: int = 5) -> list[dict[str, Any]]:
    """The best open jobs to act on: apply-now and review matches you haven't applied to or dismissed."""
    rows = session.execute(
        select(JobMatch, JobPosting).join(JobPosting, JobPosting.id == JobMatch.posting_id)
        .where(JobMatch.candidate_id == candidate.id, JobPosting.status == "open", JobPosting.canonical_id.is_(None),
               JobMatch.priority_label.in_(("apply_now", "review")), JobMatch.eligibility != "ineligible",
               JobMatch.dismissed.is_(False),
               ~exists().where(Application.candidate_id == candidate.id, Application.posting_id == JobPosting.id))
        .order_by(JobMatch.priority_score.desc().nulls_last()).limit(limit)).all()
    return [{"posting_id": p.id, "title": p.title, "company": p.company.name if p.company else "",
             "priority_label": m.priority_label, "fit_score": m.fit_score, "eligibility": m.eligibility,
             "confidence_label": m.confidence_label, "recommended_action": m.recommended_action} for m, p in rows]


def source_problems(session: Session) -> list[dict[str, Any]]:
    """Sources that are failing or were switched off, with the reason, worst first."""
    rows = session.scalars(select(JobSource).where(
        JobSource.kind.notin_(("manual", "demo")),
        (JobSource.status.in_(("failing", "degraded"))) | (JobSource.enabled.is_(False) & JobSource.disabled_reason.is_not(None)),
    ).order_by(JobSource.consecutive_failures.desc()).limit(10))
    return [{"source_id": s.id, "company": s.company.name if s.company else s.board_token, "kind": s.kind,
             "status": "disabled" if not s.enabled else s.status, "failures": s.consecutive_failures,
             "reason": s.disabled_reason or s.last_error} for s in rows]
