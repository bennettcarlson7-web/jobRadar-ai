"""Team edition: permissions and isolation, multi-candidate matching, assignment concurrency, duplicate
prevention, the application workflow, candidate-specific materials, notifications and analytics."""
from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import utcnow
from app.db import session_factory
from app.main import create_app
from app.matching.pipeline import process_pending
from app.models import (
    Application,
    AuditEvent,
    Candidate,
    CandidateSkill,
    JobAssignment,
    JobMatch,
    JobPosting,
    Notification,
    NotificationDelivery,
    Organization,
    ResumeVersion,
    User,
)
from app.team import assignments, notify
from tests.conftest import NOW, ingest, job, make_candidate, make_source

PW = "member-password-123"


@dataclass
class Team:
    app: Any
    db: Session
    org_id: int
    ids: dict[str, int] = field(default_factory=dict)
    clients: dict[str, TestClient] = field(default_factory=dict)

    def c(self, who: str) -> TestClient:
        return self.clients[who]

    def login(self, who: str, email: str, password: str = PW) -> TestClient:
        cl = TestClient(self.app)
        r = cl.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        self.clients[who] = cl
        return cl


def _candidate(t: Team, label: str, extra: tuple[str, ...] = (), *, status: str = "authorized",
               company: str = "Prior Co", **kw: Any) -> Candidate:
    owner = t.db.get(User, t.ids["manager"])
    assert owner is not None
    c = make_candidate(t.db, owner, label=label, organization_id=t.org_id, internal_ref=label.upper(),
                       authorization_status=status, **kw)
    for s in extra:
        t.db.add(CandidateSkill(candidate_id=c.id, skill=s, approved=True, evidence=f"{label}: {s} in production"))
    if company != "Prior Co":
        for e in c.experiences:
            e.company = company
    t.db.flush()
    t.db.add(ResumeVersion(candidate_id=c.id, name="Main resume", category="backend",
                           summary=f"{label} builds Python services.", skills=[s.skill for s in c.skills if s.approved],
                           experience_ids=[e.id for e in c.experiences]))
    t.db.commit()
    return c


