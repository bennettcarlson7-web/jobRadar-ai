"""Cost-aware matching cascade.

  1. Metadata filter     closed postings, duplicates, clearly non-engineering titles     (free)
  2. Rules               requirement extraction + mandatory eligibility                  (free)
  3. Retrieval           embedding similarity between job and candidate profile          (cached)
  4. Deterministic score explainable fit + priority                                      (free)
  5. LLM review          only for eligible, high-fit matches within the token budget     (paid, optional)
"""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.ai.providers import structured_call
from app.core.events import emit
from app.core.logging import redact
from app.core.timeutil import utcnow
from app.matching.eligibility import evaluate_eligibility
from app.matching.embeddings import cosine, embed_cached, hashing_embedder
from app.matching.extract import EXTRACTOR_VERSION, extract_rules, refine_with_llm
from app.matching.facts import CandidateFacts, build_facts
from app.matching.roletrack import classify_role_track
from app.matching.scoring import (
    SCORING_VERSION,
    compute_fit,
    compute_priority,
    job_text,
    match_confidence,
    recommended_action,
)
from app.models import (
    Alert,
    Candidate,
    JobMatch,
    JobPosting,
    JobRequirements,
    JobSkill,
    NotificationDelivery,
    ResumeVersion,
)
from app.services.settings import cached_settings, get_setting

logger = logging.getLogger("jobradar.matching")
REVIEW_PROMPT_VERSION = "match-review-1"
ALERT_CLASSES = ("new_confirmed", "new_unconfirmed")
ALERT_MAX_AGE = timedelta(hours=48)
_TECH_TITLE = re.compile(
    r"engineer|developer|software|programmer|devops|sre\b|reliability|architect|platform|infrastructure|"
    r"data (scientist|engineer|platform)|machine learning|\bml\b|\bai\b|llm|backend|back-end|frontend|front-end|"
    r"full[- ]?stack|mobile|ios|android|cloud|security engineer|qa|sdet|test automation|technical lead|tech lead|"
    r"cto|research scientist|applied scientist|analytics engineer", re.I)


def is_engineering_title(title: str) -> bool:
    return bool(_TECH_TITLE.search(title or ""))


# --- Requirements -------------------------------------------------------------------------------

def analyze_posting(session: Session, p: JobPosting) -> JobRequirements:
    ex = extract_rules(p)
    ex = refine_with_llm(session, p, ex)
    r = p.requirements
    if r is None:
        r = JobRequirements(posting_id=p.id, extractor=ex.extractor, extractor_version=EXTRACTOR_VERSION,
                            content_hash=p.content_hash)
        session.add(r)
        p.requirements = r
    r.extractor, r.extractor_version, r.model = ex.extractor, EXTRACTOR_VERSION, ex.model
    r.content_hash = p.content_hash
    r.seniority, r.min_years = ex.seniority, ex.min_years
    r.role_track = classify_role_track(p.title, p.description_text or "")
    r.responsibilities, r.domains = ex.responsibilities, ex.domains
    r.remote_scope, r.allowed_countries, r.allowed_regions = ex.remote_scope, ex.allowed_countries, ex.allowed_regions
    r.timezone_range, r.work_auth, r.employment_type = ex.timezone_range, ex.work_auth, ex.employment_type
    r.compensation, r.mandatory_qualifications, r.llm_notes = ex.compensation, ex.mandatory_qualifications, ex.llm_notes
    r.extracted_at = utcnow()
    r.skills.clear()
    session.flush()
    for skill, evidence in ex.required_skills:
        r.skills.append(JobSkill(skill=skill, kind="required", evidence=evidence))
    for skill, evidence in ex.preferred_skills:
        r.skills.append(JobSkill(skill=skill, kind="preferred", evidence=evidence))
    p.analysis_status = "done"
    p.analyzed_hash = p.content_hash
    session.flush()
    return r


