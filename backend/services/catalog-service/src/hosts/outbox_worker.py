import asyncio
import logging
from collections.abc import Awaitable, Callable

import aio_pika
from aio_pika.abc import AbstractRobustConnection
from kernel_platform.outbox.publisher import LeasedOutboxPublisher
from kernel_platform.outbox.records import LeasedOutbox, OutboxRetentionPruner
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME, OutboxRetentionOptions
from messaging_rabbitmq.outbox import RabbitMqOutboxTransport
from observability_core.outbox_retention import OutboxRetentionCleanup
from observability_core.tracing import configure_tracing
from persistence_postgres.outbox.leased import (
    PostgresLeasedOutbox,
    PostgresOutboxRetentionPruner,
)

from core.container import Container, build_container, resolve, resources
from infrastructure.search.topology import declare_search_events_queue
from infrastructure.settings import settings

logger = logging.getLogger(__name__)


async def _publish_forever(
    publisher: LeasedOutboxPublisher,
    wait: Callable[[float], Awaitable[object]],
    interval: float,
) -> None:
    while True:
        try:
            if not await publisher.run_once():
                await wait(interval)
        except Exception:
            logger.exception("Catalog outbox publisher loop failed")
            await asyncio.sleep(interval)


async def serve_outbox(
    graph: Container,
    connection: AbstractRobustConnection,
    outbox: LeasedOutbox,
    pruner: OutboxRetentionPruner,
    wait: Callable[[float], Awaitable[object]],
) -> None:
    parallel = graph.config.catalog_outbox_parallel_publishers()
    timeout = graph.config.catalog_outbox_publish_timeout_seconds()
    batch_size = graph.config.catalog_outbox_batch_size()
    poll_interval = graph.config.catalog_outbox_poll_interval_seconds()
    publishers = []
    for lane in range(parallel):
        channel = await connection.channel(
            publisher_confirms=True, on_return_raises=True
        )
        exchange = await channel.declare_exchange(
            EVENTS_EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True
        )
        if lane == 0:
            await declare_search_events_queue(channel)
        publishers.append(
            LeasedOutboxPublisher(
                outbox,
                RabbitMqOutboxTransport(exchange, timeout_seconds=timeout),
                batch_size=batch_size,
                publish_timeout=timeout,
            )
        )

    retention = OutboxRetentionOptions(**graph.config.catalog_outbox_retention())
    logger.info("Catalog outbox started with %d publishers", parallel)
    async with asyncio.TaskGroup() as tasks:
        if retention.enabled:
            tasks.create_task(OutboxRetentionCleanup([pruner], retention).run())
        for publisher in publishers[1:]:
            tasks.create_task(_publish_forever(publisher, wait, poll_interval))
        await _publish_forever(publishers[0], wait, poll_interval)


async def main(container: Container | None = None) -> None:
    """Publish the transactional outbox from the configured Catalog writer."""
    configure_tracing("catalog-outbox-worker")
    graph = container if container is not None else build_container(settings)
    async with resources(graph.engine, graph.rabbitmq, graph.outbox_listener):
        engine = await resolve(graph.engine)
        listener = await resolve(graph.outbox_listener)
        await serve_outbox(
            graph,
            await resolve(graph.rabbitmq),
            PostgresLeasedOutbox(engine),
            PostgresOutboxRetentionPruner(
                engine, target_name="catalog.outbox_messages"
            ),
            listener.wait_for_wakeup,
        )


if __name__ == "__main__":
    asyncio.run(main())
