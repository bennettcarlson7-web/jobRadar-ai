"""Complete a candidate profile from an uploaded CV.

Uploading your own CV to fill your profile is the approval: its skills and roles are added as approved facts
(each keeps a `resume:<id>` source, so they can be traced and removed). What the person already entered is
never overwritten, and work authorization, citizenship and location are never read from a CV; the result lists
them as still needed.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.matching.taxonomy import normalize_skill
from app.models import Candidate, CandidateExperience, CandidateSkill, ResumeDocument, ResumeVersion

PROFILE_FIELDS = ("full_name", "headline", "summary", "years_experience")
_SENIORITY = (("principal", "principal"), ("staff", "staff"), ("senior", "senior"), (r"\bsr\.?", "senior"),
              ("lead", "senior"), ("junior", "junior"), (r"\bjr\.?", "junior"), ("intern", "intern"))
_CATEGORIES = (("machine learning|\\bml\\b|\\bai\\b|data scien", "ai"), ("platform|infrastructure|sre|devops", "platform"),
               ("full.?stack", "fullstack"), ("backend|back-end", "backend"))


def _empty(value: Any) -> bool:
    return value in (None, "", [], {})


def _latest_role(draft: dict[str, Any]) -> dict[str, Any] | None:
    exps = [e for e in draft.get("experiences", []) if e.get("title")]
    if not exps:
        return None
    return max(exps, key=lambda e: (bool(e.get("is_current")), e.get("start_date") or ""))


def _seniority(title: str) -> str | None:
    return next((level for pattern, level in _SENIORITY if re.search(pattern, title, re.I)), None)


def _category(text: str) -> str:
    return next((cat for pattern, cat in _CATEGORIES if re.search(pattern, text, re.I)), "general")


def fill_profile(db: Session, c: Candidate, doc: ResumeDocument) -> dict[str, Any]:
    """Copy everything usable from the document's extraction into the profile. Returns what changed."""
    draft: dict[str, Any] = doc.extraction or {}
    filled: list[str] = []

    for f in PROFILE_FIELDS:
        if _empty(getattr(c, f)) and not _empty(draft.get(f)):
            setattr(c, f, draft[f])
            filled.append(f)
    contact = dict(c.contact or {})
    for k, v in (draft.get("contact") or {}).items():
        if _empty(contact.get(k)) and not _empty(v):
            contact[k] = v
            filled.append(f"contact.{k}")
    c.contact = contact

    latest = _latest_role(draft)
    role = (c.headline or (latest or {}).get("title") or "").strip()
    if not c.desired_roles and role:
        c.desired_roles = [role[:120]]
        filled.append("desired_roles")
    if not c.target_seniority and role and (level := _seniority(role)):
        c.target_seniority = [level]
        filled.append("target_seniority")
    if not c.work_arrangements and get_settings().job_scope == "remote_us":
        c.work_arrangements = ["remote"]  # the only jobs this installation keeps
        filled.append("work_arrangements")
    if c.label in ("", "My profile") and c.full_name:
        c.label = c.full_name[:120]

    have_skills = {s.skill.lower() for s in c.skills}
    added_skills: list[str] = []
    for item in draft.get("skills", []):
        name = normalize_skill(item["skill"])[:80]
        if not name or name.lower() in have_skills:
            continue
        db.add(CandidateSkill(candidate_id=c.id, skill=name, evidence=item.get("evidence"),
                              source=f"resume:{doc.id}", approved=True))
        have_skills.add(name.lower())
        added_skills.append(name)

    have_roles = {(e.company.lower(), e.title.lower()) for e in c.experiences}
    new_exp_ids: list[int] = []
    for i, e in enumerate(draft.get("experiences", [])):
        company, title = (e.get("company") or "Unknown")[:200], (e.get("title") or "Unknown")[:200]
        if (company.lower(), title.lower()) in have_roles:
            continue
        exp = CandidateExperience(candidate_id=c.id, company=company, title=title, start_date=e.get("start_date"),
                                  end_date=e.get("end_date"), is_current=bool(e.get("is_current")),
                                  bullets=e.get("bullets", []), technologies=e.get("technologies", []),
                                  location=e.get("location"), source=f"resume:{doc.id}", approved=True, sort_order=i)
        db.add(exp)
        db.flush()
        have_roles.add((company.lower(), title.lower()))
        new_exp_ids.append(exp.id)

    # A master resume makes tailoring work straight away; only the first CV creates one.
    created_version = None
    has_version = db.scalar(select(ResumeVersion.id).where(ResumeVersion.candidate_id == c.id).limit(1))
    if has_version is None:
        db.flush()
        db.refresh(c)
        name = "Main resume"
        db.add(ResumeVersion(candidate_id=c.id, name=name, category=_category(role),
                             summary=c.summary or draft.get("summary") or "",
                             skills=[s.skill for s in c.skills if s.approved],
                             experience_ids=[e.id for e in c.experiences if e.approved],
                             education=draft.get("education", []), certifications=draft.get("certifications", []),
                             source_document_id=doc.id))
        created_version = name

    doc.review_status = "applied"
    db.flush()
    return {
        "filled_fields": filled,
        "added_skills": len(added_skills),
        "added_experiences": len(new_exp_ids),
        "created_resume_version": created_version,
        "still_needed": still_needed(c),
        "warnings": [w for w in draft.get("warnings", []) if not w.startswith("Review every item")],
    }


def still_needed(c: Candidate) -> list[str]:
    """What a CV can't provide but matching needs (shown as a short checklist)."""
    out = []
    if not c.work_authorizations:
        out.append("work_authorization")
    if not c.skills:
        out.append("skills")
    if not c.experiences:
        out.append("experience")
    return out
