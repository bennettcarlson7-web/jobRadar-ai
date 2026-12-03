"""Gmail and Microsoft Outlook (Graph) mailbox access over OAuth 2.0 with PKCE.

Least privilege: Gmail `gmail.readonly`, Graph `Mail.Read` (+ `offline_access`, `User.Read`) — read-only, no
send permission. Passwords are never requested. Incremental sync uses Gmail history (historyId) and Graph
delta queries (deltaLink); push uses Gmail watch (Cloud Pub/Sub) and Graph change-notification subscriptions,
with polling as the fallback. A fake provider backs the tests.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx

from app.core.config import get_settings
from app.core.security import html_to_text
from app.core.timeutil import as_utc, utcnow

GMAIL_SCOPES = ["openid", "email", "https://www.googleapis.com/auth/gmail.readonly"]
GRAPH_SCOPES = ["offline_access", "openid", "email", "User.Read", "Mail.Read"]
# Gmail search used for the first sync: recent inbox mail that is likely about job applications.
GMAIL_QUERY = ("in:inbox -category:promotions -category:social -category:forums "
               "(application OR applying OR applied OR interview OR assessment OR offer OR position OR role OR "
               "recruiter OR recruiting OR candidacy OR \"next steps\" OR unfortunately OR availability OR "
               "from:greenhouse.io OR from:lever.co OR from:myworkday.com OR from:ashbyhq.com OR "
               "from:smartrecruiters.com OR from:icims.com OR from:workable.com)")
BODY_LIMIT = 8000


class MailError(Exception):
    """Transient provider failure (retry later)."""


class AuthError(MailError):
    """The grant is invalid, expired or revoked: the candidate must reconnect."""


class CursorExpired(MailError):
    """The incremental-sync cursor is too old; fall back to a bounded re-sync."""


@dataclass
class Tokens:
    access_token: str
    refresh_token: str | None
    expires_at: datetime
    scopes: list[str] = field(default_factory=list)


@dataclass
class Header:
    id: str
    thread_id: str | None
    internet_message_id: str | None
    in_reply_to: str | None
    from_address: str
    from_name: str
    subject: str
    received_at: datetime | None
    snippet: str = ""


class MailProvider(Protocol):
    name: str

    def configured(self) -> bool: ...
    def authorize_url(self, state: str, challenge: str, redirect_uri: str) -> str: ...
    def exchange_code(self, code: str, verifier: str, redirect_uri: str) -> Tokens: ...
    def refresh(self, refresh_token: str) -> Tokens: ...
    def account_email(self, access: str) -> str: ...
    def start_cursor(self, access: str) -> str | None: ...
    def initial_page(self, access: str, since: datetime, page_token: str | None
                     ) -> tuple[list[Header], str | None, str | None]: ...
    def changes(self, access: str, cursor: str) -> tuple[list[Header], str]: ...
    def body(self, access: str, message_id: str) -> str: ...
    def subscribe(self, access: str, notification_url: str, client_state: str
                  ) -> tuple[str | None, datetime | None]: ...
    def unsubscribe(self, access: str, subscription_id: str | None) -> None: ...
    def revoke(self, tokens: Tokens) -> None: ...


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _raise_for(resp: httpx.Response) -> None:
    if resp.status_code in (400, 401) and ("invalid_grant" in resp.text or resp.status_code == 401):
        raise AuthError(f"{resp.status_code}: authorization no longer valid")
    if resp.status_code == 403 and "insufficient" in resp.text.lower():
        raise AuthError("403: the mailbox permission was removed")
    if resp.status_code in (404, 410) and ("history" in str(resp.request.url) or "delta" in str(resp.request.url)):
        raise CursorExpired(f"{resp.status_code}: sync cursor expired")
    if resp.status_code >= 400:
        raise MailError(f"{resp.status_code}: {resp.text[:200]}")


def _client() -> httpx.Client:
    return httpx.Client(timeout=get_settings().http_timeout_seconds)


def _tokens(data: dict[str, Any], refresh_fallback: str | None = None) -> Tokens:
    return Tokens(access_token=data["access_token"], refresh_token=data.get("refresh_token") or refresh_fallback,
                  expires_at=utcnow() + timedelta(seconds=int(data.get("expires_in", 3600))),
                  scopes=str(data.get("scope", "")).split())


# --- Gmail ---------------------------------------------------------------------------------------

class GmailProvider:
    name = "gmail"
    api = "https://gmail.googleapis.com/gmail/v1/users/me"

    def configured(self) -> bool:
        s = get_settings()
        return bool(s.google_client_id and s.google_client_secret)

    def authorize_url(self, state: str, challenge: str, redirect_uri: str) -> str:
        q = {"client_id": get_settings().google_client_id, "redirect_uri": redirect_uri, "response_type": "code",
             "scope": " ".join(GMAIL_SCOPES), "access_type": "offline", "prompt": "consent", "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256", "include_granted_scopes": "false"}
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(q)

    def _token(self, data: dict[str, str]) -> dict[str, Any]:
        s = get_settings()
        assert s.google_client_secret is not None
        with _client() as c:
            r = c.post("https://oauth2.googleapis.com/token", data={
                **data, "client_id": s.google_client_id or "", "client_secret": s.google_client_secret.get_secret_value()})
        _raise_for(r)
        return dict(r.json())

    def exchange_code(self, code: str, verifier: str, redirect_uri: str) -> Tokens:
        return _tokens(self._token({"code": code, "code_verifier": verifier, "redirect_uri": redirect_uri,
                                    "grant_type": "authorization_code"}))

    def refresh(self, refresh_token: str) -> Tokens:
        return _tokens(self._token({"refresh_token": refresh_token, "grant_type": "refresh_token"}), refresh_token)

    def _get(self, access: str, path: str, **params: Any) -> dict[str, Any]:
        with _client() as c:
            r = c.get(self.api + path, params=params, headers={"Authorization": f"Bearer {access}"})
        _raise_for(r)
        return dict(r.json())

    def account_email(self, access: str) -> str:
        return str(self._get(access, "/profile")["emailAddress"])

    def start_cursor(self, access: str) -> str | None:
        return str(self._get(access, "/profile")["historyId"])

    def _header(self, access: str, mid: str) -> Header:
        d = self._get(access, f"/messages/{mid}", format="metadata",
                      metadataHeaders=["From", "Subject", "Date", "Message-ID", "In-Reply-To"])
        h = {x["name"].lower(): x["value"] for x in d.get("payload", {}).get("headers", [])}
        name, addr = parseaddr(h.get("from", ""))
        received = None
        if d.get("internalDate"):
            received = datetime.fromtimestamp(int(d["internalDate"]) / 1000, tz=utcnow().tzinfo)
        elif h.get("date"):
            try:
                received = as_utc(parsedate_to_datetime(h["date"]))
            except (TypeError, ValueError):
                received = None
        return Header(id=mid, thread_id=d.get("threadId"), internet_message_id=h.get("message-id"),
                      in_reply_to=h.get("in-reply-to"), from_address=addr.lower(), from_name=name,
                      subject=h.get("subject", "")[:500], received_at=received, snippet=d.get("snippet", "")[:500])

    def initial_page(self, access: str, since: datetime, page_token: str | None
                     ) -> tuple[list[Header], str | None, str | None]:
        params: dict[str, Any] = {"q": f"{GMAIL_QUERY} after:{int(since.timestamp())}", "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        d = self._get(access, "/messages", **params)
        return [self._header(access, m["id"]) for m in d.get("messages", [])], d.get("nextPageToken"), None

    def changes(self, access: str, cursor: str) -> tuple[list[Header], str]:
        ids: list[str] = []
        token: str | None = None
        latest = cursor
        while True:
            params: dict[str, Any] = {"startHistoryId": cursor, "historyTypes": "messageAdded", "labelId": "INBOX"}
            if token:
                params["pageToken"] = token
            d = self._get(access, "/history", **params)
            for h in d.get("history", []):
                ids += [m["message"]["id"] for m in h.get("messagesAdded", [])]
            latest = str(d.get("historyId", latest))
            token = d.get("nextPageToken")
            if not token:
                break
        return [self._header(access, i) for i in dict.fromkeys(ids)], latest

    def body(self, access: str, message_id: str) -> str:
        d = self._get(access, f"/messages/{message_id}", format="full")
        plain: list[str] = []
        html: list[str] = []

        def walk(part: dict[str, Any]) -> None:
            data = part.get("body", {}).get("data")
            if data:
                text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
                (plain if part.get("mimeType") == "text/plain" else html if part.get("mimeType") == "text/html"
                 else []).append(text)
            for p in part.get("parts", []) or []:
                walk(p)

        walk(d.get("payload", {}))
        text = "\n".join(plain) if plain else html_to_text("\n".join(html))
        return text[:BODY_LIMIT]

    def subscribe(self, access: str, notification_url: str, client_state: str) -> tuple[str | None, datetime | None]:
        topic = get_settings().gmail_pubsub_topic
        if not topic:
            return None, None  # polling fallback
        with _client() as c:
            r = c.post(self.api + "/watch", headers={"Authorization": f"Bearer {access}"},
                       json={"topicName": topic, "labelIds": ["INBOX"], "labelFilterBehavior": "include"})
        _raise_for(r)
        d = r.json()
        return "gmail-watch", datetime.fromtimestamp(int(d["expiration"]) / 1000, tz=utcnow().tzinfo)

    def unsubscribe(self, access: str, subscription_id: str | None) -> None:
        if subscription_id:
            with _client() as c:
                c.post(self.api + "/stop", headers={"Authorization": f"Bearer {access}"})

    def revoke(self, tokens: Tokens) -> None:
        with _client() as c:
            c.post("https://oauth2.googleapis.com/revoke", data={"token": tokens.refresh_token or tokens.access_token})


# --- Microsoft Graph -----------------------------------------------------------------------------

class OutlookProvider:
    name = "outlook"
    graph = "https://graph.microsoft.com/v1.0"
    select = "id,conversationId,internetMessageId,subject,from,receivedDateTime,bodyPreview"

    def _base(self) -> str:
        return f"https://login.microsoftonline.com/{get_settings().microsoft_tenant}/oauth2/v2.0"

    def configured(self) -> bool:
        s = get_settings()
        return bool(s.microsoft_client_id and s.microsoft_client_secret)

    def authorize_url(self, state: str, challenge: str, redirect_uri: str) -> str:
        q = {"client_id": get_settings().microsoft_client_id, "response_type": "code", "redirect_uri": redirect_uri,
             "response_mode": "query", "scope": " ".join(GRAPH_SCOPES), "state": state, "prompt": "consent",
             "code_challenge": challenge, "code_challenge_method": "S256"}
        return f"{self._base()}/authorize?" + urlencode(q)

    def _token(self, data: dict[str, str]) -> dict[str, Any]:
        s = get_settings()
        assert s.microsoft_client_secret is not None
        with _client() as c:
            r = c.post(f"{self._base()}/token", data={**data, "client_id": s.microsoft_client_id or "",
                                                      "client_secret": s.microsoft_client_secret.get_secret_value(),
                                                      "scope": " ".join(GRAPH_SCOPES)})
        _raise_for(r)
        return dict(r.json())

    def exchange_code(self, code: str, verifier: str, redirect_uri: str) -> Tokens:
        return _tokens(self._token({"code": code, "code_verifier": verifier, "redirect_uri": redirect_uri,
                                    "grant_type": "authorization_code"}))

    def refresh(self, refresh_token: str) -> Tokens:
        return _tokens(self._token({"refresh_token": refresh_token, "grant_type": "refresh_token"}), refresh_token)

    def _req(self, access: str, method: str, url: str, **kw: Any) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {access}", **kw.pop("headers", {})}
        with _client() as c:
            r = c.request(method, url if url.startswith("http") else self.graph + url, headers=headers, **kw)
        _raise_for(r)
        return dict(r.json()) if r.content else {}

    def account_email(self, access: str) -> str:
        d = self._req(access, "GET", "/me", params={"$select": "mail,userPrincipalName"})
        return str(d.get("mail") or d.get("userPrincipalName"))

    def start_cursor(self, access: str) -> str | None:
        return None  # the delta query that performs the first sync returns the cursor

    @staticmethod
    def _header(m: dict[str, Any]) -> Header:
        frm = (m.get("from") or {}).get("emailAddress") or {}
        received = None
        if m.get("receivedDateTime"):
            received = as_utc(datetime.fromisoformat(m["receivedDateTime"].replace("Z", "+00:00")))
        return Header(id=m["id"], thread_id=m.get("conversationId"), internet_message_id=m.get("internetMessageId"),
                      in_reply_to=None, from_address=str(frm.get("address", "")).lower(), from_name=frm.get("name", ""),
                      subject=(m.get("subject") or "")[:500], received_at=received,
                      snippet=(m.get("bodyPreview") or "")[:500])

    def initial_page(self, access: str, since: datetime, page_token: str | None
                     ) -> tuple[list[Header], str | None, str | None]:
        url = page_token or (f"/me/mailFolders/inbox/messages/delta?$select={self.select}"
                             f"&$filter=receivedDateTime ge {since.strftime('%Y-%m-%dT%H:%M:%SZ')}")
        d = self._req(access, "GET", url, headers={"Prefer": "odata.maxpagesize=50"})
        items = [self._header(m) for m in d.get("value", []) if "@removed" not in m]
        return items, d.get("@odata.nextLink"), d.get("@odata.deltaLink")

    def changes(self, access: str, cursor: str) -> tuple[list[Header], str]:
        out: list[Header] = []
        url: str | None = cursor
        delta = cursor
        while url:
            d = self._req(access, "GET", url, headers={"Prefer": "odata.maxpagesize=50"})
            out += [self._header(m) for m in d.get("value", []) if "@removed" not in m]
            url = d.get("@odata.nextLink")
            delta = d.get("@odata.deltaLink", delta)
        return out, delta

    def body(self, access: str, message_id: str) -> str:
        d = self._req(access, "GET", f"/me/messages/{message_id}", params={"$select": "uniqueBody,body"},
                      headers={"Prefer": 'outlook.body-content-type="text"'})
        content = ((d.get("uniqueBody") or {}).get("content") or (d.get("body") or {}).get("content") or "")
        return content[:BODY_LIMIT]

    def subscribe(self, access: str, notification_url: str, client_state: str) -> tuple[str | None, datetime | None]:
        if not notification_url.startswith("https://"):
            return None, None  # Graph only delivers to public HTTPS endpoints; polling fallback
        expires = utcnow() + timedelta(days=2)
        d = self._req(access, "POST", "/subscriptions", json={
            "changeType": "created", "notificationUrl": notification_url, "clientState": client_state,
            "resource": "me/mailFolders('inbox')/messages", "expirationDateTime": expires.isoformat()})
        return d.get("id"), expires

    def renew(self, access: str, subscription_id: str) -> datetime:
        expires = utcnow() + timedelta(days=2)
        self._req(access, "PATCH", f"/subscriptions/{subscription_id}",
                  json={"expirationDateTime": expires.isoformat()})
        return expires

    def unsubscribe(self, access: str, subscription_id: str | None) -> None:
        if subscription_id:
            with _client() as c:
                c.delete(f"{self.graph}/subscriptions/{subscription_id}", headers={"Authorization": f"Bearer {access}"})

    def revoke(self, tokens: Tokens) -> None:
        return None  # Graph has no per-app token revocation endpoint; tokens are deleted and the user can
        # remove the app at https://myapplications.microsoft.com


# --- Fake provider (tests and local demos) -------------------------------------------------------

@dataclass
class FakeMessage:
    header: Header
    body: str


class FakeMailbox:
    def __init__(self, email: str):
        self.email = email
        self.messages: list[FakeMessage] = []
        self.fail_auth = False
        self.fail_transient = 0
        self.cursor_expired = False


class FakeProvider:
    """In-memory provider: tokens are 'fake:<email>'; the history cursor is the message count."""
    name = "fake"
    boxes: dict[str, FakeMailbox] = {}

    def __init__(self, name: str = "gmail"):
        self.name = name

    @classmethod
    def box(cls, email: str) -> FakeMailbox:
        return cls.boxes.setdefault(email, FakeMailbox(email))

    def configured(self) -> bool:
        return True

    def authorize_url(self, state: str, challenge: str, redirect_uri: str) -> str:
        return f"https://fake-oauth.test/authorize?{urlencode({'state': state, 'redirect_uri': redirect_uri})}"

    def exchange_code(self, code: str, verifier: str, redirect_uri: str) -> Tokens:
        return Tokens(f"fake:{code}", f"refresh:{code}", utcnow() + timedelta(hours=1), ["mail.read"])

    def refresh(self, refresh_token: str) -> Tokens:
        email = refresh_token.split(":", 1)[1]
        if self.box(email).fail_auth:
            raise AuthError("invalid_grant")
        return Tokens(f"fake:{email}", refresh_token, utcnow() + timedelta(hours=1), ["mail.read"])

    def _box_for(self, access: str) -> FakeMailbox:
        box = self.box(access.split(":", 1)[1])
        if box.fail_auth:
            raise AuthError("401")
        if box.fail_transient:
            box.fail_transient -= 1
            raise MailError("503: temporarily unavailable")
        return box

    def account_email(self, access: str) -> str:
        return self._box_for(access).email

    def start_cursor(self, access: str) -> str | None:
        return str(len(self._box_for(access).messages))

    def initial_page(self, access: str, since: datetime, page_token: str | None
                     ) -> tuple[list[Header], str | None, str | None]:
        box = self._box_for(access)
        start = int(page_token or 0)
        page = box.messages[start:start + 2]
        nxt = str(start + 2) if start + 2 < len(box.messages) else None
        return ([m.header for m in page if m.header.received_at is None or m.header.received_at >= since], nxt,
                None if nxt else str(len(box.messages)))

    def changes(self, access: str, cursor: str) -> tuple[list[Header], str]:
        box = self._box_for(access)
        if box.cursor_expired:
            box.cursor_expired = False
            raise CursorExpired("404")
        return [m.header for m in box.messages[int(cursor):]], str(len(box.messages))

    def body(self, access: str, message_id: str) -> str:
        return next(m.body for m in self._box_for(access).messages if m.header.id == message_id)

    def subscribe(self, access: str, notification_url: str, client_state: str) -> tuple[str | None, datetime | None]:
        return f"sub-{self.name}", utcnow() + timedelta(days=2)

    def renew(self, access: str, subscription_id: str) -> datetime:
        return utcnow() + timedelta(days=2)

    def unsubscribe(self, access: str, subscription_id: str | None) -> None:
        return None

    def revoke(self, tokens: Tokens) -> None:
        return None


_OVERRIDES: dict[str, MailProvider] = {}


def get_provider(name: str) -> MailProvider:
    if name in _OVERRIDES:
        return _OVERRIDES[name]
    if name == "gmail":
        return GmailProvider()
    if name == "outlook":
        return OutlookProvider()
    raise KeyError(name)


def use_provider(name: str, provider: MailProvider | None) -> None:
    """Test hook: replace a provider (None restores the real one)."""
    if provider is None:
        _OVERRIDES.pop(name, None)
    else:
        _OVERRIDES[name] = provider
