"""Retain orders without links to deleted customers."""

import sqlalchemy as sa
from alembic import op

revision = "b3c6a3488a70"
down_revision = "fe1ccf225460"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_orders_customer_anonymized"


def upgrade() -> None:
    op.alter_column("orders", "user_id", new_column_name="customer_id", nullable=True)
    op.execute("ALTER INDEX ix_orders_user_id RENAME TO ix_orders_customer_id")
    op.add_column("orders", sa.Column("anonymized_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        _CONSTRAINT, "orders", "(customer_id IS NULL) = (anonymized_at IS NOT NULL)"
    )
    op.create_table(
        "deleted_customers",
        sa.Column("customer_key", sa.LargeBinary(32), primary_key=True),
    )


def downgrade() -> None:
    # Do not invent a customer ID for anonymized orders. PostgreSQL rejects
    # downgrade atomically if any customer link has already been removed.
    op.alter_column("orders", "customer_id", nullable=False)
    op.drop_table("deleted_customers")
    op.drop_constraint(_CONSTRAINT, "orders", type_="check")
    op.drop_column("orders", "anonymized_at")
    op.execute("ALTER INDEX ix_orders_customer_id RENAME TO ix_orders_user_id")
    op.alter_column("orders", "customer_id", new_column_name="user_id")
