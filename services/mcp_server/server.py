import hashlib
import hmac
import logging
import os
import re
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    from mcp.server.mcpserver import MCPServer as FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from packages.core.config import get_settings
from packages.core.db import dispose_engine, get_engine
from packages.core.logging import configure_logging
from services.mcp_server.rbac import require_scope

configure_logging()
logger = logging.getLogger("opspilot.mcp")
mcp = FastMCP("opspilot-tools")

# Strict read-only SQL allowlist for query_metrics_sql
_ALLOWED_METRICS_TABLES = {"inbound_events", "shadow_eval_runs", "tenant_budgets"}
_DANGEROUS_SQL = re.compile(r"(?i)\b(insert|update|delete|drop|alter|truncate|create|grant|revoke|copy)\b")


class MCPBearerAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token: str):
        super().__init__(app)
        self.token = token

    async def dispatch(self, request: Request, call_next):
        if request.url.path == "/health":
            return await call_next(request)
        authorization = request.headers.get("authorization", "")
        scheme, _, supplied_token = authorization.partition(" ")
        if (
            scheme.lower() != "bearer"
            or not supplied_token
            or not hmac.compare_digest(supplied_token, self.token)
        ):
            return JSONResponse(
                {"detail": "Unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        return await call_next(request)


async def _mcp_health(_request: Request):
    try:
        async with get_engine().connect() as connection:
            await connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.exception("MCP readiness database probe failed")
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ok", "database": "connected"})


def create_http_app():
    settings = get_settings()
    token = settings.mcp_auth_token.strip()
    if not token:
        raise RuntimeError("MCP_AUTH_TOKEN is required for streamable HTTP transport.")
    allowed_hosts = [
        "127.0.0.1:*",
        "localhost:*",
        "[::1]:*",
        "opspilot-mcp.local",
        "opspilot-mcp.local:*",
    ]
    allowed_origins = [
        "http://127.0.0.1:*",
        "http://localhost:*",
        "http://[::1]:*",
        "http://opspilot-mcp.local",
        "http://opspilot-mcp.local:*",
    ]
    if settings.mcp_server_url:
        parsed_mcp = urlsplit(settings.mcp_server_url)
        if parsed_mcp.hostname:
            host_only = parsed_mcp.hostname
            for candidate in (host_only, f"{host_only}:*"):
                if candidate not in allowed_hosts:
                    allowed_hosts.append(candidate)
            scheme = parsed_mcp.scheme or "http"
            for origin_candidate in (f"{scheme}://{host_only}", f"{scheme}://{host_only}:*"):
                if origin_candidate not in allowed_origins:
                    allowed_origins.append(origin_candidate)

    http_app = mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
        )
    )
    http_app.add_middleware(MCPBearerAuthMiddleware, token=token)
    http_app.add_route("/health", _mcp_health, methods=["GET"])
    mcp_lifespan = http_app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        try:
            async with mcp_lifespan(app):
                yield
        finally:
            await dispose_engine()

    http_app.router.lifespan_context = lifespan
    return http_app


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
    html_body: str = ""
    slug: str = ""
    content_group_id: str = ""
    channel: str = "#support-opspilot"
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
        import uvicorn

        uvicorn.run(
            create_http_app(),
            host="0.0.0.0",
            port=int(port or "8001"),
            log_config=None,
        )
    else:
        mcp.run()
