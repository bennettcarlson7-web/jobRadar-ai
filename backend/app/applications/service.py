"""Application lifecycle. JobRadar never submits applications or contacts employers; it tracks them.

Status model (14 states; app/applications/states.py has the transition rules):
  draft -> ready_to_apply -> submitted -> confirmed -> recruiter_response -> screening_requested ->
  interview_scheduled -> technical_assessment -> technical_interview -> final_interview -> offer_received
  plus the closing states rejected | withdrawn | closed.
While a draft, `draft_stage` holds the team's preparation step (shortlisted | preparing | awaiting_review).

Rules enforced here (the API, the bidder workspace and the email pipeline all go through these functions):
- One application per candidate and canonical vacancy (database constraints); repeated attempts are refused
  and counted. Different candidates may apply to the same vacancy independently.
- SUBMITTED needs an explicit submission confirmation; opening the employer's page is not a submission.
- Ready/submitted need approved materials when materials are attached.
- When the organization's review policy selects an application, it cannot become ready/submitted until a
  reviewer approves it.
- Status only moves forward. Going back is a manager's correction, which needs a reason and is recorded in
  the audit log and status history. (Out-of-order email events are handled in app/tracking/apply.py.)
- Every change writes a timeline event and a status-history row with the actor or system process.
"""
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.applications.states import (
    DRAFT_STAGES,
    INTERVIEW_STATUSES,
    NEEDS_SUBMISSION,
    OUTCOME_STATUSES,
    PRE_SUBMISSION,
    RESPONSE_STATUSES,
    TERMINAL,
    TransitionError,
    check_transition,
    phase,
)
from app.core.text import normalize_company, normalize_title
from app.core.timeutil import as_utc, utcnow
from app.models import (
    APPLICATION_STATUSES,
    Application,
    ApplicationEvent,
    ApplicationMaterial,
    ApplicationStatusHistory,
    Candidate,
    JobMatch,
    JobPosting,
)

__all__ = ["INTERVIEW_STATUSES", "NEEDS_SUBMISSION", "OUTCOME_STATUSES", "PRE_SUBMISSION", "RESPONSE_STATUSES",
           "TERMINAL", "ApplicationError", "DuplicateApplication", "Submission", "canonical_job_key",
           "change_status", "correct_status", "create_application", "event_exists", "phase", "record_event"]

NEEDS_APPROVED_MATERIALS = {"ready_to_apply", "submitted"}
SUBMISSION_METHODS = ("employer_site", "email", "referral", "recruiter", "other")
# Older callers and stored data may still use team-edition status names.
LEGACY_ALIASES = {"discovered": "shortlisted", "assigned": "shortlisted", "applied": "submitted",
                  "screening": "screening_requested", "offer": "offer_received"}


class ApplicationError(ValueError):
    pass


class DuplicateApplication(ApplicationError):
    def __init__(self, existing: Application):
        super().__init__(f"An application for this candidate and job already exists (#{existing.id}, "
                         f"status {existing.status}). Duplicate applications are not allowed.")
        self.existing = existing


@dataclass
class Submission:
    method: str
    reference: str | None = None
    note: str | None = None
    submitted_at: datetime | None = None


def match_snapshot(session: Session, candidate_id: int, posting_id: int) -> dict[str, Any] | None:
    m = session.scalar(select(JobMatch).where(JobMatch.candidate_id == candidate_id,
                                              JobMatch.posting_id == posting_id))
    if m is None:
        return None
    return {"match_id": m.id, "eligibility": m.eligibility, "fit_score": m.fit_score,
            "confidence": m.confidence, "confidence_label": m.confidence_label,
            "priority_score": m.priority_score, "priority_label": m.priority_label,
            "matching_skills": m.matching_skills[:20], "missing_required": m.missing_required[:20],
            "gaps": m.gaps[:10], "scoring_version": m.scoring_version,
            "computed_at": m.computed_at.isoformat() if m.computed_at else None}


def canonical_job_key(posting: JobPosting | None, company: str | None = None, title: str | None = None) -> str:
    """Identity of the vacancy: reposts and cross-source duplicates resolve to their canonical posting;
    vacancies outside JobRadar are identified by normalized employer + title."""
    if posting is not None:
        return f"posting:{posting.canonical_id or posting.id}"
    raw = f"{normalize_company(company or '')}|{normalize_title(title or '')}"
    return "ext:" + hashlib.sha256(raw.encode()).hexdigest()[:40]


