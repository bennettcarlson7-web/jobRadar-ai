"""Phase 6: the dashboard's next actions, source problems, and published vs discovered counts."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.service import dashboard, next_actions, source_problems
from app.matching.pipeline import process_pending
from app.models import Application, JobMatch, JobPosting, User
from tests.conftest import NOW, ingest, job, make_candidate, make_source
from tests.test_tracks_confidence import RICH


def test_next_actions_skip_management_applied_and_dismissed(db: Session, user: User) -> None:
    cand = make_candidate(db, user, alert_min_priority=100)
    src = make_source(db)
    ingest(db, src, [], NOW)
    ingest(db, src, [job(e, t, published=NOW, desc=RICH) for e, t in (
        ("a", "Senior Python Engineer"), ("b", "Senior Backend Python Engineer"), ("c", "Python Platform Engineer"),
        ("m", "Engineering Manager, Python"))], NOW)
    process_pending(db, allow_llm=False)
    by_ext = {p.external_id: p for p in db.scalars(select(JobPosting))}
    db.add(Application(candidate_id=cand.id, posting_id=by_ext["b"].id, company_name="Acme", job_title="x"))
    dismissed = db.scalar(select(JobMatch).where(JobMatch.posting_id == by_ext["c"].id))
    assert dismissed is not None
    dismissed.dismissed = True
    db.flush()
    actions = next_actions(db, cand)
    assert [a["posting_id"] for a in actions] == [by_ext["a"].id]
    assert actions[0]["confidence_label"] and actions[0]["recommended_action"]


def test_source_problems_and_published_vs_discovered(db: Session, user: User) -> None:
    cand = make_candidate(db, user)
    ok, dead = make_source(db, board="ok"), make_source(db, board="dead", company="Dead Co")
    dead.enabled, dead.status, dead.disabled_reason = False, "disabled", "Switched off automatically: HTTP 404"
    ingest(db, ok, [job("1", published=NOW)], NOW)
    problems = source_problems(db)
    assert [(p["company"], p["status"]) for p in problems] == [("Dead Co", "disabled")]
    d = dashboard(db, cand)
    assert {"jobs_published_24h", "jobs_discovered_24h", "next_actions", "source_problems", "notifications"} <= set(d)
