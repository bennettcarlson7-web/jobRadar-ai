"""Greenhouse, Lever and Ashby public job-board adapters.

Docs:
  Greenhouse  https://developers.greenhouse.io/job-board.html  (GET /v1/boards/{token}/jobs?content=true)
  Lever       https://github.com/lever/postings-api             (GET /v0/postings/{site}?mode=json)
  Ashby       https://developers.ashbyhq.com/docs/public-job-posting-api
              (GET /posting-api/job-board/{name}?includeCompensation=true)

Timestamp provenance (never treat an update time as a publication time):
  Greenhouse  first_published -> published_at (high); updated_at -> source_updated_at only
  Lever       createdAt -> published_at (medium: creation can precede publication); updatedAt -> source_updated_at
  Ashby       publishedAt -> published_at (high); updatedAt (if present) -> source_updated_at
"""
from __future__ import annotations

from typing import Any

from app.adapters.base import (
    NormalizedJob,
    SourceAdapter,
    SourceConfig,
    normalize_employment,
    normalize_workplace,
)
from app.adapters.http import FetchError, HttpClient
from app.core.security import html_to_text, sanitize_html
from app.core.text import parse_salary
from app.core.timeutil import parse_timestamp

RAW_KEEP = 4000


def _trim_raw(d: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        if isinstance(v, str) and len(v) > 300:
            continue  # descriptions are stored separately
        out[k] = v
    return out


def _apply_salary(job: NormalizedJob) -> None:
    if job.salary_min is None and job.description_text:
        s = parse_salary(job.description_text)
        if s:
            job.salary_min, job.salary_max = float(s["min"]), float(s["max"])  # type: ignore[arg-type]
            job.salary_currency, job.salary_interval = str(s["currency"]), str(s["interval"])
            job.salary_text = job.salary_text or str(s["text"])


# --- Greenhouse ---------------------------------------------------------------------------------

def normalize_greenhouse(j: dict[str, Any], board: str) -> NormalizedJob:
    content = j.get("content") or ""
    location = (j.get("location") or {}).get("name") or ""
    meta = {str(m.get("name", "")).lower(): m.get("value") for m in (j.get("metadata") or []) if isinstance(m, dict)}
    emp = next((str(v) for k, v in meta.items() if "employment" in k or "job type" in k), None)
    workplace = next((str(v) for k, v in meta.items() if "workplace" in k or "remote" in k), None)
    published = parse_timestamp(j.get("first_published"))
    job = NormalizedJob(
        external_id=str(j["id"]),
        title=(j.get("title") or "").strip(),
        apply_url=j.get("absolute_url") or f"https://job-boards.greenhouse.io/{board}/jobs/{j['id']}",
        description_html=sanitize_html(content),
        description_text=html_to_text(content),
        location_text=location,
        workplace_type=normalize_workplace(workplace, location),
        employment_type=normalize_employment(emp),
        department=", ".join(d.get("name", "") for d in (j.get("departments") or []) if d.get("name")) or None,
        requisition_id=(str(j["requisition_id"]) if j.get("requisition_id") else None),
        published_at=published,
        published_at_source="greenhouse.first_published" if published else None,
        published_confidence="high" if published else "none",
        source_updated_at=parse_timestamp(j.get("updated_at")),
        company_name=j.get("company_name"),
        raw=_trim_raw({k: v for k, v in j.items() if k not in ("content",)}),
    )
    _apply_salary(job)
    return job


class GreenhouseAdapter(SourceAdapter):
    kind = "greenhouse"
    label = "Greenhouse"
    docs_url = "https://developers.greenhouse.io/job-board.html"

    async def fetch(self, source: SourceConfig, http: HttpClient) -> list[NormalizedJob]:
        self.validate_config(source)
        data = await http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{source.board_token}/jobs",
                                   {"content": "true"})
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise FetchError("Unexpected Greenhouse response shape")
        return [normalize_greenhouse(j, source.board_token) for j in data["jobs"] if j.get("id")]


# --- Lever --------------------------------------------------------------------------------------

