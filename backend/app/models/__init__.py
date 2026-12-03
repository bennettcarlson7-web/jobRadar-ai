"""ORM models. Every table lives here so Alembic sees the whole schema."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timeutil import utcnow
from app.db import Base, UTCDateTime

Json = JSON().with_variant(JSON(), "postgresql")


def _now_col(**kw: Any) -> Mapped[datetime]:
    return mapped_column(UTCDateTime(), default=utcnow, nullable=False, **kw)


# --- Identity -----------------------------------------------------------------------------------

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(200))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)  # SUPER_ADMIN: platform-wide administration
    display_name: Mapped[str | None] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = _now_col()


# --- Organizations and roles (team edition) -----------------------------------------------------

ROLES = ("manager", "bidder", "reviewer", "candidate")


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    settings: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)  # policies; see app/team/policy.py
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _now_col()


class OrganizationMembership(Base):
    __tablename__ = "organization_memberships"
    __table_args__ = (UniqueConstraint("organization_id", "user_id", name="uq_org_memberships_org_user"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # manager|bidder|reviewer|candidate
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    daily_target: Mapped[int | None] = mapped_column(Integer)  # bidders: verified applications per day
    preferences: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)  # notification preferences
    invited_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now_col()
    user: Mapped[User] = relationship(foreign_keys=[user_id])


class CandidateBidder(Base):
    """Which bidders may work on which candidate. Bidders see only these candidates."""
    __tablename__ = "candidate_bidder_assignments"
    __table_args__ = (UniqueConstraint("candidate_id", "user_id", name="uq_candidate_bidder"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    assigned_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now_col()


class AuditEvent(Base):
    """Activity history and audit log for sensitive operations. Never stores secrets or document contents."""
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_entity", "entity_type", "entity_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"),
                                                        index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    category: Mapped[str] = mapped_column(String(20))  # auth|member|candidate|assignment|application|review|...
    action: Mapped[str] = mapped_column(String(40))
    entity_type: Mapped[str | None] = mapped_column(String(30))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    at: Mapped[datetime] = _now_col(index=True)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = _now_col()


# --- Employers and sources ----------------------------------------------------------------------

class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    normalized_name: Mapped[str] = mapped_column(String(200), index=True)
    website: Mapped[str | None] = mapped_column(String(500))
    careers_url: Mapped[str | None] = mapped_column(String(500))
    industry: Mapped[str | None] = mapped_column(String(120))
    headquarters: Mapped[str | None] = mapped_column(String(200))
    priority: Mapped[int] = mapped_column(Integer, default=1)  # 0 low .. 3 dream employer
    notes: Mapped[str | None] = mapped_column(Text)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _now_col()
    sources: Mapped[list[JobSource]] = relationship(back_populates="company", cascade="all, delete-orphan")


class JobSource(Base):
    __tablename__ = "job_sources"
    __table_args__ = (UniqueConstraint("kind", "board_token", "feed_url", name="uq_job_sources_identity"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # greenhouse|lever|ashby|rss|manual|demo
    board_token: Mapped[str] = mapped_column(String(200), default="")
    feed_url: Mapped[str] = mapped_column(String(1000), default="")
    region: Mapped[str] = mapped_column(String(10), default="global")  # lever: global|eu
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    poll_minutes: Mapped[int] = mapped_column(Integer, default=15)
    status: Mapped[str] = mapped_column(String(20), default="never_run")  # healthy|degraded|failing|disabled|never_run
    baseline_completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_error: Mapped[str | None] = mapped_column(Text)
    disabled_reason: Mapped[str | None] = mapped_column(Text)  # set when the source was switched off automatically
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    next_poll_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime())  # prevents two workers polling one source
    created_at: Mapped[datetime] = _now_col()
    company: Mapped[Company] = relationship(back_populates="sources")


class CollectionRun(Base):
    __tablename__ = "collection_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("job_sources.id", ondelete="CASCADE"), index=True)
    started_at: Mapped[datetime] = _now_col(index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|success|failed
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    fetched: Mapped[int] = mapped_column(Integer, default=0)
    new_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    closed_count: Mapped[int] = mapped_column(Integer, default=0)
    reposted_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0)
    http_requests: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)


# --- Jobs ---------------------------------------------------------------------------------------

class JobPosting(Base):
    __tablename__ = "job_postings"
    __table_args__ = (
        UniqueConstraint("source_id", "external_id", name="uq_job_postings_source_external"),
        Index("ix_job_postings_company_req", "company_id", "requisition_id"),
        Index("ix_job_postings_status_first_seen", "status", "first_seen_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("job_sources.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(200))
    requisition_id: Mapped[str | None] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(300))
    normalized_title: Mapped[str] = mapped_column(String(300), index=True)
    department: Mapped[str | None] = mapped_column(String(200))
    location_text: Mapped[str] = mapped_column(String(500), default="")
    workplace_type: Mapped[str] = mapped_column(String(20), default="unknown")  # remote|hybrid|onsite|unknown
    employment_type: Mapped[str] = mapped_column(String(30), default="unknown")
    description_html: Mapped[str] = mapped_column(Text, default="")  # sanitized
    description_text: Mapped[str] = mapped_column(Text, default="")
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)  # company + normalized title + description
    apply_url: Mapped[str] = mapped_column(String(1000), default="")
    canonical_url: Mapped[str] = mapped_column(String(1000), default="", index=True)
    salary_min: Mapped[float | None] = mapped_column(Float)
    salary_max: Mapped[float | None] = mapped_column(Float)
    salary_currency: Mapped[str | None] = mapped_column(String(10))
    salary_interval: Mapped[str | None] = mapped_column(String(20))
    salary_text: Mapped[str | None] = mapped_column(String(300))

    # Freshness: each timestamp is stored separately with provenance.
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)
    published_at_source: Mapped[str | None] = mapped_column(String(80))  # e.g. "greenhouse.first_published"
    published_confidence: Mapped[str] = mapped_column(String(10), default="none")  # high|medium|low|none
    last_published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    source_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    first_seen_at: Mapped[datetime] = _now_col(index=True)
    last_seen_at: Mapped[datetime] = _now_col()
    last_verified_at: Mapped[datetime] = _now_col()
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|closed
    discovery_class: Mapped[str] = mapped_column(String(20), index=True)
    update_count: Mapped[int] = mapped_column(Integer, default=0)
    last_updated_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    # Deduplication
    canonical_id: Mapped[int | None] = mapped_column(ForeignKey("job_postings.id", ondelete="SET NULL"), index=True)
    reposted_from_id: Mapped[int | None] = mapped_column(ForeignKey("job_postings.id", ondelete="SET NULL"))
    possible_duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("job_postings.id", ondelete="SET NULL"))
    duplicate_reason: Mapped[str | None] = mapped_column(String(200))
    group_key: Mapped[str] = mapped_column(String(64), index=True)

    analysis_status: Mapped[str] = mapped_column(String(12), default="pending", index=True)  # pending|done|failed
    analyzed_hash: Mapped[str | None] = mapped_column(String(64))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    raw: Mapped[dict[str, Any] | None] = mapped_column(Json)
    created_at: Mapped[datetime] = _now_col()

    company: Mapped[Company] = relationship()
    source: Mapped[JobSource] = relationship()
    requirements: Mapped[JobRequirements | None] = relationship(back_populates="posting", uselist=False,
                                                                 cascade="all, delete-orphan")


class PostingVersion(Base):
    """Freshness evidence: every observed change to a posting, with the timestamps the source reported."""
    __tablename__ = "posting_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    posting_id: Mapped[int] = mapped_column(ForeignKey("job_postings.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("collection_runs.id", ondelete="SET NULL"))
    observed_at: Mapped[datetime] = _now_col()
    change_type: Mapped[str] = mapped_column(String(20))  # created|updated|closed|reopened|republished
    content_hash: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(300))
    changed_fields: Mapped[list[str] | None] = mapped_column(Json)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    source_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    note: Mapped[str | None] = mapped_column(String(300))


class JobRequirements(Base):
    __tablename__ = "job_requirements"
    id: Mapped[int] = mapped_column(primary_key=True)
    posting_id: Mapped[int] = mapped_column(ForeignKey("job_postings.id", ondelete="CASCADE"), unique=True)
    extractor: Mapped[str] = mapped_column(String(20))  # rules|rules+llm
    extractor_version: Mapped[str] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(100))
    content_hash: Mapped[str] = mapped_column(String(64))
    seniority: Mapped[str | None] = mapped_column(String(20))
    role_track: Mapped[str | None] = mapped_column(String(20))  # ic|management (matching/roletrack.py)
    min_years: Mapped[float | None] = mapped_column(Float)
    responsibilities: Mapped[list[str]] = mapped_column(Json, default=list)
    domains: Mapped[list[str]] = mapped_column(Json, default=list)
    remote_scope: Mapped[str] = mapped_column(String(20), default="unknown")  # worldwide|countries|timezones|not_remote|unknown
    allowed_countries: Mapped[list[str]] = mapped_column(Json, default=list)
    allowed_regions: Mapped[list[str]] = mapped_column(Json, default=list)
    timezone_range: Mapped[dict[str, Any] | None] = mapped_column(Json)
    work_auth: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    employment_type: Mapped[str] = mapped_column(String(30), default="unknown")
    compensation: Mapped[dict[str, Any] | None] = mapped_column(Json)
    mandatory_qualifications: Mapped[list[str]] = mapped_column(Json, default=list)
    llm_notes: Mapped[dict[str, Any] | None] = mapped_column(Json)
    extracted_at: Mapped[datetime] = _now_col()
    posting: Mapped[JobPosting] = relationship(back_populates="requirements")
    skills: Mapped[list[JobSkill]] = relationship(cascade="all, delete-orphan", back_populates="requirements")


class JobSkill(Base):
    __tablename__ = "job_skills"
    __table_args__ = (UniqueConstraint("requirements_id", "skill", name="uq_job_skills_req_skill"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    requirements_id: Mapped[int] = mapped_column(ForeignKey("job_requirements.id", ondelete="CASCADE"), index=True)
    skill: Mapped[str] = mapped_column(String(80), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # required|preferred
    evidence: Mapped[str | None] = mapped_column(String(500))
    requirements: Mapped[JobRequirements] = relationship(back_populates="skills")


class Embedding(Base):
    __tablename__ = "embeddings"
    __table_args__ = (UniqueConstraint("content_hash", "model", name="uq_embeddings_hash_model"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(100))
    dim: Mapped[int] = mapped_column(Integer)
    vector: Mapped[list[float]] = mapped_column(Json)
    created_at: Mapped[datetime] = _now_col()


# --- Candidates ---------------------------------------------------------------------------------

class Candidate(Base):
    __tablename__ = "candidates"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(120))  # internal identifier, e.g. "Backend profile"
    full_name: Mapped[str | None] = mapped_column(String(200))  # PII: never sent to AI providers
    contact: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)  # PII: email, phone, links
    headline: Mapped[str | None] = mapped_column(String(300))
    summary: Mapped[str | None] = mapped_column(Text)
    years_experience: Mapped[float | None] = mapped_column(Float)
    current_country: Mapped[str | None] = mapped_column(String(2))
    current_city: Mapped[str | None] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(String(60), default="UTC")
    desired_roles: Mapped[list[str]] = mapped_column(Json, default=list)
    target_seniority: Mapped[list[str]] = mapped_column(Json, default=list)
    industries: Mapped[list[str]] = mapped_column(Json, default=list)
    preferred_countries: Mapped[list[str]] = mapped_column(Json, default=list)
    work_arrangements: Mapped[list[str]] = mapped_column(Json, default=list)  # remote|hybrid|onsite
    role_tracks: Mapped[list[str]] = mapped_column(Json, default=lambda: ["ic"],
                                                   server_default='["ic"]')  # ic|management
    employment_types: Mapped[list[str]] = mapped_column(Json, default=list)
    work_authorizations: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list)  # [{country, status}]
    salary_min: Mapped[float | None] = mapped_column(Float)
    salary_currency: Mapped[str | None] = mapped_column(String(10))
    required_technologies: Mapped[list[str]] = mapped_column(Json, default=list)
    excluded_technologies: Mapped[list[str]] = mapped_column(Json, default=list)
    excluded_companies: Mapped[list[str]] = mapped_column(Json, default=list)
    alert_min_priority: Mapped[float] = mapped_column(Float, default=85.0)
    digest_min_priority: Mapped[float] = mapped_column(Float, default=70.0)
    channels: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)  # {email, telegram_chat_id, slack: bool}
    # Team edition: ownership, authorization and consent.
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"),
                                                        index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)  # login
    internal_ref: Mapped[str | None] = mapped_column(String(40))  # e.g. "CAND-0007"
    # pending: not yet authorized, never matched or worked on; authorized; revoked: consent withdrawn.
    authorization_status: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending")
    consent_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    consent_note: Mapped[str | None] = mapped_column(Text)
    consent_revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    daily_target: Mapped[int | None] = mapped_column(Integer)
    education: Mapped[list[str]] = mapped_column(Json, default=list, server_default="[]")
    certifications: Mapped[list[str]] = mapped_column(Json, default=list, server_default="[]")
    preferred_companies: Mapped[list[str]] = mapped_column(Json, default=list, server_default="[]")
    preferred_technologies: Mapped[list[str]] = mapped_column(Json, default=list, server_default="[]")
    desired_regions: Mapped[list[str]] = mapped_column(Json, default=list, server_default="[]")
    working_hours: Mapped[dict[str, Any] | None] = mapped_column(Json)  # {start: "09:00", end: "17:00"}
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _now_col()
    updated_at: Mapped[datetime] = _now_col(onupdate=utcnow)
    skills: Mapped[list[CandidateSkill]] = relationship(cascade="all, delete-orphan", order_by="CandidateSkill.id")
    experiences: Mapped[list[CandidateExperience]] = relationship(
        cascade="all, delete-orphan", order_by="CandidateExperience.sort_order")


class CandidateSkill(Base):
    __tablename__ = "candidate_skills"
    __table_args__ = (UniqueConstraint("candidate_id", "skill", name="uq_candidate_skills_candidate_skill"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    skill: Mapped[str] = mapped_column(String(80))
    years: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[str | None] = mapped_column(Text)  # where the skill is shown (resume line, project)
    source: Mapped[str] = mapped_column(String(60), default="manual")  # manual|resume:<id>
    approved: Mapped[bool] = mapped_column(Boolean, default=False)


class CandidateExperience(Base):
    __tablename__ = "candidate_experiences"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    company: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(200))
    start_date: Mapped[str | None] = mapped_column(String(10))  # YYYY-MM
    end_date: Mapped[str | None] = mapped_column(String(10))  # YYYY-MM or None when current
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    location: Mapped[str | None] = mapped_column(String(200))
    industry: Mapped[str | None] = mapped_column(String(120))
    bullets: Mapped[list[str]] = mapped_column(Json, default=list)
    technologies: Mapped[list[str]] = mapped_column(Json, default=list)
    source: Mapped[str] = mapped_column(String(60), default="manual")
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class ResumeDocument(Base):
    """An original uploaded file, preserved byte-for-byte."""
    __tablename__ = "resume_documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(10))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_path: Mapped[str] = mapped_column(String(500))
    extracted_text: Mapped[str] = mapped_column(Text, default="")
    extraction: Mapped[dict[str, Any] | None] = mapped_column(Json)  # draft profile awaiting review
    review_status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|applied|discarded
    uploaded_at: Mapped[datetime] = _now_col()


class ResumeVersion(Base):
    """A master resume: a curated selection of approved facts for one role family."""
    __tablename__ = "resume_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(40))  # backend|ai|platform|fullstack|domain|general
    summary: Mapped[str] = mapped_column(Text, default="")
    skills: Mapped[list[str]] = mapped_column(Json, default=list)
    experience_ids: Mapped[list[int]] = mapped_column(Json, default=list)
    education: Mapped[list[str]] = mapped_column(Json, default=list)
    certifications: Mapped[list[str]] = mapped_column(Json, default=list)
    source_document_id: Mapped[int | None] = mapped_column(ForeignKey("resume_documents.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now_col()


# --- Matching -----------------------------------------------------------------------------------

class JobMatch(Base):
    __tablename__ = "job_matches"
    __table_args__ = (
        UniqueConstraint("candidate_id", "posting_id", name="uq_job_matches_candidate_posting"),
        Index("ix_job_matches_candidate_priority", "candidate_id", "priority_score"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    posting_id: Mapped[int] = mapped_column(ForeignKey("job_postings.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(20))  # metadata_filtered|rules_filtered|scored|llm_reviewed
    eligibility: Mapped[str] = mapped_column(String(20))  # eligible|ineligible|needs_review
    eligibility_checks: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list)
    fit_score: Mapped[float | None] = mapped_column(Float)
    components: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    matching_skills: Mapped[list[str]] = mapped_column(Json, default=list)
    related_skills: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list)
    missing_required: Mapped[list[str]] = mapped_column(Json, default=list)
    missing_preferred: Mapped[list[str]] = mapped_column(Json, default=list)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list)
    gaps: Mapped[list[str]] = mapped_column(Json, default=list)
    explanation: Mapped[str] = mapped_column(Text, default="")
    recommended_action: Mapped[str] = mapped_column(String(200), default="")
    embedding_similarity: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float | None] = mapped_column(Float)  # 0-1: how much evidence supports fit_score
    confidence_label: Mapped[str | None] = mapped_column(String(10))  # high|medium|low
    priority_score: Mapped[float | None] = mapped_column(Float)
    priority_label: Mapped[str] = mapped_column(String(30), default="low")
    priority_factors: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    llm_assessment: Mapped[dict[str, Any] | None] = mapped_column(Json)
    scoring_version: Mapped[str] = mapped_column(String(20))
    inputs_hash: Mapped[str] = mapped_column(String(64))
    bookmarked: Mapped[bool] = mapped_column(Boolean, default=False)
    dismissed: Mapped[bool] = mapped_column(Boolean, default=False)
    referral_available: Mapped[bool] = mapped_column(Boolean, default=False)
    computed_at: Mapped[datetime] = _now_col()
    posting: Mapped[JobPosting] = relationship()


class SavedSearch(Base):
    __tablename__ = "saved_searches"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    filters: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    created_at: Mapped[datetime] = _now_col()


# --- Applications -------------------------------------------------------------------------------

# Overall application status (the 14-state tracking model). Interview rounds and scheduling are tracked
# separately in `interviews`; preparation detail while DRAFT lives in `applications.draft_stage`.
APPLICATION_STATUSES = [
    "draft", "ready_to_apply", "submitted", "confirmed", "recruiter_response", "screening_requested",
    "interview_scheduled", "technical_assessment", "technical_interview", "final_interview", "offer_received",
    "rejected", "withdrawn", "closed",
]
DRAFT_STAGES = ("shortlisted", "preparing", "awaiting_review")

# One active assignment per candidate-job pair: enforced by a partial unique index.
ACTIVE_ASSIGNMENT_STATUSES = ("unassigned", "assigned", "claimed", "in_progress", "awaiting_review",
                              "ready_to_apply")
ASSIGNMENT_STATUSES = (*ACTIVE_ASSIGNMENT_STATUSES, "completed", "released", "expired")
_ACTIVE_SQL = "status IN ({})".format(", ".join(f"'{s}'" for s in ACTIVE_ASSIGNMENT_STATUSES))


class JobAssignment(Base):
    """A candidate-job opportunity in the team's work pool, and who is working on it."""
    __tablename__ = "job_assignments"
    __table_args__ = (
        Index("uq_job_assignments_active", "candidate_id", "posting_id", unique=True,
              sqlite_where=text(_ACTIVE_SQL), postgresql_where=text(_ACTIVE_SQL)),
        Index("ix_job_assignments_org_status", "organization_id", "status"),
        Index("ix_job_assignments_bidder_status", "bidder_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    posting_id: Mapped[int] = mapped_column(ForeignKey("job_postings.id", ondelete="CASCADE"), index=True)
    match_id: Mapped[int | None] = mapped_column(ForeignKey("job_matches.id", ondelete="SET NULL"))
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"))
    bidder_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="unassigned")
    mode: Mapped[str] = mapped_column(String(10), default="pool")  # pool|manual|auto|claim
    priority_score: Mapped[float | None] = mapped_column(Float)
    fit_score: Mapped[float | None] = mapped_column(Float)
    assigned_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    assigned_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    claimed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    claim_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    released_reason: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = _now_col()
    updated_at: Mapped[datetime] = _now_col()
    posting: Mapped[JobPosting] = relationship()


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (UniqueConstraint("candidate_id", "posting_id", name="uq_applications_candidate_posting"),
                      # One application per candidate and canonical vacancy (reposts/duplicates share the key).
                      UniqueConstraint("candidate_id", "canonical_job_key", name="uq_applications_candidate_job"),
                      Index("ix_applications_org_status", "organization_id", "status"),
                      Index("ix_applications_candidate_status", "candidate_id", "status"),
                      Index("ix_applications_bidder_status", "bidder_id", "status"),
                      Index("ix_applications_requisition", "requisition_id"),
                      Index("ix_applications_last_activity", "organization_id", "last_activity_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    posting_id: Mapped[int | None] = mapped_column(ForeignKey("job_postings.id", ondelete="SET NULL"))
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"))
    bidder_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    cover_letter_id: Mapped[int | None] = mapped_column(ForeignKey("application_materials.id", ondelete="SET NULL"))
    origin: Mapped[str] = mapped_column(String(12), default="jobradar", server_default="jobradar")  # |external
    match_snapshot: Mapped[dict[str, Any] | None] = mapped_column(Json)
    discovered_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    assigned_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    recruiter_response_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    first_interview_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    outcome: Mapped[str | None] = mapped_column(String(30))
    # Explicit confirmation that the application was really submitted: {method, reference, note, by, at}.
    submission: Mapped[dict[str, Any] | None] = mapped_column(Json)
    quality_score: Mapped[float | None] = mapped_column(Float)
    quality: Mapped[dict[str, Any] | None] = mapped_column(Json)  # explainable breakdown
    review_status: Mapped[str | None] = mapped_column(String(20))  # required|approved|changes_requested
    rework_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    duplicate_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    company_name: Mapped[str] = mapped_column(String(200))
    job_title: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)
    draft_stage: Mapped[str | None] = mapped_column(String(20))  # shortlisted|preparing|awaiting_review
    # posting:<canonical posting id> for JobRadar vacancies, ext:<hash of employer+title> for outside ones.
    canonical_job_key: Mapped[str | None] = mapped_column(String(200))
    requisition_id: Mapped[str | None] = mapped_column(String(200))  # employer's requisition / application ref
    employer_domain: Mapped[str | None] = mapped_column(String(200))  # e.g. acme.com, used to match email
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Evidence the employer received it: [{kind: email|reference|screenshot_note, ref, at, by}]
    confirmation_evidence: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list, server_default="[]")
    status_changed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # when we recorded the change
    status_effective_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # when it happened
    last_activity_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    next_action: Mapped[str | None] = mapped_column(String(300))
    next_action_due_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    resume_version_id: Mapped[int | None] = mapped_column(ForeignKey("resume_versions.id", ondelete="SET NULL"))
    material_id: Mapped[int | None] = mapped_column(ForeignKey("application_materials.id", ondelete="SET NULL"))
    application_url: Mapped[str | None] = mapped_column(String(1000))
    job_published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    applied_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    follow_up_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    recruiter: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    referral_source: Mapped[str | None] = mapped_column(String(200))
    source_kind: Mapped[str | None] = mapped_column(String(30))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now_col()
    updated_at: Mapped[datetime] = _now_col()
    events: Mapped[list[ApplicationEvent]] = relationship(cascade="all, delete-orphan",
                                                           order_by="(ApplicationEvent.occurred_at, ApplicationEvent.id)")
    interviews: Mapped[list[Interview]] = relationship(cascade="all, delete-orphan",
                                                       order_by="Interview.scheduled_at")


class ApplicationEvent(Base):
    """One entry in an application's timeline: a status change, an observed email event, an interview or
    assessment update, a note or a correction. `idempotency_key` makes retries and duplicate deliveries safe."""
    __tablename__ = "application_events"
    __table_args__ = (Index("ix_application_events_app_occurred", "application_id", "occurred_at"),
                      Index("ix_application_events_org_id", "organization_id", "id"),
                      Index("ix_application_events_candidate", "candidate_id", "occurred_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"))
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str] = mapped_column(String(30))
    at: Mapped[datetime] = _now_col()  # when JobRadar recorded it
    occurred_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # when it happened (email date, etc.)
    event_type: Mapped[str] = mapped_column(String(40), default="status_change", server_default="status_change")
    source: Mapped[str] = mapped_column(String(20), default="manual", server_default="manual")  # manual|email|system|correction|import
    effect: Mapped[str] = mapped_column(String(20), default="applied", server_default="applied")  # applied|recorded|superseded
    confidence: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[list[dict[str, Any]] | None] = mapped_column(Json)
    email_message_id: Mapped[int | None] = mapped_column(ForeignKey("email_messages.id", ondelete="SET NULL"))
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    note: Mapped[str | None] = mapped_column(String(500))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    details: Mapped[dict[str, Any] | None] = mapped_column(Json)


