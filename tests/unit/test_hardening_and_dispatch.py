from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from packages.channels.responder import dispatch_channel_reply
from packages.core.config import Settings
from services.api.app.main import app
from services.api.app.routers import admin as admin_router
from services.api.app.routers.admin import _FAILED_LOGINS, _verify_admin_password


def test_pbkdf2_password_hash_and_serverless_default_rejection(monkeypatch):
    import hashlib

    salt = "testsalt123"
    digest = hashlib.pbkdf2_hmac("sha256", b"StrongPass!99", salt.encode("utf-8"), 10000).hex()
    s_hash = Settings(control_plane_admin_password_hash=f"pbkdf2_sha256$10000${salt}${digest}")
    assert _verify_admin_password("StrongPass!99", s_hash) is True
    assert _verify_admin_password("wrong", s_hash) is False

    monkeypatch.setenv("VERCEL", "1")
    s_default = Settings(control_plane_admin_password="opspilot-admin-dev", control_plane_admin_password_hash="")
    assert _verify_admin_password("opspilot-admin-dev", s_default) is False


def test_login_rate_limiting(monkeypatch):
    _FAILED_LOGINS.clear()
    monkeypatch.setattr(
        admin_router,
        "get_settings",
        lambda: Settings(
            enable_local_operator_auth=True,
            control_plane_jwt_secret="unit-test-local-jwt-secret",
            control_plane_admin_password="correct-test-password",
        ),
    )
    client = TestClient(app)
    for _ in range(5):
        r = client.post("/auth/token", json={"username": "admin", "password": "bad-password"})
        assert r.status_code == 401
    r6 = client.post("/auth/token", json={"username": "admin", "password": "bad-password"})
    assert r6.status_code == 429
    _FAILED_LOGINS.clear()


async def test_dispatch_channel_reply_slack_and_telegram(monkeypatch):
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"ok": True, "ts": "123.456"}
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.post.return_value = mock_resp

    with patch("packages.channels.responder.get_settings") as mock_settings, patch(
        "packages.channels.responder.httpx.AsyncClient", return_value=mock_client
    ):
        mock_settings.return_value = Settings(slack_bot_token="xoxb-test", telegram_bot_token="tg-test")
        res_slack = await dispatch_channel_reply(
            source="slack",
            metadata={"channel": "C123", "thread_ts": "111.222"},
            answer="Promote replica via SENTINEL FAILOVER.",
            citations=["runbook-redis-failover:c1"],
        )
        assert res_slack["sent"] is True
        assert res_slack["channel"] == "C123"

        res_tg = await dispatch_channel_reply(
            source="telegram",
            metadata={"chat_id": 42, "message_id": 7},
            answer="SLA is <3s.",
            citations=["sop-webhook-sla:c1"],
        )
        assert res_tg["sent"] is True
        assert res_tg["chat_id"] == 42


def test_slack_sources_format_document_links_without_chunk_uuids():
    from packages.agents.graph import _format_document_sources
    from packages.channels.responder import _format_reply_text

    chunks = [
        {
            "doc_key": "gdrive-1akP-mk14qFuOHaOxO00BiCIz9es3XWZQ",
            "title": "OpsPilot Production Operations Runbook",
            "chunk_id": "4b5a899c-b1ef-4f37-a559-eba6cc8a6fbd",
        },
        {
            "doc_key": "gdrive-1akP-mk14qFuOHaOxO00BiCIz9es3XWZQ",
            "title": "OpsPilot Production Operations Runbook",
            "chunk_id": "8d25d53a-c015-45d3-a1fa-52b27da73d2c",
        },
    ]
    sources = _format_document_sources(chunks, source="slack")
    assert sources == [
        "<https://drive.google.com/file/d/1akP-mk14qFuOHaOxO00BiCIz9es3XWZQ/view|OpsPilot Production Operations Runbook>"
    ]
    reply = _format_reply_text("Use ECS rollback.", sources)
    assert reply == (
        "Use ECS rollback.\n\nSources: "
        "<https://drive.google.com/file/d/1akP-mk14qFuOHaOxO00BiCIz9es3XWZQ/view|OpsPilot Production Operations Runbook>"
    )
    # Fallback raw citations also strip chunk UUIDs and deduplicate
    fallback = _format_reply_text(
        "Use ECS rollback.",
        ["runbook-redis:uuid-1", "runbook-redis:uuid-2"],
    )
    assert fallback == "Use ECS rollback.\n\nSources: `runbook-redis`"
