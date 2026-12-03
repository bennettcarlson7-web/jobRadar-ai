# JobRadar AI — Team Edition

The personal job monitor upgraded to a multi-user, multi-candidate platform for a team of managers, bidders
(application specialists), reviewers and candidates. Built on the existing app: the same collectors, matching
engine, resume tailoring, authentication, analytics and application tracking, extended rather than duplicated.

Status: implemented and tested on branch `team-edition`. **Not deployed.** Production is unchanged until you approve.

## 1. Audit summary (what existed, what was missing)

| Area | Before | Team edition |
|---|---|---|
| Identity | users + sessions; `is_admin`; one owner per candidate (`candidates.owner_id`) | Organizations, memberships with roles, candidate–bidder access, candidate logins; owner_id kept as "created by" |
| Authorization | "is this my candidate?" on each endpoint | Central permission check (`app/team/access.py`) with six permissions per candidate, enforced on every endpoint |
| Jobs | Already one canonical posting per vacancy, shared by all candidates; dedup, reposts, timestamp provenance | Unchanged (it already met the brief); polling intervals now priority-based |
| Matching | Per candidate–job `job_matches` with eligibility, fit, confidence, priority | Unchanged engine; background matching only for authorized, active candidates; profile changes trigger re-scoring |
| Work allocation | none | `job_assignments` pool: manual, automatic and claim modes; atomic claims; expiry; history |
| Applications | Per candidate, unique (candidate, posting); simple statuses | Team lifecycle (15 statuses), bidder/reviewer ownership, match snapshot, confirmed submissions, quality, rework, duplicate attempts, actor on every event |
| Materials | Tailored resume, cover letter, screening answers (verified against approved facts) | Plus outreach drafts and interview prep, versions, original-vs-tailored comparison, approval by reviewer/manager/candidate only |
| Quality | none | Explainable five-dimension score, review policies, reviews with overrides |
| Analytics | Per candidate | Team command center, bidder and candidate tables, cohort-based rates, breakdowns, daily/weekly/monthly reports |
| Notifications | Candidate job alerts (email/Telegram/Slack, retries, idempotent keys) | Plus in-app role notifications with dedupe keys and an email outbox through the same retrying worker |
| Audit | none | `audit_events` for logins, membership, consent, assignments, reviews, submissions, deletions |

## 2. Architecture

```
Employers (Greenhouse / Lever / Ashby / RSS / manual)
   └─ collectors (adaptive, priority-based polling, leases, backoff) ──► job_postings (one per vacancy)
        └─ matching (eligibility → fit → confidence → priority) per authorized candidate ──► job_matches
             └─ team tick: generate_pool → auto_assign ──► job_assignments (one active per candidate+job)
                  └─ bidder: claim → start (creates application) → materials → review → confirmed submission
                       └─ applications + application_events + application_reviews + quality
                            └─ analytics (cohorts) · notifications (in-app + outbox) · audit_events
```

New backend modules (`backend/app/team/`): `access.py` (roles, permissions, audit), `policy.py` (organization
policies), `assignments.py` (pool, claims, assignment lifecycle), `quality.py` (quality score), `notify.py`
(role notifications), `analytics.py` (command center), `materials.py` (outreach, interview prep, versions,
comparison), `candidates.py` (internal IDs, bidder access, consent). Routes: `api/routes_team.py`, `api/routes_work.py`.

### Roles and permissions (enforced server-side)

| Permission on a candidate | Manager | Reviewer | Bidder (assigned only) | Candidate (own profile) |
|---|---|---|---|---|
| view | ✓ | ✓ | ✓ | ✓ |
| edit profile facts | ✓ | | | ✓ |
| work (materials, applications, claims) | ✓ | | ✓ | |
| approve materials | ✓ | ✓ | | ✓ |
| review applications | ✓ | ✓ | | |
| manage (create, delete, consent, bidders) | ✓ | | | |

