"""Mailbox synchronization: initial (bounded history), incremental (history/delta), token refresh, failure
tracking, subscription renewal, revocation and retention.

Minimization: only messages whose headers look recruitment-related (sender is an employer the candidate
applied to, an applicant-tracking system, or the subject matches recruitment phrases) are fetched and stored,
and only a bounded plain-text excerpt is kept. Everything else is skipped without storing any content.
"""
from __future__ import annotations

import logging
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.core.security import sha256_hex
from app.core.timeutil import as_utc, utcnow
from app.mail.providers import AuthError, CursorExpired, Header, MailError, Tokens, get_provider
from app.models import (
    Application,
    CandidateEmailConnection,
    EmailMessage,
    EmailSyncCheckpoint,
    EventReviewItem,
)
from app.tracking import queue
from app.tracking.classify import looks_relevant

logger = logging.getLogger(__name__)
FAILURES_BEFORE_ERROR = 3
INITIAL_PAGES_PER_RUN = 4


def checkpoint(session: Session, conn: CandidateEmailConnection) -> EmailSyncCheckpoint:
    cp = session.scalar(select(EmailSyncCheckpoint).where(EmailSyncCheckpoint.connection_id == conn.id))
    if cp is None:
        cp = EmailSyncCheckpoint(connection_id=conn.id, initial_sync="pending", updated_at=utcnow(),
                                 backfill_since=utcnow() - timedelta(days=get_settings().email_initial_sync_days))
        session.add(cp)
        session.flush()
    return cp


def access_token(session: Session, conn: CandidateEmailConnection) -> str:
    """A valid access token, refreshing (and re-encrypting) when it is about to expire."""
    if conn.status == "revoked":
        raise AuthError("Mailbox access was revoked")
    expires = as_utc(conn.token_expires_at)
    token = crypto.decrypt(conn.access_token_enc)
    if token and expires and expires > utcnow() + timedelta(minutes=2):
        return token
    refresh = crypto.decrypt(conn.refresh_token_enc)
    if not refresh:
        raise AuthError("No refresh token; the candidate must reconnect")
    fresh = get_provider(conn.provider).refresh(refresh)
    store_tokens(conn, fresh)
    return fresh.access_token


def store_tokens(conn: CandidateEmailConnection, t: Tokens) -> None:
    conn.access_token_enc = crypto.encrypt(t.access_token)
    if t.refresh_token:
        conn.refresh_token_enc = crypto.encrypt(t.refresh_token)
    conn.token_expires_at = t.expires_at
    if t.scopes:
        conn.scopes = t.scopes


def known_domains(session: Session, candidate_id: int) -> set[str]:
    rows = session.scalars(select(Application.employer_domain).where(Application.candidate_id == candidate_id,
                                                                     Application.employer_domain.is_not(None)))
    return {d for d in rows if d}


def _store(session: Session, conn: CandidateEmailConnection, access: str, h: Header, domains: set[str]) -> bool:
    """Store one relevant message (deduplicated) and queue it for processing. Returns True if new."""
    exists = session.scalar(select(EmailMessage.id).where(
        EmailMessage.candidate_id == conn.candidate_id, EmailMessage.provider == conn.provider,
        EmailMessage.provider_message_id == h.id))
    if exists is not None or not looks_relevant(h.subject, h.from_address, h.from_name, domains):
        return False
    body = get_provider(conn.provider).body(access, h.id)
    msg = EmailMessage(
        organization_id=conn.organization_id, candidate_id=conn.candidate_id, connection_id=conn.id,
        provider=conn.provider, provider_message_id=h.id[:300], thread_id=(h.thread_id or None),
        internet_message_id=(h.internet_message_id or None), in_reply_to=(h.in_reply_to or None),
        from_address=h.from_address[:320], from_name=(h.from_name or "")[:200],
        from_domain=h.from_address.rsplit("@", 1)[-1][:200] if "@" in h.from_address else None,
        subject=h.subject[:500], snippet=h.snippet[:500], body_excerpt=body, received_at=h.received_at,
        relevance="relevant", status="new", content_hash=sha256_hex(f"{h.subject}|{body}"), created_at=utcnow())
    try:
        with session.begin_nested():
            session.add(msg)
            session.flush()
    except Exception:  # noqa: BLE001 - concurrent sync stored it first (unique provider id)
        return False
    queue.enqueue(session, "process_message", f"msg:{msg.id}", {"email_message_id": msg.id},
                  candidate_id=msg.candidate_id, organization_id=msg.organization_id)
    return True


