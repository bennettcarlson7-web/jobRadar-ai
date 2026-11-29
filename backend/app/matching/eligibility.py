"""Stage A: mandatory eligibility. Runs before any AI and can never be overridden by fit or similarity.

Each check returns pass / fail / unknown. Overall:
  any fail                       -> ineligible
  any unknown on a material check -> needs_review   (missing information is never treated as eligibility)
  otherwise                      -> eligible
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from app.matching import geo
from app.matching.facts import CandidateFacts
from app.models import JobPosting, JobRequirements

AUTHORIZED = {"citizen", "permanent_resident", "work_visa"}


@dataclass
class Check:
    check: str
    status: str  # pass|fail|unknown
    detail: str
    material: bool = True


def _work_arrangement(job_type: str, f: CandidateFacts) -> Check:
    if not f.work_arrangements:
        return Check("work_arrangement", "pass", "No work-arrangement preference set", material=False)
    if job_type == "unknown":
        return Check("work_arrangement", "unknown", "The posting does not say whether it is remote, hybrid or on-site")
    if job_type in f.work_arrangements:
        return Check("work_arrangement", "pass", f"{job_type.title()} matches your preferences")
    return Check("work_arrangement", "fail", f"Role is {job_type}; you accept {', '.join(f.work_arrangements)}")


def _employment(job_type: str, f: CandidateFacts) -> Check:
    if not f.employment_types:
        return Check("employment_type", "pass", "No employment-type preference set", material=False)
    if job_type == "unknown":
        return Check("employment_type", "unknown", "Employment type not stated", material=False)
    if job_type in f.employment_types:
        return Check("employment_type", "pass", f"{job_type.replace('_', ' ')} matches your preferences")
    return Check("employment_type", "fail", f"Role is {job_type.replace('_', ' ')}; you want "
                 f"{', '.join(t.replace('_', ' ') for t in f.employment_types)}")


def _can_work_in(f: CandidateFacts, countries: set[str]) -> tuple[str, str]:
    """pass if an approved authorization covers one of the countries; unknown if only residence does."""
    authorized = [c for c in countries if f.authorizations.get(c) in AUTHORIZED]
    if authorized:
        return "pass", f"You are authorized to work in {', '.join(sorted(authorized))}"
    needs = [c for c in countries if f.authorizations.get(c) == "needs_sponsorship"]
    if needs:
        return "sponsorship", f"You need sponsorship for {', '.join(sorted(needs))}"
    if f.current_country and f.current_country in countries:
        return "unknown", f"You live in {f.current_country}, but no work authorization is recorded for it"
    return "fail", f"Restricted to {', '.join(sorted(countries))}; no authorization or residence on file there"


def _geography(p: JobPosting, r: JobRequirements, f: CandidateFacts) -> list[Check]:
    checks: list[Check] = []
    sponsorship = (r.work_auth or {}).get("sponsorship", "unknown")
    if r.remote_scope == "not_remote":
        countries = set(r.allowed_countries)
        if not countries:
            return [Check("location", "unknown", f"Could not identify the country of '{p.location_text or 'unspecified'}'")]
        wanted = f.preferred_countries | ({f.current_country} if f.current_country else set())
        if wanted and not (countries & wanted):
            checks.append(Check("location", "fail",
                                f"Office in {', '.join(sorted(countries))}, outside your preferred countries"))
        else:
            checks.append(Check("location", "pass", f"Office in {', '.join(sorted(countries))}"))
        status, detail = _can_work_in(f, countries)
    elif r.remote_scope == "worldwide":
        checks.append(Check("location", "pass", "Remote worldwide"))
        if r.timezone_range:
            checks.append(_timezone(r, f))
        return checks
    elif r.remote_scope == "countries":
        countries = set(r.allowed_countries)
        status, detail = _can_work_in(f, countries)
        region_note = f" ({', '.join(r.allowed_regions)})" if r.allowed_regions else ""
        checks.append(Check("location", "pass" if status in ("pass", "sponsorship", "unknown") else "fail",
                            f"Remote, restricted to {len(countries)} countr{'y' if len(countries) == 1 else 'ies'}{region_note}"))
        if r.timezone_range:
            checks.append(_timezone(r, f))
    elif r.remote_scope == "timezones":
        return [_timezone(r, f)]
    else:
        return [Check("location", "unknown", "Remote scope not stated (worldwide or country-restricted?)")]

    if status == "pass":
        checks.append(Check("work_authorization", "pass", detail))
    elif status == "sponsorship":
        if sponsorship == "available":
            checks.append(Check("work_authorization", "pass", detail + "; the posting offers sponsorship"))
        elif sponsorship == "not_available":
            checks.append(Check("work_authorization", "fail", detail + "; the posting does not sponsor visas"))
        else:
            checks.append(Check("work_authorization", "unknown", detail + "; sponsorship is not mentioned"))
    else:
        checks.append(Check("work_authorization", status, detail))
    return checks


def _timezone(r: JobRequirements, f: CandidateFacts) -> Check:
    rng = r.timezone_range or {}
    off = geo.utc_offset_hours(f.timezone)
    if off is None or not f.timezone or f.timezone == "UTC" and not f.current_country:
        return Check("timezone", "unknown", f"Requires UTC{rng.get('min'):+g} to UTC{rng.get('max'):+g}; set your time zone")
    if rng["min"] - 0.01 <= off <= rng["max"] + 0.01:
        return Check("timezone", "pass", f"Your time zone (UTC{off:+g}) is inside UTC{rng['min']:+g}..{rng['max']:+g}")
    return Check("timezone", "fail", f"Requires UTC{rng['min']:+g}..{rng['max']:+g}; you are UTC{off:+g}")


def _citizenship(r: JobRequirements, f: CandidateFacts) -> Check | None:
    wa = r.work_auth or {}
    if not wa.get("citizenship_required"):
        return None
    evidence = wa.get("evidence") or "citizenship or clearance"
    countries = set(wa.get("countries") or []) or set(r.allowed_countries) or {"US"}
    if any(f.authorizations.get(c) == "citizen" for c in countries):
        if re.search(r"clearance|ts/sci", evidence, re.I):
            return Check("citizenship_clearance", "unknown", f"Requires {evidence}; confirm you hold it")
        return Check("citizenship_clearance", "pass", f"Requires {evidence}; you are a citizen")
    if any(c in f.authorizations for c in countries):
        return Check("citizenship_clearance", "fail", f"Requires {evidence}")
    return Check("citizenship_clearance", "unknown", f"Requires {evidence}; your citizenship is not on file")


def _qualifications(r: JobRequirements, f: CandidateFacts) -> list[Check]:
    out = []
    for q in r.mandatory_qualifications or []:
        if re.search(r"citizen|clearance", q, re.I):
            continue  # handled by the citizenship check
        if re.search(r"bachelor|master|ph\.?d|degree", q, re.I):
            has_degree = any(re.search(r"bachelor|master|ph\.?d|degree|b\.?s\.?c?|m\.?s\.?c?|b\.?eng|m\.?eng", e, re.I)
                             for e in f.education)
            if has_degree:
                out.append(Check("qualification", "pass", f"Degree requirement; degree on file: '{q[:120]}'"))
            elif re.search(r"or equivalent|equivalent (practical )?experience", q, re.I):
                out.append(Check("qualification", "pass", f"Degree or equivalent experience accepted: '{q[:120]}'",
                                 material=False))
            else:
                out.append(Check("qualification", "unknown", f"Verify: '{q[:160]}'"))
        else:
            out.append(Check("qualification", "unknown", f"Verify: '{q[:160]}'", material=False))
    return out


def evaluate_eligibility(p: JobPosting, r: JobRequirements, f: CandidateFacts,
                         required_skills: list[str]) -> tuple[str, list[dict[str, object]]]:
    checks: list[Check] = []
    company = p.company.name.strip().lower() if p.company else ""
    if company and company in f.excluded_companies:
        checks.append(Check("excluded_company", "fail", f"{p.company.name} is on your exclusion list"))
    banned = sorted(set(required_skills) & f.excluded_technologies)
    if banned:
        checks.append(Check("excluded_technology", "fail", f"Requires technologies you excluded: {', '.join(banned)}"))
    checks.append(_employment(r.employment_type or p.employment_type, f))
    checks.append(_work_arrangement(p.workplace_type if r.remote_scope != "not_remote" or p.workplace_type != "unknown"
                                    else "onsite", f))
    checks.extend(_geography(p, r, f))
    cz = _citizenship(r, f)
    if cz:
        checks.append(cz)
    checks.extend(_qualifications(r, f))
    if p.status == "closed":
        checks.append(Check("vacancy_open", "fail", "The vacancy is closed"))

    if any(c.status == "fail" for c in checks):
        overall = "ineligible"
    elif any(c.status == "unknown" and c.material for c in checks):
        overall = "needs_review"
    else:
        overall = "eligible"
    return overall, [asdict(c) for c in checks]
