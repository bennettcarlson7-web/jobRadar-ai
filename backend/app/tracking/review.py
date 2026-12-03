"""Resolving review-queue items: a person decides what an uncertain email event means."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.applications.service import ApplicationError, Submission, change_status, create_application
from app.applications.states import PRE_SUBMISSION
from app.core.timeutil import as_utc, utcnow
from app.models import Application, Candidate, EmailMessage, EventReviewItem
from app.tracking import queue
from app.tracking.apply import apply_event
from app.tracking.pipeline import confirm_match, reclassified

ACTIONS = ("link", "create_external", "confirm_submission", "dismiss", "unrelated", "reassign_candidate")


class ReviewError(ValueError):
    pass


def resolve(session: Session, item: EventReviewItem, *, action: str, user_id: int, is_manager: bool,
            application_id: int | None = None, event_type: str | None = None,
            submission: Submission | None = None, candidate_id: int | None = None,
            company_name: str | None = None, job_title: str | None = None) -> dict[str, Any]:
    if item.status != "open":
        raise ReviewError("This item was already resolved")
    if action not in ACTIONS:
        raise ReviewError("Unknown action")
    msg = session.get(EmailMessage, item.email_message_id) if item.email_message_id else None
    result: dict[str, Any] = {}
    if action in ("dismiss", "unrelated"):
        if msg is not None and action == "unrelated":
            msg.status, msg.relevance, msg.body_excerpt = "ignored", "unrelated", None
    elif action == "reassign_candidate":
        # Moving an email to another candidate is never automatic; only a manager may do it, and it is audited
        # by the caller. The message is then processed again for that candidate only.
        if not is_manager:
            raise ReviewError("Only a manager can move an email to a different candidate")
        if msg is None or candidate_id is None:
            raise ReviewError("Choose the candidate")
        target = session.get(Candidate, candidate_id)
        if target is None or target.organization_id != item.organization_id:
            raise ReviewError("Candidate not found")
        if msg.connection_id is not None:
            raise ReviewError("Emails from a candidate's own mailbox stay with that candidate")
        msg.candidate_id, msg.status, msg.application_id = target.id, "new", None
        queue.enqueue(session, "process_message", f"msg:{msg.id}:reassigned:{target.id}",
                      {"email_message_id": msg.id}, candidate_id=target.id, organization_id=target.organization_id)
        result["reassigned_to"] = target.id
    else:
        if msg is None:
            raise ReviewError("This item has no email to apply")
        cls = reclassified(msg, event_type)
        if action == "create_external":
            c = session.get(Candidate, item.candidate_id)
            assert c is not None
            company = (company_name or cls.employer_name or msg.from_domain or "").strip()
            title = (job_title or cls.job_title or "").strip()
            if not company or not title:
                raise ReviewError("Enter the employer and job title")
            received: datetime = as_utc(msg.received_at) or utcnow()
            try:
                app = create_application(session, c, None, status="preparing", company_name=company,
                                         job_title=title, actor_id=user_id, source="email_review",
                                         requisition_id=cls.application_reference,
                                         employer_domain=msg.from_domain)
                change_status(session, app, "submitted", "Recorded from a confirmation email", actor_id=user_id,
                              source="email_review", policy=None, via_review=True,
                              submission=submission or Submission(method="other", reference=cls.application_reference,
                                                                  note="Confirmed by employer email",
                                                                  submitted_at=received))
            except ApplicationError as exc:
                raise ReviewError(str(exc)) from exc
        else:
            target_id = application_id or item.application_id
            app = session.get(Application, target_id) if target_id else None  # type: ignore[assignment]
            if app is None or app.candidate_id != msg.candidate_id:
                raise ReviewError("Choose one of this candidate's applications")
            if action == "confirm_submission" or (app.status in PRE_SUBMISSION and submission is not None):
                if submission is None:
                    raise ReviewError("Enter how and when the application was submitted")
                try:
                    change_status(session, app, "submitted", "Submission confirmed during email review",
                                  actor_id=user_id, source="email_review", submission=submission, via_review=True)
                except ApplicationError as exc:
                    raise ReviewError(str(exc)) from exc
        confirm_match(session, msg, app.id, user_id)
        result = apply_event(session, msg, cls, app, actor_id=user_id, reviewed=True, match_score=1.0)
        if result.get("effect") == "pending_review":
            raise ReviewError("This application is not recorded as submitted yet: use 'Confirm submission' and "
                              "enter how and when it was submitted")
        result["application_id"] = app.id
    item.status = "dismissed" if action in ("dismiss", "unrelated") else "resolved"
    item.resolution, item.resolved_by_id, item.resolved_at = action, user_id, utcnow()
    from app.models import FollowUpTask
    from app.tracking.tasks import close_tasks

    close_tasks(session, where=(FollowUpTask.kind == "unmatched_email") & (FollowUpTask.source_id == item.id),
                reason="review item resolved")
    return result
