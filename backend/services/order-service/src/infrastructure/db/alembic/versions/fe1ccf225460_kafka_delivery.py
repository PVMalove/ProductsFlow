"""Track Kafka delivery separately from the RabbitMQ outbox."""

import sqlalchemy as sa
from alembic import op

revision = "fe1ccf225460"
down_revision = "240412c5d0e1"


def upgrade() -> None:
    op.create_table(
        "order_kafka_delivery",
        sa.Column(
            "outbox_id",
            sa.BigInteger(),
            sa.ForeignKey("outbox_messages.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_order_kafka_delivery_due",
        "order_kafka_delivery",
        ["next_attempt_at", "outbox_id"],
        postgresql_where=sa.text("delivered_at IS NULL"),
    )
    op.execute(
        """
        CREATE FUNCTION enqueue_order_kafka_delivery() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO order_kafka_delivery (outbox_id) VALUES (NEW.id);
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER order_completed_kafka_outbox AFTER INSERT ON outbox_messages
            FOR EACH ROW WHEN (NEW.event_type = 'order.completed.v1')
            EXECUTE FUNCTION enqueue_order_kafka_delivery()
        """
    )
    op.execute(
        """
        INSERT INTO order_kafka_delivery (outbox_id)
        SELECT id FROM outbox_messages
        WHERE event_type = 'order.completed.v1' AND published_at IS NULL
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER order_completed_kafka_outbox ON outbox_messages")
    op.execute("DROP FUNCTION enqueue_order_kafka_delivery()")
    op.drop_table("order_kafka_delivery")
