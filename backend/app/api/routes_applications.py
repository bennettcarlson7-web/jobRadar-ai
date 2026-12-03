"""Tailored materials, application tracking, alerts/notifications and analytics."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.analytics.service import dashboard, full_analytics
from app.api.deps import (
    DB,
    CurrentActor,
    CurrentUser,
    EditCandidate,
    ViewCandidate,
    WorkCandidate,
    owned_candidate,
)
from app.api.serializers import alert_out, application_out, delivery_out, material_out
from app.applications.service import (
    ApplicationError,
    DuplicateApplication,
    Submission,
    attach_material,
    change_status,
    create_application,
)
from app.core.timeutil import as_utc, utcnow
from app.models import (
    APPLICATION_STATUSES,
    Alert,
    Application,
    ApplicationMaterial,
    Interview,
    JobPosting,
    NotificationDelivery,
)
from app.notifications.service import (
    DeliveryError,
    delivery_summary,
    retry_failed,
    send_email,
    send_slack,
    send_telegram,
)
from app.resumes.export import resume_docx, resume_pdf, text_docx, text_pdf
from app.resumes.tailor import TailorError, tailor_resume, verify_material
from app.team.access import audit
from app.team.policy import policy

router = APIRouter(tags=["applications"])


# --- Materials ----------------------------------------------------------------------------------

class TailorIn(BaseModel):
    posting_id: int
    resume_version_id: int | None = None
    cover_letter: bool = False
    use_ai: bool = True


@router.post("/candidates/{candidate_id}/tailor", status_code=201)
def tailor(body: TailorIn, c: WorkCandidate, db: DB, actor: CurrentActor) -> list[dict[str, Any]]:
    """Generate drafts from the candidate's approved facts only. Drafts must be approved before use."""
    p = db.get(JobPosting, body.posting_id)
    if p is None:
        raise HTTPException(404, "Job not found")
    try:
        mats = tailor_resume(db, c, p, resume_version_id=body.resume_version_id, use_ai=body.use_ai,
                             cover_letter=body.cover_letter)
    except TailorError as exc:
        raise HTTPException(422, str(exc)) from exc
    from app.team.materials import version_new_materials

    version_new_materials(db, mats, actor.user.id)
    from app.team import notify

    notify.materials_for_approval(db, c, p.id, [m.id for m in mats])
    db.commit()
    return [material_out(m) for m in mats]


@router.get("/candidates/{candidate_id}/materials")
def list_materials(c: ViewCandidate, db: DB, posting_id: int | None = None) -> list[dict[str, Any]]:
    q = select(ApplicationMaterial).where(ApplicationMaterial.candidate_id == c.id)
    if posting_id is not None:
        q = q.where(ApplicationMaterial.posting_id == posting_id)
    return [material_out(m) for m in db.scalars(q.order_by(ApplicationMaterial.id.desc()).limit(100))]


def _material(db: DB, user: CurrentUser, material_id: int, need: str = "view") -> ApplicationMaterial:
    m = db.get(ApplicationMaterial, material_id)
    if m is None:
        raise HTTPException(404, "Material not found")
    owned_candidate(db, user, m.candidate_id, need)
    return m


@router.get("/materials/{material_id}")
def get_material(material_id: int, db: DB, user: CurrentUser) -> dict[str, Any]:
    return material_out(_material(db, user, material_id))


class MaterialEdit(BaseModel):
    content: dict[str, Any]


@router.put("/materials/{material_id}")
def edit_material(material_id: int, body: MaterialEdit, db: DB, user: CurrentUser) -> dict[str, Any]:
    """Candidate edits re-run verification; any edit returns the material to draft."""
    m = _material(db, user, material_id, "work")
    c = owned_candidate(db, user, m.candidate_id, "work")
    from app.matching.facts import build_facts

    if m.kind == "tailored_resume":
        m.verification = {**verify_material(body.content, c, set(build_facts(c).skills),
                                          str((m.original or {}).get("summary") or "")),
                          "edited_by_candidate": True}
    m.content = body.content
    m.status, m.approved_at = "draft", None
    db.commit()
    return material_out(m)


