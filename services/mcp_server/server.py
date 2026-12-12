import hashlib
import hmac
import os
import re
from dataclasses import asdict
from typing import Any

import httpx

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from packages.core.config import get_settings
from services.mcp_server.rbac import require_scope

mcp = FastMCP("opspilot-tools")

# Strict read-only SQL allowlist for query_metrics_sql
_ALLOWED_METRICS_TABLES = {"inbound_events", "shadow_eval_runs", "tenant_budgets"}
_DANGEROUS_SQL = re.compile(r"(?i)\b(insert|update|delete|drop|alter|truncate|create|grant|revoke|copy)\b")


class SearchRunbooksInput(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    tenant_id: str = "default"
    top_k: int = Field(default=5, ge=1, le=20)
    role_scopes: list[str] | None = None
    caller_role: str = "agent_reader"


class QueryMetricsInput(BaseModel):
    table: str
    limit: int = Field(default=20, ge=1, le=100)
    caller_role: str = "agent_reader"


class CreateTicketInput(BaseModel):
    project: str = Field(min_length=2, max_length=20)
    summary: str = Field(min_length=5, max_length=200)
    description: str
    priority: str = "Medium"
    tenant_id: str = "default"
    idempotency_key: str
    hitl_approval_token: str
    caller_role: str = "agent_triage"
    customer_email: str | None = None
    company: str | None = None
    company_domain: str | None = None
    phone: str | None = None
    jobtitle: str | None = None
    lifecyclestage: str = "customer"
    incident_severity: str = "high"
    email_summary: str | None = None


class DraftCmsPostInput(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    markdown_body: str = Field(min_length=10)
    channel: str = "blog"
    tenant_id: str = "default"
    idempotency_key: str
    hitl_approval_token: str
    caller_role: str = "agent_content"


def _verify_hitl_token(token: str, idempotency_key: str) -> bool:
    settings = get_settings()
    if not token or not settings.opspilot_api_secret:
        return False
    expected = hmac.new(
        settings.opspilot_api_secret.encode("utf-8"),
        idempotency_key.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(token, expected)


def sign_hitl_token(idempotency_key: str) -> str:
    settings = get_settings()
    return hmac.new(
        settings.opspilot_api_secret.encode("utf-8"),
        idempotency_key.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


@mcp.tool()
async def search_runbooks(params: SearchRunbooksInput) -> dict[str, Any]:
    """Search grounded company runbooks and SOPs (scope: kb:read)."""
    require_scope(params.caller_role, "kb:read")
    import packages.core.db as core_db
    import packages.rag.retriever as rag_retriever

    factory = core_db.get_session_factory()
    async with factory() as db:
        chunks = await rag_retriever.hybrid_search(
            db,
            query=params.query,
            tenant_id=params.tenant_id,
            role_scopes=params.role_scopes,
            top_k=params.top_k,
        )
    return {
        "status": "ok",
        "query": params.query,
        "tenant_id": params.tenant_id,
        "top_k": params.top_k,
        "results": [asdict(c) for c in chunks],
    }


@mcp.tool()
def query_metrics_sql(params: QueryMetricsInput) -> dict[str, Any]:
    """Run a strict allowlisted read-only metrics query (scope: metrics:read)."""
    require_scope(params.caller_role, "metrics:read")
    if params.table not in _ALLOWED_METRICS_TABLES or _DANGEROUS_SQL.search(params.table):
        raise ValueError(f"Table '{params.table}' is not in the read-only allowlist")
    sql = f"SELECT * FROM {params.table} ORDER BY 1 DESC LIMIT {params.limit}"
    return {"status": "ok", "sql": sql}


@mcp.tool()
async def create_issue_ticket(params: CreateTicketInput) -> dict[str, Any]:
    """Create a Jira ticket or trigger n8n ticket-sync (scope: tickets:write, HITL-gated)."""
    require_scope(params.caller_role, "tickets:write")
    if not _verify_hitl_token(params.hitl_approval_token, params.idempotency_key):
        raise PermissionError("Missing or invalid HITL approval token for mutating tool")

    settings = get_settings()
    if settings.n8n_base_url:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{settings.n8n_base_url.rstrip('/')}/webhook/opspilot-ticket-sync",
                json=params.model_dump(exclude={"hitl_approval_token"}),
            )
            return {"status": "dispatched_n8n", "http_status": resp.status_code}

    return {
        "status": "queued_jira_or_mock",
        "idempotency_key": params.idempotency_key,
        "project": params.project,
        "summary": params.summary,
    }


@mcp.tool()
async def draft_cms_post(params: DraftCmsPostInput) -> dict[str, Any]:
    """Draft a CMS/blog post via n8n workflow (scope: cms:write, HITL-gated)."""
    require_scope(params.caller_role, "cms:write")
    if not _verify_hitl_token(params.hitl_approval_token, params.idempotency_key):
        raise PermissionError("Missing or invalid HITL approval token for mutating tool")

    settings = get_settings()
    if settings.n8n_base_url:
        headers = {"X-OpsPilot-Secret": settings.n8n_webhook_secret} if settings.n8n_webhook_secret else {}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{settings.n8n_base_url.rstrip('/')}/webhook/opspilot-cms-draft",
                    json=params.model_dump(exclude={"hitl_approval_token"}),
                    headers=headers,
                )
            return {
                "status": "dispatched_n8n",
                "http_status": resp.status_code,
                "ok": resp.is_success,
                "idempotency_key": params.idempotency_key,
                "title": params.title,
                "channel": params.channel,
            }
        except httpx.HTTPError as exc:
            return {
                "status": "dispatch_error",
                "error": str(exc),
                "idempotency_key": params.idempotency_key,
                "title": params.title,
                "channel": params.channel,
            }

    return {
        "status": "queued_cms_or_mock",
        "idempotency_key": params.idempotency_key,
        "title": params.title,
        "channel": params.channel,
    }


if __name__ == "__main__":
    port = os.getenv("PORT")
    transport = os.getenv("MCP_TRANSPORT", "streamable-http" if port else "stdio")
    if transport == "streamable-http":
        mcp.run(
            transport="streamable-http",
            host="0.0.0.0",
            port=int(port or "8001"),
            stateless_http=True,
        )
    else:
        mcp.run()
