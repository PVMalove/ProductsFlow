"""Versioned Catalog view of inventory availability.

Revision ID: 45f4ba7d9961
Revises: 911c40954d24
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "45f4ba7d9961"
down_revision = "911c40954d24"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "catalog_product_stock",
        sa.Column("product_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("available_stock", sa.Integer(), nullable=False),
        sa.Column("reserved_stock", sa.Integer(), nullable=False),
        sa.Column("last_outbox_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "available_stock >= 0 AND reserved_stock >= 0",
            name="ck_catalog_product_stock_nonnegative",
        ),
    )


def downgrade() -> None:
    op.drop_table("catalog_product_stock")
