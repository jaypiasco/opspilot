import asyncio
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row

from packages.agents import graph as graph_mod
from packages.agents.graph import (
    build_opspilot_graph,
    classify_route,
    close_checkpointer,
    init_checkpointer_tables,
    normalize_pg_conn_string,
    run_opspilot_event,
)
from packages.core.config import Settings
from services.api.app import main as api_main


def test_supervisor_routing():
    assert classify_route("Production API returning 500 outage alert") == "triage"
    assert classify_route("Draft a weekly executive digest for ops") == "content"
    assert classify_route("How do we rotate database credentials?") == "qa"


async def test_triage_pauses_at_hitl_and_resumes_on_approval():
    graph = build_opspilot_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "test-triage-1"}}

    await graph.ainvoke(
        {
            "thread_id": "test-triage-1",
            "tenant_id": "acme",
            "source": "slack",
            "sanitized_text": "Outage alert: checkout API 500 spike, open a Jira ticket.",
        },
        config=config,
    )
    snap = graph.get_state(config)
    assert snap.next == ("hitl_interrupt",)

    resumed = await graph.ainvoke(Command(resume={"approved": True}), config=config)
    assert resumed["execution_result"]["executed"] is True


async def test_qa_escalates_when_no_chunks_found():
    graph = build_opspilot_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "test-qa-empty"}}
    res = await graph.ainvoke(
        {
            "thread_id": "test-qa-empty",
            "tenant_id": "acme",
            "source": "slack",
            "sanitized_text": "What is the secret launch code?",
        },
        config=config,
    )
    assert res["route"] == "escalate"
    assert "Escalating" in res["answer"]


async def test_qa_uses_authenticated_mcp_search_when_configured(monkeypatch):
    monkeypatch.setattr(
        graph_mod,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            mcp_server_url="http://opspilot-mcp.local:8001/mcp",
            mcp_auth_token="qa-token",
        ),
    )
    events: dict[str, Any] = {}

    class _FakeHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    def _create_http_client(*, headers):
        events["headers"] = headers
        return _FakeHttpClient()

    @asynccontextmanager
    async def _streamable_http_client(url, *, http_client):
        events["url"] = url
        events["http_client"] = http_client
        yield object(), object()

    class _FakeClientSession:
        def __init__(self, read_stream, write_stream):
            events["streams"] = (read_stream, write_stream)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def initialize(self):
            events["initialized"] = True

        async def call_tool(self, name, arguments):
            events["tool"] = (name, arguments)
            return SimpleNamespace(
                structuredContent={
                    "results": [
                        {
                            "chunk_id": "chunk-1",
                            "doc_key": "runbook-1",
                            "title": "Restart service",
                            "content": "Restart the service safely.",
                            "rrf_score": 0.9,
                        }
                    ]
                },
                content=[],
            )

    monkeypatch.setattr(graph_mod, "create_mcp_http_client", _create_http_client)
    monkeypatch.setattr(graph_mod, "streamable_http_client", _streamable_http_client)
    monkeypatch.setattr(graph_mod, "ClientSession", _FakeClientSession)
    monkeypatch.setattr(
        graph_mod,
        "generate_with_fallback",
        lambda **_kwargs: SimpleNamespace(text="Restart it [runbook-1:chunk-1]."),
    )
    monkeypatch.setattr(graph_mod, "record_langfuse_generation", lambda **_kwargs: None)

    result = await graph_mod.qa_node(
        {
            "tenant_id": "acme",
            "sanitized_text": "How do I restart the service?",
            "thread_id": "mcp-qa-test",
        }
    )

    assert events["url"] == "http://opspilot-mcp.local:8001/mcp"
    assert events["headers"] == {"Authorization": "Bearer qa-token"}
    assert events["initialized"] is True
    assert events["tool"] == (
        "search_runbooks",
        {
            "params": {
                "query": "How do I restart the service?",
                "tenant_id": "acme",
                "top_k": 5,
                "role_scopes": None,
                "caller_role": "agent_reader",
            }
        },
    )
    assert result["retrieved_chunks"][0]["chunk_id"] == "chunk-1"
    assert result["citations"] == ["runbook-1:chunk-1"]


