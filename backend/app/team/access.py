"""Server-side authorization: who may see and do what, per organization and per candidate.

Roles (organization_memberships.role):
  manager   everything in the organization
  reviewer  view candidates and applications in the organization; review and approve materials
  bidder    view and work on candidates assigned to them (candidate_bidder_assignments) only
  candidate view and edit their own profile (candidates.user_id); approve their materials
SUPER_ADMIN is users.is_admin: platform settings and health, plus manager rights in the selected organization.

Candidate permissions:
  view     read the profile, matches, documents, applications
  edit     change profile facts and preferences
  work     prepare materials, record applications, claim opportunities (needs an authorized, active candidate)
  approve  approve or reject generated materials
  review   record quality reviews
  manage   create/delete candidates, authorization, bidder assignment

Everything outside the actor's organization answers 404 so IDs cannot be probed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, exists, false, or_, select, true
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import (
    AuditEvent,
    Candidate,
    CandidateBidder,
    Organization,
    OrganizationMembership,
    User,
)

ALL = frozenset({"view", "edit", "work", "approve", "review", "manage"})
ROLE_PERMS: dict[str, frozenset[str]] = {
    "manager": ALL,
    "reviewer": frozenset({"view", "approve", "review"}),
    "bidder": frozenset({"view", "work"}),
    "candidate": frozenset({"view", "edit", "approve"}),
}
WORK_NEEDS_AUTHORIZATION = {"work"}


@dataclass
class Actor:
    user: User
    org: Organization | None
    membership: OrganizationMembership | None
    _assigned: set[int] | None = field(default=None, repr=False)

    @property
    def org_id(self) -> int | None:
        return self.org.id if self.org else None

    @property
    def is_super(self) -> bool:
        return bool(self.user.is_admin)

    @property
    def role(self) -> str | None:
        if self.membership is not None and self.membership.active:
            return self.membership.role
        return "manager" if self.is_super and self.org is not None else None

    @property
    def is_manager(self) -> bool:
        return self.role == "manager"

    def can(self, *roles: str) -> bool:
        return self.role in roles

    def assigned_candidate_ids(self, db: Session) -> set[int]:
        if self._assigned is None:
            self._assigned = set(db.scalars(select(CandidateBidder.candidate_id).where(
                CandidateBidder.user_id == self.user.id, CandidateBidder.organization_id == self.org_id)))
        return self._assigned


# --- Resolving the actor ------------------------------------------------------------------------

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "team"


def create_organization(db: Session, name: str, manager: User | None = None) -> Organization:
    base = _slug(name)
    slug, n = base, 1
    while db.scalar(select(Organization.id).where(Organization.slug == slug)) is not None:
        n += 1
        slug = f"{base}-{n}"
    org = Organization(name=name[:200], slug=slug, settings={})
    db.add(org)
    db.flush()
    if manager is not None:
        db.add(OrganizationMembership(organization_id=org.id, user_id=manager.id, role="manager"))
        db.flush()
    return org


def resolve_actor(db: Session, user: User, org_id: int | None = None) -> Actor:
    """The user's role in the selected (or first) organization.

    A super admin with no membership (single-user installs, a fresh database) becomes the manager of the
    default organization, so personal use keeps working unchanged. Anyone else needs an active membership.
    """
    cached = db.info.get("actor")
    if isinstance(cached, Actor) and cached.user.id == user.id and (org_id is None or cached.org_id == org_id):
        return cached
    memberships = list(db.scalars(select(OrganizationMembership).where(OrganizationMembership.user_id == user.id)
                                  .order_by(OrganizationMembership.id)))
    if not memberships and org_id is None and user.is_admin:
        org = db.scalar(select(Organization).where(Organization.slug == "default"))
        if org is None:
            org = create_organization(db, "My team")
            org.slug = "default" if db.scalar(select(Organization.id).where(Organization.slug == "default")) is None                 else org.slug
        m = OrganizationMembership(organization_id=org.id, user_id=user.id, role="manager")
        db.add(m)
        db.commit()
        memberships = [m]
    active = [m for m in memberships if m.active]
    chosen: OrganizationMembership | None = None
    if org_id is not None:
        chosen = next((m for m in active if m.organization_id == org_id), None)
        if chosen is None and not user.is_admin:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You are not a member of this organization")
        org = db.get(Organization, org_id) if chosen is None else db.get(Organization, chosen.organization_id)
        if org is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    else:
        chosen = active[0] if active else None
        if chosen is None and not user.is_admin:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your access to this workspace has been removed")
        org = db.get(Organization, chosen.organization_id) if chosen else db.scalar(
            select(Organization).order_by(Organization.id))
    actor = Actor(user=user, org=org, membership=chosen)
    db.info["actor"] = actor
    return actor


# --- Candidate access ---------------------------------------------------------------------------

def candidate_permissions(db: Session, actor: Actor, c: Candidate) -> frozenset[str]:
    if c.organization_id is None:  # legacy row not yet migrated: owner only
        return ALL if c.owner_id == actor.user.id else frozenset()
    if c.organization_id != actor.org_id:
        return frozenset()
    role = actor.role
    if role is None:
        return frozenset()
    perms = ROLE_PERMS[role]
    if role == "bidder" and c.id not in actor.assigned_candidate_ids(db):
        return frozenset()
    if role == "candidate" and c.user_id != actor.user.id:
        return frozenset()
    if role == "bidder" and (c.authorization_status != "authorized" or not c.active):
        return frozenset()  # revoked or paused candidates disappear from bidders' view
    if c.authorization_status != "authorized" or not c.active:
        perms = perms - WORK_NEEDS_AUTHORIZATION
    return perms


def require_candidate(db: Session, actor: Actor, candidate_id: int, need: str = "view") -> Candidate:
    c = db.get(Candidate, candidate_id)
    perms = candidate_permissions(db, actor, c) if c is not None else frozenset()
    if c is None or "view" not in perms:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Candidate not found")
    if need not in perms:
        if need == "work" and c.authorization_status != "authorized":
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "This candidate has not authorized applications (authorization status: "
                                f"{c.authorization_status})")
        if need == "work" and not c.active:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This candidate profile is paused")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role does not allow this action")
    return c


def visible_candidates(actor: Actor) -> ColumnElement[bool]:
    """SQL filter for the candidates the actor may see."""
    role = actor.role
    if role is None or actor.org_id is None:
        return false()
    in_org = Candidate.organization_id == actor.org_id
    legacy = and_(Candidate.organization_id.is_(None), Candidate.owner_id == actor.user.id)
    if role in ("manager", "reviewer"):
        return or_(in_org, legacy)
    if role == "candidate":
        return and_(in_org, Candidate.user_id == actor.user.id)
    return and_(in_org, Candidate.authorization_status == "authorized", Candidate.active.is_(True),
                exists().where(CandidateBidder.candidate_id == Candidate.id,
                               CandidateBidder.user_id == actor.user.id))


def require_role(actor: Actor, *roles: str) -> Actor:
    if actor.role not in roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role does not allow this action")
    return actor


def org_filter(column: Any, actor: Actor) -> ColumnElement[bool]:
    return column == actor.org_id if actor.org_id is not None else false()


def is_true() -> ColumnElement[bool]:
    return true()


# --- Audit log ----------------------------------------------------------------------------------

_SENSITIVE = re.compile(r"pass|secret|token|key|authorization", re.I)


def audit(db: Session, actor: Actor | None, category: str, action: str, entity_type: str | None = None,
          entity_id: int | None = None, **details: Any) -> None:
    """Record a sensitive operation. Secret-looking keys are dropped; values are truncated."""
    clean = {k: (str(v)[:300] if not isinstance(v, (int, float, bool, type(None), list)) else v)
             for k, v in details.items() if not _SENSITIVE.search(k)}
    db.add(AuditEvent(organization_id=actor.org_id if actor else None, actor_id=actor.user.id if actor else None,
                      category=category, action=action, entity_type=entity_type, entity_id=entity_id,
                      details=clean, at=utcnow()))
