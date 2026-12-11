import asyncio
import logging

import aio_pika
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from messaging_rabbitmq.outbox import OutboxPublisher
from messaging_rabbitmq.topology import declare_topology
from observability_core.tracing import configure_tracing

from contracts.stock_events import STOCK_PROJECTION_QUEUE, STOCK_UPDATED
from core.container import Container, build_container, resolve, resources
from settings import settings

logger = logging.getLogger(__name__)


async def main(container: Container | None = None) -> None:
    """Publishes Inventory's transactional-outbox rows to RabbitMQ.

    `InventoryAdjusted`, ADR 0016/0010, issue #367."""
    graph = container if container is not None else build_container(settings)
    configure_tracing("inventory-outbox-worker")
    async with resources(graph.engine, graph.sessionmaker, graph.rabbitmq):
        session_factory = await resolve(graph.sessionmaker)
        connection = await resolve(graph.rabbitmq)
        channel = await connection.channel()
        exchange = await channel.declare_exchange(
            EVENTS_EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True
        )
        await declare_topology(
            channel,
            service_name="catalog",
            queue_name=STOCK_PROJECTION_QUEUE,
            routing_keys=(STOCK_UPDATED,),
        )
        publisher = OutboxPublisher(session_factory, exchange)
        async with resources(graph.outbox_listener):
            listener = await resolve(graph.outbox_listener)
            logger.info("inventory-outbox-worker: publisher started")
            while True:
                try:
                    await publisher.run_once()
                    await listener.wait_for_wakeup(
                        graph.config.inventory_outbox_poll_interval_seconds()
                    )
                except Exception:
                    logger.exception("inventory-outbox-worker: publisher loop failed")
                    await asyncio.sleep(
                        graph.config.inventory_outbox_poll_interval_seconds()
                    )


if __name__ == "__main__":
    asyncio.run(main())
