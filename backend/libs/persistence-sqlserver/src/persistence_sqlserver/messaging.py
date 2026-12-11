"""SQL Server inbox and outbox bound to the caller's transaction."""

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

from kernel_platform.outbox.records import OutboxRecord, validate_lease
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Identity,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Unicode,
    UnicodeText,
    Uuid,
    delete,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from persistence_sqlserver.event_store import _duplicate_key

messaging_metadata = MetaData(schema="dbo")
inbox = Table(
    "command_inbox",
    messaging_metadata,
    Column("message_id", Unicode(200), primary_key=True),
    Column("consumer", Unicode(200), primary_key=True),
    Column("processed_at", DateTime(timezone=True), nullable=False),
    # Name it explicitly so only a conflict on this key is treated as a replay.
    PrimaryKeyConstraint(name="pk_command_inbox"),
)

outbox = Table(
    "outbox_messages",
    messaging_metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("aggregate_type", Unicode(200), nullable=False),
    Column("aggregate_id", Uuid, nullable=False),
    Column("event_type", Unicode(200), nullable=False),
    Column("payload", UnicodeText, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("published_at", DateTime(timezone=True)),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("next_attempt_at", DateTime(timezone=True)),
    Column("lease_id", Uuid),
    Column("trace_context", Unicode(512)),
    CheckConstraint("ISJSON(payload) = 1", name="ck_outbox_messages_payload_json"),
)
Index(
    "ix_outbox_messages_unpublished",
    outbox.c.next_attempt_at,
    outbox.c.id,
    mssql_where=outbox.c.published_at.is_(None),
)
Index(
    "ix_outbox_messages_published_retention",
    outbox.c.published_at,
    outbox.c.id,
    mssql_where=outbox.c.published_at.is_not(None),
)


class SqlServerMessaging:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def try_claim_message(
        self, message_id: str, consumer: str, processed_at: datetime
    ) -> bool:
        return await self._connection.run_sync(
            self._try_claim_message, message_id, consumer, _utc(processed_at)
        )

    def _try_claim_message(
        self,
        connection: Connection,
        message_id: str,
        consumer: str,
        processed_at: datetime,
    ) -> bool:
        _require_transaction(connection)
        try:
            with connection.begin_nested():
                connection.execute(
                    insert(inbox).values(
                        message_id=message_id,
                        consumer=consumer,
                        processed_at=processed_at,
                    )
                )
        except IntegrityError as error:
            if _duplicate_key(error, "pk_command_inbox"):
                return False
            raise
        return True

    async def stage(
        self,
        *,
        aggregate_type: str,
        aggregate_id: UUID,
        event_type: str,
        payload: dict[str, object],
        occurred_at: datetime,
        trace_context: str | None = None,
    ) -> None:
        _require_transaction(self._connection)
        await self._connection.execute(
            insert(outbox).values(
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                event_type=event_type,
                payload=json.dumps(payload, allow_nan=False),
                occurred_at=_utc(occurred_at),
                trace_context=trace_context,
            )
        )

    async def claim_unpublished(self, limit: int, now: datetime) -> list[OutboxRecord]:
        _require_transaction(self._connection)
        if limit < 1:
            raise ValueError("Batch size must be positive")
        statement = (
            select(outbox)
            .where(
                outbox.c.published_at.is_(None),
                or_(
                    outbox.c.next_attempt_at.is_(None),
                    outbox.c.next_attempt_at <= _utc(now),
                ),
            )
            .order_by(outbox.c.id)
            .limit(limit)
            .with_hint(outbox, "WITH (UPDLOCK, READPAST, READCOMMITTEDLOCK)", "mssql")
        )
        records = []
        for row in (await self._connection.execute(statement)).mappings():
            payload = json.loads(row["payload"])
            if not isinstance(payload, dict):
                raise ValueError("Outbox payload must be a JSON object")
            records.append(
                OutboxRecord(
                    row["id"],
                    row["aggregate_type"],
                    row["aggregate_id"],
                    row["event_type"],
                    payload,
                    row["occurred_at"],
                    row["published_at"],
                    row["attempts"],
                    row["next_attempt_at"],
                    row["trace_context"],
                )
            )
        return records

    async def update_delivery(self, record: OutboxRecord) -> None:
        _require_transaction(self._connection)
        published = record.published_at
        next_attempt = record.next_attempt_at
        updated = await self._connection.execute(
            update(outbox)
            .where(outbox.c.id == record.id)
            .values(
                published_at=_utc(published) if published is not None else None,
                attempts=record.attempts,
                next_attempt_at=_utc(next_attempt)
                if next_attempt is not None
                else None,
            )
        )
        if updated.rowcount != 1:
            raise RuntimeError("Outbox row disappeared within the transaction")

    async def prune_published(self, older_than: datetime, limit: int) -> int:
        _require_transaction(self._connection)
        if limit < 1:
            raise ValueError("Batch size must be positive")
        batch = (
            select(outbox.c.id)
            .where(outbox.c.published_at < _utc(older_than))
            .order_by(outbox.c.published_at, outbox.c.id)
            .limit(limit)
            .with_hint(outbox, "WITH (UPDLOCK, READPAST, READCOMMITTEDLOCK)", "mssql")
        )
        return (
            await self._connection.execute(delete(outbox).where(outbox.c.id.in_(batch)))
        ).rowcount


def _utc(timestamp: datetime) -> datetime:
    if timestamp.utcoffset() is None:
        raise ValueError("Timestamps must include a time zone")
    return timestamp.astimezone(UTC)


def _require_transaction(connection: AsyncConnection | Connection) -> None:
    if not connection.in_transaction():
        raise RuntimeError("Inbox and outbox require an active transaction")


class SqlServerLeasedOutbox:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def claim(
        self, limit: int, now: datetime, lease_id: UUID, lease_until: datetime
    ) -> list[OutboxRecord]:
        validate_lease(limit, now, lease_id, lease_until)
        async with self._engine.begin() as connection:
            rows = await SqlServerMessaging(connection).claim_unpublished(limit, now)
            if rows:
                await connection.execute(
                    update(outbox)
                    .where(outbox.c.id.in_([row.id for row in rows]))
                    .values(lease_id=lease_id, next_attempt_at=_utc(lease_until))
                )
            return [replace(row, next_attempt_at=lease_until) for row in rows]

    async def complete(self, lease_id: UUID, messages: Sequence[OutboxRecord]) -> None:
        async with self._engine.begin() as connection:
            for record in messages:
                await connection.execute(
                    update(outbox)
                    .where(outbox.c.id == record.id, outbox.c.lease_id == lease_id)
                    .values(
                        published_at=record.published_at,
                        attempts=record.attempts,
                        next_attempt_at=record.next_attempt_at,
                        lease_id=None,
                    )
                )


class SqlServerOutboxRetentionPruner:
    target_name = "sqlserver.dbo.outbox_messages"

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def prune_published(self, older_than: datetime, limit: int) -> int:
        async with self._engine.begin() as connection:
            return await SqlServerMessaging(connection).prune_published(
                older_than, limit
            )
