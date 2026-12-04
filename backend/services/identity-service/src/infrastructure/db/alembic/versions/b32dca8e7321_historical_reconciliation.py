"""Persist observable historical Keycloak reconciliations."""

import sqlalchemy as sa
from alembic import op

revision = "b32dca8e7321"
down_revision = "55251034eecd"


def upgrade() -> None:
    op.create_table(
        "keycloak_historical_reconciliations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "requested_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("outcome", sa.Text()),
        sa.CheckConstraint(
            "(completed_at IS NULL AND outcome IS NULL) OR "
            "(completed_at IS NOT NULL AND outcome IS NOT NULL "
            "AND outcome IN ('revoked', 'superseded'))",
            name="ck_historical_reconciliation_outcome",
        ),
    )
    op.create_index(
        "uq_pending_historical_reconciliation",
        "keycloak_historical_reconciliations",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("completed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("keycloak_historical_reconciliations")
