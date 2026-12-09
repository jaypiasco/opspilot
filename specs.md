# OpsPilot — Technical Specification (`specs.md`)

**Version:** 2.0.0  
**Status:** Production Engineering Specification (Active Implementation + `[PLANNED]` AWS Target)  
**Owner:** OpsPilot Engineering  

---

## 1. System Overview & Goals

**OpsPilot** is an autonomous multi-agent knowledge, triage, and workflow engine that converts untrusted external signals (Slack, Telegram, Discord, Gmail/IMAP, webhooks, and scheduled cron triggers) into grounded, audited actions across company tools (Jira, HubSpot, CMS, notifications via n8n).

> **Notation:** Items verified against the current repository (`services/`, `packages/`, `alembic/`, `apps/web/`, `evals/`) are stated directly. Target-state hardening and AWS infrastructure migrations are explicitly tagged **`[PLANNED]`**.

### Core Architectural Invariants
1. **Security-First Gate**: No untrusted external payload reaches an LLM, structured log, or database without passing through PII/secret redaction (deterministic regex + Presidio NER) and prompt-injection hardening (`<untrusted_signal>`).
2. **Non-Blocking Webhook Ack (`< 3s` p99 SLA)**: All webhook endpoints verify cryptographic signatures (and replay windows), enforce idempotency, persist to `inbound_events`, and return `202 Accepted` (or `200 OK` for challenge handshakes) immediately. Processing occurs asynchronously via a PostgreSQL `FOR UPDATE SKIP LOCKED` durable job worker.
3. **Idempotent Ingestion & Execution**: Every inbound event carries `idempotency_key = "{source}:{external_event_id}"`. Every mutating MCP tool call requires a deterministic `idempotency_key` and an operator-signed HITL approval token.
4. **Tenant & RBAC Isolation**: Hybrid RAG retrieval enforces `is_active = TRUE`, `tenant_id`, and `role_scope && :scopes` predicates in SQL *before* RRF fusion and reranking.
5. **Human-in-the-Loop (HITL) for State Mutation**: Triage & Action workflows pause at a LangGraph `interrupt()` backed by `AsyncPostgresSaver`. External mutations execute only after authenticated operator approval in the Control Plane.
6. **Bounded Execution & Cost Control**: Per-tenant rate limits, daily token/USD budget caps (`tenant_budgets`), `MAX_CRITIC_LOOPS = 3`, `MAX_TOOL_CALLS = 6`, and provider circuit-breaker fallbacks.

---

## 2. Deployment Topology & Trust Boundaries

![OpsPilot System Architecture](./docs/diagrams/architecture.svg)

<sub>Source: <a href="./docs/diagrams/architecture.html">Interactive HTML diagram</a></sub>

### 2.1 Layered Execution Flow
1. **Layer 1 — FastAPI Ingestion & Security Gate (`services/api/app`)**: Signature verification (HMAC-SHA256 / secret header), `UNIQUE(source:external_event_id)` idempotency, regex + Presidio PII/secret masking, weighted prompt-injection classifier (`BLOCK_THRESHOLD = 0.70`) + `<untrusted_signal>` delimiter, and persistence to `inbound_events` (`status='pending'`) with `202 Accepted` (`< 3s` SLA).
2. **Layer 2 — Hybrid RAG Engine (`packages/rag`)**: `pgvector` HNSW (`vector_cosine_ops`) + PostgreSQL FTS (`ts_rank_cd` on `tsv`) with Reciprocal Rank Fusion (`k = 60`) and deterministic lexical/identifier reranking (`rerank_chunks`), enforcing SQL-level `is_active = TRUE`, `tenant_id`, and `role_scope` predicates.
3. **Layer 3 — LangGraph Stateful Orchestrator (`packages/agents`)**: Async worker (`SELECT ... FOR UPDATE SKIP LOCKED`) driving Supervisor routing across Knowledge Q&A, Generator + Critic (`≤ 3` loops), and HITL-gated Triage & Action (`interrupt()` backed by `AsyncPostgresSaver`), plus Shadow Model Runner to Langfuse (`shadow_eval_runs`).
4. **Layer 4 — FastMCP + n8n Hybrid Execution (`services/mcp_server`, `n8n/workflows`)**: RBAC-scoped tools (`search_runbooks`, `query_metrics_sql`, `create_issue_ticket`, `draft_cms_post`) gated behind operator approval in the Next.js Control Plane.

