"""Add fencing tokens and due/retention indexes for Identity outbox."""

import sqlalchemy as sa
from alembic import op

revision = "d498f5010be4"
down_revision = "b32dca8e7321"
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


def downgrade() -> None:
    op.drop_index("ix_outbox_messages_retention", "outbox_messages")
    op.drop_index("ix_outbox_messages_due", "outbox_messages")
    op.drop_column("outbox_messages", "lease_id")
