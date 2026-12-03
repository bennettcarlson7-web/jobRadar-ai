"""Daily operations: the opportunity pool and assignments, the bidder workspace, team-wide applications,
quality reviews, interviews and the manager command center."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import DB, CurrentActor, ManagerActor, ReviewerActor, StaffActor
from app.api.serializers import application_out, iso, material_out, posting_out
from app.applications.service import (
    ApplicationError,
    DuplicateApplication,
    Submission,
    change_status,
)
from app.core.timeutil import as_utc, utcnow
from app.models import (
    APPLICATION_STATUSES,
    ASSIGNMENT_STATUSES,
    Application,
    ApplicationMaterial,
    ApplicationReview,
    Candidate,
    CandidateBidder,
    Interview,
    JobAssignment,
    JobMatch,
    JobPosting,
    User,
)
from app.team import analytics, assignments, notify, quality
from app.team.access import Actor, audit, candidate_permissions, require_candidate, visible_candidates
from app.team.policy import policy

router = APIRouter(tags=["work"], prefix="/work")


# --- Serialization ------------------------------------------------------------------------------

def _names(db: DB) -> dict[int, str]:
    return {uid: (name or email) for uid, name, email in db.execute(select(User.id, User.display_name, User.email))}


def assignment_out(db: DB, a: JobAssignment, names: dict[int, str] | None = None,
                   match: JobMatch | None = None, cand: Candidate | None = None) -> dict[str, Any]:
    names = names if names is not None else _names(db)
    p = a.posting
    cand = cand or db.get(Candidate, a.candidate_id)
    if match is None and a.match_id:
        match = db.get(JobMatch, a.match_id)
    return {
        "id": a.id, "status": a.status, "mode": a.mode, "candidate_id": a.candidate_id,
        "candidate": {"label": cand.label, "internal_ref": cand.internal_ref} if cand else None,
        "posting_id": a.posting_id, "title": p.title, "company": p.company.name, "apply_url": p.apply_url,
        "published_at": iso(p.published_at), "published_confidence": p.published_confidence,
        "first_seen_at": iso(p.first_seen_at), "job_status": p.status, "location": p.location_text,
        "bidder_id": a.bidder_id, "bidder": names.get(a.bidder_id) if a.bidder_id else None,
        "priority_score": a.priority_score, "fit_score": a.fit_score,
        "priority_label": match.priority_label if match else None,
        "eligibility": match.eligibility if match else None,
        "confidence_label": match.confidence_label if match else None,
        "application_id": a.application_id, "assigned_at": iso(a.assigned_at), "claimed_at": iso(a.claimed_at),
        "claim_expires_at": iso(a.claim_expires_at), "started_at": iso(a.started_at),
        "completed_at": iso(a.completed_at), "due_at": iso(a.due_at), "released_reason": a.released_reason,
        "updated_at": iso(a.updated_at),
    }


def _assignment(db: DB, actor: Actor, assignment_id: int, need: str = "view") -> JobAssignment:
    a = db.get(JobAssignment, assignment_id)
    if a is None or a.organization_id != actor.org_id:
        raise HTTPException(404, "Opportunity not found")
    require_candidate(db, actor, a.candidate_id, need)
    if actor.role == "bidder" and a.bidder_id not in (None, actor.user.id):
        raise HTTPException(404, "Opportunity not found")
    return a


# --- Pool and assignments -----------------------------------------------------------------------

@router.get("/assignments")
def list_assignments(actor: StaffActor, db: DB, status: str | None = None, candidate_id: int | None = None,
                     bidder_id: int | None = None, mine: bool = False, available: bool = False,
                     limit: int = 200) -> dict[str, Any]:
    """Managers see the whole pool; bidders see their own work and unclaimed opportunities for their candidates."""
    q = (select(JobAssignment).options(selectinload(JobAssignment.posting).selectinload(JobPosting.company))
         .join(Candidate, Candidate.id == JobAssignment.candidate_id)
         .where(JobAssignment.organization_id == actor.org_id, visible_candidates(actor)))
    if actor.role == "bidder":
        q = q.where(or_(JobAssignment.bidder_id == actor.user.id, JobAssignment.status == "unassigned"))
    if mine:
        q = q.where(JobAssignment.bidder_id == actor.user.id)
    if available:
        q = q.where(JobAssignment.status == "unassigned")
    if status:
        statuses = [s for s in status.split(",") if s in ASSIGNMENT_STATUSES]
        q = q.where(JobAssignment.status.in_(statuses))
    if candidate_id:
        q = q.where(JobAssignment.candidate_id == candidate_id)
    if bidder_id:
        q = q.where(JobAssignment.bidder_id == bidder_id)
    rows = db.scalars(q.order_by(JobAssignment.priority_score.desc().nullslast(), JobAssignment.id.desc())
                      .limit(min(limit, 500))).all()
    names = _names(db)
    matches = {m.id: m for m in db.scalars(select(JobMatch).where(
        JobMatch.id.in_([a.match_id for a in rows if a.match_id] or [-1])))}
    cands = {c.id: c for c in db.scalars(select(Candidate).where(Candidate.id.in_({a.candidate_id for a in rows}
                                                                                   or {-1})))}
    counts = dict(db.execute(select(JobAssignment.status, func.count()).where(
        JobAssignment.organization_id == actor.org_id).group_by(JobAssignment.status)).all()) \
        if actor.is_manager else None
    return {"items": [assignment_out(db, a, names, matches.get(a.match_id or -1), cands.get(a.candidate_id))
                      for a in rows], "counts": counts}


@router.post("/assignments/refresh")
def refresh_pool(actor: ManagerActor, db: DB) -> dict[str, Any]:
    """Add new qualifying matches to the pool and auto-assign them (if enabled)."""
    assert actor.org is not None
    expired = assignments.expire(db)
    added = assignments.generate_pool(db, actor.org)
    given = assignments.auto_assign(db, actor.org)
    db.commit()
    return {"pooled": added, "auto_assigned": len(given), **expired}


class ManualIn(BaseModel):
    candidate_id: int
    posting_id: int
    bidder_id: int | None = None
    due_at: datetime | None = None


@router.post("/assignments", status_code=201)
def create_assignment(body: ManualIn, actor: ManagerActor, db: DB) -> dict[str, Any]:
    """Put a specific job in front of the team for a candidate (even below the pool's priority threshold)."""
    c = require_candidate(db, actor, body.candidate_id, "work")
    p = db.get(JobPosting, body.posting_id)
    if p is None:
        raise HTTPException(404, "Job not found")
    if db.scalar(select(Application.id).where(Application.candidate_id == c.id, Application.posting_id == p.id)):
        raise HTTPException(409, "This candidate already has an application for this job")
    m = db.scalar(select(JobMatch).where(JobMatch.candidate_id == c.id, JobMatch.posting_id == p.id))
    a = JobAssignment(organization_id=actor.org_id, candidate_id=c.id, posting_id=p.id, match_id=m.id if m else None,
                      status="unassigned", mode="manual", priority_score=m.priority_score if m else None,
                      fit_score=m.fit_score if m else None, assigned_by_id=actor.user.id,
                      due_at=as_utc(body.due_at) if body.due_at else None)
    from sqlalchemy.exc import IntegrityError

    try:
        with db.begin_nested():
            db.add(a)
            db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "This candidate-job opportunity is already in the pool") from exc
    assignments.log(db, a, actor.user.id, "created", None, "unassigned")
    if body.bidder_id:
        assert actor.org is not None
        try:
            assignments.assign(db, a, body.bidder_id, actor.user.id, actor.org)
        except assignments.AssignmentError as exc:
            raise HTTPException(422, str(exc)) from exc
    db.commit()
    return assignment_out(db, a)