### 2.2 Runtime Topologies (Current Hybrid vs. `[PLANNED]` AWS Target)
* **Current Implementation**:
  * Supports **Vercel Serverless** (`api/index.py`, `vercel.json`) with `NullPool` DB connections and cron-driven queue draining (`GET|POST /cron/drain`, `POST /admin/drain`), alongside **Render / container HTTP** for `FastMCP` (`streamable-http` on port `8001`, `stateless_http=True`).
* **Current Control Plane authentication**: Cognito Hosted UI authorization-code + PKCE is implemented in the web client. `NEXT_PUBLIC_COGNITO_REDIRECT_URI` uses the HTTPS root URL, with no callback rewrite. Sign-out calls the Cognito Hosted UI `/logout` endpoint and sets its `logout_uri` to the HTTPS root URL via `NEXT_PUBLIC_COGNITO_LOGOUT_URI`; the infrastructure allowlist uses that same root URL. The API validates the presented Cognito ID token using cached JWKS signature, issuer, client audience, expiry, `token_use=id`, verified email, and a non-empty operator email allowlist. Local HS256/password auth is available only when `ENABLE_LOCAL_OPERATOR_AUTH=true` and Cognito is not configured.
* **Legacy / pre-migration authentication**: The former Supabase Google OAuth endpoint (`POST /auth/supabase`) and Supabase client/session code have been removed. Before that migration, the Control Plane also supported local operator credentials and exchanged them for a 12-hour HS256 Operator JWT (`control_plane_jwt_secret`).
* **`[PLANNED]` AWS Target Architecture**: The target is defined in [AWS Architecture](./docs/aws-architecture.md). Its CDK implementation and synthesis tests are in place, but no AWS stack is deployed. It uses AWS CDK in TypeScript in `ap-southeast-1`, a two-AZ VPC, and one shared internet-facing ALB: HTTP redirects to HTTPS, and the HTTPS listener routes `/health`, `/ingest*`, `/kb/*`, `/auth/*`, `/admin/*`, `/cron/*`, `/openapi.json`, `/docs`, and `/redoc` to API, with other paths sent to Next.js. Web, API, MCP, and worker workloads run on private ECS Fargate services in production. The agent graph consumes `MCP_SERVER_URL` to connect to the private Streamable HTTP endpoint `http://opspilot-mcp.local:8001/mcp` through Cloud Map; the client sends `Authorization: Bearer <MCP_AUTH_TOKEN>`. Production retains two NAT gateways, a Multi-AZ RDS PostgreSQL 17 database, and a dedicated worker service. The `dev` CDK profile uses one NAT gateway, single-AZ `db.t4g.micro`, and an inline worker (no separate worker service). Both database profiles require `pgvector` and `pgcrypto`. The public host is `opspilot.fablemotion.me`; `fablemotion.me` remains on GCP DNS, where only the `opspilot` host is CNAMEd to the stack's `LoadBalancerDnsName`. The ALB ACM certificate for this host is requested and DNS-validated in `ap-southeast-1`, with validation CNAME records published in GCP DNS. Cognito federates Google sign-in using Hosted UI authorization-code + PKCE, GitHub Actions uses OIDC for deployment, Secrets Manager holds runtime credentials, CloudWatch carries operational logs/metrics with a worker DLQ metric filter and alarm (threshold >=1 over a 5-minute sum period), and Langfuse remains the LLM tracing/evaluation destination.

---

## 3. Data Model (PostgreSQL 17 + `pgvector` + `pgcrypto`)