# --- LLM review ---------------------------------------------------------------------------------

class LLMMatchReview(BaseModel):
    verdict: str = Field(description="strong|moderate|weak")
    summary: str = Field(description="Two sentences on fit, grounded only in the supplied facts")
    strengths: list[str] = Field(default_factory=list, max_length=4)
    concerns: list[str] = Field(default_factory=list, max_length=4)
    questions_to_verify: list[str] = Field(default_factory=list, max_length=3)


REVIEW_SYSTEM = (
    "You review how well a software engineer's verified experience fits a job. Use only the candidate facts "
    "provided; never assume skills or experience that are not listed. Related technologies are not the same "
    "as direct experience. Be concise and concrete."
)


def sanitized_profile(c: Candidate, f: CandidateFacts) -> str:
    """Professional facts only: no name, contact details, employer names or location beyond country."""
    lines = [f"Years of experience: {f.years_experience if f.years_experience is not None else 'not stated'}",
             f"Target seniority: {', '.join(f.target_seniority) or 'not stated'}",
             f"Verified skills: {', '.join(sorted(f.skills)) or 'none'}",
             f"Industries: {', '.join(sorted(f.industries)) or 'not stated'}"]
    for e in f.experiences[:6]:
        bullets = [redact(b.replace(e.company, "the company")) for b in e.bullets[:5]]
        if c.full_name:
            bullets = [b.replace(c.full_name, "the candidate") for b in bullets]
        lines.append(f"- Role: {e.title} ({e.industry or 'industry not stated'}, {e.months} months)")
        lines.extend(f"    * {b}" for b in bullets)
    return "\n".join(lines)


def llm_review(session: Session, m: JobMatch, p: JobPosting, c: Candidate, f: CandidateFacts) -> None:
    req = p.requirements
    skills = ", ".join(f"{s.skill} ({s.kind})" for s in (req.skills if req else []))
    user = (f"<candidate_facts>\n{sanitized_profile(c, f)}\n</candidate_facts>\n\n"
            f"<job_posting>\nTitle: {p.title}\nExtracted skills: {skills}\n"
            f"Deterministic fit score: {m.fit_score}\n\n{(p.description_text or '')[:8000]}\n</job_posting>")
    review = structured_call(session, purpose="match_review", prompt_version=REVIEW_PROMPT_VERSION,
                             system=REVIEW_SYSTEM, user=user, schema_model=LLMMatchReview, max_tokens=1500)
    if review is None:
        return
    m.llm_assessment = {**review.model_dump(), "prompt_version": REVIEW_PROMPT_VERSION,
                        "note": "AI commentary only; the fit score is computed deterministically."}
    m.stage = "llm_reviewed"


# --- Matching -----------------------------------------------------------------------------------

def _education(session: Session, candidate_id: int) -> list[str]:
    out: list[str] = []
    for rv in session.scalars(select(ResumeVersion).where(ResumeVersion.candidate_id == candidate_id)):
        out.extend(rv.education or [])
    return out


