# JobRadar AI: relevance and reliability plan

Status: **implemented and staged on local branch `improve/relevance-reliability`; not pushed, not deployed.** Production changes
(migration, environment variables, scheduler) wait for explicit approval; see "Deployment" below.

## 1. Audit: root causes

Measured against production, read-only, on 2026-12-03.

| Symptom | Root cause |
|---|---|
| Candidate has 0 approved skills, 0 experience, no master resume | Their CV (19 skills, 5 roles extracted) was uploaded before automatic profile filling. It sits in `resume_documents` with `review_status='pending'` and no path applies it except ticking items by hand. Nothing is wrong with the parser. |
| 24-hour feed shows 2 jobs, both management | 23 jobs were published in 24h. With an empty profile every match scores ~20 and most land in `low` or `retrieval_filtered`. Management titles pass the engineering pre-filter (`engineer` matches "Engineering Manager") and nothing separates IC from management roles. |
| No apply-now opportunities | Follows from the empty profile (fit ~20, so priority can't reach 85). |
| Average detection latency 155 min | On Vercel Hobby the only schedule is one daily cron. Collection otherwise runs only when someone opens the app (runs at irregular hours in `collection_runs`). |
| Polling intervals all 60 min | Starter employers are seeded with `poll_minutes=60`; there is no adaptive interval. |
| Cursor (Ashby) HTTP 404 | Cursor no longer has a public Ashby board (`cursor`, `anysphere` and variants all 404; the careers page is client-rendered with no public ATS feed). No auto-disable, so it was retried 20 times and counting. |
| AI provider not configured; embeddings are hashing | Defaults (`JOBRADAR_LLM_PROVIDER=none`, `JOBRADAR_EMBEDDING_PROVIDER=hashing`). Also a latent bug: with a semantic embedder, job vectors and per-experience vectors had different dimensions, so `cosine` returned 0 and part of the fit score vanished silently. |
| No notification channels | None configured (in-app alerts only). 0 alerts exist because no match was eligible. |

Further defects found in code review (fixed in this branch unless noted):

- Opening the app re-polled failing sources hourly, ignoring their backoff.
- "Check all now" had no time limit.
- Lever's paging guard could return a partial listing; the code's rule is a complete list or an error.
- A Lever posting with an old `createdAt` that has only just appeared was classed `discovered_late` and never alerted.
- The same requisition listed in several locations got one alert per location.
- One edge case could silently drop digest alerts.
- `apply_draft` could duplicate roles when applied twice.
- An empty extraction still created an empty "Main resume".
- Models missing from the price table were counted as free against the AI budget.
- "lead" mapped to *staff* in job extraction but *senior* in CV autofill.

### Timestamp semantics, verified per ATS

| ATS | `published_at` | Confidence | `source_updated_at` |
|---|---|---|---|
| Greenhouse | `first_published` | high | `updated_at`, stored but never used as publication time |
| Ashby | `publishedAt` | high | `updatedAt` |
| Lever | `createdAt` | medium | Lever's public API has no publish time. This branch now treats an old `createdAt` on a job that has only just appeared as `new_unconfirmed` (alerts), not `discovered_late`. |
| RSS | `published` | medium | Never falls back to `updated` |

## 2. Phases (each independently testable, one commit each)

1. **Profile pipeline**
   - "Fill my profile from my uploaded CV" for documents uploaded before autofill; the Profile page offers it when a pending CV exists.
   - Profile readiness (a score plus a checklist); extraction validation (no empty master resume, warnings for thin extractions).
   - `apply_draft` de-duplicates and refuses already-applied documents.
   - Manual edits and approvals are never overwritten.
2. **Matching**
   - Role track (individual contributor / management) is classified for every job.
   - The candidate chooses tracks (default: IC only); management roles are labelled and ranked down, and hidden from the feed by default.
   - A **match confidence** (high/medium/low) measures how much evidence supports the fit score, separate from eligibility, fit and priority. Empty profiles are flagged instead of scored as if real.
3. **AI and embeddings**
   - Voyage AI embeddings provider (Anthropic's recommended embedding partner).
   - One embedder per scoring run, so dimensions always match.
   - A configurable fallback (`hashing` = deterministic, or `skip` = leave semantic similarity out).
   - A separate cheaper model for bulk extraction; unknown models are priced conservatively.
   - Health shows the active modes.
4. **Collection**
   - Cursor removed; 21 verified boards added (48 employers).
   - Sources that return 404 three times are disabled with a reason.
   - Adaptive poll intervals: boards that post often are checked every 15–30 minutes. A source's own interval (60 minutes for starter employers) stays the longest wait, so adaptive polling only ever makes detection faster.
   - Refresh respects backoff; "check all now" has a deadline; Lever partial-listing fix; Lever timestamp fix; multi-location alert grouping; digest fix.
   - A GitHub Actions schedule calls the collect endpoint every 15 minutes.
5. **Notifications**
   - Retry honours `Retry-After` (seconds or date) and Telegram's `retry_after`.
   - Failed deliveries can be retried from Settings.
   - Delivery status is shown on the dashboard.
6. **UX**
   - The dashboard shows profile readiness, newly *published* vs newly *discovered* jobs, top actions, source failures and notification status.
   - The job page gets a review flow: Next / Not interested / Shortlist.

## 3. Costs (monthly, estimates)

| Item | Cost | Notes |
|---|---|---|
| GitHub Actions schedule | $0 | The repository is public, and scheduled workflows on public repos are free. GitHub pauses schedules after 60 days without repository activity. |
| Vercel Hobby | $0 | Every-15-minute collection adds about 2,900 short function runs a month. Most runs are cheap because adaptive intervals poll only due sources. **Check the Vercel Usage tab after 48 hours.** If CPU usage approaches the Hobby limit, raise the interval to 30 minutes or move to Pro ($20/month, which also allows native 5-minute crons). |
| Claude API | about $3–6 | Bulk extraction with `claude-haiku-5-5`: about $0.75 one-off for the ~1,500 stored jobs, then about $1.50/month. Match commentary and tailoring with `claude-sonnet-5-5`: about $1–4/month at a few reviews a day. The existing hard cap (`ai.monthly_cost_cap_usd`, $30) still applies. |
| Voyage AI embeddings | under $0.10 | About 1,500 jobs × ~1,000 tokens once, then a few hundred thousand tokens a month with `voyage-3.5-lite`. Voyage has historically included a free token allowance; confirm current pricing at voyageai.com. |
| Neon storage | $0 | 512-dimension vectors add about 6 MB for 1,500 jobs. The database is 36 MB of the 512 MB free tier. |

## 4. Migration strategy

- **One Alembic migration** (`b7c1e2d4a9f0_relevance_reliability`), additive only:
  - new nullable columns or columns with server defaults: `job_requirements.role_track`, `candidates.role_tracks`, `job_matches.confidence`, `job_matches.confidence_label`, `job_sources.disabled_reason`
  - no column drops, renames or type changes, and no table rewrites
  - existing rows keep working: a missing role track reads as "unknown", a missing confidence as not computed
- **Data backfills are non-destructive and run by the app**, not by the migration:
  - role track is computed when a job is next analysed, and by a one-off maintenance step for open jobs
  - confidence is computed at the next re-score
  - the starter-list update only adds employers and disables Cursor; nothing is deleted
- **The stored CV is not applied automatically.** The user clicks "Fill my profile from my CV", so their data changes only when they ask.

## 5. Rollback

- **Code:** redeploy the previous production deployment from the Vercel dashboard (Deployments → `0ed66ce` → Promote). The new columns are ignored by old code, so no schema rollback is needed for that.
- **Schema, if it must be removed:** `alembic downgrade f6002bd728b8` drops only the new columns.
- **Scheduler:** disable the workflow in GitHub → Actions → "Poll employers" → Disable.
- **AI:** set `JOBRADAR_LLM_PROVIDER=none` and `JOBRADAR_EMBEDDING_PROVIDER=hashing`. The app returns to the deterministic behaviour it has today.

## 6. Acceptance criteria

1. A candidate with a pending legacy CV can fill their profile in one click. Approved skills, experiences and a master resume appear; values they typed are unchanged.
2. Readiness shows what's missing (work authorization, skills, experience, master resume, notification channel).
3. Management roles are classified and, for an IC-track candidate, shown only on request and never labelled apply-now.
4. Every scored match shows eligibility, fit, priority and confidence separately.
5. With an AI key configured, extraction and commentary use Claude within the cost cap. With no key, or when a provider errors, results fall back deterministically and the app still works.
6. Semantic and hashing vectors are never compared with each other.
7. Cursor no longer errors. Dead boards are disabled after three 404s with a visible reason.
8. With the schedule enabled, every enabled source is polled at least every 60 minutes, and active boards every 15–30 minutes. Median detection latency for new confirmed jobs is under 30 minutes, measured after 48 hours.
9. No duplicate alerts per vacancy group, including multi-location listings. Deliveries retry with bounded backoff and never send twice for one key.
10. All existing functionality and data are preserved. The backend, frontend unit and browser test suites pass.

## 7. Decisions needed from you

- Approve applying the migration to production and deploying.
- Approve the GitHub Actions schedule. It needs a repository secret `CRON_SECRET` set to the same value as Vercel's.
- Provide an **Anthropic API key** and, for semantic embeddings, a **Voyage AI API key**. Until then the app runs in deterministic mode exactly as today.
- Notification channel, if wanted: email (SMTP details), Telegram (bot token and chat ID) or Slack (webhook URL).

## 8. Results

### Tests

| Suite | Result |
|---|---|
| Backend (`pytest`) | 196 passed (was 142) |
| Lint and types | `ruff` and `mypy` clean |
| Frontend unit tests (`vitest`) | 38 passed |
| Frontend type check and build | pass |
| Browser tests (`playwright`) | 6 passed; includes new tests for the legacy-CV fill and the review flow |

### Staging run on a copy of production

Production data was copied read-only into a local SQLite database at revision `f6002bd728b8` (production's revision). The migration and the new code were then run against the copy. Production was not modified.

| Check | Before | After |
|---|---|---|
| Migration | at `f6002bd728b8` | upgraded to `b7c1e2d4a9f0` in under 3 s |
| Ricky's profile | 0 skills, 0 roles, no master resume, readiness 20 % | 20 skills; 5 roles with correct titles, companies and dates; "Main resume"; readiness 95 % (only the optional alert channel missing) |
| Re-scoring 1,002 jobs | 244 s | 4.8–7.8 s |
| Ricky's open matches | 511 ineligible, 489 low, 2 consider | 1 review (73 % fit, high confidence), 52 consider; 246 management roles identified and kept out of priorities |
| Watchlist | 28 sources, Cursor failing | 48 enabled sources, all collected in 85 s with no failures; Cursor switched off with its reason |
| New boards | — | 693 remote-US jobs recorded as their first scan (baseline: no alert flood) and analysed in 131 s |

The dashboard, Profile & CV, feed and job pages were checked in a browser against the staging copy, signed in as the real user, with no console errors.

## 9. Environment variables

All optional. Without them the app behaves exactly as today.

| Variable | Where | Purpose |
|---|---|---|
| `JOBRADAR_LLM_PROVIDER=anthropic` | Vercel | Turns on Claude for requirement extraction, match commentary and tailoring. |
| `ANTHROPIC_API_KEY` | Vercel | Anthropic API key. |
| `JOBRADAR_ANTHROPIC_MODEL` | Vercel | Default `claude-sonnet-5-5`. |
| `JOBRADAR_ANTHROPIC_BULK_MODEL` | Vercel | Default `claude-haiku-5-5`, used for per-job extraction. |
| `JOBRADAR_EMBEDDING_PROVIDER=voyage` | Vercel | Turns on semantic embeddings. |
| `VOYAGE_API_KEY` | Vercel | Voyage AI API key. |
| `JOBRADAR_EMBEDDING_DIMENSIONS` | Vercel | Default 512. |
| `JOBRADAR_EMBEDDING_FALLBACK` | Vercel | `hashing` (default) or `skip`. |
| `JOBRADAR_URL` | GitHub repository **variable** | Enables the 15-minute schedule, e.g. `https://job-radar-ai-delta.vercel.app`. |
| `CRON_SECRET` | GitHub repository **secret** | Same value as the existing `CRON_SECRET` in Vercel. |
| SMTP / `TELEGRAM_BOT_TOKEN` / Slack webhook | Vercel | Optional alert channels, as before. |

## 10. Deployment (after approval)

1. **Back up:** take a Neon snapshot or branch of the production database.
2. **Review the migration:** the SQL is in `docs/migration_b7c1e2d4a9f0.sql` (five `ADD COLUMN` statements in one transaction).
3. **Apply it:** from `backend/`, with `DATABASE_URL_UNPOOLED` from `vercel env pull --environment=production`:

   ```
   JOBRADAR_DATABASE_URL=<unpooled url> .venv/Scripts/alembic upgrade head
   ```

   Then delete the pulled env file. The new columns are ignored by the code currently in production, so this step is safe on its own.
4. **Deploy:** merge `improve/relevance-reliability` into `main` and push. Vercel builds and deploys `main`.
   - **Do not push the branch on its own first.** Preview deployments share the production `DATABASE_URL`.
5. **Optional keys:** set the AI and embedding variables in Vercel, then redeploy.
6. **Schedule:** set the GitHub variable `JOBRADAR_URL` and the secret `CRON_SECRET`. Run "Poll employers" once by hand from the Actions tab and confirm it returns 200.
7. **In the app:** open Profile & CV and click **Fill my profile from it**. Ricky's stored CV is re-read with the current reader.
8. **After 48 hours:** check Vercel Usage (function CPU), the dashboard's average detection time (target under 30 minutes) and source problems.

Rollback is in section 5.

## 11. Known limitations

- **Semantic matching is limited.** Experience relevance inside the fit score still uses local vectors even when Voyage is on. Semantic vectors drive profile-to-job similarity and the retrieval filter only. This is deliberate: it keeps scoring cost flat. It can be extended later.
- **The CV reader is rule-based.** It handles common layouts, including the production CV, but unusual layouts may still need fixing by hand. Scanned image PDFs aren't readable.
- **Some employers can't be monitored.** Employers without a public Greenhouse, Lever or Ashby board (Cursor, and others such as Sentry or HashiCorp under their obvious names) aren't covered. Supported alternatives are RSS feeds, or importing individual jobs.
- **Detection latency has a floor.** GitHub may delay scheduled runs by a few minutes. Latency also can't beat a board's own publication delay, and quiet boards are still checked only every 60 minutes.
- **Alert delivery is at least once.** A crash between sending and recording could resend one message. Claims and idempotency keys prevent duplicates otherwise.
- **Few jobs reach the top labels for now.** Most stored jobs are baseline (already open when monitoring started), so they rank below genuinely new ones by design. Requirement extraction without an AI key is coarser, so generic skills (for example "Testing") can lift loosely related roles. Turning on Claude extraction is the main fix.