@router.get("/assignments/{assignment_id}")
def assignment_detail(assignment_id: int, actor: StaffActor, db: DB) -> dict[str, Any]:
    """Everything a bidder needs on the right-hand panel: job, match explanation, gaps, recommended resume,
    drafts and approved materials, and the application with its controls."""
    a = _assignment(db, actor, assignment_id)
    c = db.get(Candidate, a.candidate_id)
    assert c is not None
    m = db.scalar(select(JobMatch).where(JobMatch.candidate_id == a.candidate_id, JobMatch.posting_id == a.posting_id))
    from app.resumes.tailor import select_master

    try:
        master, _ = select_master(db, c, a.posting) if c.skills else (None, None)
    except Exception:  # no master resume yet
        master = None
    mats = db.scalars(select(ApplicationMaterial).where(ApplicationMaterial.candidate_id == c.id,
                                                        ApplicationMaterial.posting_id == a.posting_id)
                      .order_by(ApplicationMaterial.id.desc())).all()
    app = db.get(Application, a.application_id) if a.application_id else None
    return {
        "assignment": assignment_out(db, a, match=m, cand=c),
        "job": posting_out(a.posting, full=True),
        "match": None if m is None else {
            "eligibility": m.eligibility, "eligibility_checks": m.eligibility_checks, "fit_score": m.fit_score,
            "confidence": m.confidence, "confidence_label": m.confidence_label, "priority_label": m.priority_label,
            "priority_score": m.priority_score, "explanation": m.explanation, "matching_skills": m.matching_skills,
            "missing_required": m.missing_required, "missing_preferred": m.missing_preferred,
            "evidence": m.evidence, "gaps": m.gaps, "recommended_action": m.recommended_action},
        "candidate": {"id": c.id, "label": c.label, "internal_ref": c.internal_ref, "headline": c.headline,
                      "permissions": sorted(candidate_permissions(db, actor, c))},
        "recommended_resume": {"id": master.id, "name": master.name, "category": master.category} if master else None,
        "materials": [material_out(x) for x in mats],
        "application": application_out(app) if app else None,
        "history": [{"at": iso(e.at), "action": e.action, "actor_id": e.actor_id, "details": e.details}
                    for e in assignments.history(db, a.id)],
    }