def domain_from_url(url: str | None) -> str | None:
    host = (urlparse(url).hostname or "") if url else ""
    for prefix in ("www.", "careers.", "jobs."):
        host = host.lower().removeprefix(prefix)
    return host or None


def _employer_domain(posting: JobPosting | None) -> str | None:
    if posting is None or posting.company is None:
        return None
    return domain_from_url(posting.company.website)


def _existing_for(session: Session, c: Candidate, key: str, posting: JobPosting | None) -> Application | None:
    found = session.scalar(select(Application).where(Application.candidate_id == c.id,
                                                     Application.canonical_job_key == key))
    if found is None and posting is not None:
        found = session.scalar(select(Application).where(Application.candidate_id == c.id,
                                                         Application.posting_id == posting.id))
    return found


def create_application(session: Session, c: Candidate, posting: JobPosting | None, *, status: str = "draft",
                       company_name: str | None = None, job_title: str | None = None,
                       application_url: str | None = None, notes: str | None = None,
                       actor_id: int | None = None, bidder_id: int | None = None,
                       idempotent: bool = True, allow_similar_external: bool = False,
                       source: str = "manual", requisition_id: str | None = None,
                       employer_domain: str | None = None) -> Application:
    """Create the candidate's application for a vacancy.

    `idempotent=True` returns the existing application when the same person repeats the action (double click,
    retry). Anyone else trying to start a second application for the same candidate and vacancy gets
    DuplicateApplication, and the attempt is counted for duplicate-prevention metrics.
    """
    status = LEGACY_ALIASES.get(status, status)
    stage: str | None = None
    if status in DRAFT_STAGES:
        status, stage = "draft", status
    if status not in APPLICATION_STATUSES:
        raise ApplicationError(f"Unknown status {status}")
    if status in NEEDS_SUBMISSION:
        raise ApplicationError("Create the application first, then record the submission with its confirmation")
    if status == "draft" and stage is None:
        stage = "shortlisted"
    if posting is None:
        company, title = (company_name or "").strip(), (job_title or "").strip()
        if not company or not title:
            raise ApplicationError("Company and job title are required for applications made outside JobRadar")
    key = canonical_job_key(posting, company_name, job_title)
    if allow_similar_external and posting is None:
        key = f"{key}:{utcnow().timestamp():.0f}"
    existing = _existing_for(session, c, key, posting)
    if existing is not None:
        same_worker = existing.bidder_id in (None, bidder_id, actor_id)
        if idempotent and same_worker and existing.status in PRE_SUBMISSION and posting is not None:
            return existing
        existing.duplicate_attempts += 1
        _event(session, existing, existing.status, existing.status, actor_id, "Duplicate application attempt",
               {"duplicate_attempt": True}, event_type="duplicate_attempt", effect="recorded")
        raise DuplicateApplication(existing)
    now = utcnow()
    app = Application(
        candidate_id=c.id, posting_id=posting.id if posting else None, organization_id=c.organization_id,
        company_id=posting.company_id if posting else None, canonical_job_key=key,
        company_name=(posting.company.name if posting else company_name) or "Unknown company",
        job_title=(posting.title if posting else job_title) or "Unknown role", status=status, draft_stage=stage,
        application_url=(posting.apply_url if posting else application_url),
        job_published_at=posting.published_at if posting else None,
        discovered_at=posting.first_seen_at if posting else None,
        source_kind=posting.source.kind if posting else "external", notes=notes,
        origin="jobradar" if posting else "external", bidder_id=bidder_id,
        assigned_at=now if bidder_id else None,
        requisition_id=(requisition_id or (posting.requisition_id if posting else None) or None),
        employer_domain=employer_domain or _employer_domain(posting) or domain_from_url(application_url),
        match_snapshot=match_snapshot(session, c.id, posting.id) if posting else None,
        status_changed_at=now, status_effective_at=now, last_activity_at=now, confirmation_evidence=[],
    )
    try:
        with session.begin_nested():
            session.add(app)
            session.flush()
    except IntegrityError as exc:  # a concurrent request created it first
        dup = _existing_for(session, c, key, posting)
        if dup is None:
            raise
        dup.duplicate_attempts += 1
        raise DuplicateApplication(dup) from exc
    ev = _event(session, app, None, status, actor_id, None, {"origin": app.origin, "stage": stage},
                event_type="created", source=source)
    _history(session, app, None, status, ev, actor_id, source, None, now)
    return app


