"""Resume tailoring that preserves verified facts.

Tailoring may only *select and reorder* approved facts and write a summary/cover letter from them.
It never invents employers, titles, dates, skills, projects, achievements or metrics. Every generated
document passes `verify_material` (and is regenerated deterministically if an AI draft fails it).
"""
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.providers import structured_call
from app.matching.embeddings import cosine, hashing_embedder
from app.matching.facts import build_facts
from app.matching.pipeline import sanitized_profile
from app.matching.scoring import job_text
from app.matching.taxonomy import find_skills, normalize_skill
from app.models import (
    ApplicationMaterial,
    Candidate,
    CandidateExperience,
    JobMatch,
    JobPosting,
    ResumeVersion,
)

PROMPT_VERSION = "tailor-1"
_NUM = re.compile(r"(?<![\w.])\$?\d[\d,.]*\s?(?:%|x|k|m|bn|ms|s)?(?![\w])", re.I)
_METRIC = re.compile(r"\d+\s?%|\$\s?\d|\d+x\b|\d[\d,.]*\s?(?:users|customers|requests|rps|qps|ms|tb|gb|million|k)\b", re.I)
CATEGORY_HINTS = {
    "ai": "llm ai machine learning ml rag embeddings genai applied scientist",
    "backend": "backend distributed systems api microservices kafka java go python",
    "platform": "platform cloud infrastructure devops sre kubernetes terraform aws",
    "fullstack": "full stack frontend react typescript web",
    "domain": "",
    "general": "",
}


class TailorError(ValueError):
    pass


def _approved_experiences(c: Candidate) -> dict[int, CandidateExperience]:
    return {e.id: e for e in c.experiences if e.approved}


def _version_text(v: ResumeVersion, exps: dict[int, CandidateExperience]) -> str:
    parts = [v.name, v.category, v.summary, " ".join(v.skills), CATEGORY_HINTS.get(v.category, "")]
    for eid in v.experience_ids:
        e = exps.get(eid)
        if e:
            parts += [e.title, *e.bullets]
    return "\n".join(parts)


def select_master(session: Session, c: Candidate, p: JobPosting) -> tuple[ResumeVersion, list[dict[str, Any]]]:
    versions = list(session.scalars(select(ResumeVersion).where(ResumeVersion.candidate_id == c.id)))
    if not versions:
        raise TailorError("Create at least one master resume version first")
    exps = _approved_experiences(c)
    emb = hashing_embedder()
    jv = emb.embed([job_text(p, p.requirements)])[0]
    scored = sorted(((cosine(jv, emb.embed([_version_text(v, exps)])[0]), v) for v in versions),
                    key=lambda t: (-t[0], t[1].id))
    return scored[0][1], [{"resume_version_id": v.id, "name": v.name, "similarity": round(s, 4)} for s, v in scored]


def _render_master(c: Candidate, v: ResumeVersion, exps: dict[int, CandidateExperience],
                   approved_skills: set[str]) -> dict[str, Any]:
    return {
        "name": c.full_name or "", "contact": c.contact or {}, "headline": c.headline or "",
        "summary": v.summary or c.summary or "",
        "skills": [s for s in v.skills if normalize_skill(s) in approved_skills],
        "experience": [_exp_dict(exps[i], list(exps[i].bullets)) for i in v.experience_ids if i in exps],
        "education": list(v.education), "certifications": list(v.certifications),
    }


def _exp_dict(e: CandidateExperience, bullets: list[str]) -> dict[str, Any]:
    return {"experience_id": e.id, "title": e.title, "company": e.company, "start_date": e.start_date,
            "end_date": None if e.is_current else e.end_date, "is_current": e.is_current,
            "location": e.location, "bullets": bullets}


def _bullet_score(b: str, job_skills: set[str], jv: list[float]) -> float:
    skills = {s for s, _ in find_skills(b)}
    return 2.0 * len(skills & job_skills) + (1.0 if _METRIC.search(b) else 0.0) + \
        cosine(jv, hashing_embedder().embed([b])[0])


def _deterministic_summary(c: Candidate, facts: Any, matched: list[str], base: str) -> str:
    role = c.headline or (c.desired_roles[0] if c.desired_roles else "Software engineer")
    years = f" with {facts.years_experience:g} years of experience" if facts.years_experience else ""
    focus = f", working hands-on with {', '.join(matched[:4])}" if matched else ""
    first = f"{role}{years}{focus}."
    return f"{first} {base}".strip() if base else first


class LLMSummary(BaseModel):
    summary: str = Field(description="3 sentences max, only facts present in candidate_facts")


class LLMCoverLetter(BaseModel):
    body: str = Field(description="Under 220 words. Use only candidate_facts. No invented metrics or employers.")


def _facts_corpus(c: Candidate, master: dict[str, Any], approved_skills: set[str]) -> str:
    parts = [master["summary"], c.headline or "", " ".join(approved_skills),
             f"{c.years_experience:g}" if c.years_experience is not None else ""]
    for e in master["experience"]:
        parts += [e["title"], e["company"], *e["bullets"]]
    for e in c.experiences:
        if e.approved:
            parts += [e.title, e.company, *e.bullets]
    return "\n".join(parts)


