"""Starter watchlist: well-known employers with public job-board APIs.

So the app shows real, current jobs before anyone adds a profile, a resume or an employer, an empty
watchlist is filled with these once. Removing them later is respected: the flag below is set the first
time, and the list is never re-added. Every board here was checked to answer on its official public API.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.text import normalize_company
from app.models import AppSetting, Company, JobSource

SEEDED_KEY = "starter.seeded"
POLL_MINUTES = 60

# (name, website, industry, source kind, board identifier)
STARTER_COMPANIES: list[tuple[str, str, str, str, str]] = [
    ("Stripe", "https://stripe.com", "Fintech", "greenhouse", "stripe"),
    ("Anthropic", "https://www.anthropic.com", "AI", "greenhouse", "anthropic"),
    ("Airbnb", "https://www.airbnb.com", "Travel", "greenhouse", "airbnb"),
    ("Figma", "https://www.figma.com", "Design software", "greenhouse", "figma"),
    ("Discord", "https://discord.com", "Consumer software", "greenhouse", "discord"),
    ("Coinbase", "https://www.coinbase.com", "Fintech", "greenhouse", "coinbase"),
    ("Robinhood", "https://robinhood.com", "Fintech", "greenhouse", "robinhood"),
    ("Reddit", "https://www.redditinc.com", "Consumer software", "greenhouse", "reddit"),
    ("Pinterest", "https://www.pinterest.com", "Consumer software", "greenhouse", "pinterest"),
    ("Dropbox", "https://www.dropbox.com", "Cloud software", "greenhouse", "dropbox"),
    ("Duolingo", "https://www.duolingo.com", "Education", "greenhouse", "duolingo"),
    ("Instacart", "https://www.instacart.com", "E-commerce", "greenhouse", "instacart"),
    ("Lyft", "https://www.lyft.com", "Transportation", "greenhouse", "lyft"),
    ("GitLab", "https://about.gitlab.com", "Developer tools", "greenhouse", "gitlab"),
    ("Twilio", "https://www.twilio.com", "Developer tools", "greenhouse", "twilio"),
    ("Asana", "https://asana.com", "Productivity software", "greenhouse", "asana"),
    ("Vercel", "https://vercel.com", "Developer tools", "greenhouse", "vercel"),
    ("Affirm", "https://www.affirm.com", "Fintech", "greenhouse", "affirm"),
    ("Spotify", "https://www.spotify.com", "Media", "lever", "spotify"),
    ("Palantir", "https://www.palantir.com", "Data software", "lever", "palantir"),
    ("Notion", "https://www.notion.so", "Productivity software", "ashby", "notion"),
    ("Ramp", "https://ramp.com", "Fintech", "ashby", "ramp"),
    ("Linear", "https://linear.app", "Developer tools", "ashby", "linear"),
    ("Supabase", "https://supabase.com", "Developer tools", "ashby", "supabase"),
    ("Cursor", "https://cursor.com", "AI", "ashby", "cursor"),
    ("Perplexity", "https://www.perplexity.ai", "AI", "ashby", "perplexity"),
    ("Replit", "https://replit.com", "Developer tools", "ashby", "replit"),
    ("Vanta", "https://www.vanta.com", "Security", "ashby", "vanta"),
]


def ensure_starter_watchlist(session: Session) -> int:
    """Add the starter employers if the watchlist has never had real ones. Returns how many were added."""
    if not get_settings().starter_watchlist or session.get(AppSetting, SEEDED_KEY) is not None:
        return 0
    has_real = session.scalar(select(Company.id).where(Company.is_demo.is_(False)).limit(1)) is not None
    added = 0
    if not has_real:
        for name, website, industry, kind, board in STARTER_COMPANIES:
            company = Company(name=name, normalized_name=normalize_company(name), website=website,
                              industry=industry, priority=1)
            session.add(company)
            session.flush()
            session.add(JobSource(company_id=company.id, kind=kind, board_token=board, poll_minutes=POLL_MINUTES))
            added += 1
    session.add(AppSetting(key=SEEDED_KEY, value={"added": added}))
    session.flush()
    return added
