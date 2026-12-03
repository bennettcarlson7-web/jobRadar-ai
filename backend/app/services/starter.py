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
    ("Perplexity", "https://www.perplexity.ai", "AI", "ashby", "perplexity"),
    ("Replit", "https://replit.com", "Developer tools", "ashby", "replit"),
    ("Vanta", "https://www.vanta.com", "Security", "ashby", "vanta"),
]

# Added 2026-12-03: employers with many remote, US-open engineering roles. Each board was checked on its
# public API that day (remote-US engineering openings in brackets).
STARTER_ADDITIONS_V2: list[tuple[str, str, str, str, str]] = [
    ("Canonical", "https://canonical.com", "Open source", "greenhouse", "canonical"),  # 76
    ("Databricks", "https://www.databricks.com", "Data software", "greenhouse", "databricks"),  # 43
    ("1Password", "https://1password.com", "Security", "ashby", "1password"),  # 30
    ("Cloudflare", "https://www.cloudflare.com", "Infrastructure", "greenhouse", "cloudflare"),  # 29
    ("Samsara", "https://www.samsara.com", "IoT", "greenhouse", "samsara"),  # 29
    ("Docker", "https://www.docker.com", "Developer tools", "ashby", "docker"),  # 27
    ("Render", "https://render.com", "Developer tools", "ashby", "render"),  # 27
    ("Grafana Labs", "https://grafana.com", "Developer tools", "greenhouse", "grafanalabs"),  # 26
    ("Toast", "https://pos.toasttab.com", "Fintech", "greenhouse", "toast"),  # 24
    ("Cohere", "https://cohere.com", "AI", "ashby", "cohere"),  # 22
    ("Datadog", "https://www.datadoghq.com", "Developer tools", "greenhouse", "datadog"),  # 19
    ("Mozilla", "https://www.mozilla.org", "Open source", "greenhouse", "mozilla"),  # 16
    ("Sanity", "https://www.sanity.io", "Developer tools", "ashby", "sanity"),  # 14
    ("Hex", "https://hex.tech", "Data software", "ashby", "hex"),  # 11
    ("Wikimedia Foundation", "https://wikimediafoundation.org", "Nonprofit", "greenhouse", "wikimedia"),  # 7
    ("Railway", "https://railway.com", "Developer tools", "ashby", "railway"),  # 7
    ("CircleCI", "https://circleci.com", "Developer tools", "greenhouse", "circleci"),  # 6
    ("Sourcegraph", "https://sourcegraph.com", "Developer tools", "greenhouse", "sourcegraph91"),  # 4
    ("Honeycomb", "https://www.honeycomb.io", "Developer tools", "greenhouse", "honeycomb"),  # 4
    ("Outreach", "https://www.outreach.io", "Sales software", "lever", "outreach"),  # 4
    ("Resend", "https://resend.com", "Developer tools", "ashby", "resend"),  # 4
]
STARTER_COMPANIES += STARTER_ADDITIONS_V2

# Boards that no longer exist. Installs seeded with them get the source switched off (never deleted).
RETIRED: dict[tuple[str, str], str] = {
    ("ashby", "cursor"): "Cursor no longer publishes a public Ashby job board (HTTP 404 since Nov 2026). "
                         "Its careers page has no public job feed, so it can't be monitored.",
}
UPGRADE_KEY = "starter.v2"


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
    session.add(AppSetting(key=UPGRADE_KEY, value={"added": 0, "retired": 0}))  # fresh list is already current
    session.flush()
    return added


def upgrade_starter_watchlist(session: Session) -> dict[str, int]:
    """Once, for installs seeded with the original starter list: add the newer employers and switch off
    retired boards. Only the newer boards that aren't on the watchlist yet are added (none of them were on
    the original list, so nothing the person removed comes back), and nothing is deleted."""
    seeded = session.get(AppSetting, SEEDED_KEY)
    if not get_settings().starter_watchlist or session.get(AppSetting, UPGRADE_KEY) is not None:
        return {"added": 0, "retired": 0}
    if seeded is None or not (seeded.value or {}).get("added"):
        return {"added": 0, "retired": 0}  # the starter list was never used here: leave the watchlist alone
    existing = {(k, b) for k, b in session.execute(select(JobSource.kind, JobSource.board_token))}
    added = retired = 0
    for name, website, industry, kind, board in STARTER_ADDITIONS_V2:
        if (kind, board) in existing:
            continue
        company = session.scalar(select(Company).where(Company.normalized_name == normalize_company(name)))
        if company is None:
            company = Company(name=name, normalized_name=normalize_company(name), website=website,
                              industry=industry, priority=1)
            session.add(company)
            session.flush()
        session.add(JobSource(company_id=company.id, kind=kind, board_token=board, poll_minutes=POLL_MINUTES))
        added += 1
    for src in session.scalars(select(JobSource).where(JobSource.enabled.is_(True))):
        reason = RETIRED.get((src.kind, src.board_token))
        if reason:
            src.enabled, src.status, src.disabled_reason = False, "disabled", reason
            retired += 1
    result = {"added": added, "retired": retired}
    session.add(AppSetting(key=UPGRADE_KEY, value=result))
    session.flush()
    return result