@router.post("/materials/{material_id}/{decision}")
def decide_material(material_id: int, decision: Literal["approve", "reject"], db: DB, user: CurrentUser) -> dict[str, Any]:
    """Approval needs the 'approve' permission (managers, reviewers, the candidate): bidders prepare drafts but
    cannot approve their own."""
    m = _material(db, user, material_id, "approve")
    if decision == "approve":
        if m.kind == "tailored_resume" and not m.verification.get("passed"):
            raise HTTPException(422, "Resolve the verification issues before approving: "
                                + "; ".join(m.verification.get("issues", [])[:3]))
        m.status, m.approved_at, m.approved_by_id = "approved", utcnow(), user.id
    else:
        m.status, m.approved_at, m.approved_by_id = "rejected", None, None
    from app.team.access import resolve_actor

    audit(db, resolve_actor(db, user), "material", decision + "d", "material", m.id, kind=m.kind)
    db.commit()
    return material_out(m)


@router.get("/materials/{material_id}/export")
def export_material(material_id: int, db: DB, user: CurrentUser, format: Literal["docx", "pdf"] = "pdf") -> Response:
    """Approved materials export clean; drafts are watermarked as not approved for external use."""
    m = _material(db, user, material_id)
    draft = m.status != "approved"
    if m.kind in ("outreach_draft", "interview_prep"):
        body = str(m.content.get("body", ""))
        title = "Recruiter outreach draft" if m.kind == "outreach_draft" else "Interview preparation"
        data = text_docx(title, body, draft=draft) if format == "docx" else text_pdf(title, body, draft=draft)
        media = "application/pdf" if format == "pdf" else \
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return Response(data, media_type=media, headers={
            "Content-Disposition": f'attachment; filename="{m.kind.replace("_", "-")}-{m.id}.{format}"'})
    if m.kind == "tailored_resume":
        data = resume_docx(m.content, draft=draft) if format == "docx" else resume_pdf(m.content, draft=draft)
        name = "resume"
    elif m.kind == "cover_letter":
        body = m.content.get("body", "")
        data = text_docx("Cover letter", body, draft=draft) if format == "docx" else text_pdf("Cover letter", body, draft=draft)
        name = "cover-letter"
    else:
        body = "\n\n".join(f"Q: {a['question']}\nA: {a['answer']}" for a in m.content.get("answers", []))
        data = text_docx("Screening answers", body, draft=draft) if format == "docx" else text_pdf("Screening answers", body, draft=draft)
        name = "screening-answers"
    media = "application/pdf" if format == "pdf" else \
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    suffix = "-DRAFT" if draft else ""
    return Response(data, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}-{m.id}{suffix}.{format}"'})


# --- Applications -------------------------------------------------------------------------------

class ApplicationIn(BaseModel):
    posting_id: int | None = None
    status: str = "shortlisted"
    company_name: str | None = Field(None, max_length=200)
    job_title: str | None = Field(None, max_length=300)
    application_url: str | None = Field(None, max_length=1000)
    notes: str | None = Field(None, max_length=5000)


class SubmissionIn(BaseModel):
    method: Literal["employer_site", "email", "referral", "recruiter", "other"]
    reference: str | None = Field(None, max_length=200)
    submitted_at: datetime | None = None
    note: str | None = Field(None, max_length=500)


class ApplicationPatch(BaseModel):
    status: str | None = None
    status_note: str | None = Field(None, max_length=500)
    notes: str | None = Field(None, max_length=5000)
    recruiter: dict[str, Any] | None = None
    follow_up_at: datetime | None = None
    referral_source: str | None = Field(None, max_length=200)
    resume_version_id: int | None = None
    material_id: int | None = None
    applied_at: datetime | None = None
    submission: SubmissionIn | None = None  # required to mark an application applied


@router.get("/candidates/{candidate_id}/applications")
def list_applications(c: ViewCandidate, db: DB) -> dict[str, Any]:
    apps = db.scalars(select(Application).where(Application.candidate_id == c.id)
                      .order_by(Application.updated_at.desc())).all()
    return {"statuses": APPLICATION_STATUSES, "items": [application_out(a) for a in apps]}


