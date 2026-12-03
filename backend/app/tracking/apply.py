"""Turn a classified, matched email event into timeline entries, interview/assessment updates and (when it is
safe) a status change.

Safety rules:
- Confidence below AUTO_APPLY never changes a status; it becomes a review item.
- An employer-side event for an application that was never recorded as submitted becomes a review item: a
  person confirms the submission (who, when, how) before it counts.
- Status only moves forward. An event older than the current status, or one that would move the status
  backwards, is recorded in the timeline as superseded and changes nothing. A closing event (rejection) that
  is older than the current status goes to review instead of overriding newer progress.
- Each email produces at most one timeline event (idempotency key `email:<message id>`).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.applications.service import ApplicationError, change_status, event_exists, record_event
from app.applications.states import EMPLOYER_SIDE, LABELS, PRE_SUBMISSION, RANK, TERMINAL
from app.core.timeutil import as_utc, utcnow
from app.models import Application, ApplicationEvent, Assessment, EmailMessage, EventReviewItem, Interview
from app.tracking.classify import EmailClassification

AUTO_APPLY = 0.7

EVENT_LABELS = {
    "APPLICATION_CONFIRMATION": "Confirmation received", "RECRUITER_RESPONSE": "Recruiter response",
    "SCREENING_REQUEST": "Screening requested", "INTERVIEW_INVITATION": "Interview invitation",
    "INTERVIEW_CONFIRMATION": "Interview confirmed", "ASSESSMENT_REQUEST": "Assessment received",
    "INTERVIEW_RESCHEDULE": "Interview rescheduled", "INTERVIEW_CANCELLATION": "Interview cancelled",
    "FINAL_INTERVIEW": "Final interview", "OFFER": "Offer received", "REJECTION": "Rejection received",
    "FOLLOW_UP": "Follow-up", "UNRELATED": "Unrelated", "UNKNOWN": "Unclassified email",
}


def target_status(cls: EmailClassification) -> str | None:
    """The overall status an event implies (None: timeline-only, e.g. reschedule, cancellation, follow-up)."""
    e, stage = cls.event_type, cls.interview_stage
    if e == "APPLICATION_CONFIRMATION":
        return "confirmed"
    if e == "RECRUITER_RESPONSE":
        return "recruiter_response"
    if e == "SCREENING_REQUEST":
        return "screening_requested"
    if e in ("INTERVIEW_INVITATION", "INTERVIEW_CONFIRMATION"):
        if stage == "screening":
            return "screening_requested"
        if stage == "final":
            return "final_interview"
        if stage == "technical":
            return "technical_interview"
        return "interview_scheduled"
    if e == "ASSESSMENT_REQUEST":
        return "technical_assessment"
    if e == "FINAL_INTERVIEW":
        return "final_interview"
    if e == "OFFER":
        return "offer_received"
    if e == "REJECTION":
        return "rejected"
    return None


def _dt(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        return as_utc(datetime.fromisoformat(v.replace("Z", "+00:00")))
    except ValueError:
        return None


def open_review(session: Session, *, msg: EmailMessage | None, candidate_id: int, organization_id: int | None,
                kind: str, reason: str, proposal: dict[str, Any], application_id: int | None = None,
                key: str | None = None) -> EventReviewItem:
    dedupe = key or f"email:{msg.id if msg else 'none'}:{kind}"
    existing = session.scalar(select(EventReviewItem).where(EventReviewItem.dedupe_key == dedupe))
    if existing is not None:
        return existing
    item = EventReviewItem(organization_id=organization_id, candidate_id=candidate_id,
                           email_message_id=msg.id if msg else None, application_id=application_id, kind=kind,
                           reason=reason[:500], proposal=proposal, dedupe_key=dedupe, created_at=utcnow())
    try:
        with session.begin_nested():
            session.add(item)
            session.flush()
    except IntegrityError:
        found = session.scalar(select(EventReviewItem).where(EventReviewItem.dedupe_key == dedupe))
        assert found is not None
        return found
    if msg is not None:
        msg.status = "pending_review"
    from app.tracking import tasks

    tasks.for_review_item(session, item)
    return item


def _stage(cls: EmailClassification) -> str:
    if cls.event_type == "FINAL_INTERVIEW":
        return "final"
    return cls.interview_stage or ("screening" if cls.event_type == "SCREENING_REQUEST" else "other")


def _update_interviews(session: Session, app: Application, cls: EmailClassification, ev: ApplicationEvent,
                       when_received: datetime) -> Interview | None:
    """Interview rounds are tracked separately from the overall status."""
    e = cls.event_type
    if e not in ("SCREENING_REQUEST", "INTERVIEW_INVITATION", "INTERVIEW_CONFIRMATION", "FINAL_INTERVIEW",
                 "INTERVIEW_RESCHEDULE", "INTERVIEW_CANCELLATION"):
        return None
    stage = _stage(cls)
    at = _dt(cls.interview_datetime)
    open_rounds = [i for i in app.interviews if i.status in ("requested", "scheduled", "rescheduled")]
    same_stage = [i for i in open_rounds if i.stage == stage] or (open_rounds if stage == "other" else [])
    target = same_stage[-1] if same_stage else None
    if e in ("INTERVIEW_RESCHEDULE", "INTERVIEW_CANCELLATION"):
        target = target or (open_rounds[-1] if open_rounds else None)
        if target is None:
            return None  # nothing known to reschedule; the timeline entry is enough
        entry = {"at": when_received.isoformat(), "event_id": ev.id, "from": target.scheduled_at.isoformat()
                 if target.scheduled_at else None}
        if e == "INTERVIEW_CANCELLATION":
            target.status = "cancelled"
            entry["change"] = "cancelled"
        else:
            if at is not None:
                target.scheduled_at = at
                target.timezone = cls.interview_timezone or target.timezone
            target.status = "rescheduled" if at is not None else "requested"
            entry.update({"change": "rescheduled", "to": at.isoformat() if at else None})
        target.history = [*(target.history or []), entry]
        target.updated_at = utcnow()
        return target
    if target is None:
        prior = [i for i in app.interviews if i.stage == stage]
        target = Interview(application_id=app.id, organization_id=app.organization_id, candidate_id=app.candidate_id,
                           stage=stage, round=len(prior) + 1, kind=f"{stage} interview" if stage != "other" else "interview",
                           status="requested", history=[], source_event_id=ev.id, created_at=utcnow())
        session.add(target)
        app.interviews.append(target)
    if at is not None:
        target.scheduled_at = at
        target.timezone = cls.interview_timezone
        target.status = "scheduled"
    target.meeting_link = cls.meeting_link or target.meeting_link
    if cls.recruiter.name or cls.recruiter.email:
        target.contact = cls.recruiter.model_dump()
    target.history = [*(target.history or []), {"at": when_received.isoformat(), "event_id": ev.id,
                                                "change": e.lower(), "to": at.isoformat() if at else None}]
    target.updated_at = utcnow()
    return target


def _update_assessment(session: Session, app: Application, cls: EmailClassification, ev: ApplicationEvent,
                       received: datetime) -> Assessment | None:
    if cls.event_type != "ASSESSMENT_REQUEST":
        return None
    a = Assessment(application_id=app.id, organization_id=app.organization_id, candidate_id=app.candidate_id,
                   kind="assessment", platform=cls.assessment_platform, received_at=received,
                   deadline_at=_dt(cls.assessment_deadline), status="pending", source_event_id=ev.id)
    session.add(a)
    session.flush()
    return a


def _next_action(app: Application, cls: EmailClassification, received: datetime) -> None:
    if cls.requested_actions:
        app.next_action = cls.requested_actions[0][:300]
        deadline = _dt(cls.assessment_deadline)
        app.next_action_due_at = deadline or received + timedelta(days=1)
    elif cls.event_type in ("REJECTION",):
        app.next_action, app.next_action_due_at = None, None
    elif cls.event_type == "OFFER":
        app.next_action, app.next_action_due_at = "Review the offer", received + timedelta(days=2)


def apply_event(session: Session, msg: EmailMessage, cls: EmailClassification, app: Application, *,
                actor_id: int | None = None, reviewed: bool = False, match_score: float | None = None,
                ) -> dict[str, Any]:
    """Record the email event on the application and, when safe, move its status. Returns what happened."""
    key = f"email:{msg.id}"
    if event_exists(session, key):
        return {"effect": "duplicate"}
    if app.candidate_id != msg.candidate_id:
        raise ValueError("An email event can only be applied to the mailbox owner's applications")
    received = as_utc(msg.received_at) or utcnow()
    target = target_status(cls)
    label = EVENT_LABELS.get(cls.event_type, cls.event_type)
    evidence: list[dict[str, Any]] = [{"kind": "email", "email_message_id": msg.id, "subject": (msg.subject or "")[:200],
                 "from": msg.from_address, "received_at": received.isoformat()},
                *[{"kind": "quote", "field": e.field, "quote": e.quote} for e in cls.evidence[:4]]]
    confidence = round(min(cls.confidence, match_score if match_score is not None else 1.0), 3)
    msg.application_id = app.id
    source = "email" if not reviewed else "email_review"
    base = {"event_type": cls.event_type, "stage": cls.interview_stage, "requested_actions": cls.requested_actions,
            "classifier": msg.classifier, "match_score": match_score}
    proposal = {"event_type": cls.event_type, "target_status": target, "label": label}

    def timeline(effect: str, note: str) -> ApplicationEvent:
        ev = record_event(session, app, cls.event_type.lower(), note=note, actor_id=actor_id, source=source,
                          occurred_at=received, confidence=confidence, evidence=evidence, email_message_id=msg.id,
                          idempotency_key=key, details=base, effect=effect)
        assert ev is not None
        return ev

    if not reviewed and confidence < AUTO_APPLY and target is not None:
        open_review(session, msg=msg, candidate_id=app.candidate_id, organization_id=app.organization_id,
                    kind="low_confidence", application_id=app.id, proposal=proposal,
                    reason=f"{label} detected with {round(confidence * 100)}% confidence; confirm before the "
                           "status changes")
        return {"effect": "pending_review", "reason": "low_confidence"}
    if target in EMPLOYER_SIDE and app.status in PRE_SUBMISSION:
        open_review(session, msg=msg, candidate_id=app.candidate_id, organization_id=app.organization_id,
                    kind="conflict", application_id=app.id, proposal={**proposal, "needs_submission": True},
                    reason=f"{label} for an application not recorded as submitted. Confirm the submission (who, "
                           "when, how) first.")
        return {"effect": "pending_review", "reason": "not_submitted"}
    effective = as_utc(app.status_effective_at)
    older = effective is not None and received < effective
    effect, note = "recorded", label
    if target is not None and target != app.status:
        if app.status in TERMINAL:
            effect, note = "superseded", f"{label} (application already {LABELS[app.status].lower()})"
        elif target in TERMINAL:
            if older and not reviewed:
                open_review(session, msg=msg, candidate_id=app.candidate_id, organization_id=app.organization_id,
                            kind="conflict", application_id=app.id, proposal=proposal,
                            reason=f"{label} dated before the current status ({LABELS[app.status]}); confirm it "
                                   "still applies")
                return {"effect": "pending_review", "reason": "older_terminal"}
            effect = "applied"
        elif RANK[target] > RANK[app.status]:
            effect = "applied"
        else:
            effect, note = "superseded", f"{label} (status already {LABELS[app.status].lower()})"
    if effect == "applied":
        assert target is not None
        before = app.status
        try:
            change_status(session, app, target, label, actor_id=actor_id, source=source, occurred_at=received,
                          confidence=confidence, evidence=evidence, email_message_id=msg.id, idempotency_key=key,
                          event_type=cls.event_type.lower(), via_review=True)
        except ApplicationError as exc:
            open_review(session, msg=msg, candidate_id=app.candidate_id, organization_id=app.organization_id,
                        kind="conflict", application_id=app.id, proposal=proposal, reason=str(exc)[:500])
            return {"effect": "pending_review", "reason": "transition"}
        ev = session.scalar(select(ApplicationEvent).where(ApplicationEvent.idempotency_key == key))
        assert ev is not None
        ev.details = base
        result: dict[str, Any] = {"effect": "applied", "from": before, "to": app.status}
    else:
        ev = timeline(effect, note)
        result = {"effect": effect}
    if cls.event_type == "APPLICATION_CONFIRMATION":
        app.confirmation_evidence = [*(app.confirmation_evidence or []),
                                     {"kind": "email", "ref": msg.id, "at": received.isoformat(),
                                      "subject": (msg.subject or "")[:200]}]
    if cls.application_reference and not app.requisition_id:
        app.requisition_id = cls.application_reference[:200]
    if msg.from_domain and not app.employer_domain:
        from app.tracking.classify import FREE_MAIL, is_ats_domain
        if not is_ats_domain(msg.from_domain) and msg.from_domain not in FREE_MAIL:
            app.employer_domain = msg.from_domain
    if effect != "superseded":
        _update_interviews(session, app, cls, ev, received)
        _update_assessment(session, app, cls, ev, received)
        _next_action(app, cls, received)
    msg.status = "matched"
    from app.tracking import tasks

    tasks.for_email_event(session, app, msg, cls, ev)
    return result
