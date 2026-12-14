"""Add fenced Support outbox leases, retention and insert notifications."""

import sqlalchemy as sa
from alembic import op

revision = "0012_outbox_leases"
down_revision = "0011_telegram_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("outbox_messages", sa.Column("lease_id", sa.Uuid(), nullable=True))
    op.create_index(
        "ix_outbox_messages_due",
        "outbox_messages",
        [sa.text("COALESCE(next_attempt_at, occurred_at)"), "id"],
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.create_index(
        "ix_outbox_messages_retention",
        "outbox_messages",
        ["published_at", "id"],
        postgresql_where=sa.text("published_at IS NOT NULL"),
    )
    op.execute("""
        CREATE FUNCTION notify_outbox_insert() RETURNS trigger AS $$
        BEGIN
            PERFORM pg_notify('outbox_messages_inserted', '');
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE TRIGGER outbox_messages_notify_insert
        AFTER INSERT ON outbox_messages FOR EACH STATEMENT
        EXECUTE FUNCTION notify_outbox_insert()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER outbox_messages_notify_insert ON outbox_messages")
    op.execute("DROP FUNCTION notify_outbox_insert()")
    op.drop_index("ix_outbox_messages_retention", "outbox_messages")
    op.drop_index("ix_outbox_messages_due", "outbox_messages")
    op.drop_column("outbox_messages", "lease_id")
