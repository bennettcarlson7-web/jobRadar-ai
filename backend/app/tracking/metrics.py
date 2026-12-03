"""Tracking dashboard metrics. Definitions (also in docs/APPLICATION_TRACKING.md):

- A submission counts once per application, at `applied_at`, and only with an explicit submission record.
  Opening an employer page never counts; repeated confirmation emails never create a new application.
- Response and interview rates are cohort-based: only applications submitted at least `response_cohort_days`
  ago (policy, default 14) are in the denominator, so recent applications that had no time to get a reply
  do not drag rates down. Fewer than `min_sample` applications -> the rate is shown with a "small sample" note.
- Day boundaries are UTC.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.timeutil import as_utc, utcnow
from app.models import (
    Application,
    ApplicationEvent,
    ApplicationStatusHistory,
    Assessment,
    Candidate,
    CandidateEmailConnection,
    EventQueueItem,
    EventReviewItem,
    FollowUpTask,
    Interview,
    OrganizationMembership,
    User,
)
from app.team.access import Actor, visible_candidates


@dataclass
class Filters:
    start: datetime
    end: datetime
    candidate_id: int | None = None
    bidder_id: int | None = None
    employer: str | None = None
    source: str | None = None
    stage: str | None = None


def default_filters(days: int = 30, **kw: Any) -> Filters:
    now = utcnow()
    return Filters(start=now - timedelta(days=days), end=now + timedelta(seconds=1), **kw)


EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def ts(dt: datetime | None) -> datetime:
    """UTC-aware datetime (missing values sort first), so comparisons are total."""
    return as_utc(dt) or EPOCH


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def app_scope(actor: Actor, f: Filters | None = None) -> list[ColumnElement[bool]]:
    conds: list[ColumnElement[bool]] = [Application.organization_id == actor.org_id,
                                        Application.candidate_id.in_(select(Candidate.id).where(visible_candidates(actor)))]
    if actor.role == "bidder":
        conds.append(or_(Application.bidder_id.is_(None), Application.bidder_id == actor.user.id))
    if f is None:
        return conds
    if f.candidate_id:
        conds.append(Application.candidate_id == f.candidate_id)
    if f.bidder_id:
        conds.append(Application.bidder_id == f.bidder_id)
    if f.employer:
        conds.append(func.lower(Application.company_name).contains(f.employer.lower()))
    if f.source:
        conds.append(or_(Application.source_kind == f.source, Application.origin == f.source))
    if f.stage:
        conds.append(Application.status.in_(f.stage.split(",")))
    return conds


def _rate(num: int, den: int, min_sample: int) -> dict[str, Any]:
    if den == 0:
        return {"value": None, "n": 0, "note": "No applications old enough to measure yet"}
    out: dict[str, Any] = {"value": round(num / den, 3), "n": den, "note": None}
    if den < min_sample:
        out["note"] = f"Small sample ({den})"
    return out


def kpis(db: Session, actor: Actor, f: Filters, pol: dict[str, Any]) -> dict[str, Any]:
    now = utcnow()
    today = _day_start(now)
    week = today - timedelta(days=today.weekday())
    scope = app_scope(actor, f)
    apps = list(db.scalars(select(Application).where(*scope)))
    submitted = [a for a in apps if a.submission is not None and a.applied_at is not None]
    in_range = [a for a in submitted if f.start <= ts(a.applied_at) < f.end]
    ids = [a.id for a in apps]
    cohort_cut = now - timedelta(days=int(pol.get("response_cohort_days", 14)))
    cohort = [a for a in in_range if ts(a.applied_at) <= cohort_cut]
    min_sample = int(pol.get("min_sample", 5))

    def reached(status: str) -> int:
        if not ids:
            return 0
        return db.scalar(select(func.count(func.distinct(ApplicationStatusHistory.application_id))).where(
            ApplicationStatusHistory.application_id.in_(ids), ApplicationStatusHistory.to_status == status,
            ApplicationStatusHistory.changed_at >= f.start, ApplicationStatusHistory.changed_at < f.end)) or 0

    gaps = [(ts(a.recruiter_response_at) - ts(a.applied_at)).total_seconds() / 3600
            for a in in_range if a.recruiter_response_at and ts(a.recruiter_response_at) >= ts(a.applied_at)]
    active_candidates = db.scalar(select(func.count()).select_from(Candidate).where(
        visible_candidates(actor), Candidate.authorization_status == "authorized", Candidate.active.is_(True),
        Candidate.organization_id == actor.org_id)) or 0
    active_bidders = db.scalar(select(func.count()).select_from(OrganizationMembership).where(
        OrganizationMembership.organization_id == actor.org_id, OrganizationMembership.role == "bidder",
        OrganizationMembership.active.is_(True))) or 0
    upcoming = db.scalar(select(func.count()).select_from(Interview).where(
        Interview.application_id.in_(ids) if ids else Interview.id < 0,
        Interview.status.in_(("scheduled", "rescheduled")), Interview.scheduled_at >= now,
        Interview.scheduled_at <= now + timedelta(days=14))) or 0
    pending_assess = db.scalar(select(func.count()).select_from(Assessment).where(
        Assessment.application_id.in_(ids) if ids else Assessment.id < 0, Assessment.status == "pending")) or 0
    return {
        "active_candidates": active_candidates,
        "active_bidders": active_bidders,
        "submitted_today": sum(1 for a in submitted if ts(a.applied_at) >= today),
        "submitted_this_week": sum(1 for a in submitted if ts(a.applied_at) >= week),
        "submitted_in_range": len(in_range),
        "confirmed": sum(1 for a in apps if a.confirmed_at and f.start <= ts(a.confirmed_at) < f.end),
        "recruiter_responses": sum(1 for a in apps if a.recruiter_response_at
                                   and f.start <= ts(a.recruiter_response_at) < f.end),
        "upcoming_interviews": upcoming,
        "pending_assessments": pending_assess,
        "offers": reached("offer_received"),
        "rejections": reached("rejected"),
        "avg_response_hours": round(sum(gaps) / len(gaps), 1) if gaps else None,
        "response_rate": _rate(sum(1 for a in cohort if a.recruiter_response_at), len(cohort), min_sample),
        "interview_conversion": _rate(sum(1 for a in cohort if a.first_interview_at), len(cohort), min_sample),
        "pipeline": _pipeline(apps),
    }


def _pipeline(apps: list[Application]) -> dict[str, int]:
    out: dict[str, int] = {}
    for a in apps:
        out[a.status] = out.get(a.status, 0) + 1
    return out


def names(db: Session) -> dict[int, str]:
    return {uid: (n or e) for uid, n, e in db.execute(select(User.id, User.display_name, User.email))}


def feed(db: Session, actor: Actor, *, since: int = 0, limit: int = 40, f: Filters | None = None
         ) -> list[dict[str, Any]]:
    """Newest timeline events the actor may see (live activity feed); `since` is the event-id cursor."""
    q = (select(ApplicationEvent, Application.job_title, Application.company_name, Candidate.label)
         .join(Application, Application.id == ApplicationEvent.application_id)
         .join(Candidate, Candidate.id == Application.candidate_id)
         .where(*app_scope(actor, f), ApplicationEvent.id > since))
    rows = db.execute(q.order_by(ApplicationEvent.id.desc()).limit(min(limit, 200))).all()
    who = names(db)
    return [{"id": e.id, "application_id": e.application_id, "candidate_id": e.candidate_id, "candidate": label,
             "job_title": title, "company_name": company, "event_type": e.event_type, "from": e.from_status,
             "to": e.to_status, "effect": e.effect, "source": e.source, "confidence": e.confidence,
             "occurred_at": ts(e.occurred_at or e.at).isoformat(),
             "recorded_at": ts(e.at).isoformat(),
             "actor": who.get(e.actor_id) if e.actor_id else ("System" if e.source in ("email", "system") else None),
             "note": e.note} for e, title, company, label in rows]


def integration_health(db: Session, actor: Actor) -> dict[str, Any]:
    conns = db.execute(select(CandidateEmailConnection, Candidate.label).join(
        Candidate, Candidate.id == CandidateEmailConnection.candidate_id).where(
        visible_candidates(actor), CandidateEmailConnection.organization_id == actor.org_id)).all()
    queue_rows = dict(db.execute(select(EventQueueItem.status, func.count()).where(or_(
        EventQueueItem.organization_id == actor.org_id, EventQueueItem.organization_id.is_(None))).group_by(
        EventQueueItem.status)).all())
    last = max((ts(c.last_success_at) for c, _ in conns if c.last_success_at), default=None)  # noqa
    return {
        "last_sync_at": last.isoformat() if last else None,
        "connections": [{"id": c.id, "candidate_id": c.candidate_id, "candidate": label, "provider": c.provider,
                         "email": _mask(c.email_address), "status": c.status,
                         "last_sync_at": _iso(c.last_sync_at), "last_success_at": _iso(c.last_success_at),
                         "last_error": c.last_error, "push": bool(c.subscription_id),
                         "subscription_expires_at": _iso(c.subscription_expires_at),
                         "messages_synced": c.messages_synced} for c, label in conns],
        "queue": {"pending": queue_rows.get("pending", 0) + queue_rows.get("processing", 0),
                  "failed_retrying": 0, "dead": queue_rows.get("dead", 0)},
        "healthy": all(c.status in ("active", "revoked") for c, _ in conns) and not queue_rows.get("dead"),
    }


def _iso(dt: datetime | None) -> str | None:
    d = as_utc(dt)
    return d.isoformat() if d else None


def _mask(email: str) -> str:
    local, _, domain = email.partition("@")
    return (local[:2] + "***@" + domain) if domain else "***"


def open_counts(db: Session, actor: Actor) -> dict[str, int]:
    cand = select(Candidate.id).where(visible_candidates(actor))
    tasks_q = select(func.count()).select_from(FollowUpTask).where(
        FollowUpTask.organization_id == actor.org_id, FollowUpTask.status == "open",
        or_(FollowUpTask.candidate_id.in_(cand), FollowUpTask.owner_id == actor.user.id))
    return {"open_tasks": db.scalar(tasks_q) or 0,
            "my_tasks": db.scalar(tasks_q.where(FollowUpTask.owner_id == actor.user.id)) or 0,
            "open_reviews": db.scalar(select(func.count()).select_from(EventReviewItem).where(
                EventReviewItem.organization_id == actor.org_id, EventReviewItem.status == "open",
                EventReviewItem.candidate_id.in_(cand))) or 0}


def bidder_performance(db: Session, actor: Actor, f: Filters, pol: dict[str, Any]) -> list[dict[str, Any]]:
    """Per bidder, with accurate attribution (applications.bidder_id) and cohort-based conversion."""
    now = utcnow()
    cohort_cut = now - timedelta(days=int(pol.get("response_cohort_days", 14)))
    min_sample = int(pol.get("min_sample", 5))
    bidders = db.execute(select(OrganizationMembership.user_id, User.display_name, User.email).join(
        User, User.id == OrganizationMembership.user_id).where(
        OrganizationMembership.organization_id == actor.org_id, OrganizationMembership.role == "bidder")).all()
    if actor.role == "bidder":
        bidders = [b for b in bidders if b[0] == actor.user.id]
    days = max(1.0, (f.end - f.start).total_seconds() / 86400)
    out = []
    for uid, name, email in bidders:
        apps = list(db.scalars(select(Application).where(*app_scope(actor, f), Application.bidder_id == uid)))
        sub = [a for a in apps if a.submission is not None and a.applied_at
               and f.start <= ts(a.applied_at) < f.end]
        cohort = [a for a in sub if ts(a.applied_at) <= cohort_cut]
        qualified = [a for a in sub if (a.match_snapshot or {}).get("eligibility") != "ineligible"
                     and ((a.match_snapshot or {}).get("fit_score") or 0) >= 60]
        quality = [a.quality_score for a in sub if a.quality_score is not None]
        prep = [(ts(a.applied_at) - ts(a.assigned_at)).total_seconds() / 3600
                for a in sub if a.assigned_at and a.applied_at and ts(a.applied_at) >= ts(a.assigned_at)]
        corrections = db.scalar(select(func.count()).select_from(ApplicationStatusHistory).where(
            ApplicationStatusHistory.application_id.in_([a.id for a in apps]) if apps else
            ApplicationStatusHistory.id < 0, ApplicationStatusHistory.is_correction.is_(True))) or 0
        out.append({
            "user_id": uid, "name": name or email,
            "verified_submissions": len(sub), "qualified_applications": len(qualified),
            "applications_per_day": round(len(sub) / days, 2),
            "preparation_quality": round(sum(quality) / len(quality), 1) if quality else None,
            "recruiter_responses": sum(1 for a in sub if a.recruiter_response_at),
            "response_rate": _rate(sum(1 for a in cohort if a.recruiter_response_at), len(cohort), min_sample),
            "interview_conversion": _rate(sum(1 for a in cohort if a.first_interview_at), len(cohort), min_sample),
            "median_hours_to_submit": round(median(prep), 1) if prep else None,
            "rework": sum(a.rework_count for a in apps), "corrections": corrections,
            "duplicates_prevented": sum(a.duplicate_attempts for a in apps),
        })
    return sorted(out, key=lambda r: -r["verified_submissions"])


def candidate_detail(db: Session, actor: Actor, c: Candidate, pol: dict[str, Any]) -> dict[str, Any]:
    from app.team.candidates import bidder_ids, completeness

    now = utcnow()
    today = _day_start(now)
    f = Filters(start=datetime(2000, 1, 1, tzinfo=now.tzinfo), end=now + timedelta(seconds=1), candidate_id=c.id)
    apps = list(db.scalars(select(Application).where(*app_scope(actor, f))))
    ids = [a.id for a in apps]
    submitted = [a for a in apps if a.submission is not None and a.applied_at]
    cohort_cut = now - timedelta(days=int(pol.get("response_cohort_days", 14)))
    cohort = [a for a in submitted if ts(a.applied_at) <= cohort_cut]
    min_sample = int(pol.get("min_sample", 5))
    who = names(db)
    return {
        "candidate": {"id": c.id, "label": c.label, "internal_ref": c.internal_ref, "headline": c.headline,
                      "authorization_status": c.authorization_status, "active": c.active,
                      "timezone": c.timezone},
        "readiness": completeness(db, c),
        "bidders": [{"user_id": b, "name": who.get(b)} for b in bidder_ids(db, c.id)],
        "metrics": {
            "applications_today": sum(1 for a in submitted if ts(a.applied_at) >= today),
            "confirmed_total": sum(1 for a in apps if a.confirmed_at),
            "pending_responses": sum(1 for a in apps if a.status in ("submitted", "confirmed")),
            "interviews_scheduled": db.scalar(select(func.count()).select_from(Interview).where(
                Interview.application_id.in_(ids) if ids else Interview.id < 0,
                Interview.status.in_(("scheduled", "rescheduled")), Interview.scheduled_at >= now)) or 0,
            "technical_assessments": db.scalar(select(func.count()).select_from(Assessment).where(
                Assessment.application_id.in_(ids) if ids else Assessment.id < 0,
                Assessment.status == "pending")) or 0,
            "offers": sum(1 for a in apps if a.status == "offer_received"),
            "rejections": sum(1 for a in apps if a.status == "rejected"),
            "response_rate": _rate(sum(1 for a in cohort if a.recruiter_response_at), len(cohort), min_sample),
            "interview_conversion": _rate(sum(1 for a in cohort if a.first_interview_at), len(cohort), min_sample),
            "total_submitted": len(submitted),
        },
        "timeline": feed(db, actor, f=f, limit=30),
    }


def rows(db: Session, actor: Actor, f: Filters | None, *, q: str | None = None, limit: int = 300,
         offset: int = 0) -> dict[str, Any]:
    """Applications for the table and Kanban views (with candidate, bidder, next interview)."""
    conds = app_scope(actor, f)
    if q:
        like = f"%{q.lower()}%"
        conds.append(or_(func.lower(Application.company_name).like(like), func.lower(Application.job_title).like(like),
                         func.lower(func.coalesce(Application.requisition_id, "")).like(like)))
    total = db.scalar(select(func.count()).select_from(Application).where(*conds)) or 0
    items = db.execute(select(Application, Candidate.label).join(Candidate, Candidate.id == Application.candidate_id)
                       .where(*conds).order_by(Application.last_activity_at.desc().nullslast(), Application.id.desc())
                       .offset(offset).limit(min(limit, 500))).all()
    ids = [a.id for a, _ in items]
    nxt: dict[int, datetime] = {}
    if ids:
        for aid, at in db.execute(select(Interview.application_id, func.min(Interview.scheduled_at)).where(
                Interview.application_id.in_(ids), Interview.status.in_(("scheduled", "rescheduled")),
                Interview.scheduled_at >= utcnow()).group_by(Interview.application_id)):
            nxt[aid] = ts(at)
    who = names(db)
    return {"total": total, "items": [{
        "id": a.id, "candidate_id": a.candidate_id, "candidate": label, "bidder_id": a.bidder_id,
        "bidder": who.get(a.bidder_id) if a.bidder_id else None, "company_name": a.company_name,
        "job_title": a.job_title, "status": a.status, "draft_stage": a.draft_stage,
        "application_url": a.application_url, "source": a.source_kind or a.origin, "origin": a.origin,
        "requisition_id": a.requisition_id, "applied_at": _iso(a.applied_at), "confirmed_at": _iso(a.confirmed_at),
        "last_activity_at": _iso(a.last_activity_at), "next_action": a.next_action,
        "next_action_due_at": _iso(a.next_action_due_at), "next_interview_at": _iso(nxt.get(a.id)),
        "outcome": a.outcome, "resume_version_id": a.resume_version_id,
        "has_confirmation": bool(a.confirmation_evidence)} for a, label in items]}


__all__ = ["Filters", "and_", "bidder_performance", "candidate_detail", "default_filters", "feed",
           "integration_health", "kpis", "open_counts", "rows"]
