"""Job assignment engine: the team's work pool of candidate-job opportunities and who works on each.

Lifecycle: unassigned -> assigned (manager/auto) | claimed (bidder) -> in_progress -> awaiting_review ->
ready_to_apply -> completed; any open state -> released (returned or dropped) | expired (job closed/timed out).

Concurrency: every state change is a conditional UPDATE on the expected current state, so two bidders
claiming the same opportunity cannot both win; a partial unique index allows one active assignment per
candidate and vacancy.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import (
    ACTIVE_ASSIGNMENT_STATUSES,
    Application,
    AuditEvent,
    Candidate,
    CandidateBidder,
    JobAssignment,
    JobMatch,
    JobPosting,
    Organization,
    OrganizationMembership,
)
from app.team.policy import PRIORITY_ORDER, policy

OPEN_WORK = ("assigned", "claimed", "in_progress", "awaiting_review", "ready_to_apply")
NOT_STARTED = ("assigned", "claimed")


class AssignmentError(ValueError):
    pass


class AssignmentConflict(AssignmentError):
    """Someone else changed the assignment first (e.g. claimed it)."""


def log(db: Session, a: JobAssignment, actor_id: int | None, action: str, from_status: str | None,
        to_status: str | None, **details: Any) -> None:
    db.add(AuditEvent(organization_id=a.organization_id, actor_id=actor_id, category="assignment", action=action,
                      entity_type="job_assignment", entity_id=a.id,
                      details={"from": from_status, "to": to_status, "candidate_id": a.candidate_id,
                               "posting_id": a.posting_id, **details}, at=utcnow()))


def history(db: Session, assignment_id: int) -> list[AuditEvent]:
    return list(db.scalars(select(AuditEvent).where(AuditEvent.entity_type == "job_assignment",
                                                    AuditEvent.entity_id == assignment_id).order_by(AuditEvent.id)))


def _cas(db: Session, a: JobAssignment, expected: tuple[str, ...], values: dict[str, Any],
         bidder_id: Any = ...) -> bool:
    """Compare-and-set: apply `values` only if the row is still in one of `expected` states."""
    q = update(JobAssignment).where(JobAssignment.id == a.id, JobAssignment.status.in_(expected))
    if bidder_id is not ...:
        q = q.where(JobAssignment.bidder_id.is_(None) if bidder_id is None else JobAssignment.bidder_id == bidder_id)
    res = db.execute(q.values(**values, updated_at=utcnow()).execution_options(synchronize_session=False))
    ok = bool(getattr(res, "rowcount", 0))
    db.refresh(a)
    return ok


# --- Pool ---------------------------------------------------------------------------------------

def generate_pool(db: Session, org: Organization, *, now: datetime | None = None, limit: int = 500) -> int:
    """Add qualifying candidate-job matches to the unassigned pool (idempotent)."""
    pol = policy(org)
    now = now or utcnow()
    labels = PRIORITY_ORDER[PRIORITY_ORDER.index(pol["pool_min_priority"]):]
    since = now - timedelta(days=int(pol["pool_max_age_days"]))
    rows = db.execute(
        select(JobMatch, JobPosting.first_seen_at)
        .join(JobPosting, JobPosting.id == JobMatch.posting_id)
        .join(Candidate, Candidate.id == JobMatch.candidate_id)
        .where(Candidate.organization_id == org.id, Candidate.authorization_status == "authorized",
               Candidate.active.is_(True), JobMatch.priority_label.in_(labels),
               JobMatch.eligibility != "ineligible", JobMatch.dismissed.is_(False),
               JobPosting.status == "open", JobPosting.canonical_id.is_(None), JobPosting.first_seen_at >= since,
               ~exists().where(JobAssignment.candidate_id == JobMatch.candidate_id,
                               JobAssignment.posting_id == JobMatch.posting_id),
               ~exists().where(Application.candidate_id == JobMatch.candidate_id,
                               Application.posting_id == JobMatch.posting_id))
        .order_by(JobMatch.priority_score.desc().nullslast()).limit(limit)).all()
    added = 0
    for m, _seen in rows:
        if (m.priority_factors or {}).get("track_note"):
            continue  # a management role for an IC profile (or the reverse) is never pooled
        a = JobAssignment(organization_id=org.id, candidate_id=m.candidate_id, posting_id=m.posting_id,
                          match_id=m.id, status="unassigned", mode="pool", priority_score=m.priority_score,
                          fit_score=m.fit_score, created_at=now, updated_at=now)
        try:
            with db.begin_nested():
                db.add(a)
                db.flush()
        except IntegrityError:
            continue  # another worker pooled it concurrently
        log(db, a, None, "pooled", None, "unassigned", priority_label=m.priority_label)
        added += 1
    return added


def open_load(db: Session, org_id: int) -> Counter[int]:
    rows = db.execute(select(JobAssignment.bidder_id, func.count()).where(
        JobAssignment.organization_id == org_id, JobAssignment.status.in_(OPEN_WORK),
        JobAssignment.bidder_id.is_not(None)).group_by(JobAssignment.bidder_id)).all()
    return Counter({uid: n for uid, n in rows if uid is not None})


def _active_bidders(db: Session, org_id: int) -> set[int]:
    return set(db.scalars(select(OrganizationMembership.user_id).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.role == "bidder",
        OrganizationMembership.active.is_(True))))


def auto_assign(db: Session, org: Organization, *, now: datetime | None = None, limit: int = 200) -> list[JobAssignment]:
    """Give unassigned opportunities to the least-loaded authorized bidder, highest priority first."""
    pol = policy(org)
    if not pol["auto_assign"]:
        return []
    now = now or utcnow()
    cap = int(pol["max_open_per_bidder"])
    load = open_load(db, org.id)
    active = _active_bidders(db, org.id)
    bidders_for: dict[int, list[int]] = {}
    for cid, uid in db.execute(select(CandidateBidder.candidate_id, CandidateBidder.user_id).where(
            CandidateBidder.organization_id == org.id)):
        if uid in active:
            bidders_for.setdefault(cid, []).append(uid)
    out: list[JobAssignment] = []
    pool = db.scalars(select(JobAssignment).where(JobAssignment.organization_id == org.id,
                                                 JobAssignment.status == "unassigned")
                      .order_by(JobAssignment.priority_score.desc().nullslast(), JobAssignment.id).limit(limit)).all()
    for a in pool:
        options = [u for u in bidders_for.get(a.candidate_id, []) if load[u] < cap]
        if not options:
            continue
        uid = min(options, key=lambda u: (load[u], u))
        if _cas(db, a, ("unassigned",), {"status": "assigned", "bidder_id": uid, "mode": "auto",
                                          "assigned_at": now, "claim_expires_at": now + timedelta(
                                              hours=float(pol["claim_ttl_hours"]))}):
            load[uid] += 1
            log(db, a, None, "auto_assigned", "unassigned", "assigned", bidder_id=uid)
            out.append(a)
    if out:
        from app.team import notify

        for a in out:
            notify.assignment_given(db, a, reassigned=False)
    return out


# --- Actions ------------------------------------------------------------------------------------

def _is_candidate_bidder(db: Session, candidate_id: int, user_id: int) -> bool:
    return db.scalar(select(CandidateBidder.id).where(CandidateBidder.candidate_id == candidate_id,
                                                      CandidateBidder.user_id == user_id)) is not None


def claim(db: Session, a: JobAssignment, user_id: int, org: Organization) -> JobAssignment:
    """A bidder takes an available opportunity, or accepts one assigned to them. Atomic."""
    if not _is_candidate_bidder(db, a.candidate_id, user_id):
        raise AssignmentError("You are not assigned to this candidate")
    now = utcnow()
    ttl = timedelta(hours=float(policy(org)["claim_ttl_hours"]))
    if a.status == "assigned" and a.bidder_id == user_id:
        ok = _cas(db, a, ("assigned",), {"status": "claimed", "claimed_at": now, "claim_expires_at": now + ttl},
                  bidder_id=user_id)
    else:
        ok = _cas(db, a, ("unassigned",), {"status": "claimed", "bidder_id": user_id, "mode": "claim",
                                            "claimed_at": now, "assigned_at": now,
                                            "claim_expires_at": now + ttl}, bidder_id=None)
    if not ok:
        raise AssignmentConflict("Someone else already took this opportunity")
    log(db, a, user_id, "claimed", "unassigned", "claimed")
    return a


def assign(db: Session, a: JobAssignment, bidder_id: int, by: int, org: Organization,
           due_at: datetime | None = None) -> JobAssignment:
    """Manager assignment or reassignment. The bidder must be authorized for the candidate."""
    if bidder_id not in _active_bidders(db, org.id):
        raise AssignmentError("That person is not an active bidder in this organization")
    if not _is_candidate_bidder(db, a.candidate_id, bidder_id):
        raise AssignmentError("Assign the bidder to this candidate first (Candidates > Bidders)")
    if a.status not in ACTIVE_ASSIGNMENT_STATUSES:
        raise AssignmentError(f"This opportunity is {a.status}")
    previous_bidder, previous_status = a.bidder_id, a.status
    if previous_bidder == bidder_id:
        return a
    now = utcnow()
    values: dict[str, Any] = {"bidder_id": bidder_id, "mode": "manual", "assigned_by_id": by, "assigned_at": now,
                              "claim_expires_at": now + timedelta(hours=float(policy(org)["claim_ttl_hours"]))}
    if due_at is not None:
        values["due_at"] = due_at
    if previous_status == "unassigned":
        values["status"] = "assigned"
    if not _cas(db, a, (previous_status,), values, bidder_id=previous_bidder):
        raise AssignmentConflict("The opportunity changed while you were assigning it; reload and try again")
    if a.application_id:
        app = db.get(Application, a.application_id)
        if app is not None:
            app.bidder_id = bidder_id
    log(db, a, by, "reassigned" if previous_bidder else "assigned", previous_status, a.status,
        bidder_id=bidder_id, previous_bidder_id=previous_bidder)
    from app.team import notify

    notify.assignment_given(db, a, reassigned=previous_bidder is not None, previous_bidder_id=previous_bidder)
    return a


def start(db: Session, a: JobAssignment, user_id: int) -> Application:
    """Begin work: creates (or links) the candidate's application in 'preparing'."""
    from app.applications.service import DuplicateApplication, change_status, create_application

    if a.bidder_id != user_id:
        raise AssignmentError("Claim this opportunity before starting work on it")
    if a.status in NOT_STARTED:
        if not _cas(db, a, NOT_STARTED, {"status": "in_progress", "started_at": utcnow(),
                                         "claim_expires_at": None}, bidder_id=user_id):
            raise AssignmentConflict("This opportunity is no longer yours")
        log(db, a, user_id, "started", "claimed", "in_progress")
    elif a.status not in ("in_progress", "awaiting_review", "ready_to_apply"):
        raise AssignmentError(f"This opportunity is {a.status}")
    c = db.get(Candidate, a.candidate_id)
    assert c is not None
    try:
        app = create_application(db, c, a.posting, status="shortlisted", actor_id=user_id, bidder_id=user_id)
    except DuplicateApplication as exc:
        if exc.existing.bidder_id not in (None, user_id):
            raise AssignmentError(str(exc)) from exc
        app = exc.existing
    app.bidder_id = user_id
    app.assigned_at = app.assigned_at or a.assigned_at
    if a.application_id != app.id:
        a.application_id = app.id
    if app.status == "draft" and app.draft_stage in (None, "shortlisted"):
        change_status(db, app, "preparing", actor_id=user_id)
    return app


