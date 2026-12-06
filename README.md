# OpsPilot

**Autonomous Multi-Agent Knowledge, Triage & Workflow Engine** — turning untrusted incoming signals (Slack, Telegram, Gmail/IMAP, webhooks, and scheduled triggers) into grounded, audited actions across company tools.

## Architecture
1. **Ingestion & Security Gate (`services/api`)**: FastAPI with cryptographic signature verification, `<3s` non-blocking ack, idempotency, Presidio + regex PII/secret masking, and prompt-injection hardening.
2. **Hybrid RAG Engine (`packages/rag`)**: PostgreSQL + `pgvector` + BM25/FTS with Reciprocal Rank Fusion (RRF), SQL-level tenant/RBAC filtering, PyMuPDF ingestion, and atomic document lifecycle versioning.
3. **Stateful Multi-Agent Orchestrator (`packages/agents`)**: LangGraph Supervisor (`PostgresSaver` persistence) routing across Knowledge Q&A, Generator+Critic Content, and HITL-gated Triage & Action, with shadow-model testing.
4. **FastMCP + n8n Hybrid Execution (`services/mcp_server`, `n8n/`)**: Least-privilege RBAC-scoped MCP tools paired with n8n SaaS workflows (Jira, HubSpot, CMS, notifications, DLQ).
5. **Evals & Control Plane (`evals/`, `apps/web`)**: Golden RAG + 20+ red-team injection CI suite, Langfuse observability, and an authenticated Next.js Cost, Quality & HITL Approval Dashboard.

## Quickstart
1. Copy `.env.example` to `.env` and populate credentials.
2. Create Python 3.11+ virtual environment and install dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -e ".[dev]"
   ```
3. Run database migrations:
   ```powershell
   alembic upgrade head
   ```
4. Start the FastAPI server & async worker:
   ```powershell
   uvicorn services.api.app.main:app --reload --port 8000
   ```
5. Start the Next.js Control Plane:
   ```powershell
   cd apps/web
   npm install
   npm run dev
   ```
6. Run tests & evaluations:
   ```powershell
   pytest tests/ evals/ -v
   ```

See [specs.md](./specs.md) for full technical specifications.
