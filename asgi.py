"""Vercel entry point. Vercel's Python runtime looks for an `app` object in a root-level asgi.py.

The application lives in backend/ (package `app`), so that directory is put on the import path first.
Self-hosted deployments do not use this file: they run `uvicorn app.main:app` from backend/.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

from app.main import app  # noqa: E402

__all__ = ["app"]
