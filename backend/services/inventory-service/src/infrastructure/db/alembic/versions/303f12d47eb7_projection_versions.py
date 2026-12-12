"""Preserve existing projection watermarks when introducing row versions."""

import sqlalchemy as sa
from alembic import op

revision = "303f12d47eb7"
down_revision = "e36ad057c410"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("inventory", "reservations"):
        op.add_column(
            table, sa.Column("version", sa.BigInteger(), nullable=False, server_default="1")
        )
    # Kafka snapshots also allocate IDs from this sequence. A new row version
    # must outrank every queued or already projected legacy event.
    for table in ("inventory", "reservations"):
        op.execute(sa.text(f"""
            WITH watermark AS (
                SELECT nextval(pg_get_serial_sequence('outbox_messages', 'id')) AS version
            )
            UPDATE {table}
            SET version = watermark.version
            FROM watermark
        """))


def downgrade() -> None:
    for table in ("reservations", "inventory"):
        op.drop_column(table, "version")
