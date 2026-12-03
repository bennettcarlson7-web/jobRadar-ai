"""Candidate mailbox connections (Gmail / Outlook over OAuth) and provider webhooks.

- Only the candidate's own login can connect their mailbox (explicit consent). Managers can see connection
  health and disconnect, but never connect someone else's mailbox. In local single-user mode the one user is
  the candidate.
- The OAuth state is a random nonce; the PKCE verifier and the expected user/candidate travel in an encrypted,
  HttpOnly cookie scoped to /api/mail and expire after 10 minutes.
- Webhooks only enqueue work (idempotent keys) and process a few items inline; the cron tick catches up.
"""
from __future__ import annotations

import base64
import hmac
import json
import secrets
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import DB, CurrentActor, CurrentUser
from app.api.serializers import iso
from app.core import crypto
from app.core.config import get_settings
from app.core.security import sha256_hex
from app.core.timeutil import utcnow
from app.mail import sync as mail_sync
from app.mail.providers import AuthError, MailError, get_provider, pkce_pair
from app.models import Candidate, CandidateEmailConnection
from app.team.access import audit, require_candidate, resolve_actor
from app.tracking import pipeline, queue

router = APIRouter(tags=["mail"], prefix="/mail")
COOKIE = "jr_oauth"
Provider = Literal["gmail", "outlook"]


def _redirect_uri(provider: str) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/api/mail/callback/{provider}"


def _may_connect(actor_user_id: int, c: Candidate) -> bool:
    if c.user_id is not None:
        return c.user_id == actor_user_id
    return get_settings().auth_mode == "local" and c.owner_id == actor_user_id


def connection_out(conn: CandidateEmailConnection) -> dict[str, Any]:
    return {"id": conn.id, "candidate_id": conn.candidate_id, "provider": conn.provider,
            "email": conn.email_address, "status": conn.status, "scopes": conn.scopes,
            "consented_at": iso(conn.consented_at), "revoked_at": iso(conn.revoked_at),
            "last_sync_at": iso(conn.last_sync_at), "last_success_at": iso(conn.last_success_at),
            "last_error": conn.last_error, "push": bool(conn.subscription_id),
            "subscription_expires_at": iso(conn.subscription_expires_at), "messages_synced": conn.messages_synced}


@router.get("/status")
def status(_: CurrentUser) -> dict[str, Any]:
    s = get_settings()
    return {"encryption": crypto.available(),
            "providers": {"gmail": get_provider("gmail").configured(), "outlook": get_provider("outlook").configured()},
            "push": {"gmail": bool(s.gmail_pubsub_topic and s.webhook_secret),
                     "outlook": s.public_base_url.startswith("https://")},
            "initial_sync_days": s.email_initial_sync_days, "retention_days": s.email_retention_days}


@router.get("/candidates/{candidate_id}/connections")
def list_connections(candidate_id: int, actor: CurrentActor, db: DB) -> dict[str, Any]:
    c = require_candidate(db, actor, candidate_id, "view")
    conns = db.scalars(select(CandidateEmailConnection).where(CandidateEmailConnection.candidate_id == c.id)
                       .order_by(CandidateEmailConnection.id))
    return {"can_connect": _may_connect(actor.user.id, c), "connections": [connection_out(x) for x in conns]}


class ConnectIn(BaseModel):
    candidate_id: int


