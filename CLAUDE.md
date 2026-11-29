# JobRadar AI: notes for coding agents

A modular monolith: FastAPI + SQLAlchemy 2 + Alembic in `backend/`, and React + Vite + TypeScript + Tailwind + TanStack Query in `frontend/`. Read `docs/ARCHITECTURE.md` before changing ingestion, matching or tailoring.

## Commands (Windows paths; use `bin/` instead of `Scripts/` on Linux/macOS)

```
cd backend
.venv\Scripts\python -m pytest -q          # all backend tests (~1 min)
.venv\Scripts\mypy                         # type check (strict-ish, must stay clean)
.venv\Scripts\ruff check app tests         # lint
.venv\Scripts\alembic upgrade head         # migrate
.venv\Scripts\alembic revision --autogenerate -m "..."   # after model changes; test_migrations_match_models enforces parity
.venv\Scripts\python -m uvicorn app.main:app --reload    # API on 127.0.0.1:8000
cd ..\frontend
npm run dev | npm run build | npm run typecheck | npm test | npm run test:e2e
```

## Invariants: do not break these (each has tests)

- Never treat `source_updated_at` as a publication time, and never change `discovery_class` after first sighting. The first scan of a source is `baseline` and never alerts.
- Adapters return a complete listing or raise `FetchError`. Partial data would wrongly close postings.
- Distinct requisition IDs are never merged. Semantic similarity only flags a possible duplicate; it never merges.
- Eligibility (`matching/eligibility.py`) runs before any AI call. Missing information gives `unknown` (needs review), never pass. An `ineligible` match always gets priority label `ineligible`.
- The fit score is deterministic. LLM output may add commentary (`llm_assessment`) but never changes the score.
- Only candidate-approved skills and experience are used for matching and tailoring. Never infer work authorization, citizenship or qualifications.
- Tailoring only selects and reorders approved facts. `verify_material` must pass before approval, and the material under test is never its own evidence.
- One alert per candidate per vacancy group (`alerts.idempotency_key`). Deliveries are claimed atomically.
- All LLM calls go through `ai.providers.structured_call`, which handles budget, cache, usage and the injection guard. Send only `sanitized_profile` candidate data.
- User-supplied URLs must go through `validate_public_url` / `HttpClient(public_only=True)`. Render only backend-sanitized HTML.
- Demo data is synthetic, flagged `is_demo`, and shown only to demo candidates.
- Never write durable data to the local filesystem: use `app/core/storage.py` for files and the database for state (on Vercel only `/tmp` is writable, and it is not kept).
- Timestamps are timezone-aware UTC (`UTCDateTime` rejects naive values). Convert to the candidate's zone only for display.

## Adding a source adapter

1. Subclass `SourceAdapter` in `app/adapters/` and implement `fetch()` (normalize timestamps with provenance) and `validate_config()`.
2. Register it in `adapters/registry.py`, add its kind to `SOURCE_KINDS` in `api/routes_sources.py`, and add a fixture-based test in `tests/test_adapters.py` (use `respx`).
3. Only use official APIs, authorized feeds or pages whose terms permit automated access.
