"""Публикует команды саги и доменные события из транзакционного outbox."""

import asyncio
import logging

import aio_pika
from aio_pika import ExchangeType
from kernel_platform.outbox.kafka import OrderKafkaDelivery, kafka_broker, open_producer
from kernel_platform.outbox.listener import OutboxListener, to_asyncpg_dsn
from kernel_platform.outbox.publisher import OutboxPublisher
from kernel_platform.outbox.settings import EVENTS_EXCHANGE_NAME
from kernel_platform.topology import COMMANDS_EXCHANGE_NAME, declare_command_topology
from observability.formatters import configure_logging
from observability.tracing import configure_tracing
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from infrastructure.amqp.reply_topology import (
    declare_customer_deletion_queue,
    declare_order_reply_queues,
)
from infrastructure.amqp.reservation_outbox_publisher import ReservationOutboxPublisher
from infrastructure.db.engine import build_engine
from infrastructure.db.kafka_outbox import publish_kafka_once
from infrastructure.db.saga_command_outbox_repository import COMMAND_TYPES
from settings import settings

logger = logging.getLogger(__name__)
COMMAND_WAKEUP_CHANNEL = "reservation_outbox_inserted"


async def _drain_loop(
    publisher: ReservationOutboxPublisher | OutboxPublisher,
    listener: OutboxListener,
    name: str,
) -> None:
    while True:
        try:
            await publisher.run_once()
        except Exception:
            logger.exception("Order outbox drain failed for %s", name)
            await asyncio.sleep(settings.order_outbox_poll_interval_seconds)
        else:
            await listener.wait_for_wakeup(settings.order_outbox_poll_interval_seconds)


async def _drain_kafka(sessions: async_sessionmaker[AsyncSession]) -> None:
    if not settings.order_kafka_bootstrap_servers:
        return

    try:
        broker = kafka_broker(
            settings.order_kafka_bootstrap_servers,
            settings.order_kafka_ca_file,
            production=settings.app_env.lower() in {"prod", "production"},
            allow_plaintext=settings.order_kafka_allow_plaintext,
        )
    except OSError, ValueError:
        logger.error("Order Kafka configuration is invalid")
        return

    while True:
        try:
            async with open_producer(broker) as producer:
                delivery = OrderKafkaDelivery(
                    producer, settings.order_kafka_events_topic
                )
                while True:
                    if not await publish_kafka_once(sessions, delivery):
                        await asyncio.sleep(settings.order_outbox_poll_interval_seconds)
        except Exception:
            logger.exception("Order Kafka event relay retry")
            await asyncio.sleep(settings.order_outbox_poll_interval_seconds)


async def main() -> None:
    configure_logging(settings.app_env, "order-outbox-worker")
    configure_tracing("order-outbox-worker")
    engine = build_engine(settings.order_database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with await aio_pika.connect_robust(settings.order_amqp_url) as connection:
            command_channel = await connection.channel(on_return_raises=True)
            event_channel = await connection.channel(on_return_raises=True)

            # Ответ может прийти раньше запуска consumer-процесса.
            await declare_order_reply_queues(command_channel)
            await declare_customer_deletion_queue(command_channel)
            for command_type in COMMAND_TYPES:
                await declare_command_topology(command_channel, command_type)
            commands = await command_channel.declare_exchange(
                COMMANDS_EXCHANGE_NAME, ExchangeType.TOPIC, durable=True
            )
            events = await event_channel.declare_exchange(
                EVENTS_EXCHANGE_NAME, ExchangeType.TOPIC, durable=True
            )

            command_publisher = ReservationOutboxPublisher(session_factory, commands)
            logger.info("Order outbox publishers started")
            dsn = to_asyncpg_dsn(settings.order_database_url)
            async with (
                OutboxListener(dsn, channel=COMMAND_WAKEUP_CHANNEL) as command_listener,
                OutboxListener(dsn) as event_listener,
                asyncio.TaskGroup() as tasks,
            ):
                tasks.create_task(
                    _drain_loop(
                        command_publisher, command_listener, "reservation_outbox"
                    )
                )
                tasks.create_task(
                    _drain_loop(
                        OutboxPublisher(session_factory, events),
                        event_listener,
                        "outbox_messages",
                    )
                )
                tasks.create_task(_drain_kafka(session_factory))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
