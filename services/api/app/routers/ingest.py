import hashlib
import hmac
import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.config import get_settings
from packages.core.db import get_db, is_serverless
from services.api.app.security.injection_guard import check_and_harden_input
from services.api.app.security.pii import sanitize_pii
from services.api.app.security.signatures import (
    verify_hmac_signature,
    verify_slack_signature,
    verify_telegram_secret,
)

router = APIRouter(prefix="/ingest", tags=["ingestion"])


class GenericSignalPayload(BaseModel):
    external_event_id: str
    tenant_id: str = "default"
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class EmailSignalPayload(BaseModel):
    message_id: str
    tenant_id: str = "default"
    sender: str
    subject: str
    body: str


class IngestAckResponse(BaseModel):
    accepted: bool
    duplicate: bool = False
    blocked: bool = False
    idempotency_key: str
    redaction_summary: dict[str, int] = Field(default_factory=dict)
    injection_score: float = 0.0


async def _enqueue_sanitized_signal(
    db: AsyncSession,
    *,
    source: str,
    external_event_id: str,
    tenant_id: str,
    raw_text: str,
    metadata: dict[str, Any],
) -> IngestAckResponse:
    idempotency_key = f"{source}:{external_event_id}"
    raw_sha256 = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

    pii_res = sanitize_pii(raw_text)
    inj_res = check_and_harden_input(
        pii_res.sanitized_text,
        source=source,
        tenant_id=tenant_id,
    )
    event_status = "blocked" if inj_res.is_blocked else "pending"

    insert_sql = text(
        """
        INSERT INTO inbound_events (
            idempotency_key, tenant_id, source, status,
            raw_sha256, sanitized_text, redaction_summary,
            injection_score, metadata
        )
        VALUES (
            :idempotency_key, :tenant_id, :source, :status,
            :raw_sha256, :sanitized_text, CAST(:redaction_summary AS jsonb),
            :injection_score, CAST(:metadata AS jsonb)
        )
        ON CONFLICT (idempotency_key) DO NOTHING
        RETURNING id
        """
    )
    res = await db.execute(
        insert_sql,
        {
            "idempotency_key": idempotency_key,
            "tenant_id": tenant_id,
            "source": source,
            "status": event_status,
            "raw_sha256": raw_sha256,
            "sanitized_text": inj_res.hardened_text,
            "redaction_summary": json.dumps(pii_res.redaction_summary),
            "injection_score": inj_res.score,
            "metadata": json.dumps(metadata),
        },
    )
    inserted = res.fetchone()

    if inserted is None:
        await db.commit()
        return IngestAckResponse(
            accepted=True,
            duplicate=True,
            idempotency_key=idempotency_key,
        )

    if inj_res.is_blocked or pii_res.total_redactions > 0:
        await db.execute(
            text(
                """
                INSERT INTO audit_logs (tenant_id, event_type, actor, resource, action, outcome, details)
                VALUES (:tenant_id, :event_type, :actor, :resource, :action, :outcome, CAST(:details AS jsonb))
                """
            ),
            {
                "tenant_id": tenant_id,
                "event_type": "security_gate",
                "actor": source,
                "resource": idempotency_key,
                "action": "ingest_sanitize",
                "outcome": "blocked" if inj_res.is_blocked else "redacted",
                "details": json.dumps(
                    {
                        "redaction_summary": pii_res.redaction_summary,
                        "injection_score": inj_res.score,
                        "matched_rules": inj_res.matched_rules,
                    }
                ),
            },
        )

    await db.commit()
    return IngestAckResponse(
        accepted=not inj_res.is_blocked,
        duplicate=False,
        blocked=inj_res.is_blocked,
        idempotency_key=idempotency_key,
        redaction_summary=pii_res.redaction_summary,
        injection_score=inj_res.score,
    )