- SUPER_ADMIN = `users.is_admin`: organizations, platform settings, health; manager rights in the selected organization.
- "work" also requires the candidate to be **authorized** (consent recorded) and **active**. Revoking consent releases
  all open work and hides the profile from bidders immediately.
- Anything outside your organization, or a candidate you may not see, answers **404** (IDs cannot be probed).
- Bidders see only applications they own; reviewers cannot review their own work.
- The shared employer watchlist is edited by managers and super admins only.

## 3. Database changes (migration `c4e9a1f27b30`, additive)

New tables: `organizations`, `organization_memberships`, `candidate_bidder_assignments`, `job_assignments`,
`application_reviews`, `notifications`, `audit_events`.

New columns: users (`display_name`, `is_active`); candidates (`organization_id`, `user_id`, `internal_ref`,
`authorization_status`, consent fields, `active`, `daily_target`, `education`, `certifications`,
`preferred_companies`, `preferred_technologies`, `desired_regions`, `working_hours`); applications (organization,
employer, bidder, reviewer, cover letter, origin, match snapshot, discovery/assignment/response/interview dates,
outcome, `submission`, quality, review status, rework and duplicate counters); application_events (`actor_id`,
`details`); application_materials (`approved_by_id`, `application_id`, `version`, `parent_id`, `created_by_id`);
notification_deliveries (`user_id`, `notification_id`; `candidate_id` becomes nullable); feed_events (`organization_id`).

Key constraints:
- Canonical vacancy: `uq_job_postings_source_external` (existing) plus dedup groups.
- Candidate–job match: `uq_job_matches_candidate_posting` (existing).
- Candidate–job application: `uq_applications_candidate_posting` (existing).
- One active assignment per candidate–job: partial unique index `uq_job_assignments_active`.
- Idempotent notifications: `notifications.dedupe_key` unique; `notification_deliveries.delivery_key` unique.

Data migration (plain SQL, also in `docs/migration_c4e9a1f27b30.sql`): creates organization "My team"
(slug `default`), makes every existing user its manager, attaches existing candidates and marks them authorized
("Profile created by the account holder"), gives them `CAND-000n` IDs, and renames application statuses
(resume_preparation→preparing, recruiter_screening→screening, technical_assessment→technical_interview,
interview→final_interview). Nothing is dropped.

## 4. Key behaviours

- **Atomic claims:** every assignment state change is a conditional `UPDATE … WHERE status = expected`; the loser
  gets HTTP 409. Verified with two concurrent sessions on SQLite and on Postgres.
- **No duplicates:** a second application attempt for the same candidate and vacancy is refused (409), counted on
  the existing application and reported to managers; the unique constraint is the last line of defence. Outside
  applications are checked by normalized company and title.
- **Submission needs confirmation:** `applied` requires `{confirmed: true, method, reference?, submitted_at?}`;
  opening the employer page never counts.
- **Review policy** (per organization): each bidder's first N applications, low-confidence matches, missing
  mandatory qualifications, a stable random sample, and work that needed corrections before. Such applications go to
  *awaiting review* and cannot be marked ready or applied until a reviewer approves.
- **Quality score** (0–100, weights configurable): relevance 30, accuracy 30, personalization 20, completeness 10,
  timeliness 10; each with a written reason; managers can override with a reason.
- **Balanced bidder score:** quality 35, qualified volume 25, timeliness 15, recruiter response 15, compliance 10.
  Response only counts with ≥ `min_sample` submissions old enough (cohort); weights renormalize when data is
  missing; no score before the first verified submission.
