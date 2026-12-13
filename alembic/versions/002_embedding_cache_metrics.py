"""Persist embedding cache telemetry across API restarts.

Revision ID: 002_embedding_cache_metrics
Revises: 001_initial_schema
"""

from alembic import op

revision = "002_embedding_cache_metrics"
down_revision = "001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS embedding_cache_metrics (
            instance_id TEXT PRIMARY KEY,
            hits BIGINT NOT NULL DEFAULT 0,
            misses BIGINT NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS embedding_cache_metrics;")
