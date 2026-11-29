"""Environment-based configuration. Secrets come only from the environment (or a .env file)."""
from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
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
    session_days: int = 14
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
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    openai_model: str = "gpt-5-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    local_llm_base_url: str = "http://127.0.0.1:11434/v1"  # any OpenAI-compatible local server (Ollama, llama.cpp)
    local_llm_model: str = "llama3.1"
    embedding_provider: Literal["hashing", "openai", "local"] = "hashing"
    openai_embedding_model: str = "text-embedding-3-small"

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

    def is_loopback_bind(self) -> bool:
        if self.host in ("localhost",):
            return True
        try:
            return ipaddress.ip_address(self.host).is_loopback
        except ValueError:
            return False

    def validate_runtime(self) -> None:
        if self.auth_mode == "local" and not self.is_loopback_bind():
            raise RuntimeError(
                "JOBRADAR_AUTH_MODE=local is only allowed when bound to a loopback address. "
                "Set JOBRADAR_AUTH_MODE=password before exposing the app on the network."
            )


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return s