@router.post("/assignments/{assignment_id}/claim")
def claim(assignment_id: int, actor: StaffActor, db: DB) -> dict[str, Any]:
    a = _assignment(db, actor, assignment_id, "work")
    assert actor.org is not None
    try:
        assignments.claim(db, a, actor.user.id, actor.org)
    except assignments.AssignmentConflict as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except assignments.AssignmentError as exc:
        raise HTTPException(403, str(exc)) from exc
    db.commit()
    return assignment_out(db, a)


class AssignIn(BaseModel):
    bidder_id: int
    due_at: datetime | None = None


@router.post("/assignments/{assignment_id}/assign")
def assign(assignment_id: int, body: AssignIn, actor: ManagerActor, db: DB) -> dict[str, Any]:
    a = _assignment(db, actor, assignment_id)
    assert actor.org is not None
    try:
        assignments.assign(db, a, body.bidder_id, actor.user.id, actor.org,
                           as_utc(body.due_at) if body.due_at else None)
    except assignments.AssignmentConflict as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except assignments.AssignmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return assignment_out(db, a)


@router.post("/assignments/{assignment_id}/start")
def start(assignment_id: int, actor: StaffActor, db: DB) -> dict[str, Any]:
    a = _assignment(db, actor, assignment_id, "work")
    try:
        app = assignments.start(db, a, actor.user.id)
    except assignments.AssignmentConflict as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except (assignments.AssignmentError, ApplicationError) as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(app)
    return {"assignment": assignment_out(db, a), "application": application_out(app)}


class ReleaseIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)
    drop: bool = False  # managers only: remove from the pool for good


@router.post("/assignments/{assignment_id}/release")
def release(assignment_id: int, body: ReleaseIn, actor: StaffActor, db: DB) -> dict[str, Any]:
    a = _assignment(db, actor, assignment_id, "view")
    if body.drop and not actor.is_manager:
        raise HTTPException(403, "Only managers can drop an opportunity")
    if not actor.is_manager and a.bidder_id != actor.user.id:
        raise HTTPException(403, "You can only release your own work")
    try:
        assignments.release(db, a, actor.user.id, body.reason, drop=body.drop)
    except assignments.AssignmentError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return assignment_out(db, a)


