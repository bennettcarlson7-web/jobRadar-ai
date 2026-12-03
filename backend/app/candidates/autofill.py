"""Complete a candidate profile from an uploaded CV.

Uploading your own CV to fill your profile is the approval: its skills and roles are added as approved facts
(each keeps a `resume:<id>` source, so they can be traced and removed). What the person already entered is
never overwritten, and work authorization, citizenship and location are never read from a CV; the result lists
them as still needed.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.candidates.resume_parse import ResumeParseError, structure_json, structure_text
from app.core.config import get_settings
from app.matching.extract import seniority_from_title
from app.matching.taxonomy import normalize_skill
from app.models import Candidate, CandidateExperience, CandidateSkill, ResumeDocument, ResumeVersion

PROFILE_FIELDS = ("full_name", "headline", "summary", "years_experience")
MIN_SKILLS = 5  # fewer usually means the CV's skills section wasn't recognized
_CATEGORIES = (("machine learning|\\bml\\b|\\bai\\b|data scien", "ai"), ("platform|infrastructure|sre|devops", "platform"),
               ("full.?stack", "fullstack"), ("backend|back-end", "backend"))


def _empty(value: Any) -> bool:
    return value in (None, "", [], {})


def _latest_role(draft: dict[str, Any]) -> dict[str, Any] | None:
    exps = [e for e in draft.get("experiences", []) if e.get("title")]
    if not exps:
        return None
    return max(exps, key=lambda e: (bool(e.get("is_current")), e.get("start_date") or ""))


def validate_extraction(draft: dict[str, Any]) -> list[str]:
    """Problems with what was read from a CV, phrased for the person (empty list = looks complete)."""
    issues = []
    skills, exps = draft.get("skills") or [], draft.get("experiences") or []
    if not skills and not exps and not any(draft.get(f) for f in PROFILE_FIELDS):
        return ["Nothing could be read from this file. Is it a scanned image? Try a PDF exported from Word or Google Docs."]
    if not exps:
        issues.append("No dated jobs were found. Add your roles by hand, or check that dates look like 'Jan 2020 - Present'.")
    elif any(not (e.get("title") and e.get("company")) for e in exps):
        issues.append("Some jobs are missing a title or company. Check them under Work experience.")
    if len(skills) < MIN_SKILLS:
        issues.append(f"Only {len(skills)} skill{'s' if len(skills) != 1 else ''} found. Add the rest by hand so matching can use them.")
    if not draft.get("full_name"):
        issues.append("Your name wasn't found at the top of the CV.")
    return issues


def _category(text: str) -> str:
    return next((cat for pattern, cat in _CATEGORIES if re.search(pattern, text, re.I)), "general")


def refresh_extraction(doc: ResumeDocument) -> bool:
    """Re-read a stored, not-yet-applied CV with the current reader. CVs uploaded earlier were read by older
    versions (which, for example, mistook wrapped bullet lines for job titles). Returns True if re-read."""
    if doc.review_status != "pending" or not doc.extracted_text:
        return False
    try:
        if doc.kind == "json":
            draft = structure_json(doc.extracted_text.encode("utf-8"))
        else:
            draft = structure_text(doc.extracted_text)
    except ResumeParseError:
        return False
    doc.extraction = draft.to_dict()
    return True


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
    if not c.target_seniority and role and (level := seniority_from_title(role)):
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

    # A master resume makes tailoring work straight away; only the first CV creates one, and only when there is
    # approved experience to put in it (an empty master resume can't be tailored).
    created_version = None
    db.flush()
    db.refresh(c)
    has_version = db.scalar(select(ResumeVersion.id).where(ResumeVersion.candidate_id == c.id).limit(1))
    if has_version is None and any(e.approved for e in c.experiences):
        name = "Main resume"
        db.add(ResumeVersion(candidate_id=c.id, name=name, category=_category(role),
                             summary=c.summary or draft.get("summary") or "",
                             skills=[s.skill for s in c.skills if s.approved],
                             experience_ids=[e.id for e in c.experiences if e.approved],
                             education=draft.get("education", []), certifications=draft.get("certifications", []),
                             source_document_id=doc.id))
        created_version = name

    issues = validate_extraction(draft)
    usable = bool(filled or added_skills or new_exp_ids or draft.get("skills") or draft.get("experiences"))
    if usable:
        doc.review_status = "applied"  # an unreadable file stays pending, so a later fix can still apply it
    db.flush()
    return {
        "filled_fields": filled,
        "added_skills": len(added_skills),
        "added_experiences": len(new_exp_ids),
        "created_resume_version": created_version,
        "still_needed": still_needed(c),
        "warnings": issues,
        "applied": usable,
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


def readiness(db: Session, c: Candidate) -> dict[str, Any]:
    """How ready the profile is for matching and applying: a score and a checklist of what's missing."""
    skills = sum(1 for s in c.skills if s.approved)
    exps = sum(1 for e in c.experiences if e.approved)
    versions = db.scalar(select(func.count()).select_from(ResumeVersion).where(ResumeVersion.candidate_id == c.id)) or 0
    pending = db.scalars(select(ResumeDocument).where(ResumeDocument.candidate_id == c.id,
                                                      ResumeDocument.review_status == "pending")
                         .order_by(ResumeDocument.id.desc())).first()
    channels = c.channels or {}
    checks = [
        # (key, weight, done, label, detail)
        ("skills", 25, skills >= MIN_SKILLS, "Skills", f"{skills} approved" + ("" if skills >= MIN_SKILLS else
                                                                           f"; add at least {MIN_SKILLS}")),
        ("experience", 25, exps >= 1, "Work experience", f"{exps} approved role{'s' if exps != 1 else ''}"),
        ("work_authorization", 20, bool(c.work_authorizations), "Work authorization",
         "set" if c.work_authorizations else "needed to mark jobs eligible (a CV never states it)"),
        ("preferences", 10, bool(c.desired_roles and c.target_seniority), "Desired role and seniority",
         ", ".join(c.desired_roles[:2] + c.target_seniority[:2]) or "not set"),
        ("master_resume", 15, versions > 0, "Master resume", f"{versions}" if versions else "needed to tailor resumes"),
        ("notifications", 5, bool(channels.get("email") or channels.get("telegram_chat_id") or channels.get("slack")),
         "Alert channel", "in-app only" if not channels.get("email") else "email"),
    ]
    score = sum(w for _, w, done, _, _ in checks if done)
    out: dict[str, Any] = {
        "score": score,
        "ready": score >= 80 and skills >= MIN_SKILLS and exps >= 1,
        "checks": [{"key": k, "done": done, "label": label, "detail": detail} for k, _, done, label, detail in checks],
        "pending_document": None,
    }
    if pending is not None and pending.extraction:
        d = pending.extraction
        out["pending_document"] = {"id": pending.id, "filename": pending.filename,
                                   "skills": len(d.get("skills") or []), "experiences": len(d.get("experiences") or [])}
    return out
