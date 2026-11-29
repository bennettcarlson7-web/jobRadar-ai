"""RSS/Atom feeds, manual URL or text imports, and the synthetic demo source."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

import feedparser

from app.adapters.ats import normalize_ashby, normalize_greenhouse, normalize_lever
from app.adapters.base import (
    NormalizedJob,
    SourceAdapter,
    SourceConfig,
    normalize_employment,
    normalize_workplace,
)
from app.adapters.http import FetchError, HttpClient
from app.core.security import html_to_text, sanitize_html, sha256_hex, validate_public_url
from app.core.text import parse_salary
from app.core.timeutil import parse_timestamp, utcnow


class RSSAdapter(SourceAdapter):
    kind = "rss"
    label = "RSS / Atom feed"

    def validate_config(self, source: SourceConfig) -> None:
        validate_public_url(source.feed_url, resolve=False)

    async def fetch(self, source: SourceConfig, http: HttpClient) -> list[NormalizedJob]:
        self.validate_config(source)
        resp = await http.get(source.feed_url, public_only=True)
        return parse_feed(resp.text, source.company_name)


def parse_feed(text: str, company_name: str = "") -> list[NormalizedJob]:
    parsed = feedparser.parse(text)
    if parsed.bozo and not parsed.entries:
        raise FetchError("Feed could not be parsed")
    out: list[NormalizedJob] = []
    for e in parsed.entries:
        link = e.get("link") or ""
        ext = e.get("id") or link or sha256_hex(e.get("title", ""))
        summary = e.get("summary") or ""
        if e.get("content"):
            summary = e["content"][0].get("value") or summary
        published = parse_timestamp(e.get("published")) if e.get("published") else None
        updated = parse_timestamp(e.get("updated")) if e.get("updated") else None
        text_body = html_to_text(summary)
        job = NormalizedJob(
            external_id=str(ext)[:200], title=(e.get("title") or "").strip(), apply_url=link,
            description_html=sanitize_html(summary), description_text=text_body,
            location_text=e.get("location", "") or "",
            workplace_type=normalize_workplace(None, f"{e.get('title', '')} {e.get('location', '')}"),
            published_at=published, published_at_source="rss.published" if published else None,
            published_confidence="medium" if published else "none",
            source_updated_at=updated if updated != published else None,
            company_name=company_name or None,
            raw={"id": e.get("id"), "link": link},
        )
        sal = parse_salary(text_body)
        if sal:
            job.salary_min, job.salary_max = float(sal["min"]), float(sal["max"])  # type: ignore[arg-type]
            job.salary_currency, job.salary_interval, job.salary_text = (
                str(sal["currency"]), str(sal["interval"]), str(sal["text"]))
        if job.title:
            out.append(job)
    return out


class ManualAdapter(SourceAdapter):
    """Manually imported jobs. Never polled; jobs arrive through import_from_url / import_from_text."""
    kind = "manual"
    label = "Manual imports"
    pollable = False

    def validate_config(self, source: SourceConfig) -> None:
        return None

    async def fetch(self, source: SourceConfig, http: HttpClient) -> list[NormalizedJob]:
        return []


_GH = re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?P<board>[\w.-]+)/jobs/(?P<id>\d+)")
_GH_EMBED = re.compile(r"greenhouse\.io/embed/job_app\?(?:.*&)?for=(?P<board>[\w.-]+)&(?:.*&)?token=(?P<id>\d+)")
_LEVER = re.compile(r"jobs\.(?P<eu>eu\.)?lever\.co/(?P<board>[\w.-]+)/(?P<id>[0-9a-f-]{36})")
_ASHBY = re.compile(r"jobs\.ashbyhq\.com/(?P<board>[\w.%-]+)/(?P<id>[0-9a-f-]{36})")


def detect_ats_url(url: str) -> tuple[str, str, str, bool] | None:
    """(kind, board, job_id, eu) for a recognized ATS posting URL."""
    for pattern, kind in ((_GH, "greenhouse"), (_GH_EMBED, "greenhouse"), (_LEVER, "lever"), (_ASHBY, "ashby")):
        m = pattern.search(url)
        if m:
            return kind, m.group("board"), m.group("id"), bool(m.groupdict().get("eu"))
    return None


async def import_from_url(url: str, http: HttpClient) -> tuple[NormalizedJob, str | None, tuple[str, str] | None]:
    """Resolve a job URL into a normalized job. Returns (job, company_name, (ats_kind, board) or None)."""
    validate_public_url(url)
    ats = detect_ats_url(url)
    if ats:
        kind, board, job_id, eu = ats
        if kind == "greenhouse":
            data = await http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}")
            job = normalize_greenhouse(data, board)
        elif kind == "lever":
            host = "api.eu.lever.co" if eu else "api.lever.co"
            data = await http.get_json(f"https://{host}/v0/postings/{board}/{job_id}", {"mode": "json"})
            job = normalize_lever(data)
        else:
            data = await http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}",
                                       {"includeCompensation": "true"})
            match = next((j for j in data.get("jobs", []) if j.get("id") == job_id), None)
            if not match:
                raise FetchError("The Ashby posting is no longer listed")
            job = normalize_ashby(match)
        return job, job.company_name, (kind, board)
    resp = await http.get(url, public_only=True)
    job, company = parse_job_page(resp.text, str(resp.url))
    return job, company, None


def _jsonld_blocks(html: str) -> list[Any]:
    out: list[Any] = []
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        for item in stack:
            if isinstance(item, dict) and "@graph" in item:
                out.extend(item["@graph"])
            else:
                out.append(item)
    return out


def parse_job_page(html: str, url: str) -> tuple[NormalizedJob, str | None]:
    """Extract a posting from an employer page. Prefers schema.org JobPosting JSON-LD."""
    for item in _jsonld_blocks(html):
        if isinstance(item, dict) and item.get("@type") in ("JobPosting", ["JobPosting"]):
            desc = item.get("description") or ""
            org = item.get("hiringOrganization") or {}
            locs = item.get("jobLocation") or []
            locs = locs if isinstance(locs, list) else [locs]
            loc_names = []
            for loc in locs:
                addr = (loc or {}).get("address") or {}
                if isinstance(addr, dict):
                    loc_names.append(", ".join(filter(None, [addr.get("addressLocality"), addr.get("addressRegion"),
                                                             addr.get("addressCountry") if isinstance(addr.get("addressCountry"), str) else None])))
            remote = str(item.get("jobLocationType", "")).upper() == "TELECOMMUTE"
            posted = parse_timestamp(item.get("datePosted"))
            emp = item.get("employmentType")
            emp = emp[0] if isinstance(emp, list) and emp else emp
            job = NormalizedJob(
                external_id=str((item.get("identifier") or {}).get("value") if isinstance(item.get("identifier"), dict)
                                else item.get("identifier") or sha256_hex(url)[:32]),
                title=(item.get("title") or "").strip(), apply_url=item.get("url") or url,
                description_html=sanitize_html(desc), description_text=html_to_text(desc),
                location_text="; ".join(n for n in loc_names if n) or ("Remote" if remote else ""),
                workplace_type="remote" if remote else normalize_workplace(None, " ".join(loc_names)),
                employment_type=normalize_employment(str(emp) if emp else None),
                published_at=posted, published_at_source="jsonld.datePosted" if posted else None,
                published_confidence="medium" if posted else "none",
                company_name=org.get("name") if isinstance(org, dict) else None,
                raw={"url": url, "validThrough": item.get("validThrough")},
            )
            return job, job.company_name
    title_m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    text = html_to_text(re.sub(r"(?is)<(nav|header|footer)[^>]*>.*?</\1>", " ", html))
    if len(text) < 200:
        raise FetchError("The page did not contain a readable job description")
    host = urlsplit(url).hostname or ""
    return NormalizedJob(
        external_id=sha256_hex(url)[:32], title=html_to_text(title_m.group(1)) if title_m else "Untitled role",
        apply_url=url, description_text=text[:20000], description_html="", raw={"url": url},
    ), host


def job_from_text(title: str, description: str, apply_url: str = "", location: str = "",
                  employment_type: str | None = None, workplace_type: str | None = None) -> NormalizedJob:
    return NormalizedJob(
        external_id="text-" + sha256_hex(f"{title}\n{description}\n{utcnow().isoformat()}")[:24],
        title=title.strip(), apply_url=apply_url, description_text=description.strip(),
        description_html="", location_text=location,
        workplace_type=workplace_type or normalize_workplace(None, location),
        employment_type=normalize_employment(employment_type),
    )


class DemoAdapter(SourceAdapter):
    """Synthetic, clearly labeled demo jobs (see app/demo.py). Never live vacancies."""
    kind = "demo"
    label = "Synthetic demo data"

    def validate_config(self, source: SourceConfig) -> None:
        return None

    async def fetch(self, source: SourceConfig, http: HttpClient) -> list[NormalizedJob]:
        from app.demo import demo_jobs_for_board

        return demo_jobs_for_board(source.board_token)