def sync_connection(session: Session, conn: CandidateEmailConnection, *, reason: str = "poll") -> dict[str, Any]:
    """One bounded sync run. Raises MailError for transient failures (the queue retries)."""
    out: dict[str, Any] = {"connection_id": conn.id, "stored": 0, "seen": 0, "reason": reason}
    if conn.status == "revoked":
        return {**out, "skipped": "revoked"}
    provider = get_provider(conn.provider)
    cp = checkpoint(session, conn)
    conn.last_sync_at = utcnow()
    try:
        access = access_token(session, conn)
        domains = known_domains(session, conn.candidate_id)
        if cp.initial_sync != "done":
            if cp.initial_sync == "pending" and not cp.backfill_page_token:
                cp.cursor = provider.start_cursor(access) or cp.cursor
            cp.initial_sync = "running"
            since = as_utc(cp.backfill_since) or utcnow() - timedelta(days=get_settings().email_initial_sync_days)
            for _ in range(INITIAL_PAGES_PER_RUN):
                headers, nxt, delta = provider.initial_page(access, since, cp.backfill_page_token)
                out["seen"] += len(headers)
                out["stored"] += sum(_store(session, conn, access, h, domains) for h in headers)
                cp.backfill_page_token = nxt
                if delta:
                    cp.cursor = delta
                if not nxt:
                    cp.initial_sync, cp.last_full_sync_at = "done", utcnow()
                    break
            if cp.initial_sync != "done":
                queue.enqueue(session, "sync_mailbox", f"sync:{conn.id}:backfill:{cp.backfill_page_token}",
                              {"connection_id": conn.id, "reason": "backfill"}, candidate_id=conn.candidate_id)
        elif cp.cursor:
            try:
                headers, cursor = provider.changes(access, cp.cursor)
            except CursorExpired:
                # Recover with a bounded re-sync from shortly before the last success; stored messages are
                # deduplicated by provider id, so nothing is processed twice.
                last = as_utc(conn.last_success_at) or utcnow() - timedelta(days=7)
                cp.initial_sync, cp.cursor, cp.backfill_page_token = "pending", None, None
                cp.backfill_since = last - timedelta(days=1)
                out["recovered"] = "cursor_expired"
                session.flush()
                return {**out, **sync_connection(session, conn, reason="recovery")}
            out["seen"] += len(headers)
            out["stored"] += sum(_store(session, conn, access, h, domains) for h in headers)
            cp.cursor = cursor
            cp.last_incremental_at = utcnow()
        else:
            cp.initial_sync = "pending"  # no cursor yet: start over safely
    except AuthError as exc:
        conn.status, conn.last_error = "needs_reauth", str(exc)[:500]
        conn.consecutive_failures += 1
        _notify_failure(session, conn)
        return {**out, "error": "needs_reauth"}
    except MailError as exc:
        conn.consecutive_failures += 1
        conn.last_error = str(exc)[:500]
        if conn.consecutive_failures >= FAILURES_BEFORE_ERROR:
            conn.status = "error"
            _notify_failure(session, conn)
        session.commit()
        raise
    cp.updated_at = utcnow()
    conn.status, conn.last_error, conn.consecutive_failures = "active", None, 0
    conn.last_success_at = utcnow()
    conn.messages_synced += out["stored"]
    return out


def _notify_failure(session: Session, conn: CandidateEmailConnection) -> None:
    from app.models import Candidate
    from app.team.notify import members, notify_user

    c = session.get(Candidate, conn.candidate_id)
    if c is None:
        return
    users = set(members(session, conn.organization_id, "manager"))
    if c.user_id:
        users.add(c.user_id)
    day = utcnow().date().isoformat()
    for uid in users:
        notify_user(session, user_id=uid, org_id=conn.organization_id, kind="mailbox_sync_failed",
                    title=f"{conn.provider.title()} sync failing for {c.label}",
                    body=(conn.last_error or "")[:300] + (" The candidate needs to reconnect the mailbox."
                                                         if conn.status == "needs_reauth" else ""),
                    link=f"/candidates/{c.id}", entity=("candidate", c.id),
                    dedupe_key=f"mailfail:{conn.id}:{conn.status}:{day}:{uid}")