# --- Bidder workspace ---------------------------------------------------------------------------

@router.get("/workspace")
def workspace(actor: StaffActor, db: DB) -> dict[str, Any]:
    """A bidder's daily queue, grouped the way they work through it."""
    assert actor.org_id is not None
    uid = actor.user.id
    rows = db.scalars(select(JobAssignment).options(selectinload(JobAssignment.posting).selectinload(
        JobPosting.company)).where(JobAssignment.organization_id == actor.org_id, JobAssignment.bidder_id == uid,
                                   JobAssignment.status.in_(assignments.OPEN_WORK + ("completed",)))
        .order_by(JobAssignment.priority_score.desc().nullslast())).all()
    today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    names = _names(db)
    items = [assignment_out(db, a, names) for a in rows
             if a.status != "completed" or (a.completed_at and a.completed_at >= today)]
    available = db.scalars(select(JobAssignment).options(selectinload(JobAssignment.posting).selectinload(
        JobPosting.company)).join(Candidate, Candidate.id == JobAssignment.candidate_id).where(
        JobAssignment.organization_id == actor.org_id, JobAssignment.status == "unassigned",
        visible_candidates(actor),
        exists().where(CandidateBidder.candidate_id == JobAssignment.candidate_id, CandidateBidder.user_id == uid))
        .order_by(JobAssignment.priority_score.desc().nullslast()).limit(50)).all()
    recent = utcnow() - timedelta(hours=24)
    urgent = [assignment_out(db, a, names) for a in available
              if (a.priority_score or 0) >= 85 and a.posting.first_seen_at >= recent]
    pol = policy(actor.org)
    target = (actor.membership.daily_target if actor.membership else None) or pol["daily_target_default"]
    done_today = db.scalar(select(func.count()).select_from(Application).where(
        Application.bidder_id == uid, Application.submission.is_not(None), Application.applied_at >= today)) or 0
    deadlines = sorted((i for i in items if i["due_at"] and i["status"] != "completed"), key=lambda i: i["due_at"])
    return {"items": items, "available": [assignment_out(db, a, names) for a in available], "urgent": urgent,
            "deadlines": deadlines[:10], "counts": assignments.workspace_counts(db, actor.org_id, uid),
            "today": {"submitted": done_today, "target": target}}


# --- Opportunities across candidates ------------------------------------------------------------

@router.get("/jobs/{posting_id}/matches")
def job_matches(posting_id: int, actor: StaffActor, db: DB) -> list[dict[str, Any]]:
    """One vacancy scored independently for every candidate the user may see."""
    rows = db.execute(select(JobMatch, Candidate).join(Candidate, Candidate.id == JobMatch.candidate_id).where(
        JobMatch.posting_id == posting_id, visible_candidates(actor)).order_by(
        JobMatch.priority_score.desc().nullslast())).all()
    apps = {cid: (aid, st) for aid, cid, st in db.execute(select(Application.id, Application.candidate_id,
                                                                 Application.status).where(
        Application.posting_id == posting_id))}
    active = {cid: (aid, st, b) for aid, cid, st, b in db.execute(select(
        JobAssignment.id, JobAssignment.candidate_id, JobAssignment.status, JobAssignment.bidder_id).where(
        JobAssignment.posting_id == posting_id, JobAssignment.status.in_(assignments.OPEN_WORK + ("unassigned",))))}
    return [{"candidate_id": c.id, "label": c.label, "internal_ref": c.internal_ref, "eligibility": m.eligibility,
             "fit_score": m.fit_score, "confidence_label": m.confidence_label, "priority_label": m.priority_label,
             "priority_score": m.priority_score, "missing_required": m.missing_required[:5],
             "application": {"id": apps[c.id][0], "status": apps[c.id][1]} if c.id in apps else None,
             "assignment": {"id": active[c.id][0], "status": active[c.id][1], "bidder_id": active[c.id][2]}
             if c.id in active else None} for m, c in rows]


# --- Applications (team) ------------------------------------------------------------------------

