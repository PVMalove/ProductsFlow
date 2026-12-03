"""Project sold orders and product sales totals.

Revision ID: 911c40954d24
Revises: b7c4d9e2a610
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "911c40954d24"
down_revision = "b7c4d9e2a610"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "catalog_applied_sales_orders",
        sa.Column("order_id", postgresql.UUID(as_uuid=True), primary_key=True),
    )
    op.create_table(
        "catalog_product_sales",
        sa.Column("product_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("total_sold", sa.BigInteger(), nullable=False),
        sa.Column("last_sold_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("total_sold > 0", name="ck_catalog_product_sales_total_positive"),
    )


def downgrade() -> None:
    op.drop_table("catalog_product_sales")
    op.drop_table("catalog_applied_sales_orders")