@router.post("/connect/{provider}")
def connect(provider: Provider, body: ConnectIn, actor: CurrentActor, db: DB, response: Response) -> dict[str, str]:
    c = require_candidate(db, actor, body.candidate_id, "view")
    if not _may_connect(actor.user.id, c):
        raise HTTPException(403, "Only the candidate can connect their own mailbox. Ask them to sign in with "
                                 "their candidate account.")
    if not crypto.available():
        raise HTTPException(503, "Mailbox connections need JOBRADAR_TOKEN_ENCRYPTION_KEY on the server")
    p = get_provider(provider)
    if not p.configured():
        raise HTTPException(503, f"{provider.title()} OAuth is not configured on the server")
    verifier, challenge = pkce_pair()
    nonce = secrets.token_urlsafe(24)
    state = crypto.encrypt(json.dumps({"n": nonce, "v": verifier, "c": c.id, "u": actor.user.id, "p": provider,
                                       "exp": (utcnow().timestamp() + 600)}))
    assert state is not None
    response.set_cookie(COOKIE, state, max_age=600, httponly=True, samesite="lax", path="/api/mail",
                        secure=get_settings().cookie_secure)
    return {"url": p.authorize_url(nonce, challenge, _redirect_uri(provider))}


@router.get("/callback/{provider}")
def callback(provider: Provider, user: CurrentUser, db: DB, state: str = "", code: str = "", error: str = "",
             jr_oauth: Annotated[str | None, Cookie()] = None) -> RedirectResponse:
    base = get_settings().public_base_url.rstrip("/")

    def back(status_: str, cid: int | None = None) -> RedirectResponse:
        r = RedirectResponse(f"{base}/profile?mailbox={status_}" + (f"&candidate={cid}" if cid else ""), 303)
        r.delete_cookie(COOKIE, path="/api/mail")
        return r

    if error:
        return back("denied")
    try:
        data = json.loads(crypto.decrypt(jr_oauth) or "{}")
    except (crypto.CryptoUnavailable, ValueError):
        return back("expired")
    if (not data or not hmac.compare_digest(str(data.get("n", "")), state) or data.get("p") != provider
            or data.get("u") != user.id or float(data.get("exp", 0)) < utcnow().timestamp() or not code):
        return back("expired")
    c = db.get(Candidate, int(data["c"]))
    if c is None or not _may_connect(user.id, c):
        return back("forbidden")
    p = get_provider(provider)
    try:
        tokens = p.exchange_code(code, str(data["v"]), _redirect_uri(provider))
        email = p.account_email(tokens.access_token).lower()
    except MailError:
        return back("error", c.id)
    conn = db.scalar(select(CandidateEmailConnection).where(CandidateEmailConnection.candidate_id == c.id,
                                                            CandidateEmailConnection.provider == provider))
    if conn is None:
        conn = CandidateEmailConnection(candidate_id=c.id, organization_id=c.organization_id, provider=provider,
                                        email_address=email, messages_synced=0, consecutive_failures=0,
                                        created_at=utcnow())
        db.add(conn)
    elif conn.email_address != email:
        db.execute(mail_sync.delete(mail_sync.EmailSyncCheckpoint).where(
            mail_sync.EmailSyncCheckpoint.connection_id == conn.id))  # different mailbox: start over
    conn.email_address, conn.status, conn.revoked_at, conn.last_error = email, "active", None, None
    conn.consented_by_id, conn.consented_at, conn.consecutive_failures = user.id, utcnow(), 0
    mail_sync.store_tokens(conn, tokens)
    db.flush()
    mail_sync.ensure_subscription(db, conn)
    queue.enqueue(db, "sync_mailbox", f"sync:{conn.id}:connect:{int(utcnow().timestamp())}",
                  {"connection_id": conn.id, "reason": "initial"}, candidate_id=c.id,
                  organization_id=c.organization_id)
    audit(db, resolve_actor(db, user), "mailbox", "connected", "candidate", c.id, provider=provider,
          mailbox=email.split("@")[-1])
    db.commit()
    pipeline.run(db, limit=10, seconds=8)  # start the first sync right away; the cron tick continues it
    return back("connected", c.id)


def _conn(db: DB, actor: Any, connection_id: int) -> tuple[CandidateEmailConnection, Candidate]:
    conn = db.get(CandidateEmailConnection, connection_id)
    if conn is None:
        raise HTTPException(404, "Connection not found")
    c = require_candidate(db, actor, conn.candidate_id, "view")
    return conn, c