async def test_qa_falls_back_to_local_search_when_mcp_url_unset(monkeypatch):
    monkeypatch.setattr(
        graph_mod,
        "get_settings",
        lambda: Settings(_env_file=None, mcp_server_url="", mcp_auth_token=""),
    )

    @asynccontextmanager
    async def _fake_db_session():
        yield object()

    class _FakeFactory:
        def __call__(self):
            return _fake_db_session()

    async def _local_search(db, *, query, tenant_id, top_k):
        assert query == "How do I restart the service?"
        assert tenant_id == "acme"
        assert top_k == 5
        return [
            SimpleNamespace(
                chunk_id="local-1",
                doc_key="local-runbook",
                title="Restart service",
                content="Restart the service safely.",
                rrf_score=0.8,
            )
        ]

    async def _unexpected_mcp(*_args, **_kwargs):
        raise AssertionError("MCP transport must not be used when its URL is unset")

    monkeypatch.setattr(graph_mod, "get_session_factory", lambda: _FakeFactory())
    monkeypatch.setattr(graph_mod, "hybrid_search", _local_search)
    monkeypatch.setattr(graph_mod, "create_mcp_http_client", _unexpected_mcp)
    monkeypatch.setattr(
        graph_mod,
        "generate_with_fallback",
        lambda **_kwargs: SimpleNamespace(text="Restart it [local-runbook:local-1]."),
    )
    monkeypatch.setattr(graph_mod, "record_langfuse_generation", lambda **_kwargs: None)

    result = await graph_mod.qa_node(
        {
            "tenant_id": "acme",
            "sanitized_text": "How do I restart the service?",
            "thread_id": "local-qa-test",
        }
    )

    assert result["retrieved_chunks"][0]["chunk_id"] == "local-1"
    assert result["citations"] == ["local-runbook:local-1"]


def test_normalize_pg_conn_string():
    assert (
        normalize_pg_conn_string("postgresql+psycopg://u:p@localhost:5432/opspilot")
        == "postgresql://u:p@localhost:5432/opspilot"
    )
    assert (
        normalize_pg_conn_string(
            "postgresql+asyncpg://u:p@ep-test.neon.tech:5432/opspilot"
            "?sslmode=require&channel_binding=require&application_name=ops"
        )
        == "postgresql://u:p@ep-test.neon.tech:5432/opspilot?sslmode=require&application_name=ops"
    )
    assert (
        normalize_pg_conn_string("postgres+psycopg://u:p@host:5432/db?channel_binding=require")
        == "postgres://u:p@host:5432/db"
    )
    assert (
        normalize_pg_conn_string("postgres+asyncpg://u:p@host:5432/db?sslmode=verify-full")
        == "postgres://u:p@host:5432/db?sslmode=verify-full"
    )
    assert normalize_pg_conn_string("") == ""