def _event(session: Session, app: Application, from_status: str | None, to_status: str, actor_id: int | None,
           note: str | None, details: dict[str, Any] | None = None, *, event_type: str = "status_change",
           source: str = "manual", effect: str = "applied", occurred_at: datetime | None = None,
           confidence: float | None = None, evidence: list[dict[str, Any]] | None = None,
           email_message_id: int | None = None, idempotency_key: str | None = None) -> ApplicationEvent:
    now = utcnow()
    occurred = as_utc(occurred_at) or now
    ev = ApplicationEvent(application_id=app.id, organization_id=app.organization_id, candidate_id=app.candidate_id,
                          from_status=from_status, to_status=to_status, note=(note or None) and note[:500],
                          actor_id=actor_id, details=details, at=now, occurred_at=occurred,
                          event_type=event_type, source=source, effect=effect, confidence=confidence,
                          evidence=evidence, email_message_id=email_message_id, idempotency_key=idempotency_key)
    session.add(ev)
    session.flush()
    last = as_utc(app.last_activity_at)
    app.last_activity_at = occurred if last is None or occurred > last else last
    return ev


def _history(session: Session, app: Application, from_status: str | None, to_status: str,
             ev: ApplicationEvent | None, actor_id: int | None, source: str, reason: str | None,
             effective_at: datetime | None, correction: bool = False) -> None:
    session.add(ApplicationStatusHistory(
        application_id=app.id, organization_id=app.organization_id, candidate_id=app.candidate_id,
        from_status=from_status, to_status=to_status, changed_at=utcnow(), effective_at=effective_at,
        event_id=ev.id if ev else None, actor_id=actor_id, source=source, reason=(reason or None) and reason[:500],
        is_correction=correction))


def event_exists(session: Session, key: str) -> bool:
    return session.scalar(select(ApplicationEvent.id).where(ApplicationEvent.idempotency_key == key)) is not None


def record_event(session: Session, app: Application, event_type: str, *, note: str | None = None,
                 actor_id: int | None = None, source: str = "manual", occurred_at: datetime | None = None,
                 confidence: float | None = None, evidence: list[dict[str, Any]] | None = None,
                 email_message_id: int | None = None, idempotency_key: str | None = None,
                 details: dict[str, Any] | None = None, effect: str = "recorded") -> ApplicationEvent | None:
    """Add a timeline entry that does not change the status (interview update, note, follow-up...).
    Returns None when an event with the same idempotency key already exists."""
    if idempotency_key and event_exists(session, idempotency_key):
        return None
    return _event(session, app, app.status, app.status, actor_id, note, details, event_type=event_type,
                  source=source, effect=effect, occurred_at=occurred_at, confidence=confidence, evidence=evidence,
                  email_message_id=email_message_id, idempotency_key=idempotency_key)


def _materials_approved(session: Session, app: Application) -> None:
    for mid in (app.material_id, app.cover_letter_id):
        if mid:
            material = session.get(ApplicationMaterial, mid)
            if material is not None and material.status != "approved":
                raise ApplicationError("Approve the tailored materials before marking the application ready or "
                                       "submitted")