def normalize_lever(j: dict[str, Any]) -> NormalizedJob:
    cats = j.get("categories") or {}
    parts_html = [j.get("description") or ""]
    for lst in j.get("lists") or []:
        parts_html.append(f"<h3>{lst.get('text', '')}</h3><ul>{lst.get('content', '')}</ul>")
    parts_html.append(j.get("additional") or "")
    html = "\n".join(p for p in parts_html if p)
    sr = j.get("salaryRange") or {}
    created = parse_timestamp(j.get("createdAt"))
    location = cats.get("location") or ""
    all_locs = cats.get("allLocations") or []
    if len(all_locs) > 1:
        location = "; ".join(all_locs)
    job = NormalizedJob(
        external_id=str(j["id"]),
        title=(j.get("text") or "").strip(),
        apply_url=j.get("hostedUrl") or j.get("applyUrl") or "",
        description_html=sanitize_html(html),
        description_text=html_to_text(html),
        location_text=location,
        workplace_type=normalize_workplace(j.get("workplaceType"), location),
        employment_type=normalize_employment(cats.get("commitment")),
        department=cats.get("team") or cats.get("department"),
        requisition_id=None,
        published_at=created,
        published_at_source="lever.createdAt" if created else None,
        published_confidence="medium" if created else "none",
        source_updated_at=parse_timestamp(j.get("updatedAt")),
        salary_min=float(sr["min"]) if sr.get("min") is not None else None,
        salary_max=float(sr["max"]) if sr.get("max") is not None else None,
        salary_currency=sr.get("currency"),
        salary_interval={"per-year-salary": "year", "per-month-salary": "month", "per-hour-wage": "hour"}.get(
            sr.get("interval", ""), sr.get("interval")),
        salary_text=j.get("salaryDescriptionPlain") or None,
        raw=_trim_raw({k: v for k, v in j.items() if k not in ("description", "descriptionPlain", "lists",
                                                                 "additional", "additionalPlain", "opening",
                                                                 "openingPlain", "descriptionBody",
                                                                 "descriptionBodyPlain")}),
    )
    _apply_salary(job)
    return job


class LeverAdapter(SourceAdapter):
    kind = "lever"
    label = "Lever"
    docs_url = "https://github.com/lever/postings-api"
    page_size = 100
    max_postings = 5000

    async def fetch(self, source: SourceConfig, http: HttpClient) -> list[NormalizedJob]:
        self.validate_config(source)
        host = "api.eu.lever.co" if source.region == "eu" else "api.lever.co"
        out: list[NormalizedJob] = []
        skip = 0
        while True:
            data = await http.get_json(f"https://{host}/v0/postings/{source.board_token}",
                                       {"mode": "json", "limit": self.page_size, "skip": skip})
            if not isinstance(data, list):
                raise FetchError("Unexpected Lever response shape")
            out.extend(normalize_lever(j) for j in data if j.get("id"))
            if len(data) < self.page_size:
                return out
            if skip >= self.max_postings:
                # A partial list would close every posting beyond it: fail the run instead.
                raise FetchError(f"Lever board lists more than {self.max_postings} postings; not collected")
            skip += self.page_size


# --- Ashby --------------------------------------------------------------------------------------

def _ashby_salary(comp: dict[str, Any]) -> tuple[float | None, float | None, str | None, str | None]:
    for c in comp.get("summaryComponents") or []:
        if str(c.get("compensationType", "")).lower() == "salary":
            raw_interval = str(c.get("interval") or "").lower()
            interval = next((u for u in ("year", "month", "hour") if u in raw_interval), None)
            lo, hi = c.get("minValue"), c.get("maxValue")
            return (float(lo) if lo is not None else None, float(hi) if hi is not None else None,
                    c.get("currencyCode"), interval)
    return None, None, None, None


def normalize_ashby(j: dict[str, Any]) -> NormalizedJob:
    html = j.get("descriptionHtml") or ""
    location = j.get("location") or ""
    secondary = [s.get("location") for s in (j.get("secondaryLocations") or []) if s.get("location")]
    if secondary:
        location = "; ".join([location, *secondary]) if location else "; ".join(secondary)
    workplace = j.get("workplaceType") or ("Remote" if j.get("isRemote") else None)
    comp = j.get("compensation") or {}
    lo, hi, cur, interval = _ashby_salary(comp)
    published = parse_timestamp(j.get("publishedAt"))
    job = NormalizedJob(
        external_id=str(j["id"]),
        title=(j.get("title") or "").strip(),
        apply_url=j.get("jobUrl") or j.get("applyUrl") or "",
        description_html=sanitize_html(html),
        description_text=j.get("descriptionPlain") or html_to_text(html),
        location_text=location,
        workplace_type=normalize_workplace(workplace, location),
        employment_type=normalize_employment(j.get("employmentType")),
        department=j.get("team") or j.get("department"),
        published_at=published,
        published_at_source="ashby.publishedAt" if published else None,
        published_confidence="high" if published else "none",
        source_updated_at=parse_timestamp(j.get("updatedAt")),
        salary_min=lo, salary_max=hi, salary_currency=cur, salary_interval=interval,
        salary_text=comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary"),
        raw=_trim_raw({k: v for k, v in j.items() if k not in ("descriptionHtml", "descriptionPlain")}),
    )
    _apply_salary(job)
    return job


class AshbyAdapter(SourceAdapter):
    kind = "ashby"
    label = "Ashby"
    docs_url = "https://developers.ashbyhq.com/docs/public-job-posting-api"

    async def fetch(self, source: SourceConfig, http: HttpClient) -> list[NormalizedJob]:
        self.validate_config(source)
        data = await http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{source.board_token}",
                                   {"includeCompensation": "true"})
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise FetchError("Unexpected Ashby response shape")
        return [normalize_ashby(j) for j in data["jobs"] if j.get("id") and j.get("isListed", True) is not False]
