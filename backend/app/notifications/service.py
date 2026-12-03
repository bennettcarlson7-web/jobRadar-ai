"""Notification delivery: in-app alerts are the alert rows themselves; external channels are delivered
from `notification_deliveries` with idempotent keys, atomic claiming and bounded retries."""
from __future__ import annotations

import logging
import smtplib
from datetime import timedelta
from email.message import EmailMessage
from typing import Any

import httpx
from sqlalchemy import and_, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import retry_after_seconds, to_zone, utcnow
from app.models import Alert, Candidate, NotificationDelivery
from app.services.settings import get_setting

logger = logging.getLogger("jobradar.notify")
MAX_ATTEMPTS = 5
SENDING_LEASE = timedelta(minutes=10)


class DeliveryError(Exception):
    def __init__(self, message: str, retryable: bool = True, retry_after: float | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after  # seconds the service asked us to wait (rate limits)


def _fmt_time(iso: str | None, tz: str) -> str:
    if not iso:
        return "unknown"
    from datetime import datetime

    dt = to_zone(datetime.fromisoformat(iso), tz)
    return dt.strftime("%Y-%m-%d %H:%M %Z") if dt else "unknown"


FRESHNESS_TEXT = {
    "new_confirmed": "newly published (confirmed by source timestamp)",
    "new_unconfirmed": "newly discovered (publication time not provided by source)",
}


def format_alert(payload: dict[str, Any], tz: str) -> tuple[str, str]:
    demo = "[SYNTHETIC DEMO] " if payload.get("is_demo") else ""
    subject = (f"{demo}{payload['priority_score']:.0f} priority: {payload['title']} at {payload['company']}")
    conf = payload.get("published_confidence", "none")
    lines = [
        f"{demo}{payload['company']} - {payload['title']}",
        f"Posted: {_fmt_time(payload.get('published_at'), tz)} (confidence: {conf}); "
        f"first seen {_fmt_time(payload.get('first_seen_at'), tz)}",
        f"Freshness: {FRESHNESS_TEXT.get(payload.get('discovery_class', ''), payload.get('discovery_class'))}",
        f"Location: {payload.get('location') or 'not stated'} ({payload.get('workplace_type')})",
        f"Compensation: {payload.get('salary') or 'not published'}",
        f"Fit score: {payload.get('fit_score')}/100 - Priority: {payload.get('priority_score')} "
        f"({str(payload.get('priority_label', '')).replace('_', ' ')}) - Eligibility: {payload.get('eligibility')}",
        f"Matching skills: {', '.join(payload.get('matching_skills') or []) or 'none'}",
        f"Gaps: {'; '.join(payload.get('gaps') or []) or 'none flagged'}",
        f"Apply: {payload.get('apply_url')}",
        f"Details: {get_settings().public_base_url}/jobs/{payload.get('posting_id')}",
    ]
    return subject, "\n".join(lines)


# --- Channels -----------------------------------------------------------------------------------

def send_email(to: str, subject: str, body: str) -> None:
    s = get_settings()
    if not (s.smtp_host and s.smtp_from):
        raise DeliveryError("SMTP is not configured", retryable=False)
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, to, subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
            if s.smtp_starttls:
                smtp.starttls()
            if s.smtp_username and s.smtp_password:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise DeliveryError(f"SMTP error: {type(exc).__name__}") from exc


def send_telegram(chat_id: str, text: str) -> None:
    s = get_settings()
    if not s.telegram_bot_token:
        raise DeliveryError("Telegram bot token is not configured", retryable=False)
    url = f"https://api.telegram.org/bot{s.telegram_bot_token.get_secret_value()}/sendMessage"
    try:
        resp = httpx.post(url, json={"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True},
                          timeout=20)
    except httpx.HTTPError as exc:
        raise DeliveryError("Telegram connection error") from exc
    if resp.status_code == 429 or resp.status_code >= 500:
        wait = None
        try:
            wait = retry_after_seconds(str((resp.json().get("parameters") or {}).get("retry_after") or ""))
        except ValueError:
            pass
        raise DeliveryError(f"Telegram HTTP {resp.status_code}",
                            retry_after=wait or retry_after_seconds(resp.headers.get("retry-after")))
    if resp.status_code >= 400:
        raise DeliveryError(f"Telegram rejected the message (HTTP {resp.status_code})", retryable=False)


def send_slack(text: str) -> None:
    s = get_settings()
    if not s.slack_webhook_url:
        raise DeliveryError("Slack webhook is not configured", retryable=False)
    try:
        resp = httpx.post(s.slack_webhook_url.get_secret_value(), json={"text": text[:3500]}, timeout=20)
    except httpx.HTTPError as exc:
        raise DeliveryError("Slack connection error") from exc
    if resp.status_code == 429 or resp.status_code >= 500:
        raise DeliveryError(f"Slack HTTP {resp.status_code}", retry_after=retry_after_seconds(resp.headers.get("retry-after")))
    if resp.status_code >= 400:
        raise DeliveryError(f"Slack rejected the message (HTTP {resp.status_code})", retryable=False)


def _send(d: NotificationDelivery, c: Candidate) -> None:
    channels = c.channels or {}
    if d.channel == "email":
        send_email(str(channels.get("email")), d.subject, d.body)
    elif d.channel == "telegram":
        send_telegram(str(channels.get("telegram_chat_id")), f"{d.subject}\n\n{d.body}")
    elif d.channel == "slack":
        send_slack(f"*{d.subject}*\n{d.body}")
    else:
        raise DeliveryError(f"Unknown channel {d.channel}", retryable=False)


def _send_to_member(session: Session, d: NotificationDelivery) -> None:
    """Team notifications go to the member's own account email only."""
    from app.models import User

    user = session.get(User, d.user_id) if d.user_id else None
    if user is None or not user.email or d.channel != "email":
        raise DeliveryError("No email address for this team member", retryable=False)
    send_email(user.email, d.subject, d.body)


# --- Delivery loop ------------------------------------------------------------------------------

def _fill_content(session: Session, d: NotificationDelivery, c: Candidate) -> None:
    if d.body or d.alert_id is None:
        return
    alert = session.get(Alert, d.alert_id)
    if alert is not None:
        d.subject, d.body = format_alert(alert.payload, c.timezone or "UTC")


def deliver_pending(session_factory: Any, *, limit: int = 50) -> dict[str, int]:
    """Claim and send due deliveries. Each delivery is claimed atomically, so concurrent workers never
    send the same message twice; a crash mid-send is retried after the lease expires."""
    now = utcnow()
    stats = {"sent": 0, "failed": 0, "retrying": 0, "skipped": 0}
    with session_factory() as s:
        s.execute(update(NotificationDelivery)
                  .where(NotificationDelivery.status == "sending",
                         NotificationDelivery.next_attempt_at < now - SENDING_LEASE)
                  .values(status="pending"))
        s.commit()
        ids = list(s.scalars(select(NotificationDelivery.id).where(
            NotificationDelivery.status == "pending",
            (NotificationDelivery.next_attempt_at.is_(None)) | (NotificationDelivery.next_attempt_at <= now)
        ).order_by(NotificationDelivery.id).limit(limit)))
    for did in ids:
        with session_factory() as s:
            claimed = s.execute(update(NotificationDelivery).where(
                and_(NotificationDelivery.id == did, NotificationDelivery.status == "pending"))
                .values(status="sending", next_attempt_at=utcnow()))
            s.commit()
            if not getattr(claimed, "rowcount", 0):
                continue
            d = s.get(NotificationDelivery, did)
            assert d is not None
            c = s.get(Candidate, d.candidate_id) if d.candidate_id is not None else None
            if c is not None:
                _fill_content(s, d, c)
            d.attempts += 1
            try:
                if c is not None:
                    _send(d, c)
                else:
                    _send_to_member(s, d)
            except DeliveryError as exc:
                d.last_error = str(exc)[:500]
                if exc.retryable and d.attempts < MAX_ATTEMPTS:
                    d.status = "pending"
                    backoff = timedelta(minutes=2 ** d.attempts)
                    asked = timedelta(seconds=exc.retry_after) if exc.retry_after is not None else backoff
                    d.next_attempt_at = utcnow() + max(backoff, asked)
                    stats["retrying"] += 1
                else:
                    d.status = "skipped" if not exc.retryable else "failed"
                    stats["skipped" if not exc.retryable else "failed"] += 1
            except Exception as exc:  # never let one bad delivery stop the loop
                logger.exception("delivery %s crashed", did)
                d.last_error = f"{type(exc).__name__}"
                d.status = "pending" if d.attempts < MAX_ATTEMPTS else "failed"
                d.next_attempt_at = utcnow() + timedelta(minutes=2 ** d.attempts)
            else:
                d.status, d.sent_at, d.last_error = "sent", utcnow(), None
                stats["sent"] += 1
            s.commit()
    return stats


def build_digests(session: Session) -> int:
    """Group pending digest alerts per candidate into one message per channel per window."""
    hours = int(get_setting(session, "alerts.digest_hours"))
    now = utcnow()
    window = int(now.timestamp() // (hours * 3600))
    created = 0
    for c in session.scalars(select(Candidate)):
        alerts = list(session.scalars(select(Alert).where(
            Alert.candidate_id == c.id, Alert.kind == "digest", Alert.digest_delivery_id.is_(None)
        ).order_by(Alert.priority_score.desc())))
        if not alerts:
            continue
        oldest = min(a.created_at for a in alerts)
        if now - oldest < timedelta(hours=hours):
            continue
        tz = c.timezone or "UTC"
        subject = f"JobRadar digest: {len(alerts)} matching job{'s' if len(alerts) != 1 else ''}"
        body = "\n\n".join(format_alert(a.payload, tz)[1] for a in alerts[:25])
        channels = c.channels or {}
        targets = [ch for ch, on in (("email", channels.get("email")), ("telegram", channels.get("telegram_chat_id")),
                                     ("slack", channels.get("slack"))) if on]
        first_id: int | None = None
        for ch in targets:
            d = NotificationDelivery(candidate_id=c.id, channel=ch, delivery_key=f"digest:{c.id}:{window}:{ch}",
                                     subject=subject, body=body, next_attempt_at=now)
            try:
                with session.begin_nested():
                    session.add(d)
            except IntegrityError:
                continue
            session.flush()
            first_id = first_id or d.id
            created += 1
        if targets and first_id is None:
            continue  # this window's digest already went out: keep these alerts for the next one
        for a in alerts:
            a.digest_delivery_id = first_id or 0  # 0 = included in an in-app-only digest
    return created


def retry_failed(session: Session, candidate_id: int) -> int:
    """Give deliveries that ran out of attempts another bounded round (the person asked to). Their keys are
    unchanged and they were never sent, so this can't produce duplicates."""
    res = session.execute(update(NotificationDelivery).where(
        NotificationDelivery.candidate_id == candidate_id, NotificationDelivery.status == "failed",
    ).values(status="pending", attempts=0, next_attempt_at=utcnow()))
    return int(getattr(res, "rowcount", 0) or 0)


def delivery_summary(session: Session, c: Candidate) -> dict[str, Any]:
    """Notification status for the dashboard: what's set up and how recent deliveries went."""
    s = get_settings()
    since = utcnow() - timedelta(days=7)
    rows = session.execute(select(NotificationDelivery.status, func.count()).where(
        NotificationDelivery.candidate_id == c.id, NotificationDelivery.created_at >= since,
    ).group_by(NotificationDelivery.status)).all()
    counts = {status: n for status, n in rows}
    last_problem = session.scalar(select(NotificationDelivery.last_error).where(
        NotificationDelivery.candidate_id == c.id, NotificationDelivery.status.in_(("failed", "skipped")),
    ).order_by(NotificationDelivery.id.desc()).limit(1))
    ch = c.channels or {}
    server = {"email": bool(s.smtp_host and s.smtp_from), "telegram": bool(s.telegram_bot_token),
              "slack": bool(s.slack_webhook_url)}
    profile = {"email": bool(ch.get("email")), "telegram": bool(ch.get("telegram_chat_id")), "slack": bool(ch.get("slack"))}
    return {
        "channels": [{"channel": k, "on_profile": profile[k], "server_ready": server[k]} for k in server],
        "active": [k for k in server if profile[k] and server[k]],
        "last_7_days": {k: counts.get(k, 0) for k in ("sent", "pending", "sending", "failed", "skipped")},
        "last_problem": last_problem,
        "unread_alerts": session.scalar(select(func.count()).select_from(Alert).where(
            Alert.candidate_id == c.id, Alert.read_at.is_(None))) or 0,
    }
