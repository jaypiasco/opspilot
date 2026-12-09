import pytest
from fastapi.testclient import TestClient

from packages.core.config import Settings
from services.mcp_server import server


def test_streamable_mcp_requires_token_and_protects_protocol_route(monkeypatch):
    monkeypatch.setattr(server, "get_settings", lambda: Settings(_env_file=None, mcp_auth_token=""))
    with pytest.raises(RuntimeError, match="MCP_AUTH_TOKEN is required"):
        server.create_http_app()

    monkeypatch.setattr(
        server,
        "get_settings",
        lambda: Settings(_env_file=None, mcp_auth_token="test-mcp-bearer-token"),
    )
    disposed = False

    async def fake_dispose_engine():
        nonlocal disposed
        disposed = True

    monkeypatch.setattr(server, "dispose_engine", fake_dispose_engine)
    app = server.create_http_app()
    with TestClient(app) as client:
        assert client.get("/mcp").status_code == 401
        response = client.get(
            "/mcp",
            headers={"Authorization": "Bearer test-mcp-bearer-token"},
        )
        assert response.status_code != 401
    assert disposed