@router.get("/applications")
def team_applications(actor: CurrentActor, db: DB, status: str | None = None, candidate_id: int | None = None,
                      bidder_id: int | None = None, q: str | None = None, mine: bool = False,
                      limit: int = 300) -> dict[str, Any]:
    """Applications the user may see, for the Kanban board and the searchable table."""
    query = (select(Application).options(selectinload(Application.events), selectinload(Application.interviews))
             .join(Candidate, Candidate.id == Application.candidate_id).where(visible_candidates(actor)))
    if actor.role == "bidder":
        query = query.where(Application.bidder_id == actor.user.id)
    if mine:
        query = query.where(Application.bidder_id == actor.user.id)
    if status:
        query = query.where(Application.status.in_(status.split(",")))
    if candidate_id:
        query = query.where(Application.candidate_id == candidate_id)
    if bidder_id:
        query = query.where(Application.bidder_id == bidder_id)
    if q:
        like = f"%{q.lower()}%"
        query = query.where(or_(func.lower(Application.job_title).like(like),
                                func.lower(Application.company_name).like(like)))
    apps = db.scalars(query.order_by(Application.updated_at.desc()).limit(min(limit, 1000))).all()
    names = _names(db)
    labels = dict(db.execute(select(Candidate.id, Candidate.label)).all())
    return {"statuses": APPLICATION_STATUSES,
            "items": [{**application_out(a), "bidder": names.get(a.bidder_id) if a.bidder_id else None,
                       "candidate_label": labels.get(a.candidate_id)} for a in apps]}


def _application(db: DB, actor: Actor, application_id: int, need: str) -> Application:
    a = db.get(Application, application_id)
    if a is None:
        raise HTTPException(404, "Application not found")
    require_candidate(db, actor, a.candidate_id, need if need != "review" else "view")
    if actor.role == "bidder" and a.bidder_id not in (None, actor.user.id):
        raise HTTPException(404, "Application not found")
    if need == "review" and actor.role not in ("manager", "reviewer"):
        raise HTTPException(403, "Only reviewers and managers can review applications")
    return a


class StatusIn(BaseModel):
    status: str
    note: str | None = Field(None, max_length=500)


@router.post("/applications/{application_id}/status")
def set_status(application_id: int, body: StatusIn, actor: CurrentActor, db: DB) -> dict[str, Any]:
    a = _application(db, actor, application_id, "work")
    try:
        change_status(db, a, body.status, body.note, actor_id=actor.user.id, policy=policy(actor.org))
    except ApplicationError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(a)
    return application_out(a)


class SubmitIn(BaseModel):
    confirmed: Literal[True]  # the person confirms the application was really submitted
    method: Literal["employer_site", "email", "referral", "recruiter", "other"]
    reference: str | None = Field(None, max_length=200)
    submitted_at: datetime | None = None
    note: str | None = Field(None, max_length=500)


@router.post("/applications/{application_id}/submit")
def submit(application_id: int, body: SubmitIn, actor: CurrentActor, db: DB) -> dict[str, Any]:
    """Record that the application was submitted on the employer's site (by the candidate or their authorized
    representative). JobRadar never submits anything itself."""
    a = _application(db, actor, application_id, "work")
    try:
        change_status(db, a, "applied", body.note, actor_id=actor.user.id, policy=policy(actor.org),
                      submission=Submission(method=body.method, reference=body.reference, note=body.note,
                                            submitted_at=body.submitted_at))
    except ApplicationError as exc:
        raise HTTPException(422, str(exc)) from exc
    audit(db, actor, "application", "submitted", "application", a.id, method=body.method)
    db.commit()
    db.refresh(a)
    return application_out(a)


class ExternalIn(BaseModel):
    candidate_id: int
    company_name: str = Field(min_length=1, max_length=200)
    job_title: str = Field(min_length=1, max_length=300)
    application_url: str | None = Field(None, max_length=1000)
    notes: str | None = Field(None, max_length=5000)
    submitted: SubmitIn | None = None
    allow_similar: bool = False


