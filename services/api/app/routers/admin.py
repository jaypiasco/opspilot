import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.config import get_settings
from packages.core.db import get_db, is_serverless
from services.api.app.security.auth import (
    OperatorPrincipal,
    create_operator_token,
    verify_operator_token,
)
from services.api.app.worker import default_event_handler, drain_pending_events

auth_router = APIRouter(prefix="/auth", tags=["auth"])
admin_router = APIRouter(prefix="/admin", tags=["admin"])
cron_router = APIRouter(prefix="/cron", tags=["cron"])


def _check_cron_secret(authorization: str | None, x_opspilot_secret: str | None) -> bool:
    settings = get_settings()
    if (
        settings.cron_secret
        and authorization
        and authorization.startswith("Bearer ")
        and hmac.compare_digest(authorization[7:], settings.cron_secret)
    ):
        return True
    if (
        settings.opspilot_api_secret
        and x_opspilot_secret
        and hmac.compare_digest(x_opspilot_secret, settings.opspilot_api_secret)
    ):
        return True
    return False


def verify_cron_auth(
    authorization: str | None = Header(default=None),
    x_opspilot_secret: str | None = Header(default=None),
) -> None:
    settings = get_settings()
    if settings.cron_secret or settings.opspilot_api_secret:
        if not _check_cron_secret(authorization, x_opspilot_secret):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")


def verify_admin_or_cron_auth(
    authorization: str | None = Header(default=None),
    x_opspilot_secret: str | None = Header(default=None),
) -> None:
    if _check_cron_secret(authorization, x_opspilot_secret):
        return
    if authorization and authorization.startswith("Bearer "):
        verify_operator_token(
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=authorization[7:])
        )
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing operator JWT or cron secret",
    )


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str


class HitlDecisionRequest(BaseModel):
    decision: str  # "approved" | "rejected"
    edited_payload: dict[str, Any] | None = None
    reason: str | None = None


_FAILED_LOGINS: dict[str, list[float]] = defaultdict(list)
_INSECURE_DEFAULT_PASSWORDS = {"", "opspilot-admin-dev", "change-me-admin-password"}


def _verify_admin_password(candidate: str, settings: Any) -> bool:
    hashed = (settings.control_plane_admin_password_hash or "").strip()
    if hashed.startswith("pbkdf2_sha256$"):
        parts = hashed.split("$", 3)
        if len(parts) == 4:
            _, iter_str, salt, expected_hex = parts
            digest = hashlib.pbkdf2_hmac(
                "sha256",
                candidate.encode("utf-8"),
                salt.encode("utf-8"),
                int(iter_str),
            ).hex()
            return hmac.compare_digest(digest, expected_hex)
        return False

    if is_serverless() and settings.control_plane_admin_password in _INSECURE_DEFAULT_PASSWORDS:
        return False
    return hmac.compare_digest(candidate, settings.control_plane_admin_password)


@auth_router.post("/token", response_model=LoginResponse)
async def login_for_token(body: LoginRequest, request: Request):
    settings = get_settings()
    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"{client_ip}:{body.username}"
    now = time.monotonic()
    recent = [ts for ts in _FAILED_LOGINS[rate_key] if now - ts < 60.0]
    _FAILED_LOGINS[rate_key] = recent
    if len(recent) >= 5:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again in 60 seconds.",
        )

    user_ok = hmac.compare_digest(body.username, settings.control_plane_admin_user)
    pass_ok = _verify_admin_password(body.password, settings)
    if not (user_ok and pass_ok):
        _FAILED_LOGINS[rate_key].append(now)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    _FAILED_LOGINS.pop(rate_key, None)
    return LoginResponse(
        access_token=create_operator_token(body.username),
        username=body.username,
    )


