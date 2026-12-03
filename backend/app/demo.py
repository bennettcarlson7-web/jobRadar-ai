"""Clearly labeled SYNTHETIC demo data for development, tests and walkthroughs.

Demo companies end in "(Demo)", every demo posting is flagged `is_demo` and links to example.com.
Demo jobs are never presented as live vacancies.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.ats import normalize_ashby, normalize_greenhouse, normalize_lever
from app.adapters.base import NormalizedJob
from app.core.timeutil import utcnow
from app.db import session_scope
from app.models import (
    AppSetting,
    Candidate,
    CandidateExperience,
    CandidateSkill,
    Company,
    JobSource,
    ResumeVersion,
)

DEMO_COMPANIES: list[dict[str, Any]] = [
    {"name": "Northwind Analytics (Demo)", "board": "demo-northwind", "format": "greenhouse", "priority": 3,
     "industry": "Data infrastructure", "hq": "Fictional City, US"},
    {"name": "Bluefin Payments (Demo)", "board": "demo-bluefin", "format": "lever", "priority": 2,
     "industry": "Fintech", "hq": "Fictional Town, GB"},
    {"name": "Cobalt Health AI (Demo)", "board": "demo-cobalt", "format": "ashby", "priority": 2,
     "industry": "Healthcare", "hq": "Example Bay, US"},
]

TEMPLATES: list[dict[str, Any]] = [
    {"board": "demo-northwind", "title": "Senior Applied AI Engineer", "loc": "Remote - United States", "wp": "remote",
     "hours_ago": 30, "salary": "$180,000 - $220,000 per year",
     "req": ["5+ years building production software in Python", "Experience with LLMs, RAG and LangGraph",
             "Strong PostgreSQL and AWS experience"],
     "pref": ["Experience with vector databases such as pgvector", "Kubernetes"],
     "resp": ["Build retrieval-augmented generation services", "Own evaluation pipelines for LLM features"]},
    {"board": "demo-northwind", "title": "Staff Distributed Systems Engineer", "loc": "Remote - US or Canada", "wp": "remote",
     "hours_ago": 50, "salary": "$210,000 - $250,000 per year",
     "req": ["8+ years of backend engineering", "Deep experience with Kafka and Java", "Kubernetes in production"],
     "pref": ["Apache Pulsar or Flink experience"], "resp": ["Design event-driven data platforms"]},
    {"board": "demo-northwind", "title": "Account Executive, Enterprise", "loc": "New York, NY", "wp": "onsite",
     "hours_ago": 80, "salary": "$120,000 - $140,000 per year", "req": ["5+ years of SaaS sales"], "pref": [], "resp": ["Close deals"]},
    {"board": "demo-bluefin", "title": "Senior Backend Engineer (Payments)", "loc": "Remote - Europe", "wp": "remote",
     "hours_ago": 70, "salary": "€90,000 - €115,000 per year",
     "req": ["5+ years with Java or Kotlin", "PostgreSQL", "Experience with payments or banking systems",
             "You must be eligible to work in the European Union; we are unable to sponsor visas"],
     "pref": ["Kafka", "AWS"], "resp": ["Build card-processing APIs"]},
    {"board": "demo-bluefin", "title": "Senior Platform Engineer", "loc": "London, UK (hybrid)", "wp": "hybrid",
     "hours_ago": 100, "salary": "£85,000 - £100,000 per year",
     "req": ["Terraform and AWS", "Kubernetes and Helm", "Strong Go or Python"], "pref": ["Datadog"], "resp": ["Run the platform"]},
    {"board": "demo-cobalt", "title": "Machine Learning Engineer, LLM Platform", "loc": "Remote (Anywhere)", "wp": "Remote",
     "hours_ago": 40, "salary": None,
     "req": ["3+ years with Python and PyTorch", "Experience shipping LLM features", "MLOps tooling such as MLflow"],
     "pref": ["Healthcare data experience", "FastAPI"], "resp": ["Fine-tune and evaluate clinical language models"]},
    {"board": "demo-cobalt", "title": "Senior Frontend Engineer", "loc": "Remote - US", "wp": "Remote",
     "hours_ago": 120, "salary": "$160,000 - $185,000 per year",
     "req": ["React and TypeScript", "5+ years of frontend experience"], "pref": ["Next.js", "Tailwind"], "resp": ["Build clinician tools"]},
]

LIVE_TEMPLATES: list[dict[str, Any]] = [
    {"board": "demo-northwind", "title": "Senior AI Platform Engineer", "loc": "Remote - United States", "wp": "remote",
     "salary": "$190,000 - $230,000 per year",
     "req": ["6+ years of software engineering with Python", "LLMOps experience: evaluation, monitoring, deployment",
             "AWS and Kubernetes", "Experience with RAG and embeddings"],
     "pref": ["LangGraph", "PostgreSQL with pgvector"], "resp": ["Build the internal LLM platform"]},
    {"board": "demo-cobalt", "title": "Senior Python Engineer, Data Pipelines", "loc": "Remote (Anywhere)", "wp": "Remote",
     "salary": "$150,000 - $175,000 per year",
     "req": ["5+ years with Python", "Airflow and PostgreSQL", "Docker"], "pref": ["Healthcare data experience", "dbt"],
     "resp": ["Own clinical data ingestion"]},
    {"board": "demo-bluefin", "title": "Senior Rust Engineer, Ledger", "loc": "Remote - Europe", "wp": "remote",
     "salary": "€100,000 - €125,000 per year",
     "req": ["Rust in production", "Distributed systems", "PostgreSQL"], "pref": ["Kafka"], "resp": ["Build the ledger"]},
]

_lock = threading.Lock()


LIVE_STATE_KEY = "demo.live_state"  # stored in app_settings so it survives serverless instances


def _load_live() -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(AppSetting, LIVE_STATE_KEY)
        if row is not None and isinstance(row.value, dict):
            return dict(row.value)
    return {"added": [], "removed": [], "edits": {}}


def _save_live(state: dict[str, Any]) -> None:
    with session_scope() as s:
        row = s.get(AppSetting, LIVE_STATE_KEY)
        if row is None:
            s.add(AppSetting(key=LIVE_STATE_KEY, value=state))
        else:
            row.value = json.loads(json.dumps(state))  # new object so the JSON column is marked dirty


def _description(t: dict[str, Any], extra: str = "") -> str:
    li = lambda xs: "".join(f"<li>{x}</li>" for x in xs)  # noqa: E731
    sal = f"<p>Compensation: {t['salary']}</p>" if t.get("salary") else ""
    return (f"<p><strong>SYNTHETIC DEMO POSTING - not a real vacancy.</strong></p>{extra}"
            f"<h3>What you'll do</h3><ul>{li(t['resp'])}</ul><h3>Requirements</h3><ul>{li(t['req'])}</ul>"
            f"<h3>Nice to have</h3><ul>{li(t['pref'])}</ul>{sal}")


def _payload(fmt: str, job_id: str, t: dict[str, Any], published_iso: str, extra: str = "") -> dict[str, Any]:
    url = f"https://example.com/demo-jobs/{job_id}"
    html = _description(t, extra)
    if fmt == "greenhouse":
        return {"id": job_id, "title": t["title"], "absolute_url": url, "location": {"name": t["loc"]},
                "content": html, "first_published": published_iso, "updated_at": published_iso,
                "requisition_id": f"REQ-{job_id}", "metadata": [{"name": "Workplace type", "value": t["wp"]}]}
    if fmt == "lever":
        return {"id": job_id, "text": t["title"], "hostedUrl": url, "categories": {"location": t["loc"],
                "commitment": "Full-time", "team": "Engineering"}, "workplaceType": t["wp"].lower(),
                "description": html, "createdAt": int(datetime.fromisoformat(published_iso).timestamp() * 1000)}
    return {"id": job_id, "title": t["title"], "jobUrl": url, "location": t["loc"], "workplaceType": t["wp"],
            "isRemote": t["wp"].lower() == "remote", "descriptionHtml": html, "publishedAt": published_iso,
            "employmentType": "FullTime", "isListed": True}


def demo_jobs_for_board(board: str) -> list[NormalizedJob]:
    company = next((c for c in DEMO_COMPANIES if c["board"] == board), None)
    if company is None:
        return []
    fmt = company["format"]
    now = utcnow()
    state = _load_live()
    out: list[NormalizedJob] = []
    entries: list[tuple[str, dict[str, Any], str, str]] = []
    for i, t in enumerate(TEMPLATES):
        if t["board"] != board:
            continue
        jid = f"{board}-base-{i}"
        published = (now - timedelta(hours=t["hours_ago"])).replace(minute=0, second=0, microsecond=0)
        entries.append((jid, t, published.isoformat(), state["edits"].get(jid, "")))
    for a in state["added"]:
        if a["board"] == board:
            entries.append((a["id"], a["template"], a["published"], state["edits"].get(a["id"], "")))
    for jid, t, pub, extra in entries:
        if jid in state["removed"]:
            continue
        payload = _payload(fmt, jid, t, pub, extra)
        job = (normalize_greenhouse(payload, board) if fmt == "greenhouse" else
               normalize_lever(payload) if fmt == "lever" else normalize_ashby(payload))
        out.append(job)
    return out


def simulate(action: str, board: str | None = None) -> dict[str, Any]:
    """Mutate the synthetic boards: new | update | repost | close. Takes effect on the next poll."""
    with _lock:
        state = _load_live()
        now = utcnow().replace(microsecond=0)
        if action == "new":
            used = {a["template"]["title"] for a in state["added"]}
            t = next((t for t in LIVE_TEMPLATES if t["title"] not in used and (board is None or t["board"] == board)),
                     None)
            if t is None:
                t = dict(LIVE_TEMPLATES[len(state["added"]) % len(LIVE_TEMPLATES)])
                t["title"] = f"{t['title']} {len(state['added']) + 1}"
            jid = f"{t['board']}-live-{uuid.uuid4().hex[:8]}"
            state["added"].append({"id": jid, "board": t["board"], "template": t, "published": now.isoformat()})
            result = {"action": "new", "job_id": jid, "title": t["title"]}
        elif action == "update":
            jid = f"{board or 'demo-northwind'}-base-0" if (board or "demo-northwind") == "demo-northwind" else \
                next(f"{t['board']}-base-{i}" for i, t in enumerate(TEMPLATES) if t["board"] == board)
            state["edits"][jid] = f"<p>Updated {now.isoformat()}: team expanded.</p>"
            result = {"action": "update", "job_id": jid}
        elif action == "repost":
            # Remove a listed job and publish the same requisition under a new ID.
            idx = next(i for i, t in enumerate(TEMPLATES) if t["board"] == (board or "demo-bluefin"))
            old = f"{TEMPLATES[idx]['board']}-base-{idx}"
            state["removed"].append(old)
            t = dict(TEMPLATES[idx])
            jid = f"{t['board']}-repost-{uuid.uuid4().hex[:6]}"
            state["added"].append({"id": jid, "board": t["board"], "template": t, "published": now.isoformat()})
            result = {"action": "repost", "removed": old, "job_id": jid}
        elif action == "close":
            idx = next(i for i, t in enumerate(TEMPLATES) if t["board"] == (board or "demo-cobalt"))
            old = f"{TEMPLATES[idx]['board']}-base-{idx}"
            state["removed"].append(old)
            result = {"action": "close", "job_id": old}
        elif action == "reset":
            state = {"added": [], "removed": [], "edits": {}}
            result = {"action": "reset"}
        else:
            raise ValueError("action must be new, update, repost, close or reset")
        _save_live(state)
        return result


def seed_demo(session: Session, owner_id: int, organization_id: int | None = None) -> dict[str, Any]:
    created_sources = []
    for c in DEMO_COMPANIES:
        company = session.scalar(select(Company).where(Company.name == c["name"]))
        if company is None:
            company = Company(name=c["name"], normalized_name=c["name"].lower(), industry=c["industry"],
                              headquarters=c["hq"], priority=c["priority"], is_demo=True,
                              website="https://example.com", careers_url="https://example.com/careers",
                              notes="Synthetic company for demos and tests.")
            session.add(company)
            session.flush()
        src = session.scalar(select(JobSource).where(JobSource.kind == "demo", JobSource.board_token == c["board"]))
        if src is None:
            src = JobSource(company_id=company.id, kind="demo", board_token=c["board"], poll_minutes=1)
            session.add(src)
            session.flush()
        created_sources.append(src.id)

    cand = session.scalar(select(Candidate).where(Candidate.owner_id == owner_id, Candidate.is_demo.is_(True)))
    if cand is None:
        cand = Candidate(
            owner_id=owner_id, organization_id=organization_id, authorization_status="authorized",
            internal_ref="DEMO", consent_note="Synthetic demo profile", label="Demo candidate (synthetic)", full_name="Alex Example", is_demo=True,
            contact={"email": "alex@example.com"}, headline="Senior Software Engineer, AI and backend",
            summary="Backend engineer who moved into applied AI, building retrieval and evaluation systems.",
            years_experience=7.0, current_country="US", current_city="Example City", timezone="America/New_York",
            desired_roles=["AI Engineer", "Backend Engineer", "Platform Engineer"], target_seniority=["senior", "staff"],
            industries=["data infrastructure", "healthcare"], preferred_countries=["US"],
            work_arrangements=["remote", "hybrid"], employment_types=["full_time"],
            work_authorizations=[{"country": "US", "status": "citizen"}], salary_min=170000, salary_currency="USD",
            excluded_technologies=["PHP"], alert_min_priority=80, digest_min_priority=65, channels={},
        )
        session.add(cand)
        session.flush()
        for skill, years in [("Python", 7), ("PostgreSQL", 6), ("AWS", 5), ("LLMs", 2), ("RAG", 2), ("LangGraph", 1),
                             ("Docker", 5), ("Kubernetes", 3), ("FastAPI", 4), ("Kafka", 3), ("TypeScript", 2)]:
            session.add(CandidateSkill(candidate_id=cand.id, skill=skill, years=years, approved=True,
                                       source="demo", evidence="Synthetic demo profile"))
        exps = [
            CandidateExperience(candidate_id=cand.id, company="Example Data Co", title="Senior Software Engineer",
                                start_date="2021-03", is_current=True, industry="data infrastructure", approved=True,
                                technologies=["Python", "PostgreSQL", "AWS", "LLMs", "RAG", "LangGraph", "FastAPI"],
                                bullets=["Built a RAG service on PostgreSQL and AWS answering 40k questions per day",
                                         "Designed LLM evaluation pipelines that cut regressions by 30%",
                                         "Led migration of 12 services to Kubernetes"], sort_order=0, source="demo"),
            CandidateExperience(candidate_id=cand.id, company="Sample Streaming Inc", title="Software Engineer",
                                start_date="2018-01", end_date="2021-02", industry="media", approved=True,
                                technologies=["Python", "Kafka", "Docker", "PostgreSQL"],
                                bullets=["Built Kafka consumers processing 2 million events per hour",
                                         "Reduced p99 API latency from 800 ms to 120 ms"], sort_order=1, source="demo"),
        ]
        session.add_all(exps)
        session.flush()
        session.add(ResumeVersion(candidate_id=cand.id, name="Applied AI", category="ai",
                                  summary="Engineer building production LLM and retrieval systems.",
                                  skills=["Python", "LLMs", "RAG", "LangGraph", "PostgreSQL", "AWS", "FastAPI"],
                                  experience_ids=[e.id for e in exps], education=["B.S. Computer Science, Example University"]))
        session.add(ResumeVersion(candidate_id=cand.id, name="Backend & distributed systems", category="backend",
                                  summary="Backend engineer focused on reliable data-intensive services.",
                                  skills=["Python", "Kafka", "PostgreSQL", "Docker", "Kubernetes", "AWS"],
                                  experience_ids=[e.id for e in exps], education=["B.S. Computer Science, Example University"]))
    return {"sources": created_sources, "candidate_id": cand.id}
