"""Add opaque cart versions for confirmed checkout."""

from alembic import op
import sqlalchemy as sa

revision = "92d2ae7a155c"
down_revision = "cc5888a3d04e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "carts",
        sa.Column(
            "version",
            sa.Uuid(),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
    )


def downgrade() -> None:
    op.drop_column("carts", "version")