@router.post("/applications/external", status_code=201)
def record_external(body: ExternalIn, actor: CurrentActor, db: DB) -> dict[str, Any]:
    """Record an application made outside JobRadar so it is tracked and protected from duplicates."""
    from app.applications.service import create_application

    c = require_candidate(db, actor, body.candidate_id, "work")
    if body.application_url:
        from app.core.security import UnsafeURLError, validate_public_url

        try:
            validate_public_url(body.application_url, resolve=False)
        except UnsafeURLError as exc:
            raise HTTPException(422, f"Application link rejected: {exc}") from exc
    try:
        a = create_application(db, c, None, status="preparing", company_name=body.company_name,
                               job_title=body.job_title, application_url=body.application_url, notes=body.notes,
                               actor_id=actor.user.id, bidder_id=actor.user.id if actor.role == "bidder" else None,
                               allow_similar_external=body.allow_similar)
        if body.submitted:
            change_status(db, a, "applied", body.submitted.note, actor_id=actor.user.id, policy=None,
                          submission=Submission(method=body.submitted.method, reference=body.submitted.reference,
                                                note=body.submitted.note, submitted_at=body.submitted.submitted_at))
    except DuplicateApplication as exc:
        db.commit()  # keep the duplicate-attempt count
        raise HTTPException(409, {"message": str(exc), "existing_id": exc.existing.id}) from exc
    except ApplicationError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(a)
    return application_out(a)


# --- Quality reviews ----------------------------------------------------------------------------

@router.get("/reviews")
def reviews(actor: ReviewerActor, db: DB, state: Literal["pending", "done", "low_quality"] = "pending",
            limit: int = 200) -> list[dict[str, Any]]:
    q = (select(Application).join(Candidate, Candidate.id == Application.candidate_id)
         .where(Application.organization_id == actor.org_id))  # demo data is excluded from analytics only
    if state == "pending":
        q = q.where(Application.status == "awaiting_review")
    elif state == "low_quality":
        q = q.where(Application.quality_score < float(policy(actor.org)["low_quality_threshold"]))
    else:
        q = q.where(exists().where(ApplicationReview.application_id == Application.id))
    names = _names(db)
    labels = dict(db.execute(select(Candidate.id, Candidate.label)).all())
    out = []
    for a in db.scalars(q.order_by(Application.updated_at.desc()).limit(min(limit, 500))):
        last = db.scalar(select(ApplicationReview).where(ApplicationReview.application_id == a.id)
                         .order_by(ApplicationReview.id.desc()))
        out.append({**application_out(a), "bidder": names.get(a.bidder_id) if a.bidder_id else None,
                    "candidate_label": labels.get(a.candidate_id),
                    "last_review": None if last is None else {"decision": last.decision, "score": last.score,
                                                              "comments": last.comments, "at": iso(last.created_at),
                                                              "reviewer": names.get(last.reviewer_id or -1)}})
    return out


@router.get("/applications/{application_id}/quality")
def application_quality(application_id: int, actor: CurrentActor, db: DB) -> dict[str, Any]:
    a = _application(db, actor, application_id, "view")
    reviews_ = db.scalars(select(ApplicationReview).where(ApplicationReview.application_id == a.id)
                          .order_by(ApplicationReview.id)).all()
    names = _names(db)
    return {"current": a.quality, "quality_score": a.quality_score, "preview": quality.evaluate(db, a, policy(actor.org)),
            "review_status": a.review_status,
            "reviews": [{"id": r.id, "kind": r.kind, "decision": r.decision, "score": r.score, "scores": r.scores,
                         "comments": r.comments, "evidence": r.evidence, "reasons": r.reasons,
                         "reviewer": names.get(r.reviewer_id or -1), "at": iso(r.created_at)} for r in reviews_]}


class ReviewIn(BaseModel):
    decision: Literal["approve", "request_changes", "override"]
    comments: str | None = Field(None, max_length=5000)
    scores: dict[str, float] = Field(default_factory=dict)  # optional per-dimension scores 0-100
    score: float | None = Field(None, ge=0, le=100)  # override: the corrected total
    evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


