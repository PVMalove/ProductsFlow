"""Store Telegram intake confirmations independently of bot delivery."""

import sqlalchemy as sa
from alembic import op

revision = "0011_telegram_receipts"
down_revision = "0010_telegram_voice"


def upgrade() -> None:
    op.add_column("support_intakes", sa.Column("telegram_chat_id", sa.BigInteger()))
    op.create_table(
        "support_telegram_receipts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("ticket_id", sa.Uuid()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease", sa.Uuid()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            nullable=False, server_default=sa.func.now(),
        ),
        sa.Column(
            "available_at", sa.DateTime(timezone=True),
            nullable=False, server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_support_telegram_receipts_due", "support_telegram_receipts", ["available_at"]
    )
    op.create_index(
        "ix_support_telegram_receipts_user_id", "support_telegram_receipts", ["user_id"]
    )


def downgrade() -> None:
    op.drop_table("support_telegram_receipts")
    op.drop_column("support_intakes", "telegram_chat_id")
