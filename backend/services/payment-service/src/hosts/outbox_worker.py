import asyncio
import logging

import aio_pika
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from messaging_rabbitmq.outbox import OutboxPublisher, build_message
from messaging_rabbitmq.saga import build_saga_reply
from observability_core.tracing import configure_tracing

from core.container import Container, build_container, resolve, resources
from settings import settings

logger = logging.getLogger(__name__)


async def main(container: Container | None = None) -> None:
    """Publishes payment-service's transactional-outbox rows to RabbitMQ.

    `payment.authorized.v1`/`payment.authorization_declined.v1`/
    `payment.authorization_timed_out.v1`/`payment.voided.v1`, issue #371.
    Соединение LISTEN/NOTIFY принадлежит этому процессу."""
    graph = container if container is not None else build_container(settings)
    configure_tracing("payment-outbox-worker")
    async with resources(graph.engine, graph.sessionmaker, graph.rabbitmq):
        session_factory = await resolve(graph.sessionmaker)
        connection = await resolve(graph.rabbitmq)
        channel = await connection.channel()
        exchange = await channel.declare_exchange(
            EVENTS_EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True
        )
        publisher = OutboxPublisher(
            session_factory,
            exchange,
            message_builder=build_saga_reply
            if graph.config.saga_masstransit_publish()
            else build_message,
        )
        async with resources(graph.outbox_listener):
            listener = await resolve(graph.outbox_listener)
            logger.info("payment-outbox-worker: publisher started")
            while True:
                try:
                    await publisher.run_once()
                    await listener.wait_for_wakeup(
                        graph.config.payment_outbox_poll_interval_seconds()
                    )
                except Exception:
                    logger.exception("payment-outbox-worker: publisher loop failed")
                    await asyncio.sleep(
                        graph.config.payment_outbox_poll_interval_seconds()
                    )


if __name__ == "__main__":
    asyncio.run(main())
