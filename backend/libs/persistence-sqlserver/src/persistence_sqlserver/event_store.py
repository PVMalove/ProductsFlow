from collections.abc import Sequence
from datetime import UTC

from kernel_domain.errors import Error
from kernel_domain.result import Result
from kernel_platform.event_sourcing import (
    EventStream,
    EventStreamId,
    PendingEvent,
    RecordedEvent,
    event_already_recorded,
    next_version,
    version_conflict,
)
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Unicode,
    UnicodeText,
    UniqueConstraint,
    Uuid,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

event_store_metadata = MetaData(schema="dbo")

streams = Table(
    "event_streams",
    event_store_metadata,
    Column("aggregate_type", Unicode(200), primary_key=True),
    Column("aggregate_id", Uuid, primary_key=True),
    Column("version", BigInteger, nullable=False),
    PrimaryKeyConstraint(name="pk_event_streams"),
    CheckConstraint("version > 0", name="ck_event_stream_version"),
)
events_table = Table(
    "event_store_events",
    event_store_metadata,
    Column("aggregate_type", Unicode(200), primary_key=True),
    Column("aggregate_id", Uuid, primary_key=True),
    Column("version", BigInteger, primary_key=True),
    Column("event_id", Uuid, nullable=False),
    Column("event_type", Unicode(200), nullable=False),
    Column("data", UnicodeText, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("actor_id", Uuid),
    Column("trace_context", UnicodeText),
    ForeignKeyConstraint(
        ["aggregate_type", "aggregate_id"],
        [streams.c.aggregate_type, streams.c.aggregate_id],
    ),
    UniqueConstraint("event_id", name="ux_event_store_events_event_id"),
    CheckConstraint("version > 0", name="ck_stored_event_version"),
)


class _AppendConflict(Exception):
    def __init__(self, error: Error) -> None:
        self.error = error


class SqlServerEventStore:
    """An event store scoped to the caller's database connection."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def read(
        self,
        stream: EventStreamId,
        *,
        for_update: bool = False,
    ) -> EventStream | None:
        return await self._connection.run_sync(self._read, stream, for_update)

    def _read(
        self,
        connection: Connection,
        stream: EventStreamId,
        for_update: bool,
    ) -> EventStream | None:
        head = select(streams.c.version).where(
            streams.c.aggregate_type == stream.aggregate_type,
            streams.c.aggregate_id == stream.aggregate_id,
        )
        if for_update:
            self._require_transaction(connection)
            head = head.with_hint(streams, "WITH (UPDLOCK, ROWLOCK)", "mssql")
        version = connection.scalar(head)
        if version is None:
            return None
        statement = (
            select(events_table)
            .where(
                events_table.c.aggregate_type == stream.aggregate_type,
                events_table.c.aggregate_id == stream.aggregate_id,
                events_table.c.version <= version,
            )
            .order_by(events_table.c.version)
        )
        history = tuple(
            RecordedEvent(
                row["version"],
                PendingEvent(
                    row["event_id"],
                    row["event_type"],
                    row["data"],
                    row["occurred_at"],
                    row["actor_id"],
                    row["trace_context"],
                ),
            )
            for row in connection.execute(statement).mappings()
        )
        return EventStream(stream, version, history)

    async def append(
        self,
        stream: EventStreamId,
        expected_version: int,
        events: Sequence[PendingEvent],
    ) -> Result[int]:
        return await self._connection.run_sync(
            self._append, stream, expected_version, tuple(events)
        )

    def _append(
        self,
        connection: Connection,
        stream: EventStreamId,
        expected_version: int,
        batch: tuple[PendingEvent, ...],
    ) -> Result[int]:
        self._require_transaction(connection)
        version = next_version(expected_version, batch)
        identity = {
            "aggregate_type": stream.aggregate_type,
            "aggregate_id": stream.aggregate_id,
        }
        try:
            with connection.begin_nested():
                if expected_version == 0:
                    try:
                        connection.execute(
                            insert(streams).values(**identity, version=version)
                        )
                    except IntegrityError as error:
                        if _duplicate_key(error, "pk_event_streams"):
                            raise _AppendConflict(version_conflict()) from error
                        raise
                else:
                    result = connection.execute(
                        update(streams)
                        .where(
                            streams.c.aggregate_type == stream.aggregate_type,
                            streams.c.aggregate_id == stream.aggregate_id,
                            streams.c.version == expected_version,
                        )
                        .values(version=version)
                    )
                    if result.rowcount != 1:
                        raise _AppendConflict(version_conflict())
                rows = [
                    {
                        **identity,
                        "version": index,
                        "event_id": event.event_id,
                        "event_type": event.event_type,
                        "data": event.data,
                        "occurred_at": event.occurred_at.astimezone(UTC),
                        "actor_id": event.actor_id,
                        "trace_context": event.trace_context,
                    }
                    for index, event in enumerate(batch, start=expected_version + 1)
                ]
                connection.execute(insert(events_table), rows)
        except _AppendConflict as conflict:
            return Result[int].fail(conflict.error)
        except IntegrityError as error:
            if _duplicate_key(error, "ux_event_store_events_event_id"):
                return Result[int].fail(event_already_recorded())
            raise
        return Result[int].ok(version)

    @staticmethod
    def _require_transaction(connection: Connection) -> None:
        if not connection.in_transaction():
            raise RuntimeError(
                "Event store writes and locks require an active transaction"
            )


def _duplicate_key(error: IntegrityError, constraint: str) -> bool:
    detail = str(error.orig).casefold()
    return ("2601" in detail or "2627" in detail) and constraint in detail
