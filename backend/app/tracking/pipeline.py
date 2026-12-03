"""The real-time processing pipeline.

    provider notification | sync request | manual email
      -> durable queue (event_queue, idempotency keys)
      -> normalize + deduplicate (email_messages unique per candidate/provider/message id)
      -> classify (rules, optional LLM; validated schema)
      -> resolve candidate (the mailbox owner, never anyone else) and application (matching.py)
      -> validate the transition (apply.py: confidence, submission, ordering)
      -> persist event + application update in one transaction
      -> dashboard update (application_events.id is the live cursor; clients poll /api/tracking/live)
      -> notifications (in-app + email outbox) and action-center tasks
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import sha256_hex
from app.core.timeutil import as_utc, utcnow
from app.models import (
    Application,
    ApplicationEventMatch,
    Candidate,
    CandidateEmailConnection,
    EmailMessage,
    EventQueueItem,
    EventReviewItem,
)
from app.tracking import queue
from app.tracking.apply import apply_event, open_review
from app.tracking.classify import EmailClassification, MessageView, classify
from app.tracking.matching import match


def _view(msg: EmailMessage) -> MessageView:
    return MessageView(subject=msg.subject or "", from_address=msg.from_address or "", from_name=msg.from_name or "",
                       body=msg.body_excerpt or msg.snippet or "", received_at=as_utc(msg.received_at),
                       message_ref=f"{msg.provider}:{msg.provider_message_id}")


def _notify_review(session: Session, item: EventReviewItem) -> None:
    from app.team.notify import members, notify_user

    c = session.get(Candidate, item.candidate_id)
    who = c.label if c else "a candidate"
    for uid in members(session, item.organization_id, "manager"):
        notify_user(session, user_id=uid, org_id=item.organization_id, kind="email_review_needed",
                    title=f"Email event needs a decision ({who})", body=item.reason[:300],
                    link=f"/actions?review={item.id}", entity=("review", item.id),
                    dedupe_key=f"review-item:{item.id}:{uid}")


def process_message(session: Session, msg: EmailMessage, *, use_ai: bool | None = None) -> dict[str, Any]:
    if msg.status not in ("new", "failed"):
        return {"skipped": msg.status}
    c = session.get(Candidate, msg.candidate_id)
    if c is None:
        return {"skipped": "no candidate"}
    if msg.connection_id:
        conn = session.get(CandidateEmailConnection, msg.connection_id)
        if conn is None or conn.status == "revoked":
            msg.status = "ignored"
            return {"skipped": "mailbox revoked"}
    names = set(session.scalars(select(Application.company_name).where(Application.candidate_id == c.id)))
    if use_ai is None:
        use_ai = get_settings().llm_provider != "none"
    cls, classifier = classify(session, _view(msg), use_ai=use_ai, known_employers=names)
    msg.classification, msg.classifier = cls.model_dump(), classifier
    msg.event_type, msg.confidence = cls.event_type, cls.confidence
    if cls.event_type == "UNRELATED" and cls.confidence >= 0.6:
        msg.status, msg.relevance = "ignored", "unrelated"
        msg.body_excerpt = None  # minimization: unrelated content is not kept
        return {"event_type": cls.event_type, "result": "ignored"}
    if msg.application_id is not None and msg.provider == "manual":
        # A team member attached this email to a specific application when adding it.
        linked = session.get(Application, msg.application_id)
        if linked is not None and linked.candidate_id == msg.candidate_id:
            confirm_match(session, msg, linked.id, msg.added_by_id)
            outcome = apply_event(session, msg, cls, linked, actor_id=msg.added_by_id, match_score=1.0)
            if outcome.get("effect") == "pending_review":
                _notify_open_reviews(session, msg)
            return {"event_type": cls.event_type, "application_id": linked.id, **outcome}
    text = f"{msg.subject or ''}\n{msg.body_excerpt or msg.snippet or ''}"
    result = match(session, msg, cls, text)
    for s in result.ranked:
        session.add(ApplicationEventMatch(email_message_id=msg.id, candidate_id=msg.candidate_id,
                                          application_id=s.application_id, method=s.method, score=s.score,
                                          signals=s.signals, created_at=utcnow(),
                                          decision="auto_linked" if (result.decision == "auto_linked"
                                                                     and s is result.best) else "candidate"))
    session.flush()
    if result.decision == "auto_linked" and result.best is not None:
        app = session.get(Application, result.best.application_id)
        assert app is not None
        outcome = apply_event(session, msg, cls, app, match_score=result.best.score)
        if outcome.get("effect") == "pending_review":
            _notify_open_reviews(session, msg)
        return {"event_type": cls.event_type, "application_id": app.id, **outcome}
    proposal = {"event_type": cls.event_type, "employer": cls.employer_name, "job_title": cls.job_title,
                "reference": cls.application_reference,
                "candidates": [{"application_id": s.application_id, "score": s.score, "method": s.method}
                               for s in result.ranked]}
    if result.decision == "ambiguous":
        item = open_review(session, msg=msg, candidate_id=msg.candidate_id, organization_id=msg.organization_id,
                           kind="ambiguous", proposal=proposal,
                           reason=f"{cls.event_type.replace('_', ' ').title()} could belong to "
                                  f"{len(result.ranked)} applications; choose the right one")
    elif cls.event_type == "APPLICATION_CONFIRMATION" and cls.confidence >= 0.7:
        item = open_review(session, msg=msg, candidate_id=msg.candidate_id, organization_id=msg.organization_id,
                           kind="external_confirmation", proposal=proposal,
                           reason=f"Confirmation from {cls.employer_name or msg.from_domain or 'an employer'} with "
                                  "no tracked application. Record it as an application made outside JobRadar?")
    else:
        item = open_review(session, msg=msg, candidate_id=msg.candidate_id, organization_id=msg.organization_id,
                           kind="unmatched", proposal=proposal,
                           reason=f"{cls.event_type.replace('_', ' ').title()} from "
                                  f"{cls.employer_name or msg.from_domain or 'unknown sender'} matches no application")
    _notify_review(session, item)
    return {"event_type": cls.event_type, "review_item_id": item.id, "result": result.decision}


def confirm_match(session: Session, msg: EmailMessage, application_id: int, user_id: int | None) -> None:
    """Record that a person linked this email to this application (updates a machine suggestion if present)."""
    row = session.scalar(select(ApplicationEventMatch).where(ApplicationEventMatch.email_message_id == msg.id,
                                                             ApplicationEventMatch.application_id == application_id))
    if row is None:
        row = ApplicationEventMatch(email_message_id=msg.id, candidate_id=msg.candidate_id,
                                    application_id=application_id, method="manual", score=1.0, signals={},
                                    created_at=utcnow())
        session.add(row)
    row.decision, row.decided_by_id, row.decided_at = "confirmed", user_id, utcnow()
    session.flush()


def _notify_open_reviews(session: Session, msg: EmailMessage) -> None:
    for item in session.scalars(select(EventReviewItem).where(EventReviewItem.email_message_id == msg.id,
                                                              EventReviewItem.status == "open")):
        _notify_review(session, item)


# --- Queue handlers ------------------------------------------------------------------------------

def _h_process(session: Session, item: EventQueueItem) -> dict[str, Any]:
    msg = session.get(EmailMessage, int(item.payload["email_message_id"]))
    if msg is None:
        return {"skipped": "missing"}
    return process_message(session, msg)


def _h_sync(session: Session, item: EventQueueItem) -> dict[str, Any]:
    from app.mail.sync import sync_connection

    conn = session.get(CandidateEmailConnection, int(item.payload["connection_id"]))
    if conn is None:
        return {"skipped": "missing"}
    return sync_connection(session, conn, reason=str(item.payload.get("reason", "queue")))


def _h_notification(session: Session, item: EventQueueItem) -> dict[str, Any]:
    """A push notification only says 'something changed': queue a sync for that mailbox."""
    p = item.payload
    q = select(CandidateEmailConnection).where(CandidateEmailConnection.status != "revoked")
    if p.get("subscription_id"):
        q = q.where(CandidateEmailConnection.subscription_id == p["subscription_id"])
    else:
        q = q.where(CandidateEmailConnection.provider == p.get("provider"),
                    CandidateEmailConnection.email_address == str(p.get("email", "")).lower())
    conn = session.scalar(q)
    if conn is None:
        return {"skipped": "unknown mailbox"}
    queue.enqueue(session, "sync_mailbox", f"sync:{conn.id}:push:{p.get('marker')}",
                  {"connection_id": conn.id, "reason": "push"}, candidate_id=conn.candidate_id,
                  organization_id=conn.organization_id)
    return {"connection_id": conn.id}


HANDLERS: dict[str, queue.Handler] = {"process_message": _h_process, "sync_mailbox": _h_sync, "provider_notification": _h_notification}


def run(session: Session, *, limit: int = 100, seconds: float = 20.0) -> dict[str, int]:
    """Drain due queue items within a time budget (cron tick, webhook follow-up, tests)."""
    deadline = time.monotonic() + seconds
    total = {"done": 0, "failed": 0, "dead": 0, "skipped": 0}
    for _ in range(5):  # notifications create syncs, syncs create messages: a few passes finish the chain
        out = queue.process(session, HANDLERS, limit=limit, deadline=deadline)
        for k, v in out.items():
            total[k] += v
        if not any(out.values()) or time.monotonic() > deadline:
            break
    return total


# --- Manual email entry --------------------------------------------------------------------------

def ingest_manual(session: Session, c: Candidate, *, subject: str, body: str, from_address: str,
                  from_name: str = "", received_at: datetime | None = None, added_by: int | None = None,
                  application_id: int | None = None) -> tuple[EmailMessage, bool]:
    """A recruitment email pasted/forwarded by the team (no mailbox connection). Deduplicated by content."""
    received = as_utc(received_at) or utcnow()
    digest = sha256_hex(f"{from_address.lower()}|{subject.strip()}|{body.strip()[:4000]}")
    existing = session.scalar(select(EmailMessage).where(EmailMessage.candidate_id == c.id,
                                                         EmailMessage.provider == "manual",
                                                         EmailMessage.provider_message_id == digest))
    if existing is not None:
        return existing, False
    msg = EmailMessage(organization_id=c.organization_id, candidate_id=c.id, provider="manual",
                       provider_message_id=digest, from_address=from_address.lower()[:320],
                       from_name=from_name[:200], subject=subject[:500], snippet=body[:500],
                       from_domain=from_address.rsplit("@", 1)[-1].lower()[:200] if "@" in from_address else None,
                       body_excerpt=body[:8000], received_at=received, relevance="relevant", status="new",
                       content_hash=digest, added_by_id=added_by, created_at=utcnow())
    session.add(msg)
    session.flush()
    if application_id is not None:
        app = session.get(Application, application_id)
        if app is None or app.candidate_id != c.id:
            raise ValueError("That application belongs to a different candidate")
        msg.application_id = app.id  # an explicit person-made link: thread matching will use it
    queue.enqueue(session, "process_message", f"msg:{msg.id}", {"email_message_id": msg.id},
                  candidate_id=c.id, organization_id=c.organization_id)
    return msg, True


def reclassified(msg: EmailMessage, event_type: str | None) -> EmailClassification:
    cls = EmailClassification.model_validate(msg.classification or {})
    if event_type:
        cls.event_type = event_type  # type: ignore[assignment]
    cls.confidence = 1.0  # a person confirmed it
    return cls
