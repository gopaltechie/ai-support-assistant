"""Mock CRM tables and the append-only audit log.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE crm_customers (
            customer_id    text PRIMARY KEY,
            full_name      text    NOT NULL,
            email          text    NOT NULL,
            tier           text    NOT NULL,
            member_since   date    NOT NULL,
            loyalty_points integer NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        """
        CREATE TABLE crm_orders (
            order_id              text PRIMARY KEY,
            customer_id           text    NOT NULL REFERENCES crm_customers(customer_id),
            placed_on             date    NOT NULL,
            status                text    NOT NULL
                CHECK (status IN ('processing', 'shipped', 'delivered', 'cancelled', 'returned')),
            total_cents           integer NOT NULL,
            currency              text    NOT NULL DEFAULT 'USD',
            items                 jsonb   NOT NULL DEFAULT '[]'::jsonb,
            carrier               text,
            tracking_number       text,
            estimated_delivery    date,
            delivered_on          date,
            return_eligible_until date
        )
        """
    )
    op.execute("CREATE INDEX crm_orders_customer_idx ON crm_orders (customer_id, placed_on DESC)")
    op.execute(
        """
        CREATE TABLE crm_subscriptions (
            customer_id text PRIMARY KEY REFERENCES crm_customers(customer_id),
            plan        text    NOT NULL,
            status      text    NOT NULL CHECK (status IN ('active', 'past_due', 'cancelled')),
            price_cents integer NOT NULL,
            currency    text    NOT NULL DEFAULT 'USD',
            renews_on   date
        )
        """
    )
    op.execute(
        """
        CREATE TABLE crm_tickets (
            ticket_id      text PRIMARY KEY,
            customer_id    text NOT NULL REFERENCES crm_customers(customer_id),
            subject        text NOT NULL,
            status         text NOT NULL CHECK (status IN ('open', 'pending', 'resolved')),
            opened_on      date NOT NULL,
            last_update_on date NOT NULL
        )
        """
    )
    op.execute(
        "CREATE INDEX crm_tickets_customer_idx ON crm_tickets (customer_id, last_update_on DESC)"
    )

    op.execute(
        """
        CREATE TABLE audit_events (
            id              bigserial PRIMARY KEY,
            occurred_at     timestamptz NOT NULL,
            actor_user_id   text        NOT NULL,
            customer_id     text        NOT NULL,
            action          text        NOT NULL,
            resource        text,
            outcome         text        NOT NULL,
            request_id      text        NOT NULL,
            conversation_id text,
            detail          jsonb       NOT NULL DEFAULT '{}'::jsonb
        )
        """
    )
    op.execute("CREATE INDEX audit_customer_idx ON audit_events (customer_id, id DESC)")
    # Append-only: even the application role cannot rewrite history.
    op.execute(
        """
        CREATE FUNCTION audit_events_immutable() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_events_no_update_delete
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION audit_events_immutable()
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_events_no_truncate
        BEFORE TRUNCATE ON audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION audit_events_immutable()
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS audit_events")
    op.execute("DROP FUNCTION IF EXISTS audit_events_immutable()")
    for table in ("crm_tickets", "crm_subscriptions", "crm_orders", "crm_customers"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
