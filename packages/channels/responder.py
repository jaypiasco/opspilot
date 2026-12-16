import logging
from typing import Any

import httpx

from packages.core.config import get_settings

logger = logging.getLogger("opspilot.channels")


def _clean_source_label(raw: str) -> str:
    s = raw.strip()
    if s.startswith("<https://") or s.startswith("<http://"):
        return s
    if ":" in s and not s.startswith(("http://", "https://")):
        s = s.split(":", 1)[0]
    return f"`{s}`" if s else ""


def _format_reply_text(answer: str, citations: list[str] | None = None) -> str:
    text = (answer or "").strip()
    if citations:
        cleaned = [c for c in (_clean_source_label(item) for item in citations) if c]
        unique = list(dict.fromkeys(cleaned))
        if unique:
            text = f"{text}\n\nSources: " + ", ".join(unique[:5])
    return text


async def dispatch_channel_reply(
    *,
    source: str,
    metadata: dict[str, Any] | None,
    answer: str,
    citations: list[str] | None = None,
) -> dict[str, Any]:
    """Send a grounded OpsPilot answer back to the originating Slack or Telegram channel."""
    meta = metadata or {}
    settings = get_settings()
    text = _format_reply_text(answer, citations)
    if not text:
        return {"sent": False, "reason": "empty_answer"}

    if source == "slack":
        channel = meta.get("channel")
        if not settings.slack_bot_token or not channel:
            return {"sent": False, "reason": "missing_slack_token_or_channel"}
        payload: dict[str, Any] = {"channel": channel, "text": text}
        if meta.get("thread_ts"):
            payload["thread_ts"] = meta["thread_ts"]
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    "https://slack.com/api/chat.postMessage",
                    headers={"Authorization": f"Bearer {settings.slack_bot_token}"},
                    json=payload,
                )
                data = resp.json()
                return {
                    "sent": bool(data.get("ok")),
                    "channel": channel,
                    "ts": data.get("ts"),
                    "error": data.get("error"),
                }
        except Exception as exc:
            logger.warning("Slack reply dispatch failed: %s", exc)
            return {"sent": False, "channel": channel, "error": str(exc)}

    if source == "telegram":
        chat_id = meta.get("chat_id")
        if not settings.telegram_bot_token or not chat_id:
            return {"sent": False, "reason": "missing_telegram_token_or_chat_id"}
        payload = {"chat_id": chat_id, "text": text}
        if meta.get("message_id"):
            payload["reply_to_message_id"] = meta["message_id"]
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
                    json=payload,
                )
                data = resp.json()
                return {
                    "sent": bool(data.get("ok")),
                    "chat_id": chat_id,
                    "error": data.get("description") if not data.get("ok") else None,
                }
        except Exception as exc:
            logger.warning("Telegram reply dispatch failed: %s", exc)
            return {"sent": False, "chat_id": chat_id, "error": str(exc)}

    return {"sent": False, "reason": f"unsupported_source:{source}"}
