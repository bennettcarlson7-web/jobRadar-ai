"""Cross-process feed events (written to the database, streamed over SSE)."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import FeedEvent


def emit(session: Session, type_: str, payload: dict[str, Any] | None = None, owner_id: int | None = None,
         organization_id: int | None = None) -> None:
    """`organization_id` limits an event to one organization; events carrying a `candidate_id` are further
    limited to users who may see that candidate."""
    session.add(FeedEvent(type=type_, payload=payload or {}, owner_id=owner_id, organization_id=organization_id))


def prune_events(session: Session, keep_hours: int = 48) -> int:
    result = session.execute(delete(FeedEvent).where(FeedEvent.at < utcnow() - timedelta(hours=keep_hours)))
    return int(getattr(result, "rowcount", 0) or 0)
