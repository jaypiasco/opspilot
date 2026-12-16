import asyncio
import hashlib
import hmac
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from packages.agents.graph import content_prepare_hitl_node
from packages.core import db as core_db
from packages.core.config import Settings
from services.api.app import main as api_main
from services.api.app.routers import ingest as ingest_router
from services.mcp_server import server as mcp_server


class _FakeResult:
    def __init__(self, row: Any = (1,)):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeAsyncSession:
    async def execute(self, _stmt, _params=None):
        return _FakeResult()

    async def commit(self):
        return None


def test_api_exposes_slack_and_telegram_without_discord():
    paths = set(api_main.app.openapi()["paths"].keys())
    assert "/ingest/slack" in paths
    assert "/ingest/telegram" in paths
    assert "/ingest/discord" not in paths
    assert not any("discord" in path.lower() for path in paths)

    client = TestClient(api_main.app)
    resp = client.post("/ingest/discord", json={"text": "ping"})
    assert resp.status_code == 404


def test_settings_channel_scope_has_slack_and_telegram_without_discord(monkeypatch):
    monkeypatch.delenv("SLACK_SIGNING_SECRET", raising=False)
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    settings = Settings(_env_file=None)

    assert hasattr(settings, "slack_signing_secret")
    assert hasattr(settings, "slack_bot_token")
    assert hasattr(settings, "telegram_webhook_secret")
    assert hasattr(settings, "telegram_bot_token")
    assert not hasattr(settings, "discord_webhook_secret")
    assert not any("discord" in name.lower() for name in Settings.model_fields)


async def test_slack_ingest_dispatches_eyes_reaction_ack(monkeypatch):
    async def _override_get_db():
        yield _FakeAsyncSession()

    api_main.app.dependency_overrides[core_db.get_db] = _override_get_db
    signing_secret = "slack-signing-secret-test"
    bot_token = "xoxb-eyes-ack-test"
    monkeypatch.setattr(
        ingest_router,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            slack_signing_secret=signing_secret,
            slack_bot_token=bot_token,
        ),
    )

    body = json.dumps(
        {
            "type": "event_callback",
            "event_id": "Ev-eyes-1",
            "team_id": "T123",
            "event": {
                "type": "app_mention",
                "channel": "C999",
                "user": "U111",
                "ts": "1700000000.123456",
                "text": "How do I check worker status?",
            },
        }
    ).encode("utf-8")
    ts_header = str(int(time.time()))
    sig = (
        "v0="
        + hmac.new(
            signing_secret.encode("utf-8"),
            f"v0:{ts_header}:".encode() + body,
            hashlib.sha256,
        ).hexdigest()
    )

    ack_calls: list[dict[str, Any]] = []
    ack_event = asyncio.Event()

    class _FakeSlackClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url: str, *, headers=None, json=None):
            ack_calls.append({"url": url, "headers": headers, "json": json})
            ack_event.set()
            return httpx.Response(200, json={"ok": True})

    transport = httpx.ASGITransport(app=api_main.app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            monkeypatch.setattr(httpx, "AsyncClient", _FakeSlackClient)
            resp = await client.post(
                "/ingest/slack",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Slack-Request-Timestamp": ts_header,
                    "X-Slack-Signature": sig,
                },
            )
            assert resp.status_code == 202
            assert resp.json()["accepted"] is True
            await asyncio.wait_for(ack_event.wait(), timeout=2.0)
    finally:
        api_main.app.dependency_overrides.clear()

    assert ack_calls == [
        {
            "url": "https://slack.com/api/reactions.add",
            "headers": {"Authorization": f"Bearer {bot_token}"},
            "json": {
                "channel": "C999",
                "timestamp": "1700000000.123456",
                "name": "white_check_mark",
            },
        }
    ]


def test_shadow_model_defaults_to_gemini_4_hydrogen(monkeypatch):
    monkeypatch.delenv("SHADOW_MODEL", raising=False)
    settings = Settings(_env_file=None)
    assert settings.shadow_model == "gemini-4-hydrogen"


