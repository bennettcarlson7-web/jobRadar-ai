"""Extraction, eligibility, explainable scoring, priority and the alert idempotency rules."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.matching.extract import extract_rules
from app.matching.facts import build_facts
from app.matching.pipeline import process_pending
from app.matching.taxonomy import best_related, find_skills, related
from app.models import Alert, JobMatch, JobPosting, NotificationDelivery, User
from app.services.settings import set_setting
from tests.conftest import NOW, hours, ingest, job, make_candidate, make_source


def skills(text: str) -> set[str]:
    return {s for s, _ in find_skills(text)}


def test_taxonomy_aliases_and_boundaries() -> None:
    assert skills("Experience with k8s, Postgres and React Native") == {"Kubernetes", "PostgreSQL", "React Native"}
    assert "Java" not in skills("JavaScript and TypeScript")
    assert "Go" not in skills("We go to great lengths. Go ahead and apply")
    assert "Go" in skills("Backend services in Go and Rust")


def test_related_is_not_identical() -> None:
    assert related("Kafka", "Pulsar")
    assert best_related("Pulsar", {"Kafka"}) == "Kafka"
    assert best_related("Pulsar", {"Python"}) is None
    assert not related("Kafka", "Kafka")


def analyzed(db: Session, user: User, **job_kw):  # type: ignore[no-untyped-def]
    src = make_source(db)
    ingest(db, src, [job("0", "Placeholder")], NOW - hours(2))
    c = make_candidate(db, user, **job_kw.pop("cand", {}))
    ingest(db, src, [job("0", "Placeholder"), job("1", **job_kw)], NOW - timedelta(minutes=30))
    process_pending(db, allow_llm=False)
    p = db.scalar(select(JobPosting).where(JobPosting.external_id == "1"))
    m = db.scalar(select(JobMatch).where(JobMatch.posting_id == p.id, JobMatch.candidate_id == c.id))
    return p, c, m


def test_extraction_sections_years_and_auth(db: Session, user: User) -> None:
    p, _, _ = analyzed(db, user, published=NOW - hours(1))
    r = p.requirements
    req = {s.skill for s in r.skills if s.kind == "required"}
    pref = {s.skill for s in r.skills if s.kind == "preferred"}
    assert {"Python", "PostgreSQL", "AWS"} <= req and "Kafka" in pref
    assert r.min_years == 5 and r.seniority == "senior"
    assert r.remote_scope == "countries" and "US" in r.allowed_countries
    assert r.work_auth["countries"] == ["US"]


def test_remote_scope_variants() -> None:
    class P:  # minimal stand-in for JobPosting
        def __init__(self, loc: str, text: str, wp: str = "remote") -> None:
            self.title, self.location_text, self.description_text, self.workplace_type = "Engineer", loc, text, wp
            self.employment_type, self.salary_min, self.salary_max = "unknown", None, None

    assert extract_rules(P("Remote (Anywhere)", "Work from anywhere")).remote_scope == "worldwide"  # type: ignore[arg-type]
    eu = extract_rules(P("Remote - Europe", "We hire across Europe"))  # type: ignore[arg-type]
    assert eu.remote_scope == "countries" and "DE" in eu.allowed_countries and "US" not in eu.allowed_countries
    tz = extract_rules(P("Remote", "Must overlap UTC-5 to UTC+1"))  # type: ignore[arg-type]
    assert tz.timezone_range == {"min": -5.0, "max": 1.0}
    assert extract_rules(P("Remote", "Great team")).remote_scope == "unknown"  # type: ignore[arg-type]
    nos = extract_rules(P("Remote - US", "We are unable to sponsor visas at this time"))  # type: ignore[arg-type]
    assert nos.work_auth["sponsorship"] == "not_available"


def test_eligible_match_is_explainable_and_uses_weights(db: Session, user: User) -> None:
    _, _, m = analyzed(db, user, published=NOW - hours(1))
    assert m.eligibility == "eligible"
    assert {"Python", "PostgreSQL", "AWS"} <= set(m.matching_skills)
    assert m.fit_score is not None and 0 <= m.fit_score <= 100
    assert set(m.components) == {"mandatory_skills", "experience", "seniority", "domain", "preferred_skills"}
    assert "not an employer ATS score" in m.explanation
    assert m.evidence and m.evidence[0]["company"] == "Prior Co"
    assert m.recommended_action


def test_unapproved_skills_never_count(db: Session, user: User) -> None:
    _, c, m = analyzed(db, user, title="Senior Rust Engineer", desc="Requirements\n- Rust in production",
                       published=NOW - hours(1))
    assert "Rust" in m.missing_required and "Rust" not in m.matching_skills
    assert "Rust" not in build_facts(c).skills


def test_related_skill_is_partial_credit_and_reported(db: Session, user: User) -> None:
    _, _, m = analyzed(db, user, title="Senior Streaming Engineer", desc="Requirements\n- Apache Pulsar\n- Python",
                       published=NOW - hours(1))
    assert "Pulsar" not in m.matching_skills
    assert any(r["required"] == "Pulsar" and r["candidate_has"] == "Kafka" for r in m.related_skills)
    assert 0.5 < m.components["mandatory_skills"] < 1.0


def test_score_is_reproducible(db: Session, user: User) -> None:
    p, c, m = analyzed(db, user, published=NOW - hours(1))
    first = (m.fit_score, m.inputs_hash, dict(m.components))
    process_pending(db, posting_ids=[p.id], allow_llm=False)
    db.refresh(m)
    assert (m.fit_score, m.inputs_hash, dict(m.components)) == first


def test_weights_are_configurable(db: Session, user: User) -> None:
    p, c, m = analyzed(db, user, published=NOW - hours(1))
    before = m.fit_score
    set_setting(db, "matching.weights", {"mandatory_skills": 1.0, "experience": 0.0, "seniority": 0.0,
                                         "domain": 0.0, "preferred_skills": 0.0})
    process_pending(db, posting_ids=[p.id], allow_llm=False)
    db.refresh(m)
    assert m.fit_score == round(100 * m.components["mandatory_skills"], 1) and m.fit_score != before


def test_country_restriction_makes_ineligible_regardless_of_fit(db: Session, user: User) -> None:
    _, _, m = analyzed(db, user, location="Remote - Germany",
                       desc="Requirements\n- 5+ years of Python\n- PostgreSQL and AWS\nMust be based in Germany.",
                       published=NOW - hours(1))
    assert m.eligibility == "ineligible"
    assert m.fit_score and m.fit_score > 60  # strong skills...
    assert m.priority_label == "ineligible"  # ...never override eligibility
    assert db.scalar(select(Alert)) is None


def test_missing_remote_scope_needs_review_not_eligible(db: Session, user: User) -> None:
    _, _, m = analyzed(db, user, location="Remote", desc="Requirements\n- Python and PostgreSQL", published=NOW - hours(1))
    assert m.eligibility == "needs_review"
    assert any(c["status"] == "unknown" and c["check"] == "location" for c in m.eligibility_checks)


def test_sponsorship_rules(db: Session, user: User) -> None:
    cand = {"work_authorizations": [{"country": "US", "status": "needs_sponsorship"}]}
    _, _, m = analyzed(db, user, cand=cand, desc="Requirements\n- Python\nWe are unable to sponsor visas.",
                       published=NOW - hours(1))
    assert m.eligibility == "ineligible"
    assert any(c["check"] == "work_authorization" and c["status"] == "fail" for c in m.eligibility_checks)


def test_residence_without_recorded_authorization_is_not_assumed(db: Session, user: User) -> None:
    _, _, m = analyzed(db, user, cand={"work_authorizations": []}, published=NOW - hours(1))
    assert m.eligibility == "needs_review"


def test_excluded_technology_and_company(db: Session, user: User) -> None:
    _, _, m = analyzed(db, user, cand={"excluded_technologies": ["PHP"]}, desc="Requirements\n- PHP and Laravel",
                       title="Senior PHP Engineer", published=NOW - hours(1))
    assert m.eligibility == "ineligible"


def test_non_engineering_titles_are_filtered_before_matching(db: Session, user: User) -> None:
    _, _, m = analyzed(db, user, title="Account Executive", published=NOW - hours(1))
    assert m.stage == "metadata_filtered" and m.fit_score is None


def test_priority_rewards_freshness(db: Session, user: User) -> None:
    p, c, m = analyzed(db, user, published=NOW - hours(1))
    fresh = m.priority_factors["factors"]["freshness"]
    from app.matching.scoring import freshness_factor

    stale, _ = freshness_factor(p, now=p.published_at + timedelta(days=5))
    assert fresh > stale


def test_one_alert_per_candidate_and_vacancy(db: Session, user: User) -> None:
    src = make_source(db)
    ingest(db, src, [job("0", "Placeholder")], NOW - hours(2))
    c = make_candidate(db, user, alert_min_priority=0, channels={"email": "pat@example.com", "telegram_chat_id": "42"})
    ingest(db, src, [job("0", "Placeholder"), job("1", published=NOW - timedelta(minutes=5), req="R-9")],
           NOW - timedelta(minutes=1))
    assert process_pending(db, allow_llm=False)["alerts"] == 1
    # Re-matching the same job never alerts again.
    p = db.scalar(select(JobPosting).where(JobPosting.external_id == "1"))
    assert process_pending(db, posting_ids=[p.id], allow_llm=False)["alerts"] == 0
    # A duplicate listing of the same requisition from another source does not alert again either.
    other = make_source(db, "rss", "acme-feed")
    ingest(db, other, [job("dup", req="R-9", published=NOW - timedelta(minutes=5),
                           url="https://feed.example/dup")], NOW)
    process_pending(db, allow_llm=False)
    alerts = list(db.scalars(select(Alert).where(Alert.candidate_id == c.id)))
    assert len(alerts) == 1 and alerts[0].kind == "immediate"
    channels = sorted(d.channel for d in db.scalars(select(NotificationDelivery)))
    assert channels == ["email", "telegram"]


def test_no_alerts_for_baseline_jobs(db: Session, user: User) -> None:
    src = make_source(db)
    make_candidate(db, user, alert_min_priority=0, digest_min_priority=0)
    ingest(db, src, [job("1", published=NOW - timedelta(minutes=5))], NOW)
    process_pending(db, allow_llm=False)
    assert db.scalar(select(Alert)) is None


def test_pending_posting_with_current_requirements_is_marked_done(db: Session) -> None:
    """A concurrent run may write requirements while this posting is still 'pending'; it must not loop forever."""
    src = make_source(db)
    ingest(db, src, [job("1")], NOW)
    process_pending(db, allow_llm=False)
    p = db.scalars(select(JobPosting)).one()
    assert p.analysis_status == "done" and p.requirements is not None
    p.analysis_status = "pending"  # requirements are current, status was never updated
    db.flush()
    stats = process_pending(db, allow_llm=False)
    assert stats["analyzed"] == 0 and p.analysis_status == "done"


def test_rematch_runs_in_resumable_rounds(db: Session, user: User) -> None:
    from app.matching.pipeline import rematch_candidate

    src = make_source(db)
    ingest(db, src, [job(str(i), f"Python Engineer {i}") for i in range(5)], NOW)
    process_pending(db, allow_llm=False)
    cand = make_candidate(db, user)
    first = rematch_candidate(db, cand.id, budget_seconds=0, batch=2)
    assert (first["total"], first["done"], first["next_offset"]) == (5, 2, 2)
    offset, matched = first["next_offset"], first["matched"]
    while offset is not None:
        step = rematch_candidate(db, cand.id, offset=offset, budget_seconds=0, batch=2)
        offset, matched = step["next_offset"], matched + step["matched"]
    assert matched == 5
    assert rematch_candidate(db, cand.id)["next_offset"] is None  # no budget: everything in one call


def test_rescoring_one_bad_posting_does_not_spoil_the_rest(db: Session, user: User, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.matching import pipeline

    src = make_source(db)
    ingest(db, src, [job(str(i), f"Python Engineer {i}") for i in range(4)], NOW)
    process_pending(db, allow_llm=False)
    cand = make_candidate(db, user)
    db.commit()
    bad = db.scalar(select(JobPosting).where(JobPosting.external_id == "2"))
    assert bad is not None
    real = pipeline.match_one

    def flaky(session, p, c, *a, **kw):  # type: ignore[no-untyped-def]
        m = real(session, p, c, *a, **kw)
        if p.id == bad.id:
            raise RuntimeError("boom")  # after the match was added: it must not be saved
        return m

    monkeypatch.setattr(pipeline, "match_one", flaky)
    out = pipeline.rematch_candidate(db, cand.id)
    db.commit()
    assert out["matched"] == 3 and out["failed"] == 1
    saved = {m.posting_id for m in db.scalars(select(JobMatch).where(JobMatch.candidate_id == cand.id))}
    assert bad.id not in saved and len(saved) == 3
