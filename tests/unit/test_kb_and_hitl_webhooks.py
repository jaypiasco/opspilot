import hashlib
import hmac
import json
import uuid
from typing import Any

import httpx
import pytest

from packages.core import db as core_db
from packages.core.config import Settings
from packages.rag.ingestor import IngestResult
from services.api.app import main as api_main
from services.api.app.routers import admin as admin_router_mod
from services.api.app.routers import kb as kb_router_mod
from services.api.app.security import auth as auth_mod

_PAYLOAD = {
    "tenant_id": "acme",
    "doc_key": "runbook-redis-failover",
    "title": "Redis Sentinel Failover",
    "content": "Run SENTINEL FAILOVER mymaster when replica lag exceeds threshold.",
    "doc_type": "runbook",
    "role_scope": ["sre"],
    "source_uri": "gdrive://file-123",
}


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
        self._handler = handler

    async def execute(self, stmt, params=None):
        sql_text = str(stmt)
        self.executed.append((sql_text, params))
        if self._handler is not None:
            return self._handler(sql_text, params)
        return _FakeResult()

    async def commit(self):
        self.commits += 1


@pytest.fixture
def fake_db_override():
    state: dict[str, Any] = {"session": _FakeAsyncSession()}

    async def _override_get_db():
        yield state["session"]

    api_main.app.dependency_overrides[core_db.get_db] = _override_get_db
    try:
        yield state
    finally:
        api_main.app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 1. Config & _resolve_kb_shared_secrets
# ---------------------------------------------------------------------------


def test_settings_preserves_existing_and_adds_optional_fields(monkeypatch):
    monkeypatch.delenv("OPSPILOT_API_SECRET", raising=False)
    monkeypatch.delenv("OPSPILOT_SECRET", raising=False)
    s = Settings(
        _env_file=None,
        opspilot_secret="kb-override-secret",
    )
    assert s.opspilot_api_secret == ""
    assert s.opspilot_secret == "kb-override-secret"


def test_resolve_kb_shared_secrets_precedence_and_serverless(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.delenv("SERVERLESS", raising=False)
    monkeypatch.delenv("OPSPILOT_API_SECRET", raising=False)
    monkeypatch.delenv("OPSPILOT_SECRET", raising=False)

    # No implicit development credential is available by default.
    s_dev = Settings(_env_file=None)
    assert kb_router_mod._resolve_kb_shared_secrets(s_dev) == []

    # OPSPILOT_SECRET overrides dev default
    s_override = Settings(_env_file=None, opspilot_secret="prod-kb-secret")
    assert kb_router_mod._resolve_kb_shared_secrets(s_override) == ["prod-kb-secret"]

    # OPSPILOT_SECRET + custom OPSPILOT_API_SECRET -> both accepted
    s_both = Settings(
        _env_file=None,
        opspilot_secret="prod-kb-secret",
        opspilot_api_secret="custom-api-secret",
    )
    assert kb_router_mod._resolve_kb_shared_secrets(s_both) == [
        "prod-kb-secret",
        "custom-api-secret",
    ]

    # Serverless remains unauthenticated when no explicit secret is configured.
    monkeypatch.setenv("VERCEL", "1")
    assert kb_router_mod._resolve_kb_shared_secrets(s_dev) == []
    assert kb_router_mod._resolve_kb_shared_secrets(s_override) == ["prod-kb-secret"]


# ---------------------------------------------------------------------------
# 2. /kb/ingest dual auth
# ---------------------------------------------------------------------------


async def test_kb_ingest_accepts_opspilot_secret_and_rejects_dev_default(
    monkeypatch, fake_db_override
):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(
        kb_router_mod,
        "get_settings",
        lambda: Settings(_env_file=None, opspilot_secret="n8n-drive-secret"),
    )

    captured: dict[str, Any] = {}

    async def _fake_ingest_document(db, **kwargs):
        captured["kwargs"] = kwargs
        return IngestResult(
            document_id="doc-uuid-1",
            doc_key=kwargs["doc_key"],
            version=1,
            chunks_created=2,
        )

    monkeypatch.setattr(kb_router_mod, "ingest_document", _fake_ingest_document)

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        ok_resp = await client.post(
            "/kb/ingest",
            headers={"X-OpsPilot-Secret": "n8n-drive-secret"},
            json=_PAYLOAD,
        )
        default_resp = await client.post(
            "/kb/ingest",
            headers={"X-OpsPilot-Secret": "opspilot-dev-hmac-secret"},
            json=_PAYLOAD,
        )

    assert ok_resp.status_code == 200
    assert ok_resp.json()["document_id"] == "doc-uuid-1"
    assert captured["kwargs"]["doc_key"] == "runbook-redis-failover"

    assert default_resp.status_code == 401
    assert default_resp.json()["detail"] == "Invalid X-OpsPilot-Secret"


async def test_kb_ingest_accepts_opspilot_api_secret_and_rejects_serverless_default(
    monkeypatch, fake_db_override
):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(
        kb_router_mod,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            opspilot_api_secret="custom-shared-secret",
            opspilot_secret="",
        ),
    )

    async def _fake_ingest_document(db, **kwargs):
        return IngestResult(
            document_id="doc-uuid-2",
            doc_key=kwargs["doc_key"],
            version=1,
            chunks_created=1,
        )

    monkeypatch.setattr(kb_router_mod, "ingest_document", _fake_ingest_document)

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        ok_resp = await client.post(
            "/kb/ingest",
            headers={"X-OpsPilot-Secret": "custom-shared-secret"},
            json=_PAYLOAD,
        )
        assert ok_resp.status_code == 200

        # Serverless with only default dev secret must return 401
        monkeypatch.setenv("VERCEL", "1")
        monkeypatch.setattr(
            kb_router_mod,
            "get_settings",
            lambda: Settings(
                _env_file=None,
                opspilot_api_secret="opspilot-dev-hmac-secret",
                opspilot_secret="",
            ),
        )
        blocked_resp = await client.post(
            "/kb/ingest",
            headers={"X-OpsPilot-Secret": "opspilot-dev-hmac-secret"},
            json=_PAYLOAD,
        )
        assert blocked_resp.status_code == 401
        assert blocked_resp.json()["detail"] == "Invalid X-OpsPilot-Secret"


