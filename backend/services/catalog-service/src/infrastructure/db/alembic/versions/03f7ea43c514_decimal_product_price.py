"""Preserve product prices in the PostgreSQL write model."""

import sqlalchemy as sa
from alembic import op

revision = "03f7ea43c514"
down_revision = "9133d55ad934"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Use the round-trip text form, avoiding float8 -> numeric's 15-digit cast.
    op.execute("SET LOCAL extra_float_digits = 3")
    op.alter_column(
        "products",
        "price",
        existing_type=sa.Float(),
        type_=sa.Numeric(),
        postgresql_using="price::text::numeric",
    )


def downgrade() -> None:
    op.alter_column(
        "products",
        "price",
        existing_type=sa.Numeric(),
        type_=sa.Float(),
        postgresql_using="price::double precision",
    )
