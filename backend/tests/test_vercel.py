"""Serverless hosting (Vercel): platform defaults, cron endpoints, polling events, Blob storage, demo state."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings, normalize_database_url
from app.main import create_app
from app.models import User

VERCEL_ENV = {
    "VERCEL": "1",
    "DATABASE_URL": "postgres://u:p@ep-x-pooler.neon.tech/db?sslmode=require",
    "VERCEL_PROJECT_PRODUCTION_URL": "jobradar-ai.vercel.app",
    "VERCEL_URL": "jobradar-ai-abc123.vercel.app",
    "BLOB_READ_WRITE_TOKEN": "vercel_blob_rw_test",
}


@pytest.fixture
def vercel_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for k, v in VERCEL_ENV.items():
        monkeypatch.setenv(k, v)
    # conftest pins these for the local test database; a real Vercel project would not set them.
    for k in ("JOBRADAR_DATABASE_URL", "JOBRADAR_DATA_DIR", "JOBRADAR_SCHEDULER_ENABLED", "JOBRADAR_ENV"):
        monkeypatch.delenv(k, raising=False)


def test_vercel_defaults_come_from_platform_variables(vercel_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBRADAR_AUTH_MODE", "password")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.on_vercel
    assert s.database_url == "postgresql+psycopg://u:p@ep-x-pooler.neon.tech/db?sslmode=require"
    assert s.scheduler_enabled is False and s.cookie_secure is True
    assert s.storage_backend == "vercel_blob"
    assert s.data_dir == Path("/tmp/jobradar")
    assert s.max_upload_bytes < 4_500_000  # below Vercel's request body limit
    assert "https://jobradar-ai.vercel.app" in s.cors_origins and "https://jobradar-ai-abc123.vercel.app" in s.cors_origins
    assert s.public_base_url == "https://jobradar-ai.vercel.app"
    assert s.env == "production" and not s.is_loopback_bind()
    s.validate_runtime()  # fully configured: no error


def test_vercel_refuses_unsafe_or_non_durable_configuration(vercel_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBRADAR_AUTH_MODE", "local")
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    with pytest.raises(RuntimeError) as exc:
        s.validate_runtime()
    msg = str(exc.value)
    assert "JOBRADAR_AUTH_MODE=password" in msg and "Postgres" in msg and "Blob" in msg


def test_explicit_settings_win_over_platform_variables(vercel_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBRADAR_DATABASE_URL", "postgresql+psycopg://explicit/db")
    monkeypatch.setenv("JOBRADAR_SCHEDULER_ENABLED", "true")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.database_url == "postgresql+psycopg://explicit/db"
    assert s.scheduler_enabled is True


def test_database_url_normalization() -> None:
    assert normalize_database_url("postgresql://a/b") == "postgresql+psycopg://a/b"
    assert normalize_database_url("postgresql+psycopg://a/b") == "postgresql+psycopg://a/b"
    assert normalize_database_url("sqlite:///x.db") == "sqlite:///x.db"


# --- API -----------------------------------------------------------------------------------------

@pytest.fixture
def client(engine) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    with TestClient(create_app(start_scheduler=False)) as c:
        yield c


def test_cron_endpoints_require_the_secret(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "cron_secret", None)
    assert client.get("/api/cron/collect").status_code == 503  # disabled until a secret is configured
    monkeypatch.setattr(settings, "cron_secret", SecretStr("s3cret-value-for-tests"))
    assert client.get("/api/cron/collect").status_code == 401
    assert client.get("/api/cron/collect", headers={"Authorization": "Bearer wrong"}).status_code == 401
    ok = {"Authorization": "Bearer s3cret-value-for-tests"}
    r = client.get("/api/cron/collect", headers=ok)
    assert r.status_code == 200, r.text
    assert r.json()["sources"] == 0 and "matching" in r.json() and "delivery" in r.json()
    assert client.get("/api/cron/maintenance", headers=ok).status_code == 200
    assert client.get("/api/cron/retention", headers=ok).status_code == 200


def test_cron_collect_polls_demo_sources_and_respects_the_source_cap(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.demo import simulate

    simulate("reset")
    assert client.post("/api/demo/seed").status_code == 200
    settings = get_settings()
    monkeypatch.setattr(settings, "cron_secret", SecretStr("s3cret-value-for-tests"))
    monkeypatch.setattr(settings, "tick_max_sources", 1)
    r = client.get("/api/cron/collect", headers={"Authorization": "Bearer s3cret-value-for-tests"})
    assert r.status_code == 200 and r.json()["sources"] <= 1


def test_events_polling_endpoint(client: TestClient, db: Session) -> None:
    from app.core.events import emit

    first = client.get("/api/events").json()
    assert first["transport"] == "sse" and first["events"] == []  # self-hosted: the UI uses the stream
    user = db.query(User).one()
    emit(db, "jobs.new", {"count": 2, "company": "Acme"})
    emit(db, "alert.new", {"title": "private"}, owner_id=user.id + 999)  # someone else's event
    db.commit()
    nxt = client.get(f"/api/events?since={first['cursor']}").json()
    assert [e["type"] for e in nxt["events"]] == ["jobs.new"]
    assert nxt["cursor"] > first["cursor"]  # advances past the invisible event too
    assert client.get(f"/api/events?since={nxt['cursor']}").json()["events"] == []


def test_events_report_polling_on_vercel(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERCEL", "1")
    assert client.get("/api/events").json()["transport"] == "poll"


# --- Storage -------------------------------------------------------------------------------------

class FakeBlob:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.access: list[str] = []

    def put_blob(self, pathname: str, body: bytes, *, access: str, **_: Any) -> None:
        self.access.append(access)
        self.objects[pathname] = bytes(body)

    def get_blob(self, pathname: str, *, access: str) -> Any:
        self.access.append(access)
        return type("R", (), {"body": self.objects[pathname]})()

    def delete_blob(self, pathname: str, **_: Any) -> None:
        self.objects.pop(pathname, None)


def test_resume_files_go_to_private_blob_storage(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import vercel.blob.sync as sync_blob

    fake = FakeBlob()
    for name in ("put_blob", "get_blob", "delete_blob"):
        monkeypatch.setattr(sync_blob, name, getattr(fake, name))
    monkeypatch.setattr(get_settings(), "storage_backend", "vercel_blob")

    cid = client.post("/api/candidates", json={"label": "Blob test"}).json()["id"]
    resume = b"Pat Tester\nSenior Software Engineer\nSkills: Python, PostgreSQL\n"
    up = client.post(f"/api/candidates/{cid}/documents", files={"file": ("resume.txt", resume, "text/plain")})
    assert up.status_code == 201, up.text
    assert len(fake.objects) == 1 and next(iter(fake.objects.values())) == resume
    assert next(iter(fake.objects)).startswith(f"resumes/{cid}/")
    doc_id = up.json()["id"]
    dl = client.get(f"/api/candidates/{cid}/documents/{doc_id}/original")
    assert dl.status_code == 200 and dl.content == resume  # byte-for-byte, served through the API
    assert set(fake.access) == {"private"}
    assert client.delete(f"/api/candidates/{cid}/documents/{doc_id}").status_code == 204
    assert fake.objects == {}


def test_local_storage_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import storage

    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    ref = storage.save("resumes/1/abc.txt", b"hello")
    assert Path(ref).is_file() and storage.load(ref) == b"hello"
    storage.delete(ref)
    assert not Path(ref).exists()


def test_demo_board_state_lives_in_the_database(engine) -> None:  # type: ignore[no-untyped-def]
    from app.demo import _load_live, simulate

    simulate("reset")
    out = simulate("new")
    assert any(a["id"] == out["job_id"] for a in _load_live()["added"])  # survives without any local file
    simulate("reset")
    assert _load_live()["added"] == []


def test_check_all_now_polls_every_enabled_source(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.demo import simulate

    simulate("reset")
    assert client.post("/api/demo/seed").status_code == 200
    first = client.post("/api/sources/run-all")
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["sources"] >= 1 and body["failed"] == 0 and body["remaining"] == 0 and "delivery" in body
    monkeypatch.setattr(get_settings(), "tick_max_sources", 1)
    capped = client.post("/api/sources/run-all").json()
    assert capped["sources"] == 1 and capped["remaining"] == body["sources"] - 1


def test_vercel_json_crons_fit_the_free_plan() -> None:
    """Vercel Hobby rejects deployments whose cron jobs run more than once a day."""
    import json

    cfg = json.loads((Path(__file__).resolve().parents[2] / "vercel.json").read_text())
    for cron in cfg["crons"]:
        minute, hour, *_ = cron["schedule"].split()
        assert minute.isdigit() and hour.isdigit(), cron


def test_spa_serving_never_answers_a_missing_script_with_the_page(engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """An old tab asking for a script from a previous deployment must get a 404, not HTML (blank screen)."""
    import app.main as main_mod

    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "assets" / "index-abc.js").write_text("console.log(1)")
    monkeypatch.setattr(main_mod, "FRONTEND_DIST", tmp_path)
    with TestClient(create_app(start_scheduler=False)) as c:
        page = c.get("/jobs/12")
        assert page.status_code == 200 and "app" in page.text and page.headers["cache-control"] == "no-cache"
        js = c.get("/assets/index-abc.js")
        assert js.status_code == 200 and "immutable" in js.headers["cache-control"]
        assert c.get("/assets/index-old.js").status_code == 404
        assert c.get("/radar-old.svg").status_code == 404
