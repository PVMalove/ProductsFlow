"""Store the HTTP owner of a payment authorization.

Revision ID: 66ba25aa78ad
Revises: b611da1d508d
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "66ba25aa78ad"
down_revision = "b611da1d508d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "payment_authorizations",
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("payment_authorizations", "owner_id")
