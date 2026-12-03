"""Durable inbound event queue (PostgreSQL/SQLite table `event_queue`).

- enqueue() is idempotent: the same idempotency key (a webhook delivery, a Gmail historyId, a message id) is
  stored once, so repeated notifications and retries never create duplicate work.
- claim() uses compare-and-set on (status, locked_until) so two workers never process the same item.
- Failures back off exponentially; after MAX_ATTEMPTS an item is marked dead and shows up in integration health.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import EventQueueItem

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 6
LEASE = timedelta(minutes=5)


def enqueue(session: Session, kind: str, key: str, payload: dict[str, Any], *, candidate_id: int | None = None,
            organization_id: int | None = None, delay: timedelta | None = None) -> EventQueueItem | None:
    """Add work once. Returns None when an item with this key already exists."""
    if session.scalar(select(EventQueueItem.id).where(EventQueueItem.idempotency_key == key)) is not None:
        return None
    item = EventQueueItem(kind=kind, idempotency_key=key[:250], payload=payload, candidate_id=candidate_id,
                          organization_id=organization_id, status="pending", attempts=0,
                          available_at=utcnow() + (delay or timedelta()), created_at=utcnow())
    try:
        with session.begin_nested():
            session.add(item)
            session.flush()
    except IntegrityError:
        return None
    return item


def claim(session: Session, item_id: int) -> bool:
    now = utcnow()
    res = session.execute(update(EventQueueItem).where(
        EventQueueItem.id == item_id,
        or_(EventQueueItem.status == "pending",
            (EventQueueItem.status == "processing") & (EventQueueItem.locked_until < now)),
    ).values(status="processing", locked_until=now + LEASE, attempts=EventQueueItem.attempts + 1)
        .execution_options(synchronize_session=False))
    session.commit()
    return bool(res.rowcount)  # type: ignore[attr-defined]


def due(session: Session, limit: int, kinds: tuple[str, ...] | None = None) -> list[int]:
    now = utcnow()
    q = select(EventQueueItem.id).where(or_(
        (EventQueueItem.status == "pending") & (EventQueueItem.available_at <= now),
        (EventQueueItem.status == "processing") & (EventQueueItem.locked_until < now)))
    if kinds:
        q = q.where(EventQueueItem.kind.in_(kinds))
    return list(session.scalars(q.order_by(EventQueueItem.available_at, EventQueueItem.id).limit(limit)))


Handler = Callable[[Session, EventQueueItem], dict[str, Any] | None]


def process(session: Session, handlers: dict[str, Handler], *, limit: int = 50,
            deadline: float | None = None, kinds: tuple[str, ...] | None = None) -> dict[str, int]:
    """Process due items, each in its own transaction."""
    import time

    out = {"done": 0, "failed": 0, "dead": 0, "skipped": 0}
    for item_id in due(session, limit, kinds):
        if deadline is not None and time.monotonic() > deadline:
            break
        if not claim(session, item_id):
            out["skipped"] += 1
            continue
        item = session.get(EventQueueItem, item_id, populate_existing=True)
        assert item is not None
        handler = handlers.get(item.kind)
        try:
            if handler is None:
                raise ValueError(f"No handler for {item.kind}")
            result = handler(session, item)
            item = session.get(EventQueueItem, item_id, populate_existing=True)
            assert item is not None
            item.status, item.processed_at, item.result, item.last_error = "done", utcnow(), result, None
            item.locked_until = None
            session.commit()
            out["done"] += 1
        except Exception as exc:  # noqa: BLE001 - a failing item must not stop the queue
            session.rollback()
            item = session.get(EventQueueItem, item_id, populate_existing=True)
            assert item is not None
            item.last_error = f"{type(exc).__name__}: {exc}"[:500]
            if item.attempts >= MAX_ATTEMPTS:
                item.status = "dead"
                out["dead"] += 1
            else:
                item.status = "pending"
                item.available_at = utcnow() + timedelta(seconds=30 * 2 ** item.attempts)
                out["failed"] += 1
            item.locked_until = None
            session.commit()
            logger.warning("event %s (%s) failed: %s", item_id, item.kind, item.last_error)
    return out


def health(session: Session) -> dict[str, int]:
    from sqlalchemy import func

    rows = session.execute(select(EventQueueItem.status, func.count()).group_by(EventQueueItem.status)).all()
    return {s: n for s, n in rows}


def prune(session: Session, days: int = 14) -> int:
    from sqlalchemy import delete

    res = session.execute(delete(EventQueueItem).where(EventQueueItem.status == "done",
                                                       EventQueueItem.processed_at < utcnow() - timedelta(days=days)))
    return int(res.rowcount or 0)  # type: ignore[attr-defined]
