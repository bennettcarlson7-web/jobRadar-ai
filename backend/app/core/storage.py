"""Storage for original resume files: the local data directory, or a private Vercel Blob store.

A stored file is identified by the reference `save()` returns, kept in `ResumeDocument.storage_path`. Local
references are absolute file paths (as in earlier versions); Blob references are `blob:<pathname>`.
Blob objects are created with private access, so they are reachable only with the store token, through
the authenticated API, never by public URL.

The Blob SDK's synchronous API must not run inside an event loop: call these functions from sync route
handlers or through `run_in_threadpool`.
"""
from __future__ import annotations

from pathlib import Path

from app.core.config import get_settings

BLOB_PREFIX = "blob:"


def save(key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
    """Store `data` under a relative key such as `resumes/3/<sha256>.pdf` and return its reference."""
    settings = get_settings()
    if settings.storage_backend == "vercel_blob":
        from vercel.blob import sync as blob

        blob.put_blob(key, data, access="private", content_type=content_type, allow_overwrite=True)
        return BLOB_PREFIX + key
    path = settings.data_dir / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


def load(ref: str) -> bytes:
    if ref.startswith(BLOB_PREFIX):
        from vercel.blob import sync as blob

        return bytes(blob.get_blob(ref[len(BLOB_PREFIX):], access="private").body)
    return Path(ref).read_bytes()


def delete(ref: str) -> None:
    if ref.startswith(BLOB_PREFIX):
        from vercel.blob import sync as blob

        blob.delete_blob(ref[len(BLOB_PREFIX):])
        return
    Path(ref).unlink(missing_ok=True)