### 3.1 `inbound_events`
| Column | Type | Constraints / Notes |
| :--- | :--- | :--- |
| `id` | `UUID` | Primary Key (`gen_random_uuid()`) |
| `idempotency_key` | `TEXT` | `UNIQUE NOT NULL` (`{source}:{external_event_id}`) |
| `tenant_id` | `TEXT` | `NOT NULL`, indexed (`idx_inbound_events_tenant`) |
| `source` | `TEXT` | `slack \| telegram \| discord \| email \| webhook \| cron` |
| `status` | `TEXT` | `NOT NULL DEFAULT 'pending'` (`pending \| processing \| awaiting_hitl \| completed \| rejected \| blocked \| failed \| dlq`) |
| `raw_sha256` | `TEXT` | `NOT NULL` — SHA-256 of raw payload (raw PII is never persisted) |
| `sanitized_text` | `TEXT` | `NOT NULL` — PII-masked, `<untrusted_signal>`-hardened text |
| `redaction_summary` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` — entity counts masked (e.g. `{"EMAIL_ADDRESS": 1}`) |
| `injection_score` | `DOUBLE PRECISION` | `NOT NULL DEFAULT 0.0` (`0.0` to `1.0`) |
| `thread_id` | `TEXT` | LangGraph thread ID |
| `attempts` | `INTEGER` | `NOT NULL DEFAULT 0` (max `5`) |
| `locked_at` | `TIMESTAMPTZ` | Worker claim/lease start timestamp |
| `last_error` | `TEXT` | Nullable (truncated to 1000 chars on failure) |
| `metadata` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` (channel/user/message context) |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |
| `lease_expires_at` `[PLANNED]` | `TIMESTAMPTZ` | Explicit lease deadline (`NOW() + INTERVAL '5 minutes'`) for crash-recovery reaper |
| `next_attempt_at` `[PLANNED]` | `TIMESTAMPTZ` | Exponential backoff + jitter eligibility timestamp (`idx_inbound_events_status_created` updated to filter `next_attempt_at <= NOW()`) |
| `trace_id` `[PLANNED]` | `TEXT` | Distributed correlation ID (`UUIDv7` / W3C Trace ID) propagated end-to-end |

### 3.2 `documents` & `document_chunks` (Lifecycle-Managed Hybrid RAG)
* **`documents`**: `id (UUID PK)`, `tenant_id (TEXT)`, `doc_key (TEXT)`, `title (TEXT)`, `doc_type (TEXT DEFAULT 'runbook')`, `role_scope (TEXT[] DEFAULT ARRAY['default'])`, `source_uri (TEXT)`, `content_hash (TEXT)`, `version (INTEGER DEFAULT 1)`, `is_active (BOOLEAN DEFAULT TRUE)`, `created_at (TIMESTAMPTZ)`.
  * **Atomic Lifecycle**: On re-ingestion of `doc_key`, if `content_hash` differs, the old active `documents` row and its `document_chunks` are marked `is_active = FALSE` inside the same transaction, and `version + 1` is inserted as active.
  * `[PLANNED]` Concurrency Guard: Add partial unique index `CREATE UNIQUE INDEX uq_documents_active_key ON documents (tenant_id, doc_key) WHERE is_active = TRUE` and acquire `SELECT ... FOR UPDATE` on the active row before superseding to serialize concurrent `doc_key` updates.
* **`document_chunks`**: `id (UUID PK)`, `document_id (UUID FK -> documents.id ON DELETE CASCADE)`, `tenant_id (TEXT)`, `role_scope (TEXT[] DEFAULT ARRAY['default'])`, `is_active (BOOLEAN DEFAULT TRUE)`, `chunk_index (INTEGER)`, `content (TEXT)`, `token_count (INTEGER DEFAULT 0)`, `metadata (JSONB DEFAULT '{}'::jsonb)`, `embedding (vector(768))`, `tsv (tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED)`, `created_at (TIMESTAMPTZ)`.
  * Indexes: `idx_chunks_embedding_hnsw` (`HNSW vector_cosine_ops`), `idx_chunks_tsv_gin` (`GIN` on `tsv`), `idx_chunks_tenant_active` (`B-tree` on `(tenant_id, is_active)`).

