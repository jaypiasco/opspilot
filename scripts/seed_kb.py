"""Seed sample operational runbooks and SOPs into OpsPilot /kb/ingest."""

import argparse
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

SAMPLE_DOCS = [
    {
        "doc_key": "runbook-redis-failover",
        "title": "Redis Sentinel Failover & Replica Promotion Runbook",
        "doc_type": "runbook",
        "content": (
            "# Redis Sentinel Failover & Replica Promotion\n\n"
            "When the primary Redis node becomes unreachable, Sentinel quorum (minimum 2 of 3 sentinels) "
            "initiates automatic failover. To manually promote a healthy replica during an incident:\n"
            "1. Connect to any Sentinel node: `redis-cli -p 26379`.\n"
            "2. Verify replica lag and offset with `SENTINEL replicas mymaster`.\n"
            "3. Trigger promotion: `SENTINEL FAILOVER mymaster`.\n"
            "4. Confirm the new primary with `SENTINEL get-master-addr-by-name mymaster`.\n"
            "5. Verify application reconnects within 15 seconds and check error rates in Grafana."
        ),
    },
    {
        "doc_key": "sop-webhook-sla",
        "title": "Slack & Telegram Webhook Acknowledgement SLA",
        "doc_type": "sop",
        "content": (
            "# Webhook Acknowledgement SLA\n\n"
            "Slack Events API requires an HTTP 2xx acknowledgement within 3 seconds (`<3s` SLA) or Slack "
            "marks the delivery as failed and retries with `X-Slack-Retry-Num`. OpsPilot enforces non-blocking "
            "ingestion: `/ingest/slack` and `/ingest/telegram` validate cryptographic signatures, sanitize PII, "
            "persist to `inbound_events` with `status='pending'`, and immediately return HTTP 202 Accepted."
        ),
    },
    {
        "doc_key": "sec-pii-sanitization",
        "title": "PII & Secret Masking Before LLM Calls",
        "doc_type": "security",
        "content": (
            "# PII & Secret Sanitization Policy\n\n"
            "All untrusted inbound signals pass through `sanitize_pii` before persistence or LLM inference. "
            "Emails, phone numbers, SSNs, bearer tokens, AWS keys, and Slack/Stripe/OpenAI/Gemini API keys "
            "are masked with deterministic placeholders such as `[REDACTED_EMAIL]` and `[REDACTED_API_KEY]`. "
            "Redaction counts are recorded in `inbound_events.redaction_summary` and `audit_logs`."
        ),
    },
    {
        "doc_key": "brand-voice-guide",
        "title": "OpsPilot Executive Digest Brand Voice Guide",
        "doc_type": "sop",
        "content": (
            "# OpsPilot Brand Voice Guideline\n\n"
            "Executive digests and operational briefs must be clear, factual, and non-hyped. "
            "Always lead with impact and metrics, cite verified `[doc_key:chunk_id]` sources, "
            "avoid marketing superlatives or placeholders like `TODO`, and keep summaries concise."
        ),
    },
    {
        "doc_key": "sec-token-rotation",
        "title": "Compromised Jira & SaaS API Token Rotation",
        "doc_type": "security",
        "content": (
            "# Compromised Jira API Token Rotation\n\n"
            "If a Jira API token is suspected compromised:\n"
            "1. Immediately revoke the token in Atlassian Account Security (id.atlassian.com).\n"
            "2. Generate a new scoped API token and update `JIRA_API_TOKEN` in n8n credentials and Vercel env vars.\n"
            "3. Trigger a test ticket sync via HITL approval to confirm n8n Jira node connectivity.\n"
            "4. Audit `audit_logs` for any unauthorized `create_issue_ticket` executions during the exposure window."
        ),
    },
    {
        "doc_key": "inc-402-checkout-502",
        "title": "Postmortem INC-402: Checkout API 502 Bad Gateway",
        "doc_type": "postmortem",
        "content": (
            "# Incident INC-402: Checkout API 502 Bad Gateway\n\n"
            "Root cause: An upstream deployment misconfigured the gunicorn worker timeout to 5s while "
            "payment gateway calls averaged 6.2s under peak load, causing nginx to return 502 Bad Gateway.\n"
            "Remediation: Restored worker timeout to 30s, enabled circuit breaking on payment retries, "
            "and added synthetic 502 alerting to trigger OpsPilot Jira triage."
        ),
    },
    {
        "doc_key": "inc-388-pgbouncer",
        "title": "Postmortem INC-388: PgBouncer Connection Pool Exhaustion",
        "doc_type": "postmortem",
        "content": (
            "# Incident INC-388: PgBouncer Connection Pool Exhaustion\n\n"
            "Root cause: Serverless API functions opened session-mode connections without `statement_cache_size=0` "
            "and held idle transactions during slow external HTTP calls, exhausting PgBouncer `max_client_conn`.\n"
            "Mitigation: Switched to transaction pooling (`pool_mode=transaction`), disabled prepared statement "
            "caching in asyncpg, and bounded SQLAlchemy pool sizes in serverless mode."
        ),
    },
    {
        "doc_key": "arch-langgraph-hitl",
        "title": "LangGraph HITL Interrupts & Checkpoint Persistence",
        "doc_type": "architecture",
        "content": (
            "# LangGraph HITL Interrupt Architecture\n\n"
            "Mutating actions such as `create_issue_ticket` and `draft_cms_post` are gated behind "
            "`hitl_interrupt_node`, which invokes `langgraph.types.interrupt(...)`. "
            "When interrupted, `run_opspilot_event` persists a `pending` record in `hitl_approvals` and "
            "marks `inbound_events.status = 'awaiting_hitl'`. Operators approve or reject in the Control Plane, "
            "which signs an HMAC `hitl_approval_token` and dispatches execution to n8n/MCP."
        ),
    },
    {
        "doc_key": "arch-rag-rbac",
        "title": "Tenant Isolation & RBAC in pgvector Hybrid Search",
        "doc_type": "architecture",
        "content": (
            "# SQL-Level Tenant Isolation & RBAC\n\n"
            "Every `hybrid_search` query enforces `tenant_id = :tenant_id AND is_active = TRUE "
            "AND role_scope && :role_scopes` directly in the PostgreSQL WHERE clause for both dense "
            "pgvector cosine similarity and sparse BM25/FTS (`tsvector`) CTEs before Reciprocal Rank Fusion (RRF)."
        ),
    },
    {
        "doc_key": "runbook-worker-dlq",
        "title": "Recovering Stuck Jobs & DLQ Entries in inbound_events",
        "doc_type": "runbook",
        "content": (
            "# Worker DLQ & Stuck Job Recovery\n\n"
            "Jobs in `inbound_events` are claimed atomically via `FOR UPDATE SKIP LOCKED`. "
            "If a worker crashes, jobs stuck in `processing` with `locked_at < NOW() - INTERVAL '5 minutes'` "
            "are automatically reclaimed. After 5 failed attempts (`attempts >= 5`), jobs move to `status='dlq'`. "
            "To replay a DLQ job after fixing the root cause, reset `status='pending', attempts=0, last_error=NULL` "
            "and trigger `POST /admin/drain`."
        ),
    },
    {
        "doc_key": "sop-tenant-budgets",
        "title": "Tenant Daily Token & USD Budget Caps",
        "doc_type": "sop",
        "content": (
            "# Tenant Budget Caps SOP\n\n"
            "Each tenant in `tenant_budgets` defaults to a daily cap of 250,000 tokens and $5.00 USD "
            "(`daily_usd_cap = 5.0`), auto-resetting at UTC midnight (`budget_date < CURRENT_DATE`). "
            "If a tenant exceeds its cap, `worker.py` marks new events `failed` with "
            "'Tenant daily budget cap exceeded' until the next UTC day or an admin cap increase."
        ),
    },
    {
        "doc_key": "runbook-n8n-dlq",
        "title": "n8n Dead-Letter Error Branches & Telegram Alerting",
        "doc_type": "runbook",
        "content": (
            "# n8n Dead-Letter Error Branch Configuration\n\n"
            "Every mutating n8n node (such as `Create Jira Issue` in `opspilot-ticket-sync-dlq`) "
            "uses `onError: continueErrorOutput` (main[1]) routed to `DLQ Error Alert (Telegram)`. "
            "On Jira API failure, n8n sends a `DLQ ALERT` with the `idempotency_key` so on-call engineers "
            "can inspect the failed execution in n8n and replay safely."
        ),
    },
    {
        "doc_key": "sec-mcp-rbac",
        "title": "FastMCP Tool RBAC Scopes & SQL Allowlist",
        "doc_type": "security",
        "content": (
            "# FastMCP RBAC & Read-Only SQL Allowlist\n\n"
            "The `query_metrics_sql` MCP tool enforces `metrics:read` scope and restricts queries to an "
            "explicit allowlist of three tables: `inbound_events`, `shadow_eval_runs`, and `tenant_budgets`. "
            "Any DML/DDL keywords (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `TRUNCATE`) are rejected."
        ),
    },
    {
        "doc_key": "arch-rag-lifecycle",
        "title": "Atomic Document Versioning & Chunk Supersession",
        "doc_type": "architecture",
        "content": (
            "# Atomic Document Lifecycle Versioning\n\n"
            "When `/kb/ingest` receives a document with an existing `(tenant_id, doc_key)`: "
            "if `content_hash` (SHA-256) matches the active version, ingestion is skipped (`skipped_unchanged=True`). "
            "If content changed, the prior `documents` and `document_chunks` rows are marked `is_active = FALSE` "
            "and a new version (`version + 1`) is inserted atomically in the same transaction."
        ),
    },
    {
        "doc_key": "sop-content-critic",
        "title": "Content Generator + Critic Loop Limits",
        "doc_type": "sop",
        "content": (
            "# Content Critic Loop SOP\n\n"
            "Content generation routes through `content_generator` and `content_critic`, capped at "
            "`max_critic_loops = 3` iterations to prevent infinite loops. Drafts shorter than 20 characters "
            "or containing `TODO` placeholders fail critique and are revised with concrete facts."
        ),
    },
    {
        "doc_key": "sec-webhook-signatures",
        "title": "Slack & Telegram Webhook Signature Verification",
        "doc_type": "security",
        "content": (
            "# Webhook Signature Verification\n\n"
            "Slack requests must include `X-Slack-Request-Timestamp` (within 5 minutes) and `X-Slack-Signature` "
            "(`v0=<HMAC-SHA256>` over `v0:{timestamp}:{raw_body}` using `SLACK_SIGNING_SECRET`). "
            "Telegram webhooks must include `X-Telegram-Bot-Api-Secret-Token` matching `TELEGRAM_WEBHOOK_SECRET`."
        ),
    },
    {
        "doc_key": "runbook-n8n-deploy",
        "title": "Zero-Downtime n8n Workflow Deployment",
        "doc_type": "runbook",
        "content": (
            "# Zero-Downtime n8n Workflow Deployment\n\n"
            "To deploy an updated n8n workflow without dropping webhooks: export the JSON, validate node "
            "credentials and webhook paths (`opspilot-ticket-sync`, `opspilot-cms-draft`), update the workflow "
            "in n8n, and publish/activate atomically while keeping idempotency keys enabled on downstream Jira/CMS calls."
        ),
    },
    {
        "doc_key": "sop-idempotency",
        "title": "Handling Duplicate Webhook Deliveries & Slack Retries",
        "doc_type": "sop",
        "content": (
            "# Webhook Idempotency SOP\n\n"
            "Slack and Telegram may retry webhook deliveries. OpsPilot computes `idempotency_key = '{source}:{external_event_id}'` "
            "and inserts into `inbound_events` with `ON CONFLICT (idempotency_key) DO NOTHING`. "
            "Duplicate deliveries return HTTP 202 with `duplicate=true` without re-triggering LLM or Jira workflows."
        ),
    },
    {
        "doc_key": "sop-qa-escalation",
        "title": "RAG Low-Confidence Escalation Policy",
        "doc_type": "sop",
        "content": (
            "# RAG Escalation Policy\n\n"
            "When `hybrid_search` returns zero grounded chunks above the similarity threshold for a user question, "
            "`qa_node` routes to `escalate` and responds: "
            "'Escalating to human support: no grounded runbook chunks matched with sufficient confidence.' "
            "OpsPilot never hallucinates operational procedures when no runbook evidence exists."
        ),
    },
]


