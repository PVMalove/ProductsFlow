"""Persist Telegram grants, private chat bindings and incoming updates."""

from alembic import op
import sqlalchemy as sa

revision = "0008_telegram_updates"
down_revision = "0007_ticket_event_privacy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "support_telegram_grants",
        sa.Column("user_id", sa.Uuid(), primary_key=True),
        sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "support_telegram_links",
        sa.Column("chat_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("user_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "support_telegram_updates",
        sa.Column("update_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("body", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_support_telegram_updates_pending", "support_telegram_updates",
        ["chat_id", "update_id"], postgresql_where=sa.text("processed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("support_telegram_updates")
    op.drop_table("support_telegram_links")
    op.drop_table("support_telegram_grants")