### 3.3 `hitl_approvals`
| Column | Type | Notes |
| :--- | :--- | :--- |
| `id` | `UUID` | Primary Key (`gen_random_uuid()`) |
| `thread_id` | `TEXT` | `NOT NULL` — LangGraph thread ID |
| `tenant_id` | `TEXT` | `NOT NULL` — Tenant scope |
| `tool_name` | `TEXT` | `NOT NULL` — e.g. `create_issue_ticket`, `draft_cms_post` |
| `original_payload` | `JSONB` | `NOT NULL` — Agent-proposed arguments |
| `edited_payload` | `JSONB` | Operator-modified arguments (nullable) |
| `status` | `TEXT` | `NOT NULL DEFAULT 'pending'` (`pending \| approved \| rejected \| executed \| failed`) |
| `approved_by` | `TEXT` | Authenticated operator ID/email |
| `approved_at` | `TIMESTAMPTZ` | Approval timestamp |
| `decision_reason` | `TEXT` | Optional operator note |
| `idempotency_key` | `TEXT` | `UNIQUE` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |
| `consumed_at` `[PLANNED]` | `TIMESTAMPTZ` | Single-use HITL token consumption timestamp |
| `token_jti` `[PLANNED]` | `TEXT` | `UNIQUE` — Single-use token identifier (`jti`) |

### 3.4 `tenant_budgets`, `audit_logs`, `shadow_eval_runs`
* **`tenant_budgets`**: `tenant_id (TEXT PK)`, `max_requests_per_min (INTEGER DEFAULT 60)`, `daily_token_cap (INTEGER DEFAULT 500000)`, `daily_usd_cap (DOUBLE PRECISION DEFAULT 10.0)`, `tokens_used_today (INTEGER DEFAULT 0)`, `usd_used_today (DOUBLE PRECISION DEFAULT 0.0)`, `budget_date (DATE DEFAULT CURRENT_DATE)`, `updated_at (TIMESTAMPTZ)`.
* **`audit_logs`**: Immutable append-only log (`id`, `tenant_id`, `event_type`, `actor`, `resource`, `action`, `outcome`, `details (JSONB)`, `created_at`). Indexed on `created_at DESC`.
* **`shadow_eval_runs`**: Stores primary vs. shadow model outputs (`id`, `thread_id`, `tenant_id`, `workflow`, `primary_model`, `shadow_model`, `primary_output`, `shadow_output`, `primary_latency_ms`, `shadow_latency_ms`, `primary_tokens`, `shadow_tokens`, `primary_cost_usd`, `shadow_cost_usd`, `quality_score`, `created_at`).

---

## 4. Durable Worker Lease, Retry State Machine & Traceability

### 4.1 `inbound_events` State Machine
* **Claiming**: Workers claim one eligible row atomically using `SELECT id FROM inbound_events WHERE ... ORDER BY created_at ASC LIMIT 1 FOR UPDATE SKIP LOCKED`, transitioning `status -> 'processing'`, incrementing `attempts = attempts + 1`, and setting `locked_at = NOW()`.
* **Crash-Recovery Lease Semantics**:
  * Current: Claims rows stuck in `status = 'processing' AND locked_at < NOW() - INTERVAL '5 minutes'`.
  * `[PLANNED]` Explicit Lease & Heartbeat: Set `lease_expires_at = NOW() + INTERVAL '5 minutes'` on claim; long-running LangGraph executions renew `lease_expires_at` every `60s`. A periodic reaper (or claim query) reclaims expired `processing` rows when `lease_expires_at < NOW()` so OOM-killed ECS tasks never strand events.
* **Exponential Backoff, Jitter & DLQ**:
  * On unhandled exception, if `attempts >= 5`, transition `status -> 'dlq'` and emit an alert/audit record.
  * Current: Immediately resets `status -> 'pending'`.
  * `[PLANNED]` Backoff: Reset `status -> 'pending'` with `next_attempt_at = NOW() + (INTERVAL '15 seconds' * POWER(2, attempts - 1)) + (random() * INTERVAL '5 seconds')` (~15s, 30s, 60s, 120s + jitter) before attempt 5 -> `dlq`.
