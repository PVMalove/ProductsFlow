"""Preserve Kafka event IDs when retrying preexisting deliveries."""

import sqlalchemy as sa
from alembic import op

revision = "c9782a5e9061"
down_revision = "b3c6a3488a70"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "order_kafka_delivery",
        sa.Column(
            "legacy_event_id", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
    )
    op.alter_column(
        "order_kafka_delivery", "legacy_event_id", server_default=sa.false()
    )


def downgrade() -> None:
    op.drop_column("order_kafka_delivery", "legacy_event_id")
