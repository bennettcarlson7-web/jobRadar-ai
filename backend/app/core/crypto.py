"""Encryption at rest for OAuth tokens and other secrets (Fernet: AES-128-CBC + HMAC-SHA256).

JOBRADAR_TOKEN_ENCRYPTION_KEY holds one or more comma-separated Fernet keys. The first key encrypts; every
key decrypts, so keys can be rotated by prepending a new one and running `python -m app.cli rotate-tokens`.
Generate a key with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import get_settings


class CryptoUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=4)
def _fernet(raw: str) -> MultiFernet:
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    try:
        return MultiFernet([Fernet(k.encode()) for k in keys])
    except (ValueError, TypeError) as exc:
        raise CryptoUnavailable("JOBRADAR_TOKEN_ENCRYPTION_KEY is not a valid Fernet key") from exc


def _box() -> MultiFernet:
    secret = get_settings().token_encryption_key
    if secret is None or not secret.get_secret_value().strip():
        raise CryptoUnavailable("Set JOBRADAR_TOKEN_ENCRYPTION_KEY to store mailbox tokens")
    return _fernet(secret.get_secret_value())


def available() -> bool:
    try:
        _box()
    except CryptoUnavailable:
        return False
    return True


def encrypt(value: str | None) -> str | None:
    if value is None:
        return None
    return _box().encrypt(value.encode()).decode()


def decrypt(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return _box().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise CryptoUnavailable("Stored token cannot be decrypted with the configured keys") from exc


def rotate(token: str | None) -> str | None:
    """Re-encrypt with the current first key."""
    if not token:
        return token
    return _box().rotate(token.encode()).decode()