def match_one(session: Session, p: JobPosting, c: Candidate, f: CandidateFacts, profile_vec: list[float],
              job_vec: list[float], *, allow_llm: bool, now: Any = None,
              known_matches: dict[tuple[int, int], JobMatch] | None = None) -> JobMatch:
    if known_matches is not None:  # loaded for the whole batch by process_pending
        existing = known_matches.get((p.id, c.id))
    else:
        existing = session.scalar(select(JobMatch).where(JobMatch.candidate_id == c.id, JobMatch.posting_id == p.id))
    m = existing or JobMatch(candidate_id=c.id, posting_id=p.id, stage="scored", eligibility="needs_review",
                             scoring_version=SCORING_VERSION, inputs_hash="")
    r = p.requirements
    assert r is not None
    required = [s.skill for s in r.skills if s.kind == "required"]
    thresholds = get_setting(session, "priority.thresholds")
    if r.role_track is None:  # analyzed before tracks existed: classify now (cheap, deterministic)
        r.role_track = classify_role_track(p.title, p.description_text or "")

    if not is_engineering_title(p.title):
        m.stage, m.eligibility, m.fit_score = "metadata_filtered", "needs_review", None
        m.explanation = "Not an engineering role (filtered on job title before matching)."
        m.priority_score, m.priority_label, m.recommended_action = 0.0, "low", "Not an engineering role"
        m.eligibility_checks, m.components, m.inputs_hash = [], {}, "metadata"
        m.confidence, m.confidence_label = None, None
        m.computed_at = utcnow()
        if existing is None:
            session.add(m)
        return m

    eligibility, checks = evaluate_eligibility(p, r, f, required)
    if profile_vec and job_vec and len(profile_vec) != len(job_vec):
        # One side came from a fallback: compare like with like rather than reporting 0 similarity.
        emb = hashing_embedder()
        profile_vec, job_vec = emb.embed([profile_text(f, c), job_text(p, r)])
    sim: float | None = cosine(profile_vec, job_vec) if profile_vec and job_vec else None
    fit = compute_fit(p, r, f, get_setting(session, "matching.weights"), job_vec=job_vec)
    score, label, detail = compute_priority(
        p, fit.fit_score, eligibility, f, required, get_setting(session, "priority.weights"), thresholds,
        referral=m.referral_available, referral_bonus=float(get_setting(session, "priority.referral_bonus")), now=now)

    changed = m.inputs_hash != fit.inputs_hash or m.eligibility != eligibility
    m.eligibility, m.eligibility_checks = eligibility, checks
    m.fit_score, m.components = fit.fit_score, fit.components
    m.matching_skills, m.related_skills = fit.matching_skills, fit.related_skills
    m.missing_required, m.missing_preferred = fit.missing_required, fit.missing_preferred
    m.evidence, m.gaps, m.explanation = fit.evidence, fit.gaps + [
        f"Eligibility to verify: {c_['detail']}" for c_ in checks if c_["status"] == "unknown"], fit.explanation
    m.embedding_similarity = round(sim, 4) if sim is not None else None
    m.priority_score, m.priority_label, m.priority_factors = score, label, detail
    m.recommended_action = recommended_action(label, eligibility, fit.missing_required)
    # Individual contributor vs management: a role on a track the candidate doesn't want is never a priority.
    wanted = c.role_tracks or ["ic"]
    if r.role_track not in wanted and eligibility != "ineligible":
        m.priority_label = "low"
        m.priority_factors = {**detail, "track_note": f"{r.role_track} role; you're looking for {' or '.join(wanted)} roles"}
        m.recommended_action = ("Management role: skip unless you want to move into management" if r.role_track ==
                                "management" else "Individual-contributor role: skip unless you want hands-on work")
    preferred = [s.skill for s in r.skills if s.kind == "preferred"]
    m.confidence, m.confidence_label, confidence_reasons = match_confidence(f, r.seniority, r.min_years, required,
                                                                            preferred)
    m.priority_factors = {**(m.priority_factors or {}), "confidence_reasons": confidence_reasons}
    m.scoring_version, m.inputs_hash = SCORING_VERSION, fit.inputs_hash
    m.computed_at = utcnow()
    if eligibility == "ineligible":
        m.stage = "rules_filtered"
    elif (sim is not None and sim < float(get_setting(session, "matching.retrieval_min_similarity"))
          and not fit.matching_skills):
        m.stage = "retrieval_filtered"
    elif m.stage != "llm_reviewed" or changed:
        m.stage = "scored"
    if existing is None:
        session.add(m)
    # Not flushed here: new matches are written together at the end of the batch. Code that needs `m.id`
    # (an alert, an AI review) flushes first.

    if (allow_llm and m.stage == "scored" and eligibility != "ineligible"
            and fit.fit_score >= float(get_setting(session, "matching.llm_review_min_fit"))
            and get_setting(session, "ai.llm_review_enabled") and p.discovery_class != "baseline"):
        session.flush()
        llm_review(session, m, p, c, f)
    return m


