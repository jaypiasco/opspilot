import hashlib
import math
import threading
from collections import OrderedDict
from collections.abc import Iterable
from typing import Any
from uuid import uuid4

from google import genai
from google.genai import types
from sqlalchemy import text

from packages.core.config import get_settings
from packages.core.db import get_session_factory

_MAX_CACHE_SIZE = 1024
_CACHE_LOCK = threading.Lock()
_EMBEDDING_CACHE: OrderedDict[tuple[str, str, int, str], tuple[float, ...]] = OrderedDict()
_CACHE_STATS: dict[str, int] = {"hits": 0, "misses": 0}
_CACHE_INSTANCE_ID = str(uuid4())


def get_embedding_cache_stats() -> dict[str, Any]:
    """Return thread-safe embedding cache hit/miss telemetry."""
    with _CACHE_LOCK:
        hits = _CACHE_STATS["hits"]
        misses = _CACHE_STATS["misses"]
        total = hits + misses
        return {
            "hits": hits,
            "misses": misses,
            "total_requests": total,
            "hit_rate": round(hits / total, 4) if total > 0 else None,
        }


def reset_embedding_cache() -> None:
    """Clear the embedding LRU cache and reset hit/miss counters."""
    global _CACHE_INSTANCE_ID
    with _CACHE_LOCK:
        _EMBEDDING_CACHE.clear()
        _CACHE_STATS["hits"] = 0
        _CACHE_STATS["misses"] = 0
        _CACHE_INSTANCE_ID = str(uuid4())


async def persist_embedding_cache_stats() -> None:
    """Persist this process's cumulative cache counters without double-counting retries."""
    with _CACHE_LOCK:
        instance_id = _CACHE_INSTANCE_ID
        hits = _CACHE_STATS["hits"]
        misses = _CACHE_STATS["misses"]

    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            text(
                """
                INSERT INTO embedding_cache_metrics (instance_id, hits, misses)
                VALUES (:instance_id, :hits, :misses)
                ON CONFLICT (instance_id) DO UPDATE
                SET hits = GREATEST(embedding_cache_metrics.hits, EXCLUDED.hits),
                    misses = GREATEST(embedding_cache_metrics.misses, EXCLUDED.misses),
                    updated_at = NOW()
                """
            ),
            {"instance_id": instance_id, "hits": hits, "misses": misses},
        )
        await session.commit()


def _cache_put(key: tuple[str, str, int, str], vector: Iterable[float]) -> None:
    with _CACHE_LOCK:
        _EMBEDDING_CACHE[key] = tuple(vector)
        _EMBEDDING_CACHE.move_to_end(key)
        while len(_EMBEDDING_CACHE) > _MAX_CACHE_SIZE:
            _EMBEDDING_CACHE.popitem(last=False)


def deterministic_fallback_embedding(text: str, dim: int = 768) -> list[float]:
    """Deterministic unit-norm hash embedding for offline/unit-test environments."""
    vec = [0.0] * dim
    for token in text.lower().split():
        h = int(hashlib.sha256(token.encode("utf-8")).hexdigest(), 16)
        idx = h % dim
        sign = 1.0 if (h >> 1) % 2 == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed_texts(texts: Iterable[str]) -> list[list[float]]:
    """Embed texts using Gemini Embeddings (with offline deterministic fallback and LRU cache)."""
    items = list(texts)
    if not items:
        return []

    settings = get_settings()
    mode = "gemini" if settings.gemini_api_key else "local"
    results: list[list[float] | None] = [None] * len(items)
    missing: list[tuple[int, str, tuple[str, str, int, str]]] = []

    with _CACHE_LOCK:
        for idx, text in enumerate(items):
            text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            key = (mode, settings.embedding_model, settings.embedding_dim, text_hash)
            cached = _EMBEDDING_CACHE.get(key)
            if cached is not None:
                _EMBEDDING_CACHE.move_to_end(key)
                _CACHE_STATS["hits"] += 1
                results[idx] = list(cached)
            else:
                _CACHE_STATS["misses"] += 1
                missing.append((idx, text, key))

    if not missing:
        return [r for r in results if r is not None]

    # Deduplicate uncached texts within the same batch before calling provider
    unique_texts: list[str] = []
    text_to_unique_idx: dict[str, int] = {}
    for _, text, _ in missing:
        if text not in text_to_unique_idx:
            text_to_unique_idx[text] = len(unique_texts)
            unique_texts.append(text)

    if mode == "local":
        computed = [
            deterministic_fallback_embedding(t, settings.embedding_dim) for t in unique_texts
        ]
        should_cache = True
    else:
        try:
            client = genai.Client(api_key=settings.gemini_api_key)
            result = client.models.embed_content(
                model=settings.embedding_model,
                contents=unique_texts,
                config=types.EmbedContentConfig(output_dimensionality=settings.embedding_dim),
            )
            computed = [list(e.values) for e in result.embeddings]
            if len(computed) != len(unique_texts):
                raise ValueError("Embedding response count mismatch")
            should_cache = True
        except Exception:
            computed = [
                deterministic_fallback_embedding(t, settings.embedding_dim) for t in unique_texts
            ]
            # Do not poison gemini cache entries with local fallback vectors on transient errors
            should_cache = False

    for idx, text, key in missing:
        vec = computed[text_to_unique_idx[text]]
        if should_cache:
            _cache_put(key, vec)
        results[idx] = list(vec)

    return [r for r in results if r is not None]
