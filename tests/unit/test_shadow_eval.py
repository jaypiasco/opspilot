import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from packages.agents import llm_router


class _FakeSessionContext:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, exc_type, exc, tb):
        return False


@pytest.mark.asyncio
async def test_shadow_eval_runs_in_background_and_inserts_row(monkeypatch):
    executed = []
    mock_session = MagicMock()
    mock_session.execute = AsyncMock(side_effect=lambda stmt, params=None: executed.append((str(stmt), params)))
    mock_session.commit = AsyncMock()

    monkeypatch.setattr(llm_router, "get_session_factory", lambda: (lambda: _FakeSessionContext(mock_session)))
    monkeypatch.setattr(
        llm_router,
        "get_settings",
        lambda: SimpleNamespace(
            gemini_api_key="test-key",
            primary_model="gemini-3.5-flash-lite",
            shadow_model="gemini-3.8-flash",
        ),
    )

    def fake_call_gemini(model: str, system_prompt: str, user_prompt: str):
        if model == "gemini-3.5-flash-lite":
            return llm_router.LLMResponse(
                text="primary-ok",
                model=model,
                latency_ms=42,
                input_tokens=10,
                output_tokens=5,
                cost_usd=0.0001,
            )
        return llm_router.LLMResponse(
            text="shadow-ok",
            model=model,
            latency_ms=88,
            input_tokens=10,
            output_tokens=7,
            cost_usd=0.0002,
        )

    monkeypatch.setattr(llm_router, "_call_gemini", fake_call_gemini)

    resp = llm_router.generate_with_fallback(
        "sys",
        "usr",
        thread_id="t-123",
        tenant_id="acme",
        workflow="qa",
    )
    assert resp.text == "primary-ok"
    assert len(llm_router._background_tasks) == 1

    await asyncio.gather(*list(llm_router._background_tasks))

    assert len(executed) == 1
    stmt, params = executed[0]
    assert "INSERT INTO shadow_eval_runs" in stmt
    assert params["thread_id"] == "t-123"
    assert params["tenant_id"] == "acme"
    assert params["workflow"] == "qa"
    assert params["primary_model"] == "gemini-3.5-flash-lite"
    assert params["shadow_model"] == "gemini-3.8-flash"
    assert params["primary_output"] == "primary-ok"
    assert params["shadow_output"] == "shadow-ok"
    assert params["primary_latency_ms"] == 42
    assert params["shadow_latency_ms"] == 88
    assert params["primary_tokens"] == 15
    assert params["shadow_tokens"] == 17
    mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_shadow_eval_inserts_row_even_when_shadow_errors(monkeypatch):
    executed = []
    mock_session = MagicMock()
    mock_session.execute = AsyncMock(side_effect=lambda stmt, params=None: executed.append((str(stmt), params)))
    mock_session.commit = AsyncMock()

    monkeypatch.setattr(llm_router, "get_session_factory", lambda: (lambda: _FakeSessionContext(mock_session)))
    monkeypatch.setattr(
        llm_router,
        "get_settings",
        lambda: SimpleNamespace(
            gemini_api_key="test-key",
            primary_model="gemini-3.5-flash-lite",
            shadow_model="gemini-3.8-flash",
        ),
    )

    def fake_call_gemini(model: str, system_prompt: str, user_prompt: str):
        if model == "gemini-3.5-flash-lite":
            return llm_router.LLMResponse(
                text="primary-ok",
                model=model,
                latency_ms=25,
                input_tokens=8,
                output_tokens=4,
                cost_usd=0.0001,
            )
        raise RuntimeError("shadow timeout")

    monkeypatch.setattr(llm_router, "_call_gemini", fake_call_gemini)

    resp = llm_router.generate_with_fallback("sys", "usr", thread_id="t-err", tenant_id="default", workflow="qa")
    assert resp.text == "primary-ok"

    await asyncio.gather(*list(llm_router._background_tasks))

    assert len(executed) == 1
    _, params = executed[0]
    assert params["shadow_output"].startswith("[shadow-error]")
    assert params["shadow_latency_ms"] == 0
    assert params["shadow_tokens"] == 0
    assert params["shadow_cost_usd"] == 0.0
    mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_shadow_eval_skipped_when_disabled_or_on_fallback(monkeypatch):
    monkeypatch.setattr(
        llm_router,
        "get_settings",
        lambda: SimpleNamespace(
            gemini_api_key="test-key",
            primary_model="gemini-3.5-flash-lite",
            shadow_model="gemini-3.8-flash",
        ),
    )

    def fake_call_gemini(model: str, system_prompt: str, user_prompt: str):
        if model == "gemini-3.5-flash-lite":
            raise RuntimeError("primary down")
        return llm_router.LLMResponse(
            text="fallback-ok",
            model=model,
            latency_ms=30,
            input_tokens=5,
            output_tokens=3,
            cost_usd=0.0001,
        )

    monkeypatch.setattr(llm_router, "_call_gemini", fake_call_gemini)

    resp = llm_router.generate_with_fallback("sys", "usr")
    assert resp.text == "fallback-ok"
    assert len(llm_router._background_tasks) == 0

    resp_disabled = llm_router.generate_with_fallback("sys", "usr", primary_model="gemini-3.8-flash", enable_shadow=False)
    assert resp_disabled.text == "fallback-ok"
    assert len(llm_router._background_tasks) == 0