async def _ack_slack_reaction(bot_token: str, channel: str, ts: str) -> None:
    """Add an immediate :eyes: reaction on Slack so users know the message was received."""
    try:
        import httpx

        async with httpx.AsyncClient(timeout=1.5) as client:
            await client.post(
                "https://slack.com/api/reactions.add",
                headers={"Authorization": f"Bearer {bot_token}"},
                json={"channel": channel, "timestamp": ts, "name": "eyes"},
            )
    except Exception:
        pass


@router.post("/slack", status_code=status.HTTP_202_ACCEPTED)
async def ingest_slack(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_slack_request_timestamp: str | None = Header(default=None),
    x_slack_signature: str | None = Header(default=None),
):
    raw_body = await request.body()
    settings = get_settings()

    if settings.slack_signing_secret and not verify_slack_signature(
        settings.slack_signing_secret,
        x_slack_request_timestamp or "",
        raw_body,
        x_slack_signature or "",
    ):
        raise HTTPException(status_code=401, detail="Invalid Slack signature")

    payload = json.loads(raw_body.decode("utf-8"))
    if payload.get("type") == "url_verification":
        return JSONResponse(content={"challenge": payload.get("challenge")}, status_code=200)

    event = payload.get("event", {})
    if event.get("bot_id"):
        return {"accepted": True, "ignored": "bot_message"}

    event_id = payload.get("event_id") or event.get("client_msg_id") or event.get("ts", "unknown")
    tenant_id = payload.get("team_id", "default")
    channel = event.get("channel")
    ts = event.get("ts")
    if settings.slack_bot_token and channel and ts:
        asyncio.create_task(_ack_slack_reaction(settings.slack_bot_token, channel, ts))
    return await _enqueue_sanitized_signal(
        db,
        source="slack",
        external_event_id=str(event_id),
        tenant_id=tenant_id,
        raw_text=event.get("text", ""),
        metadata={
            "channel": event.get("channel"),
            "user": event.get("user"),
            "thread_ts": event.get("thread_ts") or event.get("ts"),
        },
    )


