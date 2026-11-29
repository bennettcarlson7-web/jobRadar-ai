"""Candidate facts used by matching. Only candidate-approved skills and experience are included."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from app.matching.taxonomy import normalize_skill
from app.models import Candidate


@dataclass
class ExperienceFact:
    id: int
    title: str
    company: str
    industry: str | None
    technologies: set[str]
    bullets: list[str]
    months: int
    months_since_end: int


@dataclass
class CandidateFacts:
    candidate_id: int
    skills: dict[str, str]  # canonical skill -> evidence
    experiences: list[ExperienceFact]
    years_experience: float | None
    target_seniority: list[str]
    industries: set[str]
    desired_roles: list[str]
    work_arrangements: list[str]
    employment_types: list[str]
    current_country: str | None
    preferred_countries: set[str]
    authorizations: dict[str, str]  # country -> status
    timezone: str
    salary_min: float | None
    salary_currency: str | None
    required_technologies: set[str]
    excluded_technologies: set[str]
    excluded_companies: set[str]
    education: list[str] = field(default_factory=list)

    @property
    def skill_set(self) -> set[str]:
        return set(self.skills)


def _ym(value: str | None) -> date | None:
    if not value:
        return None
    m = re.match(r"(\d{4})(?:-(\d{1,2}))?", value)
    if not m:
        return None
    return date(int(m.group(1)), int(m.group(2) or 1), 1)


def _months(a: date, b: date) -> int:
    return max(0, (b.year - a.year) * 12 + b.month - a.month)


def build_facts(c: Candidate, education: list[str] | None = None, today: date | None = None) -> CandidateFacts:
    today = today or date.today()
    skills: dict[str, str] = {}
    for s in c.skills:
        if s.approved:
            skills[normalize_skill(s.skill)] = s.evidence or f"Listed skill ({s.source})"
    exps: list[ExperienceFact] = []
    for e in c.experiences:
        if not e.approved:
            continue
        start = _ym(e.start_date)
        end = today if e.is_current or not e.end_date else _ym(e.end_date)
        months = _months(start, end) if start and end else 0
        since = 0 if e.is_current or end is None else _months(end, today)
        techs = {normalize_skill(t) for t in e.technologies}
        for t in techs:
            skills.setdefault(t, f"Used at {e.title}, {e.company}")
        exps.append(ExperienceFact(e.id, e.title, e.company, e.industry, techs, list(e.bullets), months, since))
    auth = {a["country"].upper(): a["status"] for a in (c.work_authorizations or [])
            if isinstance(a, dict) and a.get("country") and a.get("status")}
    return CandidateFacts(
        candidate_id=c.id, skills=skills, experiences=exps, years_experience=c.years_experience,
        target_seniority=list(c.target_seniority or []),
        industries={i.lower() for i in (c.industries or [])} | {e.industry.lower() for e in exps if e.industry},
        desired_roles=list(c.desired_roles or []), work_arrangements=list(c.work_arrangements or []),
        employment_types=list(c.employment_types or []), current_country=(c.current_country or None),
        preferred_countries={x.upper() for x in (c.preferred_countries or [])}, authorizations=auth,
        timezone=c.timezone or "UTC", salary_min=c.salary_min, salary_currency=c.salary_currency,
        required_technologies={normalize_skill(t) for t in (c.required_technologies or [])},
        excluded_technologies={normalize_skill(t) for t in (c.excluded_technologies or [])},
        excluded_companies={x.strip().lower() for x in (c.excluded_companies or [])},
        education=education or [],
    )
