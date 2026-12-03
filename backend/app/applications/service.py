"""Application lifecycle. JobRadar never submits applications or contacts employers; it tracks them.

Rules enforced here (the API and the bidder workspace both go through these functions):
- One application per candidate and vacancy (unique constraint); repeated attempts are refused and counted.
- APPLIED needs an explicit submission confirmation; opening the employer's page is not a submission.
- Ready/applied need approved materials when materials are attached.
- When the organization's review policy selects an application, it cannot reach ready/applied until a
  reviewer approves it.
- Every status change writes an auditable event with the actor.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.text import normalize_company, normalize_title
from app.core.timeutil import as_utc, utcnow
from app.models import (
    APPLICATION_STATUSES,
    Application,
    ApplicationEvent,
    ApplicationMaterial,
    Candidate,
    JobMatch,
    JobPosting,
)

PRE_SUBMISSION = ("discovered", "shortlisted", "assigned", "preparing", "awaiting_review", "ready_to_apply")
RESPONSE_STATUSES = {"recruiter_response", "screening", "technical_interview", "final_interview", "offer"}
INTERVIEW_STATUSES = {"technical_interview", "final_interview", "offer"}
OUTCOME_STATUSES = {"offer", "rejected", "withdrawn", "closed"}
NEEDS_SUBMISSION = {"applied", *RESPONSE_STATUSES}
NEEDS_APPROVED_MATERIALS = {"ready_to_apply", "applied"}
SUBMISSION_METHODS = ("employer_site", "email", "referral", "recruiter", "other")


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


def _external_duplicate(session: Session, c: Candidate, company: str, title: str) -> Application | None:
    nc, nt = normalize_company(company), normalize_title(title)
    for a in session.scalars(select(Application).where(Application.candidate_id == c.id)):
        if normalize_company(a.company_name) == nc and normalize_title(a.job_title) == nt:
            return a
    return None


def create_application(session: Session, c: Candidate, posting: JobPosting | None, *, status: str = "shortlisted",
                       company_name: str | None = None, job_title: str | None = None,
                       application_url: str | None = None, notes: str | None = None,
                       actor_id: int | None = None, bidder_id: int | None = None,
                       idempotent: bool = True, allow_similar_external: bool = False) -> Application:
    """Create the candidate's application for a vacancy.

    `idempotent=True` returns the existing application when the same person repeats the action (double click,
    retry). Anyone else trying to start a second application for the same candidate and vacancy gets
    DuplicateApplication, and the attempt is counted for duplicate-prevention metrics.
    """
    if status not in APPLICATION_STATUSES:
        raise ApplicationError(f"Unknown status {status}")
    if status in NEEDS_SUBMISSION:
        raise ApplicationError("Create the application first, then record the submission with its confirmation")
    if posting is not None:
        existing = session.scalar(select(Application).where(Application.candidate_id == c.id,
                                                            Application.posting_id == posting.id))
        if existing is not None:
            same_worker = existing.bidder_id in (None, bidder_id, actor_id)
            if idempotent and same_worker and existing.status in PRE_SUBMISSION:
                return existing
            existing.duplicate_attempts += 1
            _event(session, existing, existing.status, existing.status, actor_id, "Duplicate application attempt",
                   {"duplicate_attempt": True})
            raise DuplicateApplication(existing)
    else:
        company, title = (company_name or "").strip(), (job_title or "").strip()
        if not company or not title:
            raise ApplicationError("Company and job title are required for applications made outside JobRadar")
        dup = _external_duplicate(session, c, company, title)
        if dup is not None and not allow_similar_external:
            dup.duplicate_attempts += 1
            raise DuplicateApplication(dup)
    now = utcnow()
    app = Application(
        candidate_id=c.id, posting_id=posting.id if posting else None, organization_id=c.organization_id,
        company_id=posting.company_id if posting else None,
        company_name=(posting.company.name if posting else company_name) or "Unknown company",
        job_title=(posting.title if posting else job_title) or "Unknown role", status=status,
        application_url=(posting.apply_url if posting else application_url),
        job_published_at=posting.published_at if posting else None,
        discovered_at=posting.first_seen_at if posting else None,
        source_kind=posting.source.kind if posting else "external", notes=notes,
        origin="jobradar" if posting else "external", bidder_id=bidder_id,
        assigned_at=now if bidder_id else None,
        match_snapshot=match_snapshot(session, c.id, posting.id) if posting else None,
    )
    try:
        with session.begin_nested():
            session.add(app)
            session.flush()
    except IntegrityError as exc:  # a concurrent request created it first
        existing = session.scalar(select(Application).where(Application.candidate_id == c.id,
                                                            Application.posting_id == (posting.id if posting else -1)))
        if existing is None:
            raise
        existing.duplicate_attempts += 1
        raise DuplicateApplication(existing) from exc
    _event(session, app, None, status, actor_id, None, {"origin": app.origin})
    return app


def _event(session: Session, app: Application, from_status: str | None, to_status: str, actor_id: int | None,
           note: str | None, details: dict[str, Any] | None = None) -> None:
    session.add(ApplicationEvent(application_id=app.id, from_status=from_status, to_status=to_status,
                                 note=(note or None) and note[:500], actor_id=actor_id, details=details, at=utcnow()))


def _materials_approved(session: Session, app: Application) -> None:
    for mid in (app.material_id, app.cover_letter_id):
        if mid:
            material = session.get(ApplicationMaterial, mid)
            if material is not None and material.status != "approved":
                raise ApplicationError("Approve the tailored materials before marking the application ready or "
                                       "applied")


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
                  policy: dict[str, Any] | None = None, via_review: bool = False) -> Application:
    if status not in APPLICATION_STATUSES:
        raise ApplicationError(f"Unknown status {status}")
    if status == app.status and submission is None:
        return app
    if app.status not in PRE_SUBMISSION and status in PRE_SUBMISSION:
        raise ApplicationError("A submitted application cannot move back to a preparation stage")
    if status in NEEDS_APPROVED_MATERIALS:
        _materials_approved(session, app)
    # Review policy: decided once per application (the random sample stays stable).
    if status in ("ready_to_apply", "applied", "awaiting_review") and app.review_status is None and policy:
        reasons = review_reasons(session, app, policy)
        app.review_status = "required" if reasons else "not_required"
        if reasons:
            app.quality = {**(app.quality or {}), "review_reasons": reasons}
    if (status in ("ready_to_apply", "applied") and app.review_status in ("required", "changes_requested")
            and not via_review):
        if status == "ready_to_apply" and app.status != "awaiting_review":
            status = "awaiting_review"  # route to a reviewer instead of skipping the review
        else:
            raise ApplicationError("This application needs a reviewer's approval before it can be marked "
                                   + ("ready" if status == "ready_to_apply" else "applied"))
    if status in NEEDS_SUBMISSION and app.submission is None and submission is None:
        raise ApplicationError("Confirm the submission (how and when it was submitted) before marking the "
                               "application applied. Opening the employer's page does not count.")
    now = utcnow()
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
        details["submission"] = {"method": submission.method, "has_reference": bool(submission.reference)}
    if status == "applied" and app.applied_at is None:
        app.applied_at = now
    if status in RESPONSE_STATUSES and app.recruiter_response_at is None:
        app.recruiter_response_at = now
    if status in INTERVIEW_STATUSES and app.first_interview_at is None:
        app.first_interview_at = now
    if status in OUTCOME_STATUSES:
        app.outcome = status
    previous = app.status
    if status != previous:
        _event(session, app, previous, status, actor_id, note, details or None)
        app.status = status
    elif details:
        _event(session, app, previous, status, actor_id, note or "Submission details recorded", details)
    app.updated_at = now
    _after_change(session, app, previous, policy)
    return app


def _after_change(session: Session, app: Application, previous: str, policy: dict[str, Any] | None) -> None:
    """Keep the work assignment in step, score quality on submission and notify the right people."""
    from app.team import assignments, notify, quality

    assignments.sync_from_application(session, app)
    if app.status == "applied" and previous != "applied":
        quality.score_application(session, app, policy)
    notify.on_application_status(session, app, previous)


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
