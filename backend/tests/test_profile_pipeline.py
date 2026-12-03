"""Phase 1: CV to profile pipeline, legacy CVs, validation and readiness."""
from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.test_api import CV


@pytest.fixture
def client(engine) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    with TestClient(create_app(start_scheduler=False)) as c:
        yield c


def _legacy(client: TestClient) -> tuple[int, int]:
    """A profile with a CV stored the old way: extracted, but never applied."""
    cid = client.post("/api/candidates", json={"label": "Ricky", "headline": "Typed by hand"}).json()["id"]
    doc = client.post(f"/api/candidates/{cid}/documents", params={"fill_profile": False},
                      files={"file": ("old-cv.txt", CV)}).json()
    assert doc["review_status"] == "pending"
    return cid, doc["id"]


def test_legacy_cv_fills_the_profile_in_one_step_and_only_once(client: TestClient) -> None:
    cid, doc_id = _legacy(client)
    before = client.get(f"/api/candidates/{cid}/readiness").json()
    pending = before["pending_document"]
    assert (pending["id"], pending["filename"], pending["experiences"]) == (doc_id, "old-cv.txt", 2)
    assert pending["skills"] >= 5
    assert not before["ready"]

    r = client.post(f"/api/candidates/{cid}/documents/{doc_id}/fill")
    assert r.status_code == 200, r.text
    c = r.json()["candidate"]
    assert c["headline"] == "Typed by hand"  # manual edit preserved
    assert len([s for s in c["skills"] if s["approved"]]) == pending["skills"] and len(c["experiences"]) == 2
    assert client.post(f"/api/candidates/{cid}/documents/{doc_id}/fill").status_code == 409
    apply_again = client.post(f"/api/candidates/{cid}/documents/{doc_id}/apply", json={"experiences": [0, 1]})
    assert apply_again.status_code == 409  # no duplicate roles via the old path either

    after = client.get(f"/api/candidates/{cid}/readiness").json()
    done = {k["key"]: k["done"] for k in after["checks"]}
    assert done["skills"] and done["experience"] and done["master_resume"]
    assert not done["work_authorization"] and after["pending_document"] is None
    client.patch(f"/api/candidates/{cid}", json={"work_authorizations": [{"country": "US", "status": "citizen"}],
                                                 "desired_roles": ["Backend Engineer"], "target_seniority": ["senior"]})
    assert client.get(f"/api/candidates/{cid}/readiness").json()["ready"]


def test_manual_apply_never_duplicates_roles(client: TestClient) -> None:
    cid, doc_id = _legacy(client)
    client.post(f"/api/candidates/{cid}/experiences",
                json={"company": "Example Corp", "title": "Senior Backend Engineer", "approved": True})
    r = client.post(f"/api/candidates/{cid}/documents/{doc_id}/apply", json={"experiences": [0, 1]}).json()
    assert r["added_experiences"] == 1  # Example Corp role already existed


def test_unreadable_cv_creates_nothing(client: TestClient) -> None:
    r = client.post("/api/candidates/from-resume", files={"file": ("blank.txt", b"\n\n   \n")})
    assert r.status_code == 422 and "Nothing could be read" in r.json()["detail"]
    assert client.get("/api/candidates").json() == []


def test_thin_cv_warns_and_makes_no_empty_master_resume(client: TestClient) -> None:
    cid = client.post("/api/candidates", json={"label": "Me"}).json()["id"]
    r = client.post(f"/api/candidates/{cid}/documents", files={"file": ("cv.txt", b"Pat Lee\nSkills\nPython, Go\n")}).json()
    fill = r["autofill"]
    assert fill["created_resume_version"] is None  # no approved experience to put in it
    assert any("No dated jobs" in w for w in fill["warnings"]) and any("Only 2 skills" in w for w in fill["warnings"])
    assert client.get(f"/api/candidates/{cid}/resume-versions").json() == []


def test_a_stored_cv_is_re_read_with_the_current_reader(client: TestClient) -> None:
    from app.db import session_scope
    from app.models import ResumeDocument

    cid, doc_id = _legacy(client)
    with session_scope() as s:  # what an older reader stored: a wrapped bullet line taken for a job title
        d = s.get(ResumeDocument, doc_id)
        assert d is not None
        d.extraction = {**d.extraction, "experiences": [
            {"company": "Example Corp", "title": "processing 3 million events per day.", "start_date": "2021-01",
             "end_date": None, "is_current": True, "bullets": [], "technologies": [], "location": None}]}
    c = client.post(f"/api/candidates/{cid}/documents/{doc_id}/fill").json()["candidate"]
    assert sorted(e["title"] for e in c["experiences"]) == ["Senior Backend Engineer", "Software Engineer"]
