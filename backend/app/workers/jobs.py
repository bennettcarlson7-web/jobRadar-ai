"""Background jobs. Every job catches its own errors: a failing collector, AI provider or channel never
stops the scheduler or the API."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta

from sqlalchemy import delete, exists, select, update

from app.ai.providers import prune_cache
from app.collectors.runner import collect_sources, due_source_ids
from app.core import storage
from app.core.config import get_settings
from app.core.events import prune_events
from app.core.timeutil import utcnow
from app.db import session_factory, session_scope
from app.matching.pipeline import process_pending, refresh_priorities
from app.models import Application, JobPosting, ResumeDocument
from app.notifications.service import build_digests, deliver_pending
from app.services.settings import get_setting

logger = logging.getLogger("jobradar.worker")


def collection_tick(source_ids: list[int] | None = None, force: bool = False, *,
                    max_sources: int | None = None, deadline: float | None = None) -> dict[str, object]:
    """Poll due sources, then match. `max_sources` and `deadline` (a time.monotonic() value) bound one
    invocation for serverless hosting; sources left over stay due and are picked up by the next tick."""
    try:
        if source_ids is None and max_sources is not None:
            with session_scope() as s:
                source_ids = due_source_ids(s, utcnow())[:max_sources]
        collect_deadline = None if deadline is None else min(
            deadline, time.monotonic() + get_settings().collect_budget_seconds)
        results = (asyncio.run(collect_sources(source_ids, force=force, deadline=collect_deadline))
                   if source_ids != [] else [])
    except Exception:
        logger.exception("collection tick failed")
        results = []
    out: dict[str, object] = {"sources": len(results), "failed": sum(1 for r in results if r.status == "failed")}
    out["matching"] = matching_tick(deadline=deadline)
    return out


def matching_tick(*, deadline: float | None = None) -> dict[str, int]:
    total = {"analyzed": 0, "matched": 0, "alerts": 0, "failed": 0}
    try:
        for _ in range(20):  # drain the backlog in bounded batches
            if deadline is not None and time.monotonic() > deadline:
                break  # the rest stays pending for the next tick
            with session_scope() as s:
                stats = process_pending(s, limit=100)
            for k in total:
                total[k] += stats[k]
            if stats["analyzed"] == 0 and stats["matched"] == 0:
                break
    except Exception:
        logger.exception("matching tick failed")
    return total


def delivery_tick() -> dict[str, int]:
    try:
        return deliver_pending(session_factory())
    except Exception:
        logger.exception("delivery tick failed")
        return {}


def maintenance_tick() -> None:
    try:
        with session_scope() as s:
            refresh_priorities(s)
            build_digests(s)
    except Exception:
        logger.exception("maintenance tick failed")


def retention_tick() -> dict[str, int]:
    out = {"closed_jobs_deleted": 0, "raw_payloads_cleared": 0, "resume_documents_deleted": 0}
    try:
        with session_scope() as s:
            now = utcnow()
            closed_days = int(get_setting(s, "retention.closed_job_days"))
            raw_days = int(get_setting(s, "retention.raw_payload_days"))
            doc_days = int(get_setting(s, "retention.resume_documents_days"))
            if closed_days:
                res = s.execute(delete(JobPosting).where(
                    JobPosting.status == "closed", JobPosting.closed_at < now - timedelta(days=closed_days),
                    ~exists().where(Application.posting_id == JobPosting.id)))
                out["closed_jobs_deleted"] = int(getattr(res, "rowcount", 0) or 0)
            if raw_days:
                res = s.execute(update(JobPosting).where(JobPosting.first_seen_at < now - timedelta(days=raw_days),
                                                         JobPosting.raw.is_not(None)).values(raw=None))
                out["raw_payloads_cleared"] = int(getattr(res, "rowcount", 0) or 0)
            if doc_days:
                for doc in s.scalars(select(ResumeDocument).where(ResumeDocument.uploaded_at < now - timedelta(days=doc_days))):
                    storage.delete(doc.storage_path)
                    s.delete(doc)
                    out["resume_documents_deleted"] += 1
            prune_events(s)
            prune_cache(s)
    except Exception:
        logger.exception("retention tick failed")
    return out