@router.delete("/connections/{connection_id}")
def disconnect(connection_id: int, actor: CurrentActor, db: DB, purge: bool = False) -> dict[str, Any]:
    """Revoke consent: stops syncing, removes push subscriptions, revokes and deletes the tokens. With
    purge=true the stored email content is deleted too (timeline entries keep their metadata)."""
    conn, c = _conn(db, actor, connection_id)
    if not (_may_connect(actor.user.id, c) or actor.is_manager):
        raise HTTPException(403, "Only the candidate or a manager can disconnect this mailbox")
    mail_sync.revoke(db, conn, by_user_id=actor.user.id, purge=purge)
    audit(db, actor, "mailbox", "revoked", "candidate", c.id, provider=conn.provider, purge=purge)
    db.commit()
    return connection_out(conn)


@router.post("/connections/{connection_id}/sync")
def sync_now(connection_id: int, actor: CurrentActor, db: DB) -> dict[str, Any]:
    conn, c = _conn(db, actor, connection_id)
    if conn.status == "revoked":
        raise HTTPException(409, "This mailbox was disconnected")
    queue.enqueue(db, "sync_mailbox", f"sync:{conn.id}:manual:{int(utcnow().timestamp())}",
                  {"connection_id": conn.id, "reason": "manual"}, candidate_id=c.id, organization_id=c.organization_id)
    db.commit()
    out = pipeline.run(db, limit=20, seconds=15)
    db.refresh(conn)
    return {"queue": out, "connection": connection_out(conn)}


# --- Webhooks -------------------------------------------------------------------------------------

@router.post("/webhooks/gmail", status_code=204)
async def gmail_push(request: Request, db: DB, token: str = "") -> Response:
    """Cloud Pub/Sub push: {message: {data: base64({emailAddress, historyId}), messageId}}."""
    secret = get_settings().webhook_secret
    if secret is None or not hmac.compare_digest(token.encode(), secret.get_secret_value().encode()):
        raise HTTPException(401, "Invalid webhook token")
    body = await request.json()
    msg = body.get("message") or {}
    try:
        data = json.loads(base64.b64decode(msg.get("data", "")).decode() or "{}")
    except (ValueError, json.JSONDecodeError):
        return Response(status_code=204)  # malformed: acknowledge so Pub/Sub does not retry forever
    queue.enqueue(db, "provider_notification", f"gmail:{msg.get('messageId') or data.get('historyId')}",
                  {"provider": "gmail", "email": str(data.get("emailAddress", "")).lower(),
                   "marker": str(data.get("historyId", ""))})
    db.commit()
    pipeline.run(db, limit=10, seconds=8)
    return Response(status_code=204)


@router.post("/webhooks/outlook")
async def outlook_push(request: Request, db: DB, validationToken: str | None = None) -> Response:  # noqa: N803
    """Microsoft Graph change notifications. Answers the subscription validation handshake, verifies the
    per-subscription clientState, then enqueues a sync."""
    if validationToken is not None:
        return PlainTextResponse(validationToken[:1000])
    body = await request.json()
    for n in (body.get("value") or [])[:50]:
        sub_id = str(n.get("subscriptionId", ""))
        conn = db.scalar(select(CandidateEmailConnection).where(CandidateEmailConnection.subscription_id == sub_id))
        if conn is None or not conn.subscription_secret_hash or not hmac.compare_digest(
                conn.subscription_secret_hash, sha256_hex(str(n.get("clientState", "")))):
            continue  # unknown subscription or forged notification: ignore
        marker = str((n.get("resourceData") or {}).get("id") or n.get("resource", ""))[:120]
        queue.enqueue(db, "provider_notification", f"graph:{sub_id}:{marker}",
                      {"provider": "outlook", "subscription_id": sub_id, "marker": marker},
                      candidate_id=conn.candidate_id, organization_id=conn.organization_id)
    db.commit()
    pipeline.run(db, limit=10, seconds=8)
    return Response(status_code=202)


__all__ = ["AuthError", "router"]
