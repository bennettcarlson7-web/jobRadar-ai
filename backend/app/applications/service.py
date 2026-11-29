"""Application lifecycle. JobRadar never submits applications or contacts employers; it tracks them."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import (
    APPLICATION_STATUSES,
    Application,
    ApplicationEvent,
    ApplicationMaterial,
    Candidate,
    JobPosting,
)

RESPONSE_STATUSES = {"recruiter_screening", "technical_assessment", "interview", "offer"}
INTERVIEW_STATUSES = {"interview", "offer"}
EXTERNAL_STATUSES = {"ready_to_apply", "applied"}


class ApplicationError(ValueError):
    pass


def create_application(session: Session, c: Candidate, posting: JobPosting | None, *, status: str = "shortlisted",
                       company_name: str | None = None, job_title: str | None = None,
                       application_url: str | None = None, notes: str | None = None) -> Application:
    if status not in APPLICATION_STATUSES:
        raise ApplicationError(f"Unknown status {status}")
    if posting is not None:
        existing = session.scalar(select(Application).where(Application.candidate_id == c.id,
                                                            Application.posting_id == posting.id))
        if existing:
            return existing
    app = Application(
        candidate_id=c.id, posting_id=posting.id if posting else None,
        company_name=(posting.company.name if posting else company_name) or "Unknown company",
        job_title=(posting.title if posting else job_title) or "Unknown role", status=status,
        application_url=(posting.apply_url if posting else application_url),
        job_published_at=posting.published_at if posting else None,
        source_kind=posting.source.kind if posting else "external", notes=notes,
    )
    session.add(app)
    session.flush()
    session.add(ApplicationEvent(application_id=app.id, from_status=None, to_status=status))
    return app


def change_status(session: Session, app: Application, status: str, note: str | None = None) -> Application:
    if status not in APPLICATION_STATUSES:
        raise ApplicationError(f"Unknown status {status}")
    if status in EXTERNAL_STATUSES and app.material_id:
        material = session.get(ApplicationMaterial, app.material_id)
        if material is not None and material.status != "approved":
            raise ApplicationError("Approve the tailored materials before marking the application ready or applied")
    if status == app.status:
        return app
    session.add(ApplicationEvent(application_id=app.id, from_status=app.status, to_status=status, note=note))
    app.status = status
    app.updated_at = utcnow()
    if status == "applied" and app.applied_at is None:
        app.applied_at = utcnow()
    return app


def attach_material(session: Session, app: Application, material: ApplicationMaterial) -> None:
    if material.candidate_id != app.candidate_id:
        raise ApplicationError("Material belongs to another candidate")
    app.material_id = material.id
    app.resume_version_id = material.resume_version_id
    app.updated_at = utcnow()
