# JobRadar AI — Architecture

A **modular monolith**: one FastAPI process (optionally plus one worker process) over one relational
database. There are no microservices, message brokers or Kubernetes. Domain boundaries are package
boundaries, so any of them can be split out later if scale ever requires it.

```
 Greenhouse   Lever   Ashby   RSS   Manual URL/text          (adapters/)
      \         |       |      |        /
       HttpClient: per-host token bucket, timeouts, retries + backoff, Retry-After, SSRF checks
                        |
           collectors/runner.py   lease due sources -> fetch (bounded concurrency) -> ingest
                        |
           collectors/ingest.py   freshness classes, versions, closures, dedup, reposts   (idempotent)
                        |
           SQLite (dev) / PostgreSQL (prod)  + embeddings table (content-hash cache)
                        |
           matching/pipeline.py   1 metadata filter -> 2 rules + eligibility -> 3 retrieval
                                  -> 4 deterministic fit + priority -> 5 optional LLM review
                        |
     alerts (idempotent per candidate+vacancy) -> notification_deliveries (email/Telegram/Slack)
                        |
           FastAPI /api  +  SSE /api/stream  ->  React dashboard (frontend/)
```

## Packages (backend/app)

| Package | Responsibility |
|---|---|
| `adapters/` | One adapter per source. `SourceAdapter.fetch()` returns *all* current vacancies as `NormalizedJob`s or raises `FetchError` — never partial data. `registry.py` lists available and planned sources. |
| `collectors/` | `runner.py` schedules, leases and polls sources and tracks health. `ingest.py` holds the freshness and deduplication rules. |
| `matching/` | Taxonomy, requirement extraction (stage B), eligibility (A), scoring (C–E), embeddings, pipeline. |
| `candidates/` | Resume parsing into reviewable drafts. |
| `resumes/` | Fact-preserving tailoring, verification, DOCX/PDF export. |
| `notifications/` | Delivery loop, channels, digests. |
| `applications/`, `analytics/` | Lifecycle tracking and metrics from recorded data. |
| `ai/` | Provider-independent structured LLM calls, budgets, cache, usage/cost tracking. |
| `workers/` | APScheduler jobs; `python -m app.workers` runs them as a separate process. |
| `api/` | Routers, auth/isolation dependencies, serializers. |

## Freshness model

Every posting stores, independently and with provenance:

| Field | Meaning |
|---|---|
| `published_at` + `published_at_source` + `published_confidence` | Original publication time as the source reports it (`greenhouse.first_published` = high, `ashby.publishedAt` = high, `lever.createdAt` = medium, RSS/JSON-LD = medium). |
| `last_published_at` | Latest publication date seen for the same ID (republish). |
| `source_updated_at` | The source's "updated" timestamp. **Never** treated as publication. |
| `first_seen_at`, `last_seen_at`, `last_verified_at`, `closed_at` | Our own observations. |

`discovery_class` is assigned once, on first sighting:

* `baseline`: present in a source's first successful scan, so it existed before monitoring began. These postings never alert.
* `new_confirmed`: the publication time is known and falls after our previous successful scan (15-minute grace).
* `new_unconfirmed`: first seen after the baseline, but the source gives no publication time.
* `discovered_late`: first seen now, but the source says it was published before our previous scan.
* `reposted`: matches a closed or vanished posting of the same employer (same requisition ID, canonical URL or fingerprint). It shares the original's alert group.
* `manual`: imported by hand.

Content changes create `posting_versions` rows (`updated`, `closed`, `reopened`, `republished`) and set the
posting back to analysis. They never change `discovery_class`. A future publication timestamp is
stored with confidence `low` and ignored. If a source suddenly returns zero jobs while five or more are open,
closures are deferred and the run is marked degraded.

## Deduplication

The rules apply in this order:

1. The same `(source, external_id)` is the same posting. Re-ingestion is idempotent.
2. Within one employer, a canonical application URL (tracking parameters and `/apply` stripped) or the same requisition ID or the same fingerprint (company + normalized title + description) finds a prior posting:
   * If the prior posting is open, the new one is a duplicate: `canonical_id` points to the original and the duplicate is hidden from the feed.
   * If the prior posting is closed or vanished, the new one is a repost.
3. Two different requisition IDs are never merged, however similar their text. The same requisition at different locations is kept separate, because eligibility can differ by location, but both share an alert group.
4. Semantic similarity of 0.92 or more (same company, same title, both open) only sets `possible_duplicate_of_id`. It never merges.

## Matching

* **Stage A, eligibility.** Each check returns pass, fail or unknown. Any fail makes the job ineligible. Any unknown on a material check means `needs_review`. Missing data is never treated as eligibility.
  * Work authorization must be on the candidate's record; residence alone gives "unknown".
  * Remote jobs are classified as worldwide, country/region-restricted or time-zone-restricted.
  * Eligibility caps priority. A high fit score can never override it.
