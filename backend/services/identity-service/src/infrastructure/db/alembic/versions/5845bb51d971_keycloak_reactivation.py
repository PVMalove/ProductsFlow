"""Track asynchronous Keycloak reactivation operations."""

import sqlalchemy as sa
from alembic import op

revision = "5845bb51d971"
down_revision = "d498f5010be4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("pending_reactivation_id", sa.Uuid()))
    op.create_check_constraint(
        "ck_users_pending_reactivation_inactive",
        "users",
        "pending_reactivation_id IS NULL OR (NOT is_active AND NOT is_deleted)",
    )
    op.create_table(
        "identity_reactivation_operations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_id", sa.Uuid()),
        sa.Column("keycloak_failure", sa.Text()),
        sa.Column("keycloak_enabled_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "uq_identity_pending_reactivation", "identity_reactivation_operations", ["user_id"],
        unique=True, postgresql_where=sa.text("completed_at IS NULL"),
    )
    op.create_index(
        "ix_identity_reactivation_due", "identity_reactivation_operations", ["next_attempt_at", "id"],
        postgresql_where=sa.text("completed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("identity_reactivation_operations")
    op.drop_constraint("ck_users_pending_reactivation_inactive", "users", type_="check")
    op.drop_column("users", "pending_reactivation_id")
