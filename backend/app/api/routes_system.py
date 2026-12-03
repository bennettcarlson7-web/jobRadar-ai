"""Auth, settings, system health, the SSE event stream and demo controls."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Body, Cookie, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.ai.providers import budget_status, get_provider
from app.api.deps import DB, SESSION_COOKIE, AdminUser, CurrentUser
from app.core.config import get_settings
from app.core.security import hash_password, new_token, token_hash, verify_password
from app.core.timeutil import utcnow
from app.db import session_scope
from app.matching.embeddings import get_embedder
from app.matching.pipeline import awaiting_analysis
from app.models import AuthSession, CollectionRun, FeedEvent, JobPosting, JobSource, User
from app.services.settings import DEFAULTS, all_settings, set_setting

router = APIRouter(tags=["system"])


# --- Auth ---------------------------------------------------------------------------------------

class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(min_length=8, max_length=200)


@router.get("/auth/me")
def me(user: CurrentUser) -> dict[str, Any]:
    return {"id": user.id, "email": user.email, "is_admin": user.is_admin, "auth_mode": get_settings().auth_mode,
            "display_name": user.display_name}


@router.post("/auth/register", status_code=201)
def register(body: LoginIn, db: DB) -> dict[str, Any]:
    """Only the first account can self-register (it becomes the administrator)."""
    if get_settings().auth_mode != "password":
        raise HTTPException(400, "Registration is only used in password mode")
    if db.scalar(select(func.count()).select_from(User).where(User.password_hash.is_not(None))):
        raise HTTPException(403, "Registration is closed; ask the administrator to create your account")
    user = User(email=body.email.strip().lower(), password_hash=hash_password(body.password), is_admin=True)
    db.add(user)
    db.commit()
    return {"id": user.id, "email": user.email}


@router.post("/auth/users", status_code=201)
def create_user(body: LoginIn, db: DB, admin: AdminUser) -> dict[str, Any]:
    """Legacy account creation: the new person joins the administrator's team as a bidder with no candidates.
    Use Team members (POST /api/team/members) to choose the role."""
    from app.models import OrganizationMembership
    from app.team.access import resolve_actor

    if db.scalar(select(User).where(User.email == body.email.strip().lower())):
        raise HTTPException(409, "User exists")
    user = User(email=body.email.strip().lower(), password_hash=hash_password(body.password))
    db.add(user)
    db.flush()
    org_id = resolve_actor(db, admin).org_id
    if org_id is not None:
        db.add(OrganizationMembership(organization_id=org_id, user_id=user.id, role="bidder",
                                      invited_by_id=admin.id))
    db.commit()
    return {"id": user.id, "email": user.email}


LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_MAX_FAILURES = 8


def _record_login(db: DB, email: str, ok: bool, user_id: int | None) -> None:
    from app.models import AuditEvent

    db.add(AuditEvent(category="auth", action="login_ok" if ok else "login_failed", entity_type="user",
                      entity_id=user_id, details={"email_hash": token_hash(email)[:16]}, at=utcnow()))


@router.post("/auth/login")
def login(body: LoginIn, db: DB, response: Response) -> dict[str, Any]:
    from app.models import AuditEvent

    email = body.email.strip().lower()
    recent_failures = db.scalar(select(func.count()).select_from(AuditEvent).where(
        AuditEvent.category == "auth", AuditEvent.action == "login_failed", AuditEvent.at >= utcnow() - LOGIN_WINDOW,
        AuditEvent.details["email_hash"].as_string() == token_hash(email)[:16])) or 0
    if recent_failures >= LOGIN_MAX_FAILURES:
        raise HTTPException(429, "Too many failed sign-in attempts. Wait 15 minutes and try again.")
    user = db.scalar(select(User).where(User.email == email))
    if (user is None or not user.password_hash or user.is_active is False
            or not verify_password(body.password, user.password_hash)):
        _record_login(db, email, False, user.id if user else None)
        db.commit()
        raise HTTPException(401, "Invalid email or password")
    _record_login(db, email, True, user.id)
    token = new_token()
    s = get_settings()
    db.add(AuthSession(user_id=user.id, token_hash=token_hash(token), expires_at=utcnow() + timedelta(days=s.session_days)))
    db.commit()
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict", secure=s.cookie_secure,
                        max_age=s.session_days * 86400, path="/")
    return {"id": user.id, "email": user.email}


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=12, max_length=200)


@router.post("/auth/password")
def change_password(body: PasswordChangeIn, db: DB, user: CurrentUser,
                    jr_session: Annotated[str | None, Cookie()] = None) -> dict[str, bool]:
    """Change your own password. Other sessions are signed out."""
    if not user.password_hash or not verify_password(body.current_password, user.password_hash):
        raise HTTPException(403, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    keep = token_hash(jr_session) if jr_session else ""
    for sess in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id)):
        if sess.token_hash != keep:
            db.delete(sess)
    db.commit()
    return {"ok": True}


@router.post("/auth/logout")
def logout(db: DB, response: Response, jr_session: Annotated[str | None, Cookie()] = None) -> dict[str, bool]:
    if jr_session:
        sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(jr_session)))
        if sess:
            db.delete(sess)
            db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


# --- Settings -----------------------------------------------------------------------------------

@router.get("/settings")
def get_settings_api(db: DB, user: CurrentUser) -> dict[str, Any]:
    return {"values": all_settings(db), "defaults": DEFAULTS}


@router.put("/settings/{key}")
def put_setting(key: str, value: Annotated[Any, Body()], db: DB, user: AdminUser) -> dict[str, Any]:
    try:
        clean = set_setting(db, key, value)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return {"key": key, "value": clean}


# --- System health ------------------------------------------------------------------------------

@router.get("/system/health")
def health(db: DB, user: CurrentUser) -> dict[str, Any]:
    s = get_settings()
    now = utcnow()
    sources = db.scalars(select(JobSource).where(JobSource.kind != "manual")).all()
    by_status: dict[str, int] = {}
    for src in sources:
        key = src.status if src.enabled else "disabled"
        by_status[key] = by_status.get(key, 0) + 1
    runs = db.execute(select(CollectionRun.status, func.count()).where(
        CollectionRun.started_at >= now - timedelta(hours=24)).group_by(CollectionRun.status)).all()
    provider = get_provider()
    return {
        "time": now.isoformat(),
        "mode": {"env": s.env, "auth_mode": s.auth_mode, "bind": s.host, "local_only": s.is_loopback_bind(),
                 "scheduler_in_api": s.scheduler_enabled, "database": s.database_url.split(":", 1)[0],
                 "platform": "vercel" if s.on_vercel else "self-hosted", "storage": s.storage_backend,
                 "job_scope": s.job_scope},
        "sources": {"total": len(sources), "by_status": by_status},
        "runs_24h": dict(runs),
        "postings": {"open": db.scalar(select(func.count()).select_from(JobPosting).where(JobPosting.status == "open")) or 0,
                     "pending_analysis": db.scalar(select(func.count()).select_from(JobPosting)
                                                   .where(*awaiting_analysis())) or 0,
                     "analysis_failed": db.scalar(select(func.count()).select_from(JobPosting)
                                                  .where(JobPosting.analysis_status == "failed")) or 0},
        "ai": {"provider": provider.name if provider else "none", "model": provider.model if provider else None,
               "configured": provider is not None, "embedding_provider": s.embedding_provider,
               "bulk_model": (get_provider("job_extraction") or provider).model if provider else None,
               "embedding_model": get_embedder().model, "embedding_fallback": s.embedding_fallback,
               "budget": budget_status(db),
               "note": None if provider else "No LLM configured: deterministic extraction, matching and tailoring are used."},
        "channels": {"email": bool(s.smtp_host and s.smtp_from), "telegram": bool(s.telegram_bot_token),
                     "slack": bool(s.slack_webhook_url)},
    }


# --- Server-Sent Events -------------------------------------------------------------------------

def _latest_event_id() -> int:
    with session_scope() as s:
        return s.scalar(select(func.max(FeedEvent.id))) or 0


def _events_after(after: int, uid: int) -> list[dict[str, Any]]:
    """Events visible to `uid` after the cursor. A trailing `_cursor` entry advances past invisible rows.

    Organization events are visible to that organization's members; events about a candidate only to users
    who may see that candidate (a bidder sees only assigned candidates)."""
    from app.models import Candidate
    from app.team.access import resolve_actor, visible_candidates

    with session_scope() as s:
        rows = s.scalars(select(FeedEvent).where(FeedEvent.id > after).order_by(FeedEvent.id).limit(100)).all()
        if not rows:
            return []
        user = s.get(User, uid)
        actor = resolve_actor(s, user) if user else None
        visible: set[int] = set(s.scalars(select(Candidate.id).where(visible_candidates(actor)))) if actor else set()

        def ok(e: FeedEvent) -> bool:
            if e.organization_id is None:
                return e.owner_id in (None, uid)
            if actor is None or e.organization_id != actor.org_id:
                return False
            cid = (e.payload or {}).get("candidate_id")
            return cid is None or cid in visible

        return [{"id": e.id, "type": e.type, "payload": e.payload, "at": e.at.isoformat()}
                for e in rows if ok(e)] + [{"id": rows[-1].id, "type": "_cursor"}]


@router.get("/events")
def poll_events(user: CurrentUser, since: int | None = None) -> dict[str, Any]:
    """Polling alternative to /stream, and the place the UI learns which one to use. Serverless hosts
    (Vercel) cannot hold a stream open, so there the UI polls this endpoint instead."""
    transport = "poll" if get_settings().on_vercel else "sse"
    if since is None:
        return {"transport": transport, "cursor": _latest_event_id(), "events": []}
    events = _events_after(since, user.id)
    cursor = max([since, *(e["id"] for e in events)])
    return {"transport": transport, "cursor": cursor, "events": [e for e in events if e["type"] != "_cursor"]}


@router.get("/stream")
async def stream(request: Request, user: CurrentUser, since: int | None = None) -> StreamingResponse:
    """Pushes feed events (new jobs, updated matches, alerts, source failures). Backed by the database so it
    works when collection runs in a separate worker process."""
    uid = user.id

    def latest_id() -> int:
        return _latest_event_id()

    def fetch(after: int) -> list[dict[str, Any]]:
        return _events_after(after, uid)

    async def gen() -> AsyncIterator[str]:
        last = since if since is not None else await run_in_threadpool(latest_id)
        yield f"event: ready\ndata: {json.dumps({'cursor': last})}\n\n"
        idle = 0
        while not await request.is_disconnected():
            events = await run_in_threadpool(fetch, last)
            for e in events:
                last = max(last, e["id"])
                if e["type"] != "_cursor":
                    yield f"id: {e['id']}\nevent: {e['type']}\ndata: {json.dumps(e)}\n\n"
            idle += 1
            if idle >= 15:
                idle = 0
                yield ": keepalive\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# --- Demo ---------------------------------------------------------------------------------------

class SimulateIn(BaseModel):
    action: str
    board: str | None = None


@router.post("/demo/seed")
async def demo_seed(user: CurrentUser) -> dict[str, Any]:
    from app.collectors.runner import collect_sources
    from app.demo import seed_demo
    from app.workers.jobs import matching_tick

    uid = user.id

    def _seed() -> dict[str, Any]:
        from app.team.access import resolve_actor

        with session_scope() as s:
            u = s.get(User, uid)
            assert u is not None
            org_id = resolve_actor(s, u).org_id
            return seed_demo(s, uid, org_id)

    result = await run_in_threadpool(_seed)
    await collect_sources(result["sources"], force=True)
    result["matching"] = await run_in_threadpool(matching_tick)
    return result


@router.post("/demo/simulate")
async def demo_simulate(body: SimulateIn, user: CurrentUser) -> dict[str, Any]:
    from app.collectors.runner import collect_sources
    from app.demo import simulate
    from app.workers.jobs import matching_tick

    try:
        result = simulate(body.action, body.board)
    except (ValueError, StopIteration) as exc:
        raise HTTPException(422, str(exc) or "Unknown demo board") from exc

    def demo_ids() -> list[int]:
        with session_scope() as s:
            return list(s.scalars(select(JobSource.id).where(JobSource.kind == "demo")))

    ids = await run_in_threadpool(demo_ids)
    runs = await collect_sources(ids, force=True)
    result["collection"] = [{"source_id": r.source_id, "status": r.status,
                             "stats": {k: v for k, v in (r.stats.__dict__ if r.stats else {}).items()
                                       if k != "new_posting_ids"}} for r in runs]
    result["matching"] = await run_in_threadpool(matching_tick)
    return result