def release(db: Session, a: JobAssignment, user_id: int, reason: str, *, drop: bool = False) -> JobAssignment:
    """Give work back. Bidders return it to the pool; managers may drop it (`drop`) so it is not pooled again."""
    if a.status not in ACTIVE_ASSIGNMENT_STATUSES:
        raise AssignmentError(f"This opportunity is already {a.status}")
    prev = a.status
    if drop:
        ok = _cas(db, a, ACTIVE_ASSIGNMENT_STATUSES, {"status": "released", "released_reason": reason[:300],
                                                      "claim_expires_at": None})
    else:
        ok = _cas(db, a, OPEN_WORK, {"status": "unassigned", "bidder_id": None, "mode": "pool",
                                     "released_reason": reason[:300], "claim_expires_at": None})
    if not ok:
        raise AssignmentConflict("The opportunity changed; reload and try again")
    log(db, a, user_id, "dropped" if drop else "released", prev, a.status, reason=reason[:300])
    return a


def expire(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Claims not started in time return to the pool; opportunities whose job closed expire."""
    now = now or utcnow()
    stats = {"claims_expired": 0, "jobs_closed": 0}
    for a in db.scalars(select(JobAssignment).where(JobAssignment.status.in_(NOT_STARTED),
                                                    JobAssignment.claim_expires_at < now)).all():
        prev_bidder = a.bidder_id
        if _cas(db, a, NOT_STARTED, {"status": "unassigned", "bidder_id": None, "mode": "pool",
                                     "claim_expires_at": None, "released_reason": "Not started in time"}):
            log(db, a, None, "claim_expired", "claimed", "unassigned", previous_bidder_id=prev_bidder)
            stats["claims_expired"] += 1
    closed = db.scalars(select(JobAssignment).join(JobPosting, JobPosting.id == JobAssignment.posting_id).where(
        JobAssignment.status.in_(("unassigned", "assigned", "claimed")), JobPosting.status == "closed")).all()
    for a in closed:
        if _cas(db, a, ("unassigned", "assigned", "claimed"), {"status": "expired",
                                                                "released_reason": "The job was closed"}):
            log(db, a, None, "expired", None, "expired", reason="job closed")
            stats["jobs_closed"] += 1
    return stats


def stale(db: Session, org: Organization, *, now: datetime | None = None) -> list[JobAssignment]:
    now = now or utcnow()
    cutoff = now - timedelta(hours=float(policy(org)["stale_after_hours"]))
    return list(db.scalars(select(JobAssignment).where(
        JobAssignment.organization_id == org.id, JobAssignment.status.in_(("in_progress", "ready_to_apply")),
        JobAssignment.updated_at < cutoff)))


# --- Keeping assignments in step with applications ----------------------------------------------

_FROM_APPLICATION = {"preparing": "in_progress", "awaiting_review": "awaiting_review",
                     "ready_to_apply": "ready_to_apply"}


def sync_from_application(db: Session, app: Application) -> None:
    if app.posting_id is None:
        return
    a = db.scalar(select(JobAssignment).where(JobAssignment.candidate_id == app.candidate_id,
                                              JobAssignment.posting_id == app.posting_id,
                                              JobAssignment.status.in_(ACTIVE_ASSIGNMENT_STATUSES)))
    if a is None:
        return
    from app.applications.states import phase

    target: str | None = _FROM_APPLICATION.get(phase(app))
    extra: dict[str, Any] = {}
    if app.submission is not None or app.status == "submitted":
        target, extra = "completed", {"completed_at": utcnow()}
    elif app.status in ("withdrawn", "closed", "rejected"):
        target, extra = "released", {"released_reason": f"Application {app.status}"}
    if target and target != a.status:
        prev = a.status
        if _cas(db, a, (prev,), {"status": target, "application_id": app.id, **extra}):
            log(db, a, app.bidder_id, "status", prev, target, application_id=app.id)


def workspace_counts(db: Session, org_id: int, user_id: int) -> dict[str, int]:
    rows = db.execute(select(JobAssignment.status, func.count()).where(
        JobAssignment.organization_id == org_id, JobAssignment.bidder_id == user_id).group_by(
        JobAssignment.status)).all()
    out = {s: n for s, n in rows}
    out["available"] = db.scalar(select(func.count()).select_from(JobAssignment).where(
        JobAssignment.organization_id == org_id, JobAssignment.status == "unassigned",
        exists().where(and_(CandidateBidder.candidate_id == JobAssignment.candidate_id,
                            CandidateBidder.user_id == user_id)))) or 0
    return out
