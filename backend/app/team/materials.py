"""Candidate-specific application materials beyond the tailored resume: recruiter outreach drafts and interview
preparation notes, plus version history and original-vs-tailored comparison.

Every generator reads only the given candidate's *approved* facts and the job's analyzed requirements; nothing
is invented. Each claim carries an evidence reference (the approved fact it comes from). Drafts are never sent
anywhere: people copy them after approval.
"""
from __future__ import annotations

import difflib
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.matching.facts import build_facts
from app.matching.taxonomy import normalize_skill
from app.models import ApplicationMaterial, Candidate, JobMatch, JobPosting


class MaterialError(ValueError):
    pass


def version_new_materials(db: Session, mats: list[ApplicationMaterial], user_id: int | None) -> None:
    """Number each new draft within (candidate, job, kind) and link it to the previous version."""
    for m in mats:
        prev = db.scalar(select(ApplicationMaterial).where(
            ApplicationMaterial.candidate_id == m.candidate_id, ApplicationMaterial.posting_id == m.posting_id,
            ApplicationMaterial.kind == m.kind, ApplicationMaterial.id != m.id).order_by(ApplicationMaterial.id.desc()))
        m.version = (prev.version + 1) if prev else 1
        m.parent_id = prev.id if prev else None
        m.created_by_id = user_id


def versions(db: Session, candidate_id: int, posting_id: int | None, kind: str) -> list[ApplicationMaterial]:
    return list(db.scalars(select(ApplicationMaterial).where(
        ApplicationMaterial.candidate_id == candidate_id, ApplicationMaterial.posting_id == posting_id,
        ApplicationMaterial.kind == kind).order_by(ApplicationMaterial.version)))


def _approved(c: Candidate) -> tuple[dict[str, Any], list[Any]]:
    skills = {normalize_skill(s.skill): s for s in c.skills if s.approved}
    exps = [e for e in c.experiences if e.approved]
    return skills, exps


def _evidence(kind: str, ref: Any, text: str) -> dict[str, Any]:
    return {"fact": kind, "id": ref, "text": text[:300]}


def outreach_draft(db: Session, c: Candidate, p: JobPosting) -> ApplicationMaterial:
    """A short, professional note a candidate (or their representative, openly on their behalf) may send to
    a recruiter. Never sent automatically."""
    if p.requirements is None:
        raise MaterialError("This job has not been analyzed yet")
    skills, exps = _approved(c)
    if not exps:
        raise MaterialError("Approve at least one work experience first")
    req = [s.skill for s in p.requirements.skills if s.kind == "required"]
    matched = [s for s in req if s in skills][:3]
    top = exps[0]
    evidence = [_evidence("experience", top.id, f"{top.title} at {top.company}")]
    evidence += [_evidence("skill", skills[s].id, skills[s].evidence or s) for s in matched]
    lines = ["Hello [recruiter name],", "",
             f"I'm interested in the {p.title} role at {p.company.name}. I currently work as {top.title} at "
             f"{top.company}" + (f", with hands-on experience in {', '.join(matched)}." if matched else "."),
             "I've applied through your careers site and would welcome a short conversation about the team.", "",
             "Thank you,", "[Your name]"]
    return ApplicationMaterial(candidate_id=c.id, posting_id=p.id, kind="outreach_draft", original={},
                               content={"body": "\n".join(lines), "evidence": evidence},
                               verification={"passed": True, "issues": [],
                                             "note": "Built only from approved facts. Edit the bracketed parts; "
                                                     "JobRadar never sends messages."},
                               generator="rules")


