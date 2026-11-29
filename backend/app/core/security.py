"""Security helpers: SSRF-safe URL fetching, HTML sanitizing, upload validation, password hashing."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import ipaddress
import re
import secrets
import socket
import zipfile
from io import BytesIO
from urllib.parse import urljoin, urlsplit

import httpx
import nh3

ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {None, 80, 443, 8080, 8443}
MAX_FETCH_BYTES = 3 * 1024 * 1024
MAX_REDIRECTS = 4


class UnsafeURLError(ValueError):
    pass


def _ip_is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
        or ip.is_reserved or ip.is_unspecified or not ip.is_global
    )


def validate_public_url(url: str, *, resolve: bool = True) -> str:
    """Reject URLs that could reach internal infrastructure. Returns the normalized URL."""
    url = (url or "").strip()
    if len(url) > 2048:
        raise UnsafeURLError("URL is too long")
    parts = urlsplit(url)
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UnsafeURLError("Only http and https URLs are allowed")
    if not parts.hostname:
        raise UnsafeURLError("URL has no host")
    if parts.username or parts.password:
        raise UnsafeURLError("Credentials in URLs are not allowed")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError("Invalid port") from exc
    if port not in ALLOWED_PORTS:
        raise UnsafeURLError("Port is not allowed")
    host = parts.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".internal") or host.endswith(".local"):
        raise UnsafeURLError("Internal host names are not allowed")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not _ip_is_public(literal):
            raise UnsafeURLError("Private or reserved addresses are not allowed")
    elif resolve:
        try:
            infos = socket.getaddrinfo(host, port or 443, proto=socket.IPPROTO_TCP)
        except socket.gaierror as exc:
            raise UnsafeURLError(f"Host could not be resolved: {host}") from exc
        for info in infos:
            if not _ip_is_public(ipaddress.ip_address(info[4][0])):
                raise UnsafeURLError("Host resolves to a private or reserved address")
    return url


async def safe_fetch(url: str, *, timeout: float = 15.0, accept: str = "text/html,application/json;q=0.9,*/*;q=0.5") -> tuple[str, str]:
    """Fetch a user-supplied URL with SSRF checks on every redirect hop. Returns (final_url, text)."""
    current = url
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False,
                                 headers={"User-Agent": "JobRadarAI/0.1 (+job-import)", "Accept": accept}) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await asyncio.to_thread(validate_public_url, current)
            async with client.stream("GET", current) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("location")
                    if not location:
                        raise UnsafeURLError("Redirect without location")
                    current = urljoin(current, location)
                    continue
                resp.raise_for_status()
                chunks: list[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_FETCH_BYTES:
                        raise UnsafeURLError("Response is too large")
                    chunks.append(chunk)
                body = b"".join(chunks)
                return current, body.decode(resp.encoding or "utf-8", errors="replace")
    raise UnsafeURLError("Too many redirects")


# --- HTML ---------------------------------------------------------------------------------------

_SAFE_TAGS = {"p", "br", "ul", "ol", "li", "strong", "b", "em", "i", "u", "h1", "h2", "h3", "h4", "h5", "h6",
              "blockquote", "code", "pre", "a", "span", "div", "table", "thead", "tbody", "tr", "th", "td", "hr"}


def sanitize_html(raw: str | None) -> str:
    """Allow-list sanitizer for third-party job description HTML. Links open safely in a new tab."""
    if not raw:
        return ""
    text = raw
    if "&lt;" in text and "<" not in text:  # Greenhouse returns entity-escaped HTML
        text = html.unescape(text)
    return nh3.clean(
        text, tags=_SAFE_TAGS, attributes={"a": {"href", "title"}},
        url_schemes={"http", "https", "mailto"}, link_rel="noopener noreferrer nofollow",
        set_tag_attribute_values={"a": {"target": "_blank"}},
    )


_BLOCK = re.compile(r"</?(p|div|br|li|h[1-6]|tr|ul|ol|table|section|article)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")


def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = raw
    if "&lt;" in text and "<" not in text:
        text = html.unescape(text)
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?i)<li[^>]*>", "\n- ", text)
    text = _BLOCK.sub("\n", text)
    text = html.unescape(_TAG.sub(" ", text))
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip()


# --- Uploads ------------------------------------------------------------------------------------

class UploadRejected(ValueError):
    pass


def detect_upload_kind(filename: str, data: bytes, max_bytes: int) -> str:
    """Validate an uploaded resume by size, extension and magic bytes. Returns pdf|docx|txt|json."""
    if not data:
        raise UploadRejected("The file is empty")
    if len(data) > max_bytes:
        raise UploadRejected(f"The file is larger than {max_bytes // (1024 * 1024)} MB")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise UploadRejected("The file is not a valid PDF")
        return "pdf"
    if ext == "docx":
        if not data.startswith(b"PK\x03\x04"):
            raise UploadRejected("The file is not a valid DOCX")
        try:
            with zipfile.ZipFile(BytesIO(data)) as zf:
                names = zf.namelist()
                if "word/document.xml" not in names or len(names) > 500:
                    raise UploadRejected("The file is not a valid DOCX")
                if sum(i.file_size for i in zf.infolist()) > 50 * 1024 * 1024:
                    raise UploadRejected("The DOCX expands to an unsafe size")
        except zipfile.BadZipFile as exc:
            raise UploadRejected("The file is not a valid DOCX") from exc
        return "docx"
    if ext in ("txt", "md", "json"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UploadRejected("Text files must be UTF-8") from exc
        if b"\x00" in data:
            raise UploadRejected("Text files must not contain binary data")
        return "json" if ext == "json" else "txt"
    raise UploadRejected("Supported formats: PDF, DOCX, TXT, JSON")


# --- Passwords and tokens -----------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if algo != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest.hex(), digest_hex)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sha256_hex(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()
