"""Remove author identifiers from ticket integration events."""

from alembic import op

revision = "0007_ticket_event_privacy"
down_revision = "0006_command_inbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE outbox_messages
        SET payload = payload - 'author_id'
        WHERE event_type = 'ticket.created.v1' AND payload ? 'author_id'
        """
    )


def downgrade() -> None:
    # Published integration events keep the same privacy contract after rollback.
    pass
