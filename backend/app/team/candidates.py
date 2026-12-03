"""Candidate helpers for teams: internal IDs, bidder access, consent and completeness comparison."""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import (
    ACTIVE_ASSIGNMENT_STATUSES,
    Candidate,
    CandidateBidder,
    JobAssignment,
    OrganizationMembership,
)


def next_internal_ref(db: Session, org_id: int | None) -> str:
    n = db.scalar(select(func.count()).select_from(Candidate).where(Candidate.organization_id == org_id)) or 0
    while True:
        n += 1
        ref = f"CAND-{n:04d}"
        if db.scalar(select(Candidate.id).where(Candidate.organization_id == org_id,
                                                Candidate.internal_ref == ref)) is None:
            return ref


def bidder_ids(db: Session, candidate_id: int) -> list[int]:
    return list(db.scalars(select(CandidateBidder.user_id).where(CandidateBidder.candidate_id == candidate_id)
                           .order_by(CandidateBidder.id)))


def set_bidders(db: Session, c: Candidate, user_ids: list[int], by: int | None) -> tuple[list[int], list[int]]:
    """Replace the candidate's bidders. Only active bidder members of the same organization qualify.
    Removed bidders lose their open assignments for this candidate (returned to the pool)."""
    valid = set(db.scalars(select(OrganizationMembership.user_id).where(
        OrganizationMembership.organization_id == c.organization_id, OrganizationMembership.role == "bidder",
        OrganizationMembership.active.is_(True), OrganizationMembership.user_id.in_(user_ids or [-1]))))
    bad = set(user_ids) - valid
    if bad:
        raise ValueError(f"Not active bidders in this organization: {sorted(bad)}")
    current = set(bidder_ids(db, c.id))
    added, removed = sorted(valid - current), sorted(current - valid)
    for uid in added:
        db.add(CandidateBidder(organization_id=c.organization_id, candidate_id=c.id, user_id=uid, assigned_by_id=by))
    if removed:
        for row in db.scalars(select(CandidateBidder).where(CandidateBidder.candidate_id == c.id,
                                                            CandidateBidder.user_id.in_(removed))):
            db.delete(row)
        release_open_work(db, candidate_id=c.id, bidder_ids=removed, reason="Bidder removed from candidate")
    db.flush()
    return added, removed


def release_open_work(db: Session, *, candidate_id: int | None = None, bidder_ids: list[int] | None = None,
                      reason: str) -> int:
    """Return open assignments to the unassigned pool (keeps history in audit/assignment events)."""
    q = update(JobAssignment).where(JobAssignment.status.in_(
        ("assigned", "claimed", "in_progress", "awaiting_review", "ready_to_apply")))
    if candidate_id is not None:
        q = q.where(JobAssignment.candidate_id == candidate_id)
    if bidder_ids is not None:
        q = q.where(JobAssignment.bidder_id.in_(bidder_ids))
    res = db.execute(q.values(status="unassigned", bidder_id=None, mode="pool", released_reason=reason[:300],
                              claim_expires_at=None, updated_at=utcnow()))
    return int(getattr(res, "rowcount", 0) or 0)


def set_authorization(db: Session, c: Candidate, status: str, note: str | None) -> None:
    """Record consent, or revoke it: revocation removes the candidate from matching, the work pool and
    bidders' view immediately."""
    if status not in ("pending", "authorized", "revoked"):
        raise ValueError("authorization_status must be pending, authorized or revoked")
    now = utcnow()
    c.authorization_status = status
    if note is not None:
        c.consent_note = note[:2000]
    if status == "authorized":
        c.consent_at, c.consent_revoked_at = now, None
    elif status == "revoked":
        c.consent_revoked_at = now
        db.execute(update(JobAssignment).where(JobAssignment.candidate_id == c.id,
                                               JobAssignment.status.in_(ACTIVE_ASSIGNMENT_STATUSES))
                   .values(status="released", released_reason="Candidate authorization revoked",
                           updated_at=now))


def completeness(db: Session, c: Candidate) -> dict[str, Any]:
    from app.candidates.autofill import readiness

    r = readiness(db, c)
    return {"score": r["score"], "missing": [k["label"] for k in r["checks"] if not k["done"]]}
