"""FastAPI application factory."""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.api import (
    routes_applications,
    routes_candidates,
    routes_cron,
    routes_jobs,
    routes_mail,
    routes_sources,
    routes_system,
    routes_team,
    routes_tracking,
    routes_work,
)
from app.core.config import get_settings
from app.core.logging import configure_logging

logger = logging.getLogger("jobradar.app")
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def create_app(*, start_scheduler: bool | None = None) -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.validate_runtime()
    run_scheduler = settings.scheduler_enabled if start_scheduler is None else start_scheduler

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        scheduler = None
        if run_scheduler:
            from app.workers.scheduler import start_background

            scheduler = start_background()
        yield
        if scheduler is not None:
            scheduler.shutdown(wait=False)

    app = FastAPI(title="JobRadar AI", version="0.1.0", lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # CSRF defence in depth (cookies are SameSite=Strict): reject cross-site state changes.
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("origin")
            if origin:
                host = request.headers.get("host", "")
                if urlsplit(origin).netloc != host and origin not in settings.cors_origins:
                    return JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        return response

    @app.get("/api/health", tags=["system"])
    def liveness() -> dict[str, str]:
        return {"status": "ok"}

    for module in (routes_system, routes_sources, routes_jobs, routes_candidates, routes_applications, routes_cron,
                   routes_team, routes_work, routes_tracking, routes_mail):
        app.include_router(module.router, prefix="/api")

    if FRONTEND_DIST.exists():
        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str) -> Response:
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            target = (FRONTEND_DIST / full_path).resolve()
            if full_path and target.is_file() and FRONTEND_DIST in target.parents:
                # Build files carry a content hash in their name, so they can be cached for good.
                immutable = full_path.startswith("assets/")
                return FileResponse(target, headers={"Cache-Control": "public, max-age=31536000, immutable"}
                                    if immutable else None)
            if full_path.startswith("assets/") or "." in full_path.rsplit("/", 1)[-1]:
                # A missing file (e.g. a script from an older deployment) must not be answered with the
                # page itself: the browser would try to run HTML as JavaScript and show a blank screen.
                return JSONResponse({"detail": "Not found"}, status_code=404)
            # Always revalidate the page so a new deployment's script names are picked up immediately.
            return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
