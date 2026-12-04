"""Wake the dispatcher when its outbox receives committed rows.

Revision ID: 7a512e2e37b9
Revises: 596a5b9185b8
"""

from alembic import op

revision = "7a512e2e37b9"
down_revision = "596a5b9185b8"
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
