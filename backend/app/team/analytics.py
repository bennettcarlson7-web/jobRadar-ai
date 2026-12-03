"""Manager command center: team KPIs, bidder and candidate performance, breakdowns and reports.

Definitions (every metric returns its value, its denominator `n` and a plain-language definition):
- A *verified submission* is an application with a recorded submission confirmation. Status changes are
  never counted; each application counts once.
- *Response* and *interview* rates use application cohorts: only applications submitted at least
  `response_cohort_days` ago (and inside the date range) are in the denominator, so recent applications are
  not counted as unanswered.
- Demo (synthetic) candidates and their applications are excluded everywhere.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import mean
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import (
    Application,
    Candidate,
    CandidateBidder,
    Interview,
    JobAssignment,
    JobMatch,
    JobPosting,
    Organization,
    OrganizationMembership,
    ResumeVersion,
    User,
)
from app.team.policy import PRIORITY_ORDER, policy

_FAMILIES = [
    ("management", r"\b(manager|director|head of|vp|chief|cto)\b"),
    ("ml_ai", r"\b(machine learning|ml|ai|llm|applied scientist|research (engineer|scientist))\b"),
    ("data", r"\b(data|analytics|analyst|bi)\b"),
    ("devops_platform", r"\b(devops|sre|site reliability|platform|infrastructure|cloud)\b"),
    ("security", r"\b(security|appsec)\b"),
    ("mobile", r"\b(ios|android|mobile)\b"),
    ("frontend", r"\b(front[- ]?end|ui engineer|react)\b"),
    ("fullstack", r"\b(full[- ]?stack)\b"),
    ("backend", r"\b(back[- ]?end|java|python|golang|go engineer|api|distributed systems)\b"),
    ("qa", r"\b(qa|quality|test)\b"),
]
ROLE_FAMILIES = [f for f, _ in _FAMILIES] + ["software_other"]


def role_family(title: str) -> str:
    t = title.lower()
    for fam, pat in _FAMILIES:
        if re.search(pat, t):
            return fam
    return "software_other"


@dataclass
class Filters:
    start: datetime
    end: datetime
    candidate_id: int | None = None
    bidder_id: int | None = None
    company_id: int | None = None
    source_kind: str | None = None
    role_family: str | None = None
    status: str | None = None
    min_quality: float | None = None
    max_quality: float | None = None
    min_match: float | None = None
    max_match: float | None = None


def metric(value: Any, n: int | None, definition: str, unit: str | None = None) -> dict[str, Any]:
    return {"value": value, "n": n, "definition": definition, "unit": unit}


def _rate(num: int, den: int, definition: str) -> dict[str, Any]:
    return metric(round(num / den, 3) if den else None, den, definition, "ratio")


def _apps(db: Session, org_id: int, f: Filters) -> list[Application]:
    q = (select(Application).join(Candidate, Candidate.id == Application.candidate_id)
         .where(Application.organization_id == org_id, Candidate.is_demo.is_(False)))
    if f.candidate_id:
        q = q.where(Application.candidate_id == f.candidate_id)
    if f.bidder_id:
        q = q.where(Application.bidder_id == f.bidder_id)
    if f.company_id:
        q = q.where(Application.company_id == f.company_id)
    if f.source_kind:
        q = q.where(Application.source_kind == f.source_kind)
    if f.status:
        q = q.where(Application.status == f.status)
    if f.min_quality is not None:
        q = q.where(Application.quality_score >= f.min_quality)
    if f.max_quality is not None:
        q = q.where(Application.quality_score <= f.max_quality)
    apps = list(db.scalars(q))
    if f.role_family:
        apps = [a for a in apps if role_family(a.job_title) == f.role_family]
    if f.min_match is not None or f.max_match is not None:
        def fit(a: Application) -> float | None:
            return (a.match_snapshot or {}).get("fit_score")
        apps = [a for a in apps if fit(a) is not None
                and (f.min_match is None or fit(a) >= f.min_match)  # type: ignore[operator]
                and (f.max_match is None or fit(a) <= f.max_match)]  # type: ignore[operator]
    return apps


def _submitted(apps: list[Application], f: Filters) -> list[Application]:
    return [a for a in apps if a.submission is not None and a.applied_at and f.start <= a.applied_at < f.end]


def _cohort(apps: list[Application], f: Filters, days: int, now: datetime) -> list[Application]:
    cutoff = now - timedelta(days=days)
    return [a for a in _submitted(apps, f) if a.applied_at and a.applied_at <= cutoff]


def _hours(a: datetime | None, b: datetime | None) -> float | None:
    return (b - a).total_seconds() / 3600 if a and b and b >= a else None


def _avg(values: list[float]) -> float | None:
    return round(mean(values), 1) if values else None


def _weekdays(f: Filters) -> int:
    days = 0
    d = f.start
    while d < f.end:
        days += d.weekday() < 5
        d += timedelta(days=1)
    return max(1, days)


# --- Overview -----------------------------------------------------------------------------------

def overview(db: Session, org: Organization, f: Filters, tz: str = "UTC") -> dict[str, Any]:
    pol = policy(org)
    now = utcnow()
    local_today = now.astimezone(ZoneInfo(tz)).replace(hour=0, minute=0, second=0, microsecond=0)
    today = local_today.astimezone(ZoneInfo("UTC"))
    apps = _apps(db, org.id, f)
    submitted = _submitted(apps, f)
    cohort = _cohort(apps, f, int(pol["response_cohort_days"]), now)
    labels = PRIORITY_ORDER[PRIORITY_ORDER.index(pol["pool_min_priority"]):]
    cand_ids = list(db.scalars(select(Candidate.id).where(
        Candidate.organization_id == org.id, Candidate.is_demo.is_(False), Candidate.active.is_(True),
        Candidate.authorization_status == "authorized")))
    new_today = db.scalar(select(func.count()).select_from(JobMatch).join(
        JobPosting, JobPosting.id == JobMatch.posting_id).where(
        JobMatch.candidate_id.in_(cand_ids or [-1]), JobMatch.eligibility == "eligible",
        JobMatch.priority_label.in_(labels), JobPosting.first_seen_at >= today,
        JobPosting.canonical_id.is_(None))) or 0
    today_apps = [a for a in apps if a.submission is not None and a.applied_at and a.applied_at >= today]
    upcoming = db.scalar(select(func.count()).select_from(Interview).join(
        Application, Application.id == Interview.application_id).join(
        Candidate, Candidate.id == Application.candidate_id).where(
        Application.organization_id == org.id, Candidate.is_demo.is_(False), Interview.scheduled_at >= now)) or 0
    gaps = [h for a in submitted if (h := _hours(a.job_published_at, a.applied_at)) is not None]
    quality = [a.quality_score for a in submitted if a.quality_score is not None]
    responded = [a for a in submitted if a.recruiter_response_at and f.start <= a.recruiter_response_at < f.end]
    kpis = {
        "active_candidates": metric(len(cand_ids), None, "Authorized, active candidate profiles"),
        "active_bidders": metric(len(_bidders(db, org.id)), None, "Active members with the bidder role"),
        "new_opportunities_today": metric(new_today, None, "Eligible candidate-job matches at or above the pool "
                                          "priority, for jobs first seen today"),
        "applications_today": metric(len(today_apps), None, "Verified submissions recorded today"),
        "applications_submitted": metric(len(submitted), None, "Verified submissions in the date range"),
        "awaiting_review": metric(sum(1 for a in apps if a.draft_stage == "awaiting_review" and a.status == "draft"), None,
                                  "Applications waiting for a reviewer now"),
        "recruiter_responses": metric(len(responded), None, "Applications with a first recruiter response in the "
                                      "date range"),
        "interviews_scheduled": metric(upcoming, None, "Upcoming interviews"),
        "response_rate": _rate(sum(1 for a in cohort if a.recruiter_response_at), len(cohort),
                               f"Responses / submissions at least {pol['response_cohort_days']} days old"),
        "interview_conversion": _rate(sum(1 for a in cohort if a.first_interview_at), len(cohort),
                                      f"Interviews / submissions at least {pol['response_cohort_days']} days old"),
        "average_quality": metric(_avg(quality), len(quality), "Mean quality score of verified submissions",
                                  "score"),
        "avg_posting_to_application_hours": metric(_avg(gaps), len(gaps), "Mean hours from publication to "
                                                   "submission (jobs with a known publication time)", "hours"),
        "duplicate_attempts_blocked": metric(sum(a.duplicate_attempts for a in apps), None,
                                             "Attempts to start a second application for the same candidate "
                                             "and job"),
    }
    return {"range": {"start": f.start.isoformat(), "end": f.end.isoformat()}, "kpis": kpis,
            "pipeline": dict(Counter(a.status for a in apps)),
            "bidders": bidder_table(db, org, f, apps), "candidates": candidate_table(db, org, f, apps),
            "breakdowns": breakdowns(db, org, f, apps), "excluded": "Demo (synthetic) data is excluded"}


def _bidders(db: Session, org_id: int) -> list[tuple[int, str]]:
    rows = db.execute(select(User.id, User.display_name, User.email).join(
        OrganizationMembership, OrganizationMembership.user_id == User.id).where(
        OrganizationMembership.organization_id == org_id, OrganizationMembership.role == "bidder",
        OrganizationMembership.active.is_(True)).order_by(User.id)).all()
    return [(uid, name or email) for uid, name, email in rows]


# --- Bidders ------------------------------------------------------------------------------------

def bidder_table(db: Session, org: Organization, f: Filters, apps: list[Application]) -> list[dict[str, Any]]:
    pol = policy(org)
    now = utcnow()
    weights = pol["performance_weights"]
    days = _weekdays(f)
    targets = dict(db.execute(select(OrganizationMembership.user_id, OrganizationMembership.daily_target).where(
        OrganizationMembership.organization_id == org.id)).all())
    by_bidder: dict[int, list[Application]] = defaultdict(list)
    for a in apps:
        if a.bidder_id:
            by_bidder[a.bidder_id].append(a)
    cands = Counter(db.scalars(select(CandidateBidder.user_id).where(CandidateBidder.organization_id == org.id)))
    open_rows = db.execute(select(JobAssignment.bidder_id, func.count()).where(
        JobAssignment.organization_id == org.id, JobAssignment.status.in_(
            ("assigned", "claimed", "in_progress", "awaiting_review", "ready_to_apply"))).group_by(
        JobAssignment.bidder_id)).all()
    open_work = {uid: n for uid, n in open_rows}
    done_rows = db.execute(select(JobAssignment.bidder_id, JobAssignment.assigned_at, JobAssignment.completed_at)
                           .where(JobAssignment.organization_id == org.id, JobAssignment.status == "completed",
                                  JobAssignment.completed_at >= f.start, JobAssignment.completed_at < f.end)).all()
    completed: dict[int, list[float]] = defaultdict(list)
    for uid, a_at, c_at in done_rows:
        if uid:
            h = _hours(a_at, c_at)
            completed[uid].append(h if h is not None else 0.0)
    all_cohort = _cohort(apps, f, int(pol["response_cohort_days"]), now)
    team_rate = (sum(1 for a in all_cohort if a.recruiter_response_at) / len(all_cohort)) if all_cohort else None
    rows = []
    for uid, name in _bidders(db, org.id):
        mine = by_bidder.get(uid, [])
        sub = _submitted(mine, f)
        cohort = _cohort(mine, f, int(pol["response_cohort_days"]), now)
        q = [a.quality_score for a in sub if a.quality_score is not None]
        timely = [float(a.quality["dimensions"]["timeliness"]["score"]) for a in sub
                  if a.quality and "dimensions" in a.quality]
        responses = sum(1 for a in cohort if a.recruiter_response_at)
        interviews = sum(1 for a in cohort if a.first_interview_at)
        reworked = sum(1 for a in sub if a.rework_count)
        dupes = sum(a.duplicate_attempts for a in mine)
        target = (targets.get(uid) or pol["daily_target_default"]) * days
        components: dict[str, dict[str, Any]] = {
            "quality": {"score": _avg(q), "why": f"Mean quality of {len(q)} submissions"},
            "volume": {"score": round(min(100.0, 100.0 * len(sub) / target), 1) if target else None,
                       "why": f"{len(sub)} verified of a {target:g} target ({days} working days)"},
            "timeliness": {"score": _avg(timely), "why": "Mean timeliness score of submissions"},
            "response": {"score": None, "why": f"Only {len(cohort)} submissions old enough (needs "
                                               f"{pol['min_sample']})"},
            "compliance": {"score": max(0.0, 100.0 - 10 * dupes - (50.0 * reworked / len(sub) if sub else 0)),
                           "why": f"{dupes} duplicate attempts, {reworked} reworked submissions"},
        }
        if len(cohort) >= int(pol["min_sample"]) and team_rate:
            rate = responses / len(cohort)
            components["response"] = {"score": round(min(100.0, 50.0 * rate / team_rate), 1),
                                      "why": f"Response rate {rate:.0%} vs team {team_rate:.0%} (team = 50)"}
        used = {k: v for k, v in components.items() if v["score"] is not None}
        wsum = sum(float(weights[k]) for k in used)
        perf = (round(sum(float(v["score"]) * float(weights[k]) for k, v in used.items()) / wsum, 1)
                if wsum and sub else None)  # no verified submissions yet: no score, not a misleading one
        rows.append({
            "bidder_id": uid, "name": name, "assigned_candidates": cands.get(uid, 0),
            "assigned_opportunities": open_work.get(uid, 0), "completed_applications": len(completed.get(uid, [])),
            "verified_submissions": len(sub), "awaiting_review": sum(1 for a in mine if a.status == "draft" and a.draft_stage == "awaiting_review"),
            "quality_score": _avg(q), "avg_completion_hours": _avg(completed.get(uid, [])),
            "recruiter_responses": responses, "interviews": interviews,
            "response_rate": round(responses / len(cohort), 3) if cohort else None, "cohort_size": len(cohort),
            "rework_rate": round(reworked / len(sub), 3) if sub else None, "duplicate_attempts": dupes,
            "daily_target": targets.get(uid) or pol["daily_target_default"],
            "performance": {"score": perf, "components": components, "weights": weights,
                            "note": "Weights renormalized over components with enough data"},
        })
    return rows


# --- Candidates ---------------------------------------------------------------------------------

def candidate_table(db: Session, org: Organization, f: Filters, apps: list[Application]) -> list[dict[str, Any]]:
    from app.candidates.autofill import readiness

    pol = policy(org)
    labels = PRIORITY_ORDER[PRIORITY_ORDER.index(pol["pool_min_priority"]):]
    since = utcnow() - timedelta(days=int(pol["pool_max_age_days"]))
    names = {uid: n for uid, n in _bidders(db, org.id)}
    bidders: dict[int, list[str]] = defaultdict(list)
    for cid, uid in db.execute(select(CandidateBidder.candidate_id, CandidateBidder.user_id).where(
            CandidateBidder.organization_id == org.id)):
        if uid in names:
            bidders[cid].append(names[uid])
    qualified = dict(db.execute(select(JobMatch.candidate_id, func.count()).join(
        JobPosting, JobPosting.id == JobMatch.posting_id).where(
        JobMatch.eligibility != "ineligible", JobMatch.priority_label.in_(labels), JobPosting.status == "open",
        JobPosting.canonical_id.is_(None), JobPosting.first_seen_at >= since).group_by(JobMatch.candidate_id)).all())
    by_cand: dict[int, list[Application]] = defaultdict(list)
    for a in apps:
        by_cand[a.candidate_id].append(a)
    q = select(Candidate).where(Candidate.organization_id == org.id, Candidate.is_demo.is_(False))
    if f.candidate_id:
        q = q.where(Candidate.id == f.candidate_id)
    rows = []
    for c in db.scalars(q.order_by(Candidate.id)):
        mine = by_cand.get(c.id, [])
        sub = _submitted(mine, f)
        rows.append({
            "candidate_id": c.id, "label": c.label, "internal_ref": c.internal_ref,
            "authorization_status": c.authorization_status, "active": c.active,
            "assigned_bidders": bidders.get(c.id, []), "readiness": readiness(db, c)["score"],
            "qualified_opportunities": qualified.get(c.id, 0), "applications_submitted": len(sub),
            "recruiter_responses": sum(1 for a in sub if a.recruiter_response_at),
            "interviews": sum(1 for a in sub if a.first_interview_at),
            "offers": sum(1 for a in mine if a.status == "offer_received"),
            "pipeline": dict(Counter(a.status for a in mine)),
            "daily_target": c.daily_target,
        })
    return rows


# --- Breakdowns and reports ---------------------------------------------------------------------

def breakdowns(db: Session, org: Organization, f: Filters, apps: list[Application]) -> dict[str, Any]:
    pol = policy(org)
    cohort_ids = {a.id for a in _cohort(apps, f, int(pol["response_cohort_days"]), utcnow())}
    versions = dict(db.execute(select(ResumeVersion.id, ResumeVersion.name)).all())

    def group(key: Any) -> list[dict[str, Any]]:
        g: dict[str, list[Application]] = defaultdict(list)
        for a in _submitted(apps, f):
            g[str(key(a))].append(a)
        out: list[dict[str, Any]] = []
        for k, items in g.items():
            coh = [a for a in items if a.id in cohort_ids]
            out.append({"key": k, "submitted": len(items),
                        "quality": _avg([a.quality_score for a in items if a.quality_score is not None]),
                        "cohort": len(coh), "responses": sum(1 for a in coh if a.recruiter_response_at),
                        "response_rate": round(sum(1 for a in coh if a.recruiter_response_at) / len(coh), 3)
                        if coh else None})
        return sorted(out, key=lambda r: -len(g[r["key"]]))[:20]

    return {"by_source": group(lambda a: a.source_kind or "unknown"),
            "by_employer": group(lambda a: a.company_name),
            "by_resume_version": group(lambda a: versions.get(a.resume_version_id, "Tailored / none")
                                       if a.resume_version_id else "None recorded"),
            "by_role_family": group(lambda a: role_family(a.job_title))}


def report(db: Session, org: Organization, period: str, tz: str = "UTC") -> dict[str, Any]:
    days = {"day": 1, "week": 7, "month": 30}[period]
    end = utcnow()
    f = Filters(start=end - timedelta(days=days), end=end)
    data = overview(db, org, f, tz)
    series: dict[str, int] = Counter()
    zone = ZoneInfo(tz)
    for a in _submitted(_apps(db, org.id, f), f):
        assert a.applied_at is not None
        series[a.applied_at.astimezone(zone).date().isoformat()] += 1
    data["period"] = period
    data["submissions_per_day"] = [{"date": d, "count": series[d]} for d in sorted(series)]
    return data