- **Metrics:** each returns value, denominator `n` and definition; unique applications only; demo data excluded.
- **Polling:** interval = min(employer-priority interval [setting `polling.priority_minutes`, default 60/30/15/15 for
  priority 0–3], activity tier, the source's own `poll_minutes`). The scheduler must run at least as often as the
  shortest interval; a 15-minute scheduler does not by itself mean every source is polled every 15 minutes.
- **Profile changes:** any change to skills or experience marks the candidate; the maintenance job re-scores
  changed candidates.
- **AI:** unchanged providers with deterministic fallback; job text is treated as untrusted data; no names or
  contact details are sent to AI providers.

## 5. API (all under `/api`; OpenAPI at `/api/docs`)

Team: `GET /team/me` · `PUT /team/me/preferences` · `GET|POST /team/members` · `PATCH|DELETE /team/members/{id}` ·
`POST /team/members/{id}/reset-password` · `GET /team/candidates` · `GET /team/candidates/compare?ids=` ·
`PATCH /team/candidates/{id}` (consent, active, target, linked login) · `PUT /team/candidates/{id}/bidders` ·
`GET|PUT /team/policy` · `GET /team/audit` · `GET /team/notifications` · `POST /team/notifications/{id}/read` ·
`POST /team/notifications/read-all` · `GET|POST /admin/organizations` · `POST /auth/password`.

Work: `GET /work/assignments` · `POST /work/assignments` (manual) · `POST /work/assignments/refresh` ·
`GET /work/assignments/{id}` · `POST /work/assignments/{id}/claim|assign|start|release` · `GET /work/workspace` ·
`GET /work/jobs/{posting_id}/matches` · `GET /work/applications` · `POST /work/applications/{id}/status` ·
`POST /work/applications/{id}/submit` · `POST /work/applications/external` · `GET /work/reviews` ·
`GET /work/applications/{id}/quality` · `POST /work/applications/{id}/review` · `GET /work/interviews` ·
`GET /work/analytics/overview` (filters: start, end, candidate_id, bidder_id, company_id, source_kind,
role_family, status, min/max_quality, min/max_match, tz) · `GET /work/analytics/report?period=day|week|month` ·
`GET /work/performance/me` · `POST /work/candidates/{id}/materials` · `GET /work/materials/{id}/compare` ·
`GET /work/materials/{id}/versions` · `GET /work/candidates/{id}/reusable-materials`.

Existing endpoints keep their paths; their permission level is now explicit (see section 2).

## 6. Environment variables

No new required variables. Existing ones (`DATABASE_URL`, `CRON_SECRET`, `JOBRADAR_AUTH_MODE=password`, SMTP and
AI keys) work as before. Team emails use the existing `JOBRADAR_SMTP_*` settings and go to each member's own
account email when they opt in (Notifications preferences). Tests only: `JOBRADAR_TEST_PG_URL` runs the backend
suite on a disposable Postgres (all tables are dropped first).

## 7. Test results (all on branch `team-edition`)

- Backend: **219 passed** on SQLite; **218 passed** on a real Postgres 16 (the SQLite-only migration test is
  covered separately below). ruff and mypy clean.
- New: 22 team tests — roles and isolation, ten candidates, organizations, deactivation, login rate limit,
  multi-candidate matching, re-scoring on fact changes, pool, concurrent claims, one active assignment, auto-assignment
  and expiry, reassignment history, duplicate prevention, full review and confirmed-submission workflow, rework,
  outside applications, candidate-specific materials, idempotent notifications and outbox, consent revocation,
  analytics from real confirmed activity, policy validation, bidder workspace.
- Migration: upgrade → data checks → downgrade → upgrade, on SQLite (automated) and Postgres (by hand), and on a
  read-only copy of production (1,922 jobs, 3,475 matches, 2 candidates): all data kept, both candidates authorized
  with internal IDs, owner became manager, 71 pool opportunities generated in 0.45 s, overview computed in 0.5 s.
- Frontend: type check clean, 38 unit tests, build OK; 6 single-user browser tests and 1 multi-person browser test
  (manager, bidder and reviewer in password mode: claim → materials → review → confirmed submission → board).

## 8. Deployment (after your approval)

1. Back up the database (as last time: full JSON copy or Neon restore point).
2. Review `docs/migration_c4e9a1f27b30.sql`.
3. From `backend/`: `JOBRADAR_DATABASE_URL=<DATABASE_URL_UNPOOLED> .venv/Scripts/alembic upgrade head`.
   The code currently in production ignores the new tables and columns, so this step is safe on its own. (The
   status rename means the old code shows renamed statuses as raw text until step 4.)
4. Merge `team-edition` into `main` and push with the bennettcarlson7-web credential. Do not push the branch alone:
   preview deployments use the production database.
5. Sign in: you are the manager of "My team". Add members under Team members, record consent and assign bidders
   under Candidates → Access & consent, set policies under Settings.

## 9. Migration and rollback

- Roll back the code: redeploy the previous production deployment in Vercel (Deployments → ⋯ → Promote).
- Roll back the schema: `alembic downgrade b7c1e2d4a9f0` drops the new tables/columns and restores old status names
  (statuses with no old equivalent map to the nearest one; team-member deliveries are deleted). Team data
  (assignments, reviews, notifications, audit) is lost on downgrade — export it first if needed.
- SQLite (local) migrations now run with foreign keys off; batch table rebuilds would otherwise cascade-delete rows.

## 10. User guides

### Managers
1. **Team members:** add each person with their own email and an initial password (12+ characters) and a role.
   Never share candidate passwords; candidates get their own login if they should approve materials.
2. **Candidates:** create a profile (or upload a CV on the profile page), then *Access & consent*: record how
   the candidate agreed, set Authorized, choose the bidders who may work on them, and a daily target.
3. **Assignments:** *Refresh pool and auto-assign* (also automatic after every collection). Assign or reassign with
   the dropdown; *Drop* removes an opportunity for good.
4. **Quality reviews:** approve, request corrections (with a comment) or override a score (with a reason).
5. **Overview / Analytics:** filter by date, candidate, bidder, source, role family, status, quality or match.
   Hover a number for its definition. Daily summaries arrive in Notifications.
6. **Settings:** auto-assignment, claim expiry, stale-work threshold, review policy, quality and performance weights.

### Bidders
1. **My workspace:** your queue on the left (urgent, yours, available, done today); J/K moves through it. The
   candidate filter keeps your place.
2. **Claim**, then **Start work** — this creates the application.
3. **Generate resume + cover letter** (and outreach or interview prep). Drafts are built only from the candidate's
   approved facts and are marked *not approved* until a reviewer, manager or the candidate approves them.
   Never add qualifications the candidate doesn't have; mandatory gaps are shown in amber.
4. **Use for this application**, then **Mark ready** — some applications go to review first.
5. Submit on the **official application page** (opening it is not a submission), then **Record submission** with
   the method and confirmation reference.
6. Record outcomes (recruiter response, interviews, rejection) on the application. **My performance** shows how
   your score is built.

## 11. Known limitations

- One role per person per organization; organization switching exists in the API (`X-Org-Id`) but not in the UI.
- The employer watchlist is shared by all organizations on one installation (fine for one team; multi-tenant SaaS
  would need per-organization watchlists).
- Auto-assignment balances open work count, not skill fit between bidders.
- Kanban moves are buttons in the details drawer, not drag and drop.
- Without an Anthropic key, requirement extraction and drafts are rule-based; quality is good but plainer.
- Login rate limiting is per email (8 failures / 15 minutes), not per IP.
- Daily summaries are produced by the maintenance cron (once a day on Vercel Hobby).
- The browser tests cover one full team flow; the backend tests cover the rest.

## 12. Recommended next steps

1. Add an Anthropic key (better requirement extraction, fit and drafts) and SMTP for team emails.
2. Per-organization watchlists and organization switcher if more teams join.
3. Skill-aware auto-assignment and per-candidate daily caps in the pool.
4. Interview calendar export (ICS) and recruiter-response capture from a forwarding mailbox.
5. Cohort charts (response/interview rate by week of submission) and A/B comparison of resume versions.
