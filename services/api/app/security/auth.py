import re
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from pydantic import BaseModel

from packages.core.config import Settings, get_settings

_bearer = HTTPBearer(auto_error=False)
_REGION_PATTERN = re.compile(r"^[a-z]{2}(?:-gov)?-[a-z]+-\d+$")
_POOL_ID_PATTERN = re.compile(r"^[a-z]{2}(?:-gov)?-[a-z]+-\d+_[A-Za-z0-9]+$")
_LOCAL_ISSUER = "opspilot-local"
_LOCAL_AUDIENCE = "opspilot-local"


class OperatorPrincipal(BaseModel):
    username: str
    role: str = "operator"


def _cognito_issuer(settings: Settings) -> str | None:
    region = settings.cognito_region.strip()
    user_pool_id = settings.cognito_user_pool_id.strip()
    client_id = settings.cognito_app_client_id.strip()
    if not (region or user_pool_id or client_id):
        return None
    if (
        not _REGION_PATTERN.fullmatch(region)
        or not _POOL_ID_PATTERN.fullmatch(user_pool_id)
        or not user_pool_id.startswith(f"{region}_")
        or not client_id
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cognito operator authentication is incompletely configured.",
        )
    return f"https://cognito-idp.{region}.amazonaws.com/{user_pool_id}"


@lru_cache(maxsize=8)
def _get_jwks_client(issuer: str) -> PyJWKClient:
    return PyJWKClient(f"{issuer}/.well-known/jwks.json", cache_keys=True)


def is_allowed_operator_email(email: str, allowed_spec: str) -> bool:
    email_norm = email.strip().lower()
    if not email_norm or not allowed_spec.strip():
        return False
    return any(
        email_norm.endswith(rule) if rule.startswith("@") else email_norm == rule
        for entry in allowed_spec.split(",")
        if (rule := entry.strip().lower())
    )


def is_local_operator_auth_enabled(settings: Settings) -> bool:
    return settings.enable_local_operator_auth and _cognito_issuer(settings) is None


def create_operator_token(username: str, role: str = "operator", hours: int = 12) -> str:
    settings = get_settings()
    if not is_local_operator_auth_enabled(settings) or not settings.control_plane_jwt_secret:
        raise RuntimeError("Local operator authentication is not enabled.")
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": username,
            "role": role,
            "iss": _LOCAL_ISSUER,
            "aud": _LOCAL_AUDIENCE,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=hours)).timestamp()),
        },
        settings.control_plane_jwt_secret,
        algorithm="HS256",
    )


def _verify_local_token(token: str, settings: Settings) -> OperatorPrincipal:
    if not is_local_operator_auth_enabled(settings) or not settings.control_plane_jwt_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired operator token.",
        )
    try:
        decoded = jwt.decode(
            token,
            settings.control_plane_jwt_secret,
            algorithms=["HS256"],
            audience=_LOCAL_AUDIENCE,
            issuer=_LOCAL_ISSUER,
            options={"require": ["sub", "iat", "exp", "iss", "aud"]},
        )
        return OperatorPrincipal(username=decoded["sub"], role=decoded.get("role", "operator"))
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired operator token.",
        ) from exc


def _verify_cognito_token(token: str, issuer: str, settings: Settings) -> OperatorPrincipal:
    try:
        signing_key = _get_jwks_client(issuer).get_signing_key_from_jwt(token)
    except jwt.PyJWKClientConnectionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to retrieve Cognito signing keys.",
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Cognito token.",
        ) from exc

    try:
        decoded: dict[str, Any] = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=settings.cognito_app_client_id,
            issuer=issuer,
            options={"require": ["sub", "iat", "exp", "iss", "aud", "token_use"]},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Cognito token.",
        ) from exc

    if decoded.get("token_use") != "id":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A Cognito ID token is required.",
        )
    email = decoded.get("email")
    email_verified = decoded.get("email_verified")
    if not isinstance(email, str) or email_verified not in (True, "true"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A verified email address is required.",
        )
    if not is_allowed_operator_email(email, settings.google_allowed_emails):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is not authorized for the OpsPilot Control Plane.",
        )
    return OperatorPrincipal(username=email, role="operator")


def verify_operator_token(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> OperatorPrincipal:
    if creds is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Control Plane Bearer token",
        )

    settings = get_settings()
    try:
        algorithm = jwt.get_unverified_header(creds.credentials).get("alg")
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired operator token.",
        ) from exc

    if algorithm == "HS256":
        return _verify_local_token(creds.credentials, settings)

    issuer = _cognito_issuer(settings)
    if algorithm != "RS256" or issuer is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired operator token.",
        )
    return _verify_cognito_token(creds.credentials, issuer, settings)
