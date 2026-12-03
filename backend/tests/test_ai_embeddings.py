"""Phase 3: semantic embeddings, consistent vectors, configurable fallback, model routing and pricing."""
from __future__ import annotations

import json

import httpx
import pytest
import respx
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.providers import PRICING, cost_usd, get_provider
from app.core.config import get_settings
from app.matching import embeddings
from app.matching.facts import build_facts
from app.matching.pipeline import process_pending
from app.matching.scoring import compute_fit, job_text
from app.models import JobMatch, JobPosting, User
from app.services.settings import get_setting
from tests.conftest import NOW, ingest, job, make_candidate, make_source


@pytest.fixture
def voyage(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "embedding_provider", "voyage")
    monkeypatch.setattr(s, "voyage_api_key", SecretStr("test-key"))


@respx.mock
def test_voyage_request_and_cache_key(voyage: None, db: Session) -> None:
    route = respx.post("https://api.voyageai.com/v1/embeddings").mock(return_value=httpx.Response(200, json={
        "data": [{"index": 1, "embedding": [0.0, 2.0]}, {"index": 0, "embedding": [3.0, 4.0]}]}))
    emb = embeddings.get_embedder()
    assert emb.model == "voyage:voyage-3.5-lite:512"  # never shares cached vectors with another model/size
    vecs = embeddings.embed_cached(db, ["first", "second"])
    sent = json.loads(route.calls[0].request.content)
    assert sent == {"model": "voyage-3.5-lite", "input": ["first", "second"], "output_dimension": 512,
                    "input_type": "document"}
    assert route.calls[0].request.headers["authorization"] == "Bearer test-key"
    assert vecs == [[0.6, 0.8], [0.0, 1.0]]  # ordered by index, normalized
    embeddings.embed_cached(db, ["first"])
    assert route.call_count == 1  # second time from the cache


@respx.mock
def test_provider_outage_falls_back_as_configured(voyage: None, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    respx.post("https://api.voyageai.com/v1/embeddings").mock(return_value=httpx.Response(503))
    assert len(embeddings.embed_cached(db, ["text"])[0]) == 512  # hashing: deterministic
    monkeypatch.setattr(get_settings(), "embedding_fallback", "skip")
    assert embeddings.embed_cached(db, ["other text"]) == [[]]  # skip: similarity left out


@respx.mock
def test_matching_with_semantic_vectors_and_with_skip(voyage: None, db: Session, user: User,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    respx.post("https://api.voyageai.com/v1/embeddings").mock(side_effect=lambda req: httpx.Response(200, json={
        "data": [{"index": i, "embedding": [1.0] + [0.0] * 1023} for i, _ in
                 enumerate(json.loads(req.content)["input"])]}))
    cand = make_candidate(db, user)
    src = make_source(db)
    ingest(db, src, [job("1")], NOW)
    process_pending(db, allow_llm=False)
    m = db.scalar(select(JobMatch).where(JobMatch.candidate_id == cand.id))
    assert m is not None and m.embedding_similarity == 1.0 and m.stage == "scored"

    # Experience relevance must not collapse to 0 because the job vector is 1024-dimensional.
    p = db.scalar(select(JobPosting))
    assert p is not None and p.requirements is not None
    facts = build_facts(cand)
    weights = get_setting(db, "matching.weights")
    semantic = compute_fit(p, p.requirements, facts, weights, job_vec=[1.0] + [0.0] * 1023)
    local = compute_fit(p, p.requirements, facts, weights)
    assert semantic.components == local.components

    monkeypatch.setattr(get_settings(), "embedding_fallback", "skip")
    respx.post("https://api.voyageai.com/v1/embeddings").mock(return_value=httpx.Response(503))
    ingest(db, src, [job("1"), job("2", "Backend Python Engineer")], NOW)
    process_pending(db, allow_llm=False)
    m2 = db.scalar(select(JobMatch).join(JobPosting).where(JobPosting.external_id == "2"))
    assert m2 is not None and m2.embedding_similarity is None and m2.stage == "scored" and m2.fit_score


def test_mixed_vector_sizes_compare_like_with_like(db: Session, user: User) -> None:
    from app.matching.pipeline import match_one

    cand = make_candidate(db, user)
    src = make_source(db)
    ingest(db, src, [job("1")], NOW)
    process_pending(db, allow_llm=False)
    p = db.scalar(select(JobPosting))
    assert p is not None and p.requirements is not None
    m = match_one(db, p, cand, build_facts(cand), embeddings.hashing_embedder().embed(["Python engineer"])[0],
                  [1.0] + [0.0] * 1023, allow_llm=False)
    assert m.embedding_similarity is not None and m.embedding_similarity > 0
    assert job_text(p, p.requirements)


def test_bulk_extraction_uses_the_cheaper_model(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "llm_provider", "anthropic")
    monkeypatch.setattr(s, "anthropic_api_key", SecretStr("k"))
    bulk, main = get_provider("job_extraction"), get_provider("match_review")
    assert bulk is not None and main is not None
    assert (bulk.model, main.model) == ("claude-haiku-5-5", "claude-sonnet-5-5")


def test_unknown_models_count_against_the_cap() -> None:
    highest = max(p[1] for p in PRICING.values())
    assert cost_usd("some-new-model", 0, 1_000_000) == highest
    assert cost_usd("llama3.1", 0, 1_000_000, provider="local") == 0.0
    assert cost_usd("claude-haiku-5-5", 1_000_000, 0) == PRICING["claude-haiku-5-5"][0]
