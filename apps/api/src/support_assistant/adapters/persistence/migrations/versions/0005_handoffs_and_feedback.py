"""Handoffs (escalations), agent feedback on AI answers, and per-message outcome metadata.

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE messages ADD COLUMN meta jsonb NOT NULL DEFAULT '{}'::jsonb")
    op.execute(
        """
        CREATE TABLE handoffs (
            id                uuid PRIMARY KEY,
            conversation_id   uuid        NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            reason            text        NOT NULL,
            priority          text        NOT NULL CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
            status            text        NOT NULL CHECK (status IN ('open', 'claimed', 'resolved')),
            intent            text        NOT NULL,
            summary           text        NOT NULL,
            tried             jsonb       NOT NULL DEFAULT '[]'::jsonb,
            sources           jsonb       NOT NULL DEFAULT '[]'::jsonb,
            created_at        timestamptz NOT NULL,
            requester_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            customer_id       text,
            contact_email     text,
            claimed_by        uuid REFERENCES users(id) ON DELETE SET NULL,
            claimed_at        timestamptz,
            resolved_at       timestamptz,
            resolution_note   text,
            CHECK (status <> 'claimed' OR claimed_by IS NOT NULL OR claimed_at IS NOT NULL),
            CHECK (status <> 'resolved' OR resolved_at IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX handoffs_queue_idx ON handoffs (status, created_at)")
    # At most one live handoff per conversation, enforced by the database, not just the service.
    op.execute(
        "CREATE UNIQUE INDEX handoffs_one_active_idx ON handoffs (conversation_id) "
        "WHERE status <> 'resolved'"
    )
    op.execute(
        """
        CREATE TABLE answer_feedback (
            message_id    uuid NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
            agent_user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            rating        text NOT NULL CHECK (rating IN ('up', 'down')),
            note          text NOT NULL DEFAULT '',
            created_at    timestamptz NOT NULL,
            PRIMARY KEY (message_id, agent_user_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS answer_feedback")
    op.execute("DROP TABLE IF EXISTS handoffs")
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS meta")
