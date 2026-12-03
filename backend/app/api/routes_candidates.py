"""Candidate profiles, verified skills and experience, resume documents, master resumes, saved searches."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.api.deps import (
    DB,
    CurrentActor,
    EditCandidate,
    ManageCandidate,
    ManagerActor,
    ViewCandidate,
)
from app.api.serializers import (
    CANDIDATE_FIELDS,
    candidate_out,
    document_out,
    experience_out,
    skill_out,
    version_out,
)
from app.candidates import autofill
from app.candidates.resume_parse import ResumeParseError, parse_resume
from app.core import storage
from app.core.config import get_settings
from app.core.security import UploadRejected, detect_upload_kind, sha256_hex
from app.core.timeutil import utcnow
from app.db import session_scope
from app.matching.pipeline import rematch_candidate
from app.matching.roletrack import Track as RoleTrack
from app.matching.taxonomy import normalize_skill
from app.models import (
    Candidate,
    CandidateExperience,
    CandidateSkill,
    ResumeDocument,
    ResumeVersion,
    SavedSearch,
)
from app.team.access import audit, visible_candidates
from app.team.candidates import next_internal_ref

router = APIRouter(tags=["candidates"])


class WorkAuth(BaseModel):
    country: str = Field(min_length=2, max_length=2)
    status: Literal["citizen", "permanent_resident", "work_visa", "needs_sponsorship"]

    @field_validator("country")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class CandidateIn(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    full_name: str | None = Field(None, max_length=200)
    contact: dict[str, Any] = {}
    headline: str | None = Field(None, max_length=300)
    summary: str | None = Field(None, max_length=5000)
    years_experience: float | None = Field(None, ge=0, le=60)
    current_country: str | None = Field(None, min_length=2, max_length=2)
    current_city: str | None = Field(None, max_length=120)
    timezone: str = "UTC"
    desired_roles: list[str] = []
    target_seniority: list[Literal["intern", "junior", "mid", "senior", "staff", "principal"]] = []
    industries: list[str] = []
    preferred_countries: list[str] = []
    work_arrangements: list[Literal["remote", "hybrid", "onsite"]] = []
    role_tracks: list[RoleTrack] = Field(default_factory=lambda: list[RoleTrack](["ic"]), min_length=1)
    employment_types: list[Literal["full_time", "part_time", "contract", "internship", "temporary"]] = []
    work_authorizations: list[WorkAuth] = []
    salary_min: float | None = Field(None, ge=0)
    salary_currency: str | None = Field(None, max_length=10)
    required_technologies: list[str] = []
    excluded_technologies: list[str] = []
    excluded_companies: list[str] = []
    alert_min_priority: float = Field(85, ge=0, le=100)
    digest_min_priority: float = Field(70, ge=0, le=100)
    channels: dict[str, Any] = {}
    education: list[str] = Field(default_factory=list, max_length=30)
    certifications: list[str] = Field(default_factory=list, max_length=50)
    preferred_companies: list[str] = Field(default_factory=list, max_length=200)
    preferred_technologies: list[str] = Field(default_factory=list, max_length=100)
    desired_regions: list[str] = Field(default_factory=list, max_length=30)
    working_hours: dict[str, str] | None = None

    @field_validator("working_hours")
    @classmethod
    def _hours(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        import re as _re

        if v is None:
            return v
        out: dict[str, str] = {k: v[k] for k in ("start", "end") if k in v}
        if any(not _re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", x) for x in out.values()):
            raise ValueError("Working hours use HH:MM, for example 09:00")
        return out

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        if v is None:
            return v
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown time zone (use an IANA name such as Europe/Berlin)") from exc
        return v

    @field_validator("current_country")
    @classmethod
    def _cc(cls, v: str | None) -> str | None:
        return v.upper() if v else None

    @field_validator("preferred_countries")
    @classmethod
    def _pcs(cls, v: list[str]) -> list[str]:
        return [x.upper() for x in v if len(x) == 2]


class CandidatePatch(CandidateIn):
    label: str | None = Field(None, min_length=1, max_length=120)  # type: ignore[assignment]
    timezone: str | None = None  # type: ignore[assignment]
    alert_min_priority: float | None = Field(None, ge=0, le=100)  # type: ignore[assignment]
    digest_min_priority: float | None = Field(None, ge=0, le=100)  # type: ignore[assignment]


def _apply(c: Candidate, data: dict[str, Any]) -> None:
    for k, v in data.items():
        if k in CANDIDATE_FIELDS:
            if k == "work_authorizations":
                v = [dict(a) for a in v]
            setattr(c, k, v)


@router.get("/candidates")
def list_candidates(db: DB, actor: CurrentActor) -> list[dict[str, Any]]:
    """Candidates the signed-in user may see: all in the organization for managers and reviewers, assigned
    ones for bidders, their own profile for candidate accounts."""
    return [candidate_out(c, full=False) for c in db.scalars(select(Candidate).where(visible_candidates(actor))
                                                             .order_by(Candidate.id))]


def new_candidate(db: DB, actor: CurrentActor, label: str, **kw: Any) -> Candidate:
    """A candidate in the actor's organization. Personal workspaces (the only member is the profile owner)
    are authorized at once; team candidates start 'pending' until a manager records their consent."""
    from app.models import OrganizationMembership

    members = db.scalar(select(func.count()).select_from(OrganizationMembership).where(
        OrganizationMembership.organization_id == actor.org_id)) or 0
    personal = members <= 1
    c = Candidate(owner_id=actor.user.id, label=label, organization_id=actor.org_id,
                  internal_ref=next_internal_ref(db, actor.org_id),
                  authorization_status="authorized" if personal else "pending",
                  consent_at=utcnow() if personal else None,
                  consent_note="Own profile" if personal else None, **kw)
    db.add(c)
    db.flush()
    audit(db, actor, "candidate", "created", "candidate", c.id, label=label)
    return c


@router.post("/candidates", status_code=201)
def create_candidate(body: CandidateIn, db: DB, actor: ManagerActor) -> dict[str, Any]:
    c = new_candidate(db, actor, body.label)
    _apply(c, body.model_dump())
    db.commit()
    return candidate_out(c)


@router.get("/candidates/{candidate_id}")
def get_candidate(c: ViewCandidate) -> dict[str, Any]:
    return candidate_out(c)


@router.patch("/candidates/{candidate_id}")
def update_candidate(body: CandidatePatch, c: EditCandidate, db: DB) -> dict[str, Any]:
    _apply(c, body.model_dump(exclude_unset=True))
    db.commit()
    return candidate_out(c)


@router.delete("/candidates/{candidate_id}", status_code=204)
def delete_candidate(c: ManageCandidate, db: DB, actor: CurrentActor) -> None:
    """Deletes the profile and everything derived from it (documents, matches, applications)."""
    audit(db, actor, "candidate", "deleted", "candidate", c.id, label=c.label)
    for d in db.scalars(select(ResumeDocument).where(ResumeDocument.candidate_id == c.id)):
        storage.delete(d.storage_path)
    db.delete(c)
    db.commit()


@router.post("/candidates/{candidate_id}/rematch")
async def rematch(c: ViewCandidate, offset: int = 0) -> dict[str, Any]:
    """Re-score jobs for this profile. Each call works for about 20 seconds; repeat with `next_offset` until None."""
    cid = c.id

    def _run() -> dict[str, Any]:
        with session_scope() as s:
            return rematch_candidate(s, cid, offset=offset, budget_seconds=20.0)

    return await run_in_threadpool(_run)


# --- Skills and experience ----------------------------------------------------------------------

class SkillIn(BaseModel):
    skill: str = Field(min_length=1, max_length=80)
    years: float | None = Field(None, ge=0, le=50)
    evidence: str | None = Field(None, max_length=1000)
    approved: bool = True


class SkillPatch(BaseModel):
    years: float | None = Field(None, ge=0, le=50)
    evidence: str | None = Field(None, max_length=1000)
    approved: bool | None = None


@router.post("/candidates/{candidate_id}/skills", status_code=201)
def add_skill(body: SkillIn, c: EditCandidate, db: DB) -> dict[str, Any]:
    s = CandidateSkill(candidate_id=c.id, skill=normalize_skill(body.skill), years=body.years,
                       evidence=body.evidence, approved=body.approved, source="manual")
    try:
        db.add(s)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "That skill is already on the profile") from exc
    return skill_out(s)


def _skill(db: DB, c: Candidate, skill_id: int) -> CandidateSkill:
    s = db.get(CandidateSkill, skill_id)
    if s is None or s.candidate_id != c.id:
        raise HTTPException(404, "Skill not found")
    return s


@router.patch("/candidates/{candidate_id}/skills/{skill_id}")
def update_skill(skill_id: int, body: SkillPatch, c: EditCandidate, db: DB) -> dict[str, Any]:
    s = _skill(db, c, skill_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(s, k, v)
    db.commit()
    return skill_out(s)


@router.delete("/candidates/{candidate_id}/skills/{skill_id}", status_code=204)
def delete_skill(skill_id: int, c: EditCandidate, db: DB) -> None:
    db.delete(_skill(db, c, skill_id))
    db.commit()


class ExperienceIn(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    start_date: str | None = Field(None, pattern=r"^\d{4}(-\d{2})?$")
    end_date: str | None = Field(None, pattern=r"^\d{4}(-\d{2})?$")
    is_current: bool = False
    location: str | None = Field(None, max_length=200)
    industry: str | None = Field(None, max_length=120)
    bullets: list[Annotated[str, Field(max_length=1000)]] = Field(default_factory=list, max_length=30)
    technologies: list[str] = Field(default_factory=list, max_length=60)
    approved: bool = True
    sort_order: int = 0


class ExperiencePatch(ExperienceIn):
    company: str | None = Field(None, min_length=1, max_length=200)  # type: ignore[assignment]
    title: str | None = Field(None, min_length=1, max_length=200)  # type: ignore[assignment]
    is_current: bool | None = None  # type: ignore[assignment]
    approved: bool | None = None  # type: ignore[assignment]
    sort_order: int | None = None  # type: ignore[assignment]


@router.post("/candidates/{candidate_id}/experiences", status_code=201)
def add_experience(body: ExperienceIn, c: EditCandidate, db: DB) -> dict[str, Any]:
    e = CandidateExperience(candidate_id=c.id, source="manual", **body.model_dump())
    e.technologies = [normalize_skill(t) for t in e.technologies]
    db.add(e)
    db.commit()
    return experience_out(e)


def _exp(db: DB, c: Candidate, exp_id: int) -> CandidateExperience:
    e = db.get(CandidateExperience, exp_id)
    if e is None or e.candidate_id != c.id:
        raise HTTPException(404, "Experience not found")
    return e


@router.patch("/candidates/{candidate_id}/experiences/{exp_id}")
def update_experience(exp_id: int, body: ExperiencePatch, c: EditCandidate, db: DB) -> dict[str, Any]:
    e = _exp(db, c, exp_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(e, k, [normalize_skill(t) for t in v] if k == "technologies" else v)
    db.commit()
    return experience_out(e)


@router.delete("/candidates/{candidate_id}/experiences/{exp_id}", status_code=204)
def delete_experience(exp_id: int, c: EditCandidate, db: DB) -> None:
    db.delete(_exp(db, c, exp_id))
    db.commit()


# --- Resume documents ---------------------------------------------------------------------------

MEDIA_TYPES = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
               "json": "application/json"}


async def _read_resume(file: UploadFile) -> tuple[str, str, bytes, str, dict[str, Any]]:
    """Validate and parse an upload: (filename, kind, bytes, text, draft). Raises 422 for unusable files."""
    settings = get_settings()
    data = await file.read(settings.max_upload_bytes + 1)
    filename = Path(file.filename or "resume").name[:200]
    try:
        kind = detect_upload_kind(filename, data, settings.max_upload_bytes)
        text, draft = await run_in_threadpool(parse_resume, kind, data)
    except (UploadRejected, ResumeParseError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return filename, kind, data, text, draft.to_dict()


async def _store_resume(db: DB, c: Candidate, parsed: tuple[str, str, bytes, str, dict[str, Any]],
                        fill: bool) -> dict[str, Any]:
    filename, kind, data, text, draft = parsed
    digest = sha256_hex(data)
    # Original preserved byte-for-byte. The Blob SDK is synchronous, so it runs off the event loop.
    ref = await run_in_threadpool(storage.save, f"resumes/{c.id}/{digest}.{kind}", data, MEDIA_TYPES.get(kind, "text/plain"))
    doc = ResumeDocument(candidate_id=c.id, filename=filename, kind=kind, sha256=digest, size_bytes=len(data),
                         storage_path=ref, extracted_text=text[:200_000], extraction=draft)
    db.add(doc)
    db.flush()
    result = autofill.fill_profile(db, c, doc) if fill else None
    db.commit()
    db.refresh(c)
    return {**document_out(doc), "autofill": result, "candidate": candidate_out(c)}


@router.post("/candidates/from-resume", status_code=201)
async def create_from_resume(db: DB, actor: ManagerActor, file: Annotated[UploadFile, File()],
                             timezone: Annotated[str, Form(max_length=60)] = "UTC") -> dict[str, Any]:
    """Upload a CV and get a completed profile: the quickest way to start."""
    parsed = await _read_resume(file)
    if not any(parsed[4].get(k) for k in ("skills", "experiences", "full_name", "headline", "summary")):
        raise HTTPException(422, autofill.validate_extraction(parsed[4])[0])
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        timezone = "UTC"
    c = new_candidate(db, actor, "My profile", timezone=timezone)
    return await _store_resume(db, c, parsed, fill=True)


@router.post("/candidates/{candidate_id}/documents", status_code=201)
async def upload_resume(c: EditCandidate, db: DB, file: Annotated[UploadFile, File()],
                        fill_profile: bool = True) -> dict[str, Any]:
    """Store a CV and (by default) complete the profile from it; `fill_profile=false` keeps it as a draft."""
    return await _store_resume(db, c, await _read_resume(file), fill=fill_profile)


@router.get("/candidates/{candidate_id}/documents")
def list_documents(c: ViewCandidate, db: DB) -> list[dict[str, Any]]:
    return [document_out(d) for d in db.scalars(select(ResumeDocument).where(ResumeDocument.candidate_id == c.id)
                                                .order_by(ResumeDocument.id.desc()))]


def _doc(db: DB, c: Candidate, doc_id: int) -> ResumeDocument:
    d = db.get(ResumeDocument, doc_id)
    if d is None or d.candidate_id != c.id:
        raise HTTPException(404, "Document not found")
    return d


@router.post("/candidates/{candidate_id}/documents/{doc_id}/fill")
def fill_from_document(doc_id: int, c: EditCandidate, db: DB) -> dict[str, Any]:
    """Fill the profile from a CV that is already stored (e.g. uploaded before automatic filling existed).
    Same rules as an upload: typed values are kept, nothing is duplicated."""
    d = _doc(db, c, doc_id)
    if d.review_status == "applied":
        raise HTTPException(409, "This CV was already added to the profile")
    autofill.refresh_extraction(d)  # stored CVs were read by older versions of the reader
    result = autofill.fill_profile(db, c, d)
    db.commit()
    db.refresh(c)
    return {**document_out(d), "autofill": result, "candidate": candidate_out(c)}


@router.get("/candidates/{candidate_id}/readiness")
def get_readiness(c: ViewCandidate, db: DB) -> dict[str, Any]:
    return autofill.readiness(db, c)


@router.get("/candidates/{candidate_id}/documents/{doc_id}/original")
def download_original(doc_id: int, c: ViewCandidate, db: DB) -> Response:
    d = _doc(db, c, doc_id)
    return Response(storage.load(d.storage_path), media_type=MEDIA_TYPES.get(d.kind, "text/plain"),
                    headers={"Content-Disposition": f'attachment; filename="{d.filename}"'})


class ApplyDraftIn(BaseModel):
    """Which extracted items the candidate reviewed and accepts (indexes into the draft lists)."""
    profile_fields: list[Literal["full_name", "contact", "headline", "summary", "years_experience"]] = []
    skills: list[int] = []
    experiences: list[int] = []
    skill_edits: dict[int, str] = {}
    create_resume_version: str | None = Field(None, max_length=120)
    version_category: Literal["backend", "ai", "platform", "fullstack", "domain", "general"] = "general"


@router.post("/candidates/{candidate_id}/documents/{doc_id}/apply")
def apply_draft(doc_id: int, body: ApplyDraftIn, c: EditCandidate, db: DB) -> dict[str, Any]:
    d = _doc(db, c, doc_id)
    if d.review_status == "applied":
        raise HTTPException(409, "This CV was already added to the profile")
    draft = d.extraction or {}
    for f in body.profile_fields:
        if draft.get(f) not in (None, "", {}, []):
            setattr(c, f, draft[f])
    existing = {s.skill.lower() for s in c.skills}
    added_skills = 0
    for i in body.skills:
        if 0 <= i < len(draft.get("skills", [])):
            item = draft["skills"][i]
            name = normalize_skill(body.skill_edits.get(i, item["skill"]))
            if name.lower() in existing:
                continue
            db.add(CandidateSkill(candidate_id=c.id, skill=name, evidence=item.get("evidence"),
                                  source=f"resume:{d.id}", approved=True))
            existing.add(name.lower())
            added_skills += 1
    new_exp_ids = []
    have_roles = {(x.company.lower(), x.title.lower()) for x in c.experiences}
    for i in body.experiences:
        if 0 <= i < len(draft.get("experiences", [])):
            e = draft["experiences"][i]
            if ((e["company"] or "Unknown").lower(), (e["title"] or "Unknown").lower()) in have_roles:
                continue
            have_roles.add(((e["company"] or "Unknown").lower(), (e["title"] or "Unknown").lower()))
            exp = CandidateExperience(candidate_id=c.id, company=e["company"] or "Unknown", title=e["title"] or "Unknown",
                                      start_date=e.get("start_date"), end_date=e.get("end_date"),
                                      is_current=bool(e.get("is_current")), bullets=e.get("bullets", []),
                                      technologies=e.get("technologies", []), location=e.get("location"),
                                      source=f"resume:{d.id}", approved=True, sort_order=i)
            db.add(exp)
            db.flush()
            new_exp_ids.append(exp.id)
    if body.create_resume_version:
        db.add(ResumeVersion(candidate_id=c.id, name=body.create_resume_version, category=body.version_category,
                             summary=draft.get("summary") or "", skills=[s["skill"] for i, s in enumerate(draft.get("skills", []))
                                                                          if i in body.skills],
                             experience_ids=new_exp_ids, education=draft.get("education", []),
                             certifications=draft.get("certifications", []), source_document_id=d.id))
    d.review_status = "applied"
    db.commit()
    db.refresh(c)
    return {"added_skills": added_skills, "added_experiences": len(new_exp_ids), "candidate": candidate_out(c)}


@router.delete("/candidates/{candidate_id}/documents/{doc_id}", status_code=204)
def delete_document(doc_id: int, c: EditCandidate, db: DB) -> None:
    d = _doc(db, c, doc_id)
    storage.delete(d.storage_path)
    db.delete(d)
    db.commit()


# --- Master resume versions ---------------------------------------------------------------------

class VersionIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    category: Literal["backend", "ai", "platform", "fullstack", "domain", "general"] = "general"
    summary: str = Field("", max_length=3000)
    skills: list[str] = []
    experience_ids: list[int] = []
    education: list[str] = []
    certifications: list[str] = []


@router.get("/candidates/{candidate_id}/resume-versions")
def list_versions(c: ViewCandidate, db: DB) -> list[dict[str, Any]]:
    return [version_out(v) for v in db.scalars(select(ResumeVersion).where(ResumeVersion.candidate_id == c.id)
                                               .order_by(ResumeVersion.id))]


def _check_exps(c: Candidate, ids: list[int]) -> None:
    mine = {e.id for e in c.experiences}
    if set(ids) - mine:
        raise HTTPException(422, "Resume versions may only include your own experience entries")


@router.post("/candidates/{candidate_id}/resume-versions", status_code=201)
def create_version(body: VersionIn, c: EditCandidate, db: DB) -> dict[str, Any]:
    _check_exps(c, body.experience_ids)
    v = ResumeVersion(candidate_id=c.id, **body.model_dump())
    v.skills = [normalize_skill(s) for s in v.skills]
    db.add(v)
    db.commit()
    return version_out(v)


@router.put("/candidates/{candidate_id}/resume-versions/{version_id}")
def update_version(version_id: int, body: VersionIn, c: EditCandidate, db: DB) -> dict[str, Any]:
    v = db.get(ResumeVersion, version_id)
    if v is None or v.candidate_id != c.id:
        raise HTTPException(404, "Resume version not found")
    _check_exps(c, body.experience_ids)
    for k, val in body.model_dump().items():
        setattr(v, k, val)
    v.skills = [normalize_skill(s) for s in v.skills]
    db.commit()
    return version_out(v)


@router.delete("/candidates/{candidate_id}/resume-versions/{version_id}", status_code=204)
def delete_version(version_id: int, c: EditCandidate, db: DB) -> None:
    v = db.get(ResumeVersion, version_id)
    if v is None or v.candidate_id != c.id:
        raise HTTPException(404, "Resume version not found")
    db.delete(v)
    db.commit()


# --- Saved searches -----------------------------------------------------------------------------

class SavedSearchIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    filters: dict[str, Any]


@router.get("/candidates/{candidate_id}/saved-searches")
def list_saved(c: ViewCandidate, db: DB) -> list[dict[str, Any]]:
    return [{"id": s.id, "name": s.name, "filters": s.filters}
            for s in db.scalars(select(SavedSearch).where(SavedSearch.candidate_id == c.id).order_by(SavedSearch.id))]


@router.post("/candidates/{candidate_id}/saved-searches", status_code=201)
def create_saved(body: SavedSearchIn, c: ViewCandidate, db: DB) -> dict[str, Any]:
    s = SavedSearch(candidate_id=c.id, name=body.name, filters=body.filters)
    db.add(s)
    db.commit()
    return {"id": s.id, "name": s.name, "filters": s.filters}


@router.delete("/candidates/{candidate_id}/saved-searches/{search_id}", status_code=204)
def delete_saved(search_id: int, c: ViewCandidate, db: DB) -> None:
    s = db.get(SavedSearch, search_id)
    if s is None or s.candidate_id != c.id:
        raise HTTPException(404, "Saved search not found")
    db.delete(s)
    db.commit()
