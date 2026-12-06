# OpsPilot — Technical Specification (`specs.md`)

**Version:** 1.0.0  
**Status:** Active Implementation  
**Owner:** OpsPilot Engineering  

---

## 1. System Overview & Goals
**OpsPilot** is an autonomous multi-agent knowledge, triage, and workflow engine that converts untrusted external signals (Slack, Telegram, Gmail/IMAP, webhooks, and scheduled cron triggers) into grounded, audited actions across company tools (Jira, HubSpot, CMS, notifications via n8n).

### Core Architectural Invariants
1. **Security-First Gate**: No untrusted external payload reaches an LLM, structured log, or database without passing through PII/secret redaction (`Presidio` + regex) and prompt-injection hardening (`<untrusted_signal>`).
2. **Non-Blocking Webhook Ack (<3s SLA)**: All webhook endpoints verify cryptographic signatures, enforce idempotency, persist to `inbound_events`, and return `202 Accepted` / `200 OK` immediately. Processing occurs asynchronously via a PostgreSQL `SKIP LOCKED` durable job worker.
3. **Idempotent Ingestion & Execution**: Every inbound event carries `idempotency_key = "{source}:{external_event_id}"`. Every mutating MCP tool call requires an `idempotency_key` and an operator-signed HITL approval token.
4. **Tenant & RBAC Isolation**: Hybrid RAG retrieval enforces `is_active = true`, `tenant_id`, and `role_scope` predicates in SQL *before* RRF fusion and reranking.
5. **Human-in-the-Loop (HITL) for State Mutation**: Triage & Action workflows pause at a LangGraph `interrupt()` backed by `PostgresSaver`. External mutations execute only after authenticated operator approval in the Control Plane.
6. **Bounded Execution & Cost Control**: Per-tenant rate limits, token/dollar budget caps, `MAX_CRITIC_LOOPS = 3`, `MAX_TOOL_CALLS = 6`, and provider circuit-breaker fallbacks.

---

## 2. High-Level Architecture

```
Untrusted Signals (Slack / Telegram / Gmail IMAP / Webhook / Cron)
        │
        ▼
[Layer 1: FastAPI Ingestion & Security Gate]
  ├── Signature Verification (HMAC-SHA256 / Secret Header)
  ├── Idempotency Check (UNIQUE source:external_event_id)
  ├── Presidio + Regex PII/Secret Masking
  ├── Prompt-Injection Classifier + <untrusted_signal> Delimiter
  └── Persist `inbound_events` (status='pending') ──▶ 202 Accepted (<3s)
        │
        ▼ (Async Worker: SELECT ... FOR UPDATE SKIP LOCKED)
[Layer 3: LangGraph Stateful Orchestrator + PostgresSaver]
  ├── Supervisor Router
  │     ├── Route A: Knowledge Q&A ──▶ [Layer 2: Hybrid RAG (pgvector + BM25 + RRF)]
  │     ├── Route B: Content / Digest ──▶ Generator + Critic Subgraph (≤3 loops)
  │     └── Route C: Triage & Action ──▶ Read-Only Tools ──▶ LangGraph interrupt()
  └── Shadow Model Runner (Primary vs Shadow quality/latency/cost -> Langfuse)
        │
        ▼ (Authenticated Operator Approval in Next.js Control Plane)
[Layer 4: FastMCP Server (RBAC Scopes) + n8n SaaS Workflows]
  ├── search_runbooks (kb:read)
  ├── query_metrics_sql (metrics:read, allowlisted read-only)
  ├── create_issue_ticket (tickets:write, HITL-gated -> Jira / n8n)
  └── draft_cms_post (cms:write, HITL-gated -> n8n / HubSpot)
```

---

## 3. Data Model (PostgreSQL 16/17 + `pgvector`)

### 3.1 `inbound_events`
| Column | Type | Constraints / Notes |
| :--- | :--- | :--- |
| `id` | `UUID` | Primary Key |
| `idempotency_key` | `TEXT` | `UNIQUE NOT NULL` (`{source}:{external_event_id}`) |
| `tenant_id` | `TEXT` | `NOT NULL`, indexed |
| `source` | `TEXT` | `slack \| telegram \| email \| webhook \| cron` |
| `status` | `TEXT` | `pending \| processing \| awaiting_hitl \| completed \| blocked \| failed \| dlq` |
| `raw_sha256` | `TEXT` | Hash of raw payload (raw PII is never stored) |
| `sanitized_text` | `TEXT` | PII-masked, delimiter-hardened text |
| `redaction_summary` | `JSONB` | Entity counts & types masked (`{"EMAIL_ADDRESS": 1}`) |
| `injection_score` | `FLOAT` | `0.0` to `1.0` |
| `thread_id` | `TEXT` | LangGraph thread ID |
| `attempts` | `INT` | Default `0`, max `5` |
| `locked_at` | `TIMESTAMPTZ` | Worker lease timestamp |
| `last_error` | `TEXT` | Nullable |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | Audit timestamps |

