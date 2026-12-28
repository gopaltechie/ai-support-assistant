"""Documents and chunks with pgvector (HNSW) and full-text (GIN) indexes.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

EMBEDDING_DIM = 768  # must match Settings.embedding_dim (checked at startup)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE documents (
            id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            source_path   text        NOT NULL UNIQUE,
            title         text        NOT NULL,
            format        text        NOT NULL,
            content_hash  text        NOT NULL,
            audience      text        NOT NULL CHECK (audience IN ('public', 'customer', 'internal')),
            version       integer     NOT NULL CHECK (version >= 0),
            status        text        NOT NULL CHECK (status IN ('active', 'failed')),
            chunk_count   integer     NOT NULL DEFAULT 0,
            error         text,
            ingested_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE chunks (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id  uuid    NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            ordinal      integer NOT NULL,
            text         text    NOT NULL,
            heading_path text[]  NOT NULL DEFAULT '{{}}',
            heading_text text    NOT NULL DEFAULT '',
            locator      text,
            embedding    vector({EMBEDDING_DIM}) NOT NULL,
            tsv          tsvector GENERATED ALWAYS AS (
                to_tsvector('english', heading_text || ' ' || text)
            ) STORED,
            UNIQUE (document_id, ordinal)
        )
        """
    )
    op.execute(
        "CREATE INDEX chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops)"
    )
    op.execute("CREATE INDEX chunks_tsv_gin ON chunks USING gin (tsv)")
    op.execute("CREATE INDEX documents_audience_status ON documents (audience, status)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS chunks")
    op.execute("DROP TABLE IF EXISTS documents")
