from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="jobradar-test-"))
os.environ.update({
    "JOBRADAR_ENV": "test",
    "JOBRADAR_DATA_DIR": str(_TMP),
    "JOBRADAR_DATABASE_URL": f"sqlite:///{(_TMP / 'default.db').as_posix()}",
    "JOBRADAR_SCHEDULER_ENABLED": "false",
    "JOBRADAR_LLM_PROVIDER": "none",
    "JOBRADAR_AUTH_MODE": "local",
    "JOBRADAR_LOG_LEVEL": "WARNING",
    "JOBRADAR_STARTER_WATCHLIST": "false",
    "JOBRADAR_JOB_SCOPE": "all",  # tests use synthetic postings from everywhere; scope tests opt in
})

import pytest  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.adapters.base import NormalizedJob  # noqa: E402
from app.db import Base, make_engine, session_factory, set_engine  # noqa: E402
from app.models import (  # noqa: E402
    Candidate,
    CandidateExperience,
    CandidateSkill,
    CollectionRun,
    Company,
    JobSource,
    User,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
NOW = datetime.now(UTC).replace(microsecond=0)  # real time: alert windows use the clock


@pytest.fixture
def engine(tmp_path: Path):  # type: ignore[no-untyped-def]
    # JOBRADAR_TEST_PG_URL runs the suite against a real (disposable!) Postgres; every table is dropped first.
    pg = os.environ.get("JOBRADAR_TEST_PG_URL")
    eng = make_engine(pg if pg else f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    if pg:
        Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    set_engine(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine) -> Iterator[Session]:  # type: ignore[no-untyped-def]
    s = session_factory()()
    yield s
    s.close()


@pytest.fixture
def user(db: Session) -> User:
    u = User(email="local@localhost", is_admin=True)
    db.add(u)
    db.commit()
    return u


def make_source(db: Session, kind: str = "greenhouse", board: str = "acme", company: str = "Acme",
                priority: int = 1) -> JobSource:
    c = db.query(Company).filter_by(name=company).one_or_none()
    if c is None:
        c = Company(name=company, normalized_name=company.lower(), priority=priority)
        db.add(c)
        db.flush()
    s = JobSource(company_id=c.id, kind=kind, board_token=board, poll_minutes=15)
    db.add(s)
    db.flush()
    return s


def job(ext: str, title: str = "Senior Python Engineer", *, published: datetime | None = None,
        confidence: str = "high", desc: str | None = None, req: str | None = None, url: str | None = None,
        location: str = "Remote - United States", workplace: str = "remote", updated: datetime | None = None) -> NormalizedJob:
    text = desc if desc is not None else (
        "Requirements\n- 5+ years of Python\n- PostgreSQL and AWS\nNice to have\n- Kafka\n"
        "You must be authorized to work in the United States.")
    return NormalizedJob(
        external_id=ext, title=title, apply_url=url or f"https://boards.example.com/acme/jobs/{ext}",
        description_text=text, description_html="", location_text=location, workplace_type=workplace,
        employment_type="full_time", requisition_id=req, published_at=published,
        published_at_source="test.published" if published else None,
        published_confidence=confidence if published else "none", source_updated_at=updated,
    )


def ingest(db: Session, source: JobSource, jobs: list[NormalizedJob], now: datetime):  # type: ignore[no-untyped-def]
    """Run one complete, successful poll the way the runner does (including health bookkeeping)."""
    from app.collectors.ingest import ingest_jobs
    from app.collectors.runner import record_success

    run = CollectionRun(source_id=source.id, started_at=now)
    db.add(run)
    db.flush()
    stats = ingest_jobs(db, source, jobs, run, now=now)
    record_success(source, run, stats, now)
    db.flush()
    return stats


def make_candidate(db: Session, owner: User, **kw) -> Candidate:  # type: ignore[no-untyped-def]
    defaults = dict(
        label="Test", full_name="Pat Tester", timezone="America/New_York", years_experience=6.0,
        current_country="US", target_seniority=["senior"], work_arrangements=["remote"],
        employment_types=["full_time"], work_authorizations=[{"country": "US", "status": "citizen"}],
        desired_roles=["Python Engineer"], alert_min_priority=60, digest_min_priority=40,
    )
    defaults.update(kw)
    defaults.setdefault("authorization_status", "authorized")
    c = Candidate(owner_id=owner.id, **defaults)
    db.add(c)
    db.flush()
    for skill in ("Python", "PostgreSQL", "AWS", "Kafka"):
        db.add(CandidateSkill(candidate_id=c.id, skill=skill, approved=True, evidence="test"))
    db.add(CandidateSkill(candidate_id=c.id, skill="Rust", approved=False, evidence="unreviewed import"))
    db.add(CandidateExperience(candidate_id=c.id, company="Prior Co", title="Senior Software Engineer",
                               start_date="2020-01", is_current=True, approved=True, industry="fintech",
                               technologies=["Python", "PostgreSQL", "AWS"],
                               bullets=["Built Python services on PostgreSQL handling 5 million requests per day",
                                        "Cut AWS costs by 25%"]))
    db.flush()
    db.refresh(c)
    return c


def hours(n: float) -> timedelta:
    return timedelta(hours=n)
