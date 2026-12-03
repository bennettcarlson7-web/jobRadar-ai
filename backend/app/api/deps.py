"""Request dependencies: authentication, organization context and candidate-level authorization."""
from __future__ import annotations

from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import token_hash
from app.core.timeutil import utcnow
from app.db import get_db
from app.models import AuthSession, Candidate, User
from app.team.access import Actor, require_candidate, require_role, resolve_actor

SESSION_COOKIE = "jr_session"
LOCAL_EMAIL = "local@localhost"

DB = Annotated[Session, Depends(get_db)]


def _local_user(db: Session) -> User:
    user = db.scalar(select(User).where(User.email == LOCAL_EMAIL))
    if user is None:
        user = User(email=LOCAL_EMAIL, is_admin=True)
        db.add(user)
        db.commit()
    return user


def current_user(db: DB, jr_session: Annotated[str | None, Cookie()] = None,
                 authorization: Annotated[str | None, Header()] = None) -> User:
    if get_settings().auth_mode == "local":
        return _local_user(db)
    token = jr_session
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in required")
    sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(token)))
    if sess is None or sess.expires_at < utcnow():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired")
    user = db.get(User, sess.user_id)
    if user is None or user.is_active is False:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in required")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def admin_user(user: CurrentUser) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access required")
    return user


AdminUser = Annotated[User, Depends(admin_user)]  # SUPER_ADMIN


def current_actor(db: DB, user: CurrentUser,
                  x_org_id: Annotated[int | None, Header(alias="X-Org-Id")] = None) -> Actor:
    return resolve_actor(db, user, x_org_id)


CurrentActor = Annotated[Actor, Depends(current_actor)]


def manager_actor(actor: CurrentActor) -> Actor:
    return require_role(actor, "manager")


def reviewer_actor(actor: CurrentActor) -> Actor:
    return require_role(actor, "manager", "reviewer")


def staff_actor(actor: CurrentActor) -> Actor:
    """Team members who work the job feed: everyone except candidate accounts."""
    return require_role(actor, "manager", "bidder", "reviewer")


ManagerActor = Annotated[Actor, Depends(manager_actor)]
ReviewerActor = Annotated[Actor, Depends(reviewer_actor)]
StaffActor = Annotated[Actor, Depends(staff_actor)]
# The employer watchlist is shared by the whole installation; managers and super admins maintain it.
WatchlistAdmin = ManagerActor


def owned_candidate(db: Session, user: User, candidate_id: int, need: str = "view") -> Candidate:
    """The candidate if the signed-in user may `need` it (see app/team/access.py); 404 when not visible."""
    return require_candidate(db, resolve_actor(db, user), candidate_id, need)


def _candidate(need: str):  # type: ignore[no-untyped-def]
    def dep(db: DB, actor: CurrentActor, candidate_id: Annotated[int, Path()]) -> Candidate:
        return require_candidate(db, actor, candidate_id, need)
    return dep


ViewCandidate = Annotated[Candidate, Depends(_candidate("view"))]
EditCandidate = Annotated[Candidate, Depends(_candidate("edit"))]
WorkCandidate = Annotated[Candidate, Depends(_candidate("work"))]
ManageCandidate = Annotated[Candidate, Depends(_candidate("manage"))]
OwnedCandidate = ViewCandidate  # read-only access; writes use Edit/Work/ManageCandidate
