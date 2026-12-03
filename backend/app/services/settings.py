"""Runtime-tunable settings stored in the database, with code defaults and validation."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from sqlalchemy.orm import Session

from app.models import AppSetting

DEFAULTS: dict[str, Any] = {
    "matching.weights": {"mandatory_skills": 0.40, "experience": 0.25, "seniority": 0.15, "domain": 0.10,
                         "preferred_skills": 0.10},
    "priority.weights": {"fit": 0.55, "freshness": 0.20, "preferences": 0.10, "eligibility": 0.10,
                         "employer": 0.05},
    "priority.referral_bonus": 5.0,
    "priority.thresholds": {"apply_now": 85.0, "review": 70.0, "consider": 55.0},
    "matching.llm_review_min_fit": 70.0,
    "matching.retrieval_min_similarity": 0.05,
    "ai.daily_token_budget": 200_000,
    "ai.monthly_cost_cap_usd": 30.0,
    "ai.llm_extraction_enabled": True,
    "ai.llm_review_enabled": True,
    "alerts.digest_hours": 24,
    "retention.closed_job_days": 120,
    "retention.raw_payload_days": 30,
    "retention.resume_documents_days": 0,  # 0 = keep until the candidate deletes them
    # Longest wait between checks of one employer, by employer priority (0 low .. 3 dream employer).
    # Busy boards are checked sooner (see collectors/runner.py); the scheduler must run at least this often.
    "polling.priority_minutes": {"0": 60, "1": 30, "2": 15, "3": 15},
}


def _validate(key: str, value: Any) -> Any:
    if key not in DEFAULTS:
        raise ValueError(f"Unknown setting: {key}")
    default = DEFAULTS[key]
    if isinstance(default, dict):
        if not isinstance(value, dict) or set(value) != set(default):
            raise ValueError(f"{key} must have exactly these keys: {sorted(default)}")
        clean = {k: float(v) for k, v in value.items()}
        if any(v < 0 for v in clean.values()):
            raise ValueError("Values must be non-negative")
        if key.endswith(".weights"):
            total = sum(clean.values())
            if abs(total - 1.0) > 0.001:
                raise ValueError(f"Weights must sum to 1.0 (got {total:.3f})")
        if key == "polling.priority_minutes" and any(not 5 <= v <= 1440 for v in clean.values()):
            raise ValueError("Polling intervals must be between 5 and 1440 minutes")
        if key == "priority.thresholds" and not (clean["apply_now"] > clean["review"] > clean["consider"]):
            raise ValueError("Thresholds must satisfy apply_now > review > consider")
        return clean
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        return value
    if isinstance(default, int | float):
        v = type(default)(value)
        if v < 0:
            raise ValueError(f"{key} must be non-negative")
        return v
    return value


CACHE_KEY = "settings_cache"


def get_setting(session: Session, key: str) -> Any:
    # Inside a matching run (see `cached_settings`) each setting is read once, not once per job.
    cache: dict[str, Any] | None = session.info.get(CACHE_KEY)
    if cache is not None and key in cache:
        return deepcopy(cache[key])
    row = session.get(AppSetting, key)
    value = row.value if row is not None else DEFAULTS[key]
    if cache is not None:
        cache[key] = deepcopy(value)
    return deepcopy(value)


class cached_settings:  # noqa: N801 (used as a context manager)
    """Read each setting at most once while the block runs (settings don't change mid-run)."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.owner = False

    def __enter__(self) -> None:
        if CACHE_KEY not in self.session.info:
            self.session.info[CACHE_KEY] = {}
            self.owner = True

    def __exit__(self, *exc: object) -> None:
        if self.owner:
            self.session.info.pop(CACHE_KEY, None)


def all_settings(session: Session) -> dict[str, Any]:
    return {k: get_setting(session, k) for k in DEFAULTS}


def set_setting(session: Session, key: str, value: Any) -> Any:
    clean = _validate(key, value)
    session.info.pop(CACHE_KEY, None)
    row = session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value=clean))
    else:
        row.value = clean
    return clean
