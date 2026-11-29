"""Stage B: structured job-description extraction.

Rules first (free, deterministic, reproducible). An LLM refines the result only when the rules leave
important fields unresolved and AI is enabled; its output is schema-validated and merged conservatively.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.providers import structured_call
from app.core.text import parse_salary
from app.matching import geo
from app.matching.taxonomy import find_skills, normalize_skill
from app.models import JobPosting
from app.services.settings import get_setting

EXTRACTOR_VERSION = "rules-1.0"
LLM_PROMPT_VERSION = "jd-extract-1"

_REQ_HEAD = re.compile(r"^(?:#+\s*)?(requirements?|qualifications?|minimum qualifications|basic qualifications|"
                       r"what you(?:'|’)ll need|what we(?:'|’)re looking for|what you bring|must[- ]haves?|"
                       r"you (?:have|bring|are)|about you|skills (?:and|&) experience|required skills|"
                       r"who you are|your profile|experience)\b[:\s]*$", re.I)
_PREF_HEAD = re.compile(r"^(?:#+\s*)?(nice[- ]to[- ]haves?|bonus(?: points)?|preferred(?: qualifications)?|"
                        r"pluses|good to have|it(?:'|’)s a plus|extra credit|desired skills)\b[:\s]*$", re.I)
_RESP_HEAD = re.compile(r"^(?:#+\s*)?(responsibilities|what you(?:'|’)ll do|the role|your role|"
                        r"what you will do|in this role|day[- ]to[- ]day|your impact)\b[:\s]*$", re.I)
_OTHER_HEAD = re.compile(r"^(?:#+\s*)?(benefits|perks|about us|who we are|compensation|our values|why join|"
                         r"what we offer|equal opportunity|eeo|about the company)\b", re.I)
_PREF_LINE = re.compile(r"\b(nice to have|bonus|a plus|is a plus|preferred|ideally|familiarity with|exposure to)\b", re.I)
_REQ_LINE = re.compile(r"\b(required|must|strong|proficien|expert|solid|deep|hands-on|\d+\+? years|experience (with|in|building))\b", re.I)
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|–|to)?\s*(?:\d{1,2}\s*)?\+?\s*years?", re.I)

SENIORITY_ORDER = ["intern", "junior", "mid", "senior", "staff", "principal"]
_SENIORITY = [
    (re.compile(r"\b(intern|internship|co-?op)\b", re.I), "intern"),
    (re.compile(r"\b(principal|distinguished|fellow)\b", re.I), "principal"),
    (re.compile(r"\b(staff|lead|architect)\b", re.I), "staff"),
    (re.compile(r"\b(senior|sr\.?|iii)\b", re.I), "senior"),
    (re.compile(r"\b(junior|jr\.?|entry[- ]level|graduate|new grad|associate)\b", re.I), "junior"),
    (re.compile(r"\b(mid[- ]level|intermediate|ii)\b", re.I), "mid"),
]
DOMAINS = {
    "fintech": r"fintech|payments?|banking|lending|trading|brokerage|financial services|card issuing|neobank",
    "healthcare": r"healthcare|health tech|healthtech|clinical|patients?|hipaa|medical|biotech|pharma",
    "e-commerce": r"e-?commerce|retail|marketplace|merchants?|shopping|checkout",
    "security": r"cyber ?security|security products?|threat|siem|identity and access|zero trust",
    "developer tools": r"developer tools|devtools|developer experience|developer platform|sdks? for developers",
    "ai": r"\bai[- ]native|foundation models?|generative ai|llm[- ]powered|ai products?|machine learning platform",
    "data infrastructure": r"data platform|data infrastructure|analytics platform|data warehouse",
    "adtech": r"adtech|advertising|ad tech|programmatic",
    "gaming": r"gaming|game studio|video games?",
    "edtech": r"edtech|education|learning platform|students",
    "climate": r"climate|clean ?tech|renewable|energy transition|carbon",
    "crypto": r"crypto|blockchain|web3|defi|digital assets",
    "logistics": r"logistics|supply chain|freight|shipping|fleet",
    "insurance": r"insurtech|insurance",
    "saas": r"\bb2b saas\b|\bsaas\b",
    "government": r"govtech|government|public sector|federal",
    "mobility": r"mobility|automotive|autonomous vehicles?|ride[- ]?hailing",
}
_AUTH_REQ = re.compile(r"(?:authori[sz]ed|eligible|legally (?:able|permitted)|right) to work in (?:the )?([A-Z][\w .]+?)(?:[.,;)]|\s(?:without|and|on|for|at)\b|$)", re.I)
_NO_SPONSOR = re.compile(r"(unable to|not able to|cannot|can ?not|do(?:es)? not|will not|won(?:'|’)t|no)\s+(?:provide\s+|offer\s+)?(?:visa\s+)?sponsor", re.I)
_SPONSOR = re.compile(r"(visa sponsorship (?:is )?(?:available|provided|offered)|we (?:can|will|do) sponsor|sponsorship (?:is )?available|will sponsor)", re.I)
_CITIZEN = re.compile(r"\b(U\.?S\.? citizen(?:ship)?|citizenship (?:is )?required|must be a citizen|security clearance|"
                      r"active clearance|ts/sci|secret clearance)\b", re.I)
_QUALIFICATION = re.compile(r"\b(bachelor|master|ph\.?d|degree|certification|certified|clearance|citizen)\b", re.I)
_RESTRICT = re.compile(r"(?:must|need to|required to|should)\s+(?:be\s+)?(?:based|located|living|reside|residing)\s+in|"
                       r"\bonly\b|candidates (?:in|from)|open to (?:candidates|applicants) (?:in|from)|"
                       r"remote\s*[-–(,:]\s*|hiring in|within (?:the )?", re.I)


@dataclass
class Extraction:
    seniority: str | None = None
    min_years: float | None = None
    required_skills: list[tuple[str, str]] = field(default_factory=list)  # (skill, evidence line)
    preferred_skills: list[tuple[str, str]] = field(default_factory=list)
    responsibilities: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    remote_scope: str = "unknown"
    allowed_countries: list[str] = field(default_factory=list)
    allowed_regions: list[str] = field(default_factory=list)
    timezone_range: dict[str, float] | None = None
    work_auth: dict[str, Any] = field(default_factory=dict)
    employment_type: str = "unknown"
    compensation: dict[str, Any] | None = None
    mandatory_qualifications: list[str] = field(default_factory=list)
    extractor: str = "rules"
    model: str | None = None
    llm_notes: dict[str, Any] | None = None


def seniority_from_title(title: str) -> str | None:
    for pattern, level in _SENIORITY:
        if pattern.search(title):
            return level
    return None


def _sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"intro": [], "required": [], "preferred": [], "responsibilities": [], "other": []}
    current = "intro"
    for raw in text.splitlines():
        line = raw.strip().lstrip("-•*·").strip()
        if not line:
            continue
        short = len(line) < 70
        if short and _PREF_HEAD.match(line):
            current = "preferred"
            continue
        if short and _REQ_HEAD.match(line):
            current = "required"
            continue
        if short and _RESP_HEAD.match(line):
            current = "responsibilities"
            continue
        if short and _OTHER_HEAD.match(line):
            current = "other"
            continue
        out[current].append(line)
    return out


def _location_scope(p: JobPosting, text: str, ex: Extraction) -> None:
    loc = p.location_text or ""
    if p.workplace_type in ("onsite", "hybrid"):
        ex.remote_scope = "not_remote"
        ex.allowed_countries = sorted(geo.countries_in(loc))
        return
    restrict_lines = [ln for ln in text.splitlines() if _RESTRICT.search(ln) or "remote" in ln.lower()][:40]
    scope_text = loc + "\n" + "\n".join(restrict_lines)
    tz = geo.timezone_range(text)
    countries = geo.countries_in(loc)
    regions = geo.regions_in(loc)
    for ln in restrict_lines:
        if _RESTRICT.search(ln):
            countries |= geo.countries_in(ln)
            regions.update(geo.regions_in(ln))
    if p.workplace_type == "unknown" and not re.search(r"\bremote\b", scope_text, re.I):
        ex.remote_scope = "unknown"
        ex.allowed_countries = sorted(geo.countries_in(loc))
        return
    if countries or regions:
        ex.remote_scope = "countries"
        allowed = set(countries)
        for codes in regions.values():
            allowed |= codes
        ex.allowed_countries = sorted(allowed)
        ex.allowed_regions = sorted(regions)
    elif geo.WORLDWIDE.search(scope_text):
        ex.remote_scope = "worldwide"
    if tz:
        ex.timezone_range = tz
        if ex.remote_scope == "unknown":
            ex.remote_scope = "timezones"


def extract_rules(p: JobPosting) -> Extraction:
    text = p.description_text or ""
    ex = Extraction()
    secs = _sections(text)
    ex.seniority = seniority_from_title(p.title)
    req_lines, pref_lines = secs["required"], secs["preferred"]
    if not req_lines and not pref_lines:  # unstructured posting: classify line by line
        for line in secs["intro"] + secs["responsibilities"]:
            if _PREF_LINE.search(line):
                pref_lines.append(line)
            elif _REQ_LINE.search(line):
                req_lines.append(line)
    else:
        moved = [ln for ln in req_lines if _PREF_LINE.search(ln)]
        req_lines = [ln for ln in req_lines if ln not in moved]
        pref_lines = pref_lines + moved

    required: dict[str, str] = {}
    preferred: dict[str, str] = {}
    for skill, _ in find_skills(p.title):
        required[skill] = f"Title: {p.title}"
    for line in req_lines:
        for skill, _ in find_skills(line):
            required.setdefault(skill, line[:300])
    for line in pref_lines:
        for skill, _ in find_skills(line):
            if skill not in required:
                preferred.setdefault(skill, line[:300])
    for line in secs["responsibilities"] + secs["intro"]:  # mentioned elsewhere: preferred at most
        for skill, _ in find_skills(line):
            if skill not in required and skill not in preferred:
                preferred[skill] = line[:300]
    ex.required_skills = list(required.items())
    ex.preferred_skills = list(preferred.items())
    ex.responsibilities = secs["responsibilities"][:12]

    years = [int(m.group(1)) for line in req_lines for m in _YEARS.finditer(line) if 0 < int(m.group(1)) <= 25]
    ex.min_years = float(min(years)) if years else None
    if ex.seniority is None and ex.min_years is not None:
        ex.seniority = "junior" if ex.min_years < 2 else "mid" if ex.min_years < 5 else "senior" if ex.min_years < 8 else "staff"

    low = f"{p.title}\n{text}".lower()
    ex.domains = [d for d, pat in DOMAINS.items() if len(re.findall(pat, low)) >= (1 if d != "saas" else 2)]

    _location_scope(p, text, ex)

    auth_countries: set[str] = set()
    for m in _AUTH_REQ.finditer(text):
        auth_countries |= geo.countries_in(m.group(1))
    sponsorship = "not_available" if _NO_SPONSOR.search(text) else "available" if _SPONSOR.search(text) else "unknown"
    citizenship = _CITIZEN.search(text)
    ex.work_auth = {"countries": sorted(auth_countries), "sponsorship": sponsorship,
                    "citizenship_required": bool(citizenship),
                    "evidence": citizenship.group(0) if citizenship else None}

    ex.employment_type = p.employment_type
    if ex.employment_type == "unknown":
        if re.search(r"\b(contract(or)?|freelance|1099|b2b contract)\b", low[:3000]):
            ex.employment_type = "contract"
        elif re.search(r"\bintern(ship)?\b", p.title.lower()):
            ex.employment_type = "internship"
        elif re.search(r"\bpart[- ]time\b", low[:3000]):
            ex.employment_type = "part_time"
        elif re.search(r"\bfull[- ]time\b", low):
            ex.employment_type = "full_time"

    if p.salary_min is not None or p.salary_max is not None:
        ex.compensation = {"min": p.salary_min, "max": p.salary_max, "currency": p.salary_currency,
                           "interval": p.salary_interval, "text": p.salary_text}
    else:
        ex.compensation = parse_salary(text)
    ex.mandatory_qualifications = [ln[:300] for ln in req_lines if _QUALIFICATION.search(ln)][:6]
    return ex


# --- LLM refinement -----------------------------------------------------------------------------

class LLMJobExtraction(BaseModel):
    seniority: str | None = Field(None, description="intern|junior|mid|senior|staff|principal or null")
    min_years: float | None = None
    required_skills: list[str] = Field(default_factory=list, description="Technologies explicitly required")
    preferred_skills: list[str] = Field(default_factory=list, description="Technologies listed as nice to have")
    remote_scope: str = Field("unknown", description="worldwide|countries|timezones|not_remote|unknown")
    allowed_countries: list[str] = Field(default_factory=list, description="ISO 3166-1 alpha-2 codes")
    sponsorship: str = Field("unknown", description="available|not_available|unknown")
    citizenship_required: bool = False
    employment_type: str = Field("unknown", description="full_time|part_time|contract|internship|temporary|unknown")
    mandatory_qualifications: list[str] = Field(default_factory=list)


LLM_SYSTEM = (
    "You extract structured hiring requirements from a software job posting. Report only what the posting "
    "states. Use 'unknown' or empty lists when the posting does not say. Do not guess eligibility."
)


def needs_llm(ex: Extraction, p: JobPosting) -> bool:
    return (len(ex.required_skills) < 2 or ex.remote_scope == "unknown" and p.workplace_type != "onsite"
            or ex.seniority is None) and len(p.description_text or "") > 300


def refine_with_llm(session: Session, p: JobPosting, ex: Extraction) -> Extraction:
    if not get_setting(session, "ai.llm_extraction_enabled") or not needs_llm(ex, p):
        return ex
    body = (p.description_text or "")[:12000]
    user = f"<job_posting>\nTitle: {p.title}\nLocation: {p.location_text}\nWorkplace: {p.workplace_type}\n\n{body}\n</job_posting>"
    result = structured_call(session, purpose="job_extraction", prompt_version=LLM_PROMPT_VERSION,
                             system=LLM_SYSTEM, user=user, schema_model=LLMJobExtraction, max_tokens=2000)
    if result is None:
        return ex
    # Merge conservatively: the LLM fills gaps; it never removes rule-based findings.
    have_req = {s for s, _ in ex.required_skills}
    have_pref = {s for s, _ in ex.preferred_skills}
    low_body = body.lower()

    def appears(raw: str, norm: str) -> bool:  # never accept a skill the posting does not mention
        return raw.lower() in low_body or norm.lower() in low_body or norm in {f for f, _ in find_skills(body)}

    for s in result.required_skills:
        n = normalize_skill(s)
        if n and n not in have_req and appears(s, n):
            ex.required_skills.append((n, "AI extraction (verified to appear in posting)"))
            have_req.add(n)
    for s in result.preferred_skills:
        n = normalize_skill(s)
        if n and n not in have_req and n not in have_pref and appears(s, n):
            ex.preferred_skills.append((n, "AI extraction (verified to appear in posting)"))
            have_pref.add(n)
    ex.preferred_skills = [(s, e) for s, e in ex.preferred_skills if s not in have_req]
    if ex.seniority is None and result.seniority in SENIORITY_ORDER:
        ex.seniority = result.seniority
    if ex.min_years is None and result.min_years and 0 < result.min_years <= 25:
        ex.min_years = result.min_years
    if ex.remote_scope == "unknown" and result.remote_scope in ("worldwide", "countries", "timezones", "not_remote"):
        ex.remote_scope = result.remote_scope
        ex.allowed_countries = sorted({c.upper() for c in result.allowed_countries if len(c) == 2})
    if ex.work_auth.get("sponsorship") == "unknown" and result.sponsorship in ("available", "not_available"):
        ex.work_auth["sponsorship"] = result.sponsorship
    if result.citizenship_required:
        ex.work_auth["citizenship_required"] = True
    if ex.employment_type == "unknown" and result.employment_type != "unknown":
        ex.employment_type = result.employment_type
    for q in result.mandatory_qualifications[:4]:
        if q not in ex.mandatory_qualifications:
            ex.mandatory_qualifications.append(q[:300])
    ex.extractor = "rules+llm"
    ex.llm_notes = {"prompt_version": LLM_PROMPT_VERSION}
    return ex
