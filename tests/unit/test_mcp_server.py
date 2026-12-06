import pytest

from packages.core.config import get_settings
from services.mcp_server.rbac import ScopeCheckError
from services.mcp_server.server import (
    CreateTicketInput,
    QueryMetricsInput,
    create_issue_ticket,
    query_metrics_sql,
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
    monkeypatch.setattr(get_settings(), "n8n_base_url", "")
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
