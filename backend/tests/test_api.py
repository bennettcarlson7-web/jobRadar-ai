"""API-level flows: demo seeding, feed, isolation, applications, settings, failure resilience, migrations."""
from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app


@pytest.fixture
def client(engine) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    with TestClient(create_app(start_scheduler=False)) as c:
        yield c


@pytest.fixture
def seeded(client: TestClient) -> dict:  # type: ignore[type-arg]
    from app.demo import simulate

    simulate("reset")
    r = client.post("/api/demo/seed")
    assert r.status_code == 200, r.text
    return r.json()


def test_demo_flow_feed_detail_and_live_new_job(client: TestClient, seeded: dict) -> None:  # type: ignore[type-arg]
    cid = seeded["candidate_id"]
    feed = client.get("/api/jobs", params={"candidate_id": cid}).json()
    assert feed["total"] > 0 and all(i["is_demo"] for i in feed["items"])
    assert all(i["freshness"]["discovery_class"] == "baseline" for i in feed["items"])
    # Non-engineering roles hidden by default; ineligible hidden unless requested.
    assert not any("Account Executive" in i["title"] for i in feed["items"])
    with_inelig = client.get("/api/jobs", params={"candidate_id": cid, "include_ineligible": True}).json()
    assert with_inelig["total"] > feed["total"]
    # Demo jobs never appear without a demo candidate.
    assert client.get("/api/jobs").json()["total"] == 0

    sim = client.post("/api/demo/simulate", json={"action": "new"}).json()
    assert sim["matching"]["alerts"] >= 1
    fresh = client.get("/api/jobs", params={"candidate_id": cid, "freshness_hours": 1, "confirmed_only": True}).json()
    assert fresh["total"] == 1 and fresh["items"][0]["freshness"]["discovery_class"] == "new_confirmed"
    pid = fresh["items"][0]["id"]
    detail = client.get(f"/api/jobs/{pid}", params={"candidate_id": cid}).json()
    assert detail["match"]["fit_score"] is not None and detail["requirements"]["skills"]
    assert detail["versions"][0]["change_type"] == "created"
    alerts = client.get(f"/api/candidates/{cid}/alerts").json()
    assert alerts["unread"] == 1 and alerts["items"][0]["payload"]["is_demo"] is True

    # Simulating again must not duplicate alerts for the same vacancy.
    client.post("/api/demo/simulate", json={"action": "update"})
    assert client.get(f"/api/candidates/{cid}/alerts").json()["unread"] == 1

    dash = client.get(f"/api/candidates/{cid}/dashboard").json()
    assert dash["jobs_discovered_24h"]["value"] == 1


def test_application_lifecycle_and_material_gate(client: TestClient, seeded: dict) -> None:  # type: ignore[type-arg]
    cid = seeded["candidate_id"]
    pid = client.get("/api/jobs", params={"candidate_id": cid}).json()["items"][0]["id"]
    mats = client.post(f"/api/candidates/{cid}/tailor", json={"posting_id": pid, "use_ai": False}).json()
    resume = next(m for m in mats if m["kind"] == "tailored_resume")
    app = client.post(f"/api/candidates/{cid}/applications", json={"posting_id": pid}).json()
    assert app["status"] == "draft" and app["phase"] == "shortlisted"
    r = client.patch(f"/api/applications/{app['id']}", json={"material_id": resume["id"], "status": "submitted"})
    assert r.status_code == 422  # unapproved materials cannot be used externally
    assert client.post(f"/api/materials/{resume['id']}/approve").status_code == 200
    export = client.get(f"/api/materials/{resume['id']}/export", params={"format": "pdf"})
    assert export.status_code == 200 and "DRAFT" not in export.headers["content-disposition"]
    r = client.patch(f"/api/applications/{app['id']}", json={"material_id": resume["id"], "status": "submitted"})
    assert r.status_code == 422 and "Confirm the submission" in r.json()["detail"]  # opening the page is not applying
    r = client.patch(f"/api/applications/{app['id']}", json={"material_id": resume["id"], "status": "submitted",
                                                            "submission": {"method": "employer_site"}})
    assert r.status_code == 200 and r.json()["applied_at"] and r.json()["submission"]["method"] == "employer_site"
    client.patch(f"/api/applications/{app['id']}", json={"status": "screening_requested"})
    analytics = client.get(f"/api/candidates/{cid}/analytics").json()
    assert analytics["recruiter_response_rate"]["value"] == 1.0
    assert analytics["offer_conversion_rate"]["value"] is None  # no interviews yet: missing, not zero
    assert analytics["offer_conversion_rate"]["note"]
    auto = client.get(f"/api/applications/{app['id']}/autofill").json()
    assert auto["fields"]["work_authorizations"] == [{"country": "US", "status": "citizen"}]


