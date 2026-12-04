# Real-time multi-candidate application tracking

Builds on the Team Edition (`docs/TEAM_EDITION.md`). Nothing was rebuilt: the existing application model,
team roles, assignment workflow, notifications outbox, audit log and cron ticks are extended.

Branch `app-tracking` (on top of `team-edition`). Migration `d8f3b6a2c915` (revises `c4e9a1f27b30`).

## 1. What was there (audit) and what changed

| Area | Before | Now |
|---|---|---|
| Application status | 15 team-edition statuses mixing preparation and outcome | 14-state tracking model; preparation detail moves to `draft_stage` |
| Duplicates | unique (candidate, posting) | plus unique (candidate, canonical vacancy key): reposts and cross-board duplicates resolve to one vacancy; outside applications use normalized employer + title |
| History | `application_events` (from/to, actor) | events also carry type, source, occurred-at, confidence, evidence, email link, idempotency key, effect; new `application_status_history` |
| Interviews | time + kind | rounds with stage, status (requested/scheduled/rescheduled/completed/cancelled), timezone, link, contact, change history |
| Assessments | — | `assessments` with deadline and status |
| Email | — | Gmail/Outlook OAuth, encrypted tokens, incremental sync, push + polling, classification, matching, review queue |
| Real-time | job-feed SSE stream (`feed_events`) | tracking live feed by event-id cursor (`/api/tracking/live`), polled while the tab is visible |
| Tasks | — | Action center (`follow_up_tasks`) with grounded reply drafts |
| Outbox / audit | `notification_deliveries`, `audit_events` | reused as the notification outbox and audit log (the brief's `notification_outbox` / `audit_logs`) |

## 2. Status model

`draft → ready_to_apply → submitted → confirmed → recruiter_response → screening_requested →
interview_scheduled → technical_assessment → technical_interview → final_interview → offer_received`,
plus the closing states `rejected`, `withdrawn`, `closed`. (`app/applications/states.py`)

* Forward moves may skip steps (employers do). Moving backwards is a **correction**: managers only, reason
  required, recorded in the timeline, status history (`is_correction`) and audit log.
* `submitted` requires an explicit submission record (method, time, optional reference). Opening an employer
  page never counts.
* A never-submitted application can be withdrawn or closed, not rejected.
* Closing states can only be left by a correction.
* Interview rounds and scheduling live in `interviews`; rescheduling or cancelling a round does not change the
  overall status.

### Out-of-order events

Each event has `occurred_at` (when it happened, e.g. the email date) and `at` (when recorded). The application
keeps `status_effective_at`.

* Event implies a later status than the current one → applied.
* Event implies the same or an earlier status → recorded in the timeline as **superseded**; nothing changes.
* Current status is closed (rejected/withdrawn/closed) → later progress events are superseded.
* A closing event (rejection) dated **before** the current status → review queue (a person confirms it still
  applies) instead of overriding newer progress.

## 3. Processing pipeline

```
Gmail Pub/Sub push ─┐                       ┌─ normalize + dedupe (email_messages, unique per
Graph notification ─┼─► event_queue ─► sync │   candidate/provider/message id; content hash for manual)
Polling (15 min) ───┘   (idempotency  mailbox  ├─ relevance filter on headers (no body fetched otherwise)
Manual email ──────────► key, CAS claim,       ├─ classify (rules → optional LLM, validated JSON)
                         backoff, dead letter)  ├─ resolve application (deterministic → fuzzy), owner only
                                                ├─ validate transition (confidence, submission, ordering)
                                                ├─ persist event + application update (one transaction)
                                                ├─ live feed cursor moves (dashboards refresh in place)
                                                └─ notifications (in-app + email outbox) and tasks
```

* `app/tracking/queue.py`: durable queue table, idempotent `enqueue`, compare-and-set `claim`, exponential
  backoff, `dead` after 6 attempts (shown in integration health).
* `app/mail/sync.py`: initial sync (bounded to `JOBRADAR_EMAIL_INITIAL_SYNC_DAYS`, 4 pages per run, resumable),
  incremental sync (Gmail `history`, Graph `delta`), expired-cursor recovery (bounded re-sync from shortly before
  the last success; stored messages are deduplicated), token refresh, failure counting
  (`needs_reauth` on revoked/expired grants, `error` after 3 consecutive transient failures), subscription
  renewal, revocation and retention purge.
* `app/tracking/pipeline.py`: queue handlers and `process_message`.
* Webhooks enqueue and then drain a few items inline (≤ 8 s) so updates appear within seconds; the cron tick
  (`tracking_tick`, inside `/api/cron/collect`, every 15 minutes) drains the rest and polls mailboxes that have
  no push channel.

### Classification (`app/tracking/classify.py`)

Output contract `EmailClassification` (pydantic, validated): candidate reference, employer, job title,
application/requisition reference, event type (the 14 types in the brief), interview stage, requested
actions, interview date/time and timezone, assessment deadline, meeting link, assessment platform, recruiter
contact, confidence 0–1, evidence quotes, message references.

1. **Rules** (always): phrase patterns per event type, requisition IDs, ATS sender domains, meeting links,
   assessment platforms, dates/times/timezones, relative deadlines ("within 5 days").
2. **LLM** (optional, `JOBRADAR_LLM_PROVIDER=anthropic` with a key; uses the cheaper bulk model and the existing
   monthly budget and cache). The email is passed as untrusted data inside `<email>` tags with an instruction
   to ignore instructions in it. Invalid output is discarded (rules result used). The model cannot invent an
   identifier the text lacks, and strong disagreement with the rules or missing evidence caps confidence at
   0.6, which routes the event to review.

Email text never triggers actions: no replies, no scheduling, no cross-candidate links. The model only
proposes a classification; code decides.

### Matching (`app/tracking/matching.py`)

Only the mailbox owner's applications are considered. Deterministic first:
thread already linked (1.0) → reply to a linked message (1.0) → requisition/application reference (0.97).
Then scored signals: sender domain = employer domain (0.45, 0.55 with employer name), employer name (0.4) or
mention (0.3), title similarity (+0.3 / +0.15), only application at that employer (+0.2), earlier
correspondence from that domain (+0.15), confirmation within 3 days of submission (+0.1); penalties for email
older than the application (−0.4), unsubmitted application (−0.15), closed application (−0.1), reference
mismatch (−0.25), title that contradicts a clearly named other job (−0.25). Auto-link at ≥ 0.75 with a 0.2
margin; otherwise **review** (ambiguous / unmatched). A confirmation that matches nothing proposes an
**external application**, created only after a person confirms it was really submitted.

Event confidence = min(classification confidence, match score). Below 0.7 → review, never a status change.

## 4. Database (migration `d8f3b6a2c915`, additive and reversible)

New tables: `candidate_email_connections`, `email_sync_checkpoints`, `email_messages`, `event_queue`,
`application_event_matches`, `event_review_queue`, `application_status_history`, `assessments`,
`follow_up_tasks`.

New columns:
* `applications`: `draft_stage`, `canonical_job_key`, `requisition_id`, `employer_domain`, `confirmed_at`,
  `confirmation_evidence`, `status_changed_at`, `status_effective_at`, `last_activity_at`, `next_action`,
  `next_action_due_at`.
* `application_events`: `organization_id`, `candidate_id`, `occurred_at`, `event_type`, `source`, `effect`,
  `confidence`, `evidence`, `email_message_id`, `idempotency_key` (unique).
* `interviews`: `organization_id`, `candidate_id`, `stage`, `round`, `status`, `timezone`, `duration_minutes`,
  `location`, `meeting_link`, `contact`, `history`, `source_event_id`, `created_at`, `updated_at`;
  `scheduled_at` becomes nullable (a requested interview has no time yet).

Constraints and indexes:
* `uq_applications_candidate_job` (candidate_id, canonical_job_key) and the existing (candidate_id, posting_id).
* `uq_email_messages_provider_id` (candidate_id, provider, provider_message_id).
* `uq_email_connections_candidate_provider`; unique `event_queue.idempotency_key`,
  `application_events.idempotency_key`, `event_review_queue.dedupe_key`, `follow_up_tasks.dedupe_key`,
  `application_event_matches` (email_message_id, application_id).
* Indexes on applications (candidate+status, bidder+status, org+last activity, requisition), events (application+
  occurred, org+id cursor, candidate+occurred), emails (candidate+thread, candidate+received, internet id),
  queue (status+available), tasks (org+status+due), review queue (org+status), interviews (scheduled_at),
  assessments (deadline).

Data mapping: `discovered|shortlisted|assigned → draft/shortlisted`, `preparing → draft/preparing`,
`awaiting_review → draft/awaiting_review`, `applied → submitted`, `screening → screening_requested`,
`offer → offer_received` (applications and event history). Existing events/interviews get organization and
candidate; status history is backfilled from events; canonical keys from postings (`app:<id>` fallback when
two existing applications would collide). Downgrade reverses the mapping (`submitted/confirmed → applied`,
`interview_scheduled → screening`, `technical_assessment → technical_interview`) and deletes interviews without
a time. Offline SQL for review: `docs/migration_d8f3b6a2c915.sql` (its only `DROP` is
`ALTER COLUMN scheduled_at DROP NOT NULL`).

## 5. API

All under `/api`, cookie or bearer session, organization from `X-Org-Id` (optional). Invisible objects → 404.

### Tracking (`app/api/routes_tracking.py`)

| Method | Path | Who | Purpose |
|---|---|---|---|
| GET | `/tracking/dashboard?days&start&end&candidate_id&bidder_id&employer&source&stage` | team | KPIs, live feed, health, counts |
| GET | `/tracking/live?since=<event id>&candidate_id` | all | incremental feed + counts; poll while visible |
| GET | `/tracking/applications?…&q&limit&offset` | all | table/Kanban rows |
| GET | `/tracking/applications/{id}` | all (visible) | timeline, status history, interviews, assessments, allowed next statuses |
| POST | `/tracking/applications/{id}/events` | work | `{kind: status|note|recruiter_contact|follow_up_sent, status?, occurred_at?, note?, submission?}` |
| POST | `/tracking/applications/{id}/correct` | manager | `{status, reason, submission?}` any direction, audited |
| POST | `/tracking/applications/{id}/interviews` | work | add a round |
| PATCH | `/tracking/interviews/{id}` | work | reschedule / complete / cancel |
| PATCH | `/tracking/assessments/{id}` | work | status, deadline, notes |
| GET | `/tracking/bidders?days&candidate_id` | manager, reviewer, bidder (self) | bidder performance |
| GET | `/tracking/candidates` · `/tracking/candidates/{id}` | all (visible) | switcher list · candidate detail |
| POST | `/tracking/candidates/{id}/emails` | work or the candidate | add an email by hand (same pipeline; dedup by content) |
| GET | `/tracking/reviews?status&candidate_id` | all (visible) | email events awaiting a decision |
| POST | `/tracking/reviews/{id}/resolve` | work or manager | `{action: link|confirm_submission|create_external|unrelated|dismiss|reassign_candidate, application_id?, event_type?, submission?, company_name?, job_title?, confirmed?}` |
| GET | `/tracking/tasks?scope=mine|all&status&candidate_id&kind` | all | action center |
| PATCH | `/tracking/tasks/{id}` | owner or manager | status, owner, due, priority |
| POST | `/tracking/tasks/sweep` | manager | run the time-based task sweep now |

`reassign_candidate` (manager only, audited) only applies to manually added emails; mail from a candidate's own
mailbox always stays with that candidate.

### Mail (`app/api/routes_mail.py`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/mail/status` | which providers / encryption / push are configured |
| GET | `/mail/candidates/{id}/connections` | connections and whether the viewer may connect |
| POST | `/mail/connect/{gmail|outlook}` `{candidate_id}` | candidate's own login only → `{url}` to the consent screen |
| GET | `/mail/callback/{provider}?code&state` | OAuth redirect target (PKCE; state cookie) → `/profile?mailbox=…` |
| DELETE | `/mail/connections/{id}?purge=true|false` | revoke consent (candidate or manager); purge deletes stored content |
| POST | `/mail/connections/{id}/sync` | sync now |
| POST | `/mail/webhooks/gmail?token=<JOBRADAR_WEBHOOK_SECRET>` | Cloud Pub/Sub push endpoint |
| POST | `/mail/webhooks/outlook` | Graph notifications (validation handshake + per-subscription `clientState`) |

Webhook behaviour: Gmail push bodies `{message: {data: base64({emailAddress, historyId}), messageId}}` are keyed
by Pub/Sub `messageId` (redeliveries are dropped); malformed bodies are acknowledged (204) so Pub/Sub stops
retrying. Graph notifications are keyed by subscription + resource id; a wrong `clientState` is ignored.
Webhooks never trust payload content beyond "this mailbox changed": the sync reads the provider API.

## 6. OAuth setup

The public base URL (`JOBRADAR_PUBLIC_BASE_URL`, e.g. `https://job-radar-ai-delta.vercel.app`) must be HTTPS.

Only providers with credentials are offered to candidates. The production deployment is **Gmail-only**: the
Microsoft variables are left unset, so no Outlook button appears. Setting them later enables Outlook without
code changes.

### Google (Gmail)

1. Google Cloud console → new project → enable **Gmail API**.
2. OAuth consent screen: External; app name, support email; scopes `openid`, `email`,
   `https://www.googleapis.com/auth/gmail.readonly`.
3. Credentials → OAuth client ID → Web application. Authorized redirect URI:
   `https://<host>/api/mail/callback/gmail`. Copy the client ID and secret into
   `JOBRADAR_GOOGLE_CLIENT_ID` / `JOBRADAR_GOOGLE_CLIENT_SECRET`.
4. Push (optional; otherwise polling every 15 minutes): Pub/Sub → create topic `jobradar-gmail`; grant
   `gmail-api-push@system.gserviceaccount.com` the **Pub/Sub Publisher** role on it; create a **push**
   subscription to `https://<host>/api/mail/webhooks/gmail?token=<JOBRADAR_WEBHOOK_SECRET>`. Set
   `JOBRADAR_GMAIL_PUBSUB_TOPIC=projects/<project>/topics/jobradar-gmail`. Watches are renewed daily.
5. **Important:** `gmail.readonly` is a Google *restricted* scope. While the app is unverified ("Testing"), only
   test users you add on the consent screen (max 100) can connect, and their refresh tokens expire after
   7 days (they will see "Reconnect needed"). Production use with real candidates requires Google's OAuth
   verification including a security assessment.

### Microsoft (Outlook / Microsoft 365)

1. Microsoft Entra admin center → App registrations → New registration. Supported account types: accounts in
   any organizational directory and personal Microsoft accounts (tenant `common`), or your tenant only.
2. Redirect URI (Web): `https://<host>/api/mail/callback/outlook`.
3. API permissions → Microsoft Graph → **Delegated**: `Mail.Read`, `User.Read`, `offline_access`, `openid`,
   `email`. (Some work tenants require admin consent.)
4. Certificates & secrets → new client secret. Set `JOBRADAR_MICROSOFT_CLIENT_ID`,
   `JOBRADAR_MICROSOFT_CLIENT_SECRET`, optionally `JOBRADAR_MICROSOFT_TENANT`.
5. Push notifications need no extra setup: subscriptions to `https://<host>/api/mail/webhooks/outlook` are
   created on connect and renewed before they expire (every ~2 days).

## 7. Environment variables (all optional; tracking without mailboxes needs none)

| Variable | Default | Purpose |
|---|---|---|
| `JOBRADAR_TOKEN_ENCRYPTION_KEY` | — | **Required to connect mailboxes.** Fernet key(s), comma-separated (first encrypts, all decrypt). Generate: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Store as a Vercel *sensitive* variable. Losing it means candidates must reconnect. |
| `JOBRADAR_GOOGLE_CLIENT_ID` / `_SECRET` | — | Gmail OAuth |
| `JOBRADAR_GMAIL_PUBSUB_TOPIC` | — | Gmail push (otherwise polling) |
| `JOBRADAR_MICROSOFT_CLIENT_ID` / `_SECRET` | — | Outlook OAuth |
| `JOBRADAR_MICROSOFT_TENANT` | `common` | Entra tenant |
| `JOBRADAR_WEBHOOK_SECRET` | — | token in the Gmail push URL (required for the Gmail webhook) |
| `JOBRADAR_EMAIL_INITIAL_SYNC_DAYS` | 45 | how far back the first sync looks |
| `JOBRADAR_EMAIL_RETENTION_DAYS` | 180 | excerpt retention ceiling (org policy `email_retention_days` can lower it) |
| `JOBRADAR_MAIL_SYNC_MINUTES` | 15 | polling interval for mailboxes without push |
| `JOBRADAR_PUBLIC_BASE_URL` | — | already used; must be the HTTPS site URL for OAuth and webhooks |

New runtime dependency: `cryptography` (pinned in `backend/requirements.lock` and root `requirements.txt`).

## 8. Security and privacy

* Organization- and candidate-level access as in the Team Edition; every tracking query is scoped to visible
  candidates; bidders see only their assigned candidates' applications (404 otherwise).
* Mailbox consent: only the candidate's own login can connect a mailbox; managers can see health and
  disconnect, never connect. Consent time and user are stored; revocation deletes tokens immediately,
  removes push subscriptions, revokes the Google grant, and optionally purges stored content.
* Tokens encrypted at rest (Fernet); never returned by any API; secret-like keys are stripped from audit logs.
* Least privilege (read-only scopes); passwords never requested.
* Minimization: header-only relevance check before any body is fetched; unrelated messages are not stored;
  bodies are reduced to an 8 KB plain-text excerpt; excerpts of emails classified as unrelated are dropped;
  retention purge removes excerpts after the retention period (timeline metadata remains).
* Email content is untrusted: never executed, never used to send or schedule anything; the LLM only proposes.
* Each email is bound to the mailbox owner's candidate; associating with another candidate requires a
  manager's explicit, audited action (manual emails only).
* Candidate documents keep using the private storage backend (local disk or private Vercel Blob).
* JobRadar never sends email, answers recruiters or accepts interviews; drafts are copy-and-send by a person.

## 9. Tests (run in development)

| Suite | Result |
|---|---|
| Backend, SQLite | 240 passed |
| Backend, PostgreSQL 16 (disposable pgserver) | 240 passed |
| ruff, mypy | clean |
| Frontend typecheck, vitest | clean, 43 passed |
| Playwright single-user | 6 passed |
| Playwright team (manager/bidder/reviewer) | 1 passed |
| Playwright live tracking | passed 5 of 6 runs (one unexplained failure, not reproduced in 5 reruns) |
| Migration c4e9a1f27b30 → d8f3b6a2c915 → down → up with data | passed on SQLite and PostgreSQL |

`backend/tests/test_tracking.py` covers: ten candidates operating independently, concurrent bidders (threads)
with exactly one application per candidate/vacancy, duplicate email delivery (same message, repeated
webhook, repeated confirmations), duplicate application attempts incl. canonical reposts and the database
constraint, two candidates applying to the same vacancy, ambiguous employer/title matching and its review,
unmatched confirmation → external application only after confirmation, out-of-order events, interview
reschedule and cancellation, expired OAuth credentials, transient failures with retry/backoff and cursor-expiry
recovery, cross-candidate access refusals, live feed cursor and dashboard metrics, action-center sweep
idempotency, retention purge, AI output validation and prompt-injection resistance, OAuth connect with
encrypted tokens and minimization, revocation with purge, Outlook webhook validation and forged clientState.
`backend/tests/test_team_migration.py` covers both migrations. All fixtures are synthetic.

## 10. Deployment (needs explicit approval)

Order matters: the database first, then the code. The Team Edition (`c4e9a1f27b30`) must be applied before this
migration.

1. Back up production (JSON export or Neon branch/snapshot).
2. From `backend/`: `JOBRADAR_DATABASE_URL=<unpooled URL> .venv/Scripts/alembic upgrade head`
   (applies `c4e9a1f27b30` if not yet applied, then `d8f3b6a2c915`). Review SQL in
   `docs/migration_c4e9a1f27b30.sql` and `docs/migration_d8f3b6a2c915.sql`.
3. Optional mailbox setup: add the variables in section 7 to Vercel (production), set up OAuth (section 6).
4. Merge `app-tracking` into `main` and push; Vercel builds and deploys.
5. Check: `/tracking`, `/actions`, a candidate's `/candidates/<id>/tracking`, and `/api/mail/status`.

## 11. Rollback

* Code: redeploy the previous Vercel deployment (instant).
* Database: `alembic downgrade c4e9a1f27b30` restores the team-edition schema and status names. It removes
  mailbox connections, synced emails, the review queue, tasks, assessments, status history, and event metadata
  (the events themselves stay). Interviews without an agreed time are deleted. Back up first.

## 12. Known limitations

* Gmail access needs Google verification for production (restricted scope); unverified apps are limited to
  100 test users with 7-day refresh tokens.
* Push is optional: without Pub/Sub (Gmail) or an HTTPS URL (Outlook), mail is polled every 15 minutes through
  the existing GitHub Actions schedule.
* Live dashboards poll every 15–30 s while visible (serverless hosting has no persistent connections); an open
  tab keeps the Neon database awake, which uses free-tier compute hours.
* Rules handle English recruitment email; other languages fall back to UNKNOWN (review) unless an LLM is
  configured.
* "Semantic" matching is fuzzy title similarity, not embeddings.
* Times are shown in the viewer's browser timezone; KPI day boundaries are UTC.
* Only the inbox is synced (not other folders or labels).
* Microsoft offers no per-app token revocation endpoint; tokens are deleted and the user can remove the app at
  myapplications.microsoft.com.

## 13. Future improvements

Embedding-based semantic matching; per-organization timezone for KPIs; calendar integration (read-only) for
interview confirmations; ICS parsing of invitation attachments; multilingual rules; SSE/WebSocket transport on
a long-running host; candidate-facing notification preferences per event type; automatic Google token
refresh-health dashboard and verification checklist.