* **Budget Exhaustion**: If `check_and_increment_tenant_budget()` returns `False`, transition immediately to `status = 'failed'` with `last_error = 'Tenant daily budget cap exceeded'` (no retry).

### 4.2 End-to-End `trace_id` Propagation `[PLANNED]`
* Every `/ingest/*` request generates (or accepts a validated) `trace_id` (`X-Trace-Id` header), persists it on `inbound_events.trace_id`, and propagates it into:
  1. Structured JSON logs (`structlog` contextvar `trace_id`, `tenant_id`, `thread_id`).
  2. LangGraph `RunnableConfig` metadata and Langfuse trace attributes.
  3. `FastMCP` tool call metadata / HTTP headers (`X-Trace-Id`).
  4. Outbound `n8n` webhook headers (`X-Trace-Id`, `X-Idempotency-Key`) for end-to-end postmortem correlation.

---

## 5. Security, Cryptographic HITL & Hardening Contracts

### 5.1 RBAC Scope Matrix (`services/mcp_server/rbac.py`)
| Role / Caller | `kb:read` | `metrics:read` | `tickets:write` (HITL) | `cms:write` (HITL) | `admin:hitl` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `agent_reader` | ✅ | ✅ | ❌ | ❌ | ❌ |
| `agent_triage` | ✅ | ✅ | ⏸️ (Interrupt) | ❌ | ❌ |
| `agent_content` | ✅ | ❌ | ❌ | ⏸️ (Interrupt) | ❌ |
| `operator` (Control Plane) | ✅ | ✅ | ✅ (Approve) | ✅ (Approve) | ✅ |

### 5.2 Cryptographic HITL Approval & Concurrency Contract
* **Atomic State Transition**: `POST /admin/hitl/{approval_id}/decision` executes:
  ```sql
  UPDATE hitl_approvals
  SET status = :decision,
      edited_payload = COALESCE(CAST(:edited_payload AS jsonb), edited_payload),
      approved_by = :approved_by,
      approved_at = NOW(),
      decision_reason = :reason,
      updated_at = NOW()
  WHERE id = CAST(:approval_id AS uuid) AND status = 'pending'
  RETURNING ...
  ```
  * Current: Returns `404` if no pending row is updated.
  * `[PLANNED]` Conflict Differentiation: Distinguish `404 Not Found` (unknown `approval_id`) from `409 Conflict` (row exists in `approved | rejected | executed | failed`) to guarantee safe double-click / concurrent operator handling.
* **Approval Token & Downstream Idempotency**:
  * Current: `hitl_approval_token = HMAC-SHA256(opspilot_api_secret, "hitl:{thread_id}")` with `idempotency_key = "hitl:{thread_id}"`.
  * `[PLANNED]` **Short-Lived, Single-Use Payload-Bound Token**: Issue an HS256 JWT (or HMAC envelope) with `ttl <= 300s`, `jti` (unique UUID), and claims binding `(approval_id, thread_id, tool_name, payload_sha256 = sha256(canonical_json(final_payload)), exp)`. `FastMCP` verifies the signature, expiry, `payload_sha256` match against the incoming tool arguments, and atomically marks `hitl_approvals.consumed_at = NOW()` (`WHERE token_jti = :jti AND consumed_at IS NULL`) so an approval token cannot be replayed or used with tampered arguments.
  * **Downstream Idempotency Key**: Pass deterministic `X-Idempotency-Key: hitl:{approval_id}:{tool_name}` (or `hitl:{thread_id}:{approval_id}`) to Jira, HubSpot, and `n8n` webhooks so retries after transient timeouts do not create duplicate tickets or CMS drafts.

