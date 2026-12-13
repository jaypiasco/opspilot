<div align="center">

# OpsPilot

**Autonomous Multi-Agent Knowledge, Triage & Workflow Engine**

[![CI](https://github.com/jaypiasco/opspilot/actions/workflows/ci.yml/badge.svg?style=flat-square)](https://github.com/jaypiasco/opspilot/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-PostgresSaver-1C3C3C?style=flat-square)
![Next.js](https://img.shields.io/badge/Control%20Plane-Next.js-000000?style=flat-square&logo=nextdotjs&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)

[Architecture](#architecture) • [Core Capabilities](#core-capabilities) • [Quickstart](#quickstart) • [Verification](#verification--evals) • [Specs](./specs.md)

</div>

---

OpsPilot converts untrusted external signals (Slack, Telegram, Gmail/IMAP, webhooks, and scheduled triggers) into grounded, audited actions across company tools. Every payload passes through cryptographic signature verification, Presidio PII/secret redaction, and prompt-injection hardening before reaching an LLM or database, while state-mutating actions pause at a LangGraph `interrupt()` until an operator approves them in the Control Plane.

> [!IMPORTANT]
> External mutations (`create_issue_ticket`, `draft_cms_post`) require an `idempotency_key` and an authenticated operator HITL approval token in the Next.js Control Plane before FastMCP or n8n executes.

## Architecture

![OpsPilot Architecture](./docs/diagrams/architecture.svg)

<sub>Source: <a href="./docs/diagrams/architecture.html">Interactive HTML diagram</a> • Full technical contract: <a href="./specs.md">specs.md</a></sub>

## Core Capabilities

| Layer | Module | Responsibility |
| :--- | :--- | :--- |
| **Ingestion & Security Gate** | `services/api` | HMAC/secret verification, `<3s` `202 Accepted` ack, idempotency, Presidio + regex PII masking, `<untrusted_signal>` hardening |
| **Hybrid RAG Engine** | `packages/rag` | PostgreSQL + `pgvector` HNSW + BM25/FTS with Reciprocal Rank Fusion (RRF), SQL-level tenant/RBAC filtering, atomic versioning |
| **Stateful Orchestrator** | `packages/agents` | LangGraph Supervisor (`PostgresSaver`), Knowledge Q&A, Generator + Critic (`≤3` loops), HITL `interrupt()`, shadow model runner |
| **FastMCP + n8n Execution** | `services/mcp_server`, `n8n/` | Least-privilege RBAC-scoped MCP tools paired with n8n SaaS workflows (Jira, HubSpot, CMS, notifications, DLQ) |
| **Evals & Control Plane** | `evals/`, `apps/web` | Golden RAG (`Recall@5 >= 0.85`), 20+ red-team injection CI suite (`100%` refusal), Langfuse tracing, Next.js HITL dashboard |

## Quickstart

> [!TIP]
> Copy `.env.example` to `.env` before running migrations or starting the API server.

### 1. Backend & Database (`services/api`)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

alembic upgrade head
uvicorn services.api.app.main:app --reload --port 8000
```

### 2. Next.js Control Plane (`apps/web`)

```powershell
cd apps/web
npm ci
npm run dev
```

### 3. Slack API and Queue Processing (Render Free)

The Render Free web service runs the FastAPI application and its in-process
queue worker. Configure the required environment variables in the root
[render.yaml](./render.yaml) Blueprint using the existing production
configuration. Slack event delivery can then target the Render `/ingest/slack`
endpoint, while the Vercel frontend, Supabase database, and Vercel scheduled
drain remain unchanged.

Render Free services spin down after 15 minutes without inbound traffic and
can take about a minute to wake. Before expecting prompt Slack replies, open
the Render `/health` endpoint and wait for `"database": "connected"`.

To run the worker locally:

```powershell
python -m services.api.app.worker
```

## Verification & Evals

```powershell
ruff check packages services tests evals
pytest tests/ evals/ -v
cd apps/web && npm run lint && npm run build
```

## Project Structure

```text
opspilot/
├── services/
│   ├── api/                     # FastAPI ingestion, auth, HITL & admin routes
│   └── mcp_server/              # RBAC-scoped FastMCP tool server
├── packages/
│   ├── core/                    # Settings, async SQLAlchemy DB & session factory
│   ├── rag/                     # PyMuPDF ingestor, chunker, embeddings, RRF retriever
│   ├── agents/                  # LangGraph supervisor, state, LLM router & shadow runner
│   └── channels/                # Outbound channel reply dispatcher
├── apps/web/                    # Next.js Control Plane (HITL approvals, metrics, audit)
├── n8n/workflows/               # SaaS workflow exports (CMS, digest, ticket sync DLQ)
├── alembic/                     # PostgreSQL + pgvector schema migrations
├── evals/                       # Golden RAG & red-team prompt-injection datasets
├── tests/unit/                  # Unit tests (security gate, RAG, graph, MCP, worker)
├── docs/diagrams/               # Architecture diagram (HTML + SVG)
└── specs.md                     # Full technical specification & SLOs
```
