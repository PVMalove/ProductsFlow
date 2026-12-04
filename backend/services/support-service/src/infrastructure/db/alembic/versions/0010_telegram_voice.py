"""Record voice file references without downloading them in the webhook."""

from alembic import op
import sqlalchemy as sa

revision = "0010_telegram_voice"
down_revision = "0009_voice_intakes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("support_telegram_updates", sa.Column("voice_file_id", sa.String(256)))
    op.add_column("support_intakes", sa.Column("telegram_file_id", sa.String(256)))


def downgrade() -> None:
    op.drop_column("support_intakes", "telegram_file_id")
    op.drop_column("support_telegram_updates", "voice_file_id")