def _request_origin(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    return f"{proto}://{host}"


def _resolve_frontend_origin(request: Request, requested: str | None = None) -> str:
    settings = get_settings()
    if settings.frontend_url:
        return settings.frontend_url.rstrip("/")
    allowed = {"http://localhost:3000", "http://127.0.0.1:3000"}
    if settings.cors_origins:
        allowed.update(o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip())
    req_origin = _request_origin(request)
    allowed.add(req_origin)

    if requested:
        candidate = requested.strip().rstrip("/")
        parsed = urlparse(candidate)
        if candidate in allowed or (
            parsed.scheme == "https" and parsed.netloc.endswith(".vercel.app")
        ):
            return candidate
    if "localhost:8000" in req_origin or "127.0.0.1:8000" in req_origin:
        return "http://localhost:3000"
    return req_origin


def _resolve_google_redirect_uri(request: Request) -> str:
    settings = get_settings()
    if settings.google_redirect_uri:
        return settings.google_redirect_uri.strip()
    return f"{_request_origin(request)}/auth/google/callback"


def _is_allowed_google_email(email: str, allowed_spec: str) -> bool:
    if not allowed_spec.strip():
        return True
    email_norm = email.strip().lower()
    for entry in allowed_spec.split(","):
        rule = entry.strip().lower()
        if not rule:
            continue
        if rule.startswith("@") and email_norm.endswith(rule):
            return True
        if email_norm == rule:
            return True
    return False


@auth_router.get("/google/login")
async def google_oauth_login(
    request: Request,
    frontend_origin: str | None = Query(default=None),
):
    settings = get_settings()
    target_frontend = _resolve_frontend_origin(request, frontend_origin)
    if not settings.google_client_id or not settings.google_client_secret:
        err_qs = urlencode({"auth_error": "Google OAuth is not configured on the backend (missing GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)."})
        return RedirectResponse(url=f"{target_frontend}/?{err_qs}", status_code=302)

    state_payload = {
        "nonce": secrets.token_urlsafe(16),
        "frontend_origin": target_frontend,
        "exp": int((datetime.now(UTC) + timedelta(minutes=10)).timestamp()),
    }
    state_token = jwt.encode(state_payload, settings.control_plane_jwt_secret, algorithm="HS256")
    params = urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": _resolve_google_redirect_uri(request),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state_token,
            "prompt": "select_account",
        }
    )
    return RedirectResponse(
        url=f"https://accounts.google.com/o/oauth2/v2/auth?{params}",
        status_code=302,
    )


@auth_router.get("/google/callback")
async def google_oauth_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
):
    settings = get_settings()
    fallback_frontend = _resolve_frontend_origin(request)

    if error:
        err_qs = urlencode({"auth_error": f"Google sign-in cancelled or failed: {error}"})
        return RedirectResponse(url=f"{fallback_frontend}/?{err_qs}", status_code=302)

    if not code or not state:
        err_qs = urlencode({"auth_error": "Missing OAuth authorization code or state."})
        return RedirectResponse(url=f"{fallback_frontend}/?{err_qs}", status_code=302)

    try:
        decoded_state = jwt.decode(
            state,
            settings.control_plane_jwt_secret,
            algorithms=["HS256"],
        )
        target_frontend = _resolve_frontend_origin(request, decoded_state.get("frontend_origin"))
    except jwt.PyJWTError:
        err_qs = urlencode({"auth_error": "Invalid or expired OAuth state. Please try again."})
        return RedirectResponse(url=f"{fallback_frontend}/?{err_qs}", status_code=302)

    if not settings.google_client_id or not settings.google_client_secret:
        err_qs = urlencode({"auth_error": "Google OAuth is not configured on the backend."})
        return RedirectResponse(url=f"{target_frontend}/?{err_qs}", status_code=302)

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            token_res = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "redirect_uri": _resolve_google_redirect_uri(request),
                    "grant_type": "authorization_code",
                },
            )
            if token_res.status_code != 200:
                err_qs = urlencode({"auth_error": "Failed to exchange Google authorization code."})
                return RedirectResponse(url=f"{target_frontend}/?{err_qs}", status_code=302)

            google_access_token = token_res.json().get("access_token")
            if not google_access_token:
                err_qs = urlencode({"auth_error": "Google token response missing access_token."})
                return RedirectResponse(url=f"{target_frontend}/?{err_qs}", status_code=302)

            userinfo_res = await client.get(
                "https://openidconnect.googleapis.com/v1/userinfo",
                headers={"Authorization": f"Bearer {google_access_token}"},
            )
            if userinfo_res.status_code != 200:
                err_qs = urlencode({"auth_error": "Failed to fetch Google user profile."})
                return RedirectResponse(url=f"{target_frontend}/?{err_qs}", status_code=302)

            profile = userinfo_res.json()
    except httpx.HTTPError:
        err_qs = urlencode({"auth_error": "Network error communicating with Google OAuth."})
        return RedirectResponse(url=f"{target_frontend}/?{err_qs}", status_code=302)

    email = (profile.get("email") or "").strip()
    if not email or not profile.get("email_verified", False):
        err_qs = urlencode({"auth_error": "Google account must have a verified email address."})
        return RedirectResponse(url=f"{target_frontend}/?{err_qs}", status_code=302)

    if not _is_allowed_google_email(email, settings.google_allowed_emails):
        err_qs = urlencode({"auth_error": f"Account {email} is not authorized for this Control Plane."})
        return RedirectResponse(url=f"{target_frontend}/?{err_qs}", status_code=302)

    operator_jwt = create_operator_token(username=email)
    fragment = urlencode({"oauth_token": operator_jwt, "oauth_user": email})
    return RedirectResponse(url=f"{target_frontend}/#{fragment}", status_code=302)


