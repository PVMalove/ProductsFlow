import asyncio
import logging

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage
from kernel_platform.outbox.publisher import LeasedOutboxPublisher
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME, OutboxRetentionOptions
from kernel_platform.owner_barrier import (
    CONFIRMATION_EVENT,
    CONFIRMATION_QUEUE,
    REQUEST_EVENT,
    REQUEST_QUEUE,
    OwnerBarrierProof,
)
from messaging_rabbitmq.consumer import consume
from messaging_rabbitmq.outbox import RabbitMqOutboxTransport
from messaging_rabbitmq.topology import declare_topology
from observability_core.outbox_retention import OutboxRetentionCleanup
from observability_core.tracing import configure_tracing
from persistence_postgres.outbox.leased import (
    PostgresLeasedOutbox,
    PostgresOutboxRetentionPruner,
)
from persistence_postgres.outbox.listener import OutboxListener

from core.container import Container, build_container, resolve, resources
from hosts.workers.catalog_barrier import apply_catalog_confirmation
from settings import settings

logger = logging.getLogger(__name__)

# Имена совпадают с service_name в topology соответствующих консьюмеров.
_USER_EVENT_CONSUMERS = ("catalog", "support-service")


async def _declare_user_event_consumer_topology(channel: AbstractChannel) -> None:
    """Создаёт durable bindings всех проекций до публикации outbox.

    Иначе seed-событие может получить publisher confirm от уже готовой
    очереди одного consumer-а, пока очередь другого ещё не существует.
    Такое событие нельзя доставить поздно стартовавшей проекции повторно:
    оно уже отмечено published в outbox.
    """
    for service_name in _USER_EVENT_CONSUMERS:
        await declare_topology(channel, service_name=service_name)


async def main(container: Container | None = None) -> None:
    """Publish Identity events and consume Catalog confirmations."""
    graph = container if container is not None else build_container(settings)
    configure_tracing("identity-worker")
    barrier_key = graph.config.identity_owner_barrier_key_file()
    proof = OwnerBarrierProof.from_file(barrier_key) if barrier_key else None
    async with resources(graph.engine, graph.sessionmaker, graph.rabbitmq):
        engine = await resolve(graph.engine)
        session_factory = await resolve(graph.sessionmaker)
        if proof is not None:

            async def acknowledge(message: AbstractIncomingMessage) -> None:
                await apply_catalog_confirmation(session_factory, proof, message)

        connection = await resolve(graph.rabbitmq)
        channel = await connection.channel(
            publisher_confirms=True, on_return_raises=True
        )
        exchange = await channel.declare_exchange(
            EVENTS_EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True
        )
        await _declare_user_event_consumer_topology(channel)
        if proof is not None:
            await declare_topology(
                channel,
                service_name="catalog-owner-barrier",
                queue_name=REQUEST_QUEUE,
                routing_keys=(REQUEST_EVENT,),
            )
            consumer_channel = await connection.channel()
            confirmations = await declare_topology(
                consumer_channel,
                service_name="identity-owner-barrier",
                queue_name=CONFIRMATION_QUEUE,
                routing_keys=(CONFIRMATION_EVENT,),
            )
            await consume(confirmations, acknowledge, prefetch_count=1)
        publisher = LeasedOutboxPublisher(
            PostgresLeasedOutbox(engine),
            RabbitMqOutboxTransport(exchange),
            batch_size=graph.config.identity_outbox_batch_size(),
        )
        retention = OutboxRetentionOptions(**graph.config.identity_outbox_retention())
        async with resources(graph.outbox_listener):
            listener = await resolve(graph.outbox_listener)
            logger.info("Identity leased outbox started")
            async with asyncio.TaskGroup() as tasks:
                if retention.enabled:
                    cleanup = OutboxRetentionCleanup(
                        [
                            PostgresOutboxRetentionPruner(
                                engine, target_name="identity.outbox_messages"
                            )
                        ],
                        retention,
                    )
                    tasks.create_task(cleanup.run())
                await _publish_forever(
                    publisher,
                    listener,
                    poll_interval=graph.config.identity_outbox_poll_interval_seconds(),
                    reconnect_delay=graph.config.identity_outbox_reconnect_delay_seconds(),
                )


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
            logger.exception("Identity leased outbox loop failed")
            await asyncio.sleep(reconnect_delay)


if __name__ == "__main__":
    asyncio.run(main())
