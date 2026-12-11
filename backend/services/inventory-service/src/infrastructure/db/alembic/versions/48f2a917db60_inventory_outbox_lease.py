"""Add Inventory outbox lease tokens and index ready records.

Revision ID: 48f2a917db60
Revises: 7a512e2e37b9
"""

import sqlalchemy as sa
from alembic import op

revision = "48f2a917db60"
down_revision = "7a512e2e37b9"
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


def downgrade() -> None:
    op.drop_index("ix_outbox_messages_due", "outbox_messages")
    op.drop_column("outbox_messages", "lease_id")