class ApplicationStatusHistory(Base):
    """Every change of an application's overall status (the status column's audit trail)."""
    __tablename__ = "application_status_history"
    __table_args__ = (Index("ix_status_history_app", "application_id", "changed_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"))
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str] = mapped_column(String(30))
    changed_at: Mapped[datetime] = _now_col()
    effective_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    event_id: Mapped[int | None] = mapped_column(ForeignKey("application_events.id", ondelete="SET NULL"))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(20), default="manual")
    reason: Mapped[str | None] = mapped_column(String(500))
    is_correction: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class ApplicationReview(Base):
    """A quality review: approval, a request for corrections, or a manager override, with its reasons."""
    __tablename__ = "application_reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(20))  # pre_submission|post_submission|sample|override
    decision: Mapped[str] = mapped_column(String(20))  # approved|changes_requested|override
    scores: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)  # per quality dimension, 0-100
    score: Mapped[float | None] = mapped_column(Float)
    reasons: Mapped[list[str]] = mapped_column(Json, default=list)  # why the review was required
    comments: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list)
    created_at: Mapped[datetime] = _now_col()


class Interview(Base):
    """An interview round. Its scheduling lifecycle is separate from the application's overall status."""
    __tablename__ = "interviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)  # None: time not agreed yet
    kind: Mapped[str] = mapped_column(String(60), default="interview")
    stage: Mapped[str] = mapped_column(String(20), default="other", server_default="other")  # screening|technical|final|other
    round: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(20), default="scheduled", server_default="scheduled")  # requested|scheduled|rescheduled|completed|cancelled
    timezone: Mapped[str | None] = mapped_column(String(60))
    duration_minutes: Mapped[int | None] = mapped_column(Integer)
    location: Mapped[str | None] = mapped_column(String(500))
    meeting_link: Mapped[str | None] = mapped_column(String(1000))
    contact: Mapped[dict[str, Any] | None] = mapped_column(Json)
    history: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list, server_default="[]")
    source_event_id: Mapped[int | None] = mapped_column(ForeignKey("application_events.id", ondelete="SET NULL"))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), default=utcnow)