async def test_init_checkpointer_tables_and_close_checkpointer(monkeypatch):
    await close_checkpointer()
    for var in ("VERCEL", "VERCEL_ENV", "SERVERLESS"):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setattr(
        graph_mod,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            database_url_sync="postgresql+psycopg://u:p@db.local:5432/opspilot?sslmode=require&channel_binding=require",
        ),
    )

    events: list[tuple[str, Any]] = []

    class _FakePool:
        def __init__(self, conninfo, **kwargs):
            events.append(("pool_init", (conninfo, kwargs)))
            self.opened = False
            self.closed = False

        async def open(self):
            self.opened = True
            events.append(("pool_open", True))

        async def close(self):
            self.closed = True
            events.append(("pool_close", True))

    class _FakeSaver:
        def __init__(self, conn=None):
            self.conn = conn
            events.append(("saver_init", conn))

        async def setup(self):
            events.append(("saver_setup", True))

    monkeypatch.setattr(graph_mod, "AsyncConnectionPool", _FakePool)
    monkeypatch.setattr(graph_mod, "AsyncPostgresSaver", _FakeSaver)

    ok = await init_checkpointer_tables()
    assert ok is True
    assert graph_mod._lifespan_pool is not None
    assert graph_mod._lifespan_checkpointer is not None
    assert events[0] == (
        "pool_init",
        (
            "postgresql://u:p@db.local:5432/opspilot?sslmode=require",
            {
                "open": False,
                "max_size": 5,
                "timeout": graph_mod._CHECKPOINTER_INIT_TIMEOUT,
                "kwargs": {
                    "autocommit": True,
                    "prepare_threshold": 0,
                    "row_factory": dict_row,
                    "connect_timeout": 3,
                },
            },
        ),
    )
    assert ("pool_open", True) in events
    assert ("saver_setup", True) in events

    pool_ref = graph_mod._lifespan_pool
    await close_checkpointer()
    assert pool_ref.closed is True
    assert graph_mod._lifespan_pool is None
    assert graph_mod._lifespan_checkpointer is None

    # Serverless mode uses short-lived from_conn_string and holds no lifespan pool
    monkeypatch.setenv("VERCEL", "1")
    serverless_events: list[str] = []

    class _ServerlessSaver:
        @classmethod
        @asynccontextmanager
        async def from_conn_string(cls, conn_str: str):
            serverless_events.append(f"enter:{conn_str}")
            yield cls()
            serverless_events.append("exit")

        async def setup(self):
            serverless_events.append("setup")

    monkeypatch.setattr(graph_mod, "AsyncPostgresSaver", _ServerlessSaver)
    ok_sv = await init_checkpointer_tables()
    assert ok_sv is True
    assert graph_mod._lifespan_pool is None
    assert graph_mod._lifespan_checkpointer is None
    assert serverless_events == [
        "enter:postgresql://u:p@db.local:5432/opspilot?sslmode=require",
        "setup",
        "exit",
    ]

    # Connection/setup failure degrades gracefully and closes partially opened pool
    monkeypatch.delenv("VERCEL", raising=False)
    failed_pool_closed = {"closed": False}

    class _PartialFailPool:
        def __init__(self, conninfo, **kwargs):
            pass

        async def open(self):
            pass

        async def close(self):
            failed_pool_closed["closed"] = True

    class _FailingSetupSaver:
        def __init__(self, conn=None):
            pass

        async def setup(self):
            raise ConnectionError("postgres unreachable")

    monkeypatch.setattr(graph_mod, "AsyncConnectionPool", _PartialFailPool)
    monkeypatch.setattr(graph_mod, "AsyncPostgresSaver", _FailingSetupSaver)

    ok_fail = await init_checkpointer_tables()
    assert ok_fail is False
    assert failed_pool_closed["closed"] is True
    assert graph_mod._lifespan_pool is None
    assert graph_mod._lifespan_checkpointer is None


async def test_init_checkpointer_tables_closes_pool_on_cancelled_error(monkeypatch):
    await close_checkpointer()
    for var in ("VERCEL", "VERCEL_ENV", "SERVERLESS"):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setattr(
        graph_mod,
        "get_settings",
        lambda: Settings(_env_file=None, database_url_sync="postgresql://u:p@db.local:5432/opspilot"),
    )

    state = {"opened_event": asyncio.Event(), "closed": False}

    class _SlowOpenPool:
        def __init__(self, conninfo, **kwargs):
            pass

        async def open(self, wait: bool = False, timeout: float = 30.0):
            state["opened_event"].set()
            await asyncio.sleep(10)

        async def close(self):
            state["closed"] = True

    monkeypatch.setattr(graph_mod, "AsyncConnectionPool", _SlowOpenPool)

    task = asyncio.create_task(init_checkpointer_tables())
    await state["opened_event"].wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert state["closed"] is True
    assert graph_mod._lifespan_pool is None
    assert graph_mod._lifespan_checkpointer is None


