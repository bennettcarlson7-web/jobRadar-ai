"""Associate an email event with one of the candidate's applications.

Deterministic signals first (thread identity, reply headers, requisition/application reference), then scored
signals (sender domain, employer name, job title, timing, earlier correspondence), then fuzzy title
similarity as the last, "semantic" layer. Only the mailbox owner's applications are ever considered, so an
event can never attach to another candidate's application without a person re-assigning it in review.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applications.states import PRE_SUBMISSION, TERMINAL
from app.core.text import normalize_company, normalize_title
from app.core.timeutil import as_utc
from app.models import Application, EmailMessage, JobPosting
from app.tracking.classify import EmailClassification, is_ats_domain

AUTO_LINK = 0.75  # at or above (with a clear margin) the event attaches automatically
MARGIN = 0.2
CONSIDER = 0.35  # below this an application is not even offered as a candidate in review


@dataclass
class Scored:
    application_id: int
    score: float
    method: str
    signals: dict[str, Any] = field(default_factory=dict)


@dataclass
class MatchResult:
    best: Scored | None
    ranked: list[Scored]
    decision: str  # auto_linked | ambiguous | unmatched

    @property
    def application_id(self) -> int | None:
        return self.best.application_id if self.best and self.decision == "auto_linked" else None


def _norm_ref(v: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (v or "").lower())


def _domain_match(sender: str, employer: str | None) -> bool:
    if not sender or not employer:
        return False
    return sender == employer or sender.endswith("." + employer) or employer.endswith("." + sender)


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9+#]+", s.lower()) if len(t) > 1}


def title_similarity(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 0.0
    na, nb = normalize_title(a), normalize_title(b)
    if na == nb:
        return 1.0
    ta, tb = _tokens(na), _tokens(nb)
    jac = len(ta & tb) / len(ta | tb) if ta and tb else 0.0
    return max(jac, SequenceMatcher(None, na, nb).ratio() * 0.9)


def _company_match(name: str | None, company: str) -> bool:
    if not name:
        return False
    a, b = normalize_company(name), normalize_company(company)
    return bool(a and b) and (a == b or (len(a) >= 4 and a in b) or (len(b) >= 4 and b in a))


def score_application(session: Session, msg: EmailMessage, cls: EmailClassification, app: Application,
                      text: str) -> Scored:
    signals: dict[str, Any] = {}
    # 1. Deterministic identity.
    if msg.thread_id:
        same_thread = session.scalar(select(EmailMessage.id).where(
            EmailMessage.candidate_id == msg.candidate_id, EmailMessage.thread_id == msg.thread_id,
            EmailMessage.application_id == app.id, EmailMessage.id != msg.id))
        if same_thread:
            return Scored(app.id, 1.0, "thread", {"thread": msg.thread_id})
    if msg.in_reply_to:
        replied = session.scalar(select(EmailMessage.id).where(
            EmailMessage.candidate_id == msg.candidate_id, EmailMessage.internet_message_id == msg.in_reply_to,
            EmailMessage.application_id == app.id))
        if replied:
            return Scored(app.id, 1.0, "thread", {"in_reply_to": True})
    ref = _norm_ref(cls.application_reference)
    if ref:
        refs = {_norm_ref(app.requisition_id), _norm_ref((app.submission or {}).get("reference"))}
        if app.posting_id:
            p = session.get(JobPosting, app.posting_id)
            if p is not None:
                refs.add(_norm_ref(p.requisition_id))
        refs.discard("")
        if ref in refs:
            return Scored(app.id, 0.97, "reference", {"reference": cls.application_reference})
        if refs:
            signals["reference_mismatch"] = True
    # 2. Scored signals.
    score, method = 0.0, "fuzzy"
    domain = msg.from_domain or ""
    by_domain = not is_ats_domain(domain) and _domain_match(domain, app.employer_domain)
    by_name = _company_match(cls.employer_name, app.company_name)
    mentioned = normalize_company(app.company_name) and normalize_company(app.company_name) in text.lower()
    if by_domain and by_name:
        score, method = 0.55, "domain"
    elif by_domain:
        score, method = 0.45, "domain"
    elif by_name:
        score, method = 0.4, "employer"
    elif mentioned:
        score, method = 0.3, "employer"
    signals.update({"sender_domain": by_domain, "employer_name": by_name, "employer_mentioned": bool(mentioned)})
    sim = title_similarity(cls.job_title, app.job_title)
    if sim == 0.0 and normalize_title(app.job_title) and normalize_title(app.job_title) in normalize_title(text[:3000]):
        sim = 0.85
    if sim >= 0.8:
        score += 0.3
        method = "title" if score < 0.5 else method
    elif sim >= 0.55:
        score += 0.15
    signals["title_similarity"] = round(sim, 2)
    if signals.get("reference_mismatch"):
        score -= 0.25
    received = as_utc(msg.received_at)
    started = as_utc(app.applied_at) or as_utc(app.created_at)
    if received and started:
        if received < started - timedelta(days=1):
            score -= 0.4
            signals["before_application"] = True
        elif cls.event_type == "APPLICATION_CONFIRMATION" and received <= started + timedelta(days=3):
            score += 0.1
            signals["timely_confirmation"] = True
    if app.status in PRE_SUBMISSION and cls.event_type != "APPLICATION_CONFIRMATION":
        score -= 0.15
        signals["not_submitted_yet"] = True
    if app.status in TERMINAL:
        score -= 0.1
    if domain and session.scalar(select(EmailMessage.id).where(
            EmailMessage.candidate_id == msg.candidate_id, EmailMessage.application_id == app.id,
            EmailMessage.from_domain == domain, EmailMessage.id != msg.id)):
        score += 0.15
        signals["previous_correspondence"] = True
    return Scored(app.id, round(max(0.0, min(score, 0.99)), 3), method, signals)


def match(session: Session, msg: EmailMessage, cls: EmailClassification, text: str) -> MatchResult:
    apps = list(session.scalars(select(Application).where(Application.candidate_id == msg.candidate_id)))
    scored = [score_application(session, msg, cls, a, text) for a in apps]
    if any(s.signals.get("title_similarity", 0) >= 0.8 for s in scored):
        # The email names a specific job: other applications whose titles do not fit drop back.
        for s in scored:
            if s.method not in ("thread", "reference") and s.signals.get("title_similarity", 0) < 0.55:
                s.score = round(max(0.0, s.score - 0.25), 3)
                s.signals["title_mismatch"] = True
    employer_hits = [s for s in scored if s.signals.get("sender_domain") or s.signals.get("employer_name")]
    if len(employer_hits) == 1 and employer_hits[0].method not in ("thread", "reference"):
        # The only application at this employer: a strong deterministic signal on its own.
        only = employer_hits[0]
        only.score = round(min(0.99, only.score + 0.2), 3)
        only.signals["only_application_at_employer"] = True
    ranked = sorted(scored, key=lambda s: -s.score)
    ranked = [s for s in ranked if s.score >= CONSIDER]
    if not ranked:
        return MatchResult(None, [], "unmatched")
    best = ranked[0]
    second = ranked[1].score if len(ranked) > 1 else 0.0
    if best.method in ("thread", "reference") or (best.score >= AUTO_LINK and best.score - second >= MARGIN):
        return MatchResult(best, ranked[:5], "auto_linked")
    return MatchResult(best, ranked[:5], "ambiguous")