class Assessment(Base):
    """A take-home or online assessment the employer requested."""
    __tablename__ = "assessments"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(60), default="assessment")
    platform: Mapped[str | None] = mapped_column(String(100))
    link: Mapped[str | None] = mapped_column(String(1000))
    received_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    deadline_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|submitted|completed|expired|cancelled
    source_event_id: Mapped[int | None] = mapped_column(ForeignKey("application_events.id", ondelete="SET NULL"))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now_col()
    updated_at: Mapped[datetime] = _now_col()


class ApplicationMaterial(Base):
    __tablename__ = "application_materials"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    posting_id: Mapped[int | None] = mapped_column(ForeignKey("job_postings.id", ondelete="SET NULL"), index=True)
    resume_version_id: Mapped[int | None] = mapped_column(ForeignKey("resume_versions.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(30))  # tailored_resume|cover_letter|screening_answers
    original: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    content: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    verification: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    flagged_gaps: Mapped[list[str]] = mapped_column(Json, default=list)
    generator: Mapped[str] = mapped_column(String(20), default="rules")
    model: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft|approved|rejected
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    application_id: Mapped[int | None] = mapped_column(
        ForeignKey("applications.id", ondelete="SET NULL", use_alter=True, name="fk_application_materials_application"),
        index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("application_materials.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now_col()


# --- Notifications ------------------------------------------------------------------------------

class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    posting_id: Mapped[int] = mapped_column(ForeignKey("job_postings.id", ondelete="CASCADE"))
    match_id: Mapped[int | None] = mapped_column(ForeignKey("job_matches.id", ondelete="SET NULL"))
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(12))  # immediate|digest
    priority_score: Mapped[float] = mapped_column(Float)
    payload: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    digest_delivery_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _now_col(index=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class NotificationDelivery(Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (UniqueConstraint("delivery_key", name="uq_notification_deliveries_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    # A delivery goes either to a candidate's channels (job alerts) or to a team member (role notifications).
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    notification_id: Mapped[int | None] = mapped_column(ForeignKey("notifications.id", ondelete="CASCADE"))
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"), index=True)
    delivery_key: Mapped[str] = mapped_column(String(200))  # alert:<id>:<channel> or digest:<cand>:<window>:<channel>
    channel: Mapped[str] = mapped_column(String(20))  # email|telegram|slack
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)  # pending|sending|sent|failed|skipped
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_error: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = _now_col()


class Notification(Base):
    """In-app notification for a team member. `dedupe_key` makes creation idempotent; external deliveries are
    queued in notification_deliveries in the same transaction (transactional outbox)."""
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_unread", "user_id", "read_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str | None] = mapped_column(String(300))
    entity_type: Mapped[str | None] = mapped_column(String(30))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    created_at: Mapped[datetime] = _now_col(index=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


# --- AI usage -----------------------------------------------------------------------------------

class AIUsage(Base):
    __tablename__ = "ai_usage"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = _now_col(index=True)
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(100))
    purpose: Mapped[str] = mapped_column(String(40))
    prompt_version: Mapped[str] = mapped_column(String(20))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    cached: Mapped[bool] = mapped_column(Boolean, default=False)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(String(500))


class AICache(Base):
    __tablename__ = "ai_cache"
    id: Mapped[int] = mapped_column(primary_key=True)
    cache_key: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(20))
    response: Mapped[dict[str, Any]] = mapped_column(Json)
    created_at: Mapped[datetime] = _now_col()


# --- System -------------------------------------------------------------------------------------

class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[Any] = mapped_column(Json)


class FeedEvent(Base):
    """Cross-process event log consumed by the Server-Sent Events stream."""
    __tablename__ = "feed_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = _now_col(index=True)
    type: Mapped[str] = mapped_column(String(40))
    owner_id: Mapped[int | None] = mapped_column(Integer, index=True)
    organization_id: Mapped[int | None] = mapped_column(Integer, index=True)  # None = visible to everyone
    payload: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)


# --- Application tracking: mailboxes, email events, review queue, tasks -----------------------------

class CandidateEmailConnection(Base):
    """A mailbox the candidate connected through OAuth. Tokens are encrypted at rest (app/core/crypto.py);
    passwords are never requested or stored. Revoking deletes the tokens and stops all syncing."""
    __tablename__ = "candidate_email_connections"
    __table_args__ = (UniqueConstraint("candidate_id", "provider", name="uq_email_connections_candidate_provider"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(12))  # gmail|outlook
    email_address: Mapped[str] = mapped_column(String(320))
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|needs_reauth|error|revoked
    scopes: Mapped[list[str]] = mapped_column(Json, default=list)
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    token_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    consented_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    consented_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    revoked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    subscription_id: Mapped[str | None] = mapped_column(String(300))
    subscription_secret_hash: Mapped[str | None] = mapped_column(String(64))  # Graph clientState, hashed
    subscription_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_sync_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_error: Mapped[str | None] = mapped_column(String(500))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    messages_synced: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _now_col()
    updated_at: Mapped[datetime] = _now_col()


class EmailSyncCheckpoint(Base):
    """Where incremental sync resumes: Gmail historyId or a Microsoft Graph deltaLink."""
    __tablename__ = "email_sync_checkpoints"
    id: Mapped[int] = mapped_column(primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("candidate_email_connections.id", ondelete="CASCADE"),
                                               unique=True)
    cursor: Mapped[str | None] = mapped_column(Text)
    initial_sync: Mapped[str] = mapped_column(String(12), default="pending")  # pending|running|done
    backfill_page_token: Mapped[str | None] = mapped_column(Text)
    backfill_since: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_full_sync_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_incremental_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = _now_col()


class EmailMessage(Base):
    """A recruitment-related message observed in a candidate's mailbox (or pasted in manually).

    Only messages that pass the relevance filter keep their subject and a bounded body excerpt; unrelated
    messages keep only their provider id (for de-duplication) and no content. Excerpts are purged after the
    organization's retention period."""
    __tablename__ = "email_messages"
    __table_args__ = (
        UniqueConstraint("candidate_id", "provider", "provider_message_id", name="uq_email_messages_provider_id"),
        Index("ix_email_messages_candidate_thread", "candidate_id", "thread_id"),
        Index("ix_email_messages_candidate_received", "candidate_id", "received_at"),
        Index("ix_email_messages_internet_id", "internet_message_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"))
    connection_id: Mapped[int | None] = mapped_column(ForeignKey("candidate_email_connections.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(String(12))  # gmail|outlook|manual
    provider_message_id: Mapped[str] = mapped_column(String(300))
    thread_id: Mapped[str | None] = mapped_column(String(300))
    internet_message_id: Mapped[str | None] = mapped_column(String(500))
    in_reply_to: Mapped[str | None] = mapped_column(String(500))
    from_address: Mapped[str | None] = mapped_column(String(320))
    from_name: Mapped[str | None] = mapped_column(String(200))
    from_domain: Mapped[str | None] = mapped_column(String(200))
    subject: Mapped[str | None] = mapped_column(String(500))
    snippet: Mapped[str | None] = mapped_column(String(500))
    body_excerpt: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    relevance: Mapped[str] = mapped_column(String(12), default="unknown")  # relevant|unrelated|unknown
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)  # new|matched|pending_review|ignored|failed
    event_type: Mapped[str | None] = mapped_column(String(40))
    confidence: Mapped[float | None] = mapped_column(Float)
    classifier: Mapped[str | None] = mapped_column(String(20))  # rules|ai
    classification: Mapped[dict[str, Any] | None] = mapped_column(Json)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), index=True)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    added_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    purged_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = _now_col()


class EventQueueItem(Base):
    """Durable inbound work queue: provider notifications, sync requests, messages to process, manual events.
    `idempotency_key` drops repeated webhooks; claims use compare-and-set so concurrent workers never double
    process an item."""
    __tablename__ = "event_queue"
    __table_args__ = (Index("ix_event_queue_due", "status", "available_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(Integer)
    candidate_id: Mapped[int | None] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(30))  # provider_notification|sync_mailbox|process_message
    idempotency_key: Mapped[str] = mapped_column(String(250), unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|processing|done|failed|dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = _now_col()
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_error: Mapped[str | None] = mapped_column(String(500))
    result: Mapped[dict[str, Any] | None] = mapped_column(Json)
    created_at: Mapped[datetime] = _now_col()
    processed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class ApplicationEventMatch(Base):
    """How an email event was (or could be) associated with an application, with the signals used."""
    __tablename__ = "application_event_matches"
    __table_args__ = (UniqueConstraint("email_message_id", "application_id", name="uq_event_matches_message_app"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    email_message_id: Mapped[int] = mapped_column(ForeignKey("email_messages.id", ondelete="CASCADE"), index=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"))
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(30))  # thread|reference|domain|title|fuzzy|manual
    score: Mapped[float] = mapped_column(Float)
    signals: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    decision: Mapped[str] = mapped_column(String(16))  # auto_linked|candidate|confirmed|rejected
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = _now_col()


class EventReviewItem(Base):
    """An email event JobRadar would not apply on its own: unmatched, ambiguous, low confidence, a possible
    external application, or a status change that conflicts with the timeline. A person decides."""
    __tablename__ = "event_review_queue"
    __table_args__ = (Index("ix_event_review_org_status", "organization_id", "status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    email_message_id: Mapped[int | None] = mapped_column(ForeignKey("email_messages.id", ondelete="CASCADE"))
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(24))  # unmatched|ambiguous|low_confidence|external_confirmation|conflict
    reason: Mapped[str] = mapped_column(String(500), default="")
    proposal: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)  # event_type, status, candidates...
    status: Mapped[str] = mapped_column(String(12), default="open")  # open|resolved|dismissed
    resolution: Mapped[str | None] = mapped_column(String(40))
    resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    created_at: Mapped[datetime] = _now_col()


class FollowUpTask(Base):
    """Action center item. Suggested drafts are never sent by JobRadar; a person sends them."""
    __tablename__ = "follow_up_tasks"
    __table_args__ = (Index("ix_follow_up_tasks_org_status_due", "organization_id", "status", "due_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(300))
    details: Mapped[str] = mapped_column(Text, default="")
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    priority: Mapped[str] = mapped_column(String(8), default="normal")  # high|normal|low
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|done|dismissed
    source_type: Mapped[str | None] = mapped_column(String(30))
    source_id: Mapped[int | None] = mapped_column(Integer)
    draft: Mapped[dict[str, Any] | None] = mapped_column(Json)  # {subject, body, grounded_on: [...]}
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    created_at: Mapped[datetime] = _now_col()
    updated_at: Mapped[datetime] = _now_col()
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    completed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


# --- Match invalidation ------------------------------------------------------------------------
# Approved profile facts live in candidate_skills / candidate_experiences. Any change there marks the candidate
# as updated, and the maintenance job re-scores candidates whose facts changed after their last match.

from sqlalchemy import event as _event  # noqa: E402
from sqlalchemy.orm import Session as _Session  # noqa: E402


@_event.listens_for(_Session, "before_flush")
def _touch_candidates_on_fact_change(session: _Session, _ctx: Any, _instances: Any) -> None:
    changed: set[int] = set()
    for obj in (*session.new, *session.dirty, *session.deleted):
        if isinstance(obj, (CandidateSkill, CandidateExperience)) and obj.candidate_id:
            changed.add(obj.candidate_id)
    for cid in changed:
        c = session.get(Candidate, cid)
        if c is not None and c not in session.deleted:
            c.updated_at = utcnow()
