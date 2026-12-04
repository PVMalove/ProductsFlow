"""Wake the dispatcher when its outbox receives committed rows.

Revision ID: a96351f7a285
Revises: 66ba25aa78ad
"""

from alembic import op

revision = "a96351f7a285"
down_revision = "66ba25aa78ad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION notify_outbox_insert() RETURNS trigger AS $$
        BEGIN
            PERFORM pg_notify('outbox_messages_inserted', '');
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER outbox_messages_notify_insert
        AFTER INSERT ON outbox_messages FOR EACH STATEMENT
        EXECUTE FUNCTION notify_outbox_insert();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER outbox_messages_notify_insert ON outbox_messages")
    op.execute("DROP FUNCTION notify_outbox_insert()")
