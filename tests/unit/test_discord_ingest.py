import json
import types
import uuid
from typing import Any

import httpx
import pytest

from packages.core import db as core_db
from services.api.app import main as api_main
from services.api.app.routers import ingest as ingest_router_mod


class _FakeResult:
    def __init__(self, row: Any = None):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeRow:
    def __init__(self, mapping: dict[str, Any]):
        self._mapping = mapping
        for key, value in mapping.items():
            setattr(self, key, value)


class _FakeAsyncSession:
    def __init__(self):
        self.executed: list[tuple[str, dict[str, Any] | None]] = []
        self.commits = 0

    async def execute(self, stmt, params=None):
        self.executed.append((str(stmt), params))
        return _FakeResult(row=_FakeRow({"id": str(uuid.uuid4())}))

    async def commit(self):
        self.commits += 1


@pytest.fixture
def discord_client():
    fake_db = _FakeAsyncSession()

    async def _override_get_db():
        yield fake_db

    api_main.app.dependency_overrides[core_db.get_db] = _override_get_db
    try:
        yield api_main.app, fake_db
    finally:
        api_main.app.dependency_overrides.clear()


async def test_discord_ping_returns_200_type_1(monkeypatch, discord_client):
    app, fake_db = discord_client
    monkeypatch.setattr(
        ingest_router_mod,
        "get_settings",
        lambda: types.SimpleNamespace(discord_webhook_secret="", opspilot_api_secret="dev-secret"),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post("/ingest/discord", json={"type": 1})

    assert resp.status_code == 200
    assert resp.json() == {"type": 1}
    assert fake_db.executed == []


async def test_discord_bot_messages_are_ignored(monkeypatch, discord_client):
    app, fake_db = discord_client
    monkeypatch.setattr(
        ingest_router_mod,
        "get_settings",
        lambda: types.SimpleNamespace(discord_webhook_secret="", opspilot_api_secret="dev-secret"),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_author = await client.post(
            "/ingest/discord",
            json={
                "id": "msg-bot-1",
                "content": "Automated alert",
                "author": {"id": "bot-1", "username": "alertbot", "bot": True},
            },
        )
        r_member = await client.post(
            "/ingest/discord",
            json={
                "id": "inter-bot-2",
                "type": 2,
                "member": {"user": {"id": "bot-2", "username": "helperbot", "bot": True}},
                "data": {"name": "triage", "options": [{"name": "query", "value": "test"}]},
            },
        )

    assert r_author.status_code == 202
    assert r_author.json() == {"accepted": True, "ignored": "bot_message"}
    assert r_member.status_code == 202
    assert r_member.json() == {"accepted": True, "ignored": "bot_message"}
    assert fake_db.executed == []


async def test_discord_valid_message_enqueued_202(monkeypatch, discord_client):
    app, fake_db = discord_client
    monkeypatch.setattr(
        ingest_router_mod,
        "get_settings",
        lambda: types.SimpleNamespace(discord_webhook_secret="", opspilot_api_secret="dev-secret"),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/ingest/discord",
            json={
                "id": "1234567890",
                "guild_id": "guild-acme",
                "channel_id": "chan-ops",
                "content": "INC-402 checkout returned 502; contact alice@example.com",
                "author": {"id": "user-42", "username": "oncall-sre", "bot": False},
            },
        )

    assert resp.status_code == 202
    body = resp.json()
    assert body["accepted"] is True
    assert body["duplicate"] is False
    assert body["idempotency_key"] == "discord:1234567890"
    assert len(fake_db.executed) >= 1
    _sql, params = fake_db.executed[0]
    assert params["source"] == "discord"
    assert params["tenant_id"] == "guild-acme"
    assert params["idempotency_key"] == "discord:1234567890"
    assert "INC-402" in params["sanitized_text"]
    assert "alice@example.com" not in params["sanitized_text"]
    assert json.loads(params["metadata"]) == {
        "channel_id": "chan-ops",
        "guild_id": "guild-acme",
        "author_id": "user-42",
        "username": "oncall-sre",
        "message_id": "1234567890",
    }


async def test_discord_interaction_type_2_option_extraction(monkeypatch, discord_client):
    app, fake_db = discord_client
    monkeypatch.setattr(
        ingest_router_mod,
        "get_settings",
        lambda: types.SimpleNamespace(discord_webhook_secret="", opspilot_api_secret="dev-secret"),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/ingest/discord",
            json={
                "interaction_id": "int-999",
                "type": 2,
                "guild_id": "guild-1",
                "channel_id": "chan-2",
                "member": {"user": {"id": "u-9", "username": "opspilot-user", "bot": False}},
                "data": {
                    "name": "incident",
                    "options": [
                        {
                            "name": "report",
                            "type": 1,
                            "options": [
                                {"name": "service", "value": "checkout-api"},
                                {"name": "status", "value": 502},
                                {"name": "urgent", "value": True},
                            ],
                        }
                    ],
                },
            },
        )

    assert resp.status_code == 202
    body = resp.json()
    assert body["idempotency_key"] == "discord:int-999"
    _sql, params = fake_db.executed[0]
    assert "checkout-api" in params["sanitized_text"]
    assert "502" in params["sanitized_text"]
    assert "True" in params["sanitized_text"]


async def test_discord_malformed_and_non_dict_json_returns_400(monkeypatch, discord_client):
    app, fake_db = discord_client
    monkeypatch.setattr(
        ingest_router_mod,
        "get_settings",
        lambda: types.SimpleNamespace(discord_webhook_secret="", opspilot_api_secret="dev-secret"),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_bad = await client.post(
            "/ingest/discord",
            content=b"{not-valid-json",
            headers={"Content-Type": "application/json"},
        )
        r_list = await client.post("/ingest/discord", json=["not", "a", "dict"])

    assert r_bad.status_code == 400
    assert r_bad.json()["detail"] == "Invalid JSON payload"
    assert r_list.status_code == 400
    assert r_list.json()["detail"] == "Invalid JSON payload"
    assert fake_db.executed == []


async def test_discord_webhook_secret_auth(monkeypatch, discord_client):
    app, fake_db = discord_client
    monkeypatch.setattr(
        ingest_router_mod,
        "get_settings",
        lambda: types.SimpleNamespace(
            discord_webhook_secret="discord-super-secret",
            opspilot_api_secret="dev-secret",
        ),
    )

    payload = {"id": "msg-auth-1", "content": "Redis failover needed"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r_missing = await client.post("/ingest/discord", json=payload)
        r_invalid = await client.post(
            "/ingest/discord",
            json=payload,
            headers={"X-Discord-Secret": "wrong-secret"},
        )
        r_smuggle = await client.post(
            "/ingest/discord",
            json=payload,
            headers={
                "X-Discord-Secret": "wrong-secret",
                "X-OpsPilot-Secret": "discord-super-secret",
            },
        )
        r_discord_hdr = await client.post(
            "/ingest/discord",
            json=payload,
            headers={"X-Discord-Secret": "discord-super-secret"},
        )
        r_opspilot_hdr = await client.post(
            "/ingest/discord",
            json={**payload, "id": "msg-auth-2"},
            headers={"X-OpsPilot-Secret": "discord-super-secret"},
        )

    assert r_missing.status_code == 401
    assert r_invalid.status_code == 401
    assert r_smuggle.status_code == 401
    assert r_discord_hdr.status_code == 202
    assert r_opspilot_hdr.status_code == 202
    assert len(fake_db.executed) == 2


async def test_discord_deeply_nested_options_does_not_raise_recursion_error(
    monkeypatch, discord_client
):
    app, _fake_db = discord_client
    monkeypatch.setattr(
        ingest_router_mod,
        "get_settings",
        lambda: types.SimpleNamespace(discord_webhook_secret="", opspilot_api_secret="dev-secret"),
    )

    nested: dict[str, Any] = {"name": "leaf", "value": "checkout-api"}
    for _ in range(1200):
        nested = {"name": "sub", "type": 1, "options": [nested]}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            "/ingest/discord",
            json={
                "interaction_id": "int-deep-1",
                "type": 2,
                "guild_id": "guild-1",
                "data": {"name": "incident", "options": [nested]},
            },
        )

    assert resp.status_code in (202, 400)