async def test_init_checkpointer_tables_fails_fast_when_unreachable(monkeypatch):
    await close_checkpointer()
    for var in ("VERCEL", "VERCEL_ENV", "SERVERLESS"):
        monkeypatch.delenv(var, raising=False)

    assert graph_mod._CHECKPOINTER_INIT_TIMEOUT <= 5.0

    monkeypatch.setattr(
        graph_mod,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            database_url_sync="postgresql://u:p@127.0.0.1:59999/opspilot?connect_timeout=1",
        ),
    )

    # 1. Real AsyncConnectionPool with bounded timeout fails fast (never stalls 30s)
    monkeypatch.setattr(graph_mod, "_CHECKPOINTER_INIT_TIMEOUT", 0.3)
    t0 = time.monotonic()
    ok_real = await init_checkpointer_tables()
    elapsed = time.monotonic() - t0
    assert ok_real is False
    assert elapsed < 3.0
    assert graph_mod._lifespan_pool is None
    assert graph_mod._lifespan_checkpointer is None

    # 2. Hanging setup() is bounded by _CHECKPOINTER_INIT_TIMEOUT and closes pool
    state = {"open_kwargs": None, "closed": False}

    class _HangingSetupPool:
        def __init__(self, conninfo, **kwargs):
            state["pool_timeout"] = kwargs.get("timeout")

        async def open(self, wait: bool = False, timeout: float = 30.0):
            state["open_kwargs"] = {"wait": wait, "timeout": timeout}

        async def close(self):
            state["closed"] = True

    class _HangingSaver:
        def __init__(self, conn=None):
            pass

        async def setup(self):
            await asyncio.sleep(30)

    monkeypatch.setattr(graph_mod, "_CHECKPOINTER_INIT_TIMEOUT", 0.15)
    monkeypatch.setattr(graph_mod, "AsyncConnectionPool", _HangingSetupPool)
    monkeypatch.setattr(graph_mod, "AsyncPostgresSaver", _HangingSaver)

    t1 = time.monotonic()
    ok_hang = await init_checkpointer_tables()
    elapsed_hang = time.monotonic() - t1

    assert ok_hang is False
    assert elapsed_hang < 1.5
    assert state["pool_timeout"] == 0.15
    assert state["open_kwargs"] == {"wait": True, "timeout": 0.15}
    assert state["closed"] is True
    assert graph_mod._lifespan_pool is None
    assert graph_mod._lifespan_checkpointer is None


async def test_build_opspilot_graph_requires_active_checkpointer_when_none(monkeypatch):
    await close_checkpointer()

    def _forbid_pool(*args, **kwargs):
        raise AssertionError("build_opspilot_graph must never create an unopened AsyncConnectionPool")

    monkeypatch.setattr(graph_mod, "AsyncConnectionPool", _forbid_pool)

    with pytest.raises(RuntimeError, match="No active Postgres checkpointer"):
        build_opspilot_graph()

    # When lifespan checkpointer is active, build_opspilot_graph() uses it
    monkeypatch.setattr(graph_mod, "_lifespan_checkpointer", MemorySaver())
    try:
        compiled = build_opspilot_graph()
        assert compiled is not None
    finally:
        monkeypatch.setattr(graph_mod, "_lifespan_checkpointer", None)


class _PersistentAsyncPostgresSaver(AsyncPostgresSaver):
    """AsyncPostgresSaver subclass backed by a shared MemorySaver store for offline restart tests."""

    def __init__(self, store: MemorySaver):
        super().__init__(conn=object())  # type: ignore[arg-type]
        self._store = store

    async def aget_tuple(self, config):
        return await self._store.aget_tuple(config)

    async def alist(self, config, *, filter=None, before=None, limit=None):
        async for item in self._store.alist(config, filter=filter, before=before, limit=limit):
            yield item

    async def aput(self, config, checkpoint, metadata, new_versions):
        return await self._store.aput(config, checkpoint, metadata, new_versions)

    async def aput_writes(self, config, writes, task_id, task_path=""):
        return await self._store.aput_writes(config, writes, task_id, task_path=task_path)

    def get_next_version(self, current, channel):
        return self._store.get_next_version(current, channel)