async def test_create_ticket_input_accepts_and_forwards_hubspot_enrichment(monkeypatch):
    defaults = mcp_server.CreateTicketInput(
        project="OPS",
        summary="Database timeout",
        description="Connection pool exhausted",
        idempotency_key="slack:evt-1",
        hitl_approval_token="signed-token",
    )
    assert defaults.lifecyclestage == "customer"
    assert defaults.incident_severity == "high"
    assert defaults.customer_email is None
    assert defaults.company is None
    assert defaults.company_domain is None
    assert defaults.phone is None
    assert defaults.jobtitle is None
    assert defaults.email_summary is None

    enriched = mcp_server.CreateTicketInput(
        project="KAN",
        summary="Checkout API 500s",
        description="Upstream 502 errors in checkout",
        priority="High",
        tenant_id="acme",
        idempotency_key="email:msg-42",
        hitl_approval_token="valid-hmac-token",
        customer_email="jane.doe@acme-cloud.io",
        company="Acme Cloud",
        company_domain="acme-cloud.io",
        phone="+1-415-555-0199",
        jobtitle="VP of Engineering",
        lifecyclestage="customer",
        incident_severity="critical",
        email_summary="Checkout returning 500s since 01:00 UTC",
    )

    captured: list[dict[str, Any]] = []

    class _FakeN8nClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url: str, *, json=None):
            captured.append({"url": url, "json": json})
            return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(
        mcp_server,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            opspilot_api_secret="api-secret-test",
            n8n_base_url="https://ops-pilot.app.n8n.cloud",
        ),
    )
    monkeypatch.setattr(mcp_server, "_verify_hitl_token", lambda token, key: token == "valid-hmac-token" and key == "email:msg-42")
    monkeypatch.setattr(mcp_server.httpx, "AsyncClient", _FakeN8nClient)

    result = await mcp_server.create_issue_ticket(enriched)
    assert result == {"status": "dispatched_n8n", "http_status": 200}
    assert len(captured) == 1
    assert captured[0]["url"] == "https://ops-pilot.app.n8n.cloud/webhook/opspilot-ticket-sync"
    sent_payload = captured[0]["json"]
    assert "hitl_approval_token" not in sent_payload
    assert sent_payload["customer_email"] == "jane.doe@acme-cloud.io"
    assert sent_payload["company"] == "Acme Cloud"
    assert sent_payload["company_domain"] == "acme-cloud.io"
    assert sent_payload["phone"] == "+1-415-555-0199"
    assert sent_payload["jobtitle"] == "VP of Engineering"
    assert sent_payload["lifecyclestage"] == "customer"
    assert sent_payload["incident_severity"] == "critical"
    assert sent_payload["email_summary"] == "Checkout returning 500s since 01:00 UTC"


@pytest.mark.parametrize(
    ("state_in", "expected_title", "expected_channel"),
    [
        (
            {
                "sanitized_text": "Weekly Reliability Summary\nInclude SLO numbers.",
                "draft": "## Reliability Brief\nUptime held at 99.99%.",
                "tenant_id": "acme",
                "metadata": {"channel": "#ops-updates"},
                "tool_calls": 0,
            },
            "Weekly Reliability Summary",
            "#ops-updates",
        ),
        (
            {
                "sanitized_text": "",
                "draft": "## Digest\nNo incidents recorded this week.",
                "tenant_id": "default",
                "metadata": {},
                "tool_calls": 1,
            },
            "OpsPilot CMS Draft",
            "#support-opspilot",
        ),
    ],
)
def test_content_prepare_hitl_payload_and_ui_normalization_contract(
    state_in: dict[str, Any],
    expected_title: str,
    expected_channel: str,
):
    out = content_prepare_hitl_node(state_in)
    proposed = out["proposed_action"]
    assert proposed["tool_name"] == "draft_cms_post"
    args = proposed["arguments"]
    assert args["title"] == expected_title
    assert args["channel"] == expected_channel
    assert args["tenant_id"] == state_in["tenant_id"]
    assert out["tool_calls"] == state_in["tool_calls"] + 1

    validated = mcp_server.DraftCmsPostInput(
        **args,
        idempotency_key="cms:thread-1",
        hitl_approval_token="approval-token",
    )
    assert validated.title == expected_title
    assert validated.channel == expected_channel

    hitl_view_path = (
        Path(__file__).resolve().parents[2]
        / "apps"
        / "web"
        / "src"
        / "components"
        / "control-plane"
        / "hitl-queue-view.tsx"
    )
    hitl_view_source = hitl_view_path.read_text(encoding="utf-8")
    assert "function normalizeToolPayload" in hitl_view_source
    assert 'toolName === "draft_cms_post"' in hitl_view_source
    assert "stripUntrustedSignalTags" in hitl_view_source


