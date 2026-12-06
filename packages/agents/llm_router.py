import time
from dataclasses import dataclass

from google import genai
from google.genai import types

from packages.core.config import get_settings

# Approximate per-1M token pricing (USD)
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
}


@dataclass
class LLMResponse:
    text: str
    model: str
    latency_ms: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_rate, out_rate = _MODEL_PRICING_PER_1M.get(model, (0.50, 1.50))
    return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000, 6)


def _call_gemini(model: str, system_prompt: str, user_prompt: str) -> LLMResponse:
    settings = get_settings()
    t0 = time.perf_counter()
    client = genai.Client(api_key=settings.gemini_api_key)
    resp = client.models.generate_content(
        model=model,
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.2,
        ),
    )
    latency_ms = int((time.perf_counter() - t0) * 1000)
    usage = getattr(resp, "usage_metadata", None)
    in_tok = getattr(usage, "prompt_token_count", 0) or max(1, len(user_prompt.split()))
    out_tok = getattr(usage, "candidates_token_count", 0) or max(1, len((resp.text or "").split()))
    return LLMResponse(
        text=resp.text or "",
        model=model,
        latency_ms=latency_ms,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=estimate_cost_usd(model, in_tok, out_tok),
    )


def generate_with_fallback(
    system_prompt: str,
    user_prompt: str,
    primary_model: str | None = None,
    fallback_model: str | None = None,
) -> LLMResponse:
    """Invoke primary model with circuit-breaker fallback on provider errors."""
    settings = get_settings()
    primary = primary_model or settings.primary_model
    fallback = fallback_model or settings.shadow_model

    if not settings.gemini_api_key:
        # Deterministic offline response for unit tests without live API keys
        return LLMResponse(
            text=f"[offline-mock:{primary}] Processed request safely.",
            model=primary,
            latency_ms=1,
            input_tokens=len(user_prompt.split()),
            output_tokens=6,
            cost_usd=0.0,
        )

    try:
        return _call_gemini(primary, system_prompt, user_prompt)
    except Exception:
        return _call_gemini(fallback, system_prompt, user_prompt)


def record_langfuse_generation(
    *,
    trace_name: str,
    thread_id: str,
    tenant_id: str,
    resp: LLMResponse,
) -> None:
    settings = get_settings()
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return
    try:
        from langfuse import Langfuse

        lf = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
        trace = lf.trace(
            name=trace_name,
            session_id=thread_id,
            metadata={"tenant_id": tenant_id},
        )
        trace.generation(
            name=trace_name,
            model=resp.model,
            output=resp.text[:500],
            usage={"input": resp.input_tokens, "output": resp.output_tokens},
            metadata={"latency_ms": resp.latency_ms, "cost_usd": resp.cost_usd},
        )
    except Exception:
        pass
