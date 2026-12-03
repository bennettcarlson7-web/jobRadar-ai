"""Organization policies: workload, review rules and scoring weights, with safe defaults.

Stored per organization in organizations.settings; anything missing falls back to DEFAULTS.
"""
from __future__ import annotations

import copy
from typing import Any

from app.models import Organization

DEFAULTS: dict[str, Any] = {
    # Assignment
    "auto_assign": True,               # assign pool opportunities to bidders automatically
    "pool_min_priority": "consider",   # lowest priority label that enters the work pool
    "pool_max_age_days": 7,            # older postings stay out of the pool
    "claim_ttl_hours": 4,              # a claim or assignment not started within this returns to the pool
    "stale_after_hours": 24,           # work in progress untouched this long is flagged to managers
    "max_open_per_bidder": 15,         # auto-assignment never exceeds this many open items per bidder
    "daily_target_default": 10,        # verified applications per bidder per day
    # Review policies
    "review": {
        "first_applications": 5,       # every bidder's first N applications are reviewed
        "low_confidence": True,        # matches with low confidence
        "missing_mandatory": True,     # applications with missing mandatory qualifications
        "sample_percent": 10,          # random sample of the rest
        "after_rejection": True,       # applications whose earlier review requested corrections
    },
    # Application quality (sum to 100)
    "quality_weights": {"relevance": 30, "accuracy": 30, "personalization": 20, "completeness": 10,
                        "timeliness": 10},
    "low_quality_threshold": 60,
    # Balanced bidder performance (sum to 100)
    "performance_weights": {"quality": 35, "volume": 25, "timeliness": 15, "response": 15, "compliance": 10},
    "email_retention_days": 180,       # stored email excerpts are deleted after this many days
    "follow_up_after_days": 7,         # no reply this long after submission -> follow-up task
    "response_cohort_days": 14,        # applications must be this old to count in response/interview rates
    "min_sample": 5,                   # below this the rate is reported but not used in performance scores
}

PRIORITY_ORDER = ["low", "consider", "review", "apply_now"]


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


def policy(org: Organization | None) -> dict[str, Any]:
    return _merge(DEFAULTS, (org.settings if org else None) or {})


def validate_update(update: dict[str, Any]) -> dict[str, Any]:
    """Keep only known keys with sane values; raises ValueError on bad input."""
    merged = _merge(DEFAULTS, update)
    for key in ("quality_weights", "performance_weights"):
        total = sum(float(v) for v in merged[key].values())
        if abs(total - 100) > 0.01:
            raise ValueError(f"{key} must add up to 100 (got {total:g})")
        if any(float(v) < 0 for v in merged[key].values()):
            raise ValueError(f"{key} cannot be negative")
    if merged["pool_min_priority"] not in PRIORITY_ORDER:
        raise ValueError("pool_min_priority must be one of " + ", ".join(PRIORITY_ORDER))
    for key in ("claim_ttl_hours", "stale_after_hours", "max_open_per_bidder", "daily_target_default",
                "response_cohort_days", "min_sample", "pool_max_age_days", "email_retention_days",
                "follow_up_after_days"):
        if not (0 < float(merged[key]) <= 10_000):
            raise ValueError(f"{key} is out of range")
    pct = merged["review"]["sample_percent"]
    if not (0 <= float(pct) <= 100):
        raise ValueError("review.sample_percent must be between 0 and 100")
    return merged