* **Stage B, extraction.** Section-aware rules extract required and preferred skills (taxonomy with aliases), years, seniority, domains, remote scope, countries, time zones, authorization, sponsorship, citizenship or clearance, compensation and qualifications. An LLM fills gaps only when rules leave key fields unresolved. A skill the LLM proposes is accepted only if it appears in the posting.
* **Stage C, hybrid matching.** Matching combines exact skills, taxonomy families (related skills earn 0.4 credit and are reported as "related, not direct"), keyword evidence in experience bullets, and embedding similarity.
* **Stage D, fit score.** Default weights are mandatory skills 40, experience 25, seniority 15, domain 10 and preferred skills 10, and they are configurable. The score is deterministic: `inputs_hash` records every input and `scoring_version` the algorithm. The explanation lists each component's contribution. It is not an ATS score and not an interview probability.
* **Stage E, priority.** Default weights are fit 55, freshness 20, preferences 10, eligibility confidence 10 and employer priority 5, plus a referral bonus. Thresholds are configurable (85/70/55 by default). Freshness decays, so a maintenance job recomputes priority (not fit) every 15 minutes.

## AI cost control

The pipeline runs metadata filtering, then rules, then embedding retrieval, then deterministic scoring, and only then an LLM review. That review covers only eligible matches with fit ≥ 70 that aren't baseline. Calls are made through `ai.providers.structured_call`, which provides:
* schema-validated output via Pydantic;
* a content-hash cache keyed by purpose, prompt version, provider, model and prompt;
* a daily token budget and a monthly cost cap;
* a usage row for every call (tokens, cost, cache hit, error);
* a prompt-injection guard on every system prompt.

Candidate data sent to providers is reduced to skills and role titles. Bullets are redacted, and names, contact details and employer names are stripped. Without a key, everything still works through deterministic fallbacks.

## Concurrency and recovery

* Sources are claimed with an atomic `UPDATE … WHERE lease_until < now`, so two workers never poll the same board. The lease expires on its own if a worker dies.
* Notification deliveries are claimed atomically (`pending` → `sending`). A delivery stuck in `sending` for more than 10 minutes returns to `pending`. Unique `delivery_key`s and the alert `idempotency_key` (candidate plus vacancy group) prevent duplicates.
* Every scheduler job catches its own exceptions. A failing adapter marks its source degraded or failing with exponential backoff (up to 6 hours) and never crashes the API.
* SSE is backed by the `feed_events` table, so it also works when the worker runs as a separate process.

## Security

The app runs local-only by default:
* It binds to 127.0.0.1, and `auth_mode=local` is refused on any other address.
* `password` mode uses scrypt hashes and httpOnly SameSite=Strict session cookies.
* Every candidate route checks ownership and returns 404 for other users' candidates.
* Cross-origin writes are rejected.

User-supplied URLs (RSS feeds, imports) go through SSRF checks on every redirect hop: scheme, port, credentials, internal host names, and DNS resolution to private, loopback, link-local or reserved addresses. Other inputs are handled as follows:
* External HTML is sanitized with nh3 (an allow-list).
* Uploads are validated by size, extension and magic bytes, with zip-bomb limits for DOCX.
* Logs are JSON with emails, phone numbers and tokens redacted.

Retention settings purge closed jobs, raw payloads and, optionally, resume files.

## Production notes

* Use PostgreSQL. The schema is portable, and migrations use batch mode for SQLite and run unchanged on Postgres.
* **pgvector is not wired in yet.** Vectors are stored as JSON and compared in Python, which is fine for one person's watchlist (thousands of jobs). For large multi-user scale, add a `vector` column and an HNSW index (see the README's known limitations).
* Run the API with `JOBRADAR_SCHEDULER_ENABLED=false` and one `python -m app.workers` process (see docker-compose.yml). Several workers are safe because of leasing.

## Serverless hosting (Vercel)

The same code runs on Vercel with no separate worker. `app/core/config.py` detects Vercel (`VERCEL=1`) and switches defaults:

* **Scheduling.** The scheduler is off. Vercel Cron (daily on the free plan, see `vercel.json`) calls `app/api/routes_cron.py`, which runs the same ticks as the worker, bounded by `tick_max_sources` and `tick_budget_seconds` to stay inside the 300-second function limit. Leftover sources stay due, and leftover postings stay pending, for the next tick. Leasing and idempotency make overlapping or duplicated cron calls harmless. The cron endpoints require `Authorization: Bearer $CRON_SECRET` and are disabled without it. `POST /api/sources/run-all` (Watchlist → Check all now, admin login) runs the same bounded collection on demand.
* **Files.** `app/core/storage.py` stores original resumes in a private Vercel Blob store (`blob:` references in `resume_documents.storage_path`) and serves them only through the authenticated API. Demo board state lives in `app_settings`.
* **Database.** Postgres via `DATABASE_URL`. Pools are small, and psycopg prepared statements are disabled so Neon's PgBouncer endpoint works.
* **Live updates.** `GET /api/events` tells the UI which transport to use (`sse` when self-hosted, `poll` on Vercel) and serves polled events from the same `feed_events` table.
* **Safety.** Startup fails unless password auth, Postgres and Blob storage are configured.
