import hmac
import json
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.config import get_settings
from packages.core.db import get_db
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


@auth_router.post("/token", response_model=LoginResponse)
async def login_for_token(body: LoginRequest):
    settings = get_settings()
    user_ok = hmac.compare_digest(body.username, settings.control_plane_admin_user)
    pass_ok = hmac.compare_digest(body.password, settings.control_plane_admin_password)
    if not (user_ok and pass_ok):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    return LoginResponse(
        access_token=create_operator_token(body.username),
        username=body.username,
    )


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
                }
            ),
        },
    )
    await db.commit()
    return {"status": body.decision, "approval_id": str(row.id), "approved_by": operator.username}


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
