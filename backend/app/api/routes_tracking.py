"""Real-time application tracking: dashboard KPIs, live activity feed, application timelines, manual events and
corrections, interviews and assessments, the email review queue, the action center and manual email entry.

Access: everything is scoped to the actor's organization and to the candidates the actor may see (bidders:
assigned candidates; candidates: themselves). Invisible objects answer 404.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.api.deps import DB, CurrentActor, ManagerActor
from app.api.serializers import event_out, interview_out, iso
from app.applications.service import (
    ApplicationError,
    Submission,
    change_status,
    correct_status,
    record_event,
)
from app.applications.states import LABELS, ORDER, TERMINAL, allowed_next
from app.core.timeutil import as_utc, utcnow
from app.models import (
    APPLICATION_STATUSES,
    Application,
    ApplicationEventMatch,
    ApplicationStatusHistory,
    Assessment,
    Candidate,
    EmailMessage,
    EventReviewItem,
    FollowUpTask,
    Interview,
)
from app.team.access import Actor, audit, candidate_permissions, require_candidate, visible_candidates
from app.team.policy import policy
from app.tracking import metrics, pipeline, tasks
from app.tracking.review import ReviewError, resolve

router = APIRouter(tags=["tracking"], prefix="/tracking")


def _filters(days: int, start: datetime | None, end: datetime | None, candidate_id: int | None,
             bidder_id: int | None, employer: str | None, source: str | None, stage: str | None) -> metrics.Filters:
    now = utcnow()
    s = as_utc(start) or now - timedelta(days=max(1, min(days, 730)))
    e = as_utc(end) or now + timedelta(seconds=1)
    return metrics.Filters(start=s, end=e, candidate_id=candidate_id, bidder_id=bidder_id, employer=employer or None,
                           source=source or None, stage=stage or None)


def _app(db: DB, actor: Actor, application_id: int, need: str = "view") -> Application:
    a = db.get(Application, application_id)
    if a is None or a.organization_id != actor.org_id:
        raise HTTPException(404, "Application not found")
    require_candidate(db, actor, a.candidate_id, need)
    if actor.role == "bidder" and a.bidder_id not in (None, actor.user.id):
        raise HTTPException(404, "Application not found")
    return a


# --- Dashboard ------------------------------------------------------------------------------------

@router.get("/dashboard")
def dashboard(actor: CurrentActor, db: DB, days: int = 30, start: datetime | None = None, end: datetime | None = None,
              candidate_id: int | None = None, bidder_id: int | None = None, employer: str | None = None,
              source: str | None = None, stage: str | None = None) -> dict[str, Any]:
    f = _filters(days, start, end, candidate_id, bidder_id, employer, source, stage)
    pol = policy(actor.org)
    events = metrics.feed(db, actor, f=f, limit=40)
    return {"filters": {"start": f.start.isoformat(), "end": f.end.isoformat()},
            "kpis": metrics.kpis(db, actor, f, pol), "feed": events,
            "cursor": max((e["id"] for e in events), default=0),
            "health": metrics.integration_health(db, actor), "counts": metrics.open_counts(db, actor),
            "statuses": [{"key": s, "label": LABELS[s]} for s in APPLICATION_STATUSES]}


@router.get("/live")
def live(actor: CurrentActor, db: DB, since: int = 0, candidate_id: int | None = None) -> dict[str, Any]:
    """Incremental update for open dashboards (polled every few seconds; cheap when nothing changed)."""
    f = metrics.default_filters(days=3650, candidate_id=candidate_id)
    events = metrics.feed(db, actor, since=since, f=f, limit=50)
    health = metrics.integration_health(db, actor)
    return {"cursor": max([since, *(e["id"] for e in events)]), "events": events,
            "counts": metrics.open_counts(db, actor), "last_sync_at": health["last_sync_at"],
            "healthy": health["healthy"], "server_time": utcnow().isoformat()}


@router.get("/applications")
def applications(actor: CurrentActor, db: DB, days: int = 3650, start: datetime | None = None,
                 end: datetime | None = None, candidate_id: int | None = None, bidder_id: int | None = None,
                 employer: str | None = None, source: str | None = None, stage: str | None = None,
                 q: str | None = None, limit: int = 300, offset: int = 0) -> dict[str, Any]:
    f = _filters(days, start, end, candidate_id, bidder_id, employer, source, stage)
    f.start = min(f.start, utcnow() - timedelta(days=3650))  # the table shows all applications; KPIs use ranges
    return metrics.rows(db, actor, f, q=q, limit=limit, offset=offset)


@router.get("/bidders")
def bidders(actor: CurrentActor, db: DB, days: int = 30, start: datetime | None = None,
            end: datetime | None = None, candidate_id: int | None = None) -> list[dict[str, Any]]:
    if actor.role not in ("manager", "reviewer", "bidder"):
        raise HTTPException(403, "Your role does not allow this action")
    f = _filters(days, start, end, candidate_id, None, None, None, None)
    return metrics.bidder_performance(db, actor, f, policy(actor.org))


@router.get("/candidates")
def candidates(actor: CurrentActor, db: DB) -> list[dict[str, Any]]:
    rows = db.scalars(select(Candidate).where(visible_candidates(actor)).order_by(Candidate.label))
    return [{"id": c.id, "label": c.label, "internal_ref": c.internal_ref,
             "authorization_status": c.authorization_status, "active": c.active} for c in rows]


@router.get("/candidates/{candidate_id}")
def candidate_detail(candidate_id: int, actor: CurrentActor, db: DB) -> dict[str, Any]:
    c = require_candidate(db, actor, candidate_id, "view")
    out = metrics.candidate_detail(db, actor, c, policy(actor.org))
    out["permissions"] = sorted(candidate_permissions(db, actor, c))
    out["is_own_profile"] = c.user_id == actor.user.id
    return out


# --- Timeline -------------------------------------------------------------------------------------

@router.get("/applications/{application_id}")
def timeline(application_id: int, actor: CurrentActor, db: DB) -> dict[str, Any]:
    a = _app(db, actor, application_id)
    c = db.get(Candidate, a.candidate_id)
    who = metrics.names(db)
    events = sorted(a.events, key=lambda e: (as_utc(e.occurred_at) or as_utc(e.at), e.id))  # type: ignore[arg-type,return-value]
    msgs = {m.id: m for m in db.scalars(select(EmailMessage).where(EmailMessage.application_id == a.id))}
    history = db.scalars(select(ApplicationStatusHistory).where(ApplicationStatusHistory.application_id == a.id)
                         .order_by(ApplicationStatusHistory.changed_at, ApplicationStatusHistory.id))
    assessments = db.scalars(select(Assessment).where(Assessment.application_id == a.id).order_by(Assessment.id))
    perms = candidate_permissions(db, actor, c) if c else frozenset()
    return {
        "application": {"id": a.id, "candidate_id": a.candidate_id, "candidate": c.label if c else None,
                        "company_name": a.company_name, "job_title": a.job_title, "status": a.status,
                        "status_label": LABELS[a.status], "draft_stage": a.draft_stage,
                        "bidder_id": a.bidder_id, "bidder": who.get(a.bidder_id) if a.bidder_id else None,
                        "application_url": a.application_url, "source": a.source_kind or a.origin,
                        "posting_id": a.posting_id, "canonical_job_key": a.canonical_job_key,
                        "requisition_id": a.requisition_id, "employer_domain": a.employer_domain,
                        "resume_version_id": a.resume_version_id, "applied_at": iso(a.applied_at),
                        "confirmed_at": iso(a.confirmed_at), "submission": a.submission,
                        "confirmation_evidence": a.confirmation_evidence or [], "outcome": a.outcome,
                        "last_activity_at": iso(a.last_activity_at), "next_action": a.next_action,
                        "next_action_due_at": iso(a.next_action_due_at),
                        "status_effective_at": iso(a.status_effective_at)},
        "timeline": [{**event_out(e), "candidate": c.label if c else None,
                      "actor": who.get(e.actor_id) if e.actor_id else (
                          "JobRadar (email)" if e.source == "email" else "JobRadar" if e.source == "system" else None),
                      "email": _email_ref(msgs.get(e.email_message_id or -1))} for e in events],
        "status_history": [{"from": h.from_status, "to": h.to_status, "changed_at": iso(h.changed_at),
                            "effective_at": iso(h.effective_at), "source": h.source, "reason": h.reason,
                            "is_correction": h.is_correction, "actor": who.get(h.actor_id) if h.actor_id else None}
                           for h in history],
        "interviews": [interview_out(i) for i in a.interviews],
        "assessments": [_assessment_out(x) for x in assessments],
        "allowed_next": allowed_next(a.status),
        "order": ORDER, "terminal": sorted(TERMINAL),
        "can_work": "work" in perms, "can_correct": actor.is_manager,
    }


def _email_ref(m: EmailMessage | None) -> dict[str, Any] | None:
    if m is None:
        return None
    return {"id": m.id, "subject": m.subject, "from": m.from_address, "received_at": iso(m.received_at),
            "provider": m.provider, "purged": m.purged_at is not None}


def _assessment_out(x: Assessment) -> dict[str, Any]:
    return {"id": x.id, "kind": x.kind, "platform": x.platform, "link": x.link, "received_at": iso(x.received_at),
            "deadline_at": iso(x.deadline_at), "status": x.status, "notes": x.notes}


class EventIn(BaseModel):
    kind: Literal["status", "note", "recruiter_contact", "follow_up_sent"]
    status: str | None = None
    occurred_at: datetime | None = None
    note: str | None = Field(None, max_length=500)
    submission: dict[str, Any] | None = None


@router.post("/applications/{application_id}/events", status_code=201)
def add_event(application_id: int, body: EventIn, actor: CurrentActor, db: DB) -> dict[str, Any]:
    """A manual application event. Status changes only move forward; older dates never revert newer status."""
    a = _app(db, actor, application_id, "work")
    when = as_utc(body.occurred_at) or utcnow()
    if when > utcnow() + timedelta(minutes=5):
        raise HTTPException(422, "The event time cannot be in the future")
    try:
        if body.kind == "status":
            if not body.status:
                raise HTTPException(422, "Choose the new status")
            sub = Submission(**body.submission) if body.submission else None
            effective = as_utc(a.status_effective_at)
            if effective and when < effective and body.status in TERMINAL:
                raise HTTPException(409, "This outcome is dated before the current status. A manager can make a "
                                         "correction if it still applies.")
            change_status(db, a, body.status, body.note, actor_id=actor.user.id, submission=sub,
                          policy=policy(actor.org), occurred_at=when)
        else:
            record_event(db, a, body.kind, note=body.note, actor_id=actor.user.id, occurred_at=when)
    except ApplicationError as exc:
        raise HTTPException(422, str(exc)) from exc
    except TypeError as exc:
        raise HTTPException(422, "Invalid submission details") from exc
    db.commit()
    return timeline(application_id, actor, db)


class CorrectionIn(BaseModel):
    status: str
    reason: str = Field(min_length=5, max_length=500)
    submission: dict[str, Any] | None = None


@router.post("/applications/{application_id}/correct")
def correct(application_id: int, body: CorrectionIn, actor: ManagerActor, db: DB) -> dict[str, Any]:
    """Authorized manual correction (any direction), with a reason, in the timeline, history and audit log."""
    a = _app(db, actor, application_id, "manage")
    before = a.status
    try:
        correct_status(db, a, body.status, body.reason, actor_id=actor.user.id,
                       submission=Submission(**body.submission) if body.submission else None)
    except (ApplicationError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    audit(db, actor, "application", "status_corrected", "application", a.id, before=before, after=a.status,
          reason=body.reason)
    db.commit()
    return timeline(application_id, actor, db)


class InterviewIn(BaseModel):
    stage: Literal["screening", "technical", "final", "other"] = "other"
    status: Literal["requested", "scheduled", "rescheduled", "completed", "cancelled"] = "scheduled"
    scheduled_at: datetime | None = None
    timezone: str | None = Field(None, max_length=60)
    duration_minutes: int | None = Field(None, ge=5, le=600)
    location: str | None = Field(None, max_length=500)
    meeting_link: str | None = Field(None, max_length=1000)
    notes: str | None = Field(None, max_length=2000)


_STAGE_STATUS = {"screening": "screening_requested", "technical": "technical_interview",
                 "final": "final_interview", "other": "interview_scheduled"}


@router.post("/applications/{application_id}/interviews", status_code=201)
def add_interview(application_id: int, body: InterviewIn, actor: CurrentActor, db: DB) -> dict[str, Any]:
    a = _app(db, actor, application_id, "work")
    if a.submission is None:
        raise HTTPException(422, "Record the submission before adding interviews")
    prior = [i for i in a.interviews if i.stage == body.stage]
    iv = Interview(application_id=a.id, organization_id=a.organization_id, candidate_id=a.candidate_id,
                   stage=body.stage, round=len(prior) + 1, status=body.status,
                   kind=f"{body.stage} interview", scheduled_at=as_utc(body.scheduled_at), timezone=body.timezone,
                   duration_minutes=body.duration_minutes, location=body.location, meeting_link=body.meeting_link,
                   notes=body.notes, history=[], created_at=utcnow(), updated_at=utcnow())
    db.add(iv)
    a.interviews.append(iv)
    db.flush()
    target = _STAGE_STATUS[body.stage]
    try:
        if a.status not in TERMINAL and ORDER.index(target) > ORDER.index(a.status if a.status in ORDER else "draft"):
            change_status(db, a, target, f"{body.stage.title()} interview added", actor_id=actor.user.id,
                          policy=policy(actor.org), event_type="interview_added")
        else:
            record_event(db, a, "interview_added", note=f"{body.stage.title()} interview round {iv.round}",
                         actor_id=actor.user.id)
    except ApplicationError as exc:
        raise HTTPException(422, str(exc)) from exc
    iv.source_event_id = a.events[-1].id if a.events else None
    db.commit()
    return timeline(application_id, actor, db)


class InterviewPatch(BaseModel):
    status: Literal["requested", "scheduled", "rescheduled", "completed", "cancelled"] | None = None
    scheduled_at: datetime | None = None
    timezone: str | None = Field(None, max_length=60)
    meeting_link: str | None = Field(None, max_length=1000)
    notes: str | None = Field(None, max_length=2000)


@router.patch("/interviews/{interview_id}")
def update_interview(interview_id: int, body: InterviewPatch, actor: CurrentActor, db: DB) -> dict[str, Any]:
    iv = db.get(Interview, interview_id)
    if iv is None:
        raise HTTPException(404, "Interview not found")
    a = _app(db, actor, iv.application_id, "work")
    entry: dict[str, Any] = {"at": utcnow().isoformat(), "by": actor.user.id}
    if body.scheduled_at is not None and as_utc(body.scheduled_at) != as_utc(iv.scheduled_at):
        entry.update({"change": "rescheduled", "from": iso(iv.scheduled_at), "to": iso(as_utc(body.scheduled_at))})
        iv.scheduled_at = as_utc(body.scheduled_at)
        iv.status = body.status or ("rescheduled" if iv.status in ("scheduled", "rescheduled") else "scheduled")
    if body.status:
        entry.setdefault("change", body.status)
        iv.status = body.status
    for k in ("timezone", "meeting_link", "notes"):
        if getattr(body, k) is not None:
            setattr(iv, k, getattr(body, k))
    iv.history = [*(iv.history or []), entry]
    iv.updated_at = utcnow()
    record_event(db, a, f"interview_{entry.get('change', 'updated')}",
                 note=f"{iv.stage.title()} interview round {iv.round}: {entry.get('change', 'updated')}",
                 actor_id=actor.user.id, details={"interview_id": iv.id})
    db.commit()
    return interview_out(iv)


class AssessmentPatch(BaseModel):
    status: Literal["pending", "submitted", "completed", "expired", "cancelled"] | None = None
    deadline_at: datetime | None = None
    notes: str | None = Field(None, max_length=2000)


@router.patch("/assessments/{assessment_id}")
def update_assessment(assessment_id: int, body: AssessmentPatch, actor: CurrentActor, db: DB) -> dict[str, Any]:
    x = db.get(Assessment, assessment_id)
    if x is None:
        raise HTTPException(404, "Assessment not found")
    a = _app(db, actor, x.application_id, "work")
    if body.status:
        x.status = body.status
    if body.deadline_at:
        x.deadline_at = as_utc(body.deadline_at)
    if body.notes is not None:
        x.notes = body.notes
    x.updated_at = utcnow()
    record_event(db, a, "assessment_updated", note=f"Assessment {x.status}", actor_id=actor.user.id,
                 details={"assessment_id": x.id})
    db.commit()
    return _assessment_out(x)


# --- Manual email entry ---------------------------------------------------------------------------

class EmailIn(BaseModel):
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=20_000)
    from_address: str = Field(min_length=3, max_length=320)
    from_name: str = Field("", max_length=200)
    received_at: datetime | None = None
    application_id: int | None = None


@router.post("/candidates/{candidate_id}/emails", status_code=201)
def add_email(candidate_id: int, body: EmailIn, actor: CurrentActor, db: DB) -> dict[str, Any]:
    """Add a recruitment email by hand (forwarded or pasted). It goes through the same pipeline as synced mail."""
    c = require_candidate(db, actor, candidate_id, "view")
    perms = candidate_permissions(db, actor, c)
    if not ({"work", "edit"} & perms):
        raise HTTPException(403, "Your role does not allow this action")
    if body.application_id is not None:
        _app(db, actor, body.application_id, "view")
    try:
        msg, created = pipeline.ingest_manual(db, c, subject=body.subject, body=body.body,
                                              from_address=body.from_address, from_name=body.from_name,
                                              received_at=body.received_at, added_by=actor.user.id,
                                              application_id=body.application_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    result: dict[str, Any] = {"duplicate": not created}
    if created:
        result.update(pipeline.process_message(db, msg))
        from app.models import EventQueueItem
        from app.tracking import queue

        item = db.scalar(select(EventQueueItem).where(EventQueueItem.idempotency_key == f"msg:{msg.id}"))
        if item is not None:
            item.status, item.processed_at, item.result = "done", utcnow(), {"inline": True}
        _ = queue
        db.commit()
    return {"email_message_id": msg.id, **result}


# --- Review queue ---------------------------------------------------------------------------------

def _review_out(db: DB, r: EventReviewItem, labels: dict[int, str]) -> dict[str, Any]:
    m = db.get(EmailMessage, r.email_message_id) if r.email_message_id else None
    matches = db.scalars(select(ApplicationEventMatch).where(ApplicationEventMatch.email_message_id == r.email_message_id)
                         .order_by(ApplicationEventMatch.score.desc())).all() if m else []
    apps = {a.id: a for a in db.scalars(select(Application).where(Application.candidate_id == r.candidate_id))}
    return {"id": r.id, "kind": r.kind, "reason": r.reason, "status": r.status, "resolution": r.resolution,
            "candidate_id": r.candidate_id, "candidate": labels.get(r.candidate_id),
            "application_id": r.application_id, "proposal": r.proposal, "created_at": iso(r.created_at),
            "email": None if m is None else {
                "id": m.id, "subject": m.subject, "from": m.from_address, "from_name": m.from_name,
                "received_at": iso(m.received_at), "excerpt": (m.body_excerpt or m.snippet or "")[:1500],
                "event_type": m.event_type, "confidence": m.confidence, "classifier": m.classifier,
                "classification": m.classification, "provider": m.provider},
            "options": [{"application_id": a.id, "label": f"{a.job_title} at {a.company_name}", "status": a.status,
                         "score": next((x.score for x in matches if x.application_id == a.id), None)}
                        for a in sorted(apps.values(), key=lambda a: -(next(
                            (x.score for x in matches if x.application_id == a.id), 0.0)))][:25]}


@router.get("/reviews")
def reviews(actor: CurrentActor, db: DB, status: Literal["open", "resolved", "dismissed"] = "open",
            candidate_id: int | None = None) -> list[dict[str, Any]]:
    cand = select(Candidate.id).where(visible_candidates(actor))
    q = select(EventReviewItem).where(EventReviewItem.organization_id == actor.org_id,
                                      EventReviewItem.status == status, EventReviewItem.candidate_id.in_(cand))
    if candidate_id:
        q = q.where(EventReviewItem.candidate_id == candidate_id)
    labels = dict(db.execute(select(Candidate.id, Candidate.label)).all())
    return [_review_out(db, r, labels) for r in db.scalars(q.order_by(EventReviewItem.id.desc()).limit(200))]


class ResolveIn(BaseModel):
    action: Literal["link", "create_external", "confirm_submission", "dismiss", "unrelated", "reassign_candidate"]
    application_id: int | None = None
    event_type: str | None = None
    candidate_id: int | None = None
    company_name: str | None = Field(None, max_length=200)
    job_title: str | None = Field(None, max_length=300)
    confirmed: bool = False  # creating an application from an email needs an explicit confirmation
    submission: dict[str, Any] | None = None


@router.post("/reviews/{review_id}/resolve")
def resolve_review(review_id: int, body: ResolveIn, actor: CurrentActor, db: DB) -> dict[str, Any]:
    item = db.get(EventReviewItem, review_id)
    if item is None or item.organization_id != actor.org_id:
        raise HTTPException(404, "Review item not found")
    c = require_candidate(db, actor, item.candidate_id, "view")
    if "work" not in candidate_permissions(db, actor, c) and not actor.is_manager:
        raise HTTPException(403, "Your role does not allow this action")
    if body.action == "create_external" and not body.confirmed:
        raise HTTPException(422, "Confirm that this application was really submitted before recording it")
    from app.tracking.classify import EVENT_TYPES

    if body.event_type and body.event_type not in EVENT_TYPES:
        raise HTTPException(422, "Unknown event type")
    try:
        result = resolve(db, item, action=body.action, user_id=actor.user.id, is_manager=actor.is_manager,
                         application_id=body.application_id, event_type=body.event_type,
                         submission=Submission(**body.submission) if body.submission else None,
                         candidate_id=body.candidate_id, company_name=body.company_name, job_title=body.job_title)
    except (ReviewError, TypeError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    audit(db, actor, "email_event", f"review_{body.action}", "review_item", item.id,
          application_id=result.get("application_id"), reassigned_to=result.get("reassigned_to"))
    db.commit()
    if body.action == "reassign_candidate":
        pipeline.run(db, limit=5, seconds=5)
    return {"ok": True, **result}


# --- Action center --------------------------------------------------------------------------------

def _task_out(t: FollowUpTask, labels: dict[int, str], who: dict[int, str]) -> dict[str, Any]:
    return {"id": t.id, "kind": t.kind, "kind_label": tasks.TASK_KINDS.get(t.kind, t.kind), "title": t.title,
            "details": t.details, "due_at": iso(t.due_at), "priority": t.priority, "owner_id": t.owner_id,
            "owner": who.get(t.owner_id) if t.owner_id else None, "status": t.status,
            "candidate_id": t.candidate_id, "candidate": labels.get(t.candidate_id or -1),
            "application_id": t.application_id, "source_type": t.source_type, "source_id": t.source_id,
            "draft": t.draft, "created_at": iso(t.created_at), "completed_at": iso(t.completed_at)}


@router.get("/tasks")
def list_tasks(actor: CurrentActor, db: DB, scope: Literal["mine", "all"] = "all",
               status: Literal["open", "done", "dismissed"] = "open", candidate_id: int | None = None,
               kind: str | None = None) -> list[dict[str, Any]]:
    cand = select(Candidate.id).where(visible_candidates(actor))
    q = select(FollowUpTask).where(FollowUpTask.organization_id == actor.org_id, FollowUpTask.status == status,
                                   or_(FollowUpTask.candidate_id.in_(cand), FollowUpTask.owner_id == actor.user.id))
    if scope == "mine":
        q = q.where(FollowUpTask.owner_id == actor.user.id)
    if candidate_id:
        q = q.where(FollowUpTask.candidate_id == candidate_id)
    if kind:
        q = q.where(FollowUpTask.kind == kind)
    labels = dict(db.execute(select(Candidate.id, Candidate.label)).all())
    who = metrics.names(db)
    order = (FollowUpTask.due_at.asc().nullslast(), FollowUpTask.id) if status == "open" else (
        FollowUpTask.completed_at.desc(),)
    return [_task_out(t, labels, who) for t in db.scalars(q.order_by(*order).limit(300))]


class TaskPatch(BaseModel):
    status: Literal["open", "done", "dismissed"] | None = None
    owner_id: int | None = None
    due_at: datetime | None = None
    priority: Literal["high", "normal", "low"] | None = None


@router.patch("/tasks/{task_id}")
def update_task(task_id: int, body: TaskPatch, actor: CurrentActor, db: DB) -> dict[str, Any]:
    t = db.get(FollowUpTask, task_id)
    if t is None or t.organization_id != actor.org_id:
        raise HTTPException(404, "Task not found")
    if t.candidate_id is not None:
        require_candidate(db, actor, t.candidate_id, "view")
    if not actor.is_manager and t.owner_id not in (None, actor.user.id):
        raise HTTPException(403, "Only the owner or a manager can change this task")
    if body.owner_id is not None and not actor.is_manager and body.owner_id != actor.user.id:
        raise HTTPException(403, "Only managers can assign tasks to someone else")
    if body.status:
        t.status = body.status
        t.completed_at = utcnow() if body.status != "open" else None
        t.completed_by_id = actor.user.id if body.status != "open" else None
    if body.owner_id is not None:
        t.owner_id = body.owner_id
    if body.due_at is not None:
        t.due_at = as_utc(body.due_at)
    if body.priority:
        t.priority = body.priority
    t.updated_at = utcnow()
    db.commit()
    labels = dict(db.execute(select(Candidate.id, Candidate.label)).all())
    return _task_out(t, labels, metrics.names(db))


@router.post("/tasks/sweep")
def run_sweep(actor: ManagerActor, db: DB) -> dict[str, int]:
    out = tasks.sweep(db)
    db.commit()
    return out
