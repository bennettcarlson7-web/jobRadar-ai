"""Command line: `python -m app.cli <command>`.

  init-db                 apply migrations (alembic upgrade head)
  seed-demo               create synthetic demo companies, sources and a demo candidate, then poll them
  collect [--source ID]   poll due sources (or one source) and run matching
  import-companies FILE   bulk import a CSV/JSON watchlist
  create-user EMAIL       create a password user (password read from JOBRADAR_NEW_PASSWORD or prompt)
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

from sqlalchemy import select


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobradar")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db")
    sub.add_parser("seed-demo")
    c = sub.add_parser("collect")
    c.add_argument("--source", type=int, action="append")
    i = sub.add_parser("import-companies")
    i.add_argument("file")
    u = sub.add_parser("create-user")
    u.add_argument("email")
    u.add_argument("--admin", action="store_true")
    args = parser.parse_args(argv)

    from app.core.config import get_settings
    from app.core.logging import configure_logging

    configure_logging(get_settings().log_level)

    if args.cmd == "init-db":
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        command.upgrade(cfg, "head")
        print("Database is up to date.")
        return 0

    from app.db import session_scope

    if args.cmd == "seed-demo":
        import asyncio

        from app.api.deps import LOCAL_EMAIL
        from app.collectors.runner import collect_sources
        from app.demo import seed_demo
        from app.models import User
        from app.workers.jobs import matching_tick

        with session_scope() as s:
            user = s.scalar(select(User).where(User.email == LOCAL_EMAIL)) or s.scalar(
                select(User).where(User.is_admin.is_(True)))
            if user is None:
                user = User(email=LOCAL_EMAIL, is_admin=True)
                s.add(user)
                s.flush()
            result = seed_demo(s, user.id)
        asyncio.run(collect_sources(result["sources"], force=True))
        result["matching"] = matching_tick()
        print(json.dumps(result, indent=2))
        return 0

    if args.cmd == "collect":
        from app.workers.jobs import collection_tick

        print(json.dumps(collection_tick(args.source, force=bool(args.source)), indent=2, default=str))
        return 0

    if args.cmd == "import-companies":
        from fastapi.testclient import TestClient

        from app.main import create_app

        client = TestClient(create_app(start_scheduler=False))
        path = Path(args.file)
        with path.open("rb") as fh:
            resp = client.post("/api/companies/import", files={"file": (path.name, fh)})
        print(json.dumps(resp.json(), indent=2))
        return 0 if resp.status_code == 200 else 1

    if args.cmd == "create-user":
        from app.core.security import hash_password
        from app.models import User

        password = os.environ.get("JOBRADAR_NEW_PASSWORD") or getpass.getpass("Password: ")
        if len(password) < 8:
            print("Password must be at least 8 characters", file=sys.stderr)
            return 1
        with session_scope() as s:
            if s.scalar(select(User).where(User.email == args.email.lower())):
                print("User already exists", file=sys.stderr)
                return 1
            s.add(User(email=args.email.lower(), password_hash=hash_password(password), is_admin=args.admin))
        print("User created.")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
