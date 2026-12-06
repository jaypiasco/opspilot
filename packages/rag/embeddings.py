import hashlib
import math
from collections.abc import Iterable

from google import genai
from google.genai import types

from packages.core.config import get_settings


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
    """Embed texts using Gemini Embeddings (with offline deterministic fallback)."""
    items = list(texts)
    if not items:
        return []

    settings = get_settings()
    if not settings.gemini_api_key:
        return [deterministic_fallback_embedding(t, settings.embedding_dim) for t in items]

    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        result = client.models.embed_content(
            model=settings.embedding_model,
            contents=items,
            config=types.EmbedContentConfig(output_dimensionality=settings.embedding_dim),
        )
        return [list(e.values) for e in result.embeddings]
    except Exception:
        return [deterministic_fallback_embedding(t, settings.embedding_dim) for t in items]
