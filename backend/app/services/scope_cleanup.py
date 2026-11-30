"""Apply a newly chosen job scope to postings stored before it: delete the ones outside it.

Runs once per scope value (remembered in app settings), so it costs nothing afterwards. Postings the user
acted on (an application, or a bookmark) are kept regardless. Demo postings are left alone.
"""
from __future__ import annotations

from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from app.collectors.scope import in_scope
from app.core.config import get_settings
from app.models import Application, AppSetting, JobMatch, JobPosting

APPLIED_KEY = "scope.applied"
CHUNK = 500


def apply_job_scope(session: Session) -> int:
    """Delete stored postings outside the configured scope, once per scope. Returns how many were deleted."""
    scope = get_settings().job_scope
    row = session.get(AppSetting, APPLIED_KEY)
    if row is not None and isinstance(row.value, dict) and row.value.get("scope") == scope:
        return 0
    deleted = 0
    if scope != "all":
        rows = session.execute(select(JobPosting.id, JobPosting.workplace_type, JobPosting.location_text)
                               .where(JobPosting.is_demo.is_(False))).all()
        out = [pid for pid, workplace, location in rows if not in_scope(scope, workplace, location)]
        for i in range(0, len(out), CHUNK):
            res = session.execute(delete(JobPosting).where(
                JobPosting.id.in_(out[i:i + CHUNK]),
                ~exists().where(Application.posting_id == JobPosting.id),
                ~exists().where(JobMatch.posting_id == JobPosting.id, JobMatch.bookmarked.is_(True)),
            ).execution_options(synchronize_session=False))
            deleted += int(getattr(res, "rowcount", 0) or 0)
    value = {"scope": scope, "deleted": deleted}
    if row is None:
        session.add(AppSetting(key=APPLIED_KEY, value=value))
    else:
        row.value = value
    session.flush()
    return deleted
