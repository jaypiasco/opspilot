import contextlib
import sys
import types
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy.pool import NullPool

import api.index as api_index
from packages.agents.llm_router import LLMResponse, record_langfuse_generation
from packages.core import db as core_db
from packages.core.config import Settings
from services.api.app import main as api_main
from services.api.app import worker
from services.api.app.routers import admin as admin_router_mod
from services.api.app.routers import ingest as ingest_router_mod
from services.api.app.security import auth as auth_mod
from services.api.app.security.pii import sanitize_pii


class _FakeResult:
    def __init__(self, row: Any = None, rows: list[Any] | None = None):
        self._row = row
        self._rows = rows or ([] if row is None else [row])

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class _FakeRow:
    def __init__(self, mapping: dict[str, Any]):
        self._mapping = mapping
        for key, value in mapping.items():
            setattr(self, key, value)


class _FakeAsyncSession:
    def __init__(self, *, handler=None):
        self.executed: list[tuple[str, dict[str, Any] | None]] = []
        self.commits = 0
        self.closed = False
        self._handler = handler

    async def execute(self, stmt, params=None):
        sql_text = str(stmt)
        self.executed.append((sql_text, params))
        if self._handler is not None:
            return self._handler(sql_text, params)
        return _FakeResult(row=_FakeRow({"id": str(uuid.uuid4())}))

    async def commit(self):
        self.commits += 1

    async def close(self):
        self.closed = True


@pytest.fixture
def client_with_fake_db():
    fake_session = _FakeAsyncSession()

    async def _override_get_db():
        yield fake_session

    api_main.app.dependency_overrides[core_db.get_db] = _override_get_db
    try:
        yield api_index.app, fake_session
    finally:
        api_main.app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 1. api/index.py ASGI wrapper routing & Slack URL verification
# ---------------------------------------------------------------------------


