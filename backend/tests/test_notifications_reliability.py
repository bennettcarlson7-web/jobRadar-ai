"""Phase 5: rate-limit hints, bounded manual retry, and the delivery summary."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
import respx
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import retry_after_seconds, utcnow
from app.db import session_factory
from app.models import Candidate, NotificationDelivery, User
from app.notifications import service as notify
from tests.test_security_ai_notify import _alert_with_delivery


def test_retry_after_parsing() -> None:
    assert retry_after_seconds("30") == 30
    soon = format_datetime(datetime.now(UTC) + timedelta(seconds=90), usegmt=True)
    assert 80 <= (retry_after_seconds(soon) or 0) <= 90
    assert retry_after_seconds("99999") == 3600 and retry_after_seconds("soon") is None
    assert retry_after_seconds(None) is None


@respx.mock
def test_telegram_rate_limit_is_respected(db: Session, user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "telegram_bot_token", SecretStr("t"))
    respx.post(url__startswith="https://api.telegram.org/").mock(return_value=httpx.Response(
        429, json={"ok": False, "parameters": {"retry_after": 1800}}))
    _alert_with_delivery(db, user)
    before = utcnow()
    assert notify.deliver_pending(session_factory())["retrying"] == 1
    db.expire_all()
    d = db.scalar(select(NotificationDelivery))
    assert d is not None and d.next_attempt_at is not None
    assert d.next_attempt_at - before >= timedelta(minutes=29)  # waited as asked, not the 2-minute backoff


def test_failed_deliveries_can_be_retried_once_more_without_duplicates(db: Session, user: User,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    d = _alert_with_delivery(db, user)
    d.status, d.attempts, d.last_error = "failed", notify.MAX_ATTEMPTS, "Telegram HTTP 502"
    db.commit()
    summary = notify.delivery_summary(db, db.get(Candidate, d.candidate_id))
    assert summary["last_7_days"]["failed"] == 1 and summary["last_problem"] == "Telegram HTTP 502"
    sent: list[str] = []
    monkeypatch.setattr(notify, "send_telegram", lambda chat, text: sent.append(text))
    assert notify.retry_failed(db, d.candidate_id) == 1
    db.commit()
    assert notify.deliver_pending(session_factory())["sent"] == 1
    assert notify.retry_failed(db, d.candidate_id) == 0  # sent ones are never requeued
    db.commit()
    assert notify.deliver_pending(session_factory())["sent"] == 0 and len(sent) == 1


def test_summary_explains_which_channels_work(db: Session, user: User) -> None:
    d = _alert_with_delivery(db, user)  # the test candidate has a Telegram chat ID; the server has no bot token
    s = notify.delivery_summary(db, db.get(Candidate, d.candidate_id))
    telegram = next(c for c in s["channels"] if c["channel"] == "telegram")
    assert telegram == {"channel": "telegram", "on_profile": True, "server_ready": False} and s["active"] == []