def profile_text(f: CandidateFacts, c: Candidate) -> str:
    parts = [c.headline or "", " ".join(f.desired_roles), " ".join(sorted(f.skills))]
    for e in f.experiences:
        parts.append(e.title)
        parts.extend(e.bullets)
    return "\n".join(p for p in parts if p)


def maybe_alert(session: Session, m: JobMatch, p: JobPosting, c: Candidate, now: Any = None) -> Alert | None:
    now = now or utcnow()
    if m.eligibility != "eligible" and not (m.eligibility == "needs_review" and m.priority_label in ("apply_now", "review")):
        return None
    if (m.priority_factors or {}).get("track_note"):
        return None  # a management role for someone looking for IC roles (or the reverse) never alerts
    if p.discovery_class not in ALERT_CLASSES or p.is_demo and not c.is_demo:
        return None
    if p.canonical_id is not None or p.status != "open" or now - p.first_seen_at > ALERT_MAX_AGE:
        return None
    score = m.priority_score or 0.0
    if m.eligibility == "eligible" and score >= c.alert_min_priority:
        kind = "immediate"
    elif score >= c.digest_min_priority:
        kind = "digest"
    else:
        return None
    key = f"cand:{c.id}:group:{p.group_key}"
    if m.id is None:
        session.flush()
    alert = Alert(candidate_id=c.id, posting_id=p.id, match_id=m.id, idempotency_key=key, kind=kind,
                  priority_score=score, payload=alert_payload(m, p, c))
    try:
        with session.begin_nested():
            session.add(alert)
    except IntegrityError:
        return None  # already alerted for this vacancy (or its repost / duplicate)
    session.flush()
    if kind == "immediate":
        channels = c.channels or {}
        for channel, enabled in (("email", bool(channels.get("email"))),
                                 ("telegram", bool(channels.get("telegram_chat_id"))),
                                 ("slack", bool(channels.get("slack")))):
            if enabled:
                session.add(NotificationDelivery(candidate_id=c.id, alert_id=alert.id, channel=channel,
                                                 delivery_key=f"alert:{alert.id}:{channel}", next_attempt_at=now))
    emit(session, "alert.new", {"alert_id": alert.id, "candidate_id": c.id, "kind": kind,
                                "title": p.title, "company": p.company.name}, owner_id=c.owner_id, organization_id=c.organization_id)
    return alert


def alert_payload(m: JobMatch, p: JobPosting, c: Candidate) -> dict[str, Any]:
    return {
        "company": p.company.name, "title": p.title, "location": p.location_text,
        "workplace_type": p.workplace_type, "published_at": p.published_at.isoformat() if p.published_at else None,
        "published_confidence": p.published_confidence, "first_seen_at": p.first_seen_at.isoformat(),
        "discovery_class": p.discovery_class,
        "salary": p.salary_text or (f"{p.salary_currency} {p.salary_min:,.0f}-{p.salary_max:,.0f} / {p.salary_interval}"
                                    if p.salary_min and p.salary_max else None),
        "fit_score": m.fit_score, "priority_score": m.priority_score, "priority_label": m.priority_label,
        "eligibility": m.eligibility, "matching_skills": m.matching_skills[:8], "gaps": m.gaps[:4],
        "apply_url": p.apply_url, "posting_id": p.id, "is_demo": p.is_demo,
    }


def awaiting_analysis() -> tuple[ColumnElement[bool], ...]:
    """Postings the matching queue will still process. Duplicates (canonical_id set) are never analyzed,
    so every 'still being analyzed' count must use this same filter."""
    return (JobPosting.analysis_status == "pending", JobPosting.canonical_id.is_(None), JobPosting.status == "open")


