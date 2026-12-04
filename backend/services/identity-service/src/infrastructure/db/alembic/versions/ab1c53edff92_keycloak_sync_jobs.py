"""Add durable per-account Keycloak lifecycle jobs."""

from alembic import op
import sqlalchemy as sa

revision = "ab1c53edff92"
down_revision = "2a1a18ab348a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "keycloak_sync_jobs",
        sa.Column(
            "user_id", sa.Uuid(),
            sa.ForeignKey("keycloak_profile_links.user_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("desired_enabled", sa.Boolean(), nullable=False),
        sa.Column("revoke_pending", sa.Boolean(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "next_attempt_at", sa.DateTime(timezone=True),
            nullable=False, server_default=sa.func.now(),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("last_failure", sa.Text()),
    )
    op.create_index(
        "ix_keycloak_sync_jobs_due", "keycloak_sync_jobs", ["next_attempt_at"],
        postgresql_where=sa.text("completed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("keycloak_sync_jobs")