def review_reasons(session: Session, app: Application, policy: dict[str, Any]) -> list[str]:
    """Why the organization's review policy selects this application (empty: no review needed)."""
    rules = policy.get("review", {})
    reasons: list[str] = []
    if app.bidder_id and rules.get("first_applications"):
        done = session.scalar(select(func.count()).select_from(Application).where(
            Application.bidder_id == app.bidder_id, Application.id != app.id,
            Application.review_status.in_(("approved", "not_required")))) or 0
        if done < int(rules["first_applications"]):
            reasons.append(f"One of the bidder's first {rules['first_applications']} applications")
    snap = app.match_snapshot or {}
    if rules.get("low_confidence") and snap.get("confidence_label") == "low":
        reasons.append("Low-confidence match")
    if rules.get("missing_mandatory") and snap.get("missing_required"):
        reasons.append("Missing mandatory qualifications: " + ", ".join(snap["missing_required"][:5]))
    if rules.get("after_rejection") and app.rework_count:
        reasons.append("Corrections were requested earlier")
    if not reasons and float(rules.get("sample_percent") or 0) > 0:
        if random.Random(f"{app.id}:{app.candidate_id}").random() * 100 < float(rules["sample_percent"]):
            reasons.append("Random quality sample")
    return reasons


def change_status(session: Session, app: Application, status: str, note: str | None = None, *,
                  actor_id: int | None = None, submission: Submission | None = None,
                  policy: dict[str, Any] | None = None, via_review: bool = False, source: str = "manual",
                  occurred_at: datetime | None = None, confidence: float | None = None,
                  evidence: list[dict[str, Any]] | None = None, email_message_id: int | None = None,
                  idempotency_key: str | None = None, event_type: str = "status_change") -> Application:
    """Move an application forward (or between draft stages). Raises ApplicationError for invalid moves."""
    status = LEGACY_ALIASES.get(status, status)
    stage: str | None = None
    if status in DRAFT_STAGES:
        status, stage = "draft", status
    if status not in APPLICATION_STATUSES:
        raise ApplicationError(f"Unknown status {status}")
    if idempotency_key and event_exists(session, idempotency_key):
        return app
    prev_phase = phase(app)
    if status == app.status and submission is None and (stage is None or stage == app.draft_stage):
        return app
    if submission is not None and status in PRE_SUBMISSION:
        status, stage = "submitted", None
    try:
        check_transition(app.status, status)
    except TransitionError as exc:
        raise ApplicationError(str(exc)) from exc
    if status in NEEDS_APPROVED_MATERIALS:
        _materials_approved(session, app)
    # Review policy: decided once per application (the random sample stays stable).
    wants_review_gate = status in ("ready_to_apply", "submitted") or stage == "awaiting_review"
    if wants_review_gate and app.review_status is None and policy:
        reasons = review_reasons(session, app, policy)
        app.review_status = "required" if reasons else "not_required"
        if reasons:
            app.quality = {**(app.quality or {}), "review_reasons": reasons}
    if (status in ("ready_to_apply", "submitted") and app.review_status in ("required", "changes_requested")
            and not via_review):
        if status == "ready_to_apply" and prev_phase != "awaiting_review":
            status, stage = "draft", "awaiting_review"  # route to a reviewer instead of skipping the review
        else:
            raise ApplicationError("This application needs a reviewer's approval before it can be marked "
                                   + ("ready" if status == "ready_to_apply" else "submitted"))
    if status in NEEDS_SUBMISSION and app.submission is None and submission is None:
        raise ApplicationError("Confirm the submission (how and when it was submitted) before marking the "
                               "application submitted. Opening the employer's page does not count.")
    now = utcnow()
    when = as_utc(occurred_at) or now
    details: dict[str, Any] = {}
    if submission is not None:
        if submission.method not in SUBMISSION_METHODS:
            raise ApplicationError("Unknown submission method")
        at = (as_utc(submission.submitted_at) if submission.submitted_at else None) or now
        if at > now:
            raise ApplicationError("The submission time cannot be in the future")
        app.submission = {"method": submission.method, "reference": (submission.reference or "")[:200] or None,
                          "note": (submission.note or "")[:500] or None, "confirmed_by": actor_id,
                          "confirmed_at": now.isoformat(), "submitted_at": at.isoformat()}
        app.applied_at = at
        when = at
        if submission.reference:
            app.confirmation_evidence = [*(app.confirmation_evidence or []),
                                         {"kind": "reference", "ref": submission.reference[:200],
                                          "at": now.isoformat(), "by": actor_id}]
        details["submission"] = {"method": submission.method, "has_reference": bool(submission.reference)}
    if stage:
        details["stage"] = stage
    _apply_timestamps(app, status, when)
    previous = app.status
    if status != previous or (stage and stage != app.draft_stage):
        ev = _event(session, app, previous, status, actor_id, note, details or None, event_type=event_type,
                    source=source, occurred_at=when, confidence=confidence, evidence=evidence,
                    email_message_id=email_message_id, idempotency_key=idempotency_key)
        if status != previous:
            _history(session, app, previous, status, ev, actor_id, source, note, when)
            app.status_changed_at = now
            app.status_effective_at = when
        app.status = status
        app.draft_stage = stage if status == "draft" else None
    elif details:
        _event(session, app, previous, status, actor_id, note or "Submission details recorded", details,
               event_type="submission_details", source=source, occurred_at=when, effect="recorded",
               idempotency_key=idempotency_key)
    app.updated_at = now
    _after_change(session, app, prev_phase, policy)
    return app