async def test_asgi_wrapper_routes_health_and_api_health(monkeypatch):
    class _FakeConn:
        async def execute(self, _stmt):
            return _FakeResult()

    class _FakeEngine:
        @asynccontextmanager
        async def connect(self):
            yield _FakeConn()

    monkeypatch.setattr(api_main, "get_engine", lambda: _FakeEngine())

    transport = httpx.ASGITransport(app=api_index.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r1 = await client.get("/health")
        r2 = await client.get("/api/health")

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json() == {"status": "ok", "database": "connected"}
    assert r2.json() == {"status": "ok", "database": "connected"}


async def test_asgi_wrapper_routes_slack_url_verification_returns_200(
    monkeypatch, client_with_fake_db
):
    asgi_app, fake_db = client_with_fake_db
    monkeypatch.setattr(
        ingest_router_mod,
        "get_settings",
        lambda: Settings(slack_signing_secret=""),
    )

    transport = httpx.ASGITransport(app=asgi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_direct = await client.post(
            "/ingest/slack",
            json={"type": "url_verification", "challenge": "chal_direct_123"},
        )
        r_prefixed = await client.post(
            "/api/ingest/slack",
            json={"type": "url_verification", "challenge": "chal_api_456"},
        )

    assert r_direct.status_code == 200
    assert r_direct.json() == {"challenge": "chal_direct_123"}
    assert r_prefixed.status_code == 200
    assert r_prefixed.json() == {"challenge": "chal_api_456"}
    assert fake_db.executed == []


# ---------------------------------------------------------------------------
# 2. services/api/app/worker.py drain_pending_events & process_one_event
# ---------------------------------------------------------------------------


async def test_drain_pending_events_bounded_max_jobs_and_empty_stop(monkeypatch):
    remaining = {"count": 5}

    async def _fake_process_one(handler):
        if remaining["count"] <= 0:
            return False
        remaining["count"] -= 1
        await handler({"id": str(uuid.uuid4())})
        return True

    monkeypatch.setattr(worker, "process_one_event", _fake_process_one)

    seen_bounded: list[dict[str, Any]] = []

    async def _handler(job: dict[str, Any]) -> dict[str, Any]:
        seen_bounded.append(job)
        return {"hitl_pending": False}

    bounded = await worker.drain_pending_events(_handler, max_jobs=3, time_budget_seconds=10.0)
    assert bounded["processed"] == 3
    assert bounded["more_pending"] is True
    assert len(seen_bounded) == 3

    drained = await worker.drain_pending_events(_handler, max_jobs=10, time_budget_seconds=10.0)
    assert drained["processed"] == 2
    assert drained["more_pending"] is False
    assert remaining["count"] == 0

    empty = await worker.drain_pending_events(_handler, max_jobs=10, time_budget_seconds=10.0)
    assert empty["processed"] == 0
    assert empty["more_pending"] is False


@pytest.mark.parametrize(
    ("handler_result", "handler_exc", "attempts", "expected_status"),
    [
        ({"hitl_pending": False}, None, 1, "completed"),
        ({"hitl_pending": True}, None, 1, "awaiting_hitl"),
        (None, RuntimeError("boom"), 5, "dlq"),
        (None, RuntimeError("transient"), 2, "pending"),
    ],
)
async def test_process_one_event_session_lifecycle_and_final_status(
    monkeypatch,
    handler_result,
    handler_exc,
    attempts,
    expected_status,
):
    event_id = str(uuid.uuid4())
    timeline: list[str] = []
    update_params: list[dict[str, Any]] = []
    dlq_events: list[tuple[str, dict[str, Any]]] = []
    session_counter = {"n": 0}

    class _EventLogger:
        def warning(self, event: str, **kwargs):
            timeline.append("dlq_event")
            dlq_events.append((event, kwargs))

    monkeypatch.setattr(worker, "event_logger", _EventLogger())

    class _TrackedSession:
        def __init__(self, idx: int):
            self.idx = idx
            self.committed = False
            self.closed = False

        async def execute(self, stmt, params=None):
            sql = str(stmt)
            if "FROM next_job" in sql:
                return _FakeResult(
                    row=_FakeRow(
                        {
                            "id": event_id,
                            "idempotency_key": "webhook:evt-1",
                            "tenant_id": "tenant-a",
                            "source": "webhook",
                            "sanitized_text": "Disk full on prod-db",
                            "thread_id": None,
                            "attempts": attempts,
                            "metadata": {},
                        }
                    )
                )
            if "RETURNING daily_token_cap" in sql:
                return _FakeResult(
                    row=_FakeRow(
                        {
                            "daily_token_cap": 10000,
                            "daily_usd_cap": 50.0,
                            "tokens_used_today": 10,
                            "usd_used_today": 0.1,
                        }
                    )
                )
            if "UPDATE inbound_events" in sql and params is not None:
                update_params.append(params)
            return _FakeResult()

        async def commit(self):
            self.committed = True
            timeline.append(f"s{self.idx}_commit")

        async def close(self):
            self.closed = True
            timeline.append(f"s{self.idx}_close")

    class _FakeFactory:
        def __call__(self):
            session_counter["n"] += 1
            sess = _TrackedSession(session_counter["n"])

            @asynccontextmanager
            async def _ctx():
                timeline.append(f"s{sess.idx}_open")
                try:
                    yield sess
                finally:
                    await sess.close()

            return _ctx()

    monkeypatch.setattr(worker, "get_session_factory", lambda: _FakeFactory())

    async def _handler(job: dict[str, Any]) -> dict[str, Any]:
        timeline.append("handler_called")
        assert job["id"] == event_id
        assert job["thread_id"]
        if handler_exc is not None:
            raise handler_exc
        return handler_result

    did_process = await worker.process_one_event(_handler)
    assert did_process is True

    # Session 1 (claim + budget) must commit and close BEFORE handler runs
    assert "s1_close" in timeline
    assert "handler_called" in timeline
    assert timeline.index("s1_commit") < timeline.index("s1_close")
    assert timeline.index("s1_close") < timeline.index("handler_called")
    assert timeline.index("handler_called") < timeline.index("s2_open")
    assert timeline.index("s2_commit") < timeline.index("s2_close")

    assert len(update_params) == 1
    assert update_params[0]["id"] == event_id
    assert update_params[0]["status"] == expected_status
    if expected_status == "dlq":
        assert timeline.index("s2_commit") < timeline.index("dlq_event")
        assert dlq_events == [
            ("worker.dlq.transitioned", {"event_id": event_id, "attempts": attempts})
        ]
    else:
        assert dlq_events == []


# ---------------------------------------------------------------------------
# 3. Admin/Cron drain & /ingest/cron/digest authorization enforcement
# ---------------------------------------------------------------------------


async def test_cron_and_admin_drain_auth_enforcement(monkeypatch):
    test_settings = Settings(
        _env_file=None,
        cron_secret="cron-top-secret",
        opspilot_api_secret="api-top-secret",
        enable_local_operator_auth=True,
        control_plane_jwt_secret="jwt-test-secret-0123456789abcdef0123456789",
    )
    monkeypatch.setattr(admin_router_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(auth_mod, "get_settings", lambda: test_settings)

    async def _fake_drain(*_args, **_kwargs):
        return {"processed": 1, "more_pending": False, "elapsed_ms": 5}

    monkeypatch.setattr(admin_router_mod, "drain_pending_events", _fake_drain)

    op_jwt = auth_mod.create_operator_token("ops-admin")

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated -> 401
        assert (await client.get("/cron/drain")).status_code == 401
        assert (await client.post("/cron/drain")).status_code == 401
        assert (await client.post("/admin/drain")).status_code == 401

        # Wrong credentials -> 401
        assert (
            await client.get("/cron/drain", headers={"Authorization": "Bearer wrong"})
        ).status_code == 401
        assert (
            await client.post("/admin/drain", headers={"X-OpsPilot-Secret": "wrong"})
        ).status_code == 401

        # /cron/drain rejects operator JWT (only accepts CRON_SECRET / X-OpsPilot-Secret)
        assert (
            await client.post("/cron/drain", headers={"Authorization": f"Bearer {op_jwt}"})
        ).status_code == 401

        # /cron/drain (GET & POST) accepts CRON_SECRET and X-OpsPilot-Secret
        r_cron_get = await client.get(
            "/cron/drain", headers={"Authorization": "Bearer cron-top-secret"}
        )
        r_cron_post = await client.post(
            "/cron/drain", headers={"X-OpsPilot-Secret": "api-top-secret"}
        )
        assert r_cron_get.status_code == 200
        assert r_cron_post.status_code == 200
        assert r_cron_get.json()["processed"] == 1

        # /admin/drain accepts CRON_SECRET, X-OpsPilot-Secret, and operator JWT
        for headers in (
            {"Authorization": "Bearer cron-top-secret"},
            {"X-OpsPilot-Secret": "api-top-secret"},
            {"Authorization": f"Bearer {op_jwt}"},
        ):
            res = await client.post("/admin/drain", headers=headers)
            assert res.status_code == 200
            assert res.json()["processed"] == 1


async def test_ingest_cron_digest_enforces_secret(monkeypatch, client_with_fake_db):
    asgi_app, _fake_db = client_with_fake_db
    monkeypatch.setattr(
        ingest_router_mod,
        "sanitize_pii",
        lambda raw_text: sanitize_pii(raw_text, use_presidio=False),
    )
    monkeypatch.setattr(
        ingest_router_mod,
        "get_settings",
        lambda: Settings(
            cron_secret="digest-cron-secret",
            opspilot_api_secret="digest-api-secret",
        ),
    )

    transport = httpx.ASGITransport(app=asgi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.post("/ingest/cron/digest")).status_code == 401
        assert (
            await client.post(
                "/ingest/cron/digest",
                headers={"Authorization": "Bearer wrong"},
            )
        ).status_code == 401

        r_bearer = await client.post(
            "/ingest/cron/digest",
            headers={"Authorization": "Bearer digest-cron-secret"},
        )
        assert r_bearer.status_code == 202
        assert r_bearer.json()["accepted"] is True

        r_secret = await client.post(
            "/ingest/cron/digest",
            headers={"X-OpsPilot-Secret": "digest-api-secret"},
        )
        assert r_secret.status_code == 202
        assert r_secret.json()["accepted"] is True


# ---------------------------------------------------------------------------
# 4. packages/core/db.py URL normalization & serverless NullPool
# ---------------------------------------------------------------------------


def test_prepare_async_db_url_strips_sslmode_and_channel_binding():
    raw = (
        "postgresql+asyncpg://user:pass@ep-demo.us-east-2.aws.neon.tech:5432/opspilot"
        "?sslmode=require&channel_binding=require&application_name=opspilot"
    )
    clean_url, connect_args = core_db._prepare_async_db_url(raw)

    assert "sslmode" not in clean_url
    assert "channel_binding" not in clean_url
    assert "application_name=opspilot" in clean_url
    assert connect_args["ssl"] == "require"
    assert connect_args["statement_cache_size"] == 0

    non_asyncpg = "postgresql+psycopg://user:pass@localhost:5432/opspilot?sslmode=require"
    untouched_url, untouched_args = core_db._prepare_async_db_url(non_asyncpg)
    assert untouched_url == non_asyncpg
    assert untouched_args == {}


async def test_is_serverless_activates_null_pool(monkeypatch):
    await core_db.dispose_engine()
    try:
        for var in ("VERCEL", "VERCEL_ENV", "SERVERLESS"):
            monkeypatch.delenv(var, raising=False)
        assert core_db.is_serverless() is False

        monkeypatch.setenv("VERCEL", "1")
        assert core_db.is_serverless() is True

        monkeypatch.setattr(
            core_db,
            "get_settings",
            lambda: Settings(
                database_url="postgresql+asyncpg://user:pass@localhost:5432/opspilot?sslmode=require"
            ),
        )
        engine = core_db.get_engine()
        assert isinstance(engine.pool, NullPool)
    finally:
        await core_db.dispose_engine()


def test_persistent_pool_uses_bounded_settings(monkeypatch):
    monkeypatch.setattr(
        core_db,
        "get_settings",
        lambda: Settings(
            database_url="postgresql+asyncpg://user:pass@localhost:5432/opspilot",
            db_pool_size=3,
            db_max_overflow=2,
            db_pool_timeout_seconds=7,
            db_pool_recycle_seconds=900,
        ),
    )
    for var in ("VERCEL", "VERCEL_ENV", "SERVERLESS"):
        monkeypatch.delenv(var, raising=False)
    engine = core_db.get_engine()
    assert engine.pool.size() == 3
    assert engine.pool._max_overflow == 2
    assert engine.pool._timeout == 7
    assert engine.pool._recycle == 900
    import asyncio

    asyncio.run(core_db.dispose_engine())


def test_api_inline_worker_is_explicit_opt_in(monkeypatch):
    for var in ("VERCEL", "VERCEL_ENV", "SERVERLESS"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("RUN_INLINE_WORKER", raising=False)
    assert api_main._should_run_inline_worker() is False
    monkeypatch.setenv("RUN_INLINE_WORKER", "false")
    assert api_main._should_run_inline_worker() is False
    monkeypatch.setenv("RUN_INLINE_WORKER", "true")
    assert api_main._should_run_inline_worker() is True
    monkeypatch.setenv("SERVERLESS", "1")
    assert api_main._should_run_inline_worker() is False


async def test_standalone_worker_entrypoint_runs_worker_loop(monkeypatch):
    calls = {}

    class FakeLoop:
        def add_signal_handler(self, signum, callback):
            calls.setdefault("signals", []).append(signum)

    async def fake_worker_loop(handler, stop_event):
        calls["handler"] = handler
        calls["stop_event"] = stop_event

    monkeypatch.setattr(worker.asyncio, "get_running_loop", lambda: FakeLoop())
    monkeypatch.setattr(worker, "worker_loop", fake_worker_loop)

    async def fake_initialize_checkpointer():
        calls["initialized"] = True
        return True

    async def fake_close_checkpointer():
        calls["closed"] = True

    async def fake_dispose_engine():
        calls["engine_disposed"] = True

    monkeypatch.setattr(worker, "_initialize_checkpointer", fake_initialize_checkpointer)
    monkeypatch.setattr(worker, "_close_checkpointer", fake_close_checkpointer)
    monkeypatch.setattr(worker, "dispose_engine", fake_dispose_engine)

    await worker.run_worker()
    assert calls["initialized"] is True
    assert calls["closed"] is True
    assert calls["engine_disposed"] is True
    assert calls["handler"] is worker.default_event_handler
    assert calls["stop_event"] is not None
    assert len(calls["signals"]) == 2


# ---------------------------------------------------------------------------
# 5. packages/agents/llm_router.py Langfuse v5 generation recording
# ---------------------------------------------------------------------------


def test_record_langfuse_generation_calls_v5_api_and_flush(monkeypatch):
    monkeypatch.setattr(
        "packages.agents.llm_router.get_settings",
        lambda: Settings(
            langfuse_public_key="pk-lf-test",
            langfuse_secret_key="sk-lf-test",
            langfuse_host="https://cloud.langfuse.com",
            langfuse_environment="test",
        ),
    )

    recorded: dict[str, Any] = {"flushed": False, "propagate": None, "obs_kwargs": None}

    class _FakeLangfuse:
        def __init__(self, **kwargs):
            recorded["init_kwargs"] = kwargs

        @contextlib.contextmanager
        def start_as_current_observation(self, **kwargs):
            recorded["obs_kwargs"] = kwargs
            yield object()

        def flush(self):
            recorded["flushed"] = True

    @contextlib.contextmanager
    def _fake_propagate_attributes(**kwargs):
        recorded["propagate"] = kwargs
        yield

    fake_langfuse_mod = types.ModuleType("langfuse")
    fake_langfuse_mod.Langfuse = _FakeLangfuse
    fake_langfuse_mod.propagate_attributes = _fake_propagate_attributes
    monkeypatch.setitem(sys.modules, "langfuse", fake_langfuse_mod)

    resp = LLMResponse(
        text="Restarted worker pod safely.",
        model="gemini-2.5-flash",
        latency_ms=42,
        input_tokens=120,
        output_tokens=24,
        cost_usd=0.000032,
    )
    record_langfuse_generation(
        trace_name="qa_specialist",
        thread_id="thread-123",
        tenant_id="tenant-xyz",
        resp=resp,
        input_preview="Why did worker pod crash?",
        user_id="U12345",
        tags=["qa", "slack"],
        workflow="qa",
    )

    assert recorded["init_kwargs"]["public_key"] == "pk-lf-test"
    assert recorded["init_kwargs"]["secret_key"] == "sk-lf-test"
    assert recorded["propagate"] == {
        "session_id": "thread-123",
        "trace_name": "qa_specialist",
        "user_id": "U12345",
        "tags": ["qa", "slack"],
        "metadata": {"tenant_id": "tenant-xyz", "workflow": "qa"},
    }
    assert recorded["obs_kwargs"]["as_type"] == "generation"
    assert recorded["obs_kwargs"]["model"] == "gemini-2.5-flash"
    assert recorded["obs_kwargs"]["input"] == "Why did worker pod crash?"
    assert recorded["obs_kwargs"]["usage_details"] == {"input": 120, "output": 24, "total": 144}
    assert recorded["obs_kwargs"]["cost_details"] == {"total": 0.000032}
    assert recorded["obs_kwargs"]["model_parameters"] == {"temperature": 0.2}
    assert recorded["flushed"] is True

    # Never raises even if Langfuse flush/client errors
    class _FailingLangfuse(_FakeLangfuse):
        def flush(self):
            raise RuntimeError("network unreachable")

    fake_langfuse_mod.Langfuse = _FailingLangfuse
    record_langfuse_generation(
        trace_name="qa_specialist",
        thread_id="thread-123",
        tenant_id="tenant-xyz",
        resp=resp,
    )


# ---------------------------------------------------------------------------
# 6. services/api/app/routers/kb.py /kb/ingest/pdf returns 501 without fitz
# ---------------------------------------------------------------------------


async def test_kb_ingest_pdf_returns_501_when_fitz_missing(monkeypatch, client_with_fake_db):
    asgi_app, _fake_db = client_with_fake_db
    monkeypatch.setitem(sys.modules, "fitz", None)

    token = auth_mod.create_operator_token("ops-user")
    transport = httpx.ASGITransport(app=asgi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.post(
            "/kb/ingest/pdf",
            headers={"Authorization": f"Bearer {token}"},
            data={"doc_key": "runbook-1", "title": "Incident Runbook"},
            files={"file": ("runbook.pdf", b"%PDF-1.4 dummy content", "application/pdf")},
        )

    assert res.status_code == 501
    assert "POST /kb/ingest" in res.json()["detail"]
