"""Opt-in PostgreSQL outbox polling with a fencing token."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from kernel_platform.outbox.records import OutboxRecord, validate_lease
from sqlalchemy import Column, MetaData, Table, Uuid, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from persistence_postgres.outbox.models import Base, OutboxMessage

_outbox_table = Base.metadata.tables[OutboxMessage.__tablename__]
leased_metadata = MetaData()
leased_outbox = _outbox_table.to_metadata(leased_metadata)
leased_outbox.append_column(Column("lease_id", Uuid, nullable=True))


class PostgresLeasedOutbox:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def claim(
        self, limit: int, now: datetime, lease_id: UUID, lease_until: datetime
    ) -> list[OutboxRecord]:
        validate_lease(limit, now, lease_id, lease_until)
        batch = (
            select(leased_outbox.c.id)
            .where(
                leased_outbox.c.published_at.is_(None),
                or_(
                    leased_outbox.c.next_attempt_at.is_(None),
                    leased_outbox.c.next_attempt_at <= now,
                ),
            )
            .order_by(leased_outbox.c.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .cte("batch")
        )
        statement = (
            update(leased_outbox)
            .where(leased_outbox.c.id == batch.c.id)
            .values(lease_id=lease_id, next_attempt_at=lease_until)
            .returning(
                *(column for column in leased_outbox.c if column.name != "lease_id")
            )
        )
        async with self._engine.begin() as connection:
            result = await connection.execute(statement)
            return sorted(
                (OutboxRecord(**row) for row in result.mappings()),
                key=lambda entry: entry.id,
            )

    async def complete(self, lease_id: UUID, messages: Sequence[OutboxRecord]) -> None:
        async with self._engine.begin() as connection:
            for record in messages:
                await connection.execute(
                    update(leased_outbox)
                    .where(
                        leased_outbox.c.id == record.id,
                        leased_outbox.c.lease_id == lease_id,
                    )
                    .values(
                        published_at=record.published_at,
                        attempts=record.attempts,
                        next_attempt_at=record.next_attempt_at,
                        lease_id=None,
                    )
                )


class PostgresOutboxRetentionPruner:
    def __init__(
        self,
        engine: AsyncEngine,
        *,
        table: Table | None = None,
        target_name: str = "postgres.outbox_messages",
    ) -> None:
        self._engine = engine
        self._table = table if table is not None else _outbox_table
        self.target_name = target_name

    async def prune_published(self, older_than: datetime, limit: int) -> int:
        if limit < 1 or older_than.utcoffset() is None:
            raise ValueError("A positive batch size and UTC-aware cutoff are required")
        table = self._table
        batch = (
            select(table.c.id)
            .where(table.c.published_at < older_than)
            .order_by(table.c.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .cte("batch")
        )
        async with self._engine.begin() as connection:
            return (
                await connection.execute(delete(table).where(table.c.id == batch.c.id))
            ).rowcount
