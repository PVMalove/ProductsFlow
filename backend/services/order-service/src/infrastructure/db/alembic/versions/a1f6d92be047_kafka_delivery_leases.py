"""Release PostgreSQL locks before publishing Order events to Kafka."""

import sqlalchemy as sa
from alembic import op

revision = "a1f6d92be047"
down_revision = "c9782a5e9061"


def upgrade() -> None:
    op.add_column("order_kafka_delivery", sa.Column("lease_token", sa.Uuid()))
    op.add_column(
        "order_kafka_delivery",
        sa.Column("leased_until", sa.DateTime(timezone=True)),
    )
    op.create_check_constraint(
        "ck_order_kafka_delivery_lease",
        "order_kafka_delivery",
        "(lease_token IS NULL) = (leased_until IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_order_kafka_delivery_lease", "order_kafka_delivery", type_="check"
    )
    op.drop_column("order_kafka_delivery", "leased_until")
    op.drop_column("order_kafka_delivery", "lease_token")
