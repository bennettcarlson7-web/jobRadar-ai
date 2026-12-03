"""ORM -> JSON shapes shared by the API routers."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.models import (
    Alert,
    Application,
    ApplicationEvent,
    ApplicationMaterial,
    Candidate,
    CandidateExperience,
    CandidateSkill,
    Company,
    Interview,
    JobMatch,
    JobPosting,
    JobSource,
    NotificationDelivery,
    ResumeDocument,
    ResumeVersion,
)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def source_out(s: JobSource) -> dict[str, Any]:
    return {"id": s.id, "company_id": s.company_id, "company_name": s.company.name if s.company else None,
            "kind": s.kind, "board_token": s.board_token, "feed_url": s.feed_url, "region": s.region,
            "enabled": s.enabled, "poll_minutes": s.poll_minutes, "status": s.status if s.enabled else "disabled",
            "baseline_completed_at": iso(s.baseline_completed_at), "last_attempt_at": iso(s.last_attempt_at),
            "last_success_at": iso(s.last_success_at), "last_error": s.last_error,
            "consecutive_failures": s.consecutive_failures, "next_poll_at": iso(s.next_poll_at),
            "disabled_reason": s.disabled_reason}


def company_out(c: Company) -> dict[str, Any]:
    return {"id": c.id, "name": c.name, "website": c.website, "careers_url": c.careers_url, "industry": c.industry,
            "headquarters": c.headquarters, "priority": c.priority, "notes": c.notes, "is_demo": c.is_demo,
            "sources": [source_out(s) for s in c.sources],
            "last_successful_scan": iso(max((s.last_success_at for s in c.sources if s.last_success_at), default=None))}


def posting_out(p: JobPosting, *, full: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": p.id, "title": p.title, "company": {"id": p.company_id, "name": p.company.name, "priority": p.company.priority},
        "source_kind": p.source.kind if p.source else None, "location": p.location_text,
        "workplace_type": p.workplace_type, "employment_type": p.employment_type, "department": p.department,
        "apply_url": p.apply_url, "status": p.status, "is_demo": p.is_demo,
        "salary": {"min": p.salary_min, "max": p.salary_max, "currency": p.salary_currency,
                   "interval": p.salary_interval, "text": p.salary_text},
        "freshness": {
            "discovery_class": p.discovery_class, "published_at": iso(p.published_at),
            "published_at_source": p.published_at_source, "published_confidence": p.published_confidence,
            "last_published_at": iso(p.last_published_at), "source_updated_at": iso(p.source_updated_at),
            "first_seen_at": iso(p.first_seen_at), "last_seen_at": iso(p.last_seen_at),
            "last_verified_at": iso(p.last_verified_at), "closed_at": iso(p.closed_at),
            "update_count": p.update_count,
        },
        "duplicate": {"canonical_id": p.canonical_id, "reposted_from_id": p.reposted_from_id,
                      "possible_duplicate_of_id": p.possible_duplicate_of_id, "reason": p.duplicate_reason},
    }
    if full:
        out["description_html"] = p.description_html
        out["description_text"] = p.description_text if not p.description_html else None
        r = p.requirements
        out["requirements"] = None if r is None else {
            "extractor": r.extractor, "extractor_version": r.extractor_version, "seniority": r.seniority,
            "role_track": r.role_track,
            "min_years": r.min_years, "responsibilities": r.responsibilities, "domains": r.domains,
            "remote_scope": r.remote_scope, "allowed_countries": r.allowed_countries,
            "allowed_regions": r.allowed_regions, "timezone_range": r.timezone_range, "work_auth": r.work_auth,
            "employment_type": r.employment_type, "compensation": r.compensation,
            "mandatory_qualifications": r.mandatory_qualifications,
            "skills": [{"skill": s.skill, "kind": s.kind, "evidence": s.evidence} for s in r.skills],
        }
    return out


def match_out(m: JobMatch | None) -> dict[str, Any] | None:
    if m is None:
        return None
    return {"id": m.id, "stage": m.stage, "eligibility": m.eligibility, "eligibility_checks": m.eligibility_checks,
            "fit_score": m.fit_score, "components": m.components, "matching_skills": m.matching_skills,
            "related_skills": m.related_skills, "missing_required": m.missing_required,
            "missing_preferred": m.missing_preferred, "evidence": m.evidence, "gaps": m.gaps,
            "explanation": m.explanation, "recommended_action": m.recommended_action,
            "embedding_similarity": m.embedding_similarity, "confidence": m.confidence,
            "confidence_label": m.confidence_label, "priority_score": m.priority_score,
            "priority_label": m.priority_label, "priority_factors": m.priority_factors,
            "llm_assessment": m.llm_assessment, "scoring_version": m.scoring_version, "inputs_hash": m.inputs_hash,
            "bookmarked": m.bookmarked, "dismissed": m.dismissed, "referral_available": m.referral_available,
            "computed_at": iso(m.computed_at)}


def skill_out(s: CandidateSkill) -> dict[str, Any]:
    return {"id": s.id, "skill": s.skill, "years": s.years, "evidence": s.evidence, "source": s.source,
            "approved": s.approved}


def experience_out(e: CandidateExperience) -> dict[str, Any]:
    return {"id": e.id, "company": e.company, "title": e.title, "start_date": e.start_date, "end_date": e.end_date,
            "is_current": e.is_current, "location": e.location, "industry": e.industry, "bullets": e.bullets,
            "technologies": e.technologies, "source": e.source, "approved": e.approved, "sort_order": e.sort_order}


CANDIDATE_FIELDS = ("label", "full_name", "contact", "headline", "summary", "years_experience", "current_country",
                    "current_city", "timezone", "desired_roles", "target_seniority", "industries",
                    "preferred_countries", "work_arrangements", "role_tracks", "employment_types", "work_authorizations",
                    "salary_min", "salary_currency", "required_technologies", "excluded_technologies",
                    "excluded_companies", "alert_min_priority", "digest_min_priority", "channels",
                    "education", "certifications", "preferred_companies", "preferred_technologies",
                    "desired_regions", "working_hours")
# Set only by managers (PATCH /api/team/candidates/{id}).
CANDIDATE_ADMIN_FIELDS = ("internal_ref", "authorization_status", "active", "daily_target", "user_id",
                          "consent_note")


def candidate_out(c: Candidate, *, full: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {"id": c.id, "is_demo": c.is_demo, "created_at": iso(c.created_at),
                           "updated_at": iso(c.updated_at)}
    for f in CANDIDATE_FIELDS + CANDIDATE_ADMIN_FIELDS:
        out[f] = getattr(c, f)
    out["organization_id"] = c.organization_id
    out["consent_at"], out["consent_revoked_at"] = iso(c.consent_at), iso(c.consent_revoked_at)
    if full:
        out["skills"] = [skill_out(s) for s in c.skills]
        out["experiences"] = [experience_out(e) for e in c.experiences]
    return out


def document_out(d: ResumeDocument) -> dict[str, Any]:
    return {"id": d.id, "filename": d.filename, "kind": d.kind, "size_bytes": d.size_bytes, "sha256": d.sha256,
            "uploaded_at": iso(d.uploaded_at), "review_status": d.review_status, "extraction": d.extraction}


def version_out(v: ResumeVersion) -> dict[str, Any]:
    return {"id": v.id, "name": v.name, "category": v.category, "summary": v.summary, "skills": v.skills,
            "experience_ids": v.experience_ids, "education": v.education, "certifications": v.certifications,
            "source_document_id": v.source_document_id, "created_at": iso(v.created_at)}


def material_out(m: ApplicationMaterial) -> dict[str, Any]:
    return {"id": m.id, "candidate_id": m.candidate_id, "posting_id": m.posting_id,
            "resume_version_id": m.resume_version_id, "kind": m.kind, "original": m.original, "content": m.content,
            "verification": m.verification, "flagged_gaps": m.flagged_gaps, "generator": m.generator,
            "status": m.status, "approved_at": iso(m.approved_at), "created_at": iso(m.created_at),
            "approved_by_id": m.approved_by_id, "application_id": m.application_id, "version": m.version,
            "parent_id": m.parent_id, "model": m.model,
            # Drafts are AI/rule generated and not yet approved; only approved materials may be used.
            "is_draft": m.status != "approved"}


def application_out(a: Application) -> dict[str, Any]:
    return {"id": a.id, "candidate_id": a.candidate_id, "posting_id": a.posting_id, "company_name": a.company_name,
            "job_title": a.job_title, "status": a.status, "resume_version_id": a.resume_version_id,
            "material_id": a.material_id, "application_url": a.application_url,
            "job_published_at": iso(a.job_published_at), "applied_at": iso(a.applied_at),
            "follow_up_at": iso(a.follow_up_at), "recruiter": a.recruiter, "referral_source": a.referral_source,
            "source_kind": a.source_kind, "notes": a.notes, "created_at": iso(a.created_at),
            "updated_at": iso(a.updated_at),
            "organization_id": a.organization_id, "company_id": a.company_id, "bidder_id": a.bidder_id,
            "reviewer_id": a.reviewer_id, "cover_letter_id": a.cover_letter_id, "origin": a.origin,
            "match_snapshot": a.match_snapshot, "discovered_at": iso(a.discovered_at),
            "assigned_at": iso(a.assigned_at), "recruiter_response_at": iso(a.recruiter_response_at),
            "first_interview_at": iso(a.first_interview_at), "outcome": a.outcome, "submission": a.submission,
            "quality_score": a.quality_score, "quality": a.quality, "review_status": a.review_status,
            "rework_count": a.rework_count, "duplicate_attempts": a.duplicate_attempts,
            "draft_stage": a.draft_stage, "phase": (a.draft_stage or "shortlisted") if a.status == "draft" else a.status,
            "canonical_job_key": a.canonical_job_key,
            "requisition_id": a.requisition_id, "employer_domain": a.employer_domain,
            "confirmed_at": iso(a.confirmed_at), "confirmation_evidence": a.confirmation_evidence or [],
            "status_changed_at": iso(a.status_changed_at), "status_effective_at": iso(a.status_effective_at),
            "last_activity_at": iso(a.last_activity_at), "next_action": a.next_action,
            "next_action_due_at": iso(a.next_action_due_at),
            "events": [event_out(e) for e in a.events],
            "interviews": [interview_out(i) for i in a.interviews]}


def event_out(e: ApplicationEvent) -> dict[str, Any]:
    return {"id": e.id, "from": e.from_status, "to": e.to_status, "at": iso(e.at),
            "occurred_at": iso(e.occurred_at or e.at), "note": e.note, "actor_id": e.actor_id, "details": e.details,
            "event_type": e.event_type, "source": e.source, "effect": e.effect, "confidence": e.confidence,
            "evidence": e.evidence or [], "email_message_id": e.email_message_id}


def interview_out(i: Interview) -> dict[str, Any]:
    return {"id": i.id, "scheduled_at": iso(i.scheduled_at), "kind": i.kind, "notes": i.notes, "stage": i.stage,
            "round": i.round, "status": i.status, "timezone": i.timezone, "duration_minutes": i.duration_minutes,
            "location": i.location, "meeting_link": i.meeting_link, "contact": i.contact,
            "history": i.history or [], "application_id": i.application_id}


def alert_out(a: Alert) -> dict[str, Any]:
    return {"id": a.id, "candidate_id": a.candidate_id, "posting_id": a.posting_id, "kind": a.kind,
            "priority_score": a.priority_score, "payload": a.payload, "created_at": iso(a.created_at),
            "read_at": iso(a.read_at)}


def delivery_out(d: NotificationDelivery) -> dict[str, Any]:
    return {"id": d.id, "alert_id": d.alert_id, "channel": d.channel, "status": d.status, "attempts": d.attempts,
            "last_error": d.last_error, "subject": d.subject, "sent_at": iso(d.sent_at),
            "next_attempt_at": iso(d.next_attempt_at), "created_at": iso(d.created_at)}
