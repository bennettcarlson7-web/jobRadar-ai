# JobRadar AI

JobRadar AI is a self-hosted job intelligence platform for software engineers. It watches employers' official job boards. When a vacancy appears, it tells you within minutes whether it is genuinely new, whether you are eligible, how well it fits your verified experience and why, and how urgently to apply. It can then prepare fact-checked application materials for your approval.

The goal is **more qualified interviews per hour spent applying**, not more applications. JobRadar never submits applications or contacts employers for you.

## What it does

| Area | Implemented |
|---|---|
| Sources | Greenhouse, Lever (global and EU) and Ashby public job-board APIs; RSS/Atom feeds; manual import of a URL (ATS links resolved through their APIs, other pages through schema.org JSON-LD) or pasted text. Planned sources (LinkedIn, Indeed, Workday, Wellfound, HiringCafe, Jobright) are listed in the UI with the authorization each would need. |
| Collection | Async, bounded concurrency, per-host rate limiting, timeouts, exponential backoff that honours `Retry-After`, structured JSON logs, source health (healthy, degraded or failing) with automatic backoff, per-source poll intervals (default 15 minutes), and run history. |
| Freshness | Separate publication, last-publication, source-update, first-seen, last-seen, verification and closure times, each with provenance and confidence. A baseline scan never floods you with "new" jobs. Updates, republishes, reposts and closures are tracked separately. |
| Deduplication | Source ID, requisition ID, canonical application URL, company + title + description fingerprint, and cross-source detection. Semantic look-alikes are flagged, never merged. |
| Watchlist | Companies with website, careers page, ATS, board ID, industry, HQ, priority and poll frequency. Add, edit, enable, disable, test or run a source; bulk CSV/JSON import. |
| Candidates | Multiple independent profiles; resume import (PDF, DOCX, TXT, JSON Resume) into a reviewable draft with the original file preserved byte for byte. Only approved skills and experience are used. Work authorization is entered by you and never inferred. |
| Matching | Eligibility first: employment type, arrangement, worldwide vs country- or time-zone-restricted remote, authorization and sponsorship, citizenship or clearance, exclusions. Then rule-based extraction plus optional LLM gap-filling, hybrid skill matching with a taxonomy (related ≠ identical), an explainable, reproducible 0–100 fit score with configurable weights, and an independent application priority with configurable thresholds. |
| AI | Anthropic (official SDK, structured outputs), OpenAI, or any local OpenAI-compatible server. It is optional: everything has a deterministic fallback. Content-hash caching, embedding reuse, daily token budget, monthly cost cap (default $30), and usage, cost, prompt-version and model tracking. |
| Alerts | In-app, email (SMTP), Telegram and Slack. Immediate alerts for high priority, periodic digests otherwise. One alert per candidate per vacancy, including reposts and duplicates. Deliveries retry safely. |
| Resume tailoring | Picks the best master resume, reorders skills and bullets, writes the summary and an optional cover letter from verified facts, and drafts screening answers from your profile. A verifier blocks invented employers, titles, dates, skills, bullets or numbers. Side-by-side comparison; export to DOCX/PDF (watermarked until you approve). |
| Applications | Kanban board with 12 statuses, history, recruiter details, interviews, follow-ups, referral source, notes, and a copy-ready autofill panel with a link to the official form. |
| Analytics | Discovery volume and latency, eligibility mix, applications per day, posting-to-application time, response, interview and offer rates, performance by source and by resume version, AI costs, and source failure rates. Missing data is shown as "no data", never as 0. |
| UI | Dashboard, live feed (Server-Sent Events), job detail with match analysis, profiles, watchlist, resume manager, application board, analytics, notifications, and settings with source health. |

Demo data is **synthetic**: companies end in "(Demo)", jobs link to example.com, every demo job carries a "Synthetic demo" badge, and demo jobs are shown only to the demo candidate.

**Using the app:** open **How to use** in the app sidebar, or see the [User Guide](docs/USER_GUIDE.md).

## Quick start (local, Windows)

Requires Python 3.12+ and Node 20+.

```powershell
cd jobradar-ai\backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.lock
.venv\Scripts\alembic upgrade head
.venv\Scripts\python -m app.cli seed-demo        # optional: synthetic companies and a demo candidate
.venv\Scripts\python -m uvicorn app.main:app      # http://127.0.0.1:8000/api/docs

# second terminal
cd jobradar-ai\frontend
npm ci
npm run dev                                       # http://localhost:5173
```