async def test_run_opspilot_event_uses_async_postgres_saver_and_survives_restart(monkeypatch):
    await close_checkpointer()
    shared_store = MemorySaver()
    seen_checkpointers: list[Any] = []
    from_conn_calls = {"count": 0}

    @asynccontextmanager
    async def _fake_from_conn_string(_conn_str: str):
        from_conn_calls["count"] += 1
        yield _PersistentAsyncPostgresSaver(shared_store)

    monkeypatch.setattr(AsyncPostgresSaver, "from_conn_string", _fake_from_conn_string)

    orig_build = graph_mod.build_opspilot_graph

    def _spy_build(checkpointer=None):
        seen_checkpointers.append(checkpointer)
        return orig_build(checkpointer=checkpointer)

    monkeypatch.setattr(graph_mod, "build_opspilot_graph", _spy_build)

    db_queries: list[tuple[str, dict[str, Any] | None]] = []

    class _FakeSession:
        async def execute(self, stmt, params=None):
            db_queries.append((str(stmt), params))
            return None

        async def commit(self):
            return None

    class _FakeFactory:
        def __call__(self):
            @asynccontextmanager
            async def _ctx():
                yield _FakeSession()

            return _ctx()

    monkeypatch.setattr(graph_mod, "get_session_factory", lambda: _FakeFactory())

    thread_id = "thread-pg-restart-1"
    out = await run_opspilot_event(
        {
            "thread_id": thread_id,
            "tenant_id": "acme",
            "source": "webhook",
            "sanitized_text": "Production outage: checkout returning 500, open ticket.",
        }
    )

    assert from_conn_calls["count"] == 1
    assert len(seen_checkpointers) == 1
    assert isinstance(seen_checkpointers[0], AsyncPostgresSaver)
    assert not isinstance(seen_checkpointers[0], MemorySaver)
    assert out["hitl_pending"] is True
    assert out["route"] == "triage"
    assert any("INSERT INTO hitl_approvals" in sql for sql, _ in db_queries)

    # Simulate process restart: construct a fresh AsyncPostgresSaver against the same store
    restarted_saver = _PersistentAsyncPostgresSaver(shared_store)
    restarted_graph = orig_build(checkpointer=restarted_saver)
    config = {"configurable": {"thread_id": thread_id}}

    snap = await restarted_graph.aget_state(config)
    assert snap.next == ("hitl_interrupt",)

    resumed = await restarted_graph.ainvoke(Command(resume={"approved": True}), config=config)
    assert resumed["execution_result"]["executed"] is True

    # When _lifespan_checkpointer is active, run_opspilot_event reuses it directly
    lifespan_saver = _PersistentAsyncPostgresSaver(shared_store)
    monkeypatch.setattr(graph_mod, "_lifespan_checkpointer", lifespan_saver)
    try:
        out_reused = await run_opspilot_event(
            {
                "thread_id": "thread-pg-lifespan-reuse",
                "tenant_id": "acme",
                "source": "webhook",
                "sanitized_text": "Outage alert: payment latency spike.",
            }
        )
        assert out_reused["hitl_pending"] is True
        assert from_conn_calls["count"] == 1
        assert seen_checkpointers[-1] is lifespan_saver
    finally:
        monkeypatch.setattr(graph_mod, "_lifespan_checkpointer", None)


def test_api_lifespan_initializes_and_closes_checkpointer(monkeypatch):
    lifecycle_calls: list[str] = []

    async def _fake_init():
        lifecycle_calls.append("init")
        return True

    async def _fake_close():
        lifecycle_calls.append("close")

    async def _fake_dispose():
        lifecycle_calls.append("dispose")

    monkeypatch.setenv("RUN_INLINE_WORKER", "false")
    monkeypatch.setattr(api_main, "init_checkpointer_tables", _fake_init)
    monkeypatch.setattr(api_main, "close_checkpointer", _fake_close)
    monkeypatch.setattr(api_main, "dispose_engine", _fake_dispose)

    with TestClient(api_main.app):
        assert lifecycle_calls == ["init"]

    assert lifecycle_calls == ["init", "close", "dispose"]


