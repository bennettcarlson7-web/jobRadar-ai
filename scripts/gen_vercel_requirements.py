"""Regenerate the root requirements.txt that Vercel installs, from the backend lock files.

Run from the repository root after changing backend/requirements.lock:
    python scripts/gen_vercel_requirements.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEV_ONLY = {"mypy", "mypy_extensions", "pytest", "pytest-asyncio", "respx", "ruff", "librt", "ast_serialize",
            "iniconfig", "pluggy", "pathspec", "pygments", "colorama", "watchfiles", "aiosqlite"}
HEADER = ("# Runtime dependencies for the Vercel deployment (Vercel reads requirements.txt at the project root).\n"
          "# Generated from backend/requirements.lock minus dev tools, plus backend/requirements.postgres.lock.\n"
          "# Regenerate with: python scripts/gen_vercel_requirements.py\n")


def main() -> None:
    pins = [ln.strip() for ln in (ROOT / "backend/requirements.lock").read_text().splitlines() if ln.strip()]
    runtime = [p for p in pins if p.split("==")[0].lower() not in DEV_ONLY]
    runtime += (ROOT / "backend/requirements.postgres.lock").read_text().split()
    (ROOT / "requirements.txt").write_text(HEADER + "\n".join(sorted(set(runtime), key=str.lower)) + "\n")
    print(f"requirements.txt: {len(set(runtime))} pins")


if __name__ == "__main__":
    main()