@router.post("/applications/{application_id}/review", status_code=201)
def review(application_id: int, body: ReviewIn, actor: ReviewerActor, db: DB) -> dict[str, Any]:
    a = _application(db, actor, application_id, "review")
    if a.bidder_id == actor.user.id:
        raise HTTPException(403, "You cannot review your own application")
    if any(not 0 <= v <= 100 for v in body.scores.values()):
        raise HTTPException(422, "Scores are between 0 and 100")
    pol = policy(actor.org)
    if body.decision == "override":
        if not actor.is_manager:
            raise HTTPException(403, "Only managers can override quality scores")
        if body.score is None or not body.comments:
            raise HTTPException(422, "An override needs the corrected score and a reason")
        a.quality = {**(a.quality or {}), "override": {"score": body.score, "by": actor.user.id,
                                                       "reason": body.comments, "at": utcnow().isoformat(),
                                                       "previous": a.quality_score}}
        a.quality_score = body.score
        decision = "override"
    elif body.decision == "approve":
        if a.status != "awaiting_review" and a.review_status not in ("required", "changes_requested"):
            pass  # post-submission sample review: record it without changing the status
        a.review_status, a.reviewer_id = "approved", actor.user.id
        decision = "approved"
        try:
            if a.status == "awaiting_review":
                change_status(db, a, "ready_to_apply", "Approved by reviewer", actor_id=actor.user.id, policy=pol,
                              via_review=True)
        except ApplicationError as exc:
            raise HTTPException(422, str(exc)) from exc
    else:
        if not body.comments:
            raise HTTPException(422, "Explain what needs to be corrected")
        a.review_status, a.reviewer_id = "changes_requested", actor.user.id
        a.rework_count += 1
        decision = "changes_requested"
        if a.status in ("awaiting_review", "ready_to_apply"):
            change_status(db, a, "preparing", "Corrections requested", actor_id=actor.user.id, policy=pol,
                          via_review=True)
    total = body.score if body.score is not None else (
        round(sum(body.scores.values()) / len(body.scores), 1) if body.scores else None)
    r = ApplicationReview(organization_id=actor.org_id, application_id=a.id, reviewer_id=actor.user.id,
                          kind="override" if decision == "override" else (
                              "post_submission" if a.submission else "pre_submission"),
                          decision=decision, scores=body.scores, score=total,
                          reasons=(a.quality or {}).get("review_reasons", []), comments=body.comments,
                          evidence=body.evidence)
    db.add(r)
    db.flush()
    audit(db, actor, "review", decision, "application", a.id, score=total)
    notify.review_completed(db, a, decision, r.id)
    db.commit()
    db.refresh(a)
    return application_out(a)


# --- Interviews ---------------------------------------------------------------------------------

@router.get("/interviews")
def interviews(actor: CurrentActor, db: DB, upcoming: bool = True) -> list[dict[str, Any]]:
    q = (select(Interview, Application).join(Application, Application.id == Interview.application_id)
         .join(Candidate, Candidate.id == Application.candidate_id).where(visible_candidates(actor)))
    if actor.role == "bidder":
        q = q.where(Application.bidder_id == actor.user.id)
    if upcoming:
        q = q.where(Interview.scheduled_at >= utcnow() - timedelta(hours=2))
    labels = dict(db.execute(select(Candidate.id, Candidate.label)).all())
    return [{"id": i.id, "scheduled_at": iso(i.scheduled_at), "kind": i.kind, "notes": i.notes,
             "application_id": a.id, "job_title": a.job_title, "company_name": a.company_name,
             "candidate_id": a.candidate_id, "candidate_label": labels.get(a.candidate_id), "status": a.status}
            for i, a in db.execute(q.order_by(Interview.scheduled_at).limit(300)).all()]


# --- Analytics ----------------------------------------------------------------------------------

def _filters(start: datetime | None, end: datetime | None, **kw: Any) -> analytics.Filters:
    e = (as_utc(end) if end else None) or utcnow()
    s = (as_utc(start) if start else None) or e - timedelta(days=30)
    if s >= e:
        raise HTTPException(422, "start must be before end")
    return analytics.Filters(start=s, end=e, **kw)


