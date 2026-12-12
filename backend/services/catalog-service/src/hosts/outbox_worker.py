import asyncio
import logging

import aio_pika
from kernel_platform.outbox.publisher import LeasedOutboxPublisher
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME, OutboxRetentionOptions
from messaging_rabbitmq.outbox import RabbitMqOutboxTransport
from observability_core.outbox_retention import OutboxRetentionCleanup
from observability_core.tracing import configure_tracing
from persistence_postgres.outbox.leased import (
    PostgresLeasedOutbox,
    PostgresOutboxRetentionPruner,
)
from persistence_postgres.outbox.listener import OutboxListener

from core.container import Container, build_container, resolve, resources
from infrastructure.search.topology import declare_search_events_queue
from infrastructure.settings import settings

logger = logging.getLogger(__name__)


async def _publish_forever(
    publisher: LeasedOutboxPublisher, listener: OutboxListener, interval: float
) -> None:
    while True:
        try:
            if not await publisher.run_once():
                await listener.wait_for_wakeup(interval)
        except Exception:
            logger.exception("Catalog outbox publisher loop failed")
            await asyncio.sleep(interval)


async def main(container: Container | None = None) -> None:
    """Publish Catalog's transactional outbox with short PostgreSQL leases."""
    configure_tracing("catalog-outbox-worker")
    graph = container if container is not None else build_container(settings)
    async with resources(graph.engine, graph.rabbitmq):
        engine = await resolve(graph.engine)
        connection = await resolve(graph.rabbitmq)
        parallel = graph.config.catalog_outbox_parallel_publishers()
        timeout = graph.config.catalog_outbox_publish_timeout_seconds()
        batch_size = graph.config.catalog_outbox_batch_size()
        poll_interval = graph.config.catalog_outbox_poll_interval_seconds()
        outbox = PostgresLeasedOutbox(engine)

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
        async with resources(graph.outbox_listener):
            listener = await resolve(graph.outbox_listener)
            logger.info("Catalog outbox started with %d publishers", parallel)
            async with asyncio.TaskGroup() as tasks:
                if retention.enabled:
                    cleanup = OutboxRetentionCleanup(
                        [
                            PostgresOutboxRetentionPruner(
                                engine, target_name="catalog.outbox_messages"
                            )
                        ],
                        retention,
                    )
                    tasks.create_task(cleanup.run())
                for publisher in publishers[1:]:
                    tasks.create_task(
                        _publish_forever(publisher, listener, poll_interval)
                    )
                await _publish_forever(publishers[0], listener, poll_interval)


if __name__ == "__main__":
    asyncio.run(main())
