"""Publish an initial stock snapshot for existing products.

Revision ID: 596a5b9185b8
Revises: c2efd7fcab13
"""

from alembic import op

revision = "596a5b9185b8"
down_revision = "c2efd7fcab13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO outbox_messages
            (aggregate_type, aggregate_id, event_type, payload, occurred_at)
        SELECT 'Inventory', product_id, 'inventory.stock_updated.v1',
               jsonb_build_object('product_id', product_id,
                                  'available_stock', quantity - reserved,
                                  'reserved_stock', reserved),
               now()
        FROM inventory
        """
    )


def downgrade() -> None:
    # Native v1 subscribers can still process the snapshots after rollback.
    pass
