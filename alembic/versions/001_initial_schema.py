"""Initial OpsPilot schema with pgvector, inbound_events, RAG lifecycle, HITL, budgets, audit, shadow evals.

Revision ID: 001_initial_schema
Revises:
Create Date: 2026-12-06
"""

from alembic import op

revision = "001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector;")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS inbound_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            idempotency_key TEXT UNIQUE NOT NULL,
            tenant_id TEXT NOT NULL,
            source TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            raw_sha256 TEXT NOT NULL,
            sanitized_text TEXT NOT NULL,
            redaction_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
            injection_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            thread_id TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            locked_at TIMESTAMPTZ,
            last_error TEXT,
            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_inbound_events_status_created
            ON inbound_events (status, created_at)
            WHERE status IN ('pending', 'processing');
        CREATE INDEX IF NOT EXISTS idx_inbound_events_tenant ON inbound_events (tenant_id);

        CREATE TABLE IF NOT EXISTS documents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id TEXT NOT NULL,
            doc_key TEXT NOT NULL,
            title TEXT NOT NULL,
            doc_type TEXT NOT NULL DEFAULT 'runbook',
            role_scope TEXT[] NOT NULL DEFAULT ARRAY['default'],
            source_uri TEXT,
            content_hash TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_documents_active_key
            ON documents (tenant_id, doc_key, is_active);

        CREATE TABLE IF NOT EXISTS document_chunks (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            tenant_id TEXT NOT NULL,
            role_scope TEXT[] NOT NULL DEFAULT ARRAY['default'],
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            chunk_index INTEGER NOT NULL,
            content TEXT NOT NULL,
            token_count INTEGER NOT NULL DEFAULT 0,
            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
            embedding vector(768),
            tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_chunks_tenant_active
            ON document_chunks (tenant_id, is_active);
        CREATE INDEX IF NOT EXISTS idx_chunks_tsv_gin
            ON document_chunks USING GIN (tsv);
        CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
            ON document_chunks USING hnsw (embedding vector_cosine_ops);

        CREATE TABLE IF NOT EXISTS hitl_approvals (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            thread_id TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            original_payload JSONB NOT NULL,
            edited_payload JSONB,
            status TEXT NOT NULL DEFAULT 'pending',
            approved_by TEXT,
            approved_at TIMESTAMPTZ,
            decision_reason TEXT,
            idempotency_key TEXT UNIQUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_hitl_status ON hitl_approvals (status, created_at DESC);

        CREATE TABLE IF NOT EXISTS tenant_budgets (
            tenant_id TEXT PRIMARY KEY,
            max_requests_per_min INTEGER NOT NULL DEFAULT 60,
            daily_token_cap INTEGER NOT NULL DEFAULT 500000,
            daily_usd_cap DOUBLE PRECISION NOT NULL DEFAULT 10.0,
            tokens_used_today INTEGER NOT NULL DEFAULT 0,
            usd_used_today DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            budget_date DATE NOT NULL DEFAULT CURRENT_DATE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            actor TEXT NOT NULL,
            resource TEXT,
            action TEXT NOT NULL,
            outcome TEXT NOT NULL,
            details JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs (created_at DESC);

        CREATE TABLE IF NOT EXISTS shadow_eval_runs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            thread_id TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            workflow TEXT NOT NULL,
            primary_model TEXT NOT NULL,
            shadow_model TEXT NOT NULL,
            primary_output TEXT NOT NULL,
            shadow_output TEXT NOT NULL,
            primary_latency_ms INTEGER NOT NULL,
            shadow_latency_ms INTEGER NOT NULL,
            primary_tokens INTEGER NOT NULL DEFAULT 0,
            shadow_tokens INTEGER NOT NULL DEFAULT 0,
            primary_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            shadow_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            quality_score DOUBLE PRECISION,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_shadow_runs_created ON shadow_eval_runs (created_at DESC);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS shadow_eval_runs;
        DROP TABLE IF EXISTS audit_logs;
        DROP TABLE IF EXISTS tenant_budgets;
        DROP TABLE IF EXISTS hitl_approvals;
        DROP TABLE IF EXISTS document_chunks;
        DROP TABLE IF EXISTS documents;
        DROP TABLE IF EXISTS inbound_events;
        """
    )
