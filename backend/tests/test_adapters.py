"""Source adapters: normalization, timestamp provenance, retries and failure handling."""
from __future__ import annotations

import json

import httpx
import pytest
import respx

from app.adapters.ats import AshbyAdapter, GreenhouseAdapter, LeverAdapter, normalize_greenhouse
from app.adapters.base import SourceConfig, canonicalize_url
from app.adapters.feeds import detect_ats_url, parse_feed, parse_job_page
from app.adapters.http import FetchError, HttpClient
from tests.conftest import FIXTURES


def load(name: str):  # type: ignore[no-untyped-def]
    return json.loads((FIXTURES / "ats" / name).read_text(encoding="utf-8"))


def cfg(kind: str, board: str = "examplefixture") -> SourceConfig:
    return SourceConfig(id=1, kind=kind, board_token=board, company_name="Example Fixture")


@respx.mock
async def test_greenhouse_normalization_and_provenance() -> None:
    respx.get("https://boards-api.greenhouse.io/v1/boards/examplefixture/jobs").mock(
        return_value=httpx.Response(200, json=load("greenhouse_jobs.json")))
    async with HttpClient(backoff_base=0) as http:
        jobs = await GreenhouseAdapter().fetch(cfg("greenhouse"), http)
    first, second = jobs
    assert first.external_id == "4012345"
    assert first.requisition_id == "ENG-1042"
    assert first.published_at is not None and first.published_at.isoformat() == "2026-11-20T14:00:00+00:00"
    assert first.published_at_source == "greenhouse.first_published"
    assert first.published_confidence == "high"
    assert first.source_updated_at is not None and first.source_updated_at.day == 27
    assert first.workplace_type == "remote" and first.employment_type == "full_time"
    assert (first.salary_min, first.salary_max, first.salary_currency) == (170000, 210000, "USD")
    # External HTML is sanitized: no script, no event handlers.
    assert "<script" not in first.description_html and "onclick" not in first.description_html
    # Without first_published, updated_at must NOT be used as a publication time.
    assert second.published_at is None and second.published_confidence == "none"
    assert second.source_updated_at is not None


@respx.mock
async def test_lever_pagination_and_salary() -> None:
    page = load("lever_postings.json")
    route = respx.get("https://api.lever.co/v0/postings/examplefixture")
    route.side_effect = [httpx.Response(200, json=page * 100), httpx.Response(200, json=page)]
    async with HttpClient(backoff_base=0) as http:
        LeverAdapter.page_size = 100
        jobs = await LeverAdapter().fetch(cfg("lever"), http)
    assert route.call_count == 2
    j = jobs[0]
    assert j.published_confidence == "medium" and j.published_at_source == "lever.createdAt"
    assert j.salary_currency == "EUR" and j.salary_interval == "year" and j.salary_min == 80000
    assert "Go" in j.description_text and j.workplace_type == "remote"


@respx.mock
async def test_lever_eu_region_host() -> None:
    route = respx.get("https://api.eu.lever.co/v0/postings/examplefixture").mock(return_value=httpx.Response(200, json=[]))
    async with HttpClient() as http:
        c = cfg("lever")
        c.region = "eu"
        assert await LeverAdapter().fetch(c, http) == []
    assert route.called


@respx.mock
async def test_ashby_skips_unlisted_and_reads_compensation() -> None:
    respx.get("https://api.ashbyhq.com/posting-api/job-board/examplefixture").mock(
        return_value=httpx.Response(200, json=load("ashby_jobs.json")))
    async with HttpClient() as http:
        jobs = await AshbyAdapter().fetch(cfg("ashby"), http)
    assert len(jobs) == 1
    j = jobs[0]
    assert j.published_confidence == "high" and j.employment_type == "full_time"
    assert j.salary_min == 150000 and j.salary_currency == "USD"
    assert "Toronto" in j.location_text