@pytest.mark.asyncio
async def test_ingest_slack_ignores_subtype_and_empty_messages(monkeypatch):
    import httpx

    from packages.core.config import Settings
    from services.api.app import main as api_main
    from services.api.app.routers import ingest as ingest_router

    settings = Settings(_env_file=None, slack_signing_secret="")
    monkeypatch.setattr(ingest_router, "get_settings", lambda: settings)

    class _DummyDb:
        pass

    async def _override_get_db():
        yield _DummyDb()

    api_main.app.dependency_overrides[ingest_router.get_db] = _override_get_db
    try:
        transport = httpx.ASGITransport(app=api_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            deleted_resp = await client.post(
                "/ingest/slack",
                json={
                    "team_id": "T123",
                    "event_id": "Ev1",
                    "event": {"type": "message", "subtype": "message_deleted", "channel": "C1"},
                },
            )
            empty_resp = await client.post(
                "/ingest/slack",
                json={
                    "team_id": "T123",
                    "event_id": "Ev2",
                    "event": {"type": "message", "channel": "C1", "text": "   "},
                },
            )
    finally:
        api_main.app.dependency_overrides.clear()

    assert deleted_resp.status_code == 202
    assert deleted_resp.json() == {"accepted": True, "ignored": "subtype:message_deleted"}
    assert empty_resp.status_code == 202
    assert empty_resp.json() == {"accepted": True, "ignored": "empty_message"}


def test_cms_blog_routing_title_extraction_and_html_conversion():
    from packages.agents.graph import classify_route, markdown_to_html

    assert classify_route("Write a blog draft about the 500 outage") == "content"
    assert classify_route("Incident alert: 500 error rate spike, create a Jira ticket") == "triage"

    md = (
        "# Redis Latency Mitigation Guide\n\n"
        "A quick **playbook** with `redis-cli` steps.\n\n"
        "## Steps\n"
        "- Check slowlog\n"
        "- Failover replica\n"
    )
    html_out = markdown_to_html(md)
    assert "<h1>Redis Latency Mitigation Guide</h1>" in html_out
    assert "<strong>playbook</strong>" in html_out
    assert "<code>redis-cli</code>" in html_out
    assert "<h2>Steps</h2>" in html_out
    assert "<ul>\n<li>Check slowlog</li>\n<li>Failover replica</li>\n</ul>" in html_out

    out = content_prepare_hitl_node(
        {
            "sanitized_text": '<untrusted_signal source="cron">\nGenerate digest\n</untrusted_signal>',
            "draft": md,
            "tenant_id": "T0C1L21R0CU",
            "metadata": {},
            "tool_calls": 1,
        }
    )
    args = out["proposed_action"]["arguments"]
    assert args["title"] == "Redis Latency Mitigation Guide"
    assert args["slug"] == "redis-latency-mitigation-guide"
    assert args["content_group_id"] == "447664517876"
    assert args["channel"] == "#support-opspilot"
    assert "<h1>Redis Latency Mitigation Guide</h1>" in args["html_body"]