def schedule_due(session: Session) -> int:
    """Polling fallback: queue a sync for every active connection not synced recently."""
    every = timedelta(minutes=get_settings().mail_sync_minutes)
    n = 0
    slot = int(utcnow().timestamp() // every.total_seconds())
    for conn in session.scalars(select(CandidateEmailConnection).where(
            CandidateEmailConnection.status.in_(("active", "error")))):
        last = as_utc(conn.last_sync_at)
        if last is None or last < utcnow() - every:
            if queue.enqueue(session, "sync_mailbox", f"sync:{conn.id}:poll:{slot}",
                             {"connection_id": conn.id, "reason": "poll"}, candidate_id=conn.candidate_id):
                n += 1
    return n


def notification_url(provider: str) -> str:
    base = get_settings().public_base_url.rstrip("/")
    return f"{base}/api/mail/webhooks/{provider}"


def ensure_subscription(session: Session, conn: CandidateEmailConnection) -> None:
    """Create or renew push notifications (best effort; polling covers gaps)."""
    if conn.status != "active":
        return
    provider = get_provider(conn.provider)
    exp = as_utc(conn.subscription_expires_at)
    if exp and exp > utcnow() + timedelta(hours=12):
        return
    try:
        access = access_token(session, conn)
        if conn.subscription_id and exp and hasattr(provider, "renew") and conn.provider == "outlook":
            conn.subscription_expires_at = provider.renew(access, conn.subscription_id)
            return
        state = secrets.token_urlsafe(24)
        url = notification_url(conn.provider)
        if conn.provider == "gmail" and get_settings().webhook_secret:
            url += f"?token={get_settings().webhook_secret.get_secret_value()}"  # type: ignore[union-attr]
        sub_id, expires = provider.subscribe(access, url, state)
        conn.subscription_id, conn.subscription_expires_at = sub_id, expires
        conn.subscription_secret_hash = sha256_hex(state) if sub_id else None
    except MailError as exc:
        logger.info("subscription for connection %s not renewed: %s", conn.id, exc)
        conn.subscription_id = None
        conn.subscription_expires_at = None


def revoke(session: Session, conn: CandidateEmailConnection, *, by_user_id: int | None, purge: bool) -> None:
    """Stop syncing, remove push subscriptions, revoke and delete tokens; optionally delete synced content."""
    provider = get_provider(conn.provider)
    try:
        access = crypto.decrypt(conn.access_token_enc)
        refresh = crypto.decrypt(conn.refresh_token_enc)
        if access:
            provider.unsubscribe(access, conn.subscription_id)
            provider.revoke(Tokens(access, refresh, utcnow(), []))
    except Exception as exc:  # noqa: BLE001 - revocation must complete locally even if the provider is down
        logger.info("provider revocation for connection %s failed: %s", conn.id, exc)
    conn.access_token_enc = conn.refresh_token_enc = None
    conn.subscription_id = conn.subscription_secret_hash = None
    conn.subscription_expires_at = conn.token_expires_at = None
    conn.status, conn.revoked_at, conn.revoked_by_id = "revoked", utcnow(), by_user_id
    session.execute(delete(EmailSyncCheckpoint).where(EmailSyncCheckpoint.connection_id == conn.id))
    if purge:
        ids = list(session.scalars(select(EmailMessage.id).where(EmailMessage.connection_id == conn.id)))
        if ids:
            session.execute(update(EventReviewItem).where(EventReviewItem.email_message_id.in_(ids),
                                                          EventReviewItem.status == "open")
                            .values(status="dismissed", resolution="mailbox_revoked", resolved_at=utcnow()))
            session.execute(update(EmailMessage).where(EmailMessage.id.in_(ids)).values(
                subject=None, snippet=None, body_excerpt=None, from_name=None, classification=None,
                purged_at=utcnow()))


def purge_expired(session: Session, days: int | None = None) -> int:
    """Retention: drop stored message content after the retention period (metadata and timeline remain)."""
    cutoff = utcnow() - timedelta(days=days or get_settings().email_retention_days)
    res = session.execute(update(EmailMessage).where(EmailMessage.purged_at.is_(None),
                                                     EmailMessage.created_at < cutoff)
                          .values(body_excerpt=None, snippet=None, purged_at=utcnow()))
    return int(res.rowcount or 0)  # type: ignore[attr-defined]
