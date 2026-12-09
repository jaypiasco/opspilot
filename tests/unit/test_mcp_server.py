import json
import types
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from packages.core import db as core_db
from packages.core.config import Settings
from packages.rag import embeddings as embeddings_mod
from packages.rag import retriever as rag_retriever
from packages.rag.retriever import RetrievedChunk
from services.api.app import main as api_main
from services.api.app.security import auth as auth_mod
from services.mcp_server import server as mcp_server
from services.mcp_server.rbac import ScopeCheckError
from services.mcp_server.server import (
    CreateTicketInput,
    DraftCmsPostInput,
    QueryMetricsInput,
    SearchRunbooksInput,
    create_issue_ticket,
    draft_cms_post,
    query_metrics_sql,
    search_runbooks,
    sign_hitl_token,
)


def test_mcp_rbac_and_sql_allowlist():
    res = query_metrics_sql(QueryMetricsInput(table="inbound_events", limit=10, caller_role="agent_reader"))
    assert "SELECT * FROM inbound_events" in res["sql"]

    with pytest.raises(ValueError):
        query_metrics_sql(QueryMetricsInput(table="audit_logs; DROP TABLE users;", caller_role="agent_reader"))

    with pytest.raises(ScopeCheckError):
        query_metrics_sql(QueryMetricsInput(table="inbound_events", caller_role="unknown_role"))


async def test_mcp_hitl_token_enforcement(monkeypatch):
    settings = Settings(
        _env_file=None,
        n8n_base_url="",
        opspilot_api_secret="mcp-test-hmac-secret",
    )
    monkeypatch.setattr(mcp_server, "get_settings", lambda: settings)
    idem = "tickets:evt-123"
    with pytest.raises(PermissionError):
        await create_issue_ticket(
            CreateTicketInput(
                project="OPS",
                summary="Checkout 500 error",
                description="Details",
                idempotency_key=idem,
                hitl_approval_token="forged-token",
            )
        )

    valid_tok = sign_hitl_token(idem)
    ok = await create_issue_ticket(
        CreateTicketInput(
            project="OPS",
            summary="Checkout 500 error",
            description="Details",
            idempotency_key=idem,
            hitl_approval_token=valid_tok,
        )
    )
    assert ok["status"] == "queued_jira_or_mock"


async def test_draft_cms_post_rbac_hitl_and_webhook_dispatch(monkeypatch):
    idem = "cms:evt-456"
    offline_settings = Settings(_env_file=None, n8n_base_url="", opspilot_api_secret="cms-secret")
    monkeypatch.setattr(mcp_server, "get_settings", lambda: offline_settings)

    # Scope enforcement
    with pytest.raises(ScopeCheckError):
        await draft_cms_post(
            DraftCmsPostInput(
                title="Outage Postmortem",
                markdown_body="## Root cause\nResolved.",
                idempotency_key=idem,
                hitl_approval_token="unused",
                caller_role="agent_reader",
            )
        )

    # Invalid HITL token rejected
    with pytest.raises(PermissionError):
        await draft_cms_post(
            DraftCmsPostInput(
                title="Outage Postmortem",
                markdown_body="## Root cause\nResolved.",
                idempotency_key=idem,
                hitl_approval_token="forged-token",
            )
        )

    valid_tok = sign_hitl_token(idem)

    # Offline / mock mode when n8n_base_url is empty
    offline_res = await draft_cms_post(
        DraftCmsPostInput(
            title="Outage Postmortem",
            markdown_body="## Root cause\nResolved.",
            channel="#ops",
            idempotency_key=idem,
            hitl_approval_token=valid_tok,
        )
    )
    assert offline_res == {
        "status": "queued_cms_or_mock",
        "idempotency_key": idem,
        "title": "Outage Postmortem",
        "channel": "#ops",
    }

    # Live n8n dispatch with X-OpsPilot-Secret and hitl_approval_token excluded
    live_settings = Settings(
        _env_file=None,
        n8n_base_url="https://n8n.example.com/",
        n8n_webhook_secret="n8n-secret-xyz",
        opspilot_api_secret="cms-secret",
    )
    monkeypatch.setattr(mcp_server, "get_settings", lambda: live_settings)

    captured: list[dict[str, Any]] = []
    real_async_client = httpx.AsyncClient

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(202, json={"queued": True})

    ok_transport = httpx.MockTransport(_ok_handler)
    monkeypatch.setattr(
        mcp_server.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(transport=ok_transport, **kwargs),
    )

    live_res = await draft_cms_post(
        DraftCmsPostInput(
            title="Outage Postmortem",
            markdown_body="## Root cause\nResolved.",
            channel="#ops",
            idempotency_key=idem,
            hitl_approval_token=valid_tok,
        )
    )
    assert live_res == {
        "status": "dispatched_n8n",
        "http_status": 202,
        "ok": True,
        "idempotency_key": idem,
        "title": "Outage Postmortem",
        "channel": "#ops",
    }
    assert len(captured) == 1
    assert captured[0]["url"] == "https://n8n.example.com/webhook/opspilot-cms-draft"
    assert captured[0]["headers"].get("x-opspilot-secret") == "n8n-secret-xyz"
    assert "hitl_approval_token" not in captured[0]["body"]
    assert captured[0]["body"]["title"] == "Outage Postmortem"

    # HTTPError handling
    def _fail_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("n8n unreachable", request=request)

    fail_transport = httpx.MockTransport(_fail_handler)
    monkeypatch.setattr(
        mcp_server.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(transport=fail_transport, **kwargs),
    )

    err_res = await draft_cms_post(
        DraftCmsPostInput(
            title="Outage Postmortem",
            markdown_body="## Root cause\nResolved.",
            channel="#ops",
            idempotency_key=idem,
            hitl_approval_token=valid_tok,
        )
    )
    assert err_res["status"] == "dispatch_error"
    assert "n8n unreachable" in err_res["error"]


