from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from packages.core.config import get_settings

_bearer = HTTPBearer(auto_error=False)


class OperatorPrincipal(BaseModel):
    username: str
    role: str = "operator"


def create_operator_token(username: str, role: str = "operator", hours: int = 12) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": username,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=hours)).timestamp()),
    }
    return jwt.encode(payload, settings.control_plane_jwt_secret, algorithm="HS256")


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
        decoded = jwt.decode(
            creds.credentials,
            settings.control_plane_jwt_secret,
            algorithms=["HS256"],
        )
        return OperatorPrincipal(username=decoded["sub"], role=decoded.get("role", "operator"))
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired token: {exc}",
        ) from exc