def test_settings_validation(client: TestClient) -> None:
    bad = client.put("/api/settings/matching.weights", json={"mandatory_skills": 0.9, "experience": 0.25,
                                                             "seniority": 0.15, "domain": 0.1, "preferred_skills": 0.1})
    assert bad.status_code == 422
    ok = client.put("/api/settings/priority.thresholds", json={"apply_now": 90, "review": 75, "consider": 50})
    assert ok.status_code == 200
    assert client.put("/api/settings/nope", json=1).status_code == 422


def test_watchlist_source_validation_and_bulk_import(client: TestClient) -> None:
    r = client.post("/api/companies", json={"name": "Acme", "sources": [{"kind": "greenhouse", "board_token": "../x"}]})
    assert r.status_code == 422
    r = client.post("/api/companies", json={"name": "Acme", "sources": [{"kind": "rss", "feed_url": "http://127.0.0.1/feed"}]})
    assert r.status_code == 422  # SSRF-protected
    csv_data = "name,ats,board,priority\nAcme,greenhouse,acme,2\nBeta,lever,beta,1\nBad,,,\n,lever,x,1\n"
    res = client.post("/api/companies/import", files={"file": ("w.csv", csv_data.encode())}).json()
    assert res["companies_created"] == 3 and res["sources_added"] == 2 and len(res["errors"]) == 1
    again = client.post("/api/companies/import", files={"file": ("w.csv", csv_data.encode())}).json()
    assert again["companies_created"] == 0 and again["sources_added"] == 0


