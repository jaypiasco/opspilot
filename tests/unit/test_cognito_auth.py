import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from packages.core import db as core_db
from packages.core.config import Settings
from packages.core.db import _prepare_async_db_url
from services.api.app.routers import admin
from services.api.app.security import auth

ISSUER = "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_Abc123"
CLIENT_ID = "cognito-client-id"


@pytest.fixture
def cognito_tokens(monkeypatch):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    settings = Settings(
        cognito_region="us-west-2",
        cognito_user_pool_id="us-west-2_Abc123",
        cognito_app_client_id=CLIENT_ID,
        google_allowed_emails="operator@example.com,@trusted.example",
        enable_local_operator_auth=True,
        control_plane_jwt_secret="unit-test-local-jwt-secret-long-enough",
    )

    class FakeJwksClient:
        def get_signing_key_from_jwt(self, _token):
            return SimpleNamespace(key=private_key.public_key())

    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(auth, "_get_jwks_client", lambda issuer: FakeJwksClient())

    def issue_token(**overrides):
        claims = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "cognito-user-id",
            "token_use": "id",
            "email": "operator@example.com",
            "email_verified": True,
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
        }
        claims.update(overrides)
        key = other_private_key if claims.pop("_bad_signature", False) else private_key
        return jwt.encode(claims, key, algorithm="RS256")

    return settings, issue_token


def _credentials(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def test_cognito_id_token_requires_valid_signature_and_claims(cognito_tokens):
    settings, issue_token = cognito_tokens
    principal = auth._verify_cognito_token(issue_token(), ISSUER, settings)
    assert principal.username == "operator@example.com"
    assert principal.role == "operator"


@pytest.mark.parametrize(
    ("overrides", "status_code"),
    [
        ({"_bad_signature": True}, 401),
        ({"iss": "https://wrong-issuer.example"}, 401),
        ({"aud": "wrong-client"}, 401),
        ({"token_use": "access"}, 401),
        ({"exp": int(time.time()) - 1}, 401),
        ({"email_verified": False}, 403),
        ({"email": "outsider@example.net"}, 403),
    ],
)
def test_cognito_id_token_rejects_invalid_claims(cognito_tokens, overrides, status_code):
    settings, issue_token = cognito_tokens
    with pytest.raises(HTTPException) as exc_info:
        auth._verify_cognito_token(issue_token(**overrides), ISSUER, settings)
    assert exc_info.value.status_code == status_code


def test_local_hs256_is_disabled_when_cognito_is_configured(cognito_tokens):
    settings, _issue_token = cognito_tokens
    local_token = jwt.encode(
        {
            "sub": "local-admin",
            "role": "operator",
            "iss": auth._LOCAL_ISSUER,
            "aud": auth._LOCAL_AUDIENCE,
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
        },
        settings.control_plane_jwt_secret,
        algorithm="HS256",
    )
    with pytest.raises(HTTPException) as exc_info:
        auth.verify_operator_token(_credentials(local_token))
    assert exc_info.value.status_code == 401
    with pytest.raises(RuntimeError, match="Local operator authentication is not enabled"):
        auth.create_operator_token("local-admin")


def test_database_urls_are_safely_built_from_ecs_secret_parts():
    settings = Settings(
        _env_file=None,
        database_host="db.internal",
        database_port=5432,
        database_name="opspilot",
        database_user="ops_user",
        database_password="pass@word:/%",
    )

    async_url, async_args = _prepare_async_db_url(settings.database_url)
    assert "pass%40word%3A%2F%25" in async_url
    assert async_args["ssl"] == "require"
    assert "sslmode=require" not in async_url
    assert settings.database_url_sync.startswith("postgresql+psycopg://")
    assert "sslmode=require" in settings.database_url_sync


def test_persistent_sqlalchemy_pool_is_bounded_and_pre_ping_enabled(monkeypatch):
    settings = Settings(
        database_url="postgresql+asyncpg://user:pass@db.internal/opspilot",
        db_pool_size=3,
        db_max_overflow=2,
        db_pool_timeout_seconds=7,
        db_pool_recycle_seconds=900,
    )
    captured = {}
    monkeypatch.setattr(core_db, "get_settings", lambda: settings)
    monkeypatch.setattr(core_db, "_engine", None)
    monkeypatch.setattr(
        core_db,
        "create_async_engine",
        lambda url, **kwargs: captured.update(url=url, kwargs=kwargs) or object(),
    )

    core_db.get_engine()
    assert captured["kwargs"] == {
        "connect_args": {"statement_cache_size": 0},
        "pool_pre_ping": True,
        "pool_size": 3,
        "max_overflow": 2,
        "pool_timeout": 7,
        "pool_recycle": 900,
    }


def test_local_login_is_explicit_and_supabase_exchange_is_removed(monkeypatch):
    app = FastAPI()
    app.include_router(admin.auth_router)
    client = TestClient(app)

    monkeypatch.setattr(
        admin,
        "get_settings",
        lambda: Settings(
            enable_local_operator_auth=False,
            control_plane_jwt_secret="local-test-secret-long-enough",
        ),
    )
    assert (
        client.post(
            "/auth/token",
            json={"username": "admin", "password": "correct-password"},
        ).status_code
        == 404
    )
    assert client.post("/auth/supabase", json={"access_token": "old-token"}).status_code == 404

    monkeypatch.setattr(
        admin,
        "get_settings",
        lambda: Settings(
            enable_local_operator_auth=True,
            control_plane_jwt_secret="local-test-secret-long-enough",
            control_plane_admin_password="correct-password",
        ),
    )
    response = client.post(
        "/auth/token",
        json={"username": "admin", "password": "correct-password"},
    )
    assert response.status_code == 200
    principal = auth.verify_operator_token(_credentials(response.json()["access_token"]))
    assert principal.username == "admin"