def test_extract_contact_enrichment_corporate_and_generic():
    corp_text = (
        "Subject: Checkout 500\n"
        "From: Jane Doe <jane.doe@acme-cloud.io>\n\n"
        "Severity: P1\n"
        "API is returning 500s.\n\n"
        "Title: VP of Engineering\n"
        "Company: Acme Cloud\n"
        "Phone: +1 (415) 555-0199\n"
    )
    corp = graph_mod.extract_contact_enrichment(corp_text)
    assert corp["customer_email"] == "jane.doe@acme-cloud.io"
    assert corp["company"] == "Acme Cloud"
    assert corp["company_domain"] == "acme-cloud.io"
    assert corp["jobtitle"] == "VP of Engineering"
    assert corp["phone"] == "+1 (415) 555-0199"
    assert corp["lifecyclestage"] == "customer"
    assert corp["incident_severity"] == "critical"

    generic_text = (
        "Subject: Login issue\n"
        "From: bob.smith@gmail.com\n\n"
        "Cannot log in.\n"
    )
    generic = graph_mod.extract_contact_enrichment(generic_text)
    assert generic["customer_email"] == "bob.smith@gmail.com"
    assert generic["company"] == "OpsPilot Demo Corp"
    assert generic["company_domain"] == "opspilot-demo-corp.example.com"
    assert "phone" not in generic
    assert generic["lifecyclestage"] == "customer"
    assert generic["incident_severity"] == "high"


async def test_qa_mcp_falls_back_to_default_tenant_when_primary_empty(monkeypatch):
    monkeypatch.setattr(
        graph_mod,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            mcp_server_url="http://opspilot-mcp.local:8001/mcp",
            mcp_auth_token="qa-token",
        ),
    )
    calls: list[dict[str, Any]] = []

    class _FakeHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    @asynccontextmanager
    async def _streamable_http_client(_url, *, http_client):
        yield object(), object()

    class _FakeClientSession:
        def __init__(self, _read_stream, _write_stream):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def initialize(self):
            pass

        async def call_tool(self, name, arguments):
            calls.append({"name": name, "arguments": arguments})
            tenant = arguments["params"]["tenant_id"]
            if tenant == "default" and "escalation" in arguments["params"]["query"]:
                return SimpleNamespace(
                    structuredContent={
                        "results": [
                            {
                                "chunk_id": "default-chunk-1",
                                "doc_key": "default-runbook",
                                "title": "Default Runbook",
                                "content": "Follow the default escalation SOP.",
                                "rrf_score": 0.85,
                            }
                        ]
                    },
                    content=[],
                )
            return SimpleNamespace(structuredContent={"results": []}, content=[])

    monkeypatch.setattr(graph_mod, "create_mcp_http_client", lambda **_kw: _FakeHttpClient())
    monkeypatch.setattr(graph_mod, "streamable_http_client", _streamable_http_client)
    monkeypatch.setattr(graph_mod, "ClientSession", _FakeClientSession)
    monkeypatch.setattr(
        graph_mod,
        "generate_with_fallback",
        lambda **_kwargs: SimpleNamespace(text="Follow the default SOP [default-runbook:default-chunk-1]."),
    )
    monkeypatch.setattr(graph_mod, "record_langfuse_generation", lambda **_kwargs: None)

    result = await graph_mod.qa_node(
        {
            "tenant_id": "T0C1L21R0CU",
            "sanitized_text": "How do I follow the escalation SOP?",
            "thread_id": "mcp-default-fallback",
        }
    )

    assert len(calls) == 2
    assert calls[0]["arguments"]["params"]["tenant_id"] == "T0C1L21R0CU"
    assert calls[1]["arguments"]["params"]["tenant_id"] == "default"
    assert result["retrieved_chunks"][0]["chunk_id"] == "default-chunk-1"
    assert result["citations"] == ["default-runbook:default-chunk-1"]

    # When primary tenant is already "default" and empty, do not issue a duplicate call
    calls.clear()
    empty_res = await graph_mod.qa_node(
        {
            "tenant_id": "default",
            "sanitized_text": "What is the unknown secret?",
            "thread_id": "mcp-default-no-dup",
        }
    )
    assert len(calls) == 1
    assert empty_res["route"] == "escalate"


