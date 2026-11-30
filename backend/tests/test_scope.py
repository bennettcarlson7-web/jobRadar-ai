"""Job scope: keep only remote jobs open to the United States."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.collectors import runner
from app.collectors.scope import in_scope, is_remote_us
from app.core.config import get_settings
from app.matching.pipeline import process_pending
from app.models import Application, JobMatch, JobPosting, User
from app.services.scope_cleanup import apply_job_scope
from tests.conftest import NOW, ingest, job, make_candidate, make_source

KEEP = [
    ("remote", "Remote US"), ("remote", "Remote - US: Select locations"), ("remote", "United States - Remote"),
    ("unknown", "San Francisco, CA, US; Remote, US"), ("remote", "Remote, Canada; Remote, United States"),
    ("remote", "Remote U.S."), ("remote", "Remote (US); Remote (Canada); Toronto, ON"), ("remote", "Remote, Global"),
    ("remote", "Remote"), ("remote", ""), ("remote", "North America"), ("remote", "Remote, AMER"),
    ("remote", "New York, NY"), ("unknown", "Remote - United States"),
]
DROP = [
    ("remote", "Remote Canada"), ("remote", "Remote - India"), ("remote", "Remote, United Kingdom"),
    ("remote", "Canada - Remote (ON, AB, BC, or NS Only)"), ("remote", "Remote, APAC"), ("remote", "Remote, EMEA"),
    ("remote", "Europe"), ("remote", "London; Stockholm"), ("remote", "Remote, Canada; San Francisco, CA"),
    ("hybrid", "San Francisco, CA"), ("onsite", "New York, NY"), ("unknown", "Toronto, ON"),
]


@pytest.mark.parametrize(("workplace", "location"), KEEP)
def test_keeps_remote_jobs_open_to_the_us(workplace: str, location: str) -> None:
    assert is_remote_us(workplace, location)


@pytest.mark.parametrize(("workplace", "location"), DROP)
def test_drops_everything_else(workplace: str, location: str) -> None:
    assert not is_remote_us(workplace, location)


def test_scope_all_keeps_everything() -> None:
    assert in_scope("all", "onsite", "Berlin")


@pytest.fixture
def remote_us(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "job_scope", "remote_us")


def test_collection_stores_only_in_scope_jobs(db: Session, remote_us: None, monkeypatch: pytest.MonkeyPatch) -> None:
    src = make_source(db)
    db.commit()
    fetched = [job("1", location="Remote - US"), job("2", location="Remote - India"),
               job("3", location="Berlin", workplace="onsite"), job("4", location="Remote, Global")]

    async def fake_fetch(cfg: Any, http: Any) -> list[Any]:
        return fetched

    monkeypatch.setattr(runner, "_fetch", fake_fetch)
    results = asyncio.run(runner.collect_sources([src.id], force=True))
    assert results[0].status == "success"
    stored = sorted(db.scalars(select(JobPosting.external_id)).all())
    assert stored == ["1", "4"]


def test_cleanup_deletes_out_of_scope_postings_once_and_keeps_tracked_ones(
        db: Session, user: User, remote_us: None) -> None:
    src = make_source(db)
    ingest(db, src, [job("us", "Backend Engineer", location="Remote US"),
                     job("in", "Platform Engineer", location="Remote - India"),
                     job("ber", "Data Engineer", location="Berlin", workplace="onsite"),
                     job("lon", "Python Developer", location="London", workplace="hybrid")], NOW)
    cand = make_candidate(db, user)
    process_pending(db, allow_llm=False)
    by_ext = {p.external_id: p for p in db.scalars(select(JobPosting))}
    db.add(Application(candidate_id=cand.id, posting_id=by_ext["ber"].id, company_name="Acme", job_title="x"))
    lon = db.scalar(select(JobMatch).where(JobMatch.posting_id == by_ext["lon"].id))
    assert lon is not None
    lon.bookmarked = True
    db.commit()

    assert apply_job_scope(db) == 1  # only "in": the applied-to and bookmarked jobs are kept
    db.commit()
    assert sorted(db.scalars(select(JobPosting.external_id))) == ["ber", "lon", "us"]
    assert apply_job_scope(db) == 0  # done once per scope
    assert db.scalar(select(func.count()).select_from(JobPosting)) == 3