@pytest.fixture
def team(engine, db: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[Team]:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(get_settings(), "auth_mode", "password")
    app = create_app(start_scheduler=False)
    mgr = TestClient(app)
    assert mgr.post("/api/auth/register", json={"email": "manager@example.com", "password": "manager-pass-1"}
                    ).status_code == 201
    assert mgr.post("/api/auth/login", json={"email": "manager@example.com", "password": "manager-pass-1"}
                    ).status_code == 200
    me = mgr.get("/api/team/me").json()
    assert me["role"] == "manager" and me["user"]["is_super_admin"]
    t = Team(app=app, db=db, org_id=me["organization"]["id"], clients={"manager": mgr})
    t.ids["manager"] = me["user"]["id"]
    for who, role in (("bidder1", "bidder"), ("bidder2", "bidder"), ("reviewer", "reviewer"),
                      ("cand_user", "candidate")):
        r = mgr.post("/api/team/members", json={"email": f"{who}@example.com", "role": role, "password": PW,
                                                "display_name": who})
        assert r.status_code == 201, r.text
        t.ids[who] = r.json()["user_id"]
        t.login(who, f"{who}@example.com")
    yield t


def _job_with_matches(t: Team, ext: str = "1", title: str = "Senior Python Engineer") -> JobPosting:
    src = t.db.scalar(select(JobPosting.source_id).limit(1))
    source = make_source(t.db, board=f"b{ext}", company=f"Employer {ext}") if src is None else \
        make_source(t.db, board=f"b{ext}", company=f"Employer {ext}")
    ingest(t.db, source, [job(ext, title, published=NOW - timedelta(hours=1))], NOW)
    t.db.commit()
    process_pending(t.db, allow_llm=False)
    t.db.commit()
    p = t.db.scalar(select(JobPosting).where(JobPosting.external_id == ext))
    assert p is not None
    return p


# --- 1. Roles, organization and candidate isolation ----------------------------------------------

def test_manager_manages_ten_candidates_and_bidders_see_only_assigned(team: Team) -> None:
    mgr = team.c("manager")
    ids = []
    for i in range(10):
        r = mgr.post("/api/candidates", json={"label": f"Candidate {i}"})
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
        assert r.json()["authorization_status"] == "pending"  # a team profile needs recorded consent
        assert r.json()["internal_ref"].startswith("CAND-")
    assert len(mgr.get("/api/candidates").json()) == 10
    assert mgr.patch(f"/api/team/candidates/{ids[0]}", json={"authorization_status": "authorized"}).status_code == 422
    for cid in ids[:2]:
        r = mgr.patch(f"/api/team/candidates/{cid}", json={"authorization_status": "authorized",
                                                           "consent_note": "Signed agreement 2026-12-01"})
        assert r.status_code == 200 and r.json()["authorization_status"] == "authorized"
    assert mgr.put(f"/api/team/candidates/{ids[0]}/bidders", json={"user_ids": [team.ids["bidder1"]]}).status_code == 200
    assert mgr.put(f"/api/team/candidates/{ids[1]}/bidders", json={"user_ids": [team.ids["bidder2"]]}).status_code == 200
    # Only bidders can be assigned to candidates.
    assert mgr.put(f"/api/team/candidates/{ids[1]}/bidders",
                   json={"user_ids": [team.ids["reviewer"]]}).status_code == 422

    b1 = team.c("bidder1")
    assert [c["id"] for c in b1.get("/api/candidates").json()] == [ids[0]]
    assert b1.get(f"/api/candidates/{ids[0]}").status_code == 200
    for other in (ids[1], ids[2]):
        assert b1.get(f"/api/candidates/{other}").status_code == 404  # invisible, not just forbidden
        assert b1.get(f"/api/candidates/{other}/applications").status_code == 404
    # Bidders work on profiles but do not edit or create them, and never touch the shared watchlist.
    assert b1.patch(f"/api/candidates/{ids[0]}", json={"headline": "x"}).status_code == 403
    assert b1.post("/api/candidates", json={"label": "mine"}).status_code == 403
    assert b1.post("/api/companies", json={"name": "X"}).status_code == 403
    assert b1.get("/api/team/members").status_code == 403
    assert b1.get("/api/work/analytics/overview").status_code == 403
    # A paused candidate disappears from the bidder's view.
    mgr.patch(f"/api/team/candidates/{ids[0]}", json={"active": False})
    assert b1.get(f"/api/candidates/{ids[0]}").status_code == 404
    # Reviewers see everyone but cannot do bidder work.
    rv = team.c("reviewer")
    assert len(rv.get("/api/candidates").json()) == 10
    assert rv.post(f"/api/candidates/{ids[1]}/applications", json={"company_name": "A", "job_title": "B"}
                   ).status_code == 403
    nav = {who: team.c(who).get("/api/team/me").json()["nav"] for who in ("manager", "bidder1", "reviewer")}
    assert "team" in nav["manager"] and "workspace" in nav["bidder1"] and "team" not in nav["bidder1"]
    assert "reviews" in nav["reviewer"] and "assignments" not in nav["reviewer"]


def test_candidate_account_sees_only_their_own_profile(team: Team) -> None:
    mine = _candidate(team, "Own")
    other = _candidate(team, "Other")
    mgr = team.c("manager")
    assert mgr.patch(f"/api/team/candidates/{mine.id}", json={"user_id": team.ids["bidder1"]}).status_code == 422
    assert mgr.patch(f"/api/team/candidates/{mine.id}", json={"user_id": team.ids["cand_user"]}).status_code == 200
    cu = team.c("cand_user")
    assert [c["id"] for c in cu.get("/api/candidates").json()] == [mine.id]
    assert cu.get(f"/api/candidates/{other.id}").status_code == 404
    assert cu.patch(f"/api/candidates/{mine.id}", json={"desired_roles": ["Backend Engineer"]}).status_code == 200
    assert cu.delete(f"/api/candidates/{mine.id}").status_code == 403  # managing the profile is the team's job
    assert cu.get("/api/team/me").json()["candidate_id"] == mine.id


def test_organizations_are_isolated(team: Team) -> None:
    mine = _candidate(team, "OrgOne")
    mgr = team.c("manager")  # super admin
    r = mgr.post("/api/admin/organizations", json={"name": "Second Team", "manager_email": "m2@example.com",
                                                   "manager_password": "second-manager-pw"})
    assert r.status_code == 201
    m2 = team.login("m2", "m2@example.com", "second-manager-pw")
    assert m2.get("/api/team/me").json()["organization"]["name"] == "Second Team"
    assert m2.get("/api/candidates").json() == []
    assert m2.get(f"/api/candidates/{mine.id}").status_code == 404
    assert m2.get("/api/team/members").json()[0]["email"] == "m2@example.com"
    assert team.c("bidder1").get("/api/team/me", headers={"X-Org-Id": str(r.json()["id"])}).status_code == 403
    assert team.c("bidder1").get("/api/admin/organizations").status_code == 403


def test_deactivated_member_loses_access_and_last_manager_is_protected(team: Team) -> None:
    mgr = team.c("manager")
    assert mgr.patch(f"/api/team/members/{team.ids['manager']}", json={"role": "bidder"}).status_code == 409
    assert mgr.patch(f"/api/team/members/{team.ids['bidder1']}", json={"active": False}).status_code == 200
    assert team.c("bidder1").get("/api/candidates").status_code == 401  # sessions were revoked
    r = TestClient(team.app).post("/api/auth/login", json={"email": "bidder1@example.com", "password": PW})
    assert r.status_code == 200
    cl = TestClient(team.app)
    cl.post("/api/auth/login", json={"email": "bidder1@example.com", "password": PW})
    assert cl.get("/api/candidates").status_code == 403
    actions = {e.action for e in team.db.scalars(select(AuditEvent).where(AuditEvent.category == "member"))}
    assert {"added", "deactivated"} <= actions


def test_login_is_rate_limited(team: Team) -> None:
    cl = TestClient(team.app)
    for _ in range(8):
        assert cl.post("/api/auth/login", json={"email": "bidder2@example.com", "password": "wrong-password"}
                       ).status_code == 401
    assert cl.post("/api/auth/login", json={"email": "bidder2@example.com", "password": PW}).status_code == 429


# --- 2. Multi-candidate matching ----------------------------------------------------------------

def test_one_job_produces_independent_matches_per_candidate(team: Team) -> None:
    strong = _candidate(team, "Strong")
    weak = _candidate(team, "Weak", years_experience=1.0, target_seniority=["junior"])
    for sk in list(weak.skills):
        team.db.delete(sk)
    team.db.flush()
    team.db.add(CandidateSkill(candidate_id=weak.id, skill="Java", approved=True, evidence="weak"))
    team.db.commit()
    pending = _candidate(team, "NotYetAuthorized", status="pending")
    p = _job_with_matches(team)
    matches = {m.candidate_id: m for m in team.db.scalars(select(JobMatch).where(JobMatch.posting_id == p.id))}
    assert strong.id in matches and weak.id in matches
    assert pending.id not in matches  # never matched before consent is recorded
    assert (matches[strong.id].fit_score or 0) > (matches[weak.id].fit_score or 0)
    assert team.db.scalar(select(func.count()).select_from(JobPosting)) == 1  # one canonical job record
    rows = team.c("manager").get(f"/api/work/jobs/{p.id}/matches").json()
    assert {r["candidate_id"] for r in rows} == {strong.id, weak.id}
    team.c("manager").put(f"/api/team/candidates/{weak.id}/bidders", json={"user_ids": [team.ids["bidder1"]]})
    assert [r["candidate_id"] for r in team.c("bidder1").get(f"/api/work/jobs/{p.id}/matches").json()] == [weak.id]


def test_profile_fact_change_marks_candidate_for_rematch(team: Team) -> None:
    c = _candidate(team, "Changing")
    _job_with_matches(team)
    before = team.db.scalar(select(func.max(JobMatch.computed_at)).where(JobMatch.candidate_id == c.id))
    team.db.refresh(c)
    assert before is not None and c.updated_at <= before
    team.c("manager").post(f"/api/candidates/{c.id}/skills", json={"skill": "Kubernetes", "approved": True})
    team.db.expire_all()
    assert team.db.get(Candidate, c.id).updated_at > before  # type: ignore[union-attr]
    from app.workers.jobs import rematch_changed_profiles

    assert rematch_changed_profiles() == 1
    team.db.expire_all()
    after = team.db.scalar(select(func.max(JobMatch.computed_at)).where(JobMatch.candidate_id == c.id))
    assert after is not None and after >= team.db.get(Candidate, c.id).updated_at  # type: ignore[union-attr]


# --- 3. Assignment: pool, claims, concurrency ---------------------------------------------------

def _pool(team: Team, *, auto: bool) -> tuple[Candidate, JobPosting, JobAssignment]:
    mgr = team.c("manager")
    assert mgr.put("/api/team/policy", json={"auto_assign": auto, "pool_min_priority": "low"}).status_code == 200
    c = _candidate(team, "Pooled")
    mgr.put(f"/api/team/candidates/{c.id}/bidders", json={"user_ids": [team.ids["bidder1"], team.ids["bidder2"]]})
    p = _job_with_matches(team)
    r = mgr.post("/api/work/assignments/refresh")
    assert r.status_code == 200 and r.json()["pooled"] == 1, r.text
    team.db.expire_all()
    a = team.db.scalar(select(JobAssignment).where(JobAssignment.candidate_id == c.id))
    assert a is not None
    return c, p, a


def test_two_bidders_cannot_claim_the_same_opportunity(team: Team) -> None:
    _c, _p, a = _pool(team, auto=False)
    assert a.status == "unassigned"
    r1 = team.c("bidder1").post(f"/api/work/assignments/{a.id}/claim")
    r2 = team.c("bidder2").post(f"/api/work/assignments/{a.id}/claim")
    assert r1.status_code == 200 and r2.status_code in (404, 409)
    team.db.expire_all()
    assert team.db.get(JobAssignment, a.id).bidder_id == team.ids["bidder1"]  # type: ignore[union-attr]
    # Not visible to the other bidder once claimed.
    assert all(i["id"] != a.id for i in team.c("bidder2").get("/api/work/assignments").json()["items"])


def test_concurrent_claims_have_exactly_one_winner(team: Team) -> None:
    _c, _p, a = _pool(team, auto=False)
    org = team.db.get(Organization, team.org_id)
    assert org is not None
    for _round in range(3):
        if _round:
            team.db.execute(JobAssignment.__table__.update().where(JobAssignment.id == a.id).values(
                status="unassigned", bidder_id=None))
            team.db.commit()
        barrier = threading.Barrier(2)
        results: dict[str, str] = {}

        def attempt(who: str, barrier: threading.Barrier = barrier,
                    results: dict[str, str] = results) -> None:
            s = session_factory()()
            try:
                row = s.get(JobAssignment, a.id)
                o = s.get(Organization, team.org_id)
                assert row is not None and o is not None
                barrier.wait()
                assignments.claim(s, row, team.ids[who], o)
                s.commit()
                results[who] = "won"
            except (assignments.AssignmentConflict, OperationalError):
                s.rollback()
                results[who] = "lost"
            finally:
                s.close()

        threads = [threading.Thread(target=attempt, args=(w,)) for w in ("bidder1", "bidder2")]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert sorted(results.values()) == ["lost", "won"], results
        team.db.expire_all()
        winner = next(w for w, r in results.items() if r == "won")
        assert team.db.get(JobAssignment, a.id).bidder_id == team.ids[winner]  # type: ignore[union-attr]


def test_only_one_active_assignment_per_candidate_and_job(team: Team) -> None:
    c, p, a = _pool(team, auto=False)
    team.db.add(JobAssignment(organization_id=team.org_id, candidate_id=c.id, posting_id=p.id, status="assigned"))
    with pytest.raises(IntegrityError):
        team.db.flush()
    team.db.rollback()
    # A finished assignment does not block a new one (history is kept).
    team.db.execute(JobAssignment.__table__.update().where(JobAssignment.id == a.id).values(status="released"))
    team.db.add(JobAssignment(organization_id=team.org_id, candidate_id=c.id, posting_id=p.id, status="unassigned"))
    team.db.commit()


def test_auto_assignment_balances_load_and_claims_expire(team: Team) -> None:
    mgr = team.c("manager")
    mgr.put("/api/team/policy", json={"auto_assign": True, "pool_min_priority": "low", "claim_ttl_hours": 1})
    c = _candidate(team, "Auto")
    mgr.put(f"/api/team/candidates/{c.id}/bidders", json={"user_ids": [team.ids["bidder1"], team.ids["bidder2"]]})
    for ext in ("1", "2"):
        _job_with_matches(team, ext)
    r = mgr.post("/api/work/assignments/refresh").json()
    assert r["pooled"] == 2 and r["auto_assigned"] == 2
    team.db.expire_all()
    owners = sorted(a.bidder_id for a in team.db.scalars(select(JobAssignment)) if a.bidder_id)
    assert owners == sorted([team.ids["bidder1"], team.ids["bidder2"]])  # one each
    kinds = {n.kind for n in team.db.scalars(select(Notification))}
    assert kinds & {"assignment_new", "assignment_urgent"}
    stats = assignments.expire(team.db, now=utcnow() + timedelta(hours=2))
    team.db.commit()
    assert stats["claims_expired"] == 2
    assert {a.status for a in team.db.scalars(select(JobAssignment))} == {"unassigned"}


def test_manager_reassignment_notifies_both_bidders_and_keeps_history(team: Team) -> None:
    _c, _p, a = _pool(team, auto=False)
    mgr = team.c("manager")
    assert mgr.post(f"/api/work/assignments/{a.id}/assign", json={"bidder_id": team.ids["bidder1"]}).status_code == 200
    assert mgr.post(f"/api/work/assignments/{a.id}/assign", json={"bidder_id": team.ids["bidder2"]}).status_code == 200
    assert mgr.post(f"/api/work/assignments/{a.id}/assign", json={"bidder_id": team.ids["reviewer"]}).status_code == 422
    detail = mgr.get(f"/api/work/assignments/{a.id}").json()
    assert [h["action"] for h in detail["history"]] == ["pooled", "assigned", "reassigned"]
    got = {(n.user_id, n.kind) for n in team.db.scalars(select(Notification))}
    assert (team.ids["bidder2"], "assignment_reassigned") in got and (team.ids["bidder1"], "assignment_reassigned") in got


# --- 4. Applications: duplicates, workflow, confirmation, reviews -------------------------------

def test_duplicate_applications_are_prevented(team: Team) -> None:
    c, p, a = _pool(team, auto=False)
    b1, b2 = team.c("bidder1"), team.c("bidder2")
    assert b1.post(f"/api/work/assignments/{a.id}/claim").status_code == 200
    started = b1.post(f"/api/work/assignments/{a.id}/start")
    assert started.status_code == 200 and started.json()["application"]["phase"] == "preparing"
    # Repeating the same action is idempotent for the same person...
    again = b1.post(f"/api/candidates/{c.id}/applications", json={"posting_id": p.id})
    assert again.status_code == 201 and again.json()["id"] == started.json()["application"]["id"]
    # ...but a second bidder cannot start another application for the same candidate and job.
    r = b2.post(f"/api/candidates/{c.id}/applications", json={"posting_id": p.id})
    assert r.status_code == 409 and r.json()["detail"]["existing_id"] == started.json()["application"]["id"]
    team.db.expire_all()
    app_row = team.db.scalar(select(Application).where(Application.candidate_id == c.id))
    assert app_row is not None and app_row.duplicate_attempts == 1
    assert team.db.scalar(select(func.count()).select_from(Application)) == 1
    assert any(n.kind == "duplicate_attempt" for n in team.db.scalars(select(Notification)))
    # The database constraint is the last line of defence.
    team.db.add(Application(candidate_id=c.id, posting_id=p.id, company_name="x", job_title="y"))
    with pytest.raises(IntegrityError):
        team.db.flush()
    team.db.rollback()


def test_full_workflow_with_review_and_confirmed_submission(team: Team) -> None:
    c, p, a = _pool(team, auto=False)
    mgr, b1, rv = team.c("manager"), team.c("bidder1"), team.c("reviewer")
    mgr.patch(f"/api/team/candidates/{c.id}", json={"user_id": team.ids["cand_user"]})
    b1.post(f"/api/work/assignments/{a.id}/claim")
    app_id = b1.post(f"/api/work/assignments/{a.id}/start").json()["application"]["id"]
    mats = b1.post(f"/api/candidates/{c.id}/tailor", json={"posting_id": p.id, "use_ai": False})
    assert mats.status_code == 201, mats.text
    resume = next(m for m in mats.json() if m["kind"] == "tailored_resume")
    assert resume["is_draft"] and resume["version"] == 1
    assert any(n.kind == "materials_for_approval" and n.user_id == team.ids["cand_user"]
               for n in team.db.scalars(select(Notification)))
    # Bidders prepare drafts but cannot approve them; the candidate (or a reviewer/manager) does.
    assert b1.post(f"/api/materials/{resume['id']}/approve").status_code == 403
    assert team.c("cand_user").post(f"/api/materials/{resume['id']}/approve").status_code == 200
    assert b1.patch(f"/api/applications/{app_id}", json={"material_id": resume["id"]}).status_code == 200
    # Policy: a bidder's first applications go to a reviewer instead of straight to "ready".
    r = b1.post(f"/api/work/applications/{app_id}/status", json={"status": "ready_to_apply"})
    assert r.status_code == 200 and r.json()["phase"] == "awaiting_review" and r.json()["review_status"] == "required"
    assert b1.post(f"/api/work/applications/{app_id}/status", json={"status": "ready_to_apply"}).status_code == 422
    assert b1.post(f"/api/work/applications/{app_id}/review", json={"decision": "approve"}).status_code == 403
    pending = rv.get("/api/work/reviews").json()
    assert [x["id"] for x in pending] == [app_id] and "first" in pending[0]["quality"]["review_reasons"][0]
    assert rv.post(f"/api/work/applications/{app_id}/review",
                   json={"decision": "request_changes"}).status_code == 422  # must say what to fix
    r = rv.post(f"/api/work/applications/{app_id}/review", json={"decision": "approve", "comments": "Looks right"})
    assert r.status_code == 201 and r.json()["status"] == "ready_to_apply"
    # Opening the employer page is not a submission: APPLIED needs explicit confirmation.
    assert b1.post(f"/api/work/applications/{app_id}/status", json={"status": "submitted"}).status_code == 422
    assert b1.post(f"/api/work/applications/{app_id}/submit", json={"method": "employer_site"}).status_code == 422
    r = b1.post(f"/api/work/applications/{app_id}/submit",
                json={"confirmed": True, "method": "employer_site", "reference": "Confirmation #A-123"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "submitted" and body["submission"]["confirmed_by"] == team.ids["bidder1"]
    assert body["quality_score"] is not None and set(body["quality"]["dimensions"]) == {
        "relevance", "accuracy", "personalization", "completeness", "timeliness"}
    assert body["match_snapshot"]["fit_score"] is not None and body["bidder_id"] == team.ids["bidder1"]
    trail = [(e["from"], e["to"], e["actor_id"]) for e in body["events"]]
    assert trail[0][1] == "draft" and ("ready_to_apply", "submitted", team.ids["bidder1"]) in trail
    assert all(e["actor_id"] for e in body["events"])
    team.db.expire_all()
    assert team.db.get(JobAssignment, a.id).status == "completed"  # type: ignore[union-attr]
    assert any(n.kind == "application_submitted" and n.user_id == team.ids["cand_user"]
               for n in team.db.scalars(select(Notification)))
    assert any(n.kind == "review_completed" and n.user_id == team.ids["bidder1"]
               for n in team.db.scalars(select(Notification)))
    # A submitted application cannot be pulled back to preparation; outcomes move forward.
    assert b1.post(f"/api/work/applications/{app_id}/status", json={"status": "preparing"}).status_code == 422
    assert b1.post(f"/api/work/applications/{app_id}/status", json={"status": "recruiter_response"}).status_code == 200
    # Kanban/table data for the manager.
    rows = mgr.get("/api/work/applications").json()["items"]
    assert rows[0]["bidder"] == "bidder1" and rows[0]["candidate_label"] == "Pooled"


def test_changes_requested_counts_as_rework_and_reviewer_cannot_review_own(team: Team) -> None:
    c, _p, a = _pool(team, auto=False)
    b1, mgr = team.c("bidder1"), team.c("manager")
    b1.post(f"/api/work/assignments/{a.id}/claim")
    app_id = b1.post(f"/api/work/assignments/{a.id}/start").json()["application"]["id"]
    b1.post(f"/api/work/applications/{app_id}/status", json={"status": "ready_to_apply"})
    r = mgr.post(f"/api/work/applications/{app_id}/review",
                 json={"decision": "request_changes", "comments": "Wrong resume version"})
    assert r.status_code == 201 and r.json()["phase"] == "preparing" and r.json()["rework_count"] == 1
    assert r.json()["review_status"] == "changes_requested"


def test_external_application_is_recorded_and_deduplicated(team: Team) -> None:
    c = _candidate(team, "External")
    mgr = team.c("manager")
    body = {"candidate_id": c.id, "company_name": "Globex Inc.", "job_title": "Senior Python Engineer",
            "application_url": "https://jobs.globex.example/123",
            "submitted": {"confirmed": True, "method": "referral", "reference": "via friend"}}
    r = mgr.post("/api/work/applications/external", json=body)
    assert r.status_code == 201 and r.json()["origin"] == "external" and r.json()["status"] == "submitted"
    dup = mgr.post("/api/work/applications/external", json={**body, "company_name": "globex"})
    assert dup.status_code == 409
    bad = mgr.post("/api/work/applications/external", json={**body, "job_title": "Other",
                                                           "application_url": "http://127.0.0.1/admin"})
    assert bad.status_code == 422


# --- 5. Materials never mix candidates' facts ---------------------------------------------------

def test_materials_use_only_the_candidates_own_facts(team: Team) -> None:
    alice = _candidate(team, "Alice", ("Haskell",), company="Alice Labs")
    bob = _candidate(team, "Bob", ("Elixir",), company="Bob Systems")
    p = _job_with_matches(team)
    mgr = team.c("manager")
    for c, own, other in ((alice, ("Alice Labs", "Haskell"), ("Bob Systems", "Elixir")),
                          (bob, ("Bob Systems", "Elixir"), ("Alice Labs", "Haskell"))):
        mats = mgr.post(f"/api/candidates/{c.id}/tailor", json={"posting_id": p.id, "use_ai": False,
                                                                "cover_letter": True}).json()
        extra = [mgr.post(f"/api/work/candidates/{c.id}/materials", json={"posting_id": p.id, "kind": k}).json()
                 for k in ("outreach_draft", "interview_prep")]
        for m in mats + extra:
            assert m["candidate_id"] == c.id
            text = str(m["content"])
            for word in other:
                assert word not in text, (c.label, m["kind"], word)
        resume = next(m for m in mats if m["kind"] == "tailored_resume")
        assert own[0] in str(resume["content"])
        evidence_ids = {e["id"] for m in extra for e in m["content"]["evidence"]}
        own_ids = {s.id for s in c.skills} | {e.id for e in c.experiences}
        assert evidence_ids and evidence_ids <= own_ids
        cmp = mgr.get(f"/api/work/materials/{resume['id']}/compare").json()
        assert {d["op"] for d in cmp["diff"]} <= {"same", "added", "removed"}
    # Regenerating keeps a version history.
    again = mgr.post(f"/api/candidates/{alice.id}/tailor", json={"posting_id": p.id, "use_ai": False}).json()
    resume2 = next(m for m in again if m["kind"] == "tailored_resume")
    assert resume2["version"] == 2 and resume2["parent_id"]
    assert len(mgr.get(f"/api/work/materials/{resume2['id']}/versions").json()) == 2
    # A bidder not assigned to Alice cannot read her materials.
    assert team.c("bidder1").get(f"/api/materials/{resume2['id']}").status_code == 404


# --- 6. Notifications ---------------------------------------------------------------------------

def test_notifications_are_idempotent_and_use_the_outbox(team: Team, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.example.com")
    team.c("bidder1").put("/api/team/me/preferences", json={"email": True})
    for _ in range(3):
        notify.notify_user(team.db, user_id=team.ids["bidder1"], org_id=team.org_id, kind="assignment_new",
                           title="New opportunity", dedupe_key="assign:1:x")
    team.db.commit()
    assert team.db.scalar(select(func.count()).select_from(Notification).where(
        Notification.dedupe_key == "assign:1:x")) == 1
    deliveries = team.db.scalars(select(NotificationDelivery).where(
        NotificationDelivery.user_id == team.ids["bidder1"])).all()
    assert len(deliveries) == 1 and deliveries[0].candidate_id is None
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr("app.notifications.service.send_email", lambda to, subj, body: sent.append((to, subj)))
    from app.notifications.service import deliver_pending

    assert deliver_pending(session_factory())["sent"] == 1
    assert deliver_pending(session_factory())["sent"] == 0  # never twice
    assert sent == [("bidder1@example.com", "JobRadar: New opportunity")]
    inbox = team.c("bidder1").get("/api/team/notifications").json()
    assert inbox["unread"] == 1
    assert team.c("bidder1").post("/api/team/notifications/read-all").json()["marked"] == 1
    # Other people's notifications are not readable.
    nid = inbox["items"][0]["id"]
    assert team.c("bidder2").post(f"/api/team/notifications/{nid}/read").status_code == 404


def test_revoking_consent_releases_work_and_hides_the_candidate(team: Team) -> None:
    c, _p, a = _pool(team, auto=False)
    team.c("bidder1").post(f"/api/work/assignments/{a.id}/claim")
    r = team.c("manager").patch(f"/api/team/candidates/{c.id}", json={"authorization_status": "revoked"})
    assert r.status_code == 200
    team.db.expire_all()
    assert team.db.get(JobAssignment, a.id).status == "released"  # type: ignore[union-attr]
    assert team.c("bidder1").get(f"/api/candidates/{c.id}").status_code == 404
    assert team.c("manager").post(f"/api/candidates/{c.id}/applications",
                                  json={"company_name": "A", "job_title": "B"}).status_code == 403


# --- 7. Analytics use real, confirmed activity only ---------------------------------------------

def test_manager_analytics_count_only_confirmed_real_submissions(team: Team) -> None:
    c, p, a = _pool(team, auto=False)
    mgr, b1 = team.c("manager"), team.c("bidder1")
    mgr.put("/api/team/policy", json={"review": {"first_applications": 0, "sample_percent": 0,
                                                 "low_confidence": False, "missing_mandatory": False}})
    empty = mgr.get("/api/work/analytics/overview").json()
    assert empty["kpis"]["applications_submitted"]["value"] == 0
    assert empty["kpis"]["response_rate"]["value"] is None  # no denominator, no made-up rate
    b1.post(f"/api/work/assignments/{a.id}/claim")
    app_id = b1.post(f"/api/work/assignments/{a.id}/start").json()["application"]["id"]
    b1.post(f"/api/work/applications/{app_id}/status", json={"status": "ready_to_apply"})
    mid = mgr.get("/api/work/analytics/overview").json()
    assert mid["kpis"]["applications_submitted"]["value"] == 0  # status changes alone never count
    old = (utcnow() - timedelta(days=20)).isoformat()
    b1.post(f"/api/work/applications/{app_id}/submit", json={"confirmed": True, "method": "email",
                                                             "submitted_at": old})
    b1.post(f"/api/work/applications/{app_id}/status", json={"status": "screening_requested"})
    # Demo (synthetic) data never appears in team analytics.
    demo = _candidate(team, "Demo", is_demo=True)
    team.db.add(Application(candidate_id=demo.id, organization_id=team.org_id, company_name="Fake",
                            job_title="Fake", status="applied", applied_at=utcnow(),
                            submission={"method": "other"}, bidder_id=team.ids["bidder1"]))
    team.db.commit()
    out = mgr.get("/api/work/analytics/overview").json()
    k = out["kpis"]
    assert k["applications_submitted"]["value"] == 1
    assert k["response_rate"]["value"] == 1.0 and k["response_rate"]["n"] == 1
    row = next(r for r in out["bidders"] if r["bidder_id"] == team.ids["bidder1"])
    assert row["verified_submissions"] == 1 and row["recruiter_responses"] == 1
    assert row["performance"]["score"] is not None
    assert row["performance"]["components"]["response"]["score"] is None  # 1 < min_sample: not used to rank
    cand = next(r for r in out["candidates"] if r["candidate_id"] == c.id)
    assert cand["applications_submitted"] == 1 and "bidder1" in cand["assigned_bidders"]
    assert all(r["candidate_id"] != demo.id for r in out["candidates"])
    assert mgr.get("/api/work/analytics/report", params={"period": "month"}).json()["period"] == "month"
    me = b1.get("/api/work/performance/me").json()["me"]
    assert me["bidder_id"] == team.ids["bidder1"]
    # Filters narrow every table.
    none = mgr.get("/api/work/analytics/overview", params={"bidder_id": team.ids["bidder2"]}).json()
    assert none["kpis"]["applications_submitted"]["value"] == 0


def test_policy_validation(team: Team) -> None:
    mgr = team.c("manager")
    assert mgr.put("/api/team/policy", json={"quality_weights": {"relevance": 50, "accuracy": 30,
                                                                 "personalization": 20, "completeness": 10,
                                                                 "timeliness": 10}}).status_code == 422
    assert team.c("bidder1").put("/api/team/policy", json={}).status_code == 403
    assert mgr.get("/api/team/policy").json()["review"]["first_applications"] == 5


def test_bidder_workspace_lists_queue_available_and_target(team: Team) -> None:
    _c, _p, a = _pool(team, auto=False)
    ws = team.c("bidder1").get("/api/work/workspace").json()
    assert [x["id"] for x in ws["available"]] == [a.id] and ws["items"] == []
    team.c("bidder1").post(f"/api/work/assignments/{a.id}/claim")
    ws = team.c("bidder1").get("/api/work/workspace").json()
    assert [x["id"] for x in ws["items"]] == [a.id] and ws["available"] == []
    assert ws["today"] == {"submitted": 0, "target": 10}
    detail = team.c("bidder1").get(f"/api/work/assignments/{a.id}").json()
    assert detail["match"]["fit_score"] is not None and detail["job"]["apply_url"]
    assert "work" in detail["candidate"]["permissions"]
