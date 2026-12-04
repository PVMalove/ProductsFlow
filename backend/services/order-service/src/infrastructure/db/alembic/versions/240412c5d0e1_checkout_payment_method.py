"""Store the checkout PSP reference until the reservation resolves."""

from alembic import op
import sqlalchemy as sa

revision = "240412c5d0e1"
down_revision = "92d2ae7a155c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("payment_method_token", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "payment_method_token")