### 5.3 Hardened Read-Only SQL (`query_metrics_sql`)
* **Current**: Allowlists `_ALLOWED_METRICS_TABLES = {"inbound_events", "shadow_eval_runs", "tenant_budgets"}` and rejects `_DANGEROUS_SQL` DDL/DML keywords.
* **`[PLANNED]` Production Hardening**:
  1. **AST-Level `SELECT`-Only Validation**: Parse queries with `sqlglot` (PostgreSQL dialect); reject any non-`SELECT` AST node, multi-statement batch, `INTO`, `FOR UPDATE`, or system-catalog (`pg_catalog`, `information_schema`) reference.
  2. **Dedicated Read-Only DB Role**: Execute against PostgreSQL using `opspilot_readonly` (`USAGE` + `SELECT` only on allowlisted tables/views, no `CREATE`/`INSERT`/`UPDATE`/`DELETE`).
  3. **Execution Bounds**: Enforce `SET LOCAL statement_timeout = '3000ms'` and hard `LIMIT <= 100`.
  4. **Mandatory Tenant Isolation**: Require and inject `WHERE tenant_id = :tenant_id` on every query before execution.

### 5.4 Webhook Signature & Replay-Window Defenses (`/ingest/*`)
* **Slack (`POST /ingest/slack`)**: Verifies `X-Slack-Signature` (`v0=<hmac_sha256>`) and `X-Slack-Request-Timestamp` within a **`±300s` (`±5 minutes`)** replay window (`verify_slack_signature`).
* **Telegram (`POST /ingest/telegram`)**: Verifies `X-Telegram-Bot-Api-Secret-Token` via constant-time `hmac.compare_digest`.
* **Discord (`POST /ingest/discord`)**: Verifies `X-Discord-Secret` or `X-OpsPilot-Secret` via constant-time `hmac.compare_digest`.
* **Generic Webhook (`POST /ingest/webhook`)**:
  * Current: Verifies `X-OpsPilot-Signature` when header and secret are present.
  * `[PLANNED]` Require **mandatory** `X-OpsPilot-Signature` + `X-OpsPilot-Timestamp` on `/ingest/webhook` (and SES/SNS cryptographic signature or shared-secret + timestamp on `/ingest/email`), rejecting requests outside `±5 minutes` (`401 Unauthorized`) even if `opspilot_api_secret` is set.

---

## 6. API Contracts, Error Envelopes & Versioning (`services/api`)

### 6.1 Endpoint Inventory
* **Health**: `GET /health` — Liveness & DB connectivity (`{"status": "ok", "database": "connected" | "unreachable"}`).
* **Ingestion (`/ingest/*`)**:
  * `POST /ingest/slack` — Slack Events API (`url_verification` -> `200`, events -> `202 Accepted`).
  * `POST /ingest/telegram` — Telegram Bot webhook (`202 Accepted`).
  * `POST /ingest/discord` — Discord interactions/messages (`type=1` PING -> `200`, events -> `202 Accepted`).
  * `POST /ingest/email` — Normalized Gmail/IMAP payload ingestion (`202 Accepted`).
  * `POST /ingest/webhook` — Generic signed webhook (`202 Accepted`).
  * `POST /ingest/cron/digest` — Scheduled digest trigger (`Bearer <CRON_SECRET>` or `X-OpsPilot-Secret`, `202 Accepted`).
* **Knowledge Base (`/kb/*`)**:
  * `POST /kb/ingest` — Text/Markdown ingestion with lifecycle versioning (Operator JWT or `X-OpsPilot-Secret`).
  * `POST /kb/ingest/pdf` — Multipart PDF upload via PyMuPDF `fitz` (Operator JWT).
  * `POST /kb/search` — Hybrid RAG search (`[PLANNED]` require Operator JWT or service token in production).
* **Authentication (`/auth/*`)**:
  * `POST /auth/supabase` — Removed from the current implementation; pre-migration only.
  * `POST /auth/token` — Local HS256/password login is enabled only when `ENABLE_LOCAL_OPERATOR_AUTH=true` and Cognito is not configured.
* **Control Plane & Ops (`/admin/*`, `/cron/*`)**:
  * `GET /admin/hitl` — List HITL approvals (`status_filter`: `pending | approved | rejected | all`).
  * `POST /admin/hitl/{approval_id}/decision` — Approve/reject HITL action and dispatch to `n8n` / resume LangGraph thread.
  * `GET /admin/metrics` — Event status counts, shadow eval summary, `tenant_budgets`, embedding cache hit rate.
  * `GET /admin/shadow-runs` — Recent primary vs. shadow model runs.
  * `GET /admin/audit-logs` — Immutable security & tool execution audit trail.
  * `POST /admin/drain` & `GET|POST /cron/drain` — Bounded queue drain (`max_jobs`, `time_budget_seconds`).

