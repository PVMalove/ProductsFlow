"""Track operator deactivation and the two external completion conditions."""

import sqlalchemy as sa
from alembic import op

revision = "55251034eecd"
down_revision = "ab1c53edff92"


def upgrade() -> None:
    op.create_table(
        "deactivation_operations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("identity_version", sa.BigInteger(), nullable=False),
        sa.Column("catalog_at", sa.DateTime(timezone=True)),
        sa.Column("keycloak_at", sa.DateTime(timezone=True)),
        sa.Column("superseded_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_deactivation_operations_user_id", "deactivation_operations", ["user_id"]
    )


def downgrade() -> None:
    op.drop_table("deactivation_operations")