async def test_kb_ingest_invalid_secret_does_not_fall_through_to_bearer(
    monkeypatch, fake_db_override
):
    test_settings = Settings(
        _env_file=None,
        opspilot_secret="real-secret",
        enable_local_operator_auth=True,
        control_plane_jwt_secret="jwt-test-secret-0123456789abcdef0123456789",
    )
    monkeypatch.setattr(kb_router_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(auth_mod, "get_settings", lambda: test_settings)

    op_jwt = auth_mod.create_operator_token("ops-user")

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/kb/ingest",
            headers={
                "X-OpsPilot-Secret": "wrong-secret",
                "Authorization": f"Bearer {op_jwt}",
            },
            json=_PAYLOAD,
        )

    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid X-OpsPilot-Secret"


async def test_kb_ingest_accepts_operator_jwt_and_rejects_missing_auth(
    monkeypatch, fake_db_override
):
    test_settings = Settings(
        _env_file=None,
        opspilot_secret="real-secret",
        enable_local_operator_auth=True,
        control_plane_jwt_secret="jwt-test-secret-0123456789abcdef0123456789",
    )
    monkeypatch.setattr(kb_router_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(auth_mod, "get_settings", lambda: test_settings)

    async def _fake_ingest_document(db, **kwargs):
        return IngestResult(
            document_id="doc-uuid-jwt",
            doc_key=kwargs["doc_key"],
            version=2,
            chunks_created=3,
        )

    monkeypatch.setattr(kb_router_mod, "ingest_document", _fake_ingest_document)
    op_jwt = auth_mod.create_operator_token("alice@opspilot.dev")

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        unauth_resp = await client.post("/kb/ingest", json=_PAYLOAD)
        jwt_resp = await client.post(
            "/kb/ingest",
            headers={"Authorization": f"Bearer {op_jwt}"},
            json=_PAYLOAD,
        )

    assert unauth_resp.status_code == 401
    assert unauth_resp.json()["detail"] == "Missing operator JWT or X-OpsPilot-Secret"

    assert jwt_resp.status_code == 200
    assert jwt_resp.json()["document_id"] == "doc-uuid-jwt"
    assert jwt_resp.json()["version"] == 2


# ---------------------------------------------------------------------------
# 3. admin.py decide_hitl webhook dispatch (draft_cms_post & create_issue_ticket)
# ---------------------------------------------------------------------------


def _make_hitl_session(
    *,
    approval_id: str,
    thread_id: str,
    tool_name: str,
    original_payload: dict[str, Any],
    edited_payload: dict[str, Any] | None = None,
) -> _FakeAsyncSession:
    def _handler(sql_text: str, _params: dict[str, Any] | None):
        if "UPDATE hitl_approvals" in sql_text:
            return _FakeResult(
                row=_FakeRow(
                    {
                        "id": approval_id,
                        "thread_id": thread_id,
                        "tenant_id": "acme",
                        "tool_name": tool_name,
                        "original_payload": original_payload,
                        "edited_payload": edited_payload,
                    }
                )
            )
        return _FakeResult()

    return _FakeAsyncSession(handler=_handler)


@pytest.mark.parametrize(
    ("tool_name", "expected_path", "payload"),
    [
        (
            "draft_cms_post",
            "/webhook/opspilot-cms-draft",
            {
                "title": "Postmortem: Redis Failover",
                "markdown_body": "## Summary\nFailover completed in 4s.",
                "channel": "#ops-updates",
            },
        ),
        (
            "create_issue_ticket",
            "/webhook/opspilot-ticket-sync",
            {
                "title": "Investigate Sentinel quorum flap",
                "description": "Two sentinel nodes reported transient timeout.",
                "priority": "high",
            },
        ),
    ],
)
async def test_decide_hitl_dispatches_n8n_webhook_for_cms_and_ticket(
    monkeypatch,
    fake_db_override,
    tool_name,
    expected_path,
    payload,
):
    approval_id = str(uuid.uuid4())
    thread_id = "thread-hitl-42"
    fake_session = _make_hitl_session(
        approval_id=approval_id,
        thread_id=thread_id,
        tool_name=tool_name,
        original_payload=payload,
    )
    fake_db_override["session"] = fake_session

    test_settings = Settings(
        _env_file=None,
        opspilot_api_secret="hmac-signing-secret",
        n8n_base_url="https://n8n.internal.example/",
        n8n_webhook_secret="n8n-wh-secret",
        enable_local_operator_auth=True,
        control_plane_jwt_secret="jwt-test-secret-0123456789abcdef0123456789",
    )
    monkeypatch.setattr(admin_router_mod, "get_settings", lambda: test_settings)
    monkeypatch.setattr(auth_mod, "get_settings", lambda: test_settings)

    recorded_requests: list[dict[str, Any]] = []
    real_async_client = httpx.AsyncClient

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(200, json={"accepted": True})

    mock_transport = httpx.MockTransport(_mock_handler)
    monkeypatch.setattr(
        admin_router_mod.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(transport=mock_transport, **kwargs),
    )

    op_jwt = auth_mod.create_operator_token("ops-lead@acme.dev")
    transport = httpx.ASGITransport(app=api_main.app)
    async with real_async_client(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            f"/admin/hitl/{approval_id}/decision",
            headers={"Authorization": f"Bearer {op_jwt}"},
            json={"decision": "approved", "reason": "Verified runbook output"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "approved"
    assert body["approval_id"] == approval_id
    assert body["approved_by"] == "ops-lead@acme.dev"
    assert body["execution_result"] == {
        "status": "dispatched_n8n",
        "http_status": 200,
        "ok": True,
    }

    assert len(recorded_requests) == 1
    req = recorded_requests[0]
    assert req["method"] == "POST"
    assert req["url"] == f"https://n8n.internal.example{expected_path}"
    assert req["headers"].get("x-opspilot-secret") == "n8n-wh-secret"

    idem_key = f"hitl:{thread_id}"
    expected_token = hmac.new(
        b"hmac-signing-secret",
        idem_key.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    assert req["body"]["idempotency_key"] == idem_key
    assert req["body"]["hitl_approval_token"] == expected_token
    assert req["body"]["approved_by"] == "ops-lead@acme.dev"
    for k, v in payload.items():
        assert req["body"][k] == v

    assert fake_session.commits == 1
    sql_statements = [stmt for stmt, _ in fake_session.executed]
    assert any("UPDATE inbound_events" in s for s in sql_statements)
    assert any("INSERT INTO audit_logs" in s for s in sql_statements)


async def test_decide_hitl_draft_cms_post_without_n8n_url_and_http_error(
    monkeypatch, fake_db_override
):
    approval_id = str(uuid.uuid4())
    thread_id = "thread-cms-offline"
    fake_session = _make_hitl_session(
        approval_id=approval_id,
        thread_id=thread_id,
        tool_name="draft_cms_post",
        original_payload={"title": "Weekly Digest", "markdown_body": "All systems green."},
    )
    fake_db_override["session"] = fake_session

    no_n8n_settings = Settings(
        _env_file=None,
        opspilot_api_secret="hmac-signing-secret",
        n8n_base_url="",
        enable_local_operator_auth=True,
        control_plane_jwt_secret="jwt-test-secret-0123456789abcdef0123456789",
    )
    monkeypatch.setattr(admin_router_mod, "get_settings", lambda: no_n8n_settings)
    monkeypatch.setattr(auth_mod, "get_settings", lambda: no_n8n_settings)

    op_jwt = auth_mod.create_operator_token("ops-lead@acme.dev")
    real_async_client = httpx.AsyncClient
    transport = httpx.ASGITransport(app=api_main.app)

    async with real_async_client(transport=transport, base_url="http://testserver") as client:
        offline_resp = await client.post(
            f"/admin/hitl/{approval_id}/decision",
            headers={"Authorization": f"Bearer {op_jwt}"},
            json={"decision": "approved"},
        )

    assert offline_resp.status_code == 200
    assert offline_resp.json()["execution_result"] == {
        "status": "queued_no_n8n_url",
        "idempotency_key": f"hitl:{thread_id}",
    }

    # Now test httpx.HTTPError handling when n8n_base_url is set
    with_n8n_settings = Settings(
        _env_file=None,
        opspilot_api_secret="hmac-signing-secret",
        n8n_base_url="https://n8n.internal.example",
        enable_local_operator_auth=True,
        control_plane_jwt_secret="jwt-test-secret-0123456789abcdef0123456789",
    )
    monkeypatch.setattr(admin_router_mod, "get_settings", lambda: with_n8n_settings)

    def _failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    failing_transport = httpx.MockTransport(_failing_handler)
    monkeypatch.setattr(
        admin_router_mod.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(transport=failing_transport, **kwargs),
    )

    async with real_async_client(transport=transport, base_url="http://testserver") as client:
        err_resp = await client.post(
            f"/admin/hitl/{approval_id}/decision",
            headers={"Authorization": f"Bearer {op_jwt}"},
            json={"decision": "approved"},
        )

    assert err_resp.status_code == 200
    err_exec = err_resp.json()["execution_result"]
    assert err_exec["status"] == "dispatch_error"
    assert "connection refused" in err_exec["error"]


@pytest.mark.asyncio
async def test_get_control_plane_metrics_reads_db_embedding_cache_metrics(
    monkeypatch, fake_db_override
):
    from types import SimpleNamespace

    from packages.rag.embeddings import reset_embedding_cache

    reset_embedding_cache()

    class _FakeResult:
        def __init__(self, rows=None, one=None):
            self._rows = rows or []
            self._one = one

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return self._one

    class _FakeMetricsSession:
        async def execute(self, stmt, params=None):
            sql = str(stmt)
            if "FROM inbound_events" in sql:
                return _FakeResult(rows=[SimpleNamespace(status="completed", cnt=3)])
            if "FROM shadow_eval_runs" in sql:
                return _FakeResult(
                    one=SimpleNamespace(
                        _mapping={
                            "total_runs": 1,
                            "primary_cost_usd": 0.0001,
                            "shadow_cost_usd": 0.0002,
                            "avg_primary_latency_ms": 1184,
                            "avg_shadow_latency_ms": 3842,
                        }
                    )
                )
            if "FROM tenant_budgets" in sql:
                return _FakeResult(rows=[])
            if "FROM embedding_cache_metrics" in sql:
                return _FakeResult(one=SimpleNamespace(hits=3, misses=1))
            return _FakeResult()

    fake_db_override["session"] = _FakeMetricsSession()

    settings = Settings(
        _env_file=None,
        enable_local_operator_auth=True,
        control_plane_jwt_secret="jwt-test-secret-0123456789abcdef0123456789",
    )
    monkeypatch.setattr(admin_router_mod, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_mod, "get_settings", lambda: settings)

    op_jwt = auth_mod.create_operator_token("ops-lead@acme.dev")
    transport = httpx.ASGITransport(app=api_main.app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(
            "/admin/metrics",
            headers={"Authorization": f"Bearer {op_jwt}"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["events_by_status"] == {"completed": 3}
    assert body["cache_summary"] == {
        "hits": 3,
        "misses": 1,
        "total_requests": 4,
        "hit_rate": 0.75,
    }
    assert body["cache_hit_rate"] == 0.75


@pytest.mark.asyncio
async def test_list_kb_documents_returns_active_documents(monkeypatch, fake_db_override):
    from types import SimpleNamespace

    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

    class _FakeDocsSession:
        async def execute(self, stmt, params=None):
            assert "FROM documents d" in str(stmt)
            return _FakeResult(
                [
                    SimpleNamespace(
                        _mapping={
                            "id": "doc-1",
                            "tenant_id": "T0C1L21R0CU",
                            "doc_key": "runbook-redis-latency",
                            "title": "OpsPilot Production Operations Runbook",
                            "doc_type": "runbook",
                            "role_scope": ["default"],
                            "source_uri": "OpsPilot_Production_Operations_Runbook_v3.0.pdf",
                            "version": 1,
                            "created_at": "2026-12-16T00:00:00Z",
                            "chunk_count": 8,
                        }
                    )
                ]
            )

    fake_db_override["session"] = _FakeDocsSession()

    settings = Settings(
        _env_file=None,
        enable_local_operator_auth=True,
        control_plane_jwt_secret="jwt-test-secret-0123456789abcdef0123456789",
    )
    monkeypatch.setattr(auth_mod, "get_settings", lambda: settings)

    op_jwt = auth_mod.create_operator_token("ops-lead@acme.dev")
    transport = httpx.ASGITransport(app=api_main.app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.get(
            "/kb/documents",
            headers={"Authorization": f"Bearer {op_jwt}"},
        )

    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["doc_key"] == "runbook-redis-latency"
    assert items[0]["chunk_count"] == 8