@router.post("/candidates/{candidate_id}/applications", status_code=201)
def add_application(body: ApplicationIn, c: WorkCandidate, db: DB, actor: CurrentActor) -> dict[str, Any]:
    posting = db.get(JobPosting, body.posting_id) if body.posting_id else None
    if body.posting_id and posting is None:
        raise HTTPException(404, "Job not found")
    try:
        a = create_application(db, c, posting, status=body.status, company_name=body.company_name,
                               job_title=body.job_title, application_url=body.application_url, notes=body.notes,
                               actor_id=actor.user.id,
                               bidder_id=actor.user.id if actor.role == "bidder" else None)
    except DuplicateApplication as exc:
        from app.team import notify

        notify.duplicate_attempt(db, exc.existing, actor.user.id)
        db.commit()  # keep the duplicate-attempt record
        raise HTTPException(409, {"message": str(exc), "existing_id": exc.existing.id}) from exc
    except ApplicationError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(a)
    return application_out(a)


def _application(db: DB, user: CurrentUser, application_id: int, need: str = "view") -> Application:
    a = db.get(Application, application_id)
    if a is None:
        raise HTTPException(404, "Application not found")
    owned_candidate(db, user, a.candidate_id, need)
    from app.team.access import resolve_actor

    actor = resolve_actor(db, user)
    if actor.role == "bidder" and a.bidder_id not in (None, user.id):
        raise HTTPException(404, "Application not found")
    return a


@router.patch("/applications/{application_id}")
def update_application(application_id: int, body: ApplicationPatch, db: DB, actor: CurrentActor) -> dict[str, Any]:
    user = actor.user
    a = _application(db, user, application_id, "work")
    data = body.model_dump(exclude_unset=True)
    try:
        if "material_id" in data and data["material_id"] is not None:
            attach_material(db, a, _material(db, user, data["material_id"], "work"))
        for k in ("notes", "recruiter", "referral_source", "resume_version_id"):
            if k in data:
                setattr(a, k, data[k])
        if "follow_up_at" in data:
            a.follow_up_at = as_utc(data["follow_up_at"])
        sub = body.submission
        submission = Submission(method=sub.method, reference=sub.reference, note=sub.note,
                                submitted_at=sub.submitted_at or body.applied_at) if sub else None
        if body.status or submission:
            change_status(db, a, body.status or a.status, body.status_note, actor_id=user.id,
                          submission=submission, policy=policy(actor.org))
    except ApplicationError as exc:
        raise HTTPException(422, str(exc)) from exc
    a.updated_at = utcnow()
    db.commit()
    db.refresh(a)
    return application_out(a)


@router.delete("/applications/{application_id}", status_code=204)
def delete_application(application_id: int, db: DB, actor: CurrentActor) -> None:
    a = _application(db, actor.user, application_id, "manage")
    audit(db, actor, "application", "deleted", "application", a.id, status=a.status)
    db.delete(a)
    db.commit()


class InterviewIn(BaseModel):
    scheduled_at: datetime
    kind: str = Field("interview", max_length=60)
    notes: str | None = Field(None, max_length=2000)


@router.post("/applications/{application_id}/interviews", status_code=201)
def add_interview(application_id: int, body: InterviewIn, db: DB, actor: CurrentActor) -> dict[str, Any]:
    a = _application(db, actor.user, application_id, "work")
    if a.submission is None:
        raise HTTPException(422, "Record the submission before adding interviews")
    when = as_utc(body.scheduled_at)
    kind = body.kind.lower()
    stage = "final" if "final" in kind else "technical" if "tech" in kind else "screening" if "screen" in kind         else "other"
    db.add(Interview(application_id=a.id, scheduled_at=when, kind=body.kind, notes=body.notes, stage=stage,
                     organization_id=a.organization_id, candidate_id=a.candidate_id, status="scheduled",
                     history=[], created_at=utcnow(), updated_at=utcnow()))
    if a.first_interview_at is None:
        a.first_interview_at = utcnow()
    if a.status in ("submitted", "confirmed", "recruiter_response", "screening_requested"):
        target = {"final": "final_interview", "technical": "technical_interview",
                  "screening": "screening_requested"}.get(stage, "interview_scheduled")
        change_status(db, a, target, f"Interview scheduled ({body.kind})", actor_id=actor.user.id,
                      policy=policy(actor.org))
    db.commit()
    db.refresh(a)
    return application_out(a)