@router.get("/analytics/overview")
def analytics_overview(actor: ManagerActor, db: DB, start: datetime | None = None, end: datetime | None = None,
                       candidate_id: int | None = None, bidder_id: int | None = None, company_id: int | None = None,
                       source_kind: str | None = None, role_family: str | None = None, status: str | None = None,
                       min_quality: float | None = None, max_quality: float | None = None,
                       min_match: float | None = None, max_match: float | None = None,
                       tz: str = "UTC") -> dict[str, Any]:
    assert actor.org is not None
    f = _filters(start, end, candidate_id=candidate_id, bidder_id=bidder_id, company_id=company_id,
                 source_kind=source_kind, role_family=role_family, status=status, min_quality=min_quality,
                 max_quality=max_quality, min_match=min_match, max_match=max_match)
    out = analytics.overview(db, actor.org, f, _tz(tz))
    out["role_families"] = analytics.ROLE_FAMILIES
    return out


def _tz(tz: str) -> str:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        ZoneInfo(tz)
        return tz
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"


@router.get("/analytics/report")
def analytics_report(actor: ManagerActor, db: DB, period: Literal["day", "week", "month"] = "week",
                     tz: str = "UTC") -> dict[str, Any]:
    assert actor.org is not None
    return analytics.report(db, actor.org, period, _tz(tz))


@router.get("/performance/me")
def my_performance(actor: StaffActor, db: DB, days: int = 30) -> dict[str, Any]:
    assert actor.org is not None
    f = _filters(utcnow() - timedelta(days=max(1, min(days, 365))), None, bidder_id=actor.user.id)
    apps = analytics._apps(db, actor.org.id, f)
    rows = [r for r in analytics.bidder_table(db, actor.org, f, apps) if r["bidder_id"] == actor.user.id]
    return {"range_days": days, "me": rows[0] if rows else None}


# --- Materials: outreach, interview prep, comparison, versions ----------------------------------

class ExtraMaterialIn(BaseModel):
    posting_id: int
    kind: Literal["outreach_draft", "interview_prep"]


@router.post("/candidates/{candidate_id}/materials", status_code=201)
def extra_material(candidate_id: int, body: ExtraMaterialIn, actor: StaffActor, db: DB) -> dict[str, Any]:
    from app.team import materials

    c = require_candidate(db, actor, candidate_id, "work")
    p = db.get(JobPosting, body.posting_id)
    if p is None:
        raise HTTPException(404, "Job not found")
    try:
        m = (materials.outreach_draft if body.kind == "outreach_draft" else materials.interview_prep)(db, c, p)
    except materials.MaterialError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.add(m)
    db.flush()
    materials.version_new_materials(db, [m], actor.user.id)
    db.commit()
    return material_out(m)


def _material(db: DB, actor: Actor, material_id: int) -> ApplicationMaterial:
    m = db.get(ApplicationMaterial, material_id)
    if m is None:
        raise HTTPException(404, "Material not found")
    require_candidate(db, actor, m.candidate_id, "view")
    return m


@router.get("/materials/{material_id}/compare")
def compare_material(material_id: int, actor: CurrentActor, db: DB) -> dict[str, Any]:
    from app.team import materials

    m = _material(db, actor, material_id)
    if m.kind != "tailored_resume":
        raise HTTPException(422, "Only tailored resumes have an original to compare with")
    return materials.comparison(m)


@router.get("/materials/{material_id}/versions")
def material_versions(material_id: int, actor: CurrentActor, db: DB) -> list[dict[str, Any]]:
    from app.team import materials

    m = _material(db, actor, material_id)
    return [material_out(x) for x in materials.versions(db, m.candidate_id, m.posting_id, m.kind)]


@router.get("/candidates/{candidate_id}/reusable-materials")
def reusable(candidate_id: int, posting_id: int, actor: StaffActor, db: DB) -> list[dict[str, Any]]:
    """Approved resumes already used for the same kind of role, to reuse instead of regenerating."""
    from app.team import materials

    c = require_candidate(db, actor, candidate_id, "work")
    p = db.get(JobPosting, posting_id)
    if p is None:
        raise HTTPException(404, "Job not found")
    return [material_out(m) for m in materials.reuse_candidates(db, c, p)]