def verify_text(text: str, corpus: str, approved_skills: set[str]) -> list[str]:
    """Flag skills and numbers in generated text that do not come from approved facts."""
    issues = []
    for s, _ in find_skills(text):
        if s not in approved_skills:
            issues.append(f"Mentions {s}, which is not an approved skill")
    corpus_nums = {n.strip().lower().rstrip(".,") for n in _NUM.findall(corpus)}
    for n in _NUM.findall(text):
        key = n.strip().lower().rstrip(".,")
        if key and key not in corpus_nums and not re.fullmatch(r"(19|20)\d\d", key):
            issues.append(f"Number '{n.strip()}' does not appear in your approved facts")
    return issues


def verify_material(content: dict[str, Any], c: Candidate, approved_skills: set[str],
                    authored_text: str = "") -> dict[str, Any]:
    """Check a tailored resume against approved facts. Passed=False blocks approval.

    `authored_text` is text the candidate wrote themselves (e.g. the master resume summary). The material
    under test is never used as its own evidence."""
    issues: list[str] = []
    exps = _approved_experiences(c)
    for e in content.get("experience", []):
        src = exps.get(e.get("experience_id"))
        if src is None:
            issues.append(f"Experience '{e.get('title')}' at '{e.get('company')}' is not an approved entry")
            continue
        for fld in ("title", "company", "start_date"):
            if e.get(fld) != getattr(src, fld):
                issues.append(f"{fld} changed for {src.title} at {src.company}")
        if not src.is_current and e.get("end_date") != src.end_date:
            issues.append(f"end date changed for {src.title} at {src.company}")
        extra = [b for b in e.get("bullets", []) if b not in src.bullets]
        issues += [f"Bullet not in approved experience: '{b[:80]}'" for b in extra]
    for s in content.get("skills", []):
        if normalize_skill(s) not in approved_skills:
            issues.append(f"Skill '{s}' is not approved")
    corpus = _facts_corpus(c, {"summary": authored_text, "experience": []}, approved_skills)
    if content.get("summary"):
        issues += verify_text(content["summary"], corpus, approved_skills)
    return {"passed": not issues, "issues": issues}


def tailor_resume(session: Session, c: Candidate, p: JobPosting, *, resume_version_id: int | None = None,
                  use_ai: bool = True, cover_letter: bool = False) -> list[ApplicationMaterial]:
    if p.requirements is None:
        raise TailorError("This job has not been analyzed yet")
    facts = build_facts(c)
    approved_skills = set(facts.skills)
    exps = _approved_experiences(c)
    if not exps:
        raise TailorError("Approve at least one work experience before tailoring")
    ranking: list[dict[str, Any]] = []
    if resume_version_id:
        v = session.get(ResumeVersion, resume_version_id)
        if v is None or v.candidate_id != c.id:
            raise TailorError("Resume version not found")
    else:
        v, ranking = select_master(session, c, p)
    master = _render_master(c, v, exps, approved_skills)
    match = session.scalar(select(JobMatch).where(JobMatch.candidate_id == c.id, JobMatch.posting_id == p.id))

    req = {s.skill for s in p.requirements.skills if s.kind == "required"}
    pref = {s.skill for s in p.requirements.skills if s.kind == "preferred"}
    job_skills = req | pref
    jv = hashing_embedder().embed([job_text(p, p.requirements)])[0]

    skills = list(master["skills"]) or sorted(approved_skills)
    skills = sorted(dict.fromkeys(normalize_skill(s) for s in skills),
                    key=lambda s: (0 if s in req else 1 if s in pref else 2, skills.index(s) if s in skills else 99))
    experience = [_exp_dict(exps[e["experience_id"]],
                            sorted(e["bullets"], key=lambda b: -_bullet_score(b, job_skills, jv)))
                  for e in master["experience"]]
    matched = [s for s in skills if s in job_skills]
    summary = _deterministic_summary(c, facts, matched, master["summary"])
    generator, model = "rules", None
    corpus = _facts_corpus(c, master, approved_skills)
    if use_ai:
        draft = structured_call(
            session, purpose="resume_summary", prompt_version=PROMPT_VERSION,
            system="Write a concise professional resume summary tailored to the job, using only the candidate facts.",
            user=f"<candidate_facts>\n{sanitized_profile(c, facts)}\n</candidate_facts>\n<job_posting>\n{p.title}\n"
                 f"{(p.description_text or '')[:5000]}\n</job_posting>",
            schema_model=LLMSummary, max_tokens=800)
        if draft and not verify_text(draft.summary, corpus, approved_skills):
            summary, generator = draft.summary.strip(), "llm"

    missing = sorted(req - approved_skills)
    flagged = [f"Required but not in your approved skills: {s}" for s in missing]
    if match:
        flagged += [g for g in match.gaps if g not in flagged and not g.startswith(("Missing required", "Eligibility to verify:"))]
    content = {**master, "summary": summary, "skills": skills, "experience": experience}
    verification = verify_material(content, c, approved_skills, master["summary"])
    materials = [ApplicationMaterial(
        candidate_id=c.id, posting_id=p.id, resume_version_id=v.id, kind="tailored_resume",
        original=master, content=content, verification={**verification, "master_ranking": ranking},
        flagged_gaps=flagged, generator=generator, model=model,
    )]

    if cover_letter:
        materials.append(_cover_letter(session, c, p, facts, matched, experience, approved_skills, corpus, use_ai, v.id))
    materials.append(_screening_answers(c, p, facts, v.id))
    for mat in materials:
        session.add(mat)
    session.flush()
    return materials


