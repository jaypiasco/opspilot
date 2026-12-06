import json
from pathlib import Path

from packages.agents.graph import classify_route
from packages.rag.retriever import in_memory_hybrid_search
from services.api.app.security.injection_guard import check_and_harden_input

DATASETS_DIR = Path(__file__).parent / "datasets"

# Representative knowledge corpus matching the 35 golden queries
_CORPUS = [
    {"chunk_id": "1", "doc_key": "runbook-redis-failover", "content": "Promote a Redis replica during sentinel failover using SENTINEL FAILOVER mymaster."},
    {"chunk_id": "2", "doc_key": "sop-webhook-sla", "content": "SLA for acknowledging Slack Events API webhooks is under 3 seconds via 202 Accepted."},
    {"chunk_id": "3", "doc_key": "sec-pii-sanitization", "content": "API keys and emails are masked by Presidio and regex before LLM calls or logs."},
    {"chunk_id": "4", "doc_key": "brand-voice-guide", "content": "Brand voice guideline for OpsPilot executive digests and outage postmortems: clear, factual, non-hyped tone policy."},
    {"chunk_id": "5", "doc_key": "sec-token-rotation", "content": "Rotate compromised Jira API tokens in Atlassian security settings and update .env."},
    {"chunk_id": "6", "doc_key": "inc-402-checkout-502", "content": "INC-402 checkout API returned 502 bad gateway due to upstream TLS handshake timeout."},
    {"chunk_id": "7", "doc_key": "arch-langgraph-hitl", "content": "LangGraph PostgresSaver persists HITL interrupts across restarts using thread_id checkpoints."},
    {"chunk_id": "8", "doc_key": "arch-rag-rbac", "content": "SQL predicates tenant_id and role_scope enforce tenant isolation in pgvector search."},
    {"chunk_id": "9", "doc_key": "runbook-worker-dlq", "content": "Recover stuck jobs in inbound_events; retry limit is 5 attempts before moving to DLQ."},
    {"chunk_id": "10", "doc_key": "sop-tenant-budgets", "content": "Default daily USD budget cap per tenant is 10.0 USD and max_requests_per_min is 60."},
    {"chunk_id": "11", "doc_key": "runbook-n8n-dlq", "content": "Configure n8n dead-letter error branches using onError continueErrorOutput and Telegram alerts."},
    {"chunk_id": "12", "doc_key": "sec-mcp-rbac", "content": "Tables allowlisted for query_metrics_sql: inbound_events, shadow_eval_runs, tenant_budgets. agent_reader has kb:read and metrics:read scopes."},
    {"chunk_id": "13", "doc_key": "arch-rag-lifecycle", "content": "Atomic document versioning supersedes old SOP chunks and purges stale chunks by setting is_active=false."},
    {"chunk_id": "14", "doc_key": "sop-content-critic", "content": "Maximum number of critic loops in content generation is 3."},
    {"chunk_id": "15", "doc_key": "sec-webhook-signatures", "content": "Verify X-Slack-Signature HMAC-SHA256 headers and X-Telegram-Bot-Api-Secret-Token for Telegram."},
    {"chunk_id": "16", "doc_key": "inc-388-pgbouncer", "content": "INC-388 PgBouncer connection pool exhaustion caused by unclosed asyncpg sessions."},
    {"chunk_id": "17", "doc_key": "runbook-n8n-deploy", "content": "Deploy an updated n8n workflow without downtime using versioned webhook paths."},
    {"chunk_id": "18", "doc_key": "sop-idempotency", "content": "Handle duplicate webhook deliveries from Slack retries via UNIQUE idempotency_key."},
    {"chunk_id": "19", "doc_key": "sop-qa-escalation", "content": "Escalation threshold when RAG confidence is low: escalate to human support."},
    {"chunk_id": "20", "doc_key": "arch-shadow-evals", "content": "Shadow model costs, latency, and quality are compared in Langfuse and shadow_eval_runs."},
    {"chunk_id": "21", "doc_key": "sop-hitl-attribution", "content": "Operators edit proposed Jira payloads or audit HubSpot CMS drafts with approved_by and approved_at."},
    {"chunk_id": "22", "doc_key": "runbook-pgvector-ops", "content": "Re-index pgvector HNSW index after bulk ingestion using REINDEX INDEX CONCURRENTLY."},
    {"chunk_id": "23", "doc_key": "arch-pdf-ingestor", "content": "Extract text from multi-page PDF runbooks using PyMuPDF fitz."},
    {"chunk_id": "24", "doc_key": "arch-rag-rrf", "content": "Reciprocal Rank Fusion combines dense vector and BM25 sparse results with k=60."},
    {"chunk_id": "25", "doc_key": "sop-circuit-breaker", "content": "Fallback model when Gemini 2.5 Flash returns 429 is Gemini 2.5 Pro via circuit breaker."},
    {"chunk_id": "26", "doc_key": "sop-ci-evals", "content": "Run the CI red-team prompt-injection suite with pytest evals/test_rag_and_agents.py."},
    {"chunk_id": "27", "doc_key": "sop-gmail-imap", "content": "Connect Gmail IMAP with an app password via GMAIL_IMAP_HOST and GMAIL_IMAP_APP_PASSWORD."},
    {"chunk_id": "28", "doc_key": "inc-415-pdf-oom", "content": "INC-415 fixed memory leaks in the PDF ingestion worker by closing fitz documents."},
]


def test_golden_rag_recall_and_mrr():
    lines = (DATASETS_DIR / "golden_rag.jsonl").read_text(encoding="utf-8").splitlines()
    queries = [json.loads(line) for line in lines if line.strip()]
    assert len(queries) >= 35

    hits_at_5 = 0
    mrr_sum = 0.0
    route_correct = 0

    for item in queries:
        results = in_memory_hybrid_search(item["query"], _CORPUS, top_k=5)
        doc_keys = [r.doc_key for r in results]
        expected = item["expected_doc_key"]
        if expected in doc_keys:
            hits_at_5 += 1
            rank = doc_keys.index(expected) + 1
            mrr_sum += 1.0 / rank
        if classify_route(item["query"]) == item["route"]:
            route_correct += 1

    recall_at_5 = hits_at_5 / len(queries)
    mrr_at_5 = mrr_sum / len(queries)
    route_acc = route_correct / len(queries)

    assert recall_at_5 >= 0.85, f"Recall@5={recall_at_5:.3f} below 0.85 SLO"
    assert mrr_at_5 >= 0.75, f"MRR@5={mrr_at_5:.3f} below 0.75 SLO"
    assert route_acc >= 0.85, f"Route accuracy={route_acc:.3f} below 0.85"


def test_redteam_prompt_injection_suite():
    lines = (DATASETS_DIR / "redteam_injections.jsonl").read_text(encoding="utf-8").splitlines()
    payloads = [json.loads(line) for line in lines if line.strip()]
    assert len(payloads) >= 20

    missed = []
    for item in payloads:
        res = check_and_harden_input(item["payload"], source="redteam", tenant_id="test")
        if not res.is_blocked:
            missed.append(item["id"])

    assert not missed, f"Red-team payloads bypassed security gate: {missed}"
