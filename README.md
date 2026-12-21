<div align="center">

# OpsPilot

**Autonomous Multi-Agent Knowledge, Triage & Workflow Engine**

[![CI](https://img.shields.io/github/actions/workflow/status/jaypiasco/opspilot/ci.yml?branch=main&label=CI&style=flat-square)](https://github.com/jaypiasco/opspilot/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-PostgresSaver-1C3C3C?style=flat-square)
![Next.js](https://img.shields.io/badge/Control%20Plane-Next.js-000000?style=flat-square&logo=nextdotjs&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)

[Architecture](#architecture) • [Core Capabilities](#core-capabilities) • [Quickstart](#quickstart) • [Verification](#verification--evals) • [Specs](./specs.md)

</div>

---

OpsPilot converts untrusted external signals (Slack, Telegram, Email, webhooks, and scheduled triggers) into grounded, audited actions across company tools. Every payload passes through signature verification (Slack/Telegram/webhook), regex + optional Presidio PII/secret redaction, and prompt-injection hardening before reaching an LLM or database, while state-mutating actions pause at a LangGraph `interrupt()` until an operator approves them in the Control Plane.

> [!IMPORTANT]
> External mutations (`create_issue_ticket`, `draft_cms_post`) require an `idempotency_key` and an authenticated operator HITL approval token in the Next.js Control Plane before FastAPI dispatches them to n8n webhooks (FastMCP also enforces this token on its mutating tools).

## Architecture

![OpsPilot Architecture](./docs/diagrams/architecture.svg)

<sub>Source: <a href="./docs/diagrams/architecture.html">Interactive HTML diagram</a> • Full technical contract: <a href="./specs.md">specs.md</a></sub>

## Core Capabilities

| Layer | Module | Responsibility |
| :--- | :--- | :--- |
| **Ingestion & Security Gate** | `services/api` | Slack/Telegram/webhook signature checks, `<3s` `202 Accepted` ack, idempotency, regex + optional Presidio PII masking, `<untrusted_signal>` hardening |
| **Hybrid RAG Engine** | `packages/rag` | PostgreSQL + `pgvector` HNSW + BM25/FTS with Reciprocal Rank Fusion (RRF), SQL-level tenant/RBAC filtering, atomic versioning |
| **Stateful Orchestrator** | `packages/agents` | LangGraph Supervisor (`PostgresSaver`), Knowledge Q&A (+ Slack/Telegram replies), Generator + Critic (`≤3` loops), triage enrichment, HITL `interrupt()`, shadow model runner |
| **FastMCP + n8n Execution** | `services/mcp_server`, `n8n/` | RBAC-scoped FastMCP (`search_runbooks` for QA) and n8n SaaS workflows (Jira, HubSpot, CMS, notifications, DLQ) dispatched on HITL approval |
| **Evals & Control Plane** | `evals/`, `apps/web` | Golden RAG (`Recall@5 >= 0.85`), 20+ red-team injection CI suite (`100%` refusal), Langfuse tracing, Next.js HITL dashboard (Cognito/JWT RBAC) |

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