def interview_prep(db: Session, c: Candidate, p: JobPosting) -> ApplicationMaterial:
    if p.requirements is None:
        raise MaterialError("This job has not been analyzed yet")
    facts = build_facts(c)
    skills, exps = _approved(c)
    r = p.requirements
    m = db.scalar(select(JobMatch).where(JobMatch.candidate_id == c.id, JobMatch.posting_id == p.id))
    req = [s.skill for s in r.skills if s.kind == "required"]
    strengths, evidence = [], []
    for s in req:
        if s in skills:
            ev = skills[s].evidence or facts.skills.get(s) or "listed in approved skills"
            strengths.append(f"- {s}: prepare a concrete example ({ev[:140]})")
            evidence.append(_evidence("skill", skills[s].id, ev))
    gaps = [f"- {s}: not in approved skills. Be honest; explain related experience or how you would ramp up."
            for s in req if s not in skills]
    stories = []
    for e in exps[:3]:
        for b in e.bullets[:2]:
            stories.append(f"- {e.title} at {e.company}: {b}")
            evidence.append(_evidence("experience", e.id, b))
    resp = [f"- {x}" for x in (r.responsibilities or [])[:6]]
    body = "\n".join([
        f"Interview preparation: {p.title} at {p.company.name}", "",
        "What the role asks for:", *(resp or ["- (no responsibilities extracted)"]), "",
        "Your strengths for it:", *(strengths or ["- (no required skills matched)"]), "",
        "Gaps to address honestly:", *(gaps or ["- None found in the required skills"]), "",
        "Stories to prepare (from your approved experience):", *(stories or ["- Approve experience bullets first"]),
        "", "Questions to ask them:", "- What does success look like in the first 90 days?",
        "- How is the team structured and how are priorities set?",
        "", f"Match summary: {m.explanation}" if m and m.explanation else "",
    ]).strip()
    return ApplicationMaterial(candidate_id=c.id, posting_id=p.id, kind="interview_prep", original={},
                               content={"body": body, "evidence": evidence},
                               verification={"passed": True, "issues": [], "note": "Private notes; built from "
                                             "approved facts and the job description."},
                               generator="rules")


def comparison(m: ApplicationMaterial) -> dict[str, Any]:
    """Original master resume vs tailored version: what was reordered, added or removed, line by line."""
    def lines(doc: dict[str, Any]) -> list[str]:
        out = [f"Summary: {doc.get('summary', '')}", "Skills: " + ", ".join(doc.get("skills", []))]
        for e in doc.get("experience", []):
            out.append(f"{e.get('title')} at {e.get('company')}")
            out += [f"  - {b}" for b in e.get("bullets", [])]
        return out

    a, b = lines(m.original or {}), lines(m.content or {})
    diff = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            diff += [{"op": "same", "text": t} for t in a[i1:i2]]
        else:
            diff += [{"op": "removed", "text": t} for t in a[i1:i2]]
            diff += [{"op": "added", "text": t} for t in b[j1:j2]]
    orig_skills, new_skills = (m.original or {}).get("skills", []), (m.content or {}).get("skills", [])
    return {"diff": diff, "skills_reordered": orig_skills != new_skills and set(orig_skills) == set(new_skills),
            "skills_added": sorted(set(new_skills) - set(orig_skills)),
            "skills_removed": sorted(set(orig_skills) - set(new_skills)),
            "summary_changed": (m.original or {}).get("summary") != (m.content or {}).get("summary"),
            "flagged_gaps": m.flagged_gaps, "verification": m.verification}


def reuse_candidates(db: Session, c: Candidate, p: JobPosting) -> list[ApplicationMaterial]:
    """Approved resumes this candidate already used for jobs with the same normalized title."""
    rows = db.execute(select(ApplicationMaterial, JobPosting.normalized_title).join(
        JobPosting, JobPosting.id == ApplicationMaterial.posting_id).where(
        ApplicationMaterial.candidate_id == c.id, ApplicationMaterial.kind == "tailored_resume",
        ApplicationMaterial.status == "approved", ApplicationMaterial.posting_id != p.id)).all()
    return [m for m, title in rows if title == p.normalized_title][:5]


def count_by_status(db: Session, candidate_id: int) -> dict[str, int]:
    return dict(db.execute(select(ApplicationMaterial.status, func.count()).where(
        ApplicationMaterial.candidate_id == candidate_id).group_by(ApplicationMaterial.status)).all())
