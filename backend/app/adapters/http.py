"""Shared async HTTP client: per-host rate limiting, timeouts, retries with exponential backoff."""
from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import defaultdict
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.logging import log
from app.core.security import UnsafeURLError, validate_public_url

logger = logging.getLogger("jobradar.http")
RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}
USER_AGENT = "JobRadarAI/0.1 (personal job monitor; respects rate limits)"


class FetchError(Exception):
    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class HostRateLimiter:
    """Token bucket per host so concurrent sources on one ATS share a polite request rate."""

    def __init__(self, rate_per_second: float, burst: int = 2):
        self.rate = max(rate_per_second, 0.01)
        self.burst = burst
        self._tokens: dict[str, float] = defaultdict(lambda: float(burst))
        self._updated: dict[str, float] = defaultdict(time.monotonic)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def acquire(self, host: str) -> None:
        async with self._locks[host]:
            while True:
                now = time.monotonic()
                elapsed = now - self._updated[host]
                self._updated[host] = now
                self._tokens[host] = min(self.burst, self._tokens[host] + elapsed * self.rate)
                if self._tokens[host] >= 1:
                    self._tokens[host] -= 1
                    return
                await asyncio.sleep((1 - self._tokens[host]) / self.rate)


class HttpClient:
    def __init__(self, *, timeout: float = 20.0, rate_per_second: float = 2.0, max_retries: int = 3,
                 backoff_base: float = 1.0, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 10.0)),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            follow_redirects=False, transport=transport,
        )
        self.limiter = HostRateLimiter(rate_per_second)
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.requests = 0

    async def __aenter__(self) -> HttpClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _send(self, url: str, params: dict[str, Any] | None, *, public_only: bool) -> httpx.Response:
        current = url
        for _hop in range(5):
            if public_only:
                try:
                    await asyncio.to_thread(validate_public_url, current)
                except UnsafeURLError as exc:
                    raise FetchError(str(exc)) from exc
            host = urlsplit(current).hostname or ""
            await self.limiter.acquire(host)
            self.requests += 1
            resp = await self._client.get(current, params=params)
            if resp.is_redirect and resp.headers.get("location"):
                current = urljoin(current, resp.headers["location"])
                params = None
                continue
            return resp
        raise FetchError("Too many redirects")

    async def get(self, url: str, params: dict[str, Any] | None = None, *, public_only: bool = False) -> httpx.Response:
        attempt = 0
        while True:
            try:
                resp = await self._send(url, params, public_only=public_only)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                err = FetchError(f"Network error: {type(exc).__name__}", retryable=True)
            else:
                if resp.status_code < 400:
                    return resp
                retryable = resp.status_code in RETRY_STATUSES
                err = FetchError(f"HTTP {resp.status_code} from {urlsplit(url).hostname}",
                                 status=resp.status_code, retryable=retryable)
                if retryable and attempt < self.max_retries:
                    delay = self._retry_after(resp) or self._backoff(attempt)
                    log(logger, logging.WARNING, "retrying request", url=url, status=resp.status_code,
                        attempt=attempt + 1, delay=round(delay, 2))
                    await asyncio.sleep(delay)
                    attempt += 1
                    continue
                raise err
            if attempt >= self.max_retries:
                raise err
            delay = self._backoff(attempt)
            log(logger, logging.WARNING, "retrying after network error", url=url, attempt=attempt + 1)
            await asyncio.sleep(delay)
            attempt += 1

    async def get_json(self, url: str, params: dict[str, Any] | None = None, *, public_only: bool = False) -> Any:
        resp = await self.get(url, params, public_only=public_only)
        try:
            return resp.json()
        except ValueError as exc:
            raise FetchError(f"Invalid JSON from {urlsplit(url).hostname}") from exc

    def _backoff(self, attempt: int) -> float:
        return min(self.backoff_base * (2 ** attempt), 30.0) * (0.75 + random.random() * 0.5)

    @staticmethod
    def _retry_after(resp: httpx.Response) -> float | None:
        value = resp.headers.get("retry-after")
        if not value:
            return None
        try:
            return min(float(value), 120.0)
        except ValueError:
            return None
