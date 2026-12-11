from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncEngine

from persistence_postgres.outbox.leased import (
    PostgresLeasedOutbox,
    PostgresOutboxRetentionPruner,
    leased_metadata,
    leased_outbox,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_expired_lease_is_fenced_and_retention_preserves_pending_rows(
    db_engine: AsyncEngine,
) -> None:
    now = datetime.now(UTC)
    aggregate_id = uuid4()
    async with db_engine.begin() as connection:
        await connection.run_sync(leased_metadata.create_all)
        await connection.execute(
            insert(leased_outbox),
            [
                {
                    "aggregate_type": "Order",
                    "aggregate_id": aggregate_id,
                    "event_type": event_type,
                    "payload": {"status": "placed"},
                    "occurred_at": now,
                }
                for event_type in ("order.placed.v1", "order.updated.v1")
            ],
        )

    outbox = PostgresLeasedOutbox(db_engine)
    first_lease, second_lease = uuid4(), uuid4()
    expires = now + timedelta(seconds=15)
    [first] = await outbox.claim(1, now, first_lease, expires)
    [second] = await outbox.claim(
        1, expires, second_lease, expires + timedelta(seconds=15)
    )
    assert second.id == first.id

    pruner = PostgresOutboxRetentionPruner(db_engine)
    cutoff = expires + timedelta(minutes=1)
    await outbox.complete(first_lease, [replace(first, published_at=expires)])
    assert await pruner.prune_published(cutoff, limit=10) == 0
    await outbox.complete(second_lease, [replace(second, published_at=expires)])
    assert await pruner.prune_published(cutoff, limit=10) == 1

    async with db_engine.connect() as connection:
        [pending] = (
            await connection.execute(
                select(leased_outbox).where(
                    leased_outbox.c.aggregate_id == aggregate_id
                )
            )
        ).all()
    assert pending.event_type == "order.updated.v1"
    assert pending.published_at is None
