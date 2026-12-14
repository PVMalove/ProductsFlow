import asyncio
import logging

import aio_pika
from kernel_platform.outbox.publisher import LeasedOutboxPublisher
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME, OutboxRetentionOptions
from messaging_rabbitmq.outbox import RabbitMqOutboxTransport, build_message
from messaging_rabbitmq.saga import build_saga_reply
from messaging_rabbitmq.topology import declare_topology
from observability_core.metrics import configure_metrics
from observability_core.outbox_retention import OutboxRetentionCleanup
from observability_core.tracing import configure_tracing
from persistence_postgres.outbox.leased import (
    PostgresLeasedOutbox,
    PostgresOutboxRetentionPruner,
)
from persistence_postgres.outbox.listener import OutboxListener

from contracts.stock_events import STOCK_PROJECTION_QUEUE, STOCK_UPDATED
from core.container import Container, build_container, resolve, resources
from settings import settings

logger = logging.getLogger(__name__)


async def _publish_forever(
    publisher: LeasedOutboxPublisher,
    listener: OutboxListener,
    *,
    poll_interval: float,
    reconnect_delay: float,
) -> None:
    while True:
        try:
            if not await publisher.run_once():
                await listener.wait_for_wakeup(poll_interval)
        except Exception:
            logger.exception("inventory-outbox-worker: publisher loop failed")
            await asyncio.sleep(reconnect_delay)


async def main(container: Container | None = None) -> None:
    """Publish committed Inventory outbox rows with short database leases."""
    graph = container if container is not None else build_container(settings)
    configure_tracing("inventory-outbox-worker")
    configure_metrics("inventory-outbox-worker")
    async with resources(graph.engine, graph.rabbitmq):
        engine = await resolve(graph.engine)
        connection = await resolve(graph.rabbitmq)
        channel = await connection.channel(
            publisher_confirms=True, on_return_raises=True
        )
        exchange = await channel.declare_exchange(
            EVENTS_EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True
        )
        await declare_topology(
            channel,
            service_name="catalog",
            queue_name=STOCK_PROJECTION_QUEUE,
            routing_keys=(STOCK_UPDATED,),
        )
        publisher = LeasedOutboxPublisher(
            PostgresLeasedOutbox(engine),
            RabbitMqOutboxTransport(
                exchange,
                message_builder=build_saga_reply
                if graph.config.saga_masstransit_publish()
                else build_message,
            ),
            batch_size=graph.config.inventory_outbox_batch_size(),
        )
        options = OutboxRetentionOptions(**graph.config.inventory_outbox_retention())
        async with resources(graph.outbox_listener):
            listener = await resolve(graph.outbox_listener)
            logger.info("inventory-outbox-worker: publisher started")
            async with asyncio.TaskGroup() as tasks:
                if options.enabled:
                    cleanup = OutboxRetentionCleanup(
                        [
                            PostgresOutboxRetentionPruner(
                                engine, target_name="inventory.outbox_messages"
                            )
                        ],
                        options,
                    )
                    tasks.create_task(cleanup.run())
                await _publish_forever(
                    publisher,
                    listener,
                    poll_interval=graph.config.inventory_outbox_poll_interval_seconds(),
                    reconnect_delay=graph.config.inventory_outbox_reconnect_delay_seconds(),
                )


if __name__ == "__main__":
    asyncio.run(main())
