"""Stages C-E: hybrid matching, explainable fit score and application priority.

The fit score is deterministic: the same posting, candidate facts and weights always produce the same
score (`inputs_hash` records exactly what went in). It is a relevance estimate for prioritizing your own
time. It is NOT an employer ATS score and NOT a probability of getting an interview.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from typing import Any

from app.core.security import sha256_hex
from app.core.text import annualize, normalize_title
from app.core.timeutil import utcnow
from app.matching.embeddings import cosine, hashing_embedder
from app.matching.extract import SENIORITY_ORDER
from app.matching.facts import CandidateFacts
from app.matching.taxonomy import RELATED_CREDIT, best_related, find_skills
from app.models import JobPosting, JobRequirements

SCORING_VERSION = "fit-1.1"
NEUTRAL = 0.7  # used when the posting does not state a criterion; flagged in the explanation


@dataclass
class FitResult:
    fit_score: float
    components: dict[str, Any]
    matching_skills: list[str]
    related_skills: list[dict[str, str]]
    missing_required: list[str]
    missing_preferred: list[str]
    evidence: list[dict[str, Any]]
    gaps: list[str]
    explanation: str
    inputs_hash: str
    notes: list[str] = field(default_factory=list)


def _skill_coverage(needed: list[str], have: set[str]) -> tuple[float, list[str], list[dict[str, str]], list[str]]:
    direct, related, missing = [], [], []
    for skill in needed:
        if skill in have:
            direct.append(skill)
            continue
        rel = best_related(skill, have)
        if rel:
            related.append({"required": skill, "candidate_has": rel,
                            "note": f"{rel} is related to {skill} but is not direct {skill} experience"})
        else:
            missing.append(skill)
    score = (len(direct) + RELATED_CREDIT * len(related)) / len(needed) if needed else NEUTRAL
    return score, direct, related, missing


def _seniority_index(level: str | None) -> int | None:
    return SENIORITY_ORDER.index(level) if level in SENIORITY_ORDER else None


def _years_level(years: float | None) -> str | None:
    if years is None:
        return None
    return "junior" if years < 2 else "mid" if years < 5 else "senior" if years < 8 else "staff"


def job_text(p: JobPosting, r: JobRequirements | None) -> str:
    parts = [p.title, p.title]
    if r is not None:
        parts += [s.skill for s in r.skills] + list(r.responsibilities or [])
    parts.append((p.description_text or "")[:6000])
    return "\n".join(parts)


@lru_cache(maxsize=4096)
def _local_vector(text: str) -> tuple[float, ...]:
    """Local (hashing) vector of a profile text. Experience entries don't change between jobs, so re-scoring
    1,000 jobs embeds each one once instead of once per job."""
    return tuple(hashing_embedder().embed([text])[0])


@lru_cache(maxsize=16384)
def _skills_in(text: str) -> tuple[str, ...]:
    return tuple(s for s, _ in find_skills(text))


def compute_fit(p: JobPosting, r: JobRequirements, f: CandidateFacts, weights: dict[str, float],
                *, job_vec: list[float] | None = None) -> FitResult:
    required = [s.skill for s in r.skills if s.kind == "required"]
    preferred = [s.skill for s in r.skills if s.kind == "preferred"]
    have = f.skill_set
    notes: list[str] = []
    emb = hashing_embedder()
    # Experience entries are embedded locally (hashing), so compare them with a job vector of the same kind;
    # a semantic job vector has a different size and would silently score 0.
    if not job_vec or len(job_vec) != emb.dim:
        job_vec = emb.embed([job_text(p, r)])[0]

    # Mandatory skills
    req_score, direct, related, missing = _skill_coverage(required, have)
    if not required:
        notes.append("The posting lists no explicit required technologies; this component uses a neutral value.")

    # Preferred skills
    pref_score, pref_direct, pref_related, pref_missing = _skill_coverage(preferred, have)
    if not preferred:
        notes.append("No preferred technologies listed; neutral value used.")

    # Relevant experience
    all_job_skills = set(required) | set(preferred)
    evidence: list[dict[str, Any]] = []
    best = 0.0
    for e in f.experiences:
        overlap = sorted(e.technologies & all_job_skills)
        for b in e.bullets:
            overlap += [s for s in _skills_in(b) if s in all_job_skills and s not in overlap]
        sim = cosine(job_vec, list(_local_vector(f"{e.title}\n" + "\n".join(e.bullets))))
        skill_part = len(set(overlap)) / len(all_job_skills) if all_job_skills else 0.0
        recency = 1.0 if e.months_since_end <= 24 else 0.85 if e.months_since_end <= 60 else 0.7
        relevance = min(1.0, (0.6 * skill_part + 0.4 * min(1.0, sim * 2.5)) * recency * 1.25)
        top_bullets = sorted(e.bullets, key=lambda b: -sum(1 for s in _skills_in(b) if s in all_job_skills))[:2]
        evidence.append({"experience_id": e.id, "title": e.title, "company": e.company,
                         "relevance": round(relevance, 3), "matched_skills": sorted(set(overlap)),
                         "highlights": top_bullets})
        best = max(best, relevance)
    evidence.sort(key=lambda x: -x["relevance"])
    evidence = evidence[:3]
    if r.min_years:
        years_factor = min(1.0, (f.years_experience or 0) / r.min_years) if f.years_experience is not None else 0.5
    else:
        years_factor = 1.0 if f.years_experience is not None else 0.7
    exp_score = 0.7 * best + 0.3 * years_factor if f.experiences else 0.3 * years_factor
    if not f.experiences:
        notes.append("No approved work experience on your profile; experience scored low until you approve entries.")

    # Seniority
    job_level = r.seniority
    inferred = _years_level(f.years_experience)
    targets: list[str] = list(f.target_seniority) or ([inferred] if inferred else [])
    ji = _seniority_index(job_level)
    if ji is None:
        sen_score = NEUTRAL
        notes.append("Seniority not stated in the posting; neutral value used.")
    elif not targets:
        sen_score = NEUTRAL
        notes.append("Set a target seniority on your profile for a precise seniority score.")
    else:
        dist = min(abs(ji - (_seniority_index(t) or 0)) for t in targets)
        sen_score = {0: 1.0, 1: 0.55}.get(dist, 0.15)

    # Domain
    domains = [d.lower() for d in (r.domains or [])]
    if not domains:
        dom_score = NEUTRAL
    elif not f.industries:
        # The profile names no industries: unknown, not a mismatch (it used to cost every job 0.35).
        dom_score = NEUTRAL
        notes.append("Your profile lists no industries; the domain component uses a neutral value.")
    elif set(domains) & f.industries:
        dom_score = 1.0
    else:
        dom_score = 0.35

    comps = {
        "mandatory_skills": round(req_score, 4), "experience": round(exp_score, 4),
        "seniority": round(sen_score, 4), "domain": round(dom_score, 4), "preferred_skills": round(pref_score, 4),
    }
    fit = round(100 * sum(weights[k] * comps[k] for k in comps), 1)

    gaps: list[str] = []
    if missing:
        gaps.append(f"Missing required: {', '.join(missing)}")
    for rel in related:
        gaps.append(rel["note"])
    if r.min_years and f.years_experience is not None and f.years_experience < r.min_years:
        gaps.append(f"Posting asks for {r.min_years:g}+ years; your profile shows {f.years_experience:g}")
    if ji is not None and targets and sen_score < 1.0:
        gaps.append(f"Seniority: role is {job_level}, you target {', '.join(targets)}")
    if domains and dom_score < 1.0:
        gaps.append(f"Domain: {', '.join(domains)} (not in your industry experience)")

    explanation = _explain(fit, comps, weights, direct, related, missing, required, preferred, pref_direct, notes)
    inputs = {"v": SCORING_VERSION, "w": weights, "req": sorted(required), "pref": sorted(preferred),
              "sen": job_level, "years": r.min_years, "dom": sorted(domains), "have": sorted(have),
              "exp": [[e.id, sorted(e.technologies), e.bullets, e.months_since_end] for e in f.experiences],
              "cyears": f.years_experience, "targets": targets, "ind": sorted(f.industries),
              "job": sha256_hex(job_text(p, r))}
    return FitResult(
        fit_score=fit, components=comps, matching_skills=sorted(set(direct) | set(pref_direct)),
        related_skills=related + pref_related, missing_required=missing, missing_preferred=pref_missing,
        evidence=evidence, gaps=gaps, explanation=explanation,
        inputs_hash=sha256_hex(json.dumps(inputs, sort_keys=True, default=str)), notes=notes,
    )


def _explain(fit: float, comps: dict[str, float], w: dict[str, float], direct: list[str],
             related: list[dict[str, str]], missing: list[str], required: list[str], preferred: list[str],
             pref_direct: list[str], notes: list[str]) -> str:
    parts = [f"Fit {fit:.0f}/100."]
    if required:
        parts.append(f"You have {len(direct)} of {len(required)} required technologies"
                     + (f" ({', '.join(direct)})" if direct else "")
                     + (f", related experience for {len(related)}" if related else "")
                     + (f"; missing {', '.join(missing)}" if missing else "") + ".")
    if preferred:
        parts.append(f"{len(pref_direct)} of {len(preferred)} preferred technologies.")
    contrib = sorted(((k, w[k] * comps[k] * 100) for k in comps), key=lambda kv: -kv[1])
    parts.append("Contributions: " + ", ".join(f"{k.replace('_', ' ')} {v:.1f}" for k, v in contrib) + ".")
    parts.extend(notes)
    parts.append("This is a relevance estimate for your own prioritization, not an employer ATS score or "
                 "a probability of an interview.")
    return " ".join(parts)


# --- Stage E: priority --------------------------------------------------------------------------

def freshness_factor(p: JobPosting, now: datetime | None = None) -> tuple[float, str]:
    now = now or utcnow()
    if p.discovery_class == "baseline":
        return 0.1, "Existed before monitoring began"
    confirmed = p.published_at is not None and p.published_confidence in ("high", "medium")
    anchor = p.published_at if confirmed else p.first_seen_at
    assert anchor is not None
    hours = max(0.0, (now - anchor).total_seconds() / 3600)
    steps = [(1, 1.0), (3, 0.9), (6, 0.8), (12, 0.65), (24, 0.5), (72, 0.3), (168, 0.15)]
    value = next((v for h, v in steps if hours <= h), 0.05)
    label = f"{'published' if confirmed else 'first seen'} {hours:.1f}h ago"
    if not confirmed:
        value *= 0.85
        label += " (publication time unconfirmed)"
    if p.discovery_class == "reposted":
        value *= 0.6
        label += "; reposted vacancy"
    return round(value, 3), label


def preference_factor(p: JobPosting, f: CandidateFacts, required: list[str]) -> tuple[float, list[str]]:
    scores: list[float] = []
    notes: list[str] = []
    if f.salary_min:
        top = annualize(p.salary_max or p.salary_min, p.salary_interval)
        if top is None:
            scores.append(0.6)
            notes.append("salary not published")
        elif p.salary_currency and f.salary_currency and p.salary_currency != f.salary_currency:
            scores.append(0.6)
            notes.append(f"salary in {p.salary_currency}, your target is in {f.salary_currency}")
        elif top >= f.salary_min:
            scores.append(1.0)
            notes.append("salary range meets your minimum")
        else:
            scores.append(0.2)
            notes.append("salary range below your minimum")
    if f.desired_roles:
        title = normalize_title(p.title)
        hit = any(set(normalize_title(r).split()) <= set(title.split()) for r in f.desired_roles if r.strip())
        partial = any(set(normalize_title(r).split()) & set(title.split()) - {"engineer", "senior", "developer"}
                      for r in f.desired_roles)
        scores.append(1.0 if hit else 0.6 if partial else 0.3)
        notes.append("title matches a desired role" if hit else "title partly matches desired roles" if partial
                     else "title differs from desired roles")
    if f.required_technologies:
        ok = bool(f.required_technologies & set(required + [s for s, _ in find_skills(p.description_text or "")]))
        scores.append(1.0 if ok else 0.2)
        notes.append("uses a technology you require" if ok else "none of your must-use technologies mentioned")
    return (round(sum(scores) / len(scores), 3) if scores else 0.7), notes


def compute_priority(p: JobPosting, fit: float, eligibility: str, f: CandidateFacts, required: list[str],
                     weights: dict[str, float], thresholds: dict[str, float], *, referral: bool = False,
                     referral_bonus: float = 5.0, now: datetime | None = None) -> tuple[float, str, dict[str, Any]]:
    fresh, fresh_note = freshness_factor(p, now)
    pref, pref_notes = preference_factor(p, f, required)
    elig = {"eligible": 1.0, "needs_review": 0.5, "ineligible": 0.0}[eligibility]
    employer = min(1.0, max(0.0, (p.company.priority if p.company else 1) / 3))
    factors = {"fit": fit / 100, "freshness": fresh, "preferences": pref, "eligibility": elig, "employer": employer}
    score = 100 * sum(weights[k] * factors[k] for k in weights)
    if referral:
        score += referral_bonus
    score = round(min(100.0, score), 1)
    if eligibility == "ineligible":
        label = "ineligible"  # eligibility restrictions are never overridden by a high score
    elif score >= thresholds["apply_now"]:
        label = "apply_now"
    elif score >= thresholds["review"]:
        label = "review"
    elif score >= thresholds["consider"]:
        label = "consider"
    else:
        label = "low"
    detail = {"factors": factors, "freshness_note": fresh_note, "preference_notes": pref_notes,
              "referral": referral, "weights": weights}
    return score, label, detail


def recommended_action(label: str, eligibility: str, missing: list[str]) -> str:
    if eligibility == "ineligible":
        return "Skip: a mandatory eligibility requirement is not met"
    if eligibility == "needs_review":
        prefix = "Verify the flagged eligibility questions, then "
    else:
        prefix = ""
    action = {
        "apply_now": "apply today with a tailored resume",
        "review": "review the gaps and apply if they are acceptable",
        "consider": "apply only if the company is a strong interest",
        "low": "low priority; skip unless something else makes it attractive",
    }[label]
    if missing and label in ("apply_now", "review"):
        action += f"; address {', '.join(missing[:3])} in your materials honestly"
    text = prefix + action
    return text[0].upper() + text[1:]


_WORD = re.compile(r"\w+")


def match_confidence(f: CandidateFacts, seniority: str | None, min_years: float | None,
                     required: list[str], preferred: list[str]) -> tuple[float, str, list[str]]:
    """How much evidence supports the fit score: 0-1, a label, and the reasons it isn't higher.

    Separate from fit (how good the match looks), eligibility (whether you can apply) and priority (what to do
    first). A fit score built on neutral defaults or an empty profile is a guess; this says so.
    """
    reasons = []
    skills, roles = len(f.skills), len(f.experiences)
    profile = 0.6 * min(1.0, skills / 8) + 0.4 * (1.0 if roles else 0.0)
    if skills < 8:
        reasons.append(f"your profile has {skills} approved skill{'s' if skills != 1 else ''}")
    if not roles:
        reasons.append("your profile has no approved work experience")
    stated = len(required) + 0.5 * len(preferred)
    job = 0.6 * min(1.0, stated / 4) + (0.2 if seniority else 0.0) + (0.2 if min_years is not None else 0.0)
    if stated < 4:
        reasons.append("the posting lists few specific skills")
    if not seniority:
        reasons.append("the posting's seniority is unclear")
    value = round(0.5 * profile + 0.5 * job, 2)
    if not skills and not roles:
        value = min(value, 0.2)  # nothing to compare: the score is mostly defaults
    label = "high" if value >= 0.7 else "medium" if value >= 0.45 else "low"
    return value, label, reasons