def main() -> int:
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    parser = argparse.ArgumentParser(description="Seed sample runbooks/SOPs into OpsPilot /kb/ingest")
    parser.add_argument("--base-url", default=os.getenv("OPSPILOT_BASE_URL", "https://opspilot-eight-xi.vercel.app"))
    parser.add_argument("--username", default=os.getenv("CONTROL_PLANE_ADMIN_USER", "admin"))
    parser.add_argument("--password", default=os.getenv("CONTROL_PLANE_ADMIN_PASSWORD", ""))
    parser.add_argument("--tenants", nargs="+", default=["default", "T0C1L21R0CU"])
    args = parser.parse_args()

    if not args.password:
        print("ERROR: CONTROL_PLANE_ADMIN_PASSWORD is required (env or --password)", file=sys.stderr)
        return 1

    base = args.base_url.rstrip("/")
    with httpx.Client(timeout=30.0) as client:
        auth_resp = client.post(
            f"{base}/auth/token",
            json={"username": args.username, "password": args.password},
        )
        if auth_resp.status_code != 200:
            print(f"Auth failed ({auth_resp.status_code}): {auth_resp.text}", file=sys.stderr)
            return 1
        token = auth_resp.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        for tenant_id in args.tenants:
            print(f"\n=== Seeding {len(SAMPLE_DOCS)} documents into tenant '{tenant_id}' ===")
            for doc in SAMPLE_DOCS:
                resp = client.post(
                    f"{base}/kb/ingest",
                    headers=headers,
                    json={**doc, "tenant_id": tenant_id, "role_scope": ["default"]},
                )
                if resp.status_code != 200:
                    print(f"  [FAIL] {doc['doc_key']} -> {resp.status_code}: {resp.text}", file=sys.stderr)
                    return 1
                data = resp.json()
                status_label = "skipped (unchanged)" if data.get("skipped_unchanged") else f"v{data.get('version')} ({data.get('chunks_created')} chunks)"
                print(f"  [OK] {doc['doc_key']}: {status_label}")

            search_resp = client.post(
                f"{base}/kb/search",
                json={
                    "tenant_id": tenant_id,
                    "query": "How do I promote a Redis replica during sentinel failover?",
                    "role_scopes": ["default"],
                    "top_k": 3,
                },
            )
            search_resp.raise_for_status()
            hits = [r["doc_key"] for r in search_resp.json().get("results", [])]
            print(f"  [SEARCH CHECK] top hits for Redis failover in '{tenant_id}': {hits}")

    print("\nKB seeding completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
