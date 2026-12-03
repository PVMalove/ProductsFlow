"""Backfill unsent order sales events and index the saga command lookup.

Revision ID: 3896a281cecf
Revises: 0e36b15a4f29
"""

import sqlalchemy as sa
from alembic import op

revision = "3896a281cecf"
down_revision = "0e36b15a4f29"
branch_labels = None
depends_on = None

_INDEX = "ix_reservation_outbox_order_id_command_type"


def upgrade() -> None:
    op.create_index(_INDEX, "reservation_outbox", ["order_id", "command_type"])
    op.execute(
        sa.text(
            """
            WITH sales AS (
                SELECT event.id,
                       jsonb_agg(jsonb_build_object(
                           'product_id', line.product_id, 'quantity', line.quantity
                       ) ORDER BY line.product_id) AS items
                FROM outbox_messages AS event
                JOIN order_lines AS line ON line.order_id = event.aggregate_id
                WHERE event.event_type = 'order.completed.v1'
                  AND event.published_at IS NULL
                  AND NOT (event.payload ? 'items')
                GROUP BY event.id
            )
            UPDATE outbox_messages AS event
            SET payload = event.payload || jsonb_build_object(
                'items', sales.items, 'completed_at', event.occurred_at
            )
            FROM sales
            WHERE event.id = sales.id AND event.published_at IS NULL
            """
        )
    )


def downgrade() -> None:
    # The extra event fields are compatible with pre-upgrade readers.
    op.drop_index(_INDEX, table_name="reservation_outbox")