@router.post("/telegram", status_code=status.HTTP_202_ACCEPTED)
async def ingest_telegram(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    settings = get_settings()
    if settings.telegram_webhook_secret and not verify_telegram_secret(
        settings.telegram_webhook_secret,
        x_telegram_bot_api_secret_token,
    ):
        raise HTTPException(status_code=401, detail="Invalid Telegram secret token")

    payload = await request.json()
    msg = payload.get("message") or payload.get("edited_message") or {}
    update_id = payload.get("update_id", "unknown")
    return await _enqueue_sanitized_signal(
        db,
        source="telegram",
        external_event_id=str(update_id),
        tenant_id="default",
        raw_text=msg.get("text", ""),
        metadata={
            "chat_id": msg.get("chat", {}).get("id"),
            "message_id": msg.get("message_id"),
        },
    )


def _extract_discord_option_values(options: Any) -> list[str]:
    """Iteratively extract scalar option values from Discord application command options."""
    if not isinstance(options, list):
        return []
    values: list[str] = []
    stack: list[Any] = list(reversed(options))
    seen: set[int] = {id(options)}
    while stack:
        opt = stack.pop()
        if not isinstance(opt, dict):
            continue
        opt_id = id(opt)
        if opt_id in seen:
            continue
        seen.add(opt_id)
        if "value" in opt and opt["value"] is not None:
            values.append(str(opt["value"]))
        nested = opt.get("options")
        if isinstance(nested, list):
            nested_id = id(nested)
            if nested_id not in seen:
                seen.add(nested_id)
                stack.extend(reversed(nested))
    return values


@router.post("/discord", status_code=status.HTTP_202_ACCEPTED)
async def ingest_discord(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_discord_secret: str | None = Header(default=None),
    x_opspilot_secret: str | None = Header(default=None),
):
    settings = get_settings()
    secret = getattr(settings, "discord_webhook_secret", "")
    if secret:
        provided = x_discord_secret if x_discord_secret is not None else x_opspilot_secret
        if not provided or not hmac.compare_digest(secret, provided):
            raise HTTPException(status_code=401, detail="Invalid Discord webhook secret")

    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    if payload.get("type") == 1:
        return JSONResponse(content={"type": 1}, status_code=200)

    member = payload.get("member")
    member_user = member.get("user") if isinstance(member, dict) else None
    raw_user = payload.get("author") or member_user or payload.get("user") or {}
    user = raw_user if isinstance(raw_user, dict) else {}
    if user.get("bot") is True:
        return {"accepted": True, "ignored": "bot_message"}

    external_event_id = str(
        payload.get("id") or payload.get("message_id") or payload.get("interaction_id") or "unknown"
    )
    tenant_id = str(payload.get("tenant_id") or payload.get("guild_id") or "default")

    raw_text = payload.get("content") or payload.get("text") or ""
    if not raw_text and payload.get("type") == 2:
        data = payload.get("data")
        options = data.get("options") if isinstance(data, dict) else []
        extracted = _extract_discord_option_values(options or [])
        raw_text = " ".join(extracted)

    metadata = {
        "channel_id": payload.get("channel_id"),
        "guild_id": payload.get("guild_id"),
        "author_id": user.get("id"),
        "username": user.get("username"),
        "message_id": payload.get("id") or payload.get("message_id"),
    }
    return await _enqueue_sanitized_signal(
        db,
        source="discord",
        external_event_id=external_event_id,
        tenant_id=tenant_id,
        raw_text=str(raw_text),
        metadata=metadata,
    )


@router.post("/email", status_code=status.HTTP_202_ACCEPTED)
async def ingest_email(
    payload: EmailSignalPayload,
    db: AsyncSession = Depends(get_db),
):
    raw_text = f"Subject: {payload.subject}\nFrom: {payload.sender}\n\n{payload.body}"
    return await _enqueue_sanitized_signal(
        db,
        source="email",
        external_event_id=payload.message_id,
        tenant_id=payload.tenant_id,
        raw_text=raw_text,
        metadata={"subject": payload.subject},
    )


@router.post("/webhook", status_code=status.HTTP_202_ACCEPTED)
async def ingest_webhook(
    request: Request,
    payload: GenericSignalPayload,
    db: AsyncSession = Depends(get_db),
    x_opspilot_signature: str | None = Header(default=None),
):
    settings = get_settings()
    raw_body = await request.body()
    if settings.opspilot_api_secret and x_opspilot_signature is not None:
        if not verify_hmac_signature(settings.opspilot_api_secret, raw_body, x_opspilot_signature):
            raise HTTPException(status_code=401, detail="Invalid webhook HMAC signature")

    return await _enqueue_sanitized_signal(
        db,
        source="webhook",
        external_event_id=payload.external_event_id,
        tenant_id=payload.tenant_id,
        raw_text=payload.text,
        metadata=payload.metadata,
    )


@router.post("/cron/digest", status_code=status.HTTP_202_ACCEPTED)
async def trigger_digest(
    tenant_id: str = "default",
    period: str = "daily",
    db: AsyncSession = Depends(get_db),
    authorization: str | None = Header(default=None),
    x_opspilot_secret: str | None = Header(default=None),
):
    import datetime

    settings = get_settings()
    if is_serverless() or settings.cron_secret or x_opspilot_secret is not None:
        bearer_ok = bool(
            settings.cron_secret
            and authorization
            and authorization.startswith("Bearer ")
            and hmac.compare_digest(authorization[7:], settings.cron_secret)
        )
        secret_ok = bool(
            settings.opspilot_api_secret
            and x_opspilot_secret
            and hmac.compare_digest(x_opspilot_secret, settings.opspilot_api_secret)
        )
        if not (bearer_ok or secret_ok):
            raise HTTPException(status_code=401, detail="Unauthorized cron trigger")

    bucket = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d-%H")
    return await _enqueue_sanitized_signal(
        db,
        source="cron",
        external_event_id=f"digest:{tenant_id}:{period}:{bucket}",
        tenant_id=tenant_id,
        raw_text=f"Generate {period} executive operations digest for tenant {tenant_id}.",
        metadata={"period": period},
    )
