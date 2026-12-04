"""Team administration: members and roles, candidate authorization and bidder access, policies, audit log,
in-app notifications, and (for super admins) organizations."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, or_, select

from app.api.deps import DB, AdminUser, CurrentActor, ManagerActor, ReviewerActor
from app.api.serializers import candidate_out, iso
from app.core.security import hash_password
from app.models import (
    AuditEvent,
    AuthSession,
    Candidate,
    Notification,
    Organization,
    OrganizationMembership,
    User,
)
from app.team.access import ROLE_PERMS, audit, create_organization, require_candidate, visible_candidates
from app.team.candidates import bidder_ids, completeness, release_open_work, set_authorization, set_bidders
from app.team.policy import policy, validate_update

router = APIRouter(tags=["team"])

Role = Literal["manager", "bidder", "reviewer", "candidate"]

NAV = {
    "manager": ["overview", "tracker", "actions", "operations", "candidates", "opportunities", "assignments",
                "applications", "team", "reviews", "interviews", "analytics", "watchlist", "notifications",
                "settings"],
    "reviewer": ["tracker", "actions", "reviews", "applications", "candidates", "interviews", "notifications"],
    "bidder": ["workspace", "actions", "my-candidates", "my-opportunities", "my-applications", "my-performance",
               "notifications"],
    "candidate": ["my-profile", "my-applications", "actions", "interviews", "notifications"],
}


def _member_out(m: OrganizationMembership, u: User) -> dict[str, Any]:
    return {"user_id": u.id, "email": u.email, "display_name": u.display_name or u.email.split("@")[0],
            "role": m.role, "active": m.active and u.is_active is not False, "daily_target": m.daily_target,
            "preferences": m.preferences or {}, "created_at": iso(m.created_at)}


# --- Me -----------------------------------------------------------------------------------------

@router.get("/team/me")
def me(actor: CurrentActor, db: DB) -> dict[str, Any]:
    orgs = db.execute(select(Organization.id, Organization.name, OrganizationMembership.role).join(
        OrganizationMembership, OrganizationMembership.organization_id == Organization.id).where(
        OrganizationMembership.user_id == actor.user.id, OrganizationMembership.active.is_(True))).all()
    role = actor.role or "none"
    linked = db.scalar(select(Candidate.id).where(Candidate.user_id == actor.user.id,
                                                  Candidate.organization_id == actor.org_id))
    unread = db.scalar(select(func.count()).select_from(Notification).where(
        Notification.user_id == actor.user.id, Notification.read_at.is_(None))) or 0
    return {"user": {"id": actor.user.id, "email": actor.user.email,
                     "display_name": actor.user.display_name or actor.user.email.split("@")[0],
                     "is_super_admin": actor.is_super},
            "organization": {"id": actor.org.id, "name": actor.org.name} if actor.org else None,
            "role": role, "permissions": sorted(ROLE_PERMS.get(role, frozenset())),
            "nav": NAV.get(role, []), "organizations": [{"id": i, "name": n, "role": r} for i, n, r in orgs],
            "candidate_id": linked, "unread_notifications": unread}


class PrefsIn(BaseModel):
    email: bool = False
    muted: list[str] = Field(default_factory=list, max_length=30)


@router.put("/team/me/preferences")
def set_preferences(body: PrefsIn, actor: CurrentActor, db: DB) -> dict[str, Any]:
    if actor.membership is None:
        raise HTTPException(400, "No membership in this organization")
    actor.membership.preferences = body.model_dump()
    db.commit()
    return actor.membership.preferences


# --- Members ------------------------------------------------------------------------------------

@router.get("/team/members")
def list_members(actor: ReviewerActor, db: DB) -> list[dict[str, Any]]:
    rows = db.execute(select(OrganizationMembership, User).join(User, User.id == OrganizationMembership.user_id)
                      .where(OrganizationMembership.organization_id == actor.org_id)
                      .order_by(OrganizationMembership.role, User.email)).all()
    from app.team.assignments import open_load

    load = open_load(db, actor.org_id) if actor.org_id else {}
    out = []
    for m, u in rows:
        item = _member_out(m, u)
        item["open_assignments"] = load.get(u.id, 0)
        out.append(item)
    from app.models import CandidateBidder

    pairs = db.execute(select(CandidateBidder.user_id, CandidateBidder.candidate_id).where(
        CandidateBidder.organization_id == actor.org_id)).all()
    by_user: dict[int, list[int]] = {}
    for uid, cid in pairs:
        by_user.setdefault(uid, []).append(cid)
    for item in out:
        item["candidate_ids"] = by_user.get(item["user_id"], [])
    return out


class MemberIn(BaseModel):
    email: str = Field(max_length=320)
    display_name: str | None = Field(None, max_length=120)
    role: Role
    password: str | None = Field(None, min_length=12, max_length=200)
    daily_target: int | None = Field(None, ge=0, le=500)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or len(v) < 5:
            raise ValueError("Enter a valid email address")
        return v


@router.post("/team/members", status_code=201)
def add_member(body: MemberIn, actor: ManagerActor, db: DB) -> dict[str, Any]:
    """Invite a person by email with their own password. Each person signs in with their own account; passwords
    are never shared. An existing account is added to the team without changing its password."""
    user = db.scalar(select(User).where(User.email == body.email))
    if user is None:
        if not body.password:
            raise HTTPException(422, "Set an initial password (at least 12 characters) for the new account")
        user = User(email=body.email, password_hash=hash_password(body.password), display_name=body.display_name)
        db.add(user)
        db.flush()
    elif db.scalar(select(OrganizationMembership.id).where(OrganizationMembership.user_id == user.id,
                                                           OrganizationMembership.organization_id == actor.org_id)):
        raise HTTPException(409, "This person is already a member")
    m = OrganizationMembership(organization_id=actor.org_id, user_id=user.id, role=body.role,
                               daily_target=body.daily_target, invited_by_id=actor.user.id)
    db.add(m)
    audit(db, actor, "member", "added", "user", user.id, role=body.role, email=body.email)
    db.commit()
    return _member_out(m, user)


class MemberPatch(BaseModel):
    role: Role | None = None
    active: bool | None = None
    daily_target: int | None = Field(None, ge=0, le=500)
    display_name: str | None = Field(None, max_length=120)


def _membership(db: DB, actor: Any, user_id: int) -> tuple[OrganizationMembership, User]:
    row = db.execute(select(OrganizationMembership, User).join(User, User.id == OrganizationMembership.user_id)
                     .where(OrganizationMembership.organization_id == actor.org_id,
                            OrganizationMembership.user_id == user_id)).first()
    if row is None:
        raise HTTPException(404, "Member not found")
    return row[0], row[1]


def _other_managers(db: DB, org_id: int | None, user_id: int) -> int:
    return db.scalar(select(func.count()).select_from(OrganizationMembership).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.role == "manager",
        OrganizationMembership.active.is_(True), OrganizationMembership.user_id != user_id)) or 0


@router.patch("/team/members/{user_id}")
def update_member(user_id: int, body: MemberPatch, actor: ManagerActor, db: DB) -> dict[str, Any]:
    m, u = _membership(db, actor, user_id)
    data = body.model_dump(exclude_unset=True)
    losing_manager = m.role == "manager" and (data.get("role", "manager") != "manager" or data.get("active") is False)
    if losing_manager and not _other_managers(db, actor.org_id, user_id):
        raise HTTPException(409, "The organization needs at least one active manager")
    if "role" in data and data["role"] != m.role:
        audit(db, actor, "member", "role_changed", "user", u.id, old=m.role, new=data["role"])
        if m.role == "bidder":
            release_open_work(db, bidder_ids=[u.id], reason="Bidder role removed")
        m.role = data["role"]
    if "active" in data and data["active"] != m.active:
        m.active = bool(data["active"])
        audit(db, actor, "member", "activated" if m.active else "deactivated", "user", u.id)
        if not m.active:
            release_open_work(db, bidder_ids=[u.id], reason="Member deactivated")
            db.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
    if "daily_target" in data:
        m.daily_target = data["daily_target"]
    if "display_name" in data:
        u.display_name = data["display_name"]
    db.commit()
    return _member_out(m, u)


class PasswordIn(BaseModel):
    password: str = Field(min_length=12, max_length=200)


@router.post("/team/members/{user_id}/reset-password")
def reset_password(user_id: int, body: PasswordIn, actor: ManagerActor, db: DB) -> dict[str, bool]:
    m, u = _membership(db, actor, user_id)
    others = db.scalar(select(func.count()).select_from(OrganizationMembership).where(
        OrganizationMembership.user_id == u.id, OrganizationMembership.organization_id != actor.org_id)) or 0
    if others or u.is_admin:
        raise HTTPException(403, "This account belongs to other organizations; the person must change it themselves")
    u.password_hash = hash_password(body.password)
    db.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
    audit(db, actor, "member", "password_reset", "user", u.id)
    db.commit()
    return {"ok": True}


@router.delete("/team/members/{user_id}", status_code=204)
def remove_member(user_id: int, actor: ManagerActor, db: DB) -> None:
    """Remove a person from the team. If they belong to no other organization their account is deleted;
    their past activity stays attributed by ID in history and audit records."""
    if user_id == actor.user.id:
        raise HTTPException(409, "You cannot remove yourself")
    m, u = _membership(db, actor, user_id)
    if m.role == "manager" and not _other_managers(db, actor.org_id, user_id):
        raise HTTPException(409, "The organization needs at least one active manager")
    release_open_work(db, bidder_ids=[u.id], reason="Member removed")
    from app.models import CandidateBidder

    db.execute(delete(CandidateBidder).where(CandidateBidder.user_id == u.id,
                                             CandidateBidder.organization_id == actor.org_id))
    db.delete(m)
    db.flush()
    remaining = db.scalar(select(func.count()).select_from(OrganizationMembership).where(
        OrganizationMembership.user_id == u.id)) or 0
    audit(db, actor, "member", "removed", "user", u.id, account_deleted=not remaining and not u.is_admin)
    if not remaining and not u.is_admin:
        for c in db.scalars(select(Candidate).where(Candidate.user_id == u.id)):
            c.user_id = None
        db.delete(u)
    db.commit()


# --- Candidates (team view) ---------------------------------------------------------------------

@router.get("/team/candidates")
def team_candidates(actor: CurrentActor, db: DB, q: str | None = None,
                    authorization_status: str | None = None, active: bool | None = None,
                    bidder_id: int | None = None, min_readiness: int | None = None) -> list[dict[str, Any]]:
    """Search, filter and check completeness of candidate profiles."""
    from app.models import CandidateBidder

    query = select(Candidate).where(visible_candidates(actor), Candidate.is_demo.is_(False))
    if q:
        like = f"%{q.lower()}%"
        query = query.where(or_(func.lower(Candidate.label).like(like), func.lower(Candidate.internal_ref).like(like),
                                func.lower(Candidate.headline).like(like)))
    if authorization_status:
        query = query.where(Candidate.authorization_status == authorization_status)
    if active is not None:
        query = query.where(Candidate.active.is_(active))
    if bidder_id:
        query = query.where(Candidate.id.in_(select(CandidateBidder.candidate_id).where(
            CandidateBidder.user_id == bidder_id)))
    out = []
    for c in db.scalars(query.order_by(Candidate.id)):
        comp = completeness(db, c)
        if min_readiness is not None and comp["score"] < min_readiness:
            continue
        out.append({**candidate_out(c, full=False), "readiness": comp["score"], "missing": comp["missing"],
                    "bidder_ids": bidder_ids(db, c.id), "skills_count": len(c.skills),
                    "experience_count": len(c.experiences)})
    return out


@router.get("/team/candidates/compare")
def compare_candidates(actor: CurrentActor, db: DB, ids: Annotated[str, Query(max_length=200)]) -> dict[str, Any]:
    """Side-by-side comparison of up to 6 profiles."""
    try:
        wanted = [int(x) for x in ids.split(",") if x.strip()][:6]
    except ValueError as exc:
        raise HTTPException(422, "ids must be a comma-separated list of numbers") from exc
    rows = []
    for cid in wanted:
        c = require_candidate(db, actor, cid, "view")
        approved = sorted(s.skill for s in c.skills if s.approved)
        rows.append({"id": c.id, "label": c.label, "internal_ref": c.internal_ref, "headline": c.headline,
                     "years_experience": c.years_experience, "target_seniority": c.target_seniority,
                     "desired_roles": c.desired_roles, "work_arrangements": c.work_arrangements,
                     "work_authorizations": c.work_authorizations, "preferred_countries": c.preferred_countries,
                     "salary_min": c.salary_min, "salary_currency": c.salary_currency,
                     "approved_skills": approved, "readiness": completeness(db, c)["score"],
                     "authorization_status": c.authorization_status})
    common = set.intersection(*(set(r["approved_skills"]) for r in rows)) if rows else set()
    return {"candidates": rows, "common_skills": sorted(common)}


class CandidateAdminIn(BaseModel):
    internal_ref: str | None = Field(None, max_length=40)
    authorization_status: Literal["pending", "authorized", "revoked"] | None = None
    consent_note: str | None = Field(None, max_length=2000)
    active: bool | None = None
    daily_target: int | None = Field(None, ge=0, le=200)
    user_id: int | None = None  # link a candidate account (role candidate) to this profile


@router.patch("/team/candidates/{candidate_id}")
def admin_candidate(candidate_id: int, body: CandidateAdminIn, actor: ManagerActor, db: DB) -> dict[str, Any]:
    c = require_candidate(db, actor, candidate_id, "manage")
    data = body.model_dump(exclude_unset=True)
    if "authorization_status" in data and data["authorization_status"] != c.authorization_status:
        if data["authorization_status"] == "authorized" and not (data.get("consent_note") or c.consent_note):
            raise HTTPException(422, "Record how the candidate gave consent (consent note) before authorizing")
        set_authorization(db, c, data["authorization_status"], data.get("consent_note"))
        audit(db, actor, "candidate", "authorization_" + data["authorization_status"], "candidate", c.id)
    elif "consent_note" in data:
        c.consent_note = data["consent_note"]
    if "internal_ref" in data:
        c.internal_ref = data["internal_ref"]
    if "active" in data:
        c.active = bool(data["active"])
        audit(db, actor, "candidate", "activated" if c.active else "paused", "candidate", c.id)
        if not c.active:
            release_open_work(db, candidate_id=c.id, reason="Candidate paused")
    if "daily_target" in data:
        c.daily_target = data["daily_target"]
    if "user_id" in data:
        uid = data["user_id"]
        if uid is not None:
            ok = db.scalar(select(OrganizationMembership.id).where(
                OrganizationMembership.organization_id == actor.org_id, OrganizationMembership.user_id == uid,
                OrganizationMembership.role == "candidate"))
            if not ok:
                raise HTTPException(422, "Link a member with the candidate role")
            if db.scalar(select(Candidate.id).where(Candidate.user_id == uid, Candidate.id != c.id)):
                raise HTTPException(409, "That account is already linked to another profile")
        c.user_id = uid
        audit(db, actor, "candidate", "account_linked" if uid else "account_unlinked", "candidate", c.id,
              user_id=uid)
    db.commit()
    return candidate_out(c, full=False)


class BiddersIn(BaseModel):
    user_ids: list[int] = Field(default_factory=list, max_length=50)


@router.put("/team/candidates/{candidate_id}/bidders")
def put_bidders(candidate_id: int, body: BiddersIn, actor: ManagerActor, db: DB) -> dict[str, Any]:
    c = require_candidate(db, actor, candidate_id, "manage")
    try:
        added, removed = set_bidders(db, c, body.user_ids, actor.user.id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    audit(db, actor, "candidate", "bidders_changed", "candidate", c.id, added=added, removed=removed)
    db.commit()
    return {"candidate_id": c.id, "bidder_ids": bidder_ids(db, c.id), "added": added, "removed": removed}


# --- Policy and audit ---------------------------------------------------------------------------

@router.get("/team/policy")
def get_policy(actor: CurrentActor) -> dict[str, Any]:
    return policy(actor.org)


@router.put("/team/policy")
def put_policy(body: dict[str, Any], actor: ManagerActor, db: DB) -> dict[str, Any]:
    try:
        merged = validate_update(body)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    assert actor.org is not None
    actor.org.settings = merged
    audit(db, actor, "settings", "policy_changed", "organization", actor.org.id)
    db.commit()
    return merged


@router.get("/team/audit")
def audit_log(actor: ManagerActor, db: DB, entity_type: str | None = None, entity_id: int | None = None,
              category: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    q = select(AuditEvent).where(AuditEvent.organization_id == actor.org_id)
    if entity_type:
        q = q.where(AuditEvent.entity_type == entity_type)
    if entity_id is not None:
        q = q.where(AuditEvent.entity_id == entity_id)
    if category:
        q = q.where(AuditEvent.category == category)
    names = dict(db.execute(select(User.id, User.email)).all())
    return [{"id": e.id, "at": iso(e.at), "actor_id": e.actor_id, "actor": names.get(e.actor_id) if e.actor_id
             else "system", "category": e.category, "action": e.action, "entity_type": e.entity_type,
             "entity_id": e.entity_id, "details": e.details}
            for e in db.scalars(q.order_by(AuditEvent.id.desc()).limit(min(limit, 1000)))]


# --- In-app notifications -----------------------------------------------------------------------

@router.get("/team/notifications")
def my_notifications(actor: CurrentActor, db: DB, unread_only: bool = False, limit: int = 100) -> dict[str, Any]:
    q = select(Notification).where(Notification.user_id == actor.user.id)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    items = db.scalars(q.order_by(Notification.id.desc()).limit(min(limit, 500))).all()
    unread = db.scalar(select(func.count()).select_from(Notification).where(
        Notification.user_id == actor.user.id, Notification.read_at.is_(None))) or 0
    return {"unread": unread, "items": [{"id": n.id, "kind": n.kind, "title": n.title, "body": n.body,
                                         "link": n.link, "created_at": iso(n.created_at),
                                         "read_at": iso(n.read_at)} for n in items]}


@router.post("/team/notifications/{notification_id}/read")
def read_notification(notification_id: int, actor: CurrentActor, db: DB) -> dict[str, bool]:
    from app.core.timeutil import utcnow

    n = db.get(Notification, notification_id)
    if n is None or n.user_id != actor.user.id:
        raise HTTPException(404, "Notification not found")
    n.read_at = n.read_at or utcnow()
    db.commit()
    return {"ok": True}


@router.post("/team/notifications/read-all")
def read_all(actor: CurrentActor, db: DB) -> dict[str, int]:
    from sqlalchemy import update

    from app.core.timeutil import utcnow

    res = db.execute(update(Notification).where(Notification.user_id == actor.user.id,
                                                Notification.read_at.is_(None)).values(read_at=utcnow()))
    db.commit()
    return {"marked": int(getattr(res, "rowcount", 0) or 0)}


# --- Organizations (super admin) ----------------------------------------------------------------

class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    manager_email: str = Field(max_length=320)
    manager_password: str | None = Field(None, min_length=12, max_length=200)


@router.get("/admin/organizations")
def list_orgs(user: AdminUser, db: DB) -> list[dict[str, Any]]:
    counts = dict(db.execute(select(OrganizationMembership.organization_id, func.count()).group_by(
        OrganizationMembership.organization_id)).all())
    cands = dict(db.execute(select(Candidate.organization_id, func.count()).group_by(Candidate.organization_id)).all())
    return [{"id": o.id, "name": o.name, "slug": o.slug, "is_active": o.is_active, "members": counts.get(o.id, 0),
             "candidates": cands.get(o.id, 0), "created_at": iso(o.created_at)}
            for o in db.scalars(select(Organization).order_by(Organization.id))]


@router.post("/admin/organizations", status_code=201)
def create_org(body: OrgIn, user: AdminUser, db: DB) -> dict[str, Any]:
    email = body.manager_email.strip().lower()
    manager = db.scalar(select(User).where(User.email == email))
    if manager is None:
        if not body.manager_password:
            raise HTTPException(422, "Set an initial password for the new manager account")
        manager = User(email=email, password_hash=hash_password(body.manager_password))
        db.add(manager)
        db.flush()
    org = create_organization(db, body.name, manager)
    from app.team.access import Actor

    audit(db, Actor(user=user, org=org, membership=None), "organization", "created", "organization", org.id)
    db.commit()
    return {"id": org.id, "name": org.name, "slug": org.slug}
