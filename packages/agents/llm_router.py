import asyncio
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import types
from sqlalchemy import text

from packages.core.config import get_settings
from packages.core.db import get_session_factory

logger = logging.getLogger("opspilot.llm_router")
_background_tasks: set[asyncio.Task[Any]] = set()

# Approximate per-1M token pricing (USD)
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-4-hydrogen": (0.15, 0.60),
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


async def _run_shadow_eval(
    *,
    system_prompt: str,
    user_prompt: str,
    primary_resp: LLMResponse,
    shadow_model: str,
    thread_id: str,
    tenant_id: str,
    workflow: str,
) -> None:
    """Execute shadow_model asynchronously and persist comparison to shadow_eval_runs."""
    settings = get_settings()
    if not settings.gemini_api_key:
        shadow_resp = LLMResponse(
            text=f"[offline-mock:{shadow_model}] Processed request safely.",
            model=shadow_model,
            latency_ms=1,
            input_tokens=len(user_prompt.split()),
            output_tokens=6,
            cost_usd=0.0,
        )
    else:
        try:
            shadow_resp = await asyncio.to_thread(
                _call_gemini, shadow_model, system_prompt, user_prompt
            )
        except Exception as exc:
            logger.warning("Shadow model %s failed: %s", shadow_model, exc)
            shadow_resp = LLMResponse(
                text=f"[shadow-error] {exc}",
                model=shadow_model,
                latency_ms=0,
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
            )

    try:
        session_factory = get_session_factory()
        async with session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO shadow_eval_runs (
                        thread_id, tenant_id, workflow,
                        primary_model, shadow_model,
                        primary_output, shadow_output,
                        primary_latency_ms, shadow_latency_ms,
                        primary_tokens, shadow_tokens,
                        primary_cost_usd, shadow_cost_usd
                    ) VALUES (
                        :thread_id, :tenant_id, :workflow,
                        :primary_model, :shadow_model,
                        :primary_output, :shadow_output,
                        :primary_latency_ms, :shadow_latency_ms,
                        :primary_tokens, :shadow_tokens,
                        :primary_cost_usd, :shadow_cost_usd
                    )
                    """
                ),
                {
                    "thread_id": thread_id,
                    "tenant_id": tenant_id,
                    "workflow": workflow,
                    "primary_model": primary_resp.model,
                    "shadow_model": shadow_resp.model,
                    "primary_output": primary_resp.text,
                    "shadow_output": shadow_resp.text,
                    "primary_latency_ms": primary_resp.latency_ms,
                    "shadow_latency_ms": shadow_resp.latency_ms,
                    "primary_tokens": primary_resp.input_tokens + primary_resp.output_tokens,
                    "shadow_tokens": shadow_resp.input_tokens + shadow_resp.output_tokens,
                    "primary_cost_usd": primary_resp.cost_usd,
                    "shadow_cost_usd": shadow_resp.cost_usd,
                },
            )
            await session.commit()
    except Exception as exc:
        logger.warning("Failed to persist shadow_eval_runs row: %s", exc)


async def flush_shadow_tasks() -> None:
    """Await any pending background shadow-eval tasks (useful before serverless exit)."""
    if _background_tasks:
        await asyncio.gather(*list(_background_tasks), return_exceptions=True)


def _schedule_shadow_eval(
    *,
    system_prompt: str,
    user_prompt: str,
    primary_resp: LLMResponse,
    shadow_model: str,
    thread_id: str,
    tenant_id: str,
    workflow: str,
) -> None:
    """Schedule shadow evaluation without blocking the primary response."""
    coro = _run_shadow_eval(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        primary_resp=primary_resp,
        shadow_model=shadow_model,
        thread_id=thread_id,
        tenant_id=tenant_id,
        workflow=workflow,
    )
    try:
        loop = asyncio.get_running_loop()
        task = loop.create_task(coro)
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)
    except RuntimeError:
        threading.Thread(target=lambda: asyncio.run(coro), daemon=True).start()


def generate_with_fallback(
    system_prompt: str,
    user_prompt: str,
    primary_model: str | None = None,
    fallback_model: str | None = None,
    *,
    enable_shadow: bool = True,
    thread_id: str = "unknown",
    tenant_id: str = "default",
    workflow: str = "default",
) -> LLMResponse:
    """Invoke primary model with circuit-breaker fallback on provider errors."""
    settings = get_settings()
    primary = primary_model or settings.primary_model
    fallback = fallback_model or settings.shadow_model

    if not settings.gemini_api_key:
        # Deterministic offline response for unit tests without live API keys
        resp = LLMResponse(
            text=f"[offline-mock:{primary}] Processed request safely.",
            model=primary,
            latency_ms=1,
            input_tokens=len(user_prompt.split()),
            output_tokens=6,
            cost_usd=0.0,
        )
        if enable_shadow:
            _schedule_shadow_eval(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                primary_resp=resp,
                shadow_model=settings.shadow_model,
                thread_id=thread_id,
                tenant_id=tenant_id,
                workflow=workflow,
            )
        return resp

    try:
        resp = _call_gemini(primary, system_prompt, user_prompt)
        if enable_shadow:
            _schedule_shadow_eval(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                primary_resp=resp,
                shadow_model=settings.shadow_model,
                thread_id=thread_id,
                tenant_id=tenant_id,
                workflow=workflow,
            )
        return resp
    except Exception:
        return _call_gemini(fallback, system_prompt, user_prompt)


def record_langfuse_generation(
    *,
    trace_name: str,
    thread_id: str,
    tenant_id: str,
    resp: LLMResponse,
    input_preview: str | None = None,
    user_id: str | None = None,
    tags: list[str] | None = None,
    workflow: str | None = None,
    model_parameters: dict[str, Any] | None = None,
) -> None:
    settings = get_settings()
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return
    try:
        import langfuse as langfuse_mod
        from langfuse import Langfuse

        lf = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
            environment=settings.langfuse_environment or None,
        )
        total_tokens = resp.input_tokens + resp.output_tokens
        meta: dict[str, Any] = {
            "tenant_id": tenant_id,
            "thread_id": thread_id,
            "latency_ms": resp.latency_ms,
            "cost_usd": resp.cost_usd,
        }
        if workflow:
            meta["workflow"] = workflow

        obs_kwargs: dict[str, Any] = {
            "name": trace_name,
            "as_type": "generation",
            "model": resp.model,
            "model_parameters": model_parameters or {"temperature": 0.2},
            "output": resp.text[:1000],
            "usage_details": {
                "input": resp.input_tokens,
                "output": resp.output_tokens,
                "total": total_tokens,
            },
            "cost_details": {"total": resp.cost_usd},
            "metadata": meta,
        }
        if input_preview is not None:
            obs_kwargs["input"] = input_preview[:1000]

        prop_kwargs: dict[str, Any] = {
            "session_id": thread_id[:200],
            "trace_name": trace_name[:200],
            "metadata": {
                "tenant_id": str(tenant_id)[:180],
                **({"workflow": workflow[:180]} if workflow else {}),
            },
        }
        if user_id:
            prop_kwargs["user_id"] = str(user_id)[:200]
        if tags:
            prop_kwargs["tags"] = [str(t)[:200] for t in tags if str(t).strip()]

        if hasattr(lf, "start_as_current_observation"):
            propagate = getattr(langfuse_mod, "propagate_attributes", None)
            end_time_ns = time.time_ns() + max(0, resp.latency_ms) * 1_000_000
            if propagate is not None:
                with propagate(**prop_kwargs):
                    with lf.start_as_current_observation(**obs_kwargs) as gen:
                        if hasattr(gen, "end"):
                            gen.end(end_time=end_time_ns)
            else:
                with lf.start_as_current_observation(**obs_kwargs) as gen:
                    if hasattr(gen, "end"):
                        gen.end(end_time=end_time_ns)
        elif hasattr(lf, "start_observation"):
            gen = lf.start_observation(**obs_kwargs)
            gen.end(end_time=time.time_ns() + max(0, resp.latency_ms) * 1_000_000)
        elif hasattr(lf, "trace"):
            trace = lf.trace(
                name=trace_name,
                session_id=thread_id,
                user_id=user_id,
                tags=tags,
                metadata=prop_kwargs["metadata"],
            )
            trace.generation(
                name=trace_name,
                model=resp.model,
                model_parameters=obs_kwargs["model_parameters"],
                input=input_preview[:1000] if input_preview else None,
                output=resp.text[:1000],
                usage={
                    "input": resp.input_tokens,
                    "output": resp.output_tokens,
                    "total": total_tokens,
                },
                metadata=meta,
            )
        lf.flush()
    except Exception as exc:
        logger.warning("Failed to record Langfuse generation for %s: %s", trace_name, exc)
