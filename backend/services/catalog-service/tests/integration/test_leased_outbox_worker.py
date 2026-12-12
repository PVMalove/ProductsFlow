import asyncio
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from aio_pika.abc import AbstractChannel
from persistence_postgres.outbox.leased import (
    PostgresOutboxRetentionPruner,
    leased_outbox,
)
from persistence_postgres.outbox.models import OutboxMessage
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncEngine

from core.container import build_container
from hosts.outbox_worker import main
from infrastructure.search.topology import declare_search_events_queue
from infrastructure.settings import Settings

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_catalog_worker_confirms_leased_batches_in_two_channels(
    db_engine: AsyncEngine,
    channel: AbstractChannel,
    rabbitmq_amqp_url: str,
) -> None:
    graph = build_container(
        Settings(
            catalog_database_url=db_engine.url.render_as_string(hide_password=False),
            catalog_amqp_url=rabbitmq_amqp_url,
            catalog_outbox_batch_size=1,
            catalog_outbox_poll_interval_seconds=0.05,
        )
    )
    now = datetime.now(UTC)
    async with db_engine.begin() as connection:
        ids = set(
            await connection.scalars(
                insert(OutboxMessage)
                .returning(OutboxMessage.id)
                .values(
                    [
                        {
                            "aggregate_type": "Product",
                            "aggregate_id": uuid4(),
                            "event_type": "product.created.v2",
                            "payload": {},
                            "occurred_at": now,
                        }
                        for _ in range(4)
                    ]
                )
            )
        )
    queue = await declare_search_events_queue(channel)
    worker = asyncio.create_task(main(graph))
    try:
        async with asyncio.timeout(15):
            observed: set[int] = set()
            expected = {str(message_id): message_id for message_id in ids}
            while observed != ids:
                message = await queue.get(fail=False)
                if message is None:
                    if worker.done():
                        await worker
                    await asyncio.sleep(0.05)
                    continue
                await message.ack()
                if (actual := expected.get(message.message_id or "")) is not None:
                    assert actual not in observed
                    observed.add(actual)

            while True:
                async with db_engine.connect() as connection:
                    rows = (
                        await connection.execute(
                            select(
                                leased_outbox.c.published_at, leased_outbox.c.lease_id
                            ).where(leased_outbox.c.id.in_(ids))
                        )
                    ).all()
                if len(rows) == len(ids) and all(
                    published for published, _lease in rows
                ):
                    assert all(lease is None for _published, lease in rows)
                    break
                if worker.done():
                    await worker
                await asyncio.sleep(0.05)
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker

    pruner = PostgresOutboxRetentionPruner(
        db_engine, target_name="catalog.outbox_messages"
    )
    await pruner.prune_published(now - timedelta(seconds=1), 50)
    async with db_engine.connect() as connection:
        remaining = await connection.scalars(
            select(leased_outbox.c.id).where(leased_outbox.c.id.in_(ids))
        )
        assert set(remaining) == ids
    assert await pruner.prune_published(
        datetime.now(UTC) + timedelta(seconds=1), 50
    ) >= len(ids)