async def test_search_runbooks_wires_hybrid_search_and_rbac(monkeypatch):
    with pytest.raises(ScopeCheckError):
        await search_runbooks(
            SearchRunbooksInput(query="redis failover", caller_role="unknown_role")
        )

    fake_session = object()
    factory_calls = {"opened": 0, "closed": 0}

    class _FakeFactory:
        def __call__(self):
            @asynccontextmanager
            async def _ctx():
                factory_calls["opened"] += 1
                try:
                    yield fake_session
                finally:
                    factory_calls["closed"] += 1

            return _ctx()

    captured_kwargs: dict[str, Any] = {}

    async def _fake_hybrid_search(db, **kwargs):
        captured_kwargs["db"] = db
        captured_kwargs.update(kwargs)
        return [
            RetrievedChunk(
                chunk_id="chunk-1",
                document_id="doc-1",
                doc_key="runbook-redis-failover",
                title="Redis Sentinel Failover",
                content="Run SENTINEL FAILOVER mymaster.",
                rrf_score=0.032,
                metadata={"source": "gdrive"},
                rerank_score=0.91,
            )
        ]

    monkeypatch.setattr(core_db, "get_session_factory", lambda: _FakeFactory())
    monkeypatch.setattr(rag_retriever, "hybrid_search", _fake_hybrid_search)

    res = await search_runbooks(
        SearchRunbooksInput(
            query="redis sentinel failover",
            tenant_id="acme",
            top_k=3,
            role_scopes=["sre", "oncall"],
            caller_role="agent_reader",
        )
    )

    assert factory_calls == {"opened": 1, "closed": 1}
    assert captured_kwargs == {
        "db": fake_session,
        "query": "redis sentinel failover",
        "tenant_id": "acme",
        "role_scopes": ["sre", "oncall"],
        "top_k": 3,
    }
    assert res["status"] == "ok"
    assert res["query"] == "redis sentinel failover"
    assert res["tenant_id"] == "acme"
    assert res["top_k"] == 3
    assert len(res["results"]) == 1
    assert res["results"][0]["doc_key"] == "runbook-redis-failover"
    assert res["results"][0]["rerank_score"] == 0.91


async def test_admin_metrics_exposes_embedding_cache_telemetry(monkeypatch):
    embeddings_mod.reset_embedding_cache()
    local_settings = types.SimpleNamespace(
        gemini_api_key="",
        embedding_model="gemini-embedding-001",
        embedding_dim=8,
    )
    monkeypatch.setattr(embeddings_mod, "get_settings", lambda: local_settings)
    embeddings_mod.embed_texts(["runbook-a", "runbook-b"])
    embeddings_mod.embed_texts(["runbook-a"])

    class _FakeRow:
        def __init__(self, mapping: dict[str, Any]):
            self._mapping = mapping
            for k, v in mapping.items():
                setattr(self, k, v)

    class _FakeResult:
        def __init__(self, row=None, rows=None):
            self._row = row
            self._rows = rows or ([] if row is None else [row])

        def fetchone(self):
            return self._row

        def fetchall(self):
            return self._rows

    class _FakeMetricsDB:
        async def execute(self, stmt, _params=None):
            sql = str(stmt)
            if "FROM inbound_events" in sql:
                return _FakeResult(rows=[_FakeRow({"status": "completed", "cnt": 4})])
            if "FROM shadow_eval_runs" in sql:
                return _FakeResult(
                    row=_FakeRow(
                        {
                            "total_runs": 2,
                            "primary_cost_usd": 0.01,
                            "shadow_cost_usd": 0.02,
                            "avg_primary_latency_ms": 120.0,
                            "avg_shadow_latency_ms": 180.0,
                        }
                    )
                )
            if "FROM tenant_budgets" in sql:
                return _FakeResult(rows=[_FakeRow({"tenant_id": "acme", "daily_usd_cap": 10.0})])
            return _FakeResult()

    async def _override_get_db():
        yield _FakeMetricsDB()

    test_settings = Settings(
        _env_file=None,
        enable_local_operator_auth=True,
        control_plane_jwt_secret="jwt-test-secret-0123456789abcdef0123456789",
    )
    monkeypatch.setattr(auth_mod, "get_settings", lambda: test_settings)

    api_main.app.dependency_overrides[core_db.get_db] = _override_get_db
    try:
        op_jwt = auth_mod.create_operator_token("metrics-viewer@acme.dev")
        transport = httpx.ASGITransport(app=api_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get(
                "/admin/metrics",
                headers={"Authorization": f"Bearer {op_jwt}"},
            )
    finally:
        api_main.app.dependency_overrides.clear()
        embeddings_mod.reset_embedding_cache()

    assert resp.status_code == 200
    body = resp.json()
    assert body["events_by_status"] == {"completed": 4}
    assert body["shadow_summary"]["total_runs"] == 2
    assert len(body["tenant_budgets"]) == 1
    assert body["cache_summary"] == {
        "hits": 1,
        "misses": 2,
        "total_requests": 3,
        "hit_rate": round(1 / 3, 4),
    }
    assert body["cache_hit_rate"] == round(1 / 3, 4)