@admin_router.get("/hitl")
async def list_hitl_queue(
    status_filter: str = "pending",
    db: AsyncSession = Depends(get_db),
    _: OperatorPrincipal = Depends(verify_operator_token),
):
    rows = await db.execute(
        text(
            """
            SELECT id, thread_id, tenant_id, tool_name, original_payload, edited_payload,
                   status, approved_by, approved_at, decision_reason, created_at
            FROM hitl_approvals
            WHERE (:status = 'all' OR status = :status)
            ORDER BY created_at DESC
            LIMIT 100
            """
        ),
        {"status": status_filter},
    )
    return {"items": [dict(r._mapping) for r in rows.fetchall()]}


@admin_router.post("/hitl/{approval_id}/decision")
async def decide_hitl(
    approval_id: str,
    body: HitlDecisionRequest,
    db: AsyncSession = Depends(get_db),
    operator: OperatorPrincipal = Depends(verify_operator_token),
):
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="decision must be 'approved' or 'rejected'")

    res = await db.execute(
        text(
            """
            UPDATE hitl_approvals
            SET status = :decision,
                edited_payload = COALESCE(CAST(:edited_payload AS jsonb), edited_payload),
                approved_by = :approved_by,
                approved_at = NOW(),
                decision_reason = :reason,
                updated_at = NOW()
            WHERE id = CAST(:approval_id AS uuid) AND status = 'pending'
            RETURNING id, thread_id, tenant_id, tool_name, original_payload, edited_payload
            """
        ),
        {
            "decision": body.decision,
            "edited_payload": json.dumps(body.edited_payload) if body.edited_payload else None,
            "approved_by": operator.username,
            "reason": body.reason,
            "approval_id": approval_id,
        },
    )
    row = res.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Pending HITL approval not found")

    execution_result: dict[str, Any] | None = None
    if body.decision == "approved" and row.tool_name == "create_issue_ticket":
        settings = get_settings()
        effective_payload = dict(row.edited_payload or row.original_payload or {})
        idem_key = f"hitl:{row.thread_id}"
        approval_token = hmac.new(
            settings.opspilot_api_secret.encode("utf-8"),
            idem_key.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        ticket_body = {
            **effective_payload,
            "idempotency_key": idem_key,
            "hitl_approval_token": approval_token,
            "approved_by": operator.username,
        }
        if settings.n8n_base_url:
            try:
                headers = {}
                if settings.n8n_webhook_secret:
                    headers["X-OpsPilot-Secret"] = settings.n8n_webhook_secret
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(
                        f"{settings.n8n_base_url.rstrip('/')}/webhook/opspilot-ticket-sync",
                        json=ticket_body,
                        headers=headers,
                    )
                    execution_result = {
                        "status": "dispatched_n8n",
                        "http_status": resp.status_code,
                        "ok": resp.is_success,
                    }
            except Exception as exc:
                execution_result = {"status": "dispatch_error", "error": str(exc)}
        else:
            execution_result = {"status": "queued_no_n8n_url", "idempotency_key": idem_key}

    new_event_status = "completed" if body.decision == "approved" else "rejected"
    await db.execute(
        text(
            """
            UPDATE inbound_events
            SET status = :new_status, updated_at = NOW()
            WHERE thread_id = :thread_id AND status = 'awaiting_hitl'
            """
        ),
        {"new_status": new_event_status, "thread_id": row.thread_id},
    )

    await db.execute(
        text(
            """
            INSERT INTO audit_logs (tenant_id, event_type, actor, resource, action, outcome, details)
            VALUES (:tenant_id, 'hitl_decision', :actor, :resource, :action, :outcome, CAST(:details AS jsonb))
            """
        ),
        {
            "tenant_id": row.tenant_id,
            "actor": operator.username,
            "resource": str(row.id),
            "action": f"hitl_{body.decision}",
            "outcome": body.decision,
            "details": json.dumps(
                {
                    "tool_name": row.tool_name,
                    "thread_id": row.thread_id,
                    "reason": body.reason,
                    "has_edits": body.edited_payload is not None,
                    "execution_result": execution_result,
                }
            ),
        },
    )
    await db.commit()
    return {
        "status": body.decision,
        "approval_id": str(row.id),
        "approved_by": operator.username,
        "execution_result": execution_result,
    }


@admin_router.get("/metrics")
async def get_control_plane_metrics(
    db: AsyncSession = Depends(get_db),
    _: OperatorPrincipal = Depends(verify_operator_token),
):
    events_res = await db.execute(
        text("SELECT status, COUNT(*) AS cnt FROM inbound_events GROUP BY status")
    )
    shadow_res = await db.execute(
        text(
            """
            SELECT
                COUNT(*) AS total_runs,
                COALESCE(SUM(primary_cost_usd), 0) AS primary_cost_usd,
                COALESCE(SUM(shadow_cost_usd), 0) AS shadow_cost_usd,
                COALESCE(AVG(primary_latency_ms), 0) AS avg_primary_latency_ms,
                COALESCE(AVG(shadow_latency_ms), 0) AS avg_shadow_latency_ms
            FROM shadow_eval_runs
            """
        )
    )
    budgets_res = await db.execute(text("SELECT * FROM tenant_budgets ORDER BY tenant_id"))
    return {
        "events_by_status": {r.status: r.cnt for r in events_res.fetchall()},
        "shadow_summary": dict(shadow_res.fetchone()._mapping),
        "tenant_budgets": [dict(r._mapping) for r in budgets_res.fetchall()],
    }


@admin_router.get("/shadow-runs")
async def list_shadow_runs(
    db: AsyncSession = Depends(get_db),
    _: OperatorPrincipal = Depends(verify_operator_token),
):
    rows = await db.execute(
        text("SELECT * FROM shadow_eval_runs ORDER BY created_at DESC LIMIT 50")
    )
    return {"items": [dict(r._mapping) for r in rows.fetchall()]}


@admin_router.get("/audit-logs")
async def list_audit_logs(
    db: AsyncSession = Depends(get_db),
    _: OperatorPrincipal = Depends(verify_operator_token),
):
    rows = await db.execute(
        text("SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT 100")
    )
    return {"items": [dict(r._mapping) for r in rows.fetchall()]}


@admin_router.post("/drain")
async def admin_drain_queue(
    max_jobs: int = Query(default=10, ge=1, le=50),
    time_budget_seconds: float = Query(default=20.0, ge=1.0, le=60.0),
    _: None = Depends(verify_admin_or_cron_auth),
):
    return await drain_pending_events(
        default_event_handler,
        max_jobs=max_jobs,
        time_budget_seconds=time_budget_seconds,
    )


@cron_router.api_route("/drain", methods=["GET", "POST"])
async def cron_drain_queue(
    max_jobs: int = Query(default=10, ge=1, le=50),
    time_budget_seconds: float = Query(default=20.0, ge=1.0, le=60.0),
    _: None = Depends(verify_cron_auth),
):
    return await drain_pending_events(
        default_event_handler,
        max_jobs=max_jobs,
        time_budget_seconds=time_budget_seconds,
    )
