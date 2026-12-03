"""The team-edition migration keeps existing production data and can be rolled back."""
from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

BACKEND = Path(__file__).resolve().parents[1]


def _cfg(url: str) -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_migration_moves_existing_data_into_a_default_organization_and_rolls_back(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'm.db').as_posix()}"
    cfg = _cfg(url)
    command.upgrade(cfg, "b7c1e2d4a9f0")  # production revision before the team edition
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("INSERT INTO users (id, email, password_hash, is_admin, created_at) "
                       "VALUES (1, 'owner@example.com', 'x', 1, CURRENT_TIMESTAMP)"))
        c.execute(text("INSERT INTO candidates (id, owner_id, label, timezone, desired_roles, target_seniority, "
                       "industries, preferred_countries, work_arrangements, employment_types, work_authorizations, "
                       "required_technologies, excluded_technologies, excluded_companies, alert_min_priority, "
                       "digest_min_priority, channels, contact, is_demo, created_at, updated_at, role_tracks) "
                       "VALUES (1, 1, 'Ricky', 'UTC', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', "
                       "85, 70, '{}', '{}', 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, '[\"ic\"]')"))
        c.execute(text("INSERT INTO applications (id, candidate_id, company_name, job_title, status, recruiter, "
                       "created_at, updated_at) VALUES (1, 1, 'Acme', 'Engineer', 'recruiter_screening', '{}', "
                       "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"))
        c.execute(text("INSERT INTO application_events (application_id, from_status, to_status, at) "
                       "VALUES (1, 'applied', 'recruiter_screening', CURRENT_TIMESTAMP)"))
    command.upgrade(cfg, "head")
    with eng.connect() as c:
        org = c.execute(text("SELECT id, slug FROM organizations")).one()
        assert org.slug == "default"
        assert c.execute(text("SELECT role FROM organization_memberships WHERE user_id = 1")).scalar() == "manager"
        cand = c.execute(text("SELECT organization_id, authorization_status, active, label, internal_ref FROM candidates")).one()
        assert cand.internal_ref == "CAND-0001"
        assert cand.organization_id == org.id and cand.authorization_status == "authorized" and cand.active
        assert cand.label == "Ricky"  # existing data untouched
        a = c.execute(text("SELECT status, organization_id, origin FROM applications")).one()
        assert (a.status, a.organization_id, a.origin) == ("screening_requested", org.id, "external")
        assert c.execute(text("SELECT to_status FROM application_events")).scalar() == "screening_requested"
    command.downgrade(cfg, "b7c1e2d4a9f0")
    with eng.connect() as c:
        assert c.execute(text("SELECT status FROM applications")).scalar() == "recruiter_screening"
        assert c.execute(text("SELECT label FROM candidates")).scalar() == "Ricky"
        tables = {r[0] for r in c.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
        assert "organizations" not in tables and "job_assignments" not in tables
    eng.dispose()


def test_tracking_migration_maps_team_statuses_and_rolls_back(tmp_path: Path) -> None:
    """Team-edition data (c4e9a1f27b30) -> application tracking (d8f3b6a2c915) and back."""
    url = f"sqlite:///{(tmp_path / 't.db').as_posix()}"
    cfg = _cfg(url)
    command.upgrade(cfg, "c4e9a1f27b30")
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("INSERT INTO organizations (id, name, slug, settings, is_active, created_at) "
                       "VALUES (1, 'Team', 'team', '{}', 1, CURRENT_TIMESTAMP)"))
        c.execute(text("INSERT INTO users (id, email, password_hash, is_admin, created_at) "
                       "VALUES (1, 'owner@example.com', 'x', 1, CURRENT_TIMESTAMP)"))
        c.execute(text("INSERT INTO candidates (id, owner_id, label, timezone, desired_roles, target_seniority, "
                       "industries, preferred_countries, work_arrangements, employment_types, work_authorizations, "
                       "required_technologies, excluded_technologies, excluded_companies, alert_min_priority, "
                       "digest_min_priority, channels, contact, is_demo, created_at, updated_at, role_tracks, "
                       "organization_id, authorization_status, active) "
                       "VALUES (1, 1, 'Ricky', 'UTC', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', '[]', "
                       "85, 70, '{}', '{}', 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, '[\"ic\"]', 1, 'authorized', 1)"))
        for i, status in enumerate(("preparing", "awaiting_review", "applied", "screening", "offer", "rejected"), 1):
            c.execute(text("INSERT INTO applications (id, candidate_id, organization_id, company_name, job_title, "
                           "status, recruiter, origin, rework_count, duplicate_attempts, created_at, updated_at) "
                           f"VALUES ({i}, 1, 1, 'Co{i}', 'Engineer', '{status}', '{{}}', 'external', 0, 0, "
                           "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"))
        c.execute(text("INSERT INTO application_events (application_id, from_status, to_status, at) "
                       "VALUES (3, 'preparing', 'applied', CURRENT_TIMESTAMP)"))
        c.execute(text("INSERT INTO interviews (application_id, scheduled_at, kind) VALUES (4, CURRENT_TIMESTAMP, 'x')"))
    command.upgrade(cfg, "head")
    with eng.connect() as c:
        rows = c.execute(text("SELECT id, status, draft_stage, canonical_job_key, last_activity_at FROM applications "
                              "ORDER BY id")).all()
        assert [(r.status, r.draft_stage) for r in rows] == [
            ("draft", "preparing"), ("draft", "awaiting_review"), ("submitted", None),
            ("screening_requested", None), ("offer_received", None), ("rejected", None)]
        assert len({r.canonical_job_key for r in rows}) == 6 and all(r.last_activity_at for r in rows)
        ev = c.execute(text("SELECT from_status, to_status, candidate_id, organization_id FROM application_events")).one()
        assert (ev.from_status, ev.to_status, ev.candidate_id, ev.organization_id) == ("draft", "submitted", 1, 1)
        assert c.execute(text("SELECT to_status FROM application_status_history")).scalar() == "submitted"
        iv = c.execute(text("SELECT candidate_id, organization_id, status, stage FROM interviews")).one()
        assert (iv.candidate_id, iv.organization_id, iv.status, iv.stage) == (1, 1, "scheduled", "other")
        assert c.execute(text("SELECT label FROM candidates")).scalar() == "Ricky"
    command.downgrade(cfg, "c4e9a1f27b30")
    with eng.connect() as c:
        assert [r[0] for r in c.execute(text("SELECT status FROM applications ORDER BY id"))] == [
            "preparing", "awaiting_review", "applied", "screening", "offer", "rejected"]
        assert c.execute(text("SELECT count(*) FROM interviews")).scalar() == 1
        tables = {r[0] for r in c.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
        assert "email_messages" not in tables and "follow_up_tasks" not in tables
    eng.dispose()