On macOS or Linux, use `.venv/bin/...`. For a single-process setup, run `npm run build` once. The API then also serves the UI at http://127.0.0.1:8000.

### First steps

1. Open **Candidates** and create a profile. Set your work authorizations, preferences and time zone.
2. Under **Resumes**, upload your resume, tick the items that are correct and apply them. Create one or more master resume versions.
3. Under **Watchlist**, add employers. The board identifier is the part of the public board URL after the host: `boards.greenhouse.io/<board>`, `jobs.lever.co/<site>` or `jobs.ashbyhq.com/<name>`. Click **Test** to confirm it works, then **Run now**. The first run is a *baseline*: existing jobs are recorded but not announced as new.
4. New jobs then appear in the **Live feed** and on the dashboard as they are published. High-priority ones trigger alerts.
5. To try the demo, use **Settings → Demo** (or the CLI) to simulate a new job, an update, a repost or a closure and watch how each is classified.

### Useful commands

```powershell
cd backend
.venv\Scripts\python -m app.cli collect                  # poll all due sources now, then match
.venv\Scripts\python -m app.cli collect --source 3       # poll one source
.venv\Scripts\python -m app.cli import-companies ..\fixtures\watchlist.example.csv
.venv\Scripts\python -m app.cli create-user you@example.com --admin   # password mode
.venv\Scripts\python -m app.workers                      # scheduler as a separate process
```

## Configuration

Copy `.env.example` to `.env` (repo root or `backend/`). All settings use the `JOBRADAR_` prefix, except `ANTHROPIC_API_KEY` and `OPENAI_API_KEY`.

| Setting | Default | Notes |
|---|---|---|
| `JOBRADAR_DATABASE_URL` | SQLite in `backend/data/` | `postgresql+psycopg://…` in production |
| `JOBRADAR_HOST` / `JOBRADAR_AUTH_MODE` | `127.0.0.1` / `local` | `local` mode is refused on any non-loopback address; use `password` |
| `JOBRADAR_SCHEDULER_ENABLED` | `true` | Set to `false` when running `python -m app.workers` separately |
| `JOBRADAR_LLM_PROVIDER` | `none` | `anthropic` (model `claude-opus-5-5`, effort `medium`), `openai`, `local` |
| `JOBRADAR_EMBEDDING_PROVIDER` | `hashing` | Offline and free; `openai` or `local` for semantic embeddings |
| SMTP / `TELEGRAM_BOT_TOKEN` / `SLACK_WEBHOOK_URL` | unset | Channels without configuration are skipped, not retried |

Runtime settings are editable on the Settings page and stored in the database: scoring weights, priority weights and thresholds, referral bonus, LLM review threshold, token budget and cost cap, digest interval, and retention periods.

When the Anthropic provider is enabled, requests use structured outputs with server-side refusal fallbacks enabled (`fallbacks: "default"`). If a request is refused or the budget is exhausted, the deterministic path is used instead.

## Tests

```powershell
cd backend
.venv\Scripts\python -m pytest -q        # 89 tests: adapters, freshness, dedup, eligibility, scoring,
                                         # alerts, tailoring, security, AI budget/cache, API, migrations
.venv\Scripts\mypy ; .venv\Scripts\ruff check app tests
cd ..\frontend
npm run typecheck ; npm test ; npm run test:e2e   # e2e starts its own backend on port 8010
```

## Production deployment

```bash
cp .env.example .env          # set POSTGRES_PASSWORD, JOBRADAR_AUTH_MODE=password, JOBRADAR_COOKIE_SECURE=true,
                              # JOBRADAR_PUBLIC_BASE_URL and JOBRADAR_CORS_ORIGINS for your domain
docker compose up -d --build  # postgres + api (serves UI) + worker; migrations run on start
docker compose exec api python -m app.cli create-user you@example.com --admin
```

The API publishes on `127.0.0.1:8000` only. Put a TLS-terminating reverse proxy (Caddy, nginx) in front, and disable proxy buffering for `/api/stream` (SSE). Back up the Postgres volume and the `appdata` volume, which holds original resume files.

## Deploying on Vercel

The whole app (UI and API) runs as one Vercel project. It runs the FastAPI app (`asgi.py` at the repository root) on Vercel's Python runtime, and that app also serves the built UI. Vercel has no long-running processes, so a few things work differently from a self-hosted server:

| Self-hosted | On Vercel |
|---|---|
| APScheduler polls sources every minute | Vercel Cron calls `/api/cron/collect` (collect, match, send alerts), `/api/cron/maintenance` (priorities, digests) and `/api/cron/retention`. On the free plan each runs **once a day**. **Watchlist → Check all now** polls every source on demand. |
| SQLite or Postgres | Postgres only (Neon, from the Vercel Marketplace) |
| Resume files in `backend/data/` | A **private** Vercel Blob store. Files are only reachable through the logged-in API, never by public URL. |
| Live feed over Server-Sent Events | The UI polls `/api/events` every 20 seconds while the tab is visible |
| Uploads up to 5 MB | Uploads up to 4 MB (Vercel rejects request bodies over 4.5 MB) |

The app refuses to start on Vercel without password login, a Postgres database and a Blob store.

**Plans.** `vercel.json` is set up for the free **Hobby** plan. Hobby only allows cron jobs that run once a day (Vercel rejects a deployment that schedules them more often), and a job may fire at any point within its hour. So collection runs daily at about 12:00 UTC, maintenance at 13:00 and cleanup at 03:30. In between, use **Check all now** on the Watchlist, or **Run now** for one employer; both also send the resulting alerts. Neon and Blob have free tiers too. Hobby is for personal, non-commercial use.

**After upgrading to Pro**, restore near-real-time collection by changing the two schedules in `vercel.json`, then commit and push:
```json
{ "path": "/api/cron/collect", "schedule": "*/5 * * * *" },
{ "path": "/api/cron/maintenance", "schedule": "*/15 * * * *" },
```

1. **Import the repository.** In Vercel, choose Add New → Project, pick this GitHub repository and leave the root directory as the repository root. `vercel.json` sets the framework (FastAPI), the UI build, the function time limit (300 s) and the cron jobs.
2. **Add storage** (project → Storage):
   * **Neon Postgres.** It adds `DATABASE_URL` (pooled), which the app uses automatically, and `DATABASE_URL_UNPOOLED`.
   * **Blob**, with access set to **Private**. It adds `BLOB_READ_WRITE_TOKEN`.
3. **Add environment variables** (project → Settings → Environment Variables):
   * `JOBRADAR_AUTH_MODE=password` (required)
   * `CRON_SECRET`: a random string of 32 or more characters (required). Vercel sends it to the cron endpoints, and without it they stay disabled.
   * Optional: `JOBRADAR_LLM_PROVIDER=anthropic` with `ANTHROPIC_API_KEY`, and the SMTP, Telegram or Slack settings from `.env.example`.
4. **Create the schema and your login** from your own computer, using the *unpooled* connection string from step 2:
   ```powershell
   cd backend
   .venv\Scripts\pip install -r requirements.postgres.lock
   $env:JOBRADAR_DATABASE_URL = "<DATABASE_URL_UNPOOLED from Vercel>"
   .venv\Scripts\alembic upgrade head
   .venv\Scripts\python -m app.cli create-user you@example.com --admin
   Remove-Item Env:JOBRADAR_DATABASE_URL
   ```
   Run `alembic upgrade head` the same way after any update that adds a migration, before or right after deploying it.
5. **Deploy**, then sign in. Settings → System should show "Vercel" and "Vercel Cron". Add your employers under Watchlist. The first collection is a baseline, as usual.

Notes:
* Cron jobs run only on the production deployment. Preview deployments share the production database unless you enable Neon's preview branches.
* If you change `backend/requirements.lock`, run `python scripts/gen_vercel_requirements.py` to regenerate the root `requirements.txt` that Vercel installs.
* Self-hosting (above) remains the better fit if you want minute-level collection without a paid plan, instant SSE updates or larger uploads.

## Known limitations

* **Docker and PostgreSQL were not run in this environment** (neither is installed here). The schema and migrations are portable, but verify `docker compose up` and run the test suite against Postgres before relying on it.
* **pgvector is not wired in.** Embeddings are cached as JSON and compared in Python, which is fine for a personal watchlist of thousands of jobs. Add a pgvector column and index for large multi-user deployments.
* **No live LLM call was made during development** (no API key). The provider adapters are covered by tests with a fake provider. Verify with your key: set `JOBRADAR_LLM_PROVIDER=anthropic`, then check the AI section of the Settings page.
* Resume parsing is rule-based. Unusual layouts need manual correction in the review step; scanned (image-only) PDFs are not supported.
* Skill and country recognition use a curated taxonomy (about 130 technologies and 60 countries). Unknown skills are kept verbatim but do not get related-skill credit.
* Email, Telegram and Slack sending was tested with mocks only.
* The planned sources (LinkedIn, Indeed, Workday, Wellfound, HiringCafe, Jobright) need authorized access and are not implemented.
