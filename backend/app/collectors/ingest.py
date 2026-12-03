"""Idempotent ingestion: freshness classification, change tracking, closures and deduplication.

Discovery classes (set once, when a posting is first seen; never changed by later updates):
  baseline         present in the first successful scan of a source -- existed before we watched it
  new_confirmed    publication time known and after our previous successful scan (minus a grace period)
  new_unconfirmed  first seen after the baseline but the source gives no publication time
  discovered_late  first seen now, but the source says it was published before our previous scan
  reposted         matches a closed (or vanished) posting of the same employer -- not genuinely new
  manual           imported by hand

Updates (content changes) are recorded as posting versions and never make a posting "new".
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.adapters.base import NormalizedJob, canonicalize_url
from app.core.events import emit
from app.core.security import sha256_hex
from app.core.text import normalize_title, normalize_ws
from app.core.timeutil import utcnow
from app.matching.embeddings import cosine, hashing_embedder
from app.models import CollectionRun, Company, JobPosting, JobSource, PostingVersion

logger = logging.getLogger("jobradar.ingest")

FRESH_GRACE = timedelta(minutes=15)
FUTURE_TOLERANCE = timedelta(minutes=10)
SEMANTIC_DUPLICATE_THRESHOLD = 0.92
TRACKED_FIELDS = ("title", "location_text", "workplace_type", "employment_type", "description_text",
                  "salary_min", "salary_max", "salary_currency", "apply_url", "department")
NEW_CLASSES = ("new_confirmed", "new_unconfirmed")


@dataclass
class IngestStats:
    fetched: int = 0
    new: int = 0
    updated: int = 0
    closed: int = 0
    reposted: int = 0
    duplicates: int = 0
    new_posting_ids: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def content_hash(job: NormalizedJob) -> str:
    return sha256_hex("\x1f".join([
        normalize_ws(job.title), normalize_ws(job.location_text), job.workplace_type, job.employment_type,
        normalize_ws(job.description_text), str(job.salary_min), str(job.salary_max), job.salary_currency or "",
    ]))


def fingerprint(company_id: int, job: NormalizedJob) -> str:
    return sha256_hex(f"{company_id}\x1f{normalize_title(job.title)}\x1f{normalize_ws(job.description_text).lower()}")


def classify_new(job: NormalizedJob, *, is_baseline: bool, previous_scan: datetime | None,
                 now: datetime) -> tuple[str, str]:
    """Return (discovery_class, published_confidence) for a posting seen for the first time."""
    confidence = job.published_confidence
    published = job.published_at
    if published and published > now + FUTURE_TOLERANCE:
        confidence = "low"  # implausible future timestamp; keep it but do not trust it
        published = None
    if is_baseline:
        return "baseline", confidence
    if published is None or confidence in ("none", "low"):
        return "new_unconfirmed", confidence
    if previous_scan is None or published >= previous_scan - FRESH_GRACE:
        return "new_confirmed", confidence
    if confidence == "medium":
        # A medium-confidence time is a creation time (Lever's createdAt), not a publication time: a job can be
        # created as a draft long before it goes live. It just appeared, so it is new, but unconfirmed.
        return "new_unconfirmed", confidence
    return "discovered_late", confidence


def _apply_fields(p: JobPosting, job: NormalizedJob) -> None:
    p.title = job.title[:300]
    p.normalized_title = normalize_title(job.title)[:300]
    p.department = (job.department or None) and job.department[:200]
    p.location_text = job.location_text[:500]
    p.workplace_type = job.workplace_type
    p.employment_type = job.employment_type
    p.description_html = job.description_html
    p.description_text = job.description_text
    p.apply_url = job.apply_url[:1000]
    p.canonical_url = canonicalize_url(job.apply_url)[:1000]
    p.requisition_id = job.requisition_id
    p.salary_min, p.salary_max = job.salary_min, job.salary_max
    p.salary_currency, p.salary_interval = job.salary_currency, job.salary_interval
    p.salary_text = (job.salary_text or None) and job.salary_text[:300]
    p.raw = job.raw


def _find_prior(session: Session, company_id: int, job: NormalizedJob, fp: str, canon: str,
                exclude_source_external: tuple[int, str]) -> tuple[JobPosting | None, str]:
    """Find an earlier posting of the same employer that this one duplicates or reposts."""
    conds = [JobPosting.fingerprint == fp]
    if canon:
        conds.append(JobPosting.canonical_url == canon)
    if job.requisition_id:
        conds.append(JobPosting.requisition_id == job.requisition_id)
    candidates = session.scalars(
        select(JobPosting).where(JobPosting.company_id == company_id, or_(*conds)).order_by(JobPosting.id)
    ).all()
    for c in candidates:
        if (c.source_id, c.external_id) == exclude_source_external:
            continue
        # Distinct requisition IDs are distinct vacancies, however similar the text.
        if job.requisition_id and c.requisition_id and job.requisition_id != c.requisition_id:
            continue
        if canon and c.canonical_url == canon:
            return c, "same application URL"
        if job.requisition_id and c.requisition_id == job.requisition_id:
            # Same requisition at several locations is one vacancy listed several times.
            if c.status == "open" and c.source_id == exclude_source_external[0] and \
                    normalize_ws(c.location_text) != normalize_ws(job.location_text):
                continue
            return c, "same requisition ID"
        if c.fingerprint == fp:
            return c, "same company, title and description"
    return None, ""


def _semantic_duplicate(session: Session, company_id: int, title_norm: str, text: str,
                        exclude_ids: set[int]) -> JobPosting | None:
    peers = session.scalars(select(JobPosting).where(
        JobPosting.company_id == company_id, JobPosting.normalized_title == title_norm,
        JobPosting.status == "open", JobPosting.canonical_id.is_(None))).all()
    peers = [p for p in peers if p.id not in exclude_ids]
    if not peers:
        return None
    emb = hashing_embedder()
    target = emb.embed([text])[0]
    for peer in peers:
        if cosine(target, emb.embed([peer.description_text])[0]) >= SEMANTIC_DUPLICATE_THRESHOLD:
            return peer
    return None


def ingest_jobs(session: Session, source: JobSource, jobs: list[NormalizedJob], run: CollectionRun,
                *, now: datetime | None = None, is_demo: bool = False) -> IngestStats:
    """Apply one complete fetch of a source. Must be called only with a full, successful result."""
    now = now or utcnow()
    stats = IngestStats(fetched=len(jobs))
    is_baseline = source.baseline_completed_at is None
    previous_scan = source.last_success_at
    company = session.get(Company, source.company_id)
    assert company is not None

    existing = {p.external_id: p for p in session.scalars(
        select(JobPosting).where(JobPosting.source_id == source.id))}
    seen: set[str] = set()

    for job in jobs:
        if not job.external_id or not job.title or job.external_id in seen:
            continue
        seen.add(job.external_id)
        chash = content_hash(job)
        posting = existing.get(job.external_id)

        if posting is not None:
            posting.last_seen_at = now
            posting.last_verified_at = now
            if posting.status == "closed":
                posting.status = "open"
                posting.closed_at = None
                session.add(PostingVersion(posting_id=posting.id, run_id=run.id, observed_at=now,
                                           change_type="reopened", content_hash=chash, title=job.title[:300],
                                           note="Listed again under the same source ID"))
            if job.source_updated_at:
                posting.source_updated_at = job.source_updated_at
            if job.published_at and posting.published_at and job.published_at > posting.published_at + FRESH_GRACE:
                # The source reports a later publication date for the same ID: a republish, not a new job.
                posting.last_published_at = job.published_at
                session.add(PostingVersion(posting_id=posting.id, run_id=run.id, observed_at=now,
                                           change_type="republished", content_hash=chash, title=job.title[:300],
                                           published_at=job.published_at,
                                           note=f"Publication date moved from {posting.published_at.isoformat()}"))
            if chash != posting.content_hash:
                before = {f: getattr(posting, f) for f in TRACKED_FIELDS}
                _apply_fields(posting, job)
                changed = [f for f in TRACKED_FIELDS if getattr(posting, f) != before[f]]
                posting.content_hash = chash
                posting.fingerprint = fingerprint(company.id, job)
                posting.update_count += 1
                posting.last_updated_seen_at = now
                posting.analysis_status = "pending"
                session.add(PostingVersion(posting_id=posting.id, run_id=run.id, observed_at=now,
                                           change_type="updated", content_hash=chash, title=job.title[:300],
                                           changed_fields=changed, source_updated_at=job.source_updated_at,
                                           published_at=job.published_at))
                stats.updated += 1
            continue

        # First sighting of this source ID.
        fp = fingerprint(company.id, job)
        canon = canonicalize_url(job.apply_url)
        prior, reason = _find_prior(session, company.id, job, fp, canon, (source.id, job.external_id))
        discovery, confidence = classify_new(job, is_baseline=is_baseline, previous_scan=previous_scan, now=now)

        posting = JobPosting(
            source_id=source.id, company_id=company.id, external_id=job.external_id[:200],
            content_hash=chash, fingerprint=fp, first_seen_at=now, last_seen_at=now, last_verified_at=now,
            published_at=job.published_at if confidence not in ("low",) else None,
            published_at_source=job.published_at_source, published_confidence=confidence,
            last_published_at=job.published_at if confidence not in ("low",) else None,
            source_updated_at=job.source_updated_at, status="open", discovery_class=discovery,
            group_key=uuid.uuid4().hex, is_demo=is_demo or company.is_demo,
        )
        _apply_fields(posting, job)

        if prior is not None:
            prior_vanished = prior.status == "closed" or (
                prior.source_id == source.id and prior.external_id not in {j.external_id for j in jobs})
            posting.group_key = prior.group_key
            if prior_vanished and not is_baseline:
                posting.discovery_class = "reposted"
                posting.reposted_from_id = prior.id
                posting.duplicate_reason = f"Repost: {reason}"
                stats.reposted += 1
            else:
                posting.canonical_id = prior.canonical_id or prior.id
                posting.duplicate_reason = f"Duplicate: {reason}"
                stats.duplicates += 1
        else:
            if job.requisition_id:
                # The same requisition listed at several locations: separate postings, one alert group.
                sibling = session.scalar(select(JobPosting.group_key).where(
                    JobPosting.company_id == company.id, JobPosting.source_id == source.id,
                    JobPosting.requisition_id == job.requisition_id).limit(1))
                if sibling:
                    posting.group_key = sibling
            semantic = _semantic_duplicate(session, company.id, posting.normalized_title, job.description_text, set())
            if semantic is not None:
                posting.possible_duplicate_of_id = semantic.id
                posting.duplicate_reason = "Possible duplicate: very similar description (not merged)"

        session.add(posting)
        session.flush()
        session.add(PostingVersion(posting_id=posting.id, run_id=run.id, observed_at=now, change_type="created",
                                   content_hash=chash, title=job.title[:300], published_at=job.published_at,
                                   source_updated_at=job.source_updated_at,
                                   note=f"{discovery}; publication time from {job.published_at_source or 'unknown'}"))
        if posting.canonical_id is None:
            stats.new_posting_ids.append(posting.id)
            if posting.discovery_class in NEW_CLASSES + ("discovered_late", "reposted"):
                stats.new += 1

    # Closures: open postings that disappeared from a complete listing.
    open_missing = [p for p in existing.values() if p.status == "open" and p.external_id not in seen]
    open_before = sum(1 for p in existing.values() if p.status == "open")
    if open_missing and not seen and open_before >= 5:
        stats.warnings.append(f"Source returned no jobs while {open_before} were open; closures deferred.")
    else:
        for p in open_missing:
            p.status = "closed"
            p.closed_at = now
            session.add(PostingVersion(posting_id=p.id, run_id=run.id, observed_at=now, change_type="closed",
                                       content_hash=p.content_hash, title=p.title, note="No longer listed"))
            stats.closed += 1

    if is_baseline:
        source.baseline_completed_at = now
    if stats.new and not is_baseline:
        emit(session, "jobs.new", {"source_id": source.id, "company": company.name, "count": stats.new})
    return stats


def add_manual_posting(session: Session, company: Company, job: NormalizedJob, *, now: datetime | None = None
                       ) -> tuple[JobPosting, bool]:
    """Store a hand-imported job under the company's manual source. Returns (posting, created).

    Manual imports never close other postings, and re-importing the same URL returns the existing posting.
    A manual import that matches a monitored posting is linked as a duplicate instead of stored twice.
    """
    now = now or utcnow()
    source = session.scalar(select(JobSource).where(JobSource.company_id == company.id, JobSource.kind == "manual"))
    if source is None:
        source = JobSource(company_id=company.id, kind="manual", board_token=f"manual-{company.id}",
                           enabled=True, status="healthy", baseline_completed_at=now)
        session.add(source)
        session.flush()
    canon = canonicalize_url(job.apply_url)
    if canon:
        existing = session.scalar(select(JobPosting).where(JobPosting.company_id == company.id,
                                                           JobPosting.canonical_url == canon,
                                                           JobPosting.canonical_id.is_(None)))
        if existing is not None:
            return existing, False
    dup = session.scalar(select(JobPosting).where(JobPosting.source_id == source.id,
                                                  JobPosting.external_id == job.external_id[:200]))
    if dup is not None:
        return dup, False
    fp = fingerprint(company.id, job)
    posting = JobPosting(
        source_id=source.id, company_id=company.id, external_id=job.external_id[:200],
        content_hash=content_hash(job), fingerprint=fp, first_seen_at=now, last_seen_at=now, last_verified_at=now,
        published_at=job.published_at, published_at_source=job.published_at_source,
        published_confidence=job.published_confidence, last_published_at=job.published_at,
        source_updated_at=job.source_updated_at, status="open", discovery_class="manual",
        group_key=uuid.uuid4().hex, is_demo=company.is_demo,
    )
    _apply_fields(posting, job)
    prior, reason = _find_prior(session, company.id, job, fp, canon, (source.id, job.external_id))
    if prior is not None and prior.status == "open":
        posting.canonical_id = prior.canonical_id or prior.id
        posting.group_key = prior.group_key
        posting.duplicate_reason = f"Duplicate of a monitored posting: {reason}"
    session.add(posting)
    session.flush()
    session.add(PostingVersion(posting_id=posting.id, observed_at=now, change_type="created",
                               content_hash=posting.content_hash, title=posting.title,
                               published_at=job.published_at, note="Manual import"))
    return (session.get(JobPosting, posting.canonical_id) if posting.canonical_id else posting) or posting, True
