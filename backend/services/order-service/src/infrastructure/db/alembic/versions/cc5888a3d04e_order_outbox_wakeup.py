"""Notify the Order outbox worker after committed inserts.

Revision ID: cc5888a3d04e
Revises: 3896a281cecf
"""

from alembic import op

revision = "cc5888a3d04e"
down_revision = "3896a281cecf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION notify_order_outbox_insert() RETURNS trigger AS $$
        BEGIN
            PERFORM pg_notify(TG_ARGV[0], '');
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER reservation_outbox_notify_insert
        AFTER INSERT ON reservation_outbox FOR EACH STATEMENT
        EXECUTE FUNCTION notify_order_outbox_insert('reservation_outbox_inserted');
        """
    )
    op.execute(
        """
        CREATE TRIGGER outbox_messages_notify_insert
        AFTER INSERT ON outbox_messages FOR EACH STATEMENT
        EXECUTE FUNCTION notify_order_outbox_insert('outbox_messages_inserted');
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER outbox_messages_notify_insert ON outbox_messages")
    op.execute("DROP TRIGGER reservation_outbox_notify_insert ON reservation_outbox")
    op.execute("DROP FUNCTION notify_order_outbox_insert()")
