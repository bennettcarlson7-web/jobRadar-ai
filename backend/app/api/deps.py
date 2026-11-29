"""Request dependencies: authentication and candidate-level isolation."""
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
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in required")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def admin_user(user: CurrentUser) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access required")
    return user


AdminUser = Annotated[User, Depends(admin_user)]


def owned_candidate(db: Session, user: User, candidate_id: int) -> Candidate:
    """404 (not 403) for other users' candidates so IDs cannot be probed."""
    c = db.get(Candidate, candidate_id)
    if c is None or c.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Candidate not found")
    return c


def candidate_dep(db: DB, user: CurrentUser, candidate_id: Annotated[int, Path()]) -> Candidate:
    return owned_candidate(db, user, candidate_id)


OwnedCandidate = Annotated[Candidate, Depends(candidate_dep)]