def process_pending(session: Session, *, limit: int = 300, allow_llm: bool = True,
                    candidate_ids: list[int] | None = None, posting_ids: list[int] | None = None,
                    reanalyze: bool | None = None) -> dict[str, int]:
    """Analyze new/changed postings and (re)match them against every candidate.

    Explicit `posting_ids` are re-analyzed by default; `reanalyze=False` only re-scores them (a profile changed,
    the jobs didn't), which is much faster.
    """
    with cached_settings(session):
        return _process_pending(session, limit=limit, allow_llm=allow_llm, candidate_ids=candidate_ids,
                                posting_ids=posting_ids,
                                reanalyze=(posting_ids is not None) if reanalyze is None else reanalyze)


def _process_pending(session: Session, *, limit: int, allow_llm: bool, candidate_ids: list[int] | None,
                     posting_ids: list[int] | None, reanalyze: bool) -> dict[str, int]:
    q = select(JobPosting).options(selectinload(JobPosting.company), selectinload(JobPosting.requirements))
    if posting_ids is not None:
        q = q.where(JobPosting.id.in_(posting_ids))
    else:
        q = q.where(*awaiting_analysis())
    q = q.order_by(JobPosting.first_seen_at.desc()).limit(limit)
    if posting_ids is None and session.get_bind().dialect.name == "postgresql":
        # Concurrent workers (two open tabs, a cron run during a visit) each take different postings
        # instead of analyzing the same ones and colliding on the one-requirements-row-per-posting rule.
        q = q.with_for_update(of=JobPosting, skip_locked=True)
    postings = session.scalars(q).all()
    cq = select(Candidate).options(selectinload(Candidate.skills), selectinload(Candidate.experiences))
    if candidate_ids is not None:
        cq = cq.where(Candidate.id.in_(candidate_ids))
    else:  # background matching: only candidates who authorized the work and are active
        cq = cq.where(Candidate.authorization_status == "authorized", Candidate.active.is_(True))
    candidates = session.scalars(cq).all()
    stats = {"analyzed": 0, "matched": 0, "alerts": 0, "failed": 0}
    if not postings:
        return stats

    facts = {c.id: build_facts(c, _education(session, c.id)) for c in candidates}
    profile_vecs = dict(zip([c.id for c in candidates],
                            embed_cached(session, [profile_text(facts[c.id], c) for c in candidates]) if candidates else [],
                            strict=True))
    def needs_analysis(p: JobPosting) -> bool:
        return p.requirements is None or p.analyzed_hash != p.content_hash or reanalyze

    # Load what every posting needs in one query each, instead of one query per posting.
    current = [p for p in postings if not needs_analysis(p)]
    job_vecs = dict(zip([p.id for p in current],
                        embed_cached(session, [job_text(p, p.requirements) for p in current]) if current else [],
                        strict=True))
    known: dict[tuple[int, int], JobMatch] = {
        (m.posting_id, m.candidate_id): m for m in session.scalars(select(JobMatch).where(
            JobMatch.posting_id.in_([p.id for p in postings]),
            JobMatch.candidate_id.in_([c.id for c in candidates])))} if candidates else {}
    def match_all(p: JobPosting, job_vec: list[float]) -> None:
        for c in candidates:
            m = match_one(session, p, c, facts[c.id], profile_vecs[c.id], job_vec, allow_llm=allow_llm,
                          known_matches=known)
            known[(p.id, c.id)] = m
            stats["matched"] += 1
            if maybe_alert(session, m, p, c):
                stats["alerts"] += 1

    for p in postings:
        try:
            if needs_analysis(p):
                with session.begin_nested():
                    analyze_posting(session, p)
                    stats["analyzed"] += 1
                    match_all(p, embed_cached(session, [job_text(p, p.requirements)])[0])
            else:
                # Scoring only: no savepoint, so the matches are written in bulk instead of one round-trip each.
                p.analysis_status = "done"  # requirements already current (e.g. written by a concurrent run)
                match_all(p, job_vecs[p.id])
        except Exception:
            logger.exception("matching failed for posting %s", p.id)
            if not needs_analysis(p):
                _undo_matches(session, known, p, candidates)
            p.analysis_status = "failed"
            stats["failed"] += 1
    if stats["matched"]:
        emit(session, "matches.updated", {"postings": len(postings), "alerts": stats["alerts"]})
    return stats