def test_collector_failure_does_not_crash_and_marks_health(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.adapters import ats

    async def boom(self, source, http):  # type: ignore[no-untyped-def]
        raise RuntimeError("adapter exploded")

    monkeypatch.setattr(ats.GreenhouseAdapter, "fetch", boom)
    comp = client.post("/api/companies", json={"name": "Acme", "sources": [{"kind": "greenhouse", "board_token": "acme"}]}).json()
    sid = comp["sources"][0]["id"]
    r = client.post(f"/api/sources/{sid}/run").json()
    assert r["status"] == "failed" and "exploded" in r["error"]
    src = next(s for s in client.get("/api/sources").json() if s["id"] == sid)
    assert src["status"] == "degraded" and src["consecutive_failures"] == 1 and src["next_poll_at"]
    assert client.get("/api/system/health").status_code == 200


def test_candidate_isolation_in_password_mode(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(get_settings(), "auth_mode", "password")
    assert client.get("/api/candidates").status_code == 401
    assert client.post("/api/auth/register", json={"email": "a@example.com", "password": "password-one"}).status_code == 201
    assert client.post("/api/auth/register", json={"email": "b@example.com", "password": "password-two"}).status_code == 403
    client.post("/api/auth/login", json={"email": "a@example.com", "password": "password-one"})
    client.post("/api/auth/users", json={"email": "b@example.com", "password": "password-two"})
    cid = client.post("/api/candidates", json={"label": "A's profile"}).json()["id"]
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login", json={"email": "b@example.com", "password": "wrong-password"}).status_code == 401
    client.post("/api/auth/login", json={"email": "b@example.com", "password": "password-two"})
    assert client.get(f"/api/candidates/{cid}").status_code == 404
    assert client.get(f"/api/candidates/{cid}/applications").status_code == 404
    assert client.get("/api/jobs", params={"candidate_id": cid}).status_code == 404
    assert client.get("/api/candidates").json() == []
    assert client.post("/api/companies", json={"name": "X"}).status_code == 403  # watchlist edits are admin-only


def test_cross_origin_writes_rejected(client: TestClient) -> None:
    r = client.post("/api/candidates", json={"label": "x"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_local_mode_refuses_public_bind(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    s = get_settings()
    monkeypatch.setattr(s, "host", "0.0.0.0")
    with pytest.raises(RuntimeError):
        s.validate_runtime()


def test_resume_upload_review_and_apply(client: TestClient) -> None:
    cid = client.post("/api/candidates", json={"label": "Me", "timezone": "Europe/Berlin"}).json()["id"]
    text = (b"Sam Example\nSoftware Engineer\nsam@example.com\n\nExperience\nBackend Engineer, Acme   2019 - Present\n"
            b"- Built Go services with gRPC and PostgreSQL\n\nSkills\nGo, gRPC, PostgreSQL\n")
    doc = client.post(f"/api/candidates/{cid}/documents", params={"fill_profile": False},
                      files={"file": ("cv.txt", text)}).json()
    assert doc["review_status"] == "pending" and doc["autofill"] is None and doc["extraction"]["experiences"]
    cand = client.get(f"/api/candidates/{cid}").json()
    assert cand["skills"] == []  # nothing is used until reviewed
    res = client.post(f"/api/candidates/{cid}/documents/{doc['id']}/apply",
                      json={"skills": [0, 1], "experiences": [0], "profile_fields": ["full_name"],
                            "create_resume_version": "Backend"}).json()
    assert res["added_skills"] == 2 and res["added_experiences"] == 1
    assert res["candidate"]["full_name"] == "Sam Example"
    assert all(s["approved"] for s in res["candidate"]["skills"])
    original = client.get(f"/api/candidates/{cid}/documents/{doc['id']}/original")
    assert original.content == text  # original preserved byte-for-byte
    bad = client.post(f"/api/candidates/{cid}/documents", files={"file": ("cv.pdf", b"nope")})
    assert bad.status_code == 422


def test_manual_text_import(client: TestClient) -> None:
    cid = client.post("/api/candidates", json={"label": "Me", "work_arrangements": ["remote"]}).json()["id"]
    r = client.post("/api/jobs/import", json={"candidate_id": cid, "title": "Senior Python Engineer", "company": "Imported Co",
                                              "description": "Requirements\n- Python\n- AWS", "location": "Remote - US"})
    assert r.status_code == 201
    pid = r.json()["posting_id"]
    detail = client.get(f"/api/jobs/{pid}", params={"candidate_id": cid}).json()
    assert detail["freshness"]["discovery_class"] == "manual" and detail["match"] is not None


def test_migrations_match_models(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """`alembic upgrade head` produces exactly the schema the models declare."""
    from pathlib import Path

    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext

    from app.db import Base, make_engine

    url = f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    eng = make_engine(url)
    with eng.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    eng.dispose()
    assert diff == []


def test_feed_new_since_last_visit(client: TestClient, seeded: dict) -> None:  # type: ignore[type-arg]
    from datetime import UTC, datetime

    cid = seeded["candidate_id"]
    last_visit = datetime.now(UTC).isoformat()
    before = client.get("/api/jobs", params={"candidate_id": cid, "count_new_since": last_visit}).json()
    assert before["new_count"] == 0 and before["total"] > 0
    assert client.get("/api/jobs", params={"candidate_id": cid}).json()["new_count"] is None

    client.post("/api/demo/simulate", json={"action": "new"})
    after = client.get("/api/jobs", params={"candidate_id": cid, "count_new_since": last_visit}).json()
    assert after["new_count"] == 1 and after["total"] == before["total"] + 1
    only_new = client.get("/api/jobs", params={"candidate_id": cid, "since": last_visit}).json()
    assert only_new["total"] == 1
    # A time without a zone is read as UTC.
    naive = client.get("/api/jobs", params={"candidate_id": cid, "since": last_visit.replace("+00:00", "")}).json()
    assert naive["total"] == 1


CV = b"""Jordan Sample
Senior Backend Engineer
jordan@example.com | +1 555 010 2000 | github.com/jsample

Summary
Backend engineer focused on data-intensive Python services.

Experience
Senior Backend Engineer, Example Corp    Jan 2021 - Present
- Built Kafka pipelines in Python processing 3 million events per day
Software Engineer at Sample Labs   06/2017 - 12/2020
- Developed REST APIs with Django and Redis

Skills
Python, Kafka, PostgreSQL, Django, Redis

Education
B.S. Computer Science, Example State University
"""


def test_uploading_a_cv_creates_a_completed_profile(client: TestClient) -> None:
    r = client.post("/api/candidates/from-resume", data={"timezone": "America/Chicago"},
                    files={"file": ("cv.txt", CV, "text/plain")})
    assert r.status_code == 201, r.text
    body = r.json()
    c, fill = body["candidate"], body["autofill"]
    assert c["label"] == "Jordan Sample" and c["full_name"] == "Jordan Sample"
    assert c["headline"] == "Senior Backend Engineer" and c["timezone"] == "America/Chicago"
    assert c["contact"]["email"] == "jordan@example.com" and c["years_experience"] > 5
    assert c["desired_roles"] == ["Senior Backend Engineer"] and c["target_seniority"] == ["senior"]
    skills = {s["skill"].lower() for s in c["skills"]}
    assert {"python", "kafka", "postgresql"} <= skills and all(s["approved"] for s in c["skills"])
    assert len(c["experiences"]) == 2 and all(e["approved"] for e in c["experiences"])
    assert fill["created_resume_version"] == "Main resume" and body["review_status"] == "applied"
    # Never read from a CV: work authorization stays empty and is listed as still needed.
    assert c["work_authorizations"] == [] and fill["still_needed"] == ["work_authorization"]
    versions = client.get(f"/api/candidates/{c['id']}/resume-versions").json()
    assert len(versions) == 1 and versions[0]["category"] == "backend" and len(versions[0]["experience_ids"]) == 2
    bad = client.post("/api/candidates/from-resume", files={"file": ("cv.pdf", b"nope")})
    assert bad.status_code == 422
    assert len(client.get("/api/candidates").json()) == 1  # a failed upload creates no profile


def test_cv_upload_keeps_what_you_entered_and_never_duplicates(client: TestClient) -> None:
    cid = client.post("/api/candidates", json={"label": "Mine", "headline": "Data Engineer"}).json()["id"]
    client.post(f"/api/candidates/{cid}/skills", json={"skill": "Python", "years": 7})
    first = client.post(f"/api/candidates/{cid}/documents", files={"file": ("cv.txt", CV)}).json()
    c = first["candidate"]
    assert c["headline"] == "Data Engineer" and c["label"] == "Mine"  # typed values win
    assert "headline" not in first["autofill"]["filled_fields"] and c["full_name"] == "Jordan Sample"
    python = [s for s in c["skills"] if s["skill"].lower() == "python"]
    assert len(python) == 1 and python[0]["years"] == 7
    second = client.post(f"/api/candidates/{cid}/documents", files={"file": ("cv-v2.txt", CV)}).json()
    assert second["autofill"]["added_skills"] == 0 and second["autofill"]["added_experiences"] == 0
    assert second["autofill"]["created_resume_version"] is None
    assert len(second["candidate"]["experiences"]) == 2