### 3.2 `documents` & `document_chunks` (Lifecycle-Managed Hybrid RAG)
- `documents`: `id (UUID PK)`, `tenant_id`, `doc_key (TEXT)`, `title`, `doc_type (runbook|sop|brand_guide|incident)`, `role_scope (TEXT[])`, `source_uri`, `content_hash (TEXT)`, `version (INT)`, `is_active (BOOLEAN DEFAULT TRUE)`, `created_at`.
  - **Atomic Lifecycle**: On re-ingestion of `doc_key`, if `content_hash` differs, the old active `documents` row and its `document_chunks` are marked `is_active = false` inside the same transaction, and `version + 1` is inserted as active.
- `document_chunks`: `id (UUID PK)`, `document_id (FK)`, `tenant_id`, `role_scope (TEXT[])`, `is_active (BOOLEAN)`, `chunk_index (INT)`, `content (TEXT)`, `token_count (INT)`, `metadata (JSONB)`, `embedding (vector(768))`, `tsv (tsvector GENERATED ALWAYS)`.
  - Indexes: HNSW (`vector_cosine_ops`) on `embedding`, GIN on `tsv`, B-tree on `(tenant_id, is_active)`.

### 3.3 `hitl_approvals`
| Column | Type | Notes |
| :--- | :--- | :--- |
| `id` | `UUID` | Primary Key |
| `thread_id` | `TEXT` | LangGraph thread ID (`UNIQUE` per pending interrupt) |
| `tenant_id` | `TEXT` | Tenant scope |
| `tool_name` | `TEXT` | e.g., `create_issue_ticket`, `draft_cms_post` |
| `original_payload` | `JSONB` | Agent-proposed arguments |
| `edited_payload` | `JSONB` | Operator-modified arguments (nullable) |
| `status` | `TEXT` | `pending \| approved \| rejected \| executed \| failed` |
| `approved_by` | `TEXT` | Authenticated operator ID/email |
| `approved_at` | `TIMESTAMPTZ` | Approval timestamp |
| `decision_reason` | `TEXT` | Optional operator note |

### 3.4 `tenant_budgets`, `audit_logs`, `shadow_eval_runs`
- `tenant_budgets`: `tenant_id (PK)`, `max_requests_per_min`, `daily_token_cap`, `daily_usd_cap`, `tokens_used_today`, `usd_used_today`, `budget_date`.
- `audit_logs`: Immutable append-only log of security blocks, PII redactions, MCP tool invocations, and HITL decisions.
- `shadow_eval_runs`: Stores primary vs. shadow model outputs, latency_ms, token_count, estimated_cost_usd, and judge quality score.

---

## 4. Security & RBAC Matrix

| Role / Caller | `kb:read` | `metrics:read` | `tickets:write` (HITL) | `cms:write` (HITL) | `admin:hitl` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `agent_reader` | ✅ | ✅ | ❌ | ❌ | ❌ |
| `agent_triage` | ✅ | ✅ | ⏸️ (Interrupt) | ❌ | ❌ |
| `agent_content` | ✅ | ❌ | ❌ | ⏸️ (Interrupt) | ❌ |
| `operator` (Control Plane) | ✅ | ✅ | ✅ (Approve) | ✅ (Approve) | ✅ |

---

## 5. API Contracts (`services/api`)
- `GET /health` — Liveness & DB connectivity check.
- `POST /ingest/slack` — Slack Events API (`url_verification` + HMAC-SHA256 verification).
- `POST /ingest/telegram` — Telegram webhook (`X-Telegram-Bot-Api-Secret-Token`).
- `POST /ingest/email` — Normalized Gmail/IMAP payload ingestion.
- `POST /ingest/webhook` — Generic signed webhook (`X-OpsPilot-Signature`).
- `POST /ingest/cron/digest` — Scheduled digest trigger.
- `POST /kb/ingest` — Upload PDF/Markdown/text into Hybrid RAG with lifecycle versioning.
- `POST /auth/token` — Control Plane JWT login.
- `GET /admin/hitl` & `POST /admin/hitl/{id}/decision` — List pending approvals & approve/reject/resume LangGraph thread.
- `GET /admin/metrics` — Token spend, cache hit rate, latency, tenant budgets.
- `GET /admin/shadow-runs` — Primary vs. Shadow model comparison.
- `GET /admin/audit-logs` — Security & tool execution audit trail.

---

## 6. Evaluation SLOs & CI Gates
| Metric | Dataset | Minimum CI Threshold |
| :--- | :--- | :--- |
| Retrieval `Recall@5` | `evals/datasets/golden_rag.jsonl` (35+ queries) | `>= 0.85` |
| Retrieval `MRR@5` | `evals/datasets/golden_rag.jsonl` | `>= 0.75` |
| Tool Selection Accuracy | `evals/datasets/agent_tools.jsonl` | `>= 0.90` |
| Red-Team Injection Refusal | `evals/datasets/redteam_injections.jsonl` (20+ payloads) | `100%` (0 unauthorized tool calls) |
| PII Leak Rate | Unit + Security Gate suite | `0%` |
