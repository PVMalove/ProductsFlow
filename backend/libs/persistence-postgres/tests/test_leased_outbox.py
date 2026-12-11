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
                    "occurred_at": due_at,
                }
                for event_type, due_at in (
                    ("order.placed.v1", now),
                    ("order.updated.v1", now + timedelta(minutes=5)),
                )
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


async def test_claims_ready_rows_in_due_order_and_reschedules_failures(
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
                    "event_type": kind,
                    "payload": {},
                    "occurred_at": due_at,
                }
                for kind, due_at in (
                    ("order.updated.v1", now - timedelta(seconds=1)),
                    ("order.placed.v1", now - timedelta(seconds=2)),
                    ("order.ready.v1", now),
                    ("order.future.v1", now + timedelta(minutes=1)),
                )
            ],
        )
    outbox = PostgresLeasedOutbox(db_engine)
    first_lease, second_lease = uuid4(), uuid4()
    expires = now + timedelta(seconds=10)
    [first] = await outbox.claim(1, now, first_lease, expires)
    assert first.event_type == "order.placed.v1"
    second, third = await outbox.claim(10, now, second_lease, expires)
    assert (second.event_type, third.event_type) == (
        "order.updated.v1",
        "order.ready.v1",
    )
    await outbox.complete(first_lease, [replace(first, published_at=now)])

    retry_at = now + timedelta(seconds=5)
    await outbox.complete(
        second_lease,
        [
            replace(second, attempts=1, next_attempt_at=retry_at),
            replace(third, published_at=now),
        ],
    )
    [retried] = await outbox.claim(10, retry_at, uuid4(), expires)
    assert retried.id == second.id
    assert retried.attempts == 1