def _apply_timestamps(app: Application, status: str, when: datetime) -> None:
    if status == "submitted" and app.applied_at is None:
        app.applied_at = when
    if status == "confirmed" and app.confirmed_at is None:
        app.confirmed_at = when
    if status in RESPONSE_STATUSES and app.recruiter_response_at is None:
        app.recruiter_response_at = when
    if status in INTERVIEW_STATUSES and app.first_interview_at is None:
        app.first_interview_at = when
    if status in OUTCOME_STATUSES:
        app.outcome = status


def correct_status(session: Session, app: Application, status: str, reason: str, *, actor_id: int,
                   submission: Submission | None = None) -> Application:
    """An authorized manual correction: may move in any direction. Needs a reason; recorded as a correction in
    the timeline and status history (the caller also writes the organization audit log)."""
    status = LEGACY_ALIASES.get(status, status)
    if status not in APPLICATION_STATUSES:
        raise ApplicationError(f"Unknown status {status}")
    if not reason or len(reason.strip()) < 5:
        raise ApplicationError("Explain the correction (at least a few words)")
    if status in NEEDS_SUBMISSION and app.submission is None and submission is None:
        raise ApplicationError("A submitted status needs the submission details")
    now = utcnow()
    prev_phase = phase(app)
    if submission is not None:
        at = as_utc(submission.submitted_at) or now
        app.submission = {"method": submission.method, "reference": (submission.reference or "")[:200] or None,
                          "note": (submission.note or "")[:500] or None, "confirmed_by": actor_id,
                          "confirmed_at": now.isoformat(), "submitted_at": at.isoformat()}
        app.applied_at = at
    previous = app.status
    if status == previous:
        return app
    ev = _event(session, app, previous, status, actor_id, reason, {"correction": True}, event_type="correction",
                source="correction")
    _history(session, app, previous, status, ev, actor_id, "correction", reason, now, correction=True)
    app.status = status
    app.draft_stage = "preparing" if status == "draft" else None
    app.status_changed_at = app.status_effective_at = now
    if status in PRE_SUBMISSION and previous not in PRE_SUBMISSION:
        app.applied_at = app.confirmed_at = None
        app.submission = None
    if previous in OUTCOME_STATUSES and status not in OUTCOME_STATUSES:
        app.outcome = None
    _apply_timestamps(app, status, now)
    app.updated_at = now
    _after_change(session, app, prev_phase, None)
    return app


def _after_change(session: Session, app: Application, previous_phase: str, policy: dict[str, Any] | None) -> None:
    """Keep the work assignment in step, score quality on submission and notify the right people."""
    from app.team import assignments, notify, quality

    assignments.sync_from_application(session, app)
    if app.status == "submitted" and previous_phase in (*PRE_SUBMISSION, *DRAFT_STAGES):
        quality.score_application(session, app, policy)
    notify.on_application_status(session, app, previous_phase)


def attach_material(session: Session, app: Application, material: ApplicationMaterial) -> None:
    if material.candidate_id != app.candidate_id:
        raise ApplicationError("Material belongs to another candidate")
    if app.posting_id and material.posting_id and material.posting_id != app.posting_id:
        raise ApplicationError("Material was prepared for a different job")
    if material.kind == "cover_letter":
        app.cover_letter_id = material.id
    elif material.kind == "tailored_resume":
        app.material_id = material.id
        app.resume_version_id = material.resume_version_id
    material.application_id = app.id
    app.updated_at = utcnow()
