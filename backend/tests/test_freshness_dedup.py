"""Freshness classification and deduplication: the core business rules of discovery."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import JobPosting, PostingVersion
from tests.conftest import NOW, hours, ingest, job, make_source


def postings(db: Session) -> dict[str, JobPosting]:
    return {p.external_id: p for p in db.scalars(select(JobPosting))}


def test_first_scan_is_baseline_not_new(db: Session) -> None:
    src = make_source(db)
    stats = ingest(db, src, [job("1", published=NOW - hours(2)), job("2")], NOW)
    assert stats.new == 0
    assert {p.discovery_class for p in postings(db).values()} == {"baseline"}
    assert src.baseline_completed_at == NOW


def test_new_posting_with_recent_publication_is_confirmed(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1")], NOW - hours(1))
    stats = ingest(db, src, [job("1"), job("2", "Backend Engineer", published=NOW - timedelta(minutes=20))], NOW)
    assert stats.new == 1
    p = postings(db)["2"]
    assert p.discovery_class == "new_confirmed"
    assert p.first_seen_at == NOW and p.published_at == NOW - timedelta(minutes=20)
    assert p.published_at_source == "test.published"


def test_new_posting_without_publication_time_is_unconfirmed(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1")], NOW - hours(1))
    ingest(db, src, [job("1"), job("2", "Data Engineer")], NOW)
    assert postings(db)["2"].discovery_class == "new_unconfirmed"


def test_old_publication_first_seen_now_is_discovered_late(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1")], NOW - hours(1))
    ingest(db, src, [job("1"), job("2", "SRE", published=NOW - timedelta(days=10))], NOW)
    assert postings(db)["2"].discovery_class == "discovered_late"


def test_future_publication_time_is_not_trusted(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1")], NOW - hours(1))
    ingest(db, src, [job("1"), job("2", "SRE", published=NOW + timedelta(days=3))], NOW)
    p = postings(db)["2"]
    assert p.discovery_class == "new_unconfirmed" and p.published_confidence == "low" and p.published_at is None


def test_update_is_recorded_but_never_makes_a_job_new(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1", published=NOW - timedelta(days=5))], NOW - hours(2))
    stats = ingest(db, src, [job("1", published=NOW - timedelta(days=5), desc="Requirements\n- Go and Rust",
                                 updated=NOW - timedelta(minutes=5))], NOW)
    p = postings(db)["1"]
    assert stats.updated == 1 and stats.new == 0
    assert p.discovery_class == "baseline" and p.update_count == 1
    assert p.first_seen_at == NOW - hours(2)  # first discovery time is never rewritten
    assert p.source_updated_at == NOW - timedelta(minutes=5)
    assert p.analysis_status == "pending"
    changes = [v.change_type for v in db.scalars(select(PostingVersion).where(PostingVersion.posting_id == p.id))]
    assert changes == ["created", "updated"]


def test_source_update_timestamp_alone_is_not_a_change(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1")], NOW - hours(2))
    stats = ingest(db, src, [job("1", updated=NOW)], NOW)
    assert stats.updated == 0 and postings(db)["1"].discovery_class == "baseline"


def test_republished_date_is_tracked_separately(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1", published=NOW - timedelta(days=20))], NOW - hours(2))
    ingest(db, src, [job("1", published=NOW - hours(1))], NOW)
    p = postings(db)["1"]
    assert p.published_at == NOW - timedelta(days=20)  # original publication preserved
    assert p.last_published_at == NOW - hours(1)
    assert p.discovery_class == "baseline"


def test_closure_and_reopen(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1"), job("2", "Other")], NOW - hours(3))
    stats = ingest(db, src, [job("1")], NOW - hours(2))
    assert stats.closed == 1 and postings(db)["2"].status == "closed"
    ingest(db, src, [job("1"), job("2", "Other")], NOW)
    p = postings(db)["2"]
    assert p.status == "open" and p.closed_at is None and p.discovery_class == "baseline"


def test_empty_response_does_not_close_everything(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job(str(i), f"Role {i}") for i in range(6)], NOW - hours(1))
    stats = ingest(db, src, [], NOW)
    assert stats.closed == 0 and stats.warnings
    assert all(p.status == "open" for p in postings(db).values())


def test_idempotent_reingestion(db: Session) -> None:
    src = make_source(db)
    jobs = [job("1"), job("2", "Other")]
    ingest(db, src, jobs, NOW - hours(1))
    stats = ingest(db, src, jobs, NOW)
    assert (stats.new, stats.updated, stats.closed, stats.duplicates) == (0, 0, 0, 0)
    assert len(postings(db)) == 2


def test_repost_after_close_is_not_new(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1", req="R-1")], NOW - hours(5))
    ingest(db, src, [], NOW - hours(4))  # fewer than 5 open, so closure applies
    stats = ingest(db, src, [job("99", req="R-1", published=NOW - timedelta(minutes=10))], NOW)
    p = postings(db)["99"]
    assert p.discovery_class == "reposted" and stats.reposted == 1
    assert p.reposted_from_id == postings(db)["1"].id
    assert p.group_key == postings(db)["1"].group_key  # shares the alert group: no second alert


def test_same_listing_reissued_with_new_id_in_same_poll_is_repost(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1")], NOW - hours(2))
    ingest(db, src, [job("2", published=NOW - timedelta(minutes=5))], NOW)  # same text, new ID; old one gone
    assert postings(db)["2"].discovery_class == "reposted"


def test_cross_source_duplicate_by_requisition(db: Session) -> None:
    gh = make_source(db, "greenhouse", "acme")
    rss = make_source(db, "rss", "acme-feed")
    ingest(db, gh, [job("1", req="R-7")], NOW - hours(1))
    ingest(db, rss, [job("x")], NOW - hours(1))
    stats = ingest(db, rss, [job("x"), job("y", req="R-7", url="https://other.example/y")], NOW)
    y = db.scalar(select(JobPosting).where(JobPosting.external_id == "y"))
    assert y is not None and stats.duplicates == 1
    assert y.canonical_id == postings(db)["1"].id and "requisition" in (y.duplicate_reason or "")


def test_cross_source_duplicate_by_canonical_url(db: Session) -> None:
    gh = make_source(db, "greenhouse", "acme")
    rss = make_source(db, "rss", "acme-feed")
    url = "https://jobs.example.com/acme/42"
    ingest(db, gh, [job("42", url=url)], NOW - hours(1))
    ingest(db, rss, [job("feed-42", "Different Title", url=url + "?utm_source=feed")], NOW - hours(1))
    dup = db.scalar(select(JobPosting).where(JobPosting.external_id == "feed-42"))
    assert dup is not None and dup.canonical_id is not None


def test_distinct_requisitions_with_identical_text_are_not_merged(db: Session) -> None:
    src = make_source(db)
    stats = ingest(db, src, [job("1", req="R-1"), job("2", req="R-2")], NOW)
    p = postings(db)
    assert stats.duplicates == 0 and p["1"].canonical_id is None and p["2"].canonical_id is None
    assert p["1"].group_key != p["2"].group_key


def test_same_requisition_in_different_locations_is_kept(db: Session) -> None:
    src = make_source(db)
    ingest(db, src, [job("1", req="R-1", location="Remote - US"), job("2", req="R-1", location="Remote - Canada")], NOW)
    p = postings(db)
    assert p["2"].canonical_id is None  # each location may have different eligibility


def test_similar_description_is_flagged_not_merged(db: Session) -> None:
    src = make_source(db)
    base = ("About the role\nYou will design and operate the data platform that powers analytics for thousands of "
            "customers, partnering with product and infrastructure teams.\nResponsibilities\n- Build batch and "
            "streaming pipelines\n- Own data quality, observability and on-call for core datasets\n- Mentor engineers\n"
            "Requirements\n- 5+ years of Python\n- PostgreSQL and AWS\n- Experience with dbt and Airflow\n"
            "Benefits\n- Remote-first team, learning budget, health coverage")
    ingest(db, src, [job("1", desc=base)], NOW - hours(1))
    ingest(db, src, [job("1", desc=base), job("2", desc=base + "\n- Kafka a plus")], NOW)
    p = postings(db)["2"]
    assert p.canonical_id is None and p.possible_duplicate_of_id == postings(db)["1"].id