async def test_content_workflow_prepares_hitl_and_resumes_on_approval(monkeypatch):
    monkeypatch.setattr(
        graph_mod,
        "generate_with_fallback",
        lambda **_kwargs: SimpleNamespace(
            text="## OpsPilot Weekly Reliability Brief\nAll services maintained 99.99% uptime."
        ),
    )

    graph = build_opspilot_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "test-content-hitl-1"}}

    await graph.ainvoke(
        {
            "thread_id": "test-content-hitl-1",
            "tenant_id": "acme",
            "source": "slack",
            "sanitized_text": "Draft a weekly ops reliability brief for stakeholders",
            "metadata": {"channel": "#ops-announcements"},
        },
        config=config,
    )

    snap = graph.get_state(config)
    assert snap.next == ("hitl_interrupt",)
    proposed = snap.values["proposed_action"]
    assert proposed["tool_name"] == "draft_cms_post"
    assert proposed["arguments"]["title"] == "Draft a weekly ops reliability brief for stakeholders"
    assert "99.99% uptime" in proposed["arguments"]["markdown_body"]
    assert proposed["arguments"]["channel"] == "#ops-announcements"
    assert proposed["arguments"]["tenant_id"] == "acme"

    resumed = await graph.ainvoke(Command(resume={"approved": True}), config=config)
    assert resumed["hitl_approved"] is True
    assert resumed["execution_result"]["executed"] is True
    assert resumed["execution_result"]["action"]["tool_name"] == "draft_cms_post"


async def test_qa_node_end_to_end_with_real_streamable_http_mcp_app(monkeypatch):
    import httpx

    import packages.core.db as core_db
    import packages.rag.retriever as rag_retriever
    from services.mcp_server import server as mcp_server

    test_settings = Settings(
        _env_file=None,
        mcp_server_url="http://opspilot-mcp.local:8001/mcp",
        mcp_auth_token="real-mcp-test-token",
    )
    monkeypatch.setattr(graph_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(mcp_server, "get_settings", lambda: test_settings)

    async def _noop_dispose():
        return None

    monkeypatch.setattr(mcp_server, "dispose_engine", _noop_dispose)

    @asynccontextmanager
    async def _fake_db_session():
        yield object()

    class _FakeFactory:
        def __call__(self):
            return _fake_db_session()

    searched_tenants: list[str] = []

    async def _fake_hybrid_search(_db, *, query, tenant_id, role_scopes=None, top_k=5):
        searched_tenants.append(tenant_id)
        if tenant_id == "default":
            return [
                rag_retriever.RetrievedChunk(
                    chunk_id="real-chunk-1",
                    document_id="doc-1",
                    doc_key="ops-handbook",
                    title="Ops Handbook",
                    content="Check ECS logs and MCP bearer auth.",
                    rrf_score=0.92,
                    metadata={},
                )
            ]
        return []

    monkeypatch.setattr(core_db, "get_session_factory", lambda: _FakeFactory())
    monkeypatch.setattr(rag_retriever, "hybrid_search", _fake_hybrid_search)
    monkeypatch.setattr(
        graph_mod,
        "generate_with_fallback",
        lambda **_kwargs: SimpleNamespace(text="Check ECS logs [ops-handbook:real-chunk-1]."),
    )
    monkeypatch.setattr(graph_mod, "record_langfuse_generation", lambda **_kwargs: None)

    mcp_app = mcp_server.create_http_app()

    def _asgi_http_client(*, headers=None, **_kwargs):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=mcp_app),
            headers=headers or {},
        )

    monkeypatch.setattr(graph_mod, "create_mcp_http_client", _asgi_http_client)

    async with mcp_app.router.lifespan_context(mcp_app):
        result = await graph_mod.qa_node(
            {
                "tenant_id": "T0C1L21R0CU",
                "sanitized_text": "How do I debug MCP auth?",
                "thread_id": "real-streamable-http-test",
            }
        )

    assert searched_tenants == ["T0C1L21R0CU", "default"]
    assert result["retrieved_chunks"][0]["chunk_id"] == "real-chunk-1"
    assert result["citations"] == ["ops-handbook:real-chunk-1"]
    assert result["answer"] == "Check ECS logs [ops-handbook:real-chunk-1]."
