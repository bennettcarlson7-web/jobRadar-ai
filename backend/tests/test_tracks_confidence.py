"""Phase 2: IC vs management tracks, and match confidence kept separate from fit, eligibility and priority."""
from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.main import create_app
from app.matching.pipeline import process_pending
from app.models import Alert, Candidate, CandidateSkill, JobMatch, JobPosting, User
from tests.conftest import NOW, ingest, job, make_candidate, make_source

RICH = ("Requirements\n- 5+ years of Python\n- PostgreSQL and AWS\n- Kafka\nNice to have\n- Docker\n"
        "You must be authorized to work in the United States.")


def _match(db: Session, cand: Candidate, ext: str) -> JobMatch:
    m = db.scalar(select(JobMatch).join(JobPosting).where(JobMatch.candidate_id == cand.id,
                                                         JobPosting.external_id == ext))
    assert m is not None
    return m


def test_management_roles_never_rank_or_alert_for_an_ic_candidate(db: Session, user: User) -> None:
    cand = make_candidate(db, user)
    src = make_source(db)
    ingest(db, src, [], NOW)  # baseline
    ingest(db, src, [job("ic", "Senior Python Engineer", published=NOW, desc=RICH),
                     job("mgr", "Engineering Manager, Python Platform", published=NOW, desc=RICH)], NOW)
    process_pending(db, allow_llm=False)
    ic, mgr = _match(db, cand, "ic"), _match(db, cand, "mgr")
    assert ic.posting.requirements.role_track == "ic" and mgr.posting.requirements.role_track == "management"
    assert mgr.priority_label == "low" and "Management role" in mgr.recommended_action
    assert mgr.fit_score is not None  # still scored and explained, just not prioritised
    alerted = {a.posting_id for a in db.scalars(select(Alert))}
    assert ic.posting_id in alerted and mgr.posting_id not in alerted


def test_candidate_who_wants_management_gets_management_roles(db: Session, user: User) -> None:
    cand = make_candidate(db, user, role_tracks=["ic", "management"])
    src = make_source(db)
    ingest(db, src, [job("mgr", "Engineering Manager, Python Platform", desc=RICH)], NOW)
    process_pending(db, allow_llm=False)
    assert "track_note" not in (_match(db, cand, "mgr").priority_factors or {})


def test_confidence_reflects_evidence_not_fit(db: Session, user: User) -> None:
    full = make_candidate(db, user)
    for s in ("Docker", "Terraform", "Go", "Redis"):
        db.add(CandidateSkill(candidate_id=full.id, skill=s, approved=True, evidence="test"))
    empty = Candidate(owner_id=user.id, label="Empty", timezone="UTC", authorization_status="authorized")
    db.add(empty)
    db.flush()
    src = make_source(db)
    ingest(db, src, [job("rich", "Senior Python Engineer", desc=RICH),
                     job("thin", "Software Engineer", desc="Join our team. We value curiosity.")], NOW)
    process_pending(db, allow_llm=False)
    assert _match(db, full, "rich").confidence_label == "high"
    assert _match(db, full, "thin").confidence_label in ("low", "medium")
    e = _match(db, empty, "rich")
    assert e.confidence_label == "low" and e.confidence is not None and e.confidence <= 0.2
    assert "no approved work experience" in " ".join(e.priority_factors["confidence_reasons"])


@pytest.fixture
def client(engine) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    with TestClient(create_app(start_scheduler=False)) as c:
        yield c


def test_feed_hides_other_track_roles_unless_asked(client: TestClient) -> None:
    cid = client.post("/api/candidates", json={
        "label": "Me", "work_arrangements": ["remote"], "current_country": "US",
        "work_authorizations": [{"country": "US", "status": "citizen"}]}).json()["id"]
    for title in ("Senior Python Engineer", "Director of Engineering"):
        r = client.post("/api/jobs/import", json={"candidate_id": cid, "title": title, "company": "Imported Co",
                                                  "description": RICH, "location": "Remote - US"})
        assert r.status_code == 201
    titles = [i["title"] for i in client.get("/api/jobs", params={"candidate_id": cid}).json()["items"]]
    assert titles == ["Senior Python Engineer"]
    every = client.get("/api/jobs", params={"candidate_id": cid, "include_other_tracks": True}).json()["items"]
    assert {i["title"]: i["role_track"] for i in every} == {"Senior Python Engineer": "ic",
                                                           "Director of Engineering": "management"}
    assert all(i["match"]["confidence_label"] == "low" for i in every)  # empty profile: low confidence


def test_no_industries_on_the_profile_is_neutral_not_a_mismatch(db: Session, user: User) -> None:
    from app.matching.facts import build_facts
    from app.matching.scoring import NEUTRAL, compute_fit
    from app.services.settings import get_setting

    cand = make_candidate(db, user)
    src = make_source(db)
    ingest(db, src, [job("1", desc=RICH + "\nWe build payments infrastructure for banks.")], NOW)
    process_pending(db, allow_llm=False)
    p = db.scalar(select(JobPosting))
    assert p is not None and p.requirements is not None and p.requirements.domains
    weights = get_setting(db, "matching.weights")
    facts = build_facts(cand)
    facts.industries = set()
    assert compute_fit(p, p.requirements, facts, weights).components["domain"] == NEUTRAL
    facts.industries = {"healthcare"}
    assert compute_fit(p, p.requirements, facts, weights).components["domain"] == 0.35
