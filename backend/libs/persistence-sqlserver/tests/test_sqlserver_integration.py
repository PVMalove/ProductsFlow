import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from kernel_platform.event_sourcing import EventStreamId, PendingEvent
from sqlalchemy.ext.asyncio import create_async_engine

from persistence_sqlserver.event_store import SqlServerEventStore, event_store_metadata
from persistence_sqlserver.messaging import (
    SqlServerLeasedOutbox,
    SqlServerMessaging,
    SqlServerOutboxRetentionPruner,
    messaging_metadata,
)


@pytest.mark.asyncio
async def test_sqlserver_event_stream_inbox_and_outbox() -> None:
    dsn = os.getenv("PRODUCTSFLOW_TEST_SQLSERVER_DSN")
    if not dsn:
        pytest.skip("An isolated SQL Server database is required")
    pytest.importorskip("aioodbc")
    engine = create_async_engine(dsn, hide_parameters=True)
    now = datetime.now(UTC)
    stream = EventStreamId("Order", uuid4())
    first = PendingEvent(uuid4(), "order.placed.v1", "{}", now)
    second = PendingEvent(uuid4(), "order.updated.v1", "{}", now)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(event_store_metadata.create_all)
            await connection.run_sync(messaging_metadata.create_all)
            store = SqlServerEventStore(connection)
            assert (await store.append(stream, 0, [first])).value == 1
            assert (await store.append(stream, 1, [second, first])).is_err
            assert (await store.append(stream, 0, [second])).is_err
            assert (await store.append(stream, 1, [second])).value == 2
            history = await store.read(stream, for_update=True)
            assert history is not None and history.version == 2

            messaging = SqlServerMessaging(connection)
            assert await messaging.try_claim_message(
                stream.aggregate_id.hex, "test", now
            )
            assert not await messaging.try_claim_message(
                stream.aggregate_id.hex, "test", now
            )
            await messaging.stage(
                aggregate_type=stream.aggregate_type,
                aggregate_id=stream.aggregate_id,
                event_type=first.event_type,
                payload={"state": "placed"},
                occurred_at=now,
            )

        leases = SqlServerLeasedOutbox(engine)
        first_lease, second_lease = uuid4(), uuid4()
        expires = now + timedelta(seconds=15)
        [claimed] = await leases.claim(1, now, first_lease, expires)
        assert claimed.occurred_at == now
        assert claimed.payload == {"state": "placed"}
        [reclaimed] = await leases.claim(
            1, expires, second_lease, expires + timedelta(seconds=15)
        )
        assert reclaimed.id == claimed.id
        pruner = SqlServerOutboxRetentionPruner(engine)
        cutoff = expires + timedelta(minutes=1)
        await leases.complete(first_lease, [replace(claimed, published_at=expires)])
        assert await pruner.prune_published(cutoff, 10) == 0
        await leases.complete(second_lease, [replace(reclaimed, published_at=expires)])
        assert await pruner.prune_published(cutoff, 10) == 1
    finally:
        await engine.dispose()
