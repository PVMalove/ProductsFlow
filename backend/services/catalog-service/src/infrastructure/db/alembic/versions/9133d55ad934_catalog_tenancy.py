"""Add tenant attribution and membership without assigning legacy rows."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "9133d55ad934"
down_revision = "162c351234a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("products", "product_images", "product_audit_log"):
        op.add_column(table, sa.Column("tenant_id", UUID(as_uuid=True), nullable=True))
    op.create_table(
        "catalog_tenant_memberships",
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "user_id"),
    )
    op.create_index(
        "ix_catalog_products_tenant_created",
        "products",
        ["tenant_id", "is_active", "created_at", "id"],
    )
    op.create_index(
        "ix_catalog_products_tenant_price",
        "products",
        ["tenant_id", "is_active", "price", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_catalog_products_tenant_price", table_name="products")
    op.drop_index("ix_catalog_products_tenant_created", table_name="products")
    op.drop_table("catalog_tenant_memberships")
    for table in ("product_audit_log", "product_images", "products"):
        op.drop_column(table, "tenant_id")
