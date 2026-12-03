"""Role-specific notifications for team members (in-app, with optional email through the outbox).

Each notification has a deterministic `dedupe_key`, so retries and concurrent workers never create
duplicates. External copies are rows in notification_deliveries written in the same transaction
(transactional outbox) and sent by the existing retrying delivery worker.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import utcnow
from app.models import (
    Application,
    Candidate,
    JobAssignment,
    JobPosting,
    JobSource,
    Notification,
    NotificationDelivery,
    Organization,
    OrganizationMembership,
    User,
)

# Which kinds each role receives, and whether an email copy is sent when the member opted in.
KINDS = {
    "assignment_new": "New assigned opportunity",
    "assignment_urgent": "Urgent matching vacancy",
    "assignment_reassigned": "Assignment changed",
    "review_requested": "Review requested",
    "review_completed": "Review completed",
    "stale_assignment": "Stale assignment",
    "low_quality": "Low-quality application",
    "duplicate_attempt": "Potential duplicate application",
    "source_failure": "Job source failing",
    "daily_summary": "Daily team summary",
    "materials_for_approval": "Application prepared for your approval",
    "application_submitted": "Application submitted",
    "recruiter_response": "Recruiter response",
    "interview_scheduled": "Interview scheduled",
    "application_confirmed": "Application confirmed by employer",
    "assessment_requested": "Assessment requested",
    "offer_received": "Offer received",
    "application_rejected": "Application rejected",
    "interview_update": "Interview update",
    "email_review_needed": "Email event needs review",
    "mailbox_sync_failed": "Mailbox sync failing",
    "task_assigned": "New action item",
}


def notify_user(db: Session, *, user_id: int, org_id: int | None, kind: str, title: str, body: str = "",
                link: str | None = None, entity: tuple[str, int] | None = None, dedupe_key: str) -> Notification | None:
    if db.scalar(select(Notification.id).where(Notification.dedupe_key == dedupe_key)) is not None:
        return None
    n = Notification(organization_id=org_id, user_id=user_id, kind=kind, title=title[:300], body=body[:4000],
                     link=link, entity_type=entity[0] if entity else None, entity_id=entity[1] if entity else None,
                     dedupe_key=dedupe_key[:200], created_at=utcnow())
    try:
        with db.begin_nested():
            db.add(n)
            db.flush()
    except IntegrityError:
        return None
    _queue_external(db, n)
    return n


def _queue_external(db: Session, n: Notification) -> None:
    m = db.scalar(select(OrganizationMembership).where(OrganizationMembership.user_id == n.user_id,
                                                       OrganizationMembership.organization_id == n.organization_id))
    prefs = (m.preferences if m else None) or {}
    if not prefs.get("email") or n.kind in set(prefs.get("muted", [])):
        return
    if not get_settings().smtp_host:
        return
    user = db.get(User, n.user_id)
    if user is None or not user.email or "@" not in user.email or user.email.endswith("@localhost"):
        return
    db.add(NotificationDelivery(user_id=n.user_id, notification_id=n.id, channel="email",
                                delivery_key=f"notification:{n.id}:email", subject=f"JobRadar: {n.title}",
                                body=f"{n.body}\n\n{n.link or ''}".strip()))


def members(db: Session, org_id: int | None, *roles: str) -> list[int]:
    if org_id is None:
        return []
    return list(db.scalars(select(OrganizationMembership.user_id).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.role.in_(roles),
        OrganizationMembership.active.is_(True))))


def _job(db: Session, posting_id: int | None) -> str:
    p = db.get(JobPosting, posting_id) if posting_id else None
    return f"{p.title} at {p.company.name}" if p else "a job"


def _cand(db: Session, candidate_id: int) -> str:
    c = db.get(Candidate, candidate_id)
    return (c.internal_ref or c.label) if c else f"candidate {candidate_id}"


# --- Bidders ------------------------------------------------------------------------------------

def assignment_given(db: Session, a: JobAssignment, *, reassigned: bool, previous_bidder_id: int | None = None) -> None:
    if a.bidder_id is None:
        return
    urgent = (a.priority_score or 0) >= 85
    kind = "assignment_reassigned" if reassigned else ("assignment_urgent" if urgent else "assignment_new")
    what = f"{_job(db, a.posting_id)} for {_cand(db, a.candidate_id)}"
    notify_user(db, user_id=a.bidder_id, org_id=a.organization_id, kind=kind,
                title=("Urgent: " if urgent and not reassigned else "") + f"New opportunity: {what}",
                body="Open your workspace to start.", link=f"/workspace?assignment={a.id}",
                entity=("job_assignment", a.id), dedupe_key=f"assign:{a.id}:{a.bidder_id}:{int(reassigned)}")
    if reassigned and previous_bidder_id:
        notify_user(db, user_id=previous_bidder_id, org_id=a.organization_id, kind="assignment_reassigned",
                    title=f"Reassigned to a teammate: {what}", entity=("job_assignment", a.id),
                    dedupe_key=f"unassign:{a.id}:{previous_bidder_id}:{a.bidder_id}")


def review_completed(db: Session, app: Application, decision: str, review_id: int) -> None:
    if app.bidder_id:
        verb = {"approved": "approved", "changes_requested": "needs corrections", "override": "was re-scored"}
        notify_user(db, user_id=app.bidder_id, org_id=app.organization_id, kind="review_completed",
                    title=f"Review: {app.job_title} at {app.company_name} {verb.get(decision, decision)}",
                    link=f"/my-applications?application={app.id}", entity=("application", app.id),
                    dedupe_key=f"reviewed:{review_id}")


# --- Status-driven (reviewers, candidates) ------------------------------------------------------

def on_application_status(db: Session, app: Application, previous: str) -> None:
    from app.applications.states import phase

    current = phase(app)
    if current == previous:
        return
    what = f"{app.job_title} at {app.company_name}"
    if current == "awaiting_review":
        reasons = ", ".join((app.quality or {}).get("review_reasons", [])[:3])
        for uid in members(db, app.organization_id, "reviewer", "manager"):
            if uid == app.bidder_id:
                continue
            notify_user(db, user_id=uid, org_id=app.organization_id, kind="review_requested",
                        title=f"Review requested: {what}", body=reasons, link=f"/reviews?application={app.id}",
                        entity=("application", app.id), dedupe_key=f"review-req:{app.id}:{app.rework_count}:{uid}")
    kind = {"submitted": "application_submitted", "confirmed": "application_confirmed",
            "recruiter_response": "recruiter_response", "screening_requested": "recruiter_response",
            "interview_scheduled": "interview_scheduled", "technical_assessment": "assessment_requested",
            "technical_interview": "interview_scheduled", "final_interview": "interview_scheduled",
            "offer_received": "offer_received", "rejected": "application_rejected"}.get(app.status)
    if not kind:
        return
    link = f"/applications?application={app.id}"
    c = db.get(Candidate, app.candidate_id)
    recipients: set[int] = set()
    if c is not None and c.user_id is not None:
        recipients.add(c.user_id)
    # Employer-side news also goes to the responsible bidder and, for outcomes, to managers.
    if app.status not in ("submitted",) and app.bidder_id:
        recipients.add(app.bidder_id)
    if app.status in ("offer_received", "final_interview"):
        recipients.update(members(db, app.organization_id, "manager"))
    who = f"{c.label} · " if c is not None else ""
    for uid in recipients:
        notify_user(db, user_id=uid, org_id=app.organization_id, kind=kind,
                    title=f"{KINDS[kind]}: {who}{what}", link=link,
                    entity=("application", app.id), dedupe_key=f"app:{kind}:{app.id}:{app.status}:{uid}")


def materials_for_approval(db: Session, c: Candidate, posting_id: int | None, material_ids: list[int]) -> None:
    if c.user_id is None or not material_ids:
        return
    notify_user(db, user_id=c.user_id, org_id=c.organization_id, kind="materials_for_approval",
                title=f"Please review materials for {_job(db, posting_id)}",
                body="Approve or reject them; nothing is sent to employers without your approval.",
                link=f"/jobs/{posting_id}" if posting_id else None, entity=("candidate", c.id),
                dedupe_key=f"mats:{c.id}:{min(material_ids)}")


# --- Managers -----------------------------------------------------------------------------------

def low_quality(db: Session, app: Application, score: float, threshold: float) -> None:
    for uid in members(db, app.organization_id, "manager"):
        notify_user(db, user_id=uid, org_id=app.organization_id, kind="low_quality",
                    title=f"Low-quality application ({score:.0f}/100): {app.job_title} at {app.company_name}",
                    body=f"Below the {threshold:.0f} threshold.", link=f"/reviews?application={app.id}",
                    entity=("application", app.id), dedupe_key=f"lowq:{app.id}:{uid}")


def duplicate_attempt(db: Session, app: Application, actor_id: int | None) -> None:
    for uid in members(db, app.organization_id, "manager"):
        notify_user(db, user_id=uid, org_id=app.organization_id, kind="duplicate_attempt",
                    title=f"Duplicate attempt blocked: {app.job_title} at {app.company_name}",
                    body=f"Someone tried to start a second application for {_cand(db, app.candidate_id)}.",
                    link=f"/applications?application={app.id}", entity=("application", app.id),
                    dedupe_key=f"dup:{app.id}:{app.duplicate_attempts}:{uid}")


def stale_assignment(db: Session, a: JobAssignment, today: date) -> None:
    for uid in members(db, a.organization_id, "manager"):
        notify_user(db, user_id=uid, org_id=a.organization_id, kind="stale_assignment",
                    title=f"No progress on {_job(db, a.posting_id)} for {_cand(db, a.candidate_id)}",
                    link=f"/assignments?assignment={a.id}", entity=("job_assignment", a.id),
                    dedupe_key=f"stale:{a.id}:{today.isoformat()}:{uid}")


def source_failure(db: Session, src: JobSource, today: date) -> None:
    for org in db.scalars(select(Organization).where(Organization.is_active.is_(True))):
        for uid in members(db, org.id, "manager"):
            notify_user(db, user_id=uid, org_id=org.id, kind="source_failure",
                        title=f"Job source failing: {src.company.name if src.company else src.kind} ({src.kind})",
                        body=(src.disabled_reason or src.last_error or "")[:500], link="/watchlist",
                        entity=("job_source", src.id), dedupe_key=f"src:{src.id}:{today.isoformat()}:{uid}")


def daily_summary(db: Session, org: Organization, today: date, summary: dict[str, Any]) -> int:
    k = summary.get("kpis", {})
    body = (f"Applications submitted: {k.get('applications_submitted', 0)} · awaiting review: "
            f"{k.get('awaiting_review', 0)} · new eligible opportunities: {k.get('new_opportunities_today', 0)} · "
            f"interviews scheduled: {k.get('interviews_scheduled', 0)}")
    sent = 0
    for uid in members(db, org.id, "manager"):
        if notify_user(db, user_id=uid, org_id=org.id, kind="daily_summary",
                       title=f"Team summary for {today.isoformat()}", body=body, link="/",
                       dedupe_key=f"daily:{org.id}:{today.isoformat()}:{uid}"):
            sent += 1
    return sent