def _undo_matches(session: Session, known: dict[tuple[int, int], JobMatch], p: JobPosting,
                  candidates: Sequence[Candidate]) -> None:
    """Drop half-finished scoring of one posting (no savepoint to roll back to): unsaved new matches are
    discarded, and changes to saved ones are reverted."""
    for obj in list(session.new):
        if isinstance(obj, JobMatch) and obj.posting_id == p.id:
            session.expunge(obj)
    for c in candidates:
        m = known.pop((p.id, c.id), None)
        if m is not None and m in session:
            session.expire(m)


def rematch_candidate(session: Session, candidate_id: int, *, limit: int = 2000, offset: int = 0,
                      budget_seconds: float | None = None, batch: int = 200) -> dict[str, Any]:
    """Recompute open, analyzed postings for one candidate (after a profile change), newest first.

    With `budget_seconds`, stops after the batch that crosses the budget and returns `next_offset` so the caller
    can continue in another request (each stays short on serverless hosts). `next_offset` is None when done.
    """
    ids = list(session.scalars(select(JobPosting.id).where(
        JobPosting.status == "open", JobPosting.canonical_id.is_(None), JobPosting.analysis_status == "done"
    ).order_by(JobPosting.first_seen_at.desc(), JobPosting.id.desc()).limit(limit)))
    out: dict[str, Any] = {"analyzed": 0, "matched": 0, "alerts": 0, "failed": 0}
    started = time.monotonic()
    i = max(0, offset)
    while i < len(ids):
        part = process_pending(session, posting_ids=ids[i:i + batch], candidate_ids=[candidate_id], allow_llm=False,
                               reanalyze=False)
        for k in ("analyzed", "matched", "alerts", "failed"):
            out[k] += part[k]
        i += batch
        if budget_seconds is not None and time.monotonic() - started >= budget_seconds:
            break
    out["total"] = len(ids)
    out["done"] = min(i, len(ids))
    out["next_offset"] = i if i < len(ids) else None
    return out


def refresh_priorities(session: Session, days: int = 7) -> int:
    """Freshness decays over time, so recompute priority (not fit) for recent matches."""
    since = utcnow() - timedelta(days=days)
    rows = session.execute(
        select(JobMatch, JobPosting, Candidate).join(JobPosting, JobMatch.posting_id == JobPosting.id)
        .join(Candidate, JobMatch.candidate_id == Candidate.id)
        .where(JobPosting.first_seen_at >= since, JobMatch.fit_score.is_not(None))).all()
    weights = get_setting(session, "priority.weights")
    thresholds = get_setting(session, "priority.thresholds")
    bonus = float(get_setting(session, "priority.referral_bonus"))
    cache: dict[int, CandidateFacts] = {}
    n = 0
    for m, p, c in rows:
        f = cache.get(c.id) or cache.setdefault(c.id, build_facts(c))
        required = [s.skill for s in (p.requirements.skills if p.requirements else []) if s.kind == "required"]
        score, label, detail = compute_priority(p, m.fit_score or 0, m.eligibility, f, required, weights, thresholds,
                                                referral=m.referral_available, referral_bonus=bonus)
        if score != m.priority_score or label != m.priority_label:
            m.priority_score, m.priority_label, m.priority_factors = score, label, detail
            m.recommended_action = recommended_action(label, m.eligibility, m.missing_required)
            n += 1
    return n
