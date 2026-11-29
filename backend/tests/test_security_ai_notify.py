"""SSRF protection, sanitizing, log redaction, AI budgets/caching/injection handling, notification retries."""
from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.providers import LLMResult, ProviderUnavailable, structured_call
from app.core.logging import redact
from app.core.security import UnsafeURLError, sanitize_html, validate_public_url
from app.db import session_factory
from app.matching.extract import refine_with_llm
from app.models import AIUsage, Alert, JobPosting, NotificationDelivery, User
from app.notifications import service as notify
from app.services.settings import set_setting
from tests.conftest import NOW, hours, ingest, job, make_candidate, make_source


@pytest.mark.parametrize("url", [
    "http://localhost/admin", "http://127.0.0.1:8000/api", "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data",
    "http://[::1]/", "file:///etc/passwd", "gopher://x", "http://user:pw@example.com/", "http://example.com:6379/",
    "http://metadata.internal/", "http://0.0.0.0/", "http://[::ffff:127.0.0.1]/",
])
def test_ssrf_rejects_internal_targets(url: str) -> None:
    with pytest.raises(UnsafeURLError):
        validate_public_url(url, resolve=False)


def test_ssrf_allows_public_https() -> None:
    assert validate_public_url("https://boards.greenhouse.io/acme", resolve=False)


def test_html_sanitizer() -> None:
    dirty = '<p onclick="x()">Hi<script>alert(1)</script><a href="javascript:alert(1)">x</a><iframe src=//e></iframe></p>'
    clean = sanitize_html(dirty)
    for bad in ("onclick", "<script", "javascript:", "<iframe"):
        assert bad not in clean
    assert 'rel="noopener noreferrer nofollow"' in sanitize_html('<a href="https://x.io">x</a>')


def test_log_redaction() -> None:
    text = redact("mail jane.doe@example.com call +1 (555) 123-4567 key sk-abcdefghijklmnopqrstuv")
    assert "jane" not in text and "555" not in text and "sk-abc" not in text


class Out(BaseModel):
    answer: str


class FakeProvider:
    name, model = "fake", "fake-model"

    def __init__(self, data: dict[str, Any] | None = None, fail: bool = False):
        self.calls: list[tuple[str, str]] = []
        self.data, self.fail = data or {"answer": "ok"}, fail

    def complete_json(self, system: str, user: str, schema_model: type[BaseModel], max_tokens: int) -> LLMResult:
        self.calls.append((system, user))
        if self.fail:
            raise ProviderUnavailable("down")
        return LLMResult(self.data, 1000, 200, self.model)


def test_llm_cache_budget_and_usage(db: Session) -> None:
    fp = FakeProvider()
    kw = dict(purpose="t", prompt_version="1", system="sys", user="u", schema_model=Out, provider=fp)
    assert structured_call(db, **kw).answer == "ok"  # type: ignore[arg-type,union-attr]
    assert structured_call(db, **kw).answer == "ok"  # type: ignore[arg-type,union-attr]
    assert len(fp.calls) == 1  # second call served from the content-hash cache
    assert "untrusted DATA" in fp.calls[0][0]  # prompt-injection guard always appended
    rows = db.scalars(select(AIUsage)).all()
    assert [r.cached for r in rows] == [False, True] and rows[0].input_tokens == 1000
    set_setting(db, "ai.daily_token_budget", 500)
    assert structured_call(db, **{**kw, "user": "other"}) is None  # type: ignore[arg-type]
    assert len(fp.calls) == 1 and db.scalars(select(AIUsage)).all()[-1].error == "budget exhausted"


def test_llm_failures_and_invalid_output_return_none(db: Session) -> None:
    assert structured_call(db, purpose="t", prompt_version="1", system="s", user="a", schema_model=Out,
                           provider=FakeProvider(fail=True)) is None
    assert structured_call(db, purpose="t", prompt_version="1", system="s", user="b", schema_model=Out,
                           provider=FakeProvider(data={"wrong": 1})) is None
    assert all(not r.success for r in db.scalars(select(AIUsage)))


def test_llm_extraction_cannot_add_skills_absent_from_posting(db: Session, user: User, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    src = make_source(db)
    ingest(db, src, [job("1", desc="We build things. " * 30 + "\nYou will write Python every day.")], NOW)
    p = db.scalar(select(JobPosting))
    from app.matching import extract as ex_mod

    fake = FakeProvider(data={"required_skills": ["Python", "Haskell"], "seniority": "senior",
                              "remote_scope": "worldwide", "sponsorship": "unknown"})
    monkeypatch.setattr(ex_mod, "structured_call",
                        lambda session, **kw: structured_call(session, provider=fake, **kw))
    result = refine_with_llm(db, p, ex_mod.extract_rules(p))
    req = {s for s, _ in result.required_skills}
    assert "Python" in req and "Haskell" not in req and result.extractor == "rules+llm"


def _alert_with_delivery(db: Session, user: User) -> NotificationDelivery:
    src = make_source(db)
    ingest(db, src, [job("0", "Placeholder")], NOW - hours(2))
    make_candidate(db, user, alert_min_priority=0, channels={"telegram_chat_id": "99"})
    ingest(db, src, [job("0", "Placeholder"), job("1", published=NOW - hours(0.1))], NOW)
    from app.matching.pipeline import process_pending

    process_pending(db, allow_llm=False)
    db.commit()
    d = db.scalar(select(NotificationDelivery))
    assert d is not None
    return d


def test_delivery_retries_then_succeeds_and_never_duplicates(db: Session, user: User, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _alert_with_delivery(db, user)
    sent: list[str] = []
    attempts = {"n": 0}

    def flaky(chat_id: str, text: str) -> None:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise notify.DeliveryError("temporary")
        sent.append(text)

    monkeypatch.setattr(notify, "send_telegram", flaky)
    assert notify.deliver_pending(session_factory())["retrying"] == 1
    db.expire_all()
    d = db.scalar(select(NotificationDelivery))
    assert d.status == "pending" and d.attempts == 1 and d.next_attempt_at is not None
    d.next_attempt_at = NOW - hours(1)
    db.commit()
    assert notify.deliver_pending(session_factory())["sent"] == 1
    assert notify.deliver_pending(session_factory()) == {"sent": 0, "failed": 0, "retrying": 0, "skipped": 0}
    assert len(sent) == 1 and "Fit score" in sent[0] and "Apply:" in sent[0]


def test_unconfigured_channel_is_skipped_not_retried(db: Session, user: User) -> None:
    _alert_with_delivery(db, user)  # telegram bot token is not configured in tests
    stats = notify.deliver_pending(session_factory())
    assert stats["skipped"] == 1
    db.expire_all()
    assert db.scalar(select(NotificationDelivery)).status == "skipped"
    assert db.scalar(select(Alert)) is not None  # the in-app alert still exists