@respx.mock
async def test_retries_on_429_then_succeeds() -> None:
    route = respx.get("https://boards-api.greenhouse.io/v1/boards/acme/jobs")
    route.side_effect = [httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(503),
                         httpx.Response(200, json={"jobs": []})]
    async with HttpClient(backoff_base=0) as http:
        assert await GreenhouseAdapter().fetch(cfg("greenhouse", "acme"), http) == []
        assert http.requests == 3


@respx.mock
async def test_gives_up_after_max_retries_and_does_not_retry_404() -> None:
    respx.get("https://boards-api.greenhouse.io/v1/boards/acme/jobs").mock(return_value=httpx.Response(500))
    respx.get("https://boards-api.greenhouse.io/v1/boards/missing/jobs").mock(return_value=httpx.Response(404))
    async with HttpClient(backoff_base=0, max_retries=2) as http:
        with pytest.raises(FetchError):
            await GreenhouseAdapter().fetch(cfg("greenhouse", "acme"), http)
        assert http.requests == 3
        with pytest.raises(FetchError) as err:
            await GreenhouseAdapter().fetch(cfg("greenhouse", "missing"), http)
        assert err.value.status == 404 and http.requests == 4


@respx.mock
async def test_unexpected_shape_is_an_error_not_empty_board() -> None:
    respx.get("https://boards-api.greenhouse.io/v1/boards/acme/jobs").mock(return_value=httpx.Response(200, json={"oops": 1}))
    async with HttpClient() as http:
        with pytest.raises(FetchError):
            await GreenhouseAdapter().fetch(cfg("greenhouse", "acme"), http)


def test_board_token_validation() -> None:
    with pytest.raises(ValueError):
        GreenhouseAdapter().validate_config(cfg("greenhouse", "../../etc"))


def test_canonical_url_strips_tracking_and_apply_suffix() -> None:
    a = canonicalize_url("https://Jobs.Lever.co/acme/123/apply?lever-source=LinkedIn&utm_source=x")
    b = canonicalize_url("https://jobs.lever.co/acme/123")
    assert a == b


def test_detect_ats_urls() -> None:
    assert detect_ats_url("https://job-boards.greenhouse.io/acme/jobs/123") == ("greenhouse", "acme", "123", False)
    assert detect_ats_url("https://jobs.eu.lever.co/acme/5ac21346-8e0c-4494-8e7a-3eb92ff77902")[3] is True  # type: ignore[index]
    assert detect_ats_url("https://example.com/careers/1") is None


def test_rss_feed_parsing() -> None:
    xml = """<?xml version="1.0"?><rss version="2.0"><channel><title>Jobs</title>
    <item><title>Platform Engineer (Remote)</title><link>https://example.com/jobs/1</link><guid>job-1</guid>
    <pubDate>Fri, 27 Nov 2026 10:00:00 GMT</pubDate><description>Terraform and AWS. $150k - $180k per year</description></item>
    </channel></rss>"""
    jobs = parse_feed(xml, "Example")
    assert len(jobs) == 1 and jobs[0].external_id == "job-1"
    assert jobs[0].published_confidence == "medium" and jobs[0].salary_min == 150000


def test_jsonld_job_page() -> None:
    html = """<html><head><script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting",
    "title":"Data Engineer","datePosted":"2026-11-27","description":"<p>Spark and Airflow</p>",
    "hiringOrganization":{"name":"Example Org"},"jobLocationType":"TELECOMMUTE","employmentType":"FULL_TIME"}</script>
    </head><body></body></html>"""
    j, company = parse_job_page(html, "https://example.com/jobs/9")
    assert company == "Example Org" and j.title == "Data Engineer"
    assert j.workplace_type == "remote" and j.published_at_source == "jsonld.datePosted"


def test_greenhouse_html_entities_are_unescaped_then_sanitized() -> None:
    j = normalize_greenhouse({"id": 1, "title": "X", "content": "&lt;p&gt;Hi&lt;img src=x onerror=alert(1)&gt;&lt;/p&gt;"}, "b")
    assert "onerror" not in j.description_html and "<img" not in j.description_html
