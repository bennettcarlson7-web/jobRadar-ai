"""Explainable application quality scores.

Five dimensions, each 0-100 with a reason, weighted by the organization's policy (default 30/30/20/10/10):
  relevance        how well the candidate fits the job (match fit score at the time of applying, eligibility)
  accuracy         materials verified against the candidate's approved facts and approved before use
  personalization  a tailored (not generic) resume, and a cover letter where one was prepared
  completeness     resume attached, official application link, submission reference
  timeliness       time from publication (or discovery) to submission
Managers can override the total; the override and its reason are kept with the application.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import Application, ApplicationMaterial
from app.team.policy import DEFAULTS


def _relevance(app: Application) -> tuple[float, str]:
    snap = app.match_snapshot or {}
    fit = snap.get("fit_score")
    if fit is None:
        return 50.0, "No match data (application made outside JobRadar or before scoring)"
    score = float(fit)
    note = f"Fit {fit:.0f}/100 when the application was prepared"
    if snap.get("eligibility") == "ineligible":
        return 0.0, note + "; the candidate was not eligible"
    if snap.get("eligibility") == "needs_review":
        score *= 0.85
        note += "; eligibility needed verification"
    return round(score, 1), note


def _accuracy(db: Session, app: Application) -> tuple[float, str]:
    m = db.get(ApplicationMaterial, app.material_id) if app.material_id else None
    if m is None:
        return 60.0, "No tailored resume attached; accuracy could not be checked against approved facts"
    v = m.verification or {}
    if m.status != "approved":
        return 30.0, "The attached resume was not approved before submission"
    if not v.get("passed", False):
        return 40.0, "The resume has unresolved verification issues: " + "; ".join(v.get("issues", [])[:2])
    return 100.0, "Resume verified against the candidate's approved facts and approved"


def _personalization(db: Session, app: Application) -> tuple[float, str]:
    m = db.get(ApplicationMaterial, app.material_id) if app.material_id else None
    if m is None or m.kind != "tailored_resume":
        return 30.0, "A generic resume was used"
    changed = (m.content or {}) != (m.original or {})
    score = 80.0 if changed else 55.0
    note = "Resume tailored to this job" if changed else "Tailored resume is identical to the master resume"
    if app.cover_letter_id:
        score += 20.0
        note += "; cover letter prepared"
    return min(score, 100.0), note


def _completeness(app: Application) -> tuple[float, str]:
    parts = {"resume attached": bool(app.material_id or app.resume_version_id),
             "official application link": bool(app.application_url),
             "submission reference": bool((app.submission or {}).get("reference")),
             "notes or cover letter": bool(app.notes or app.cover_letter_id)}
    have = [k for k, v in parts.items() if v]
    missing = [k for k, v in parts.items() if not v]
    return 25.0 * len(have), ("Has " + ", ".join(have) if have else "Nothing recorded") + (
        "; missing " + ", ".join(missing) if missing else "")


def _timeliness(app: Application) -> tuple[float, str]:
    start = app.job_published_at or app.discovered_at
    if app.applied_at is None or start is None:
        return 50.0, "Publication time unknown"
    hours = max(0.0, (app.applied_at - start).total_seconds() / 3600)
    score = next((s for limit, s in ((24, 100.0), (72, 80.0), (168, 60.0), (336, 40.0)) if hours <= limit), 20.0)
    basis = "publication" if app.job_published_at else "discovery"
    return score, f"Submitted {hours:.0f} hours after {basis}"


def evaluate(db: Session, app: Application, policy: dict[str, Any] | None = None) -> dict[str, Any]:
    weights = (policy or DEFAULTS)["quality_weights"]
    dims = {"relevance": _relevance(app), "accuracy": _accuracy(db, app),
            "personalization": _personalization(db, app), "completeness": _completeness(app),
            "timeliness": _timeliness(app)}
    total = sum(dims[k][0] * float(weights[k]) for k in dims) / max(1.0, sum(float(w) for w in weights.values()))
    return {"total": round(total, 1), "weights": weights,
            "dimensions": {k: {"score": v[0], "reason": v[1]} for k, v in dims.items()},
            "computed_at": utcnow().isoformat()}


def score_application(db: Session, app: Application, policy: dict[str, Any] | None = None) -> dict[str, Any]:
    result = evaluate(db, app, policy)
    keep = {k: v for k, v in (app.quality or {}).items() if k in ("review_reasons", "override")}
    app.quality = {**result, **keep}
    if "override" not in keep:
        app.quality_score = result["total"]
    threshold = float((policy or DEFAULTS)["low_quality_threshold"])
    if app.quality_score is not None and app.quality_score < threshold:
        from app.team import notify

        notify.low_quality(db, app, app.quality_score, threshold)
    return result
