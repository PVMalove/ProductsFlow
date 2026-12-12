"""Persist the independent Inventory Kafka relay queue."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "e36ad057c410"
down_revision = "48f2a917db60"

_EVENT_TYPES = """
    'inventory.adjusted.v1', 'inventory.reserved.v1',
    'inventory.allocated.v1', 'inventory.released.v1', 'inventory.stock_updated.v1'
"""


def upgrade() -> None:
    op.create_table(
        "inventory_kafka_outbox",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("aggregate_type", sa.Text(), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trace_context", sa.Text()),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("lease_id", sa.Uuid()),
    )
    op.create_index(
        "ix_inventory_kafka_outbox_due",
        "inventory_kafka_outbox",
        [sa.text("COALESCE(next_attempt_at, occurred_at)"), "id"],
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.execute("""
        CREATE FUNCTION enqueue_inventory_kafka_outbox() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO inventory_kafka_outbox
                (id, aggregate_type, aggregate_id, event_type, payload,
                 occurred_at, trace_context)
            VALUES (NEW.id, NEW.aggregate_type, NEW.aggregate_id, NEW.event_type,
                    NEW.payload, NEW.occurred_at, NEW.trace_context);
            RETURN NEW;
        END
        $$
        """)
    op.execute(f"""
        CREATE TRIGGER inventory_kafka_outbox_insert AFTER INSERT ON outbox_messages
            FOR EACH ROW WHEN (NEW.event_type IN ({_EVENT_TYPES}))
            EXECUTE FUNCTION enqueue_inventory_kafka_outbox()
        """)
    op.execute(f"""
        INSERT INTO inventory_kafka_outbox
            (id, aggregate_type, aggregate_id, event_type, payload, occurred_at,
             trace_context)
        SELECT id, aggregate_type, aggregate_id, event_type, payload, occurred_at,
               trace_context
        FROM outbox_messages WHERE event_type IN ({_EVENT_TYPES})
        """)

    # Authoritative snapshots seed the new view even after cleanup of old events.
    # Use the same sequence so later transactional events always supersede them.
    op.execute("""
        INSERT INTO inventory_kafka_outbox
            (id, aggregate_type, aggregate_id, event_type, payload, occurred_at)
        SELECT nextval(pg_get_serial_sequence('outbox_messages', 'id')),
               'Inventory', product_id, 'inventory.stock_updated.v1',
               jsonb_build_object(
                   'product_id', product_id, 'available_stock', quantity - reserved,
                   'reserved_stock', reserved),
               now()
        FROM inventory
        """)
    op.execute("""
        INSERT INTO inventory_kafka_outbox
            (id, aggregate_type, aggregate_id, event_type, payload, occurred_at)
        SELECT nextval(pg_get_serial_sequence('outbox_messages', 'id')),
               'Reservation', r.order_id, 'inventory.reservation_snapshot.v1',
               jsonb_build_object(
                   'order_id', r.order_id, 'status', r.status,
                   'expires_at', r.expires_at,
                   'confirmed_lines', COALESCE(lines.confirmed, '[]'::jsonb),
                   'unavailable_lines', COALESCE(lines.unavailable, '[]'::jsonb)),
               now()
        FROM reservations r
        LEFT JOIN LATERAL (
            SELECT
                jsonb_agg(jsonb_build_object('product_id', product_id, 'quantity', quantity)
                          ORDER BY product_id) FILTER (WHERE status = 'confirmed') AS confirmed,
                jsonb_agg(jsonb_build_object('product_id', product_id, 'requested_quantity', quantity)
                          ORDER BY product_id) FILTER (WHERE status = 'unavailable') AS unavailable
            FROM reservation_lines WHERE reservation_id = r.order_id
        ) lines ON true
        """)


def downgrade() -> None:
    op.execute("DROP TRIGGER inventory_kafka_outbox_insert ON outbox_messages")
    op.execute("DROP FUNCTION enqueue_inventory_kafka_outbox()")
    op.drop_table("inventory_kafka_outbox")
