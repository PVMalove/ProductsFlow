"""Persist deadlines for order saga steps.

Revision ID: 0e36b15a4f29
Revises: 225840d6a75f
"""

from datetime import timedelta

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0e36b15a4f29"
down_revision = "225840d6a75f"
branch_labels = None
depends_on = None

_INDEX = "ix_orders_saga_deadline_at"
_WAITING_STEPS = (
    "awaiting_reservation",
    "awaiting_authorization",
    "awaiting_allocation",
    "awaiting_capture",
    "compensating",
)


def upgrade() -> None:
    op.add_column("orders", sa.Column("saga_deadline_at", sa.DateTime(timezone=True)))

    orders = sa.table(
        "orders",
        sa.column("id", postgresql.UUID()),
        sa.column("saga_step", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("saga_deadline_at", sa.DateTime(timezone=True)),
    )
    transitions = sa.table(
        "order_saga_transitions",
        sa.column("id", sa.BigInteger()),
        sa.column("order_id", postgresql.UUID()),
        sa.column("occurred_at", sa.DateTime(timezone=True)),
    )
    last_transition = (
        sa.select(transitions.c.occurred_at)
        .where(transitions.c.order_id == orders.c.id)
        .order_by(transitions.c.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    op.execute(
        orders.update()
        .where(orders.c.saga_step.in_(_WAITING_STEPS))
        .values(
            saga_deadline_at=sa.func.coalesce(last_transition, orders.c.created_at)
            + sa.literal(timedelta(minutes=3))
        )
    )
    op.create_index(
        _INDEX,
        "orders",
        ["saga_deadline_at"],
        postgresql_where=orders.c.saga_deadline_at.is_not(None),
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="orders")
    op.drop_column("orders", "saga_deadline_at")
