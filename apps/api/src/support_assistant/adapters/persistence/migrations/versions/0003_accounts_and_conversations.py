"""Users, sessions, conversations and messages.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE users (
            id              uuid PRIMARY KEY,
            username        text        NOT NULL UNIQUE CHECK (username = lower(username)),
            password_hash   text        NOT NULL,
            role            text        NOT NULL CHECK (role IN ('customer', 'agent', 'admin')),
            display_name    text        NOT NULL,
            customer_id     text,
            failed_attempts integer     NOT NULL DEFAULT 0,
            locked_until    timestamptz,
            disabled        boolean     NOT NULL DEFAULT false,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CHECK (role <> 'customer' OR customer_id IS NOT NULL)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE sessions (
            token_hash   text PRIMARY KEY,
            user_id      uuid        NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at   timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            expires_at   timestamptz NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX sessions_user_idx ON sessions (user_id)")
    op.execute("CREATE INDEX sessions_expires_idx ON sessions (expires_at)")
    op.execute(
        """
        CREATE TABLE conversations (
            id            uuid PRIMARY KEY,
            owner_user_id uuid REFERENCES users(id) ON DELETE CASCADE,
            created_at    timestamptz NOT NULL
        )
        """
    )
    op.execute(
        "CREATE INDEX conversations_owner_idx ON conversations (owner_user_id, created_at DESC)"
    )
    op.execute(
        """
        CREATE TABLE messages (
            id              uuid PRIMARY KEY,
            conversation_id uuid        NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            seq             bigserial   NOT NULL,
            role            text        NOT NULL CHECK (role IN ('user', 'assistant')),
            content         text        NOT NULL,
            citations       jsonb       NOT NULL DEFAULT '[]'::jsonb,
            created_at      timestamptz NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX messages_conversation_idx ON messages (conversation_id, seq)")


def downgrade() -> None:
    for table in ("messages", "conversations", "sessions", "users"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