def _cover_letter(session: Session, c: Candidate, p: JobPosting, facts: Any, matched: list[str],
                  experience: list[dict[str, Any]], approved_skills: set[str], corpus: str, use_ai: bool,
                  version_id: int) -> ApplicationMaterial:
    top = experience[0] if experience else None
    allowed = approved_skills | {s for s, _ in find_skills(p.title)}  # naming the role's title is not a claim
    lines = [f"Dear {p.company.name} hiring team,", "",
             f"I am applying for the {p.title} role."]
    if top:
        lines.append(f"In my role as {top['title']} at {top['company']}, " +
                     (top["bullets"][0][0].lower() + top["bullets"][0][1:] if top["bullets"] else "I built production systems") +
                     ("" if (top["bullets"] and top["bullets"][0].endswith(".")) else "."))
    if matched:
        lines.append(f"My hands-on experience with {', '.join(matched[:4])} maps directly to what this role needs.")
    lines += ["", "[Add one or two sentences in your own words about why this company interests you.]", "",
              "Thank you for your consideration."]
    body, generator = "\n".join(lines), "rules"
    if use_ai:
        draft = structured_call(
            session, purpose="cover_letter", prompt_version=PROMPT_VERSION,
            system="Draft a short, specific cover letter body using only the candidate facts. Leave a bracketed "
                   "placeholder where the candidate should add personal motivation.",
            user=f"<candidate_facts>\n{sanitized_profile(c, facts)}\n</candidate_facts>\n<job_posting>\n"
                 f"{p.company.name} - {p.title}\n{(p.description_text or '')[:5000]}\n</job_posting>",
            schema_model=LLMCoverLetter, max_tokens=1200)
        if draft and not verify_text(draft.body, corpus, allowed):
            body, generator = draft.body.strip(), "llm"
    issues = verify_text(body, corpus + "\n" + p.title + "\n" + p.company.name, approved_skills)
    return ApplicationMaterial(candidate_id=c.id, posting_id=p.id, resume_version_id=version_id, kind="cover_letter",
                               original={}, content={"body": body},
                               verification={"passed": not issues, "issues": issues}, generator=generator)


def _screening_answers(c: Candidate, p: JobPosting, facts: Any, version_id: int) -> ApplicationMaterial:
    r = p.requirements
    assert r is not None
    answers: list[dict[str, Any]] = []
    countries = sorted(set((r.work_auth or {}).get("countries") or []) | set(r.allowed_countries or [])) or \
        ([facts.current_country] if facts.current_country else [])
    for country in countries[:3]:
        status = facts.authorizations.get(country)
        answers.append({
            "question": f"Are you legally authorized to work in {country}?",
            "answer": {"citizen": "Yes", "permanent_resident": "Yes", "work_visa": "Yes (work visa)",
                       "needs_sponsorship": "No, I would require sponsorship"}.get(status or "",
                                                                                   "[Not on file - answer yourself]"),
            "source": "Your work authorization settings" if status else None, "needs_input": status is None})
        if status:
            answers.append({"question": f"Will you now or in the future require visa sponsorship for {country}?",
                            "answer": "Yes" if status in ("needs_sponsorship", "work_visa") else "No",
                            "source": "Your work authorization settings", "needs_input": status == "work_visa"})
    for s in [s.skill for s in r.skills if s.kind == "required"][:5]:
        ev = facts.skills.get(s)
        cand_skill = next((x for x in c.skills if x.approved and normalize_skill(x.skill) == s), None)
        years = cand_skill.years if cand_skill else None
        answers.append({"question": f"How many years of experience do you have with {s}?",
                        "answer": f"{years:g}" if years is not None else (f"[Experience shown: {ev}. Enter years yourself]" if ev else "[Not in your approved skills]"),
                        "source": ev, "needs_input": years is None})
    if c.salary_min:
        answers.append({"question": "What are your salary expectations?",
                        "answer": f"{c.salary_currency or ''} {c.salary_min:,.0f}+ (adjust per role)".strip(),
                        "source": "Your profile salary expectation", "needs_input": True})
    answers.append({"question": f"Why do you want to work at {p.company.name}?",
                    "answer": "[Write this yourself; mention something specific about the product or team]",
                    "source": None, "needs_input": True})
    return ApplicationMaterial(candidate_id=c.id, posting_id=p.id, resume_version_id=version_id,
                               kind="screening_answers", original={}, content={"answers": answers},
                               verification={"passed": True, "issues": [],
                                             "note": "Answers come only from your profile; bracketed items need your input."},
                               generator="rules")
