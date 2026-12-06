"""Live End-to-End Verification for OpsPilot (Slack Q&A, Telegram Q&A, HITL Jira Triage)."""

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx
from dotenv import load_dotenv


def sign_slack(secret: str, timestamp: str, body_bytes: bytes) -> str:
    basestring = f"v0:{timestamp}:".encode("utf-8") + body_bytes
    digest = hmac.new(secret.encode("utf-8"), basestring, hashlib.sha256).hexdigest()
    return f"v0={digest}"


def sign_webhook(secret: str, body_bytes: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()


def main() -> int:
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    parser = argparse.ArgumentParser(description="Run live OpsPilot E2E tests")
    parser.add_argument("--base-url", default=os.getenv("OPSPILOT_BASE_URL", "https://opspilot-eight-xi.vercel.app"))
    parser.add_argument("--username", default=os.getenv("CONTROL_PLANE_ADMIN_USER", "admin"))
    parser.add_argument("--password", default=os.getenv("CONTROL_PLANE_ADMIN_PASSWORD", ""))
    parser.add_argument("--slack-team-id", default="T0C1L21R0CU")
    parser.add_argument("--slack-channel", default=os.getenv("E2E_SLACK_CHANNEL", "C_E2E_TEST"))
    parser.add_argument("--telegram-chat-id", type=int, default=int(os.getenv("E2E_TELEGRAM_CHAT_ID", "0")))
    args = parser.parse_args()

    if not args.password:
        print("ERROR: CONTROL_PLANE_ADMIN_PASSWORD is required", file=sys.stderr)
        return 1

    base = args.base_url.rstrip("/")
    slack_secret = os.getenv("SLACK_SIGNING_SECRET", "")
    tg_secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    api_secret = os.getenv("OPSPILOT_API_SECRET", "")
    run_id = uuid.uuid4().hex[:8]

    with httpx.Client(timeout=45.0) as client:
        # 0. Health & Auth
        health = client.get(f"{base}/health")
        health.raise_for_status()
        print(f"[HEALTH] {health.json()}")

        auth = client.post(
            f"{base}/auth/token",
            json={"username": args.username, "password": args.password},
        )
        auth.raise_for_status()
        token = auth.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        print("[AUTH] Operator JWT acquired.")

        # 1. Slack Q&A E2E
        ts = str(int(time.time()))
        slack_event_id = f"EvE2E{run_id}"
        slack_payload = {
            "type": "event_callback",
            "team_id": args.slack_team_id,
            "event_id": slack_event_id,
            "event": {
                "type": "app_mention",
                "user": "U_E2E_TEST",
                "channel": args.slack_channel,
                "ts": f"{ts}.000100",
                "text": f"How do I promote a Redis replica during sentinel failover? (ref:{run_id})",
            },
        }
        slack_bytes = json.dumps(slack_payload).encode("utf-8")
        slack_headers = {"Content-Type": "application/json"}
        if slack_secret:
            slack_headers["X-Slack-Request-Timestamp"] = ts
            slack_headers["X-Slack-Signature"] = sign_slack(slack_secret, ts, slack_bytes)
        r_slack = client.post(f"{base}/ingest/slack", content=slack_bytes, headers=slack_headers)
        print(f"[SLACK INGEST] {r_slack.status_code} {r_slack.json()}")
        assert r_slack.status_code == 202 and r_slack.json().get("accepted")

        # 2. Telegram Q&A E2E
        tg_update_id = int(time.time() * 100) % 1_000_000_000
        tg_payload = {
            "update_id": tg_update_id,
            "message": {
                "message_id": 9001,
                "chat": {"id": args.telegram_chat_id},
                "text": f"What is the SLA for acknowledging Slack Events API webhooks? (ref:{run_id})",
            },
        }
        tg_headers = {}
        if tg_secret:
            tg_headers["X-Telegram-Bot-Api-Secret-Token"] = tg_secret
        r_tg = client.post(f"{base}/ingest/telegram", json=tg_payload, headers=tg_headers)
        print(f"[TELEGRAM INGEST] {r_tg.status_code} {r_tg.json()}")
        assert r_tg.status_code == 202 and r_tg.json().get("accepted")

        # 3. Incident Triage -> HITL -> Jira E2E
        triage_ext_id = f"e2e-inc-{run_id}"
        triage_payload = {
            "external_event_id": triage_ext_id,
            "tenant_id": "default",
            "text": f"Outage alert: Checkout API returning 502 bad gateway [ref:{run_id}], open a Jira incident ticket.",
            "metadata": {"source": "e2e_live_test", "run_id": run_id},
        }
        triage_bytes = json.dumps(triage_payload).encode("utf-8")
        triage_headers = {"Content-Type": "application/json"}
        if api_secret:
            triage_headers["X-OpsPilot-Signature"] = sign_webhook(api_secret, triage_bytes)
        r_triage = client.post(f"{base}/ingest/webhook", content=triage_bytes, headers=triage_headers)
        print(f"[TRIAGE INGEST] {r_triage.status_code} {r_triage.json()}")
        assert r_triage.status_code == 202 and r_triage.json().get("accepted")

        # 4. Drain queue
        drain_resp = client.post(f"{base}/admin/drain?max_jobs=10&time_budget_seconds=30", headers=headers)
        drain_resp.raise_for_status()
        print(f"[DRAIN] {drain_resp.json()}")

        # 5. Locate pending HITL approval (poll briefly in case a concurrent drain is finishing)
        target = None
        items = []
        for _ in range(5):
            hitl_list = client.get(f"{base}/admin/hitl?status_filter=pending", headers=headers)
            hitl_list.raise_for_status()
            items = hitl_list.json().get("items", [])
            target = next(
                (item for item in items if run_id in json.dumps(item.get("original_payload", {}))),
                None,
            )
            if target:
                break
            time.sleep(3)
        if not target:
            print(f"[FAIL] Could not find pending HITL item for run_id={run_id}. Items: {len(items)}", file=sys.stderr)
            return 1

        approval_id = target["id"]
        print(f"[HITL FOUND] id={approval_id} tool={target['tool_name']}")
        decide_resp = client.post(
            f"{base}/admin/hitl/{approval_id}/decision",
            headers=headers,
            json={"decision": "approved", "reason": f"Live E2E verification {run_id}"},
        )
        decide_resp.raise_for_status()
        decide_data = decide_resp.json()
        print(f"[HITL APPROVED] {decide_data}")

        # 6. Check audit logs for channel replies & HITL decision
        logs_resp = client.get(f"{base}/admin/audit-logs", headers=headers)
        logs_resp.raise_for_status()
        logs = logs_resp.json().get("items", [])
        recent_types = [(l["event_type"], l["action"], l["outcome"]) for l in logs[:10]]
        print(f"[AUDIT LOGS (top 10)] {recent_types}")

    print("\nLive E2E tests completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
