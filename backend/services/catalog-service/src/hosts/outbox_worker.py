import asyncio
import logging

import aio_pika
from kernel_platform.outbox.listener import OutboxListener, to_asyncpg_dsn
from kernel_platform.outbox.publisher import OutboxPublisher
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from observability.tracing import configure_tracing

from core.container import Container, build_container, resolve, resources
from infrastructure.search.topology import declare_search_events_queue
from infrastructure.settings import settings

logger = logging.getLogger(__name__)


async def main(container: Container | None = None) -> None:
    """Publishes Catalog's transactional-outbox rows to RabbitMQ."""
    configure_tracing("catalog-outbox-worker")
    graph = container if container is not None else build_container(settings)
    async with resources(graph.engine, graph.sessionmaker, graph.rabbitmq):
        session_factory = await resolve(graph.sessionmaker)
        connection = await resolve(graph.rabbitmq)
        channel = await connection.channel()
        exchange = await channel.declare_exchange(
            EVENTS_EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True
        )
        # The publisher owns the transport topology for Product snapshots so
        # a cold start cannot return a snapshot before the consumer process
        # gets its chance to declare the durable queue.
        await declare_search_events_queue(channel)
        publisher = OutboxPublisher(session_factory, exchange)
        listener_dsn = to_asyncpg_dsn(graph.config.catalog_database_url())
        async with OutboxListener(listener_dsn) as listener:
            logger.info("catalog-outbox-worker: publisher started")
            while True:
                try:
                    await publisher.run_once()
                    await listener.wait_for_wakeup(
                        graph.config.catalog_outbox_poll_interval_seconds()
                    )
                except Exception:
                    logger.exception("catalog-outbox-worker: publisher loop failed")
                    await asyncio.sleep(
                        graph.config.catalog_outbox_poll_interval_seconds()
                    )


if __name__ == "__main__":
    asyncio.run(main())