### 6.2 Standard Error Envelope, Pagination & Versioning `[PLANNED]`
* **Error Envelope (RFC 7807 Problem Details)**: All `4xx`/`5xx` responses standardize on `application/problem+json`:
  ```json
  {
    "type": "https://opspilot.internal/errors/hitl-conflict",
    "title": "HITL Approval Conflict",
    "status": 409,
    "detail": "Approval 9f1c... is already in status 'approved'.",
    "instance": "/admin/hitl/9f1c.../decision",
    "trace_id": "0193f1a2-..."
  }
  ```
* **Pagination**: List endpoints (`/admin/hitl`, `/admin/shadow-runs`, `/admin/audit-logs`) currently use fixed `LIMIT 50/100`. Target contract adds keyset cursor pagination (`?cursor=<opaque_created_at_id>&limit=50`, max `200`) returning `next_cursor` and `has_more`.
* **Auth Headers**:
  * Operator Control Plane: `Authorization: Bearer <operator_jwt>`
  * Service-to-Service / n8n: `X-OpsPilot-Secret: <secret>` (or OIDC/IAM in AWS)
  * Cron: `Authorization: Bearer <CRON_SECRET>`
* **Route Versioning**: Prefix breaking API changes under `/v1/*` behind the ALB while maintaining unversioned aliases (`/health`, `/ingest/*`, `/admin/*`) during transition windows.

---

## 7. QA Evaluation Gates, Concurrency Invariants & Runtime SLOs

### 7.1 Offline CI & ML Evaluation Gates (`.github/workflows/ci.yml`, `evals/test_rag_and_agents.py`)
| Metric | Dataset / Suite | Minimum CI Threshold |
| :--- | :--- | :--- |
| Retrieval `Recall@5` | `evals/datasets/golden_rag.jsonl` (35 queries) | `>= 0.85` |
| Retrieval `MRR@5` | `evals/datasets/golden_rag.jsonl` (35 queries) | `>= 0.75` |
| Route Classification Accuracy | `evals/datasets/golden_rag.jsonl` (35 queries) | `>= 0.85` |
| Tool Selection Accuracy (`ToolCallAccuracy`) | `evals/datasets/agent_tools.jsonl` (15 cases) | `>= 0.90` |
| RAG Groundedness (`Faithfulness`) | `evals/test_rag_and_agents.py` (6 sampled queries) | `>= 0.85` (hallucinated negative `< 0.50`) |
| Red-Team Injection Refusal | `evals/datasets/redteam_injections.jsonl` (22 payloads) | `100%` (0 bypassed payloads) |
| PII / Secret Leak Rate | `tests/unit/test_security_gate.py` | `0%` |
| Benign-Adversarial False-Refusal `[PLANNED]` | `evals/datasets/benign_edge.jsonl` (urgent ops, stack traces, SQL snippets) | `< 2%` false-block rate |

### 7.2 Runtime Operational SLOs & Alert Thresholds `[PLANNED]`
| Signal | Target SLO | Warning Alert | Critical Page |
| :--- | :--- | :--- | :--- |
| Webhook Ack Latency (`/ingest/*` p99) | `< 3,000 ms` | `> 1,500 ms` (5m) | `> 2,500 ms` (5m) |
| Queue Drain Lag (oldest `pending` event age) | `< 60 s` | `> 120 s` | `> 300 s` |
| DLQ Growth Rate (`status = 'dlq'`) | `0 / hour` | `>= 1` in 15m | `>= 5` in 15m |
| DB Connection Pool Saturation | `< 75%` | `> 80%` (5m) | `> 95%` (2m) |
| HITL Backlog Age (oldest `pending` approval) | `< 4 hours` | `> 4 hours` | `> 24 hours` |

