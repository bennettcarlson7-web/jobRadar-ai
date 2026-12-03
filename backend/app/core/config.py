"""Environment-based configuration. Secrets come only from the environment (or a .env file)."""
from __future__ import annotations

import ipaddress
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="JOBRADAR_", env_file=(".env", "../.env"), extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    database_url: str = f"sqlite:///{(BACKEND_DIR / 'data' / 'jobradar.db').as_posix()}"
    data_dir: Path = BACKEND_DIR / "data"

    # Network binding. Local-only by default.
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # Auth: "local" = single implicit user, allowed only when bound to loopback.
    auth_mode: Literal["local", "password"] = "local"
    session_days: int = 60  # stay signed in on your own devices; "Sign out" ends it early
    cookie_secure: bool = False

    # Background work
    scheduler_enabled: bool = True  # run APScheduler inside the API process
    default_poll_minutes: int = 15
    http_timeout_seconds: float = 20.0
    max_concurrent_sources: int = 8
    per_host_requests_per_second: float = 2.0

    # AI providers (all optional; the app works without any key)
    llm_provider: Literal["none", "anthropic", "openai", "local"] = "none"
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    anthropic_model: str = "claude-sonnet-5-5"  # match commentary, resume summaries, cover letters
    anthropic_bulk_model: str = "claude-haiku-5-5"  # requirement extraction: runs for every job, so the cheap model
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    openai_model: str = "gpt-5-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    local_llm_base_url: str = "http://127.0.0.1:11434/v1"  # any OpenAI-compatible local server (Ollama, llama.cpp)
    local_llm_model: str = "llama3.1"
    embedding_provider: Literal["hashing", "voyage", "openai", "local"] = "hashing"
    openai_embedding_model: str = "text-embedding-3-small"
    voyage_api_key: SecretStr | None = Field(default=None, validation_alias="VOYAGE_API_KEY")
    voyage_embedding_model: str = "voyage-3.5-lite"
    embedding_dimensions: int = 512
    local_embedding_model: str = "nomic-embed-text"
    # When the embedding provider fails: "hashing" (deterministic local vectors) or "skip" (leave semantic
    # similarity out of that match; skills, experience and seniority still decide the score).
    embedding_fallback: Literal["hashing", "skip"] = "hashing"

    # Notification channels (optional)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True
    telegram_bot_token: SecretStr | None = None
    slack_webhook_url: SecretStr | None = None
    public_base_url: str = "http://localhost:5173"

    # Uploads and retention
    max_upload_bytes: int = 5 * 1024 * 1024
    log_level: str = "INFO"

    # Hosting. "local" keeps files under data_dir; "vercel_blob" stores them in a private Vercel Blob store.
    storage_backend: Literal["local", "vercel_blob"] = "local"
    # Shared secret for the /api/cron/* endpoints (Vercel sends it as "Authorization: Bearer <secret>").
    cron_secret: SecretStr | None = Field(default=None, validation_alias="CRON_SECRET")
    # Upper bounds for one cron invocation, so it finishes inside the platform's function time limit.
    tick_max_sources: int = 60
    tick_budget_seconds: float = 240.0
    collect_budget_seconds: float = 150.0  # no new source starts after this; leftovers stay due
    starter_watchlist: bool = True  # an empty watchlist is filled with well-known employers once
    job_scope: Literal["all", "remote_us"] = "remote_us"  # which postings are kept at all (collectors/scope.py)
    auto_refresh_minutes: int = 60  # opening the app re-checks sources not polled for this long

    # Candidate mailbox integrations (optional). Without an encryption key and provider credentials the
    # "Connect mailbox" buttons explain what is missing; manual email entry still works.
    # Fernet key(s), comma-separated: the first encrypts, all decrypt (rotation).
    token_encryption_key: SecretStr | None = None
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    gmail_pubsub_topic: str | None = None  # projects/<project>/topics/<topic> for Gmail push notifications
    microsoft_client_id: str | None = None
    microsoft_client_secret: SecretStr | None = None
    microsoft_tenant: str = "common"
    webhook_secret: SecretStr | None = None  # shared secret in the Gmail Pub/Sub push URL (?token=)
    email_initial_sync_days: int = 45  # how far back the first sync looks for recruitment email
    email_retention_days: int = 180  # message excerpts are purged after this (organization policy can lower it)
    mail_sync_minutes: int = 15  # polling fallback when push notifications are unavailable

    @property
    def on_vercel(self) -> bool:
        return bool(os.environ.get("VERCEL"))

    @model_validator(mode="after")
    def _platform_defaults(self) -> Settings:
        """Fill hosting-specific defaults from the platform's own variables. Explicit JOBRADAR_* values win."""
        set_ = self.model_fields_set
        if "database_url" not in set_:
            for name in ("DATABASE_URL", "POSTGRES_URL"):  # injected by the Neon / Postgres integrations
                if os.environ.get(name):
                    self.database_url = os.environ[name]
                    break
        self.database_url = normalize_database_url(self.database_url)
        if not self.on_vercel:
            return self
        if "env" not in set_:
            self.env = "production"
        if "data_dir" not in set_:
            self.data_dir = Path("/tmp/jobradar")  # the only writable path; scratch space, not durable
        if "scheduler_enabled" not in set_:
            self.scheduler_enabled = False  # Vercel Cron calls /api/cron/* instead
        if "cookie_secure" not in set_:
            self.cookie_secure = True
        if "max_upload_bytes" not in set_:
            self.max_upload_bytes = 4 * 1024 * 1024  # Vercel rejects request bodies over 4.5 MB
        if "storage_backend" not in set_ and (os.environ.get("BLOB_READ_WRITE_TOKEN") or os.environ.get("BLOB_STORE_ID")):
            self.storage_backend = "vercel_blob"
        hosts = [os.environ.get(n) for n in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL", "VERCEL_URL")]
        origins = [f"https://{h}" for h in hosts if h]
        self.cors_origins = list(dict.fromkeys([*self.cors_origins, *origins]))
        if "public_base_url" not in set_ and origins:
            self.public_base_url = origins[0]
        return self

    def is_loopback_bind(self) -> bool:
        if self.on_vercel:
            return False  # served publicly by the platform, whatever `host` says
        if self.host in ("localhost",):
            return True
        try:
            return ipaddress.ip_address(self.host).is_loopback
        except ValueError:
            return False

    def validate_runtime(self) -> None:
        if self.on_vercel:
            problems = []
            if self.auth_mode != "password":
                problems.append("set JOBRADAR_AUTH_MODE=password (a public deployment needs real logins)")
            if self.database_url.startswith("sqlite"):
                problems.append("connect a Postgres database (DATABASE_URL); SQLite files do not persist on Vercel")
            if self.storage_backend != "vercel_blob":
                problems.append("connect a private Vercel Blob store (BLOB_READ_WRITE_TOKEN) for resume files")
            if problems:
                raise RuntimeError("JobRadar AI is not configured for Vercel: " + "; ".join(problems))
            return
        if self.auth_mode == "local" and not self.is_loopback_bind():
            raise RuntimeError(
                "JOBRADAR_AUTH_MODE=local is only allowed when bound to a loopback address. "
                "Set JOBRADAR_AUTH_MODE=password before exposing the app on the network."
            )


def normalize_database_url(url: str) -> str:
    """Hosted Postgres providers hand out postgres:// URLs; SQLAlchemy needs the psycopg driver named."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return s
