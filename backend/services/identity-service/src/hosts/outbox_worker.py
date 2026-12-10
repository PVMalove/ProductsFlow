import asyncio
import logging

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage
from kernel_platform.consumer import consume
from kernel_platform.outbox.listener import OutboxListener, to_asyncpg_dsn
from kernel_platform.outbox.publisher import OutboxPublisher
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from kernel_platform.owner_barrier import (
    CONFIRMATION_EVENT,
    CONFIRMATION_QUEUE,
    REQUEST_EVENT,
    REQUEST_QUEUE,
    OwnerBarrierProof,
)
from kernel_platform.topology import declare_topology
from observability.tracing import configure_tracing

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
    """identity-worker (ADR 0010): вторая точка входа identity-service, не
    HTTP-процесс — гоняет `OutboxPublisher` на гибридном пробуждении (ADR
    0010): `NOTIFY` через `OutboxListener` даёт почти мгновенную реакцию
    (issue #102), 5-секундный poll (issue #100, happy path) остаётся
    страховкой на случай потерянного `NOTIFY`.
    """
    graph = container if container is not None else build_container(settings)
    configure_tracing("identity-worker")
    barrier_key = graph.config.identity_owner_barrier_key_file()
    proof = OwnerBarrierProof.from_file(barrier_key) if barrier_key else None
    async with resources(graph.engine, graph.sessionmaker, graph.rabbitmq):
        session_factory = await resolve(graph.sessionmaker)
        if proof is not None:

            async def acknowledge(message: AbstractIncomingMessage) -> None:
                await apply_catalog_confirmation(session_factory, proof, message)

        connection = await resolve(graph.rabbitmq)
        channel = await connection.channel(on_return_raises=True)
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
        publisher = OutboxPublisher(session_factory, exchange)

        listener_dsn = to_asyncpg_dsn(graph.config.identity_database_url())
        async with OutboxListener(listener_dsn) as listener:
            logger.info("identity-worker: outbox publisher started (hybrid wakeup)")
            while True:
                try:
                    await publisher.run_once()
                except Exception:
                    logger.exception("identity-worker: error in publisher loop")
                    await asyncio.sleep(
                        graph.config.identity_outbox_poll_interval_seconds()
                    )
                    continue

                try:
                    await listener.wait_for_wakeup(
                        graph.config.identity_outbox_poll_interval_seconds()
                    )
                except Exception:
                    logger.exception("identity-worker: error in wakeup loop")
                    await asyncio.sleep(
                        graph.config.identity_outbox_poll_interval_seconds()
                    )


if __name__ == "__main__":
    asyncio.run(main())