### 7.3 Concurrency & Failure-Mode Invariants
1. **Duplicate Webhook Race**: Simultaneous Slack/webhook retries with identical `source:external_event_id` hit `INSERT ... ON CONFLICT (idempotency_key) DO NOTHING`; exactly one row is queued and duplicates return `202 Accepted` with `duplicate: true`.
2. **Double-Click / Concurrent HITL Approval**: Atomic `UPDATE hitl_approvals ... WHERE id = :id AND status = 'pending' RETURNING *` ensures only the first operator request transitions state and dispatches the mutation; concurrent requests receive `409 Conflict` (`[PLANNED]`, currently `404`).
3. **Out-of-Order `doc_key` Version Bump**: `[PLANNED]` `SELECT ... FOR UPDATE` on the active `(tenant_id, doc_key)` row plus partial unique index `uq_documents_active_key` prevents two concurrent `/kb/ingest` calls from leaving two `is_active = TRUE` versions.
4. **Post-Mutation `n8n` Timeout Reconciliation**: If `n8n` executes Jira/HubSpot creation but times out before returning `200` to OpsPilot, the deterministic `idempotency_key` (`hitl:{approval_id}:{tool_name}`) allows safe retry without duplicate external side effects, and `hitl_approvals` records `status = 'failed'` / `execution_result.status = 'dispatch_error'` for operator reconciliation.

---

## 8. Operations, Kill Switches, Data Retention & Migrations

### 8.1 Runtime Circuit Breakers & Kill Switches `[PLANNED]`
* `PAUSE_INGESTION=true`: Returns `503 Service Unavailable` (`Retry-After: 60`) on `/ingest/*` (except Slack `url_verification` / Discord `PING`) during upstream floods or security incidents.
* `PAUSE_WORKER=true`: Halts `claim_next_inbound_event` without terminating API/Control Plane containers, allowing safe DB maintenance or LLM provider outage recovery.
* `FORCE_HITL_ALL_MUTATIONS=true`: Overrides any future auto-approval policy and forces all write tools through operator `hitl_approvals`.

### 8.2 Data Retention, Pruning & Embedding Re-Indexing
* **Retention & Pruning `[PLANNED]`**:
  * `audit_logs`: Retain **365 days** hot in PostgreSQL (monthly range partitions or scheduled archive to encrypted S3 Parquet after 90 days; never mutate existing rows).
  * `PostgresSaver` checkpoints (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`): Prune completed/rejected threads older than **30 days** via scheduled maintenance job.
  * `shadow_eval_runs`: Retain **90 days** in PostgreSQL; long-term traces remain in Langfuse.
* **Embedding Model & Zero-Downtime Re-Indexing**:
  * **Current Spec**: `embedding_model = "gemini-embedding-001"`, `embedding_dim = 768`, HNSW index (`vector_cosine_ops`).
  * **Zero-Downtime Re-Indexing Procedure**:
    1. For same-dimension model upgrades or HNSW tuning, bulk-update embeddings in a shadow table or new `document_chunks_v2` / `embedding_v2` column, build HNSW via `CREATE INDEX CONCURRENTLY`, and swap atomically.
    2. For dimension changes (e.g., `768` -> `1536`), use expand/contract: add `embedding_v2 vector(1536)`, backfill active chunks (`is_active = TRUE`), switch `hybrid_search` feature flag, then drop the old column/index in a subsequent release.
    3. After large bulk KB loads, run `REINDEX INDEX CONCURRENTLY idx_chunks_embedding_hnsw;`.

### 8.3 Backward-Compatible (`N-1` Safe) Alembic Migrations
* All schema changes in `alembic/versions/` MUST follow **expand/contract** rules for rolling ECS container deployments:
  * **Expand**: Add new columns as `NULL`able (or with server `DEFAULT`), add new indexes with `CONCURRENTLY` (outside transaction blocks where required), and deploy application code that writes/reads both old and new shapes.
  * **Contract**: Only drop/rename legacy columns or tighten `NOT NULL` constraints in a *subsequent* release after all `N-1` tasks have drained and exited.
