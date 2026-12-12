"""Opt-in PostgreSQL outbox polling with a fencing token."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from kernel_platform.outbox.records import OutboxRecord, validate_lease
from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Index,
    Integer,
    MetaData,
    Table,
    Uuid,
    bindparam,
    column,
    delete,
    func,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncEngine

from persistence_postgres.outbox.models import Base, OutboxMessage

_outbox_table = Base.metadata.tables[OutboxMessage.__tablename__]
leased_metadata = MetaData()
leased_outbox = _outbox_table.to_metadata(leased_metadata)
leased_outbox.append_column(Column("lease_id", Uuid, nullable=True))
_due_at = func.coalesce(leased_outbox.c.next_attempt_at, leased_outbox.c.occurred_at)
Index(
    "ix_outbox_messages_due",
    _due_at,
    leased_outbox.c.id,
    postgresql_where=leased_outbox.c.published_at.is_(None),
)

_OUTCOMES = (
    func.jsonb_to_recordset(bindparam("outcomes", type_=JSONB))
    .table_valued(
        column("id", BigInteger),
        column("published_at", DateTime(timezone=True)),
        column("attempts", Integer),
        column("next_attempt_at", DateTime(timezone=True)),
    )
    .render_derived(name="outcome", with_types=True)
)


class PostgresLeasedOutbox:
    def __init__(self, engine: AsyncEngine, *, table: Table = leased_outbox) -> None:
        self._engine = engine
        self._table = table

    async def claim(
        self, limit: int, now: datetime, lease_id: UUID, lease_until: datetime
    ) -> list[OutboxRecord]:
        validate_lease(limit, now, lease_id, lease_until)
        table = self._table
        due_at = func.coalesce(table.c.next_attempt_at, table.c.occurred_at)
        batch = (
            select(table.c.id)
            .where(
                table.c.published_at.is_(None),
                due_at <= now,
            )
            .order_by(due_at, table.c.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .cte("batch")
        )
        statement = (
            update(table)
            .where(table.c.id == batch.c.id)
            .values(lease_id=lease_id, next_attempt_at=lease_until)
            .returning(*(column for column in table.c if column.name != "lease_id"))
        )
        async with self._engine.begin() as connection:
            result = await connection.execute(statement)
            return sorted(
                (OutboxRecord(**row) for row in result.mappings()),
                key=lambda entry: entry.id,
            )

    async def complete(self, lease_id: UUID, messages: Sequence[OutboxRecord]) -> None:
        if not messages:
            return
        outcomes = [
            {
                "id": record.id,
                "published_at": record.published_at.isoformat()
                if record.published_at is not None
                else None,
                "attempts": record.attempts,
                "next_attempt_at": record.next_attempt_at.isoformat()
                if record.next_attempt_at is not None
                else None,
            }
            for record in messages
        ]
        table = self._table
        statement = (
            update(table)
            .where(
                table.c.id == _OUTCOMES.c.id,
                table.c.lease_id == lease_id,
                table.c.published_at.is_(None),
            )
            .values(
                published_at=_OUTCOMES.c.published_at,
                attempts=_OUTCOMES.c.attempts,
                next_attempt_at=_OUTCOMES.c.next_attempt_at,
                lease_id=None,
            )
        )
        async with self._engine.begin() as connection:
            await connection.execute(statement, {"outcomes": outcomes})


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
