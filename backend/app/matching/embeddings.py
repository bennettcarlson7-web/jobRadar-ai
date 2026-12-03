"""Embeddings behind a provider-independent interface, cached by content hash.

The default `hashing` embedder is deterministic, offline and free (signed feature hashing over words and
bigrams). It captures lexical overlap well enough for retrieval and duplicate screening. Provider
embeddings (OpenAI or a local OpenAI-compatible server) can be switched on for better semantic recall.
"""
from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import sha256_hex
from app.models import Embedding

logger = logging.getLogger("jobradar.embeddings")
_WORD = re.compile(r"[a-z0-9+#]+(?:\.[a-z0-9]+)?")
_STOP = set("a an and are as at be by for from has have in is it its of on or our the to we will with you your "
            "this that they their who what which work working team teams role job about across all also can "
            "more other such using use including into over well within".split())


class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _norm(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else v


class HashingEmbedder:
    def __init__(self, dim: int = 512):
        self.dim = dim
        self.model = f"hashing-v1-{dim}"

    def _features(self, text: str) -> list[str]:
        words = [w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1]
        return words + [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            v = [0.0] * self.dim
            feats = self._features(text)
            counts: dict[str, int] = {}
            for f in feats:
                counts[f] = counts.get(f, 0) + 1
            for f, c in counts.items():
                h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
                v[h % self.dim] += (1.0 if (h >> 63) & 1 else -1.0) * (1 + math.log(c))
            out.append(_norm(v))
        return out


class OpenAICompatibleEmbedder:
    def __init__(self, base_url: str, model: str, api_key: str | None, extra: dict[str, Any] | None = None,
                 label: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = label or model  # the cache key: different dimensions must not share vectors
        self.api_model = model
        self.api_key = api_key
        self.extra = extra or {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        resp = httpx.post(f"{self.base_url}/embeddings", json={"model": self.api_model, "input": texts, **self.extra},
                          headers=headers, timeout=60)
        resp.raise_for_status()
        data = sorted(resp.json()["data"], key=lambda d: d["index"])
        return [_norm([float(x) for x in d["embedding"]]) for d in data]


_default = HashingEmbedder()


def get_embedder() -> Embedder:
    s = get_settings()
    dim = s.embedding_dimensions
    if s.embedding_provider == "voyage" and s.voyage_api_key:
        # Voyage AI (Anthropic's recommended embeddings partner); its API has the OpenAI-style shape.
        return OpenAICompatibleEmbedder("https://api.voyageai.com/v1", s.voyage_embedding_model,
                                        s.voyage_api_key.get_secret_value(),
                                        extra={"output_dimension": dim, "input_type": "document"},
                                        label=f"voyage:{s.voyage_embedding_model}:{dim}")
    if s.embedding_provider == "openai" and s.openai_api_key:
        return OpenAICompatibleEmbedder(s.openai_base_url, s.openai_embedding_model, s.openai_api_key.get_secret_value(),
                                        extra={"dimensions": dim}, label=f"openai:{s.openai_embedding_model}:{dim}")
    if s.embedding_provider == "local":
        return OpenAICompatibleEmbedder(s.local_llm_base_url, s.local_embedding_model, None,
                                        label=f"local:{s.local_embedding_model}")
    return _default


def hashing_embedder() -> HashingEmbedder:
    return _default


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True))


def embed_cached(session: Session, texts: list[str], embedder: Embedder | None = None) -> list[list[float]]:
    """Embed texts, reusing stored vectors for identical content. Falls back to hashing on provider errors."""
    embedder = embedder or get_embedder()
    hashes = [sha256_hex(t) for t in texts]
    rows = session.scalars(select(Embedding).where(Embedding.model == embedder.model,
                                                   Embedding.content_hash.in_(set(hashes)))).all()
    known = {r.content_hash: r.vector for r in rows}
    missing = [(h, t) for h, t in dict(zip(hashes, texts, strict=True)).items() if h not in known]
    if missing:
        try:
            vectors = embedder.embed([t for _, t in missing])
        except Exception as exc:  # provider outage must not break matching
            if embedder is _default:
                raise
            if get_settings().embedding_fallback == "skip":
                logger.warning("embedding provider failed, leaving similarity out: %s", type(exc).__name__)
                return [[] for _ in texts]  # empty vectors: callers treat similarity as unknown
            logger.warning("embedding provider failed, using hashing fallback: %s", type(exc).__name__)
            return embed_cached(session, texts, _default)
        for (h, _), vec in zip(missing, vectors, strict=True):
            known[h] = vec
            try:
                with session.begin_nested():  # another worker may have stored the same vector concurrently
                    session.add(Embedding(content_hash=h, model=embedder.model, dim=len(vec), vector=vec))
            except IntegrityError:
                pass
    return [known[h] for h in hashes]
