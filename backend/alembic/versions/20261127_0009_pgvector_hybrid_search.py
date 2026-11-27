"""pgvector embeddings and full-text search on document chunks

Adds:
- the pgvector extension,
- document_chunks.embedding_vector (vector(768)) with an HNSW cosine index,
- document_chunks.embedding_model, recording which model produced the vector,
- document_chunks.content_tsv, a generated tsvector with a GIN index.

The legacy JSON ``embedding`` column becomes nullable and is no longer read.
Existing chunks keep working for keyword search; run
``python -m scripts.reindex_documents`` after deploying to rebuild their vectors.

Revision ID: 20261127_0009
Revises: f1918ae1ec94
Create Date: 2026-11-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261127_0009"
down_revision: str | Sequence[str] | None = "f1918ae1ec94"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EMBEDDING_DIMENSION = 768


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.alter_column("document_chunks", "embedding", existing_type=sa.JSON(), nullable=True)
    op.execute(f"ALTER TABLE document_chunks ADD COLUMN embedding_vector vector({EMBEDDING_DIMENSION})")
    op.add_column("document_chunks", sa.Column("embedding_model", sa.String(length=100), nullable=True))
    op.execute(
        "ALTER TABLE document_chunks ADD COLUMN content_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('english', content)) STORED"
    )

    op.execute(
        "CREATE INDEX ix_document_chunks_embedding_hnsw ON document_chunks "
        "USING hnsw (embedding_vector vector_cosine_ops)"
    )
    op.execute("CREATE INDEX ix_document_chunks_content_tsv ON document_chunks USING gin (content_tsv)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_document_chunks_content_tsv")
    op.execute("DROP INDEX IF EXISTS ix_document_chunks_embedding_hnsw")
    op.drop_column("document_chunks", "content_tsv")
    op.drop_column("document_chunks", "embedding_model")
    op.drop_column("document_chunks", "embedding_vector")
    # Chunks created after the upgrade have no JSON vectors, so they cannot be
    # restored to NOT NULL; delete them so the old schema stays consistent.
    op.execute("DELETE FROM document_chunks WHERE embedding IS NULL")
    op.alter_column("document_chunks", "embedding", existing_type=sa.JSON(), nullable=False)
