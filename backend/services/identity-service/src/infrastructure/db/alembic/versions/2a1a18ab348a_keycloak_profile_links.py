"""Link immutable Keycloak subjects to ProductsFlow profiles."""

from alembic import op
import sqlalchemy as sa

revision = "2a1a18ab348a"
down_revision = "4f6a9b8c2d10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keycloak_profile_links",
        sa.Column(
            "user_id", sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("issuer", sa.Text(), nullable=False),
        sa.Column("subject", sa.Uuid(), nullable=False),
        sa.UniqueConstraint("issuer", "subject", name="uq_keycloak_profile_links_subject"),
    )


def downgrade() -> None:
    op.drop_table("keycloak_profile_links")
