from datetime import UTC, datetime
from uuid import uuid4

import pytest
from kernel_platform.event_sourcing import EventStreamId, PendingEvent
from sqlalchemy.ext.asyncio import AsyncEngine

from persistence_postgres.event_store import PostgresEventStore, event_store_metadata

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_append_conflicts_rollback_batch_without_rolling_back_caller(
    db_engine: AsyncEngine,
) -> None:
    async with db_engine.begin() as connection:
        await connection.run_sync(event_store_metadata.create_all)
    stream = EventStreamId("Product", uuid4())
    initial = PendingEvent(uuid4(), "product.created.v1", "{}", datetime.now(UTC))
    fresh = PendingEvent(uuid4(), "product.changed.v1", "{}", datetime.now(UTC))
    async with db_engine.begin() as connection:
        store = PostgresEventStore(connection)
        assert (await store.append(stream, 0, [initial])).value == 1
        duplicate = await store.append(stream, 1, [fresh, initial])
        assert duplicate.error.code == "event_already_recorded"
        stale = await store.append(stream, 0, [fresh])
        assert stale.error.code == "event_stream_version_conflict"
        assert (await store.append(stream, 1, [fresh])).value == 2
    async with db_engine.connect() as connection:
        history = await PostgresEventStore(connection).read(stream)
        assert history is not None
        assert history.version == 2
        assert [entry.event for entry in history.events] == [initial, fresh]
