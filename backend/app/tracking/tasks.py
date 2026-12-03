"""Action center: tasks created from email events and from a periodic sweep, with suggested reply drafts.

Drafts are built only from facts stored on the candidate profile and the application (name, timezone and
working hours, job title, employer). JobRadar never sends them: a person copies, edits and sends.
Every task has a dedupe key, so events and sweeps can run repeatedly without creating duplicates, and tasks
whose reason has gone away are closed automatically.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.timeutil import as_utc, utcnow
from app.models import (
    Application,
    ApplicationEvent,
    Assessment,
    Candidate,
    CandidateBidder,
    CandidateEmailConnection,
    EmailMessage,
    EventReviewItem,
    FollowUpTask,
    Interview,
)
from app.tracking.classify import EmailClassification

TASK_KINDS = {
    "availability_request": "Interview availability requested",
    "upcoming_interview": "Upcoming interview",
    "assessment_deadline": "Assessment deadline",
    "awaiting_review": "Application awaiting review",
    "unmatched_email": "Recruitment email needs a decision",
    "stale_application": "No response yet",
    "follow_up": "Follow-up opportunity",
    "mailbox_sync_failed": "Mailbox sync failing",
    "offer_review": "Offer to review",
}
DRAFT_NOTE = "Suggested draft. JobRadar never sends email; review, edit and send it yourself."


def _owner_for(session: Session, candidate_id: int | None, app: Application | None) -> int | None:
    if app is not None and app.bidder_id:
        return app.bidder_id
    if candidate_id is None:
        return None
    return session.scalar(select(CandidateBidder.user_id).where(CandidateBidder.candidate_id == candidate_id)
                          .order_by(CandidateBidder.id))


def upsert_task(session: Session, *, key: str, kind: str, title: str, organization_id: int | None,
                candidate_id: int | None = None, application_id: int | None = None, details: str = "",
                due_at: datetime | None = None, priority: str = "normal", owner_id: int | None = None,
                source: tuple[str, int] | None = None, draft: dict[str, Any] | None = None) -> FollowUpTask | None:
    """Create the task once (dedupe key). An existing open task gets its due date and draft refreshed."""
    existing = session.scalar(select(FollowUpTask).where(FollowUpTask.dedupe_key == key))
    if existing is not None:
        if existing.status == "open":
            existing.due_at = due_at or existing.due_at
            if draft:
                existing.draft = draft
            existing.updated_at = utcnow()
        return None
    t = FollowUpTask(organization_id=organization_id, candidate_id=candidate_id, application_id=application_id,
                     kind=kind, title=title[:300], details=details[:4000], due_at=due_at, priority=priority,
                     owner_id=owner_id, status="open", source_type=source[0] if source else None,
                     source_id=source[1] if source else None, draft=draft, dedupe_key=key[:200],
                     created_at=utcnow(), updated_at=utcnow())
    try:
        with session.begin_nested():
            session.add(t)
            session.flush()
    except IntegrityError:
        return None
    if owner_id:
        from app.team.notify import notify_user

        notify_user(session, user_id=owner_id, org_id=organization_id, kind="task_assigned",
                    title=f"{TASK_KINDS.get(kind, 'Action')}: {title}", link=f"/actions?task={t.id}",
                    entity=("task", t.id), dedupe_key=f"task:{t.id}:{owner_id}")
    return t


def close_tasks(session: Session, *, where: Any, reason: str = "resolved") -> int:
    n = 0
    for t in session.scalars(select(FollowUpTask).where(FollowUpTask.status == "open", where)):
        t.status, t.completed_at, t.updated_at = "done", utcnow(), utcnow()
        t.details = (t.details + f"\n[Closed automatically: {reason}]").strip()[:4000]
        n += 1
    return n


# --- Drafts --------------------------------------------------------------------------------------

def _first_name(c: Candidate) -> str:
    return (c.full_name or "").split(" ")[0] or "[your name]"


def _hours(c: Candidate) -> str:
    wh = c.working_hours or {}
    tz = c.timezone or "UTC"
    if wh.get("start") and wh.get("end"):
        return f"weekdays between {wh['start']} and {wh['end']} ({tz})"
    return f"[add the times you are available] ({tz})"


def draft_for(kind: str, c: Candidate, app: Application | None, contact: str | None = None,
              when: datetime | None = None) -> dict[str, Any]:
    job = f"the {app.job_title} role" if app else "the role"
    employer = app.company_name if app else "your team"
    hello = f"Hi {contact.split(' ')[0]}," if contact else "Hello,"
    sign = f"Best regards,\n{c.full_name or '[your name]'}"
    grounded = ["candidate name", "candidate timezone and working hours", "application job title and employer"]
    if kind == "availability_request":
        subject, body = (f"Re: Interview availability for {job}",
                         f"{hello}\n\nThank you for the invitation to interview for {job} at {employer}. I am "
                         f"available {_hours(c)}. Please let me know which time works best for you.\n\n{sign}")
    elif kind == "upcoming_interview":
        at = when.strftime("%A %d %B at %H:%M UTC") if when else "[time]"
        subject, body = (f"Confirming our interview on {at}",
                         f"{hello}\n\nI am confirming our interview for {job} on {at}. I look forward to speaking "
                         f"with you.\n\n{sign}")
    elif kind in ("stale_application", "follow_up"):
        subject, body = (f"Following up on my application: {job}",
                         f"{hello}\n\nI applied for {job} at {employer} and wanted to follow up. I remain very "
                         f"interested in the position and would be glad to share anything else that would help "
                         f"your review.\n\n{sign}")
    elif kind == "assessment_deadline":
        subject, body = (f"Re: Assessment for {job}",
                         f"{hello}\n\nThank you for sending the assessment for {job}. I will complete it before "
                         f"the deadline.\n\n{sign}")
    elif kind == "offer_review":
        subject, body = (f"Re: Offer for {job}",
                         f"{hello}\n\nThank you very much for the offer for {job} at {employer}. I am reviewing "
                         f"the details and will get back to you shortly.\n\n{sign}")
    else:
        return {}
    return {"subject": subject, "body": body, "grounded_on": grounded, "note": DRAFT_NOTE}


# --- Event-driven --------------------------------------------------------------------------------

def for_review_item(session: Session, item: EventReviewItem) -> None:
    msg = session.get(EmailMessage, item.email_message_id) if item.email_message_id else None
    app = session.get(Application, item.application_id) if item.application_id else None
    subject = (msg.subject if msg else None) or "email"
    upsert_task(session, key=f"review:{item.id}", kind="unmatched_email",
                title=f"Decide: {subject[:150]}", organization_id=item.organization_id,
                candidate_id=item.candidate_id, application_id=item.application_id, details=item.reason,
                due_at=utcnow() + timedelta(days=1), priority="high" if item.kind == "conflict" else "normal",
                owner_id=_owner_for(session, item.candidate_id, app), source=("review", item.id))


def for_email_event(session: Session, app: Application, msg: EmailMessage, cls: EmailClassification,
                    ev: ApplicationEvent) -> None:
    c = session.get(Candidate, app.candidate_id)
    if c is None:
        return
    owner = _owner_for(session, app.candidate_id, app)
    received = as_utc(msg.received_at) or utcnow()
    contact = cls.recruiter.name
    base: dict[str, Any] = {"organization_id": app.organization_id, "candidate_id": app.candidate_id, "application_id": app.id,
            "owner_id": owner, "source": ("event", ev.id)}
    if any("availability" in a.lower() for a in cls.requested_actions):
        upsert_task(session, key=f"avail:{msg.id}", kind="availability_request",
                    title=f"Send availability: {app.job_title} at {app.company_name}", priority="high",
                    due_at=received + timedelta(days=1), details="The employer asked for interview availability.",
                    draft=draft_for("availability_request", c, app, contact), **base)
    if cls.event_type == "ASSESSMENT_REQUEST":
        from app.tracking.apply import _dt

        dl = _dt(cls.assessment_deadline)
        upsert_task(session, key=f"assess:{msg.id}", kind="assessment_deadline",
                    title=f"Complete assessment: {app.job_title} at {app.company_name}", priority="high",
                    due_at=dl or received + timedelta(days=3),
                    details=f"Platform: {cls.assessment_platform or 'see email'}."
                            + ("" if dl else " No deadline was stated; confirm it with the employer."),
                    draft=draft_for("assessment_deadline", c, app, contact), **base)
    if cls.event_type == "OFFER":
        upsert_task(session, key=f"offer:{msg.id}", kind="offer_review",
                    title=f"Offer to review: {app.job_title} at {app.company_name}", priority="high",
                    due_at=received + timedelta(days=2), draft=draft_for("offer_review", c, app, contact), **base)
    if cls.event_type in ("REJECTION", "OFFER"):
        close_tasks(session, where=and_(FollowUpTask.application_id == app.id,
                                        FollowUpTask.kind.in_(("stale_application", "follow_up"))),
                    reason=cls.event_type.lower())
    if cls.event_type == "INTERVIEW_CANCELLATION":
        close_tasks(session, where=and_(FollowUpTask.application_id == app.id,
                                        FollowUpTask.kind == "upcoming_interview"), reason="interview cancelled")
    if cls.event_type not in ("UNRELATED", "UNKNOWN"):
        close_tasks(session, where=and_(FollowUpTask.application_id == app.id,
                                        FollowUpTask.kind.in_(("stale_application",))), reason="employer replied")


# --- Periodic sweep ------------------------------------------------------------------------------

def sweep(session: Session, *, stale_days: int = 2, follow_up_days: int = 5) -> dict[str, int]:
    """Create time-based tasks and close tasks whose reason is gone. Safe to run often."""
    now = utcnow()
    out = {"upcoming_interview": 0, "stale_application": 0, "follow_up": 0, "awaiting_review": 0,
           "mailbox_sync_failed": 0, "closed": 0}
    soon = now + timedelta(hours=72)
    for iv in session.scalars(select(Interview).where(Interview.status.in_(("scheduled", "rescheduled")),
                                                     Interview.scheduled_at.is_not(None),
                                                     Interview.scheduled_at >= now, Interview.scheduled_at <= soon)):
        app = session.get(Application, iv.application_id)
        c = session.get(Candidate, iv.candidate_id or (app.candidate_id if app else 0))
        if app is None or c is None:
            continue
        when = as_utc(iv.scheduled_at)
        assert when is not None
        if upsert_task(session, key=f"interview:{iv.id}:{when.isoformat()}", kind="upcoming_interview",
                       title=f"Interview {when.strftime('%a %d %b %H:%M')} UTC: {app.job_title} at {app.company_name}",
                       organization_id=app.organization_id, candidate_id=app.candidate_id, application_id=app.id,
                       due_at=when, priority="high" if when - now < timedelta(hours=48) else "normal",
                       owner_id=_owner_for(session, app.candidate_id, app), source=("interview", iv.id),
                       details=f"{iv.stage.title()} round {iv.round}. " + (f"Link: {iv.meeting_link}" if iv.meeting_link else ""),
                       draft=draft_for("upcoming_interview", c, app, (iv.contact or {}).get("name"), when)):
            out["upcoming_interview"] += 1
    stale_cut = now - timedelta(days=stale_days)
    follow_cut = now - timedelta(days=follow_up_days)
    apps = session.scalars(select(Application).where(or_(
        and_(Application.status.in_(("submitted", "confirmed")), Application.last_activity_at < stale_cut),
        and_(Application.status.in_(("recruiter_response", "screening_requested")),
             Application.last_activity_at < follow_cut))))
    org_days: dict[int | None, int] = {}
    for app in apps:
        c = session.get(Candidate, app.candidate_id)
        if c is None:
            continue
        if app.organization_id not in org_days:
            from app.models import Organization
            from app.team.policy import policy

            org = session.get(Organization, app.organization_id) if app.organization_id else None
            org_days[app.organization_id] = int(policy(org).get("follow_up_after_days", stale_days))
        if app.status in ("submitted", "confirmed") and \
                (as_utc(app.last_activity_at) or now) > now - timedelta(days=org_days[app.organization_id]):
            continue
        kind = "stale_application" if app.status in ("submitted", "confirmed") else "follow_up"
        last = as_utc(app.last_activity_at) or now
        days = (now - last).days
        if upsert_task(session, key=f"{kind}:{app.id}:{last.date().isoformat()}", kind=kind,
                       title=f"{'No response' if kind == 'stale_application' else 'Follow up'} after {days} days: "
                             f"{app.job_title} at {app.company_name}",
                       organization_id=app.organization_id, candidate_id=app.candidate_id, application_id=app.id,
                       due_at=now + timedelta(days=1), owner_id=_owner_for(session, app.candidate_id, app),
                       source=("application", app.id), draft=draft_for(kind, c, app)):
            out[kind] += 1
    for app in session.scalars(select(Application).where(Application.status == "draft",
                                                         Application.draft_stage == "awaiting_review")):
        if upsert_task(session, key=f"awaiting-review:{app.id}:{app.rework_count}", kind="awaiting_review",
                       title=f"Review: {app.job_title} at {app.company_name}", organization_id=app.organization_id,
                       candidate_id=app.candidate_id, application_id=app.id, due_at=now + timedelta(hours=12),
                       details="A reviewer's approval is required before this application can be submitted.",
                       source=("application", app.id)):
            out["awaiting_review"] += 1
    for conn in session.scalars(select(CandidateEmailConnection).where(
            CandidateEmailConnection.status.in_(("error", "needs_reauth")))):
        c = session.get(Candidate, conn.candidate_id)
        if c is None:
            continue
        if upsert_task(session, key=f"mailbox:{conn.id}:{conn.status}:{(conn.last_sync_at or now).date()}",
                       kind="mailbox_sync_failed", title=f"Reconnect {conn.provider.title()} mailbox for {c.label}",
                       organization_id=conn.organization_id, candidate_id=conn.candidate_id, priority="high",
                       due_at=now + timedelta(hours=12), owner_id=c.user_id,
                       details=f"{conn.last_error or 'Sync failed'}. Only the candidate can reconnect their mailbox.",
                       source=("mailbox", conn.id)):
            out["mailbox_sync_failed"] += 1
    # Close tasks whose reason went away.
    not_awaiting = select(Application.id).where(or_(Application.status != "draft",
                                                    Application.draft_stage != "awaiting_review"))
    resolved_reviews = select(EventReviewItem.id).where(EventReviewItem.status != "open")
    healthy = select(CandidateEmailConnection.id).where(CandidateEmailConnection.status.in_(("active", "revoked")))
    done_assessments = select(Assessment.application_id).where(
        Assessment.status.in_(("submitted", "completed", "cancelled")))
    rules = [
        (and_(FollowUpTask.kind == "awaiting_review", FollowUpTask.application_id.in_(not_awaiting)),
         "review finished"),
        (and_(FollowUpTask.kind == "unmatched_email", FollowUpTask.source_id.in_(resolved_reviews)),
         "review item resolved"),
        (and_(FollowUpTask.kind == "mailbox_sync_failed", FollowUpTask.source_id.in_(healthy)),
         "mailbox healthy or disconnected"),
        (and_(FollowUpTask.kind == "assessment_deadline", FollowUpTask.application_id.in_(done_assessments)),
         "assessment done"),
        (and_(FollowUpTask.kind == "upcoming_interview", FollowUpTask.due_at < now - timedelta(hours=6)),
         "interview time passed"),
    ]
    for where, reason in rules:
        out["closed"] += close_tasks(session, where=where, reason=reason)
    return out
