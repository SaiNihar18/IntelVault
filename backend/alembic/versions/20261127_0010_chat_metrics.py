"""chat_metrics: per-question pipeline metrics and user feedback

Revision ID: 20261127_0010
Revises: 20261127_0009
Create Date: 2026-11-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261127_0010"
down_revision: str | Sequence[str] | None = "20261127_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_metrics",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chat_session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("chat_sessions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "assistant_message_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("chat_messages.id", ondelete="SET NULL"),
            nullable=True,
            unique=True,
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="ok"),
        sa.Column("error_type", sa.String(100), nullable=True),
        sa.Column("total_ms", sa.Float(), nullable=False),
        sa.Column("condense_ms", sa.Float(), nullable=True),
        sa.Column("retrieval_ms", sa.Float(), nullable=True),
        sa.Column("generation_ms", sa.Float(), nullable=True),
        sa.Column("best_similarity", sa.Float(), nullable=True),
        sa.Column("retrieved_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cited_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("used_context", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("declined", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("follow_up_rewritten", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("reranked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("llm_model", sa.String(100), nullable=True),
        sa.Column("embedding_model", sa.String(100), nullable=True),
        sa.Column("feedback", sa.SmallInteger(), nullable=True),
        sa.Column("feedback_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_chat_metrics_workspace_created", "chat_metrics", ["workspace_id", "created_at"])
    op.execute("ALTER TABLE chat_metrics ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_chat_metrics_workspace_created", table_name="chat_metrics")
    op.drop_table("chat_metrics")