@router.get("/applications/{application_id}/autofill")
def autofill(application_id: int, db: DB, user: CurrentUser) -> dict[str, Any]:
    """Copy-ready answers for official application forms. JobRadar never submits forms itself."""
    a = _application(db, user, application_id, "work")
    c = owned_candidate(db, user, a.candidate_id, "work")
    contact = c.contact or {}
    return {"apply_url": a.application_url, "note": "Open the official application form and paste these values. "
                                                    "Review everything before submitting.",
            "fields": {"full_name": c.full_name, "email": contact.get("email"), "phone": contact.get("phone"),
                       "links": contact.get("links", []), "location": ", ".join(filter(None, [c.current_city, c.current_country])),
                       "current_title": c.headline, "years_experience": c.years_experience,
                       "work_authorizations": c.work_authorizations,
                       "salary_expectation": f"{c.salary_currency or ''} {c.salary_min:,.0f}".strip() if c.salary_min else None},
            "material_id": a.material_id}


# --- Alerts and notifications -------------------------------------------------------------------

@router.get("/candidates/{candidate_id}/alerts")
def list_alerts(c: ViewCandidate, db: DB, unread_only: bool = False, limit: int = 100) -> dict[str, Any]:
    q = select(Alert).where(Alert.candidate_id == c.id)
    if unread_only:
        q = q.where(Alert.read_at.is_(None))
    alerts = db.scalars(q.order_by(Alert.id.desc()).limit(min(limit, 500))).all()
    deliveries = db.scalars(select(NotificationDelivery).where(NotificationDelivery.candidate_id == c.id)
                            .order_by(NotificationDelivery.id.desc()).limit(100)).all()
    unread = sum(1 for a in alerts if a.read_at is None)
    return {"unread": unread, "items": [alert_out(a) for a in alerts], "deliveries": [delivery_out(d) for d in deliveries]}


@router.get("/candidates/{candidate_id}/notifications/summary")
def notifications_summary(c: ViewCandidate, db: DB) -> dict[str, Any]:
    return delivery_summary(db, c)


@router.post("/candidates/{candidate_id}/notifications/retry-failed")
def notifications_retry_failed(c: EditCandidate, db: DB) -> dict[str, int]:
    n = retry_failed(db, c.id)
    db.commit()
    return {"requeued": n}


@router.post("/alerts/{alert_id}/read")
def mark_read(alert_id: int, db: DB, user: CurrentUser) -> dict[str, Any]:
    a = db.get(Alert, alert_id)
    if a is None:
        raise HTTPException(404, "Alert not found")
    owned_candidate(db, user, a.candidate_id)
    a.read_at = a.read_at or utcnow()
    db.commit()
    return alert_out(a)


@router.post("/candidates/{candidate_id}/alerts/read-all")
def mark_all_read(c: ViewCandidate, db: DB) -> dict[str, int]:
    n = 0
    for a in db.scalars(select(Alert).where(Alert.candidate_id == c.id, Alert.read_at.is_(None))):
        a.read_at = utcnow()
        n += 1
    db.commit()
    return {"marked": n}


class TestNotificationIn(BaseModel):
    channel: Literal["email", "telegram", "slack"]


@router.post("/candidates/{candidate_id}/notifications/test")
def test_notification(body: TestNotificationIn, c: EditCandidate) -> dict[str, Any]:
    ch = c.channels or {}
    try:
        if body.channel == "email":
            if not ch.get("email"):
                return {"ok": False, "error": "Add an email address to the profile's notification settings"}
            send_email(ch["email"], "JobRadar test notification", "Notifications are working.")
        elif body.channel == "telegram":
            if not ch.get("telegram_chat_id"):
                return {"ok": False, "error": "Add a Telegram chat ID to the profile's notification settings"}
            send_telegram(str(ch["telegram_chat_id"]), "JobRadar test notification: notifications are working.")
        else:
            send_slack("JobRadar test notification: notifications are working.")
    except DeliveryError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True}


# --- Analytics ----------------------------------------------------------------------------------

@router.get("/candidates/{candidate_id}/dashboard")
def candidate_dashboard(c: ViewCandidate, db: DB) -> dict[str, Any]:
    return dashboard(db, c)


@router.get("/candidates/{candidate_id}/analytics")
def candidate_analytics(c: ViewCandidate, db: DB, days: int = 30) -> dict[str, Any]:
    return full_analytics(db, c, max(1, min(days, 365)))
